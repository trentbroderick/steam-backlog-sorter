"""Prefect flows that schedule the Steam database synchronization tools."""

import importlib
import logging
import os
from types import ModuleType

from prefect import flow
from prefect.assets import Asset, AssetProperties, materialize
from prefect.blocks.system import Secret
from prefect.exceptions import MissingContextError
from prefect.logging import get_run_logger

LOGGER = logging.getLogger(__name__)

_SECRET_BLOCKS = {
    "TURSO_TOKEN": "steam-turso-token",
    "STEAM_API_KEY": "steam-api-key",
}

_OWNER = ["trent@prefect.io"]

GAMES_TABLE = Asset(
    key="libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/games",
    properties=AssetProperties(
        name="Steam Library Catalog",
        description=(
            "The enriched Steam backlog, including playtime, status, reviews, "
            "genres, Steam Deck compatibility, and completion metrics."
        ),
        owners=_OWNER,
    ),
)
ACHIEVEMENTS_TABLE = Asset(
    key="libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/achievements",
    properties=AssetProperties(
        name="Steam Achievement Progress",
        description="Per-game Steam achievements and the player's unlock state.",
        owners=_OWNER,
    ),
)
SYNC_LOG_TABLE = Asset(
    key="libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/sync-log",
    properties=AssetProperties(
        name="Steam Synchronization Log",
        description="Audit history for recent, new-game, and metadata refresh runs.",
        owners=_OWNER,
    ),
)
USER_EVENTS_TABLE = Asset(
    key="libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/user-events",
    properties=AssetProperties(
        name="Steam Recommendation Feedback",
        description="Append-only user feedback captured from Horizon recommendation tools.",
        owners=_OWNER,
    ),
)
PLAYER_PREFERENCES_TABLE = Asset(
    key="libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/player-preferences",
    properties=AssetProperties(
        name="Steam Player Preferences",
        description="Materialized genre preferences derived from recommendation feedback.",
        owners=_OWNER,
    ),
)
GAME_SCORES_TABLE = Asset(
    key="libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/game-scores",
    properties=AssetProperties(
        name="Personalized Steam Game Scores",
        description="Per-game affinity scores derived from explicit user interactions.",
        owners=_OWNER,
    ),
)
GAMEPLAY_OBSERVATIONS_TABLE = Asset(
    key="libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/gameplay-observations",
    properties=AssetProperties(
        name="Steam Gameplay Observations",
        description=(
            "Append-only playtime and achievement deltas captured by recent-game syncs."
        ),
        owners=_OWNER,
    ),
)
GAMEPLAY_TRENDS_TABLE = Asset(
    key="libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/gameplay-trends",
    properties=AssetProperties(
        name="Steam Gameplay Trends",
        description=(
            "Current deterministic activity labels and weak behavioral recommendation scores."
        ),
        owners=_OWNER,
    ),
)

RECENTLY_PLAYED_GAMES = Asset(
    key="steam://player/recently-played-games",
    properties=AssetProperties(
        name="Recently Played Steam Games",
        description="Recent playtime reported by the Steam Web API.",
        owners=_OWNER,
    ),
)
OWNED_GAMES = Asset(
    key="steam://player/owned-games",
    properties=AssetProperties(
        name="Owned Steam Games",
        description="The player's complete owned-games list from the Steam Web API.",
        owners=_OWNER,
    ),
)
PLAYER_ACHIEVEMENTS = Asset(
    key="steam://player/achievements",
    properties=AssetProperties(
        name="Steam Player Achievements",
        description="Per-game player achievement state from the Steam Web API.",
        owners=_OWNER,
    ),
)
STORE_APP_DETAILS = Asset(
    key="steamstore://catalog/app-details",
    properties=AssetProperties(
        name="Steam Store App Details",
        description="Genres, publishers, release dates, and Metacritic data.",
    ),
)
STORE_REVIEWS = Asset(
    key="steamstore://catalog/reviews",
    properties=AssetProperties(
        name="Steam Store Reviews",
        description="Current aggregate review scores and review counts.",
    ),
)
DECK_COMPATIBILITY = Asset(
    key="steamdeck://compatibility/reports",
    properties=AssetProperties(
        name="Steam Deck Compatibility",
        description="Valve's Steam Deck compatibility reports.",
    ),
)
HLTB_ESTIMATES = Asset(
    key="howlongtobeat://game-time-estimates",
    properties=AssetProperties(
        name="HowLongToBeat Estimates",
        description="Main-story, extras, and completionist time estimates.",
    ),
)


