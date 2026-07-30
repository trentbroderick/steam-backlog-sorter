import sqlite3

import pytest

from learning import (
    LEARNING_SCHEMA_STATEMENTS,
    ensure_learning_schema,
    personalization_adjustment,
    rebuild_learning_features,
)


@pytest.mark.asyncio
async def test_learning_schema_bootstrap_is_idempotent_and_complete():
    statements = []

    async def execute(sql, params=None):
        statements.append((sql, params))
        return 0

    await ensure_learning_schema(execute)

    assert statements == [(statement, None) for statement in LEARNING_SCHEMA_STATEMENTS]
    assert {
        statement.split()[5]
        for statement in LEARNING_SCHEMA_STATEMENTS
        if statement.startswith("CREATE TABLE")
    } == {
        "recommendation_runs",
        "recommendation_candidates",
        "user_events",
        "player_preferences",
        "game_scores",
    }
    assert all("IF NOT EXISTS" in statement for statement in LEARNING_SCHEMA_STATEMENTS)


def test_personalization_adjustment_combines_game_and_genre_feedback():
    adjustment, reasons = personalization_adjustment(
        {"app_id": 42, "primary_genre": "Adventure"},
        genre_preferences={"adventure": 4.5},
        game_affinities={42: 3.0},
    )

    assert adjustment == 7.5
    assert reasons == [
        "Your feedback favors Adventure (+4.5)",
        "Your history with this game adds +3.0",
    ]


def test_personalization_adjustment_caps_each_signal_and_ignores_neutral_values():
    adjustment, reasons = personalization_adjustment(
        {"app_id": 7, "primary_genre": "Action"},
        genre_preferences={"action": 40.0, "rpg": -2.0},
        game_affinities={7: -50.0},
    )

    assert adjustment == 0.0
    assert reasons == [
        "Your feedback favors Action (+15.0)",
        "Your history with this game subtracts 15.0",
    ]


def test_personalization_adjustment_caps_and_explains_behavioral_trends():
    adjustment, reasons = personalization_adjustment(
        {"app_id": 9, "primary_genre": "Puzzle"},
        genre_preferences={},
        game_affinities={},
        behavior_scores={9: 99.0},
        behavior_trends={9: "jamming"},
    )

    assert adjustment == 5.0
    assert reasons == ["Your recent play trend is jamming (+5.0)"]


@pytest.mark.asyncio
async def test_rebuild_learning_features_derives_affinity_and_genre_preferences():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute(
        "CREATE TABLE games (app_id INTEGER PRIMARY KEY, primary_genre TEXT)"
    )
    connection.executemany(
        "INSERT INTO games (app_id, primary_genre) VALUES (?, ?)",
        [(1, "Adventure"), (2, "Action")],
    )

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

    await ensure_learning_schema(execute)
    connection.executemany(
        """INSERT INTO user_events (event_id, app_id, event_type)
           VALUES (?, ?, ?)""",
        [
            ("event-1", 1, "selected"),
            ("event-2", 1, "completed"),
            ("event-3", 2, "dismissed"),
        ],
    )
    connection.commit()

    result = await rebuild_learning_features(
        query=query,
        execute=execute,
        execute_transaction=execute_transaction,
    )

    assert result == {"game_scores": 2, "player_preferences": 2, "events": 3}
    assert await query(
        "SELECT app_id, affinity_score, interaction_count FROM game_scores ORDER BY app_id"
    ) == [
        {"app_id": 1, "affinity_score": 8.0, "interaction_count": 2},
        {"app_id": 2, "affinity_score": -2.0, "interaction_count": 1},
    ]
    assert await query(
        "SELECT dimension, value, weight, sample_size FROM player_preferences ORDER BY value"
    ) == [
        {"dimension": "genre", "value": "action", "weight": -2.0, "sample_size": 1},
        {"dimension": "genre", "value": "adventure", "weight": 8.0, "sample_size": 2},
    ]


@pytest.mark.asyncio
async def test_rebuild_submits_feature_refresh_as_one_atomic_unit():
    individual_statements = []
    transaction_calls = []

    async def execute(sql, params=None):
        individual_statements.append((sql, params))
        return 0

    async def execute_transaction(statements):
        transaction_calls.append(statements)

    async def query(_sql, _params=None):
        return [{"total": 0}]

    await rebuild_learning_features(
        query=query,
        execute=execute,
        execute_transaction=execute_transaction,
    )

    assert len(transaction_calls) == 1
    transaction_sql = [sql for sql, _params in transaction_calls[0]]
    assert transaction_sql[0] == "DELETE FROM game_scores"
    assert transaction_sql[1].startswith("INSERT INTO game_scores")
    assert transaction_sql[2] == "DELETE FROM player_preferences"
    assert transaction_sql[3].startswith("INSERT INTO player_preferences")
    assert all(
        sql.startswith("CREATE TABLE") or sql.startswith("CREATE INDEX")
        for sql, _params in individual_statements
    )
