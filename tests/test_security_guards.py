import pytest
from pydantic import ValidationError

import server


def test_steam_api_uses_https():
    assert server.STEAM_API_BASE.startswith("https://")


def test_missing_table_detection_requires_exact_table_name():
    assert server._is_missing_table_error(
        RuntimeError("SQLITE_ERROR: no such table: gameplay_trends"),
        "gameplay_trends",
    )
    assert not server._is_missing_table_error(
        RuntimeError("SQLITE_ERROR: no such table: gameplay_trends_archive"),
        "gameplay_trends",
    )


@pytest.mark.asyncio
async def test_malformed_achievement_payload_is_unavailable(monkeypatch):
    async def steam_api_get(_url, _params):
        return {"playerstats": {"success": True, "achievements": None}}

    monkeypatch.setattr(server, "_steam_api_get", steam_api_get)

    assert await server._fetch_player_achievements(70) is None


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM games; DELETE FROM games",
        "SELECT * FROM games -- conceal trailing SQL",
        "SELECT * FROM games /* comment */",
    ],
)
def test_custom_sql_rejects_statement_separators_and_comments(sql):
    with pytest.raises(ValidationError):
        server.RunSQLInput(sql=sql)
