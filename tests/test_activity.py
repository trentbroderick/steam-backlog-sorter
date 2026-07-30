from datetime import datetime, timezone
import json
import sqlite3

import pytest

from activity import (
    ACTIVITY_SCHEMA_STATEMENTS,
    build_gameplay_observation,
    derive_gameplay_trends,
    ensure_activity_schema,
    rebuild_gameplay_trends,
)


@pytest.mark.asyncio
async def test_activity_schema_bootstrap_is_idempotent_and_complete():
    statements = []

    async def execute(sql, params=None):
        statements.append((sql, params))
        return 0

    await ensure_activity_schema(execute)

    assert statements == [(statement, None) for statement in ACTIVITY_SCHEMA_STATEMENTS]
    assert {
        statement.split()[5]
        for statement in ACTIVITY_SCHEMA_STATEMENTS
        if statement.startswith("CREATE TABLE")
    } == {"gameplay_observations", "gameplay_trends"}
    assert all("IF NOT EXISTS" in statement for statement in ACTIVITY_SCHEMA_STATEMENTS)


def test_three_active_days_in_a_week_is_jamming():
    rows = [
        {
            "app_id": 10,
            "observed_at": "2026-07-28T12:00:00+00:00",
            "total_playtime_minutes": 100,
            "playtime_delta_minutes": 100,
            "achievement_delta": 0,
        },
        {
            "app_id": 10,
            "observed_at": "2026-07-29T12:00:00+00:00",
            "total_playtime_minutes": 250,
            "playtime_delta_minutes": 150,
            "achievement_delta": 1,
        },
        {
            "app_id": 10,
            "observed_at": "2026-07-30T12:00:00+00:00",
            "total_playtime_minutes": 400,
            "playtime_delta_minutes": 150,
            "achievement_delta": 1,
        },
    ]

    trends = derive_gameplay_trends(
        rows,
        as_of=datetime(2026, 7, 30, 18, 0, tzinfo=timezone.utc),
    )

    assert len(trends) == 1
    trend = trends[0]
    assert trend == {
        "app_id": 10,
        "trend_type": "jamming",
        "behavior_score": 3.0,
        "active_days_30d": 3,
        "minutes_7d": 400,
        "minutes_30d": 400,
        "achievements_30d": 2,
        "evidence_json": json.dumps(
            {
                "active_days_7d": 3,
                "active_days_30d": 3,
                "minutes_7d": 400,
                "minutes_30d": 400,
                "achievements_30d": 2,
            },
            sort_keys=True,
        ),
    }


def test_first_positive_playtime_is_started():
    trends = derive_gameplay_trends(
        [
            {
                "app_id": 20,
                "observed_at": "2026-07-30T12:00:00+00:00",
                "total_playtime_minutes": 90,
                "playtime_delta_minutes": 90,
                "achievement_delta": 0,
            }
        ],
        as_of=datetime(2026, 7, 30, 18, 0, tzinfo=timezone.utc),
    )

    assert len(trends) == 1
    assert trends[0]["trend_type"] == "started"
    assert trends[0]["behavior_score"] == 1.5


def test_recent_play_on_an_established_game_is_active():
    trends = derive_gameplay_trends(
        [
            {
                "app_id": 30,
                "observed_at": "2026-07-30T12:00:00+00:00",
                "total_playtime_minutes": 1_000,
                "playtime_delta_minutes": 60,
                "achievement_delta": 1,
            }
        ],
        as_of=datetime(2026, 7, 30, 18, 0, tzinfo=timezone.utc),
    )

    assert len(trends) == 1
    assert trends[0]["trend_type"] == "active"
    assert trends[0]["behavior_score"] == 1.0


