import pytest

import server


@pytest.mark.parametrize(
    ("achievement_result", "expected_total", "expected_statement_count"),
    [
        (
            (
                [
                    {
                        "api_name": "WIN_ONE",
                        "display_name": "Winner",
                        "description": "Win once",
                        "unlocked": True,
                        "unlock_time": 123,
                        "global_pct": 50.0,
                    }
                ],
                1,
                1,
            ),
            1,
            2,
        ),
        (None, -1, 1),
    ],
)
@pytest.mark.asyncio
async def test_new_games_sync_reports_progress_and_writes_atomically(
    monkeypatch,
    achievement_result,
    expected_total,
    expected_statement_count,
):
    progress = []
    writes = []
    transactions = []

    async def steam_api_get(_url, _params):
        return {
            "response": {
                "games": [
                    {"appid": 10, "name": "Existing Game"},
                    {"appid": 20, "name": "New Game", "playtime_forever": 0},
                ]
            }
        }

    async def query_turso(_sql, _params=None):
        return [{"app_id": 10}]

    async def execute_turso(sql, params=None):
        writes.append((sql, params))
        return 1

    async def execute_transaction(statements):
        transactions.append(statements)

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(server, "STEAM_API_KEY", "configured")
    monkeypatch.setattr(server, "_steam_api_get", steam_api_get)
    monkeypatch.setattr(server, "_query_turso", query_turso)
    monkeypatch.setattr(server, "_execute_turso", execute_turso)
    monkeypatch.setattr(server, "_execute_turso_transaction", execute_transaction)
    monkeypatch.setattr(server, "_fetch_store_data", lambda _app_id: _async_result({}))
    monkeypatch.setattr(
        server,
        "_fetch_reviews",
        lambda _app_id: _async_result((None, None, None)),
    )
    monkeypatch.setattr(
        server,
        "_fetch_deck_status",
        lambda _app_id: _async_result("unknown"),
    )
    monkeypatch.setattr(
        server,
        "_fetch_hltb",
        lambda _name: _async_result((None, None, None)),
    )
    monkeypatch.setattr(
        server,
        "_fetch_player_achievements",
        lambda _app_id: _async_result(achievement_result),
    )
    monkeypatch.setattr(server.asyncio, "sleep", no_sleep)

    result = await server._steam_sync_new_games(progress=progress.append)

    assert result.startswith("## Weekly Sync Complete")
    assert progress == [
        "Fetching the full Steam library...",
        "Found 1 new game out of 2 owned games (1 already in the database).",
        "Enriching game 1/1: New Game",
        "Added game 1/1: New Game",
        "Weekly new-game sync finished: 1 added, 0 errors.",
    ]
    assert len(transactions) == 1
    statements = transactions[0]
    assert len(statements) == expected_statement_count
    assert statements[0][1][4] == expected_total
    assert all("sync_log" in sql for sql, _params in writes)


async def _async_result(value):
    return value
