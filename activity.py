"""Deterministic gameplay activity history and trend materialization."""

from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Any

Execute = Callable[[str, list[Any] | None], Awaitable[int]]
Query = Callable[[str, list[Any] | None], Awaitable[list[dict[str, Any]]]]
TransactionExecute = Callable[
    [list[tuple[str, list[Any] | None]]],
    Awaitable[None],
]

ACTIVITY_SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS gameplay_observations (
        observation_id TEXT PRIMARY KEY,
        app_id INTEGER NOT NULL,
        observed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        total_playtime_minutes INTEGER NOT NULL,
        playtime_delta_minutes INTEGER NOT NULL,
        achievements_unlocked INTEGER NOT NULL,
        achievement_delta INTEGER NOT NULL,
        recent_playtime_minutes INTEGER,
        last_played_epoch INTEGER,
        source TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS gameplay_trends (
        app_id INTEGER PRIMARY KEY,
        trend_type TEXT NOT NULL,
        behavior_score REAL NOT NULL,
        active_days_30d INTEGER NOT NULL,
        minutes_7d INTEGER NOT NULL,
        minutes_30d INTEGER NOT NULL,
        achievements_30d INTEGER NOT NULL,
        evidence_json TEXT NOT NULL,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE INDEX IF NOT EXISTS idx_gameplay_observations_app_time
       ON gameplay_observations(app_id, observed_at)""",
    """CREATE INDEX IF NOT EXISTS idx_gameplay_observations_time
       ON gameplay_observations(observed_at)""",
)


async def ensure_activity_schema(execute: Execute) -> None:
    """Create gameplay history tables and indexes without altering existing rows."""
    for statement in ACTIVITY_SCHEMA_STATEMENTS:
        await execute(statement, None)


def build_gameplay_observation(
    *,
    app_id: int,
    old_playtime_minutes: int,
    new_playtime_minutes: int,
    old_achievements_unlocked: int,
    new_achievements_unlocked: int,
    recent_playtime_minutes: int | None,
    last_played_epoch: int | None,
    source: str = "steam_recent",
) -> dict[str, Any]:
    """Build a retry-stable observation from one Steam state snapshot."""
    identity = ":".join(
        str(value)
        for value in (
            source,
            app_id,
            new_playtime_minutes,
            new_achievements_unlocked,
            recent_playtime_minutes,
            last_played_epoch,
        )
    )
    return {
        "observation_id": hashlib.sha256(identity.encode()).hexdigest(),
        "app_id": app_id,
        "total_playtime_minutes": new_playtime_minutes,
        "playtime_delta_minutes": new_playtime_minutes - old_playtime_minutes,
        "achievements_unlocked": new_achievements_unlocked,
        "achievement_delta": new_achievements_unlocked - old_achievements_unlocked,
        "recent_playtime_minutes": recent_playtime_minutes,
        "last_played_epoch": last_played_epoch,
        "source": source,
    }


def _parse_observed_at(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def derive_gameplay_trends(
    rows: Iterable[Mapping[str, Any]],
    *,
    as_of: datetime | None = None,
) -> list[dict[str, Any]]:
    """Derive current, explainable behavior trends from activity observations."""
    reference_time = as_of or datetime.now(timezone.utc)
    if reference_time.tzinfo is None:
        reference_time = reference_time.replace(tzinfo=timezone.utc)

    by_app: dict[int, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        by_app[int(row["app_id"])].append(row)

    trends: list[dict[str, Any]] = []
    for app_id, observations in sorted(by_app.items()):
        recent_30d = [
            row
            for row in observations
            if timedelta(0)
            <= reference_time - _parse_observed_at(str(row["observed_at"]))
            <= timedelta(days=30)
        ]
        recent_7d = [
            row
            for row in recent_30d
            if reference_time - _parse_observed_at(str(row["observed_at"]))
            <= timedelta(days=7)
        ]
        active_7d = [
            row
            for row in recent_7d
            if int(row.get("playtime_delta_minutes") or 0) > 0
            or int(row.get("achievement_delta") or 0) > 0
        ]
        active_30d = [
            row
            for row in recent_30d
            if int(row.get("playtime_delta_minutes") or 0) > 0
            or int(row.get("achievement_delta") or 0) > 0
        ]

        active_days_7d = len(
            {_parse_observed_at(str(row["observed_at"])).date() for row in active_7d}
        )
        active_days_30d = len(
            {_parse_observed_at(str(row["observed_at"])).date() for row in active_30d}
        )
        minutes_7d = sum(int(row.get("playtime_delta_minutes") or 0) for row in recent_7d)
        minutes_30d = sum(int(row.get("playtime_delta_minutes") or 0) for row in recent_30d)
        achievements_30d = sum(int(row.get("achievement_delta") or 0) for row in recent_30d)
        positive_observations = sorted(
            (
                row
                for row in observations
                if int(row.get("playtime_delta_minutes") or 0) > 0
                or int(row.get("achievement_delta") or 0) > 0
            ),
            key=lambda row: _parse_observed_at(str(row["observed_at"])),
        )
        return_gap_days: int | None = None
        if len(positive_observations) >= 2 and positive_observations[-1] in active_7d:
            gap = _parse_observed_at(str(positive_observations[-1]["observed_at"])) - (
                _parse_observed_at(str(positive_observations[-2]["observed_at"]))
            )
            if gap >= timedelta(days=30):
                return_gap_days = gap.days
        latest_activity_age = (
            reference_time
            - _parse_observed_at(str(positive_observations[-1]["observed_at"]))
            if positive_observations
            else None
        )

        if active_days_7d >= 3 or minutes_7d >= 300:
            trend_type = "jamming"
            behavior_score = 3.0
        elif return_gap_days is not None:
            trend_type = "returned"
            behavior_score = 2.0
        elif any(
            int(row.get("playtime_delta_minutes") or 0) > 0
            and int(row.get("total_playtime_minutes") or 0)
            - int(row.get("playtime_delta_minutes") or 0)
            == 0
            for row in recent_30d
        ):
            trend_type = "started"
            behavior_score = 1.5
        elif active_7d:
            trend_type = "active"
            behavior_score = 1.0
        elif (
            latest_activity_age is not None
            and timedelta(days=7) < latest_activity_age <= timedelta(days=21)
        ):
            trend_type = "cooling_off"
            behavior_score = -0.5
        else:
            continue

        evidence = {
            "active_days_7d": active_days_7d,
            "active_days_30d": active_days_30d,
            "minutes_7d": minutes_7d,
            "minutes_30d": minutes_30d,
            "achievements_30d": achievements_30d,
        }
        if return_gap_days is not None:
            evidence["return_gap_days"] = return_gap_days
        trends.append(
            {
                "app_id": app_id,
                "trend_type": trend_type,
                "behavior_score": behavior_score,
                "active_days_30d": active_days_30d,
                "minutes_7d": minutes_7d,
                "minutes_30d": minutes_30d,
                "achievements_30d": achievements_30d,
                "evidence_json": json.dumps(evidence, sort_keys=True),
            }
        )
    return trends


async def rebuild_gameplay_trends(
    *,
    query: Query,
    execute: Execute,
    execute_transaction: TransactionExecute,
    as_of: datetime | None = None,
) -> dict[str, int]:
    """Atomically rebuild current gameplay trends from immutable observations."""
    await ensure_activity_schema(execute)
    observations = await query(
        """SELECT app_id, observed_at, total_playtime_minutes,
                  playtime_delta_minutes, achievement_delta
           FROM gameplay_observations
           ORDER BY app_id, observed_at""",
        None,
    )
    trends = derive_gameplay_trends(observations, as_of=as_of)
    statements: list[tuple[str, list[Any] | None]] = [
        ("DELETE FROM gameplay_trends", None)
    ]
    statements.extend(
        (
            """INSERT INTO gameplay_trends
                   (app_id, trend_type, behavior_score, active_days_30d,
                    minutes_7d, minutes_30d, achievements_30d, evidence_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                trend["app_id"],
                trend["trend_type"],
                trend["behavior_score"],
                trend["active_days_30d"],
                trend["minutes_7d"],
                trend["minutes_30d"],
                trend["achievements_30d"],
                trend["evidence_json"],
            ],
        )
        for trend in trends
    )
    await execute_transaction(statements)
    return {"observations": len(observations), "trends": len(trends)}
