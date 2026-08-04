from types import SimpleNamespace

import pytest

import prefect_flows


def _asset_keys(assets):
    return {asset.key for asset in assets}


async def _discard_table_metadata(*_args):
    pass


def test_recent_sync_asset_graph_tracks_activity_and_achievement_lineage():
    assert _asset_keys(prefect_flows.sync_recent_assets.assets) == {
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/games",
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/achievements",
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/sync-log",
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/gameplay-observations",
    }
    assert _asset_keys(prefect_flows.sync_recent_assets.asset_deps) == {
        "steam://player/recently-played-games",
        "steam://player/achievements",
    }


def test_new_games_asset_graph_tracks_all_enrichment_sources():
    assert _asset_keys(prefect_flows.sync_new_games_assets.assets) == {
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/games",
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/achievements",
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/sync-log",
    }
    assert _asset_keys(prefect_flows.sync_new_games_assets.asset_deps) == {
        "steam://player/owned-games",
        "steam://player/achievements",
        "steamstore://catalog/app-details",
        "steamstore://catalog/reviews",
        "steamdeck://compatibility/reports",
        "howlongtobeat://game-time-estimates",
    }


def test_metadata_refresh_asset_graph_tracks_catalog_sources():
    assert _asset_keys(prefect_flows.refresh_metadata_assets.assets) == {
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/games",
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/sync-log",
    }
    assert _asset_keys(prefect_flows.refresh_metadata_assets.asset_deps) == {
        "steamstore://catalog/app-details",
        "steamstore://catalog/reviews",
        "steamdeck://compatibility/reports",
    }


def test_recommendation_learning_asset_graph_tracks_feedback_to_features():
    assert _asset_keys(prefect_flows.materialize_recommendation_features.assets) == {
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/player-preferences",
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/game-scores",
    }
    assert _asset_keys(prefect_flows.materialize_recommendation_features.asset_deps) == {
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/games",
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/user-events",
    }


def test_gameplay_trend_asset_graph_tracks_observations_to_trends():
    assert _asset_keys(prefect_flows.materialize_gameplay_activity_features.assets) == {
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/gameplay-trends",
    }
    assert _asset_keys(
        prefect_flows.materialize_gameplay_activity_features.asset_deps
    ) == {
        "libsql://steamdb-trentbroderick.aws-us-east-2.turso.io/gameplay-observations",
    }


@pytest.mark.asyncio
async def test_publish_table_metadata_exposes_live_row_count_and_schema(monkeypatch):
    published = {}
    queries = []

    def add_metadata(asset, metadata):
        published[asset.key] = metadata

    async def query(sql):
        queries.append(sql)
        if sql == "SELECT COUNT(*) AS row_count FROM games":
            return [{"row_count": 42}]
        if sql == "PRAGMA table_info(games)":
            return [
                {"name": "app_id", "type": "INTEGER", "pk": 1, "notnull": 1},
                {"name": "name", "type": "TEXT", "pk": 0, "notnull": 1},
            ]
        raise AssertionError(f"unexpected query: {sql}")

    monkeypatch.setattr(prefect_flows.Asset, "add_metadata", add_metadata)
    sync = SimpleNamespace(_query_turso=query)

    await prefect_flows._publish_table_metadata(sync, {prefect_flows.GAMES_TABLE: "games"})

    assert queries == [
        "SELECT COUNT(*) AS row_count FROM games",
        "PRAGMA table_info(games)",
    ]
    assert published[prefect_flows.GAMES_TABLE.key] == {
        "table": "games",
        "row_count": 42,
        "column_count": 2,
        "schema": "app_id INTEGER NOT NULL PRIMARY KEY, name TEXT NOT NULL",
        "primary_key": "app_id",
    }


@pytest.mark.asyncio
async def test_recommendation_learning_materializes_derived_counts(monkeypatch):
    calls = []

    async def rebuild():
        calls.append("rebuild")
        return {"game_scores": 2, "player_preferences": 1, "events": 3}

    async def load_module():
        return SimpleNamespace(rebuild_recommendation_features=rebuild)

    monkeypatch.setattr(prefect_flows, "_load_sync_module", load_module)
    monkeypatch.setattr(
        prefect_flows, "_publish_table_metadata", _discard_table_metadata
    )

    result = await prefect_flows.materialize_recommendation_features.fn()

    assert result == {"game_scores": 2, "player_preferences": 1, "events": 3}
    assert calls == ["rebuild"]


