"""Lightweight multiprocessing targets for media-lock tests."""

from __future__ import annotations

import os
import sys
import time
from contextlib import suppress
from pathlib import Path

from application.media_lock import (
    MediaLockError,
    exclusive_media_lock,
    media_lock_path,
    shared_media_write_lock,
)


def hold_shared_lock(media_dir: str, started, release) -> None:
    with shared_media_write_lock(media_dir):
        started.set()
        if not release.wait(90):
            raise TimeoutError("el test no liberó el lector")


def attempt_then_hold_shared_lock(media_dir: str, attempted, started, release) -> None:
    attempted.set()
    hold_shared_lock(media_dir, started, release)


def hold_shared_lock_until_file(media_dir: str, started_path: str, release_path: str) -> None:
    with shared_media_write_lock(media_dir):
        started_path_obj = Path(started_path)
        content = f"{os.getpid()}|{media_lock_path(media_dir)}"
        started_dir = started_path_obj.parent
        started_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = started_dir / f".{started_path_obj.name}.{os.getpid()}.tmp"
        try:
            tmp_path.write_text(content, encoding="utf-8")
            os.replace(tmp_path, started_path_obj)
        except BaseException:
            with suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            raise
        deadline = time.monotonic() + 90
        while not Path(release_path).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not Path(release_path).exists():
            raise TimeoutError("el test no liberó el lector")


def exit_while_holding_shared_lock(media_dir: str, started, release) -> None:
    with shared_media_write_lock(media_dir):
        started.set()
        if not release.wait(5):
            raise TimeoutError("el test no confirmó el cierre inesperado")
        os._exit(23)


def attempt_exclusive_lock(
    media_dir: str, timeout_seconds: float | None, attempted, acquired, timed_out
) -> None:
    attempted.set()
    try:
        with exclusive_media_lock(media_dir, timeout_seconds=timeout_seconds):
            acquired.set()
    except MediaLockError as exc:
        if "Timeout de " not in str(exc):
            raise
        timed_out.set()


def attempt_shared_lock(media_dir: str, attempted, acquired, timed_out) -> None:
    attempted.set()
    try:
        with shared_media_write_lock(media_dir):
            acquired.set()
    except MediaLockError as exc:
        if "Timeout de " not in str(exc):
            raise
        timed_out.set()


if __name__ == "__main__":
    if len(sys.argv) != 5 or sys.argv[1] != "hold-shared":
        raise SystemExit("Uso: media_lock_worker.py hold-shared MEDIA STARTED RELEASE")
    hold_shared_lock_until_file(sys.argv[2], sys.argv[3], sys.argv[4])
