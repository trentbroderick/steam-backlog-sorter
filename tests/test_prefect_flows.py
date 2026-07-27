from types import SimpleNamespace

import pytest

import prefect_flows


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
async def test_recent_sync_flow_runs_existing_sync_tool(monkeypatch):
    calls = []

    async def sync_recent():
        calls.append("recent")
        return "## Daily Sync Complete"

    async def load_module():
        return SimpleNamespace(steam_sync_recent=sync_recent)

    monkeypatch.setattr(prefect_flows, "_load_sync_module", load_module)

    result = await prefect_flows.recent_sync_flow.fn()

    assert result == "## Daily Sync Complete"
    assert calls == ["recent"]


@pytest.mark.asyncio
async def test_new_games_flow_runs_existing_sync_tool(monkeypatch):
    calls = []

    async def sync_new_games():
        calls.append("new-games")
        return "## Weekly Sync Complete"

    async def load_module():
        return SimpleNamespace(steam_sync_new_games=sync_new_games)

    monkeypatch.setattr(prefect_flows, "_load_sync_module", load_module)

    result = await prefect_flows.new_games_sync_flow.fn()

    assert result == "## Weekly Sync Complete"
    assert calls == ["new-games"]


@pytest.mark.asyncio
async def test_sync_flow_raises_when_existing_tool_returns_an_error(monkeypatch):
    async def sync_recent():
        return "Error: STEAM_API_KEY not configured."

    async def load_module():
        return SimpleNamespace(steam_sync_recent=sync_recent)

    monkeypatch.setattr(prefect_flows, "_load_sync_module", load_module)

    with pytest.raises(RuntimeError, match="STEAM_API_KEY not configured"):
        await prefect_flows.recent_sync_flow.fn()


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
        await prefect_flows.metadata_refresh_flow.fn(batch_size=batch_size)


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

    result = await prefect_flows.metadata_refresh_flow.fn(batch_size=75)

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

    result = await prefect_flows.metadata_refresh_flow.fn(batch_size=75)

    assert result == {
        "games": 0,
        "batches": 0,
        "batch_size": 75,
    }
