import pytest

import server


@pytest.mark.asyncio
async def test_daily_sync_atomically_records_gameplay_observation_and_state(monkeypatch):
    individual_writes = []
    transaction_calls = []

    async def steam_api_get(_url, _params):
        return {
            "response": {
                "games": [
                    {
                        "appid": 70,
                        "name": "Balatro",
                        "playtime_forever": 1_020,
                        "playtime_2weeks": 300,
                        "rtime_last_played": 1_775_000_000,
                    }
                ]
            }
        }

    async def query_turso(sql, params=None):
        assert params == [70]
        assert "FROM games" in sql
        return [
            {
                "playtime_minutes": 900,
                "achievements_unlocked": 4,
                "achievements_total": 10,
            }
        ]

    async def fetch_achievements(app_id):
        assert app_id == 70
        return [], 7, 10

    async def execute_turso(sql, params=None):
        individual_writes.append((sql, params))
        return 1

    async def execute_transaction(statements):
        transaction_calls.append(statements)

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(server, "STEAM_API_KEY", "configured")
    monkeypatch.setattr(server, "_steam_api_get", steam_api_get)
    monkeypatch.setattr(server, "_query_turso", query_turso)
    monkeypatch.setattr(server, "_fetch_player_achievements", fetch_achievements)
    monkeypatch.setattr(server, "_execute_turso", execute_turso)
    monkeypatch.setattr(server, "_execute_turso_transaction", execute_transaction)
    monkeypatch.setattr(server.asyncio, "sleep", no_sleep)

    result = await server.steam_sync_recent()

    assert "Balatro" in result
    assert len(transaction_calls) == 1
    statements = transaction_calls[0]
    assert statements[0][0].startswith("INSERT OR IGNORE INTO gameplay_observations")
    observation_params = statements[0][1]
    assert observation_params[1:] == [
        70,
        1_020,
        120,
        7,
        3,
        300,
        1_775_000_000,
        "steam_recent",
    ]
    assert any("UPDATE games SET playtime_minutes" in sql for sql, _params in statements)
    assert any("UPDATE games SET achievements_unlocked" in sql for sql, _params in statements)
    assert all(
        sql.startswith("CREATE TABLE")
        or sql.startswith("CREATE INDEX")
        or sql.startswith("INSERT INTO sync_log")
        for sql, _params in individual_writes
    )


@pytest.mark.asyncio
async def test_daily_sync_preserves_achievements_when_steam_fetch_fails(monkeypatch):
    transaction_calls = []

    async def steam_api_get(_url, _params):
        return {
            "response": {
                "games": [
                    {
                        "appid": 70,
                        "name": "Balatro",
                        "playtime_forever": 1_020,
                        "playtime_2weeks": 300,
                        "rtime_last_played": 1_775_000_000,
                    }
                ]
            }
        }

    async def query_turso(_sql, _params=None):
        return [
            {
                "playtime_minutes": 900,
                "achievements_unlocked": 4,
                "achievements_total": 10,
            }
        ]

    async def fetch_achievements(_app_id):
        return None

    async def execute_turso(_sql, _params=None):
        return 1

    async def execute_transaction(statements):
        transaction_calls.append(statements)

    monkeypatch.setattr(server, "STEAM_API_KEY", "configured")
    monkeypatch.setattr(server, "_steam_api_get", steam_api_get)
    monkeypatch.setattr(server, "_query_turso", query_turso)
    monkeypatch.setattr(server, "_fetch_player_achievements", fetch_achievements)
    monkeypatch.setattr(server, "_execute_turso", execute_turso)
    monkeypatch.setattr(server, "_execute_turso_transaction", execute_transaction)

    result = await server.steam_sync_recent()

    assert "Balatro" in result
    assert len(transaction_calls) == 1
    statements = transaction_calls[0]
    observation_params = statements[0][1]
    assert observation_params[4:6] == [4, 0]
    assert not any(
        "UPDATE games SET achievements_unlocked" in sql
        for sql, _params in statements
    )


@pytest.mark.asyncio
async def test_daily_sync_repairs_unknown_achievement_state(monkeypatch):
    transaction_calls = []

    async def steam_api_get(_url, _params):
        return {
            "response": {
                "games": [
                    {
                        "appid": 70,
                        "name": "Balatro",
                        "playtime_forever": 900,
                        "rtime_last_played": 1_775_000_000,
                    }
                ]
            }
        }

    async def query_turso(_sql, _params=None):
        return [
            {
                "playtime_minutes": 900,
                "achievements_unlocked": 0,
                "achievements_total": -1,
            }
        ]

    async def execute_turso(_sql, _params=None):
        return 1

    async def execute_transaction(statements):
        transaction_calls.append(statements)

    monkeypatch.setattr(server, "STEAM_API_KEY", "configured")
    monkeypatch.setattr(server, "_steam_api_get", steam_api_get)
    monkeypatch.setattr(server, "_query_turso", query_turso)
    monkeypatch.setattr(
        server,
        "_fetch_player_achievements",
        lambda _app_id: _async_result(([], 0, 0)),
    )
    monkeypatch.setattr(server, "_execute_turso", execute_turso)
    monkeypatch.setattr(server, "_execute_turso_transaction", execute_transaction)

    await server.steam_sync_recent()

    assert len(transaction_calls) == 1
    assert any(
        "achievements_total = ?" in sql
        and params[:2] == [0, 0]
        for sql, params in transaction_calls[0]
    )


async def _async_result(value):
    return value