def test_play_after_a_thirty_day_gap_is_returned():
    trends = derive_gameplay_trends(
        [
            {
                "app_id": 40,
                "observed_at": "2026-06-01T12:00:00+00:00",
                "total_playtime_minutes": 600,
                "playtime_delta_minutes": 120,
                "achievement_delta": 0,
            },
            {
                "app_id": 40,
                "observed_at": "2026-07-30T12:00:00+00:00",
                "total_playtime_minutes": 660,
                "playtime_delta_minutes": 60,
                "achievement_delta": 1,
            },
        ],
        as_of=datetime(2026, 7, 30, 18, 0, tzinfo=timezone.utc),
    )

    assert len(trends) == 1
    assert trends[0]["trend_type"] == "returned"
    assert trends[0]["behavior_score"] == 2.0


def test_recently_active_game_without_current_play_is_cooling_off():
    trends = derive_gameplay_trends(
        [
            {
                "app_id": 50,
                "observed_at": "2026-07-20T12:00:00+00:00",
                "total_playtime_minutes": 1_000,
                "playtime_delta_minutes": 120,
                "achievement_delta": 2,
            }
        ],
        as_of=datetime(2026, 7, 30, 18, 0, tzinfo=timezone.utc),
    )

    assert len(trends) == 1
    assert trends[0]["trend_type"] == "cooling_off"
    assert trends[0]["behavior_score"] == -0.5


@pytest.mark.asyncio
async def test_rebuild_gameplay_trends_materializes_observation_evidence():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row

    async def execute(sql, params=None):
        cursor = connection.execute(sql, params or [])
        connection.commit()
        return cursor.rowcount

    async def query(sql, params=None):
        return [dict(row) for row in connection.execute(sql, params or []).fetchall()]

    async def execute_transaction(statements):
        try:
            connection.execute("BEGIN")
            for sql, params in statements:
                connection.execute(sql, params or [])
            connection.commit()
        except Exception:
            connection.rollback()
            raise

    await ensure_activity_schema(execute)
    connection.executemany(
        """INSERT INTO gameplay_observations
               (observation_id, app_id, observed_at, total_playtime_minutes,
                playtime_delta_minutes, achievements_unlocked,
                achievement_delta, source)
           VALUES (?, 10, ?, ?, ?, ?, ?, 'steam_recent')""",
        [
            ("one", "2026-07-28T12:00:00+00:00", 100, 100, 0, 0),
            ("two", "2026-07-29T12:00:00+00:00", 250, 150, 1, 1),
            ("three", "2026-07-30T12:00:00+00:00", 400, 150, 2, 1),
        ],
    )
    connection.commit()

    result = await rebuild_gameplay_trends(
        query=query,
        execute=execute,
        execute_transaction=execute_transaction,
        as_of=datetime(2026, 7, 30, 18, 0, tzinfo=timezone.utc),
    )

    assert result == {"observations": 3, "trends": 1}
    assert await query(
        """SELECT app_id, trend_type, behavior_score, minutes_7d
           FROM gameplay_trends"""
    ) == [
        {
            "app_id": 10,
            "trend_type": "jamming",
            "behavior_score": 3.0,
            "minutes_7d": 400,
        }
    ]


def test_gameplay_observation_is_retry_stable_and_keeps_exact_deltas():
    first = build_gameplay_observation(
        app_id=70,
        old_playtime_minutes=900,
        new_playtime_minutes=1_020,
        old_achievements_unlocked=4,
        new_achievements_unlocked=7,
        recent_playtime_minutes=300,
        last_played_epoch=1_775_000_000,
    )
    retry = build_gameplay_observation(
        app_id=70,
        old_playtime_minutes=1_020,
        new_playtime_minutes=1_020,
        old_achievements_unlocked=7,
        new_achievements_unlocked=7,
        recent_playtime_minutes=300,
        last_played_epoch=1_775_000_000,
    )

    assert first["observation_id"] == retry["observation_id"]
    assert first == {
        "observation_id": first["observation_id"],
        "app_id": 70,
        "total_playtime_minutes": 1_020,
        "playtime_delta_minutes": 120,
        "achievements_unlocked": 7,
        "achievement_delta": 3,
        "recent_playtime_minutes": 300,
        "last_played_epoch": 1_775_000_000,
        "source": "steam_recent",
    }
    assert retry["playtime_delta_minutes"] == 0
    assert retry["achievement_delta"] == 0
