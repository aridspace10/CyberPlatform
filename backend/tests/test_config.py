from pathlib import Path

import pytest
from config import BACKEND_DIR, SOURCE_DIR, load_settings


def test_local_defaults_are_stable_and_require_no_secrets():
    settings = load_settings({})

    assert settings.environment == "development"
    assert settings.cors_origins == ("http://localhost:5173",)
    assert settings.jwt_secret is None
    assert settings.database_path == BACKEND_DIR / "app.db"
    assert settings.log_dir == BACKEND_DIR / "logs" / "sessions"
    assert settings.runtime_lock_file is None
    assert settings.web_concurrency is None
    assert settings.uvicorn_workers is None
    assert settings.smtp_port == 587


def test_settings_are_loaded_from_a_supplied_environment(tmp_path):
    settings = load_settings(
        {
            "CYBERPLATFORM_ENV": "staging",
            "CYBERPLATFORM_JWT_SECRET": "x" * 32,
            "CYBERPLATFORM_CORS_ORIGINS": "https://one.example, https://two.example/",
            "CYBERPLATFORM_DATABASE_PATH": str(tmp_path / "data.db"),
            "CYBERPLATFORM_LOG_DIR": str(tmp_path / "logs"),
            "CYBERPLATFORM_RUNTIME_LOCK_FILE": str(tmp_path / "game.lock"),
            "WEB_CONCURRENCY": "1",
            "UVICORN_WORKERS": "1",
            "CYBERPLATFORM_SMTP_SECURITY": "ssl",
            "CYBERPLATFORM_SMTP_PORT": "2465",
        }
    )

    assert settings.cors_origins == ("https://one.example", "https://two.example")
    assert settings.database_path == tmp_path / "data.db"
    assert settings.log_dir == tmp_path / "logs"
    assert settings.runtime_lock_file == tmp_path / "game.lock"
    assert settings.web_concurrency == 1
    assert settings.uvicorn_workers == 1
    assert settings.smtp_port == 2465


@pytest.mark.parametrize(
    "override, error",
    [
        ({"CYBERPLATFORM_JWT_SECRET": ""}, "JWT_SECRET"),
        ({"CYBERPLATFORM_CORS_ORIGINS": "http://localhost:5173"}, "CORS_ORIGINS"),
        ({"CYBERPLATFORM_DATABASE_PATH": ""}, "DATABASE_PATH"),
        ({"CYBERPLATFORM_LOG_DIR": ""}, "LOG_DIR"),
    ],
)
def test_production_rejects_missing_or_local_settings(tmp_path, override, error):
    values = _production_values(tmp_path)
    values.update(override)
    with pytest.raises(ValueError, match=error):
        load_settings(values)


def test_production_accepts_persistent_paths_and_public_origin(tmp_path):
    settings = load_settings(_production_values(tmp_path))
    assert settings.environment == "production"
    assert settings.database_path == tmp_path / "data.db"


def test_production_rejects_database_inside_checkout(tmp_path):
    values = _production_values(tmp_path)
    values["CYBERPLATFORM_DATABASE_PATH"] = str(SOURCE_DIR / "app.db")
    with pytest.raises(ValueError, match="DATABASE_PATH"):
        load_settings(values)


def test_production_rejects_runtime_lock_inside_checkout(tmp_path):
    values = _production_values(tmp_path)
    values["CYBERPLATFORM_RUNTIME_LOCK_FILE"] = str(SOURCE_DIR / "game.lock")
    with pytest.raises(ValueError, match="RUNTIME_LOCK_FILE"):
        load_settings(values)


@pytest.mark.parametrize(
    "override, error",
    [
        ({"CYBERPLATFORM_ENV": "live"}, "CYBERPLATFORM_ENV"),
        ({"CYBERPLATFORM_CORS_ORIGINS": "*"}, "CORS_ORIGINS"),
        ({"CYBERPLATFORM_DATABASE_PATH": "relative.db"}, "DATABASE_PATH"),
        ({"CYBERPLATFORM_SMTP_PORT": "0"}, "SMTP_PORT"),
        ({"CYBERPLATFORM_SMTP_SECURITY": "none"}, "SMTP_SECURITY"),
        ({"CYBERPLATFORM_RUNTIME_LOCK_FILE": "relative.lock"}, "RUNTIME_LOCK_FILE"),
        ({"WEB_CONCURRENCY": "2"}, "WEB_CONCURRENCY"),
        ({"UVICORN_WORKERS": "many"}, "UVICORN_WORKERS"),
    ],
)
def test_invalid_settings_fail_with_actionable_name(override, error):
    with pytest.raises(ValueError, match=error):
        load_settings(override)


def _production_values(tmp_path: Path) -> dict[str, str]:
    return {
        "CYBERPLATFORM_ENV": "production",
        "CYBERPLATFORM_JWT_SECRET": "x" * 32,
        "CYBERPLATFORM_CORS_ORIGINS": "https://app.example.com",
        "CYBERPLATFORM_DATABASE_PATH": str(tmp_path / "data.db"),
        "CYBERPLATFORM_LOG_DIR": str(tmp_path / "logs"),
    }