@pytest.mark.asyncio
async def test_gameplay_activity_materialization_rebuilds_trends(monkeypatch):
    calls = []

    async def rebuild():
        calls.append("trends")
        return {"observations": 8, "trends": 3}

    async def load_module():
        return SimpleNamespace(rebuild_gameplay_activity_features=rebuild)

    monkeypatch.setattr(prefect_flows, "_load_sync_module", load_module)
    monkeypatch.setattr(
        prefect_flows, "_publish_table_metadata", _discard_table_metadata
    )

    result = await prefect_flows.materialize_gameplay_activity_features.fn()

    assert result == {"observations": 8, "trends": 3}
    assert calls == ["trends"]


@pytest.mark.asyncio
async def test_sync_module_loads_missing_secrets_and_preserves_existing_env(
    monkeypatch,
):
    loaded_blocks = []
    module = SimpleNamespace()

    async def load_secret(name):
        loaded_blocks.append(name)
        return SimpleNamespace(get=lambda: "loaded-turso-token")

    monkeypatch.setenv("TURSO_URL", "libsql://example.invalid")
    monkeypatch.delenv("TURSO_TOKEN", raising=False)
    monkeypatch.setenv("STEAM_API_KEY", "existing-steam-key")
    monkeypatch.setattr(prefect_flows.Secret, "aload", load_secret)
    monkeypatch.setattr(prefect_flows.importlib, "import_module", lambda _name: module)

    result = await prefect_flows._load_sync_module()

    assert result is module
    assert loaded_blocks == ["steam-turso-token"]
    assert prefect_flows.os.environ["TURSO_TOKEN"] == "loaded-turso-token"
    assert prefect_flows.os.environ["STEAM_API_KEY"] == "existing-steam-key"


@pytest.mark.asyncio
async def test_recent_sync_flow_runs_existing_sync_tool_and_publishes_table_metadata(
    monkeypatch,
):
    calls = []
    published = []

    async def sync_recent():
        calls.append("recent")
        return "## Daily Sync Complete"

    async def load_module():
        return SimpleNamespace(steam_sync_recent=sync_recent)

    async def publish_table_metadata(sync, assets):
        published.append((sync, assets))

    monkeypatch.setattr(prefect_flows, "_load_sync_module", load_module)
    monkeypatch.setattr(
        prefect_flows, "_publish_table_metadata", publish_table_metadata
    )

    result = await prefect_flows.sync_recent_assets.fn()

    assert result == "## Daily Sync Complete"
    assert calls == ["recent"]
    assert published == [
        (
            await load_module(),
            {
                prefect_flows.GAMES_TABLE: "games",
                prefect_flows.ACHIEVEMENTS_TABLE: "achievements",
                prefect_flows.SYNC_LOG_TABLE: "sync_log",
                prefect_flows.GAMEPLAY_OBSERVATIONS_TABLE: "gameplay_observations",
            },
        )
    ]


@pytest.mark.asyncio
async def test_recent_sync_flow_materializes_trends_after_sync(monkeypatch):
    calls = []

    async def sync_recent():
        calls.append("sync")
        return "## Daily Sync Complete"

    async def materialize_activity():
        calls.append("trends")
        return {"observations": 8, "trends": 3}

    monkeypatch.setattr(prefect_flows, "sync_recent_assets", sync_recent)
    monkeypatch.setattr(
        prefect_flows,
        "materialize_gameplay_activity_features",
        materialize_activity,
    )

    result = await prefect_flows.recent_sync_flow.fn()

    assert calls == ["sync", "trends"]
    assert result == {
        "sync": "## Daily Sync Complete",
        "activity": {"observations": 8, "trends": 3},
    }


