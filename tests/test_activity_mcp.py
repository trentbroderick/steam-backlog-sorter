import pytest

import server


@pytest.mark.asyncio
async def test_activity_digest_reports_materialized_trends(monkeypatch):
    writes = []

    async def execute(sql, params=None):
        writes.append((sql, params))
        return 0

    async def query(sql, params=None):
        assert "FROM gameplay_trends" in sql
        assert params == [5]
        return [
            {
                "app_id": 2379780,
                "name": "Balatro",
                "trend_type": "jamming",
                "behavior_score": 3.0,
                "active_days_30d": 3,
                "minutes_7d": 300,
                "minutes_30d": 480,
                "achievements_30d": 4,
                "updated_at": "2026-07-30 18:00:00",
            }
        ]

    monkeypatch.setattr(server, "_execute_turso", execute)
    monkeypatch.setattr(server, "_query_turso", query)

    result = await server.steam_get_activity_digest(
        server.ActivityDigestInput(limit=5)
    )

    assert "## Gaming Activity Digest" in result
    assert "**Balatro**: jamming" in result
    assert "+5h in 7 days" in result
    assert "+4 achievements" in result
    assert not writes


@pytest.mark.asyncio
async def test_game_timeline_reports_observation_deltas(monkeypatch):
    async def execute(_sql, _params=None):
        return 0

    async def query(sql, params=None):
        if "FROM games" in sql:
            assert params == [70]
            return [{"app_id": 70, "name": "Balatro"}]
        if "FROM gameplay_observations" in sql:
            assert params == [70, "-90 days"]
            return [
                {
                    "observed_at": "2026-07-30T12:00:00+00:00",
                    "total_playtime_minutes": 1_020,
                    "playtime_delta_minutes": 120,
                    "achievement_delta": 3,
                    "recent_playtime_minutes": 300,
                }
            ]
        raise AssertionError(f"Unexpected query: {sql}")

    monkeypatch.setattr(server, "_execute_turso", execute)
    monkeypatch.setattr(server, "_query_turso", query)

    result = await server.steam_get_game_timeline(
        server.GameTimelineInput(game_name="Balatro", app_id=70, days=90)
    )

    assert "## Gameplay Timeline: Balatro" in result
    assert "2026-07-30" in result
    assert "+2h playtime" in result
    assert "+3 achievements" in result
    assert "17h total" in result


@pytest.mark.asyncio
async def test_activity_digest_returns_empty_state_before_schema_exists(monkeypatch):
    async def query(_sql, _params=None):
        raise RuntimeError("no such table: gameplay_trends")

    monkeypatch.setattr(server, "_query_turso", query)

    result = await server.steam_get_activity_digest(server.ActivityDigestInput())

    assert result == (
        "No gameplay trends have been materialized yet. "
        "Run the daily recent-games sync after playing a game."
    )


@pytest.mark.asyncio
async def test_game_timeline_returns_empty_state_before_activity_schema_exists(
    monkeypatch,
):
    async def query(sql, _params=None):
        if "FROM games" in sql:
            return [{"app_id": 70, "name": "Balatro"}]
        raise RuntimeError("no such table: gameplay_observations")

    monkeypatch.setattr(server, "_query_turso", query)

    result = await server.steam_get_game_timeline(
        server.GameTimelineInput(game_name="Balatro", app_id=70, days=90)
    )

    assert result == (
        "No gameplay observations recorded for **Balatro** in the last 90 days."
    )
