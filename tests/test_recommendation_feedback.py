import pytest

import server


@pytest.mark.asyncio
async def test_record_recommendation_feedback_appends_event_for_owned_game(monkeypatch):
    writes = []

    async def query(sql, params=None):
        if "FROM games" in sql:
            assert params == ["%Portal%", "Portal"]
            return [{"app_id": 400, "name": "Portal"}]
        if "FROM recommendation_candidates" in sql:
            assert params == ["run-123", 400]
            return [{"1": 1}]
        raise AssertionError(f"Unexpected query: {sql}")

    async def execute(sql, params=None):
        writes.append((sql, params))
        return 1

    monkeypatch.setattr(server, "_query_turso", query)
    monkeypatch.setattr(server, "_execute_turso", execute)

    result = await server.steam_record_recommendation_feedback(
        server.RecommendationFeedbackInput(
            game_name="Portal",
            event_type="selected",
            recommendation_run_id="run-123",
            device="steam_deck",
            mood="relaxing",
            available_hours=2,
            note="Playing this tonight",
        )
    )

    event_sql, event_params = writes[-1]
    assert "INSERT INTO user_events" in event_sql
    assert event_params[1:] == [
        400,
        "selected",
        "run-123",
        "steam_deck",
        "relaxing",
        2.0,
        "Playing this tonight",
    ]
    assert result.startswith("Recorded **selected** feedback for **Portal**")


@pytest.mark.asyncio
async def test_record_recommendation_feedback_rejects_unknown_game(monkeypatch):
    writes = []

    async def query(_sql, _params=None):
        return []

    async def execute(sql, params=None):
        writes.append((sql, params))
        return 1

    monkeypatch.setattr(server, "_query_turso", query)
    monkeypatch.setattr(server, "_execute_turso", execute)

    result = await server.steam_record_recommendation_feedback(
        server.RecommendationFeedbackInput(
            game_name="Definitely Not Owned",
            event_type="dismissed",
        )
    )

    assert result == "No game found matching 'Definitely Not Owned'."
    assert all("INSERT INTO user_events" not in sql for sql, _params in writes)


@pytest.mark.asyncio
async def test_record_recommendation_feedback_rejects_ambiguous_partial_name(
    monkeypatch,
):
    writes = []

    async def query(_sql, _params=None):
        return [
            {"app_id": 400, "name": "Portal"},
            {"app_id": 620, "name": "Portal 2"},
        ]

    async def execute(sql, params=None):
        writes.append((sql, params))
        return 1

    monkeypatch.setattr(server, "_query_turso", query)
    monkeypatch.setattr(server, "_execute_turso", execute)

    result = await server.steam_record_recommendation_feedback(
        server.RecommendationFeedbackInput(
            game_name="Port",
            event_type="selected",
        )
    )

    assert result == (
        "Multiple games match 'Port': Portal, Portal 2. "
        "Please use an exact game name."
    )
    assert all("INSERT INTO user_events" not in sql for sql, _params in writes)


@pytest.mark.asyncio
async def test_record_recommendation_feedback_rejects_duplicate_exact_names_without_app_id(
    monkeypatch,
):
    writes = []

    async def query(sql, _params=None):
        assert "FROM games" in sql
        return [
            {"app_id": 400, "name": "Portal"},
            {"app_id": 620, "name": "Portal"},
        ]

    async def execute(sql, params=None):
        writes.append((sql, params))
        return 1

    monkeypatch.setattr(server, "_query_turso", query)
    monkeypatch.setattr(server, "_execute_turso", execute)

    result = await server.steam_record_recommendation_feedback(
        server.RecommendationFeedbackInput(
            game_name="Portal",
            event_type="selected",
        )
    )

    assert result == (
        "Multiple owned games have exact name 'Portal': "
        "Portal (app_id 400), Portal (app_id 620). Please provide app_id."
    )
    assert all("INSERT INTO user_events" not in sql for sql, _params in writes)


@pytest.mark.asyncio
async def test_record_recommendation_feedback_resolves_duplicate_name_by_app_id(
    monkeypatch,
):
    writes = []

    async def query(sql, params=None):
        assert "WHERE app_id = ?" in sql
        assert params == [620]
        return [{"app_id": 620, "name": "Portal"}]

    async def execute(sql, params=None):
        writes.append((sql, params))
        return 1

    monkeypatch.setattr(server, "_query_turso", query)
    monkeypatch.setattr(server, "_execute_turso", execute)

    result = await server.steam_record_recommendation_feedback(
        server.RecommendationFeedbackInput(
            game_name="Portal",
            app_id=620,
            event_type="selected",
        )
    )

    event_sql, event_params = writes[-1]
    assert "INSERT INTO user_events" in event_sql
    assert event_params[1] == 620
    assert result.startswith("Recorded **selected** feedback for **Portal**")


@pytest.mark.asyncio
async def test_record_recommendation_feedback_rejects_unattributed_run_game_pair(
    monkeypatch,
):
    writes = []

    async def query(sql, _params=None):
        if "FROM games" in sql:
            return [{"app_id": 400, "name": "Portal"}]
        if "FROM recommendation_candidates" in sql:
            return []
        raise AssertionError(f"Unexpected query: {sql}")

    async def execute(sql, params=None):
        writes.append((sql, params))
        return 1

    monkeypatch.setattr(server, "_query_turso", query)
    monkeypatch.setattr(server, "_execute_turso", execute)

    result = await server.steam_record_recommendation_feedback(
        server.RecommendationFeedbackInput(
            game_name="Portal",
            event_type="selected",
            recommendation_run_id="run-without-portal",
        )
    )

    assert result == (
        "Run 'run-without-portal' did not expose Portal (app_id 400). "
        "Feedback was not recorded."
    )
    assert all("INSERT INTO user_events" not in sql for sql, _params in writes)
