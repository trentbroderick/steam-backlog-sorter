import json

import pytest

import server


def test_recommendation_app_includes_feedback_run_identifier():
    if not server._HAS_PREFAB:
        pytest.skip("Prefab UI dependency is unavailable")

    top = [
        (
            42.0,
            {
                "name": "Portal",
                "app_id": 400,
                "playtime_minutes": 0,
                "completion_pct": 0,
                "review_score": 98,
                "deck_status": "verified",
                "primary_genre": "Adventure",
                "status": "unplayed",
            },
            ["Your feedback favors Adventure (+3.0)"],
        )
    ]

    app = server._build_recommendations_app(
        top,
        "any device",
        None,
        None,
        total_candidates=1,
        run_id="run-123",
    )

    assert "run-123" in json.dumps(app.to_json())


def test_recommendation_grid_card_includes_personalization_explanation():
    if not server._HAS_PREFAB:
        pytest.skip("Prefab UI dependency is unavailable")

    top = [
        (
            50.0,
            {"name": "Hero", "app_id": 1, "status": "unplayed"},
            ["Hero reason"],
        ),
        (
            42.0,
            {
                "name": "Portal",
                "app_id": 400,
                "status": "unplayed",
                "primary_genre": "Adventure",
            },
            [
                "Very well reviewed (98%)",
                "Unplayed - fresh experience",
                "Your feedback favors Adventure (+3.0)",
            ],
        ),
    ]

    app = server._build_recommendations_app(
        top,
        "any device",
        None,
        None,
        total_candidates=2,
        run_id="run-123",
    )

    rendered = json.dumps(app.to_json())
    assert "Your feedback favors Adventure (+3.0)" in rendered
