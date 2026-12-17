"""Application configuration, loaded from the environment or backend/.env."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
SOURCE_DIR = BACKEND_DIR.parent
load_dotenv(BACKEND_DIR / ".env", override=False)


@dataclass(frozen=True)
class Settings:
    environment: str
    cors_origins: tuple[str, ...]
    jwt_secret: str | None
    database_path: Path
    log_dir: Path
    runtime_lock_file: Path | None
    web_concurrency: int | None
    uvicorn_workers: int | None
    smtp_host: str
    smtp_port: int
    smtp_security: str
    smtp_username: str
    smtp_password: str
    contact_from: str
    contact_to: str


def _absolute_path(raw: str, name: str) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{name} must be an absolute path")
    return path.resolve()


def _single_worker_count(values: Mapping[str, str], name: str) -> int | None:
    raw = values.get(name)
    if raw is None:
        return None
    try:
        count = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be set to 1") from exc
    if count != 1:
        raise ValueError(f"{name} must be set to 1")
    return count


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    """Validate settings without caching, so tests and optional SMTP can change them."""
    values = os.environ if environ is None else environ
    environment = values.get("CYBERPLATFORM_ENV", "development").strip().lower()
    if environment not in {"development", "staging", "production"}:
        raise ValueError("CYBERPLATFORM_ENV must be development, staging or production")

    cors_raw = values.get("CYBERPLATFORM_CORS_ORIGINS", "http://localhost:5173")
    cors_origins = tuple(
        origin.strip().rstrip("/") for origin in cors_raw.split(",") if origin.strip()
    )
    if not cors_origins:
        raise ValueError("CYBERPLATFORM_CORS_ORIGINS must contain an origin")
    for origin in cors_origins:
        parsed = urlsplit(origin)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("CYBERPLATFORM_CORS_ORIGINS must contain HTTP(S) origins")

    jwt_secret = values.get("CYBERPLATFORM_JWT_SECRET", "").strip() or None
    database_raw = values.get("CYBERPLATFORM_DATABASE_PATH", "").strip()
    database_path = (
        _absolute_path(database_raw, "CYBERPLATFORM_DATABASE_PATH")
        if database_raw
        else BACKEND_DIR / "app.db"
    )
    log_raw = values.get("CYBERPLATFORM_LOG_DIR", "").strip()
    log_dir = (
        _absolute_path(log_raw, "CYBERPLATFORM_LOG_DIR")
        if log_raw
        else BACKEND_DIR / "logs" / "sessions"
    )
    lock_raw = values.get("CYBERPLATFORM_RUNTIME_LOCK_FILE", "").strip()
    runtime_lock_file = (
        _absolute_path(lock_raw, "CYBERPLATFORM_RUNTIME_LOCK_FILE")
        if lock_raw
        else None
    )
    web_concurrency = _single_worker_count(values, "WEB_CONCURRENCY")
    uvicorn_workers = _single_worker_count(values, "UVICORN_WORKERS")

    if environment in {"staging", "production"} and (
        not jwt_secret or len(jwt_secret) < 32
    ):
        raise ValueError(
            "CYBERPLATFORM_JWT_SECRET must have at least 32 characters "
            "in staging and production"
        )
    if environment == "production":
        if "CYBERPLATFORM_CORS_ORIGINS" not in values or any(
            origin == "*" or "localhost" in origin or "127.0.0.1" in origin
            for origin in cors_origins
        ):
            raise ValueError(
                "Production requires explicit public CYBERPLATFORM_CORS_ORIGINS"
            )
        if not database_raw or database_path.is_relative_to(SOURCE_DIR):
            raise ValueError(
                "Production requires CYBERPLATFORM_DATABASE_PATH "
                "outside the source checkout"
            )
        if not log_raw or log_dir.is_relative_to(SOURCE_DIR):
            raise ValueError(
                "Production requires CYBERPLATFORM_LOG_DIR outside the source checkout"
            )
        if runtime_lock_file and runtime_lock_file.is_relative_to(SOURCE_DIR):
            raise ValueError(
                "Production requires CYBERPLATFORM_RUNTIME_LOCK_FILE "
                "outside the source checkout"
            )

    smtp_security = (
        values.get("CYBERPLATFORM_SMTP_SECURITY", "starttls").strip().lower()
    )
    if smtp_security not in {"starttls", "ssl"}:
        raise ValueError("CYBERPLATFORM_SMTP_SECURITY must be starttls or ssl")
    port_raw = values.get(
        "CYBERPLATFORM_SMTP_PORT", "465" if smtp_security == "ssl" else "587"
    )
    try:
        smtp_port = int(port_raw)
    except ValueError as exc:
        raise ValueError("CYBERPLATFORM_SMTP_PORT must be an integer") from exc
    if not 1 <= smtp_port <= 65535:
        raise ValueError("CYBERPLATFORM_SMTP_PORT must be between 1 and 65535")

    return Settings(
        environment=environment,
        cors_origins=cors_origins,
        jwt_secret=jwt_secret,
        database_path=database_path,
        log_dir=log_dir,
        runtime_lock_file=runtime_lock_file,
        web_concurrency=web_concurrency,
        uvicorn_workers=uvicorn_workers,
        smtp_host=values.get("CYBERPLATFORM_SMTP_HOST", "").strip(),
        smtp_port=smtp_port,
        smtp_security=smtp_security,
        smtp_username=values.get("CYBERPLATFORM_SMTP_USERNAME", "").strip(),
        smtp_password=values.get("CYBERPLATFORM_SMTP_PASSWORD", ""),
        contact_from=values.get("CYBERPLATFORM_CONTACT_FROM", "").strip(),
        contact_to=values.get("CYBERPLATFORM_CONTACT_TO", "").strip(),
    )