@pytest.mark.asyncio
async def test_new_games_flow_streams_sync_progress_to_prefect_log(monkeypatch):
    calls = []
    messages = []

    async def sync_new_games(progress):
        calls.append("new-games")
        progress("Enriching game 1/2: Portal")
        return "## Weekly Sync Complete"

    async def load_module():
        return SimpleNamespace(_steam_sync_new_games=sync_new_games)

    logger = SimpleNamespace(info=messages.append)
    monkeypatch.setattr(prefect_flows, "_load_sync_module", load_module)
    monkeypatch.setattr(prefect_flows, "get_run_logger", lambda: logger)
    monkeypatch.setattr(
        prefect_flows, "_publish_table_metadata", _discard_table_metadata
    )

    result = await prefect_flows.sync_new_games_assets.fn()

    assert result == "## Weekly Sync Complete"
    assert calls == ["new-games"]
    assert messages == [
        "Enriching game 1/2: Portal",
        "## Weekly Sync Complete",
    ]


@pytest.mark.asyncio
async def test_sync_flow_raises_when_existing_tool_returns_an_error(monkeypatch):
    async def sync_recent():
        return "Error: STEAM_API_KEY not configured."

    async def load_module():
        return SimpleNamespace(steam_sync_recent=sync_recent)

    monkeypatch.setattr(prefect_flows, "_load_sync_module", load_module)

    with pytest.raises(RuntimeError, match="STEAM_API_KEY not configured"):
        await prefect_flows.sync_recent_assets.fn()


def test_successful_sync_result_is_written_to_prefect_run_log(monkeypatch):
    messages = []
    logger = SimpleNamespace(info=lambda message: messages.append(message))
    monkeypatch.setattr(prefect_flows, "get_run_logger", lambda: logger)

    result = prefect_flows._ensure_success("sync complete")

    assert result == "sync complete"
    assert messages == ["sync complete"]


def test_partial_sync_result_fails_the_prefect_run():
    result = "## Daily Sync Complete\n\n### Errors (1):\n- Portal: timeout"

    with pytest.raises(RuntimeError, match="Portal: timeout"):
        prefect_flows._ensure_success(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_size", [0, 1, 151])
async def test_metadata_flow_rejects_unsupported_batch_size(monkeypatch, batch_size):
    async def fail_if_loaded():
        pytest.fail("configuration should not load for an invalid batch size")

    monkeypatch.setattr(prefect_flows, "_load_sync_module", fail_if_loaded)

    with pytest.raises(ValueError, match="between 10 and 150"):
        await prefect_flows.refresh_metadata_assets.fn(batch_size=batch_size)


@pytest.mark.asyncio
async def test_metadata_flow_processes_every_batch(monkeypatch):
    offsets = []

    async def query_turso(_sql):
        return [{"total": 151}]

    async def refresh_metadata(params):
        offsets.append(params.offset)
        return f"processed offset {params.offset}"

    async def load_module():
        return SimpleNamespace(
            _query_turso=query_turso,
            SyncRefreshInput=lambda offset, batch_size: SimpleNamespace(
                offset=offset,
                batch_size=batch_size,
            ),
            steam_sync_refresh_metadata=refresh_metadata,
        )

    monkeypatch.setattr(prefect_flows, "_load_sync_module", load_module)
    monkeypatch.setattr(
        prefect_flows, "_publish_table_metadata", _discard_table_metadata
    )

    result = await prefect_flows.refresh_metadata_assets.fn(batch_size=75)

    assert offsets == [0, 75, 150]
    assert result == {
        "games": 151,
        "batches": 3,
        "batch_size": 75,
    }


@pytest.mark.asyncio
async def test_metadata_flow_skips_batches_for_empty_library(monkeypatch):
    async def query_turso(_sql):
        return [{"total": 0}]

    async def refresh_metadata(_params):
        pytest.fail("metadata refresh should not run for an empty library")

    async def load_module():
        return SimpleNamespace(
            _query_turso=query_turso,
            SyncRefreshInput=SimpleNamespace,
            steam_sync_refresh_metadata=refresh_metadata,
        )

    monkeypatch.setattr(prefect_flows, "_load_sync_module", load_module)
    monkeypatch.setattr(
        prefect_flows, "_publish_table_metadata", _discard_table_metadata
    )

    result = await prefect_flows.refresh_metadata_assets.fn(batch_size=75)

    assert result == {
        "games": 0,
        "batches": 0,
        "batch_size": 75,
    }