async def _load_sync_module() -> ModuleType:
    """Load sync tools after resolving runtime secrets into the environment."""
    for env_name, block_name in _SECRET_BLOCKS.items():
        if not os.environ.get(env_name):
            block = await Secret.aload(block_name)
            os.environ[env_name] = block.get()

    missing = [name for name in ("TURSO_URL", *_SECRET_BLOCKS) if not os.environ.get(name)]
    if missing:
        raise RuntimeError(
            "Missing required runtime configuration: " + ", ".join(missing)
        )

    return importlib.import_module("server")


def _ensure_success(result: str) -> str:
    """Turn the MCP tools' string-based errors into failed Prefect runs."""
    if result.lstrip().lower().startswith("error") or "### Errors" in result:
        raise RuntimeError(result)
    try:
        get_run_logger().info(result)
    except MissingContextError:
        LOGGER.info("%s", result)
    return result


async def _publish_table_metadata(sync: ModuleType, assets: dict[Asset, str]) -> None:
    """Attach live Turso table shape and row counts to Prefect materializations."""
    for asset, table_name in assets.items():
        row_count_rows = await sync._query_turso(
            f"SELECT COUNT(*) AS row_count FROM {table_name}"
        )
        columns = await sync._query_turso(f"PRAGMA table_info({table_name})")
        primary_key = [
            column["name"]
            for column in sorted(columns, key=lambda column: int(column["pk"] or 0))
            if column["pk"]
        ]
        schema = ", ".join(
            " ".join(
                part
                for part in (
                    column["name"],
                    column["type"],
                    "NOT NULL" if column["notnull"] else "",
                    "PRIMARY KEY" if column["pk"] else "",
                )
                if part
            )
            for column in columns
        )
        asset.add_metadata(
            {
                "table": table_name,
                "row_count": int(row_count_rows[0]["row_count"]),
                "column_count": len(columns),
                "schema": schema,
                "primary_key": ", ".join(primary_key) or "none",
            }
        )


@materialize(
    GAMES_TABLE,
    ACHIEVEMENTS_TABLE,
    SYNC_LOG_TABLE,
    GAMEPLAY_OBSERVATIONS_TABLE,
    asset_deps=[RECENTLY_PLAYED_GAMES, PLAYER_ACHIEVEMENTS],
    name="sync-recent-steam-assets",
    description="Update library playtime, achievement progress, and sync history.",
)
async def sync_recent_assets() -> str:
    sync = await _load_sync_module()
    result = _ensure_success(await sync.steam_sync_recent())
    await _publish_table_metadata(
        sync,
        {
            GAMES_TABLE: "games",
            ACHIEVEMENTS_TABLE: "achievements",
            SYNC_LOG_TABLE: "sync_log",
            GAMEPLAY_OBSERVATIONS_TABLE: "gameplay_observations",
        },
    )
    return result


@materialize(
    GAMEPLAY_TRENDS_TABLE,
    asset_deps=[GAMEPLAY_OBSERVATIONS_TABLE],
    name="materialize-gameplay-activity-assets",
    description="Derive current activity labels and weak behavioral scores.",
)
async def materialize_gameplay_activity_features() -> dict[str, int]:
    sync = await _load_sync_module()
    result = await sync.rebuild_gameplay_activity_features()
    await _publish_table_metadata(sync, {GAMEPLAY_TRENDS_TABLE: "gameplay_trends"})
    try:
        get_run_logger().info(
            "Materialized %s gameplay trends from %s observations.",
            result["trends"],
            result["observations"],
        )
    except MissingContextError:
        LOGGER.info("Gameplay trend materialization: %s", result)
    return result


@flow(
    name="steam-recent-sync",
    description="Refresh playtime and achievements for recently played Steam games.",
    retries=2,
    retry_delay_seconds=60,
    timeout_seconds=900,
)
async def recent_sync_flow() -> dict[str, object]:
    sync_result = await sync_recent_assets()
    activity_result = await materialize_gameplay_activity_features()
    return {"sync": sync_result, "activity": activity_result}


