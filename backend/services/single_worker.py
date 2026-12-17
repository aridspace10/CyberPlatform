"""Keep process-local game runtimes on one backend worker per deployment."""

import os
from contextlib import contextmanager
from pathlib import Path

from config import Settings, load_settings
from db.session import engine


def _runtime_lock_path(settings: Settings) -> Path:
    if settings.runtime_lock_file:
        return settings.runtime_lock_file
    if engine.dialect.name == "sqlite" and engine.url.database:
        return Path(engine.url.database).resolve().with_suffix(".runtime.lock")
    raise RuntimeError(
        "Set CYBERPLATFORM_RUNTIME_LOCK_FILE on shared persistent storage "
        "to enforce the single-worker game runtime."
    )


@contextmanager
def single_game_worker():
    """Hold a process lock for the full ASGI lifespan."""
    settings = load_settings()
    path = _runtime_lock_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock_file:
        lock_file.seek(0)
        lock_file.write(b"\0")
        lock_file.flush()
        lock_file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(
                f"Another backend worker owns the game runtime lock at {path}. "
                "Run exactly one worker and one backend instance."
            ) from exc
        try:
            yield
        finally:
            if os.name == "nt":
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
