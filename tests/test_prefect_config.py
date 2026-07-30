from pathlib import Path

import yaml
from prefect.cli.deploy._models import PrefectYamlModel

PROJECT_ROOT = Path(__file__).parents[1]


def test_prefect_yaml_defines_four_managed_deployments_without_inline_secrets():
    config = yaml.safe_load((PROJECT_ROOT / "prefect.yaml").read_text())
    PrefectYamlModel.model_validate(config)

    deployments = config["deployments"]
    assert {deployment["entrypoint"] for deployment in deployments} == {
        "prefect_flows.py:recent_sync_flow",
        "prefect_flows.py:new_games_sync_flow",
        "prefect_flows.py:metadata_refresh_flow",
        "prefect_flows.py:recommendation_learning_flow",
    }

    for deployment in deployments:
        assert deployment["work_pool"]["name"] == "default-work-pool"
        env = deployment["work_pool"]["job_variables"]["env"]
        assert "TURSO_TOKEN" not in env
        assert "STEAM_API_KEY" not in env
        assert deployment["concurrency_limit"] == 1
        pip_packages = deployment["work_pool"]["job_variables"]["pip_packages"]
        assert [
            package for package in pip_packages
            if package.startswith("libsql-client")
        ] == ["libsql-client==0.3.1"]


def test_prefect_yaml_uses_reviewed_schedules_and_public_git_source():
    config = yaml.safe_load((PROJECT_ROOT / "prefect.yaml").read_text())
    deployments = {deployment["name"]: deployment for deployment in config["deployments"]}

    assert config["pull"] == [
        {
            "prefect.deployments.steps.git_clone": {
                "repository": "https://github.com/trentbroderick/steam-backlog-sorter.git",
                "branch": "main",
            }
        }
    ]
    assert deployments["daily-recent-games"]["schedules"] == [
        {"cron": "0 6 * * *", "timezone": "America/New_York", "active": True}
    ]
    assert deployments["weekly-new-games"]["schedules"] == [
        {"cron": "30 6 * * 0", "timezone": "America/New_York", "active": True}
    ]
    assert deployments["daily-recommendation-learning"]["schedules"] == [
        {"cron": "20 6 * * *", "timezone": "America/New_York", "active": True}
    ]
    assert deployments["biweekly-metadata-refresh"]["schedules"] == [
        {
            "interval": "P14D",
            "anchor_date": "2026-08-03T07:00:00-04:00",
            "timezone": "America/New_York",
            "active": True,
        }
    ]