@materialize(
    PLAYER_PREFERENCES_TABLE,
    GAME_SCORES_TABLE,
    asset_deps=[GAMES_TABLE, USER_EVENTS_TABLE],
    name="materialize-recommendation-learning-assets",
    description="Derive transparent genre preferences and per-game affinity scores.",
)
async def materialize_recommendation_features() -> dict[str, int]:
    sync = await _load_sync_module()
    result = await sync.rebuild_recommendation_features()
    await _publish_table_metadata(
        sync,
        {
            PLAYER_PREFERENCES_TABLE: "player_preferences",
            GAME_SCORES_TABLE: "game_scores",
        },
    )
    try:
        get_run_logger().info(
            "Materialized %s game scores and %s preferences from %s events.",
            result["game_scores"],
            result["player_preferences"],
            result["events"],
        )
    except MissingContextError:
        LOGGER.info("Recommendation feature materialization: %s", result)
    return result


@flow(
    name="steam-recommendation-learning",
    description="Materialize learned recommendation features from explicit feedback.",
    retries=2,
    retry_delay_seconds=60,
    timeout_seconds=900,
)
async def recommendation_learning_flow() -> dict[str, int]:
    return await materialize_recommendation_features()


@materialize(
    GAMES_TABLE,
    ACHIEVEMENTS_TABLE,
    SYNC_LOG_TABLE,
    asset_deps=[
        OWNED_GAMES,
        PLAYER_ACHIEVEMENTS,
        STORE_APP_DETAILS,
        STORE_REVIEWS,
        DECK_COMPATIBILITY,
        HLTB_ESTIMATES,
    ],
    name="sync-new-game-assets",
    description="Add newly owned games with store, review, Deck, HLTB, and achievement data.",
)
async def sync_new_games_assets() -> str:
    sync = await _load_sync_module()
    logger = get_run_logger()
    result = await sync._steam_sync_new_games(progress=logger.info)
    result = _ensure_success(result)
    await _publish_table_metadata(
        sync,
        {
            GAMES_TABLE: "games",
            ACHIEVEMENTS_TABLE: "achievements",
            SYNC_LOG_TABLE: "sync_log",
        },
    )
    return result


@flow(
    name="steam-new-games-sync",
    description="Detect and enrich newly purchased Steam games.",
    retries=2,
    retry_delay_seconds=300,
    timeout_seconds=3600,
)
async def new_games_sync_flow() -> str:
    return await sync_new_games_assets()


@materialize(
    GAMES_TABLE,
    SYNC_LOG_TABLE,
    asset_deps=[STORE_APP_DETAILS, STORE_REVIEWS, DECK_COMPATIBILITY],
    name="refresh-steam-metadata-assets",
    description="Refresh catalog reviews, Steam Deck status, genres, and Metacritic data.",
)
async def refresh_metadata_assets(batch_size: int = 75) -> dict[str, int]:
    if not 10 <= batch_size <= 150:
        raise ValueError("batch_size must be between 10 and 150")

    sync = await _load_sync_module()
    rows = await sync._query_turso("SELECT COUNT(*) as total FROM games")
    total = int(rows[0]["total"]) if rows else 0
    batches = 0

    for offset in range(0, total, batch_size):
        params = sync.SyncRefreshInput(offset=offset, batch_size=batch_size)
        result = await sync.steam_sync_refresh_metadata(params)
        _ensure_success(result)
        batches += 1

    result = {
        "games": total,
        "batches": batches,
        "batch_size": batch_size,
    }
    await _publish_table_metadata(
        sync,
        {
            GAMES_TABLE: "games",
            SYNC_LOG_TABLE: "sync_log",
        },
    )
    return result


@flow(
    name="steam-metadata-refresh",
    description="Refresh reviews, Steam Deck status, genres, and Metacritic data.",
    retries=1,
    retry_delay_seconds=600,
    timeout_seconds=7200,
)
async def metadata_refresh_flow(batch_size: int = 75) -> dict[str, int]:
    return await refresh_metadata_assets(batch_size=batch_size)
