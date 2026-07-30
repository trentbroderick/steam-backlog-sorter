import pytest

import server


@pytest.mark.asyncio
async def test_get_taste_profile_explains_preferences_and_feedback_counts(monkeypatch):
    async def query(sql, params=None):
        if "FROM player_preferences" in sql:
            return [
                {
                    "dimension": "genre",
                    "value": "adventure",
                    "weight": 8.0,
                    "sample_size": 2,
                },
                {
                    "dimension": "genre",
                    "value": "action",
                    "weight": -2.0,
                    "sample_size": 1,
                },
            ]
        if "FROM user_events" in sql:
            return [
                {"event_type": "selected", "total": 2},
                {"event_type": "dismissed", "total": 1},
            ]
        raise AssertionError(f"Unexpected query: {sql}; params={params}")

    async def execute(_sql, _params=None):
        return 0

    monkeypatch.setattr(server, "_query_turso", query)
    monkeypatch.setattr(server, "_execute_turso", execute)

    result = await server.steam_get_taste_profile()

    assert "## Your Learned Steam Taste" in result
    assert "**Adventure**: +8.0 from 2 signals" in result
    assert "**Action**: -2.0 from 1 signal" in result
    assert "selected: 2" in result
    assert "dismissed: 1" in result
