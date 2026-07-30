import tomllib
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_libsql_client_is_pinned_to_verified_batch_version():
    config = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text())

    assert "libsql_client==0.3.1" in config["project"]["dependencies"]


def test_pytest_adds_project_root_to_import_path():
    config = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text())

    assert config["tool"]["pytest"]["ini_options"]["pythonpath"] == ["."]
