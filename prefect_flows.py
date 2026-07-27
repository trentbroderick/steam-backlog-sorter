"""Prefect flows that schedule the Steam database synchronization tools."""

import importlib
import logging
import os
from types import ModuleType

from prefect import flow
from prefect.blocks.system import Secret
from prefect.exceptions import MissingContextError
from prefect.logging import get_run_logger

LOGGER = logging.getLogger(__name__)

_SECRET_BLOCKS = {
    "TURSO_TOKEN": "steam-turso-token",
    "STEAM_API_KEY": "steam-api-key",
}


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


@flow(
    name="steam-recent-sync",
    description="Refresh playtime and achievements for recently played Steam games.",
    retries=2,
    retry_delay_seconds=60,
    timeout_seconds=900,
)
async def recent_sync_flow() -> str:
    sync = await _load_sync_module()
    return _ensure_success(await sync.steam_sync_recent())


@flow(
    name="steam-new-games-sync",
    description="Detect and enrich newly purchased Steam games.",
    retries=2,
    retry_delay_seconds=300,
    timeout_seconds=3600,
)
async def new_games_sync_flow() -> str:
    sync = await _load_sync_module()
    return _ensure_success(await sync.steam_sync_new_games())


@flow(
    name="steam-metadata-refresh",
    description="Refresh reviews, Steam Deck status, genres, and Metacritic data.",
    retries=1,
    retry_delay_seconds=600,
    timeout_seconds=7200,
)
async def metadata_refresh_flow(batch_size: int = 75) -> dict[str, int]:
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

    return {
        "games": total,
        "batches": batches,
        "batch_size": batch_size,
    }
