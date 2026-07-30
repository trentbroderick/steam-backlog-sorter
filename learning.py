"""Recommendation-learning schema and deterministic scoring helpers."""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

Execute = Callable[[str, list[Any] | None], Awaitable[int]]
Query = Callable[[str, list[Any] | None], Awaitable[list[dict[str, Any]]]]
TransactionExecute = Callable[
    [list[tuple[str, list[Any] | None]]],
    Awaitable[None],
]

EVENT_WEIGHTS = {
    "selected": 3.0,
    "started": 4.0,
    "completed": 5.0,
    "thumbs_up": 4.0,
    "dismissed": -2.0,
    "abandoned": -4.0,
    "not_tonight": -0.5,
}

LEARNING_SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS recommendation_runs (
        run_id TEXT PRIMARY KEY,
        device TEXT,
        mood TEXT,
        available_hours REAL,
        candidate_count INTEGER NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS recommendation_candidates (
        run_id TEXT NOT NULL,
        app_id INTEGER NOT NULL,
        rank INTEGER NOT NULL,
        base_score REAL NOT NULL,
        personalized_score REAL NOT NULL,
        reasons_json TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (run_id, app_id)
    )""",
    """CREATE TABLE IF NOT EXISTS user_events (
        event_id TEXT PRIMARY KEY,
        app_id INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        recommendation_run_id TEXT,
        device TEXT,
        mood TEXT,
        available_hours REAL,
        note TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS player_preferences (
        dimension TEXT NOT NULL,
        value TEXT NOT NULL,
        weight REAL NOT NULL,
        sample_size INTEGER NOT NULL,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (dimension, value)
    )""",
    """CREATE TABLE IF NOT EXISTS game_scores (
        app_id INTEGER PRIMARY KEY,
        affinity_score REAL NOT NULL,
        interaction_count INTEGER NOT NULL,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    "CREATE INDEX IF NOT EXISTS idx_user_events_app ON user_events(app_id)",
    "CREATE INDEX IF NOT EXISTS idx_user_events_type ON user_events(event_type)",
    "CREATE INDEX IF NOT EXISTS idx_candidates_run ON recommendation_candidates(run_id)",
)


async def ensure_learning_schema(execute: Execute) -> None:
    """Create Phase 1 learning tables and indexes without altering existing data."""
    for statement in LEARNING_SCHEMA_STATEMENTS:
        await execute(statement, None)


def _event_weight_sql() -> str:
    cases = " ".join(
        f"WHEN '{event_type}' THEN {weight}"
        for event_type, weight in EVENT_WEIGHTS.items()
    )
    return f"CASE event_type {cases} ELSE 0.0 END"


async def rebuild_learning_features(
    *,
    query: Query,
    execute: Execute,
    execute_transaction: TransactionExecute,
) -> dict[str, int]:
    """Recompute game affinity and genre preference assets from user events."""
    await ensure_learning_schema(execute)
    weight_sql = _event_weight_sql()

    await execute_transaction(
        [
            ("DELETE FROM game_scores", None),
            (
                f"""INSERT INTO game_scores
                        (app_id, affinity_score, interaction_count)
                    SELECT app_id, SUM({weight_sql}), COUNT(*)
                    FROM user_events
                    GROUP BY app_id""",
                None,
            ),
            ("DELETE FROM player_preferences", None),
            (
                f"""INSERT INTO player_preferences
                        (dimension, value, weight, sample_size)
                    SELECT 'genre', LOWER(g.primary_genre),
                           SUM({weight_sql}), COUNT(*)
                    FROM user_events e
                    JOIN games g ON g.app_id = e.app_id
                    WHERE g.primary_genre IS NOT NULL
                      AND TRIM(g.primary_genre) != ''
                    GROUP BY LOWER(g.primary_genre)""",
                None,
            ),
        ]
    )

    counts = {}
    for key, table in (
        ("game_scores", "game_scores"),
        ("player_preferences", "player_preferences"),
        ("events", "user_events"),
    ):
        rows = await query(f"SELECT COUNT(*) AS total FROM {table}", None)
        counts[key] = int(rows[0]["total"]) if rows else 0
    return counts


def _bounded_signal(value: float) -> float:
    return max(-15.0, min(15.0, float(value)))


def _bounded_behavior_signal(value: float) -> float:
    return max(-5.0, min(5.0, float(value)))


def personalization_adjustment(
    game: Mapping[str, Any],
    *,
    genre_preferences: Mapping[str, float],
    game_affinities: Mapping[int, float],
    behavior_scores: Mapping[int, float] | None = None,
    behavior_trends: Mapping[int, str] | None = None,
) -> tuple[float, list[str]]:
    """Return a bounded score adjustment and human-readable explanations."""
    adjustment = 0.0
    reasons: list[str] = []

    genre = str(game.get("primary_genre") or "").strip()
    genre_signal = _bounded_signal(genre_preferences.get(genre.lower(), 0.0))
    if genre_signal:
        adjustment += genre_signal
        verb = "favors" if genre_signal > 0 else "disfavors"
        reasons.append(f"Your feedback {verb} {genre} ({genre_signal:+.1f})")

    app_id = game.get("app_id")
    app_key = int(app_id) if app_id is not None else None
    game_signal = (
        _bounded_signal(game_affinities.get(app_key, 0.0))
        if app_key is not None
        else 0.0
    )
    if game_signal:
        adjustment += game_signal
        if game_signal > 0:
            reasons.append(f"Your history with this game adds {game_signal:+.1f}")
        else:
            reasons.append(
                f"Your history with this game subtracts {abs(game_signal):.1f}"
            )

    behavior_signal = 0.0
    trend = "active"
    if app_key is not None:
        behavior_signal = _bounded_behavior_signal(
            (behavior_scores or {}).get(app_key, 0.0)
        )
        trend = (behavior_trends or {}).get(app_key, "active")
    if behavior_signal:
        adjustment += behavior_signal
        reasons.append(
            f"Your recent play trend is {trend} ({behavior_signal:+.1f})"
        )

    return round(adjustment, 1), reasons
