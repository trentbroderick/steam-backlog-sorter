import pytest

import server


@pytest.mark.asyncio
async def test_recommendations_apply_preferences_and_persist_exposure(monkeypatch):
    writes = []
    transaction_batches = []
    games = [
        {
            "name": "Action Game",
            "app_id": 1,
            "playtime_minutes": 0,
            "completion_pct": 0,
            "review_score": 80,
            "review_count": 100,
            "review_desc": "Very Positive",
            "hltb_main_hours": 10,
            "hltb_extra_hours": None,
            "hltb_completionist_hours": None,
            "deck_status": "verified",
            "primary_genre": "Action",
            "all_genres": "Action",
            "status": "unplayed",
            "metacritic": None,
            "achievements_unlocked": 0,
            "achievements_total": 0,
            "last_played_date": None,
            "developer": "Action Studio",
        },
        {
            "name": "Adventure Game",
            "app_id": 2,
            "playtime_minutes": 0,
            "completion_pct": 0,
            "review_score": 80,
            "review_count": 100,
            "review_desc": "Very Positive",
            "hltb_main_hours": 10,
            "hltb_extra_hours": None,
            "hltb_completionist_hours": None,
            "deck_status": "verified",
            "primary_genre": "Adventure",
            "all_genres": "Adventure",
            "status": "unplayed",
            "metacritic": None,
            "achievements_unlocked": 0,
            "achievements_total": 0,
            "last_played_date": None,
            "developer": "Adventure Studio",
        },
    ]

    async def query(sql, params=None):
        if "FROM player_preferences" in sql:
            return [{"value": "adventure", "weight": 10.0}]
        if "FROM game_scores" in sql:
            return []
        if "FROM gameplay_trends" in sql:
            return [
                {
                    "app_id": 2,
                    "behavior_score": 3.0,
                    "trend_type": "jamming",
                }
            ]
        if "FROM games" in sql:
            return games
        raise AssertionError(f"Unexpected query: {sql}")

    async def execute(sql, params=None):
        writes.append((sql, params))
        return 1

    async def execute_transaction(statements):
        transaction_batches.append(statements)

    monkeypatch.setattr(server, "_query_turso", query)
    monkeypatch.setattr(server, "_execute_turso", execute)
    monkeypatch.setattr(
        server,
        "_execute_turso_transaction",
        execute_transaction,
    )
    monkeypatch.setattr(server, "_HAS_PREFAB", False)

    result = await server.steam_get_recommendations(
        server.GetRecommendationsInput(count=2)
    )

    assert result.index("### 1. Adventure Game") < result.index("### 2. Action Game")
    assert "Your feedback favors Adventure (+10.0)" in result
    assert "Your recent play trend is jamming (+3.0)" in result
    assert "Recommendation run: `" in result

    assert len(transaction_batches) == 1
    exposure_writes = transaction_batches[0]
    run_writes = [
        (sql, params)
        for sql, params in exposure_writes
        if "INSERT INTO recommendation_runs" in sql
    ]
    candidate_writes = [
        (sql, params)
        for sql, params in exposure_writes
        if "INSERT INTO recommendation_candidates" in sql
    ]
    assert len(run_writes) == 1
    assert len(candidate_writes) == 2
    run_id = run_writes[0][1][0]
    assert all(params[0] == run_id for _sql, params in candidate_writes)
    assert [params[1] for _sql, params in candidate_writes] == [2, 1]
