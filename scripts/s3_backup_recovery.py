"""Recuperacion limitada y determinista de backups PostgreSQL a S3."""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any

DUMP_NAME_RE = re.compile(r"^turnobot-pg-\d{8}-\d{6}\.dump$")
DEFAULT_STATE_DIR = Path("/home/ubuntu/turnobot/state/s3_backup_uploads")
DEFAULT_BACKUPS_DIR = Path("/home/ubuntu/turnobot/backups_pg")
DEFAULT_UPLOADER = Path(__file__).with_name("upload_s3_backup.py")
MIN_BACKUP_BYTES = 1024
MIN_AGE_SECONDS = 600
MAX_PER_RUN = 3
MAX_FAILURE_ATTEMPTS = 3
DEEP_CHECK_HORIZON_SECONDS = 36 * 3600
EXIT_ALREADY_OK = 9
EXIT_LOCK_BUSY = 75


def load_uploader(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("turnobot_uploader", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"No se pudo cargar uploader: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["turnobot_uploader"] = module
    spec.loader.exec_module(module)
    return module


def sanitize_token(value: object) -> str:
    token = re.sub(r"[^A-Za-z0-9_.:-]", "_", str(value))
    return token[:80] or "unknown"


def discovery_candidates(backups_dir: Path) -> list[Path]:
    if not backups_dir.is_dir() or backups_dir.is_symlink():
        return []
    candidates: list[Path] = []
    for path in backups_dir.iterdir():
        if path.is_symlink() or not path.is_file():
            continue
        if not DUMP_NAME_RE.fullmatch(path.name):
            continue
        if path.stat().st_size < MIN_BACKUP_BYTES:
            continue
        candidates.append(path)
    return sorted(candidates, key=lambda item: item.name)


def evidence_path_for(state_dir: Path, dump_path: Path) -> Path:
    return state_dir / f"{dump_path.name}.deepchecked"


def read_evidence(path: Path, expected_sha: str, expected_size: int) -> dict[str, Any] | None:
    if not path.is_file() or path.is_symlink():
        return None
    parts = path.read_text(encoding="utf-8", errors="replace").strip().split()
    if len(parts) != 8 or parts[0] != "v2" or parts[1] != path.name.split(".deepchecked")[0]:
        return None
    if parts[3] != expected_sha or int(parts[4]) != expected_size:
        return None
    return {
        "epoch": int(parts[2]),
        "state": parts[5],
        "reason": parts[6],
        "next_retry_epoch": int(parts[7]),
    }


def write_evidence(
    path: Path,
    dump_path: Path,
    epoch: int,
    checksum: str,
    size: int,
    state: str,
    reason: str,
    next_retry_epoch: int,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{epoch}.tmp")
    tmp.write_text(
        f"v2 {dump_path.name} {epoch} {checksum} {size} {state} "
        f"{sanitize_token(reason)} {next_retry_epoch}\n",
        encoding="utf-8",
    )
    tmp.chmod(0o600)
    tmp.replace(path)


def failure_path_for(state_dir: Path, dump_path: Path) -> Path:
    return state_dir / f"{dump_path.name}.failed"


def read_failure(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Archivo de fallo invalido: {path}")
    parts = path.read_text(encoding="utf-8", errors="replace").strip().split()
    if len(parts) != 5 or parts[0] != "v2":
        raise ValueError(f"Archivo de fallo corrupto: {path}")
    return {
        "count": int(parts[1]),
        "last_epoch": int(parts[2]),
        "reason": parts[3],
        "next_retry_epoch": int(parts[4]),
    }


def write_failure(path: Path, epoch: int, count: int, reason: str, next_retry_epoch: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{epoch}.tmp")
    tmp.write_text(
        f"v2 {count} {epoch} {sanitize_token(reason)} {next_retry_epoch}\n", encoding="utf-8"
    )
    tmp.chmod(0o600)
    tmp.replace(path)


def clear_failure(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        return


def deep_check(
    uploader: ModuleType,
    client: Any,
    dump_path: Path,
    state_dir: Path,
    checksum: str,
    size: int,
    now: int,
) -> str:
    evidence = evidence_path_for(state_dir, dump_path)
    fresh = read_evidence(evidence, checksum, size)
    if fresh and fresh["state"] == "OK" and now - fresh["epoch"] <= DEEP_CHECK_HORIZON_SECONDS:
        return "ok"

    dump_key = uploader.remote_key_for(dump_path)
    sidecar_key = f"{dump_key}.sha256"
    try:
        with tempfile.TemporaryDirectory(prefix="s3_backup_deepcheck_") as tmp:
            tmp_dir = Path(tmp)
            downloaded = tmp_dir / dump_path.name
            downloaded_side = tmp_dir / f"{dump_path.name}.sha256"
            uploader.download_object(client, dump_key, downloaded)
            uploader.download_object(client, sidecar_key, downloaded_side)
            if downloaded.stat().st_size != size:
                raise RuntimeError("tamano_remoto")
            remote_sha = uploader.sha256_file(downloaded)
            if remote_sha != checksum:
                raise RuntimeError("sha256_remoto")
            side_hash = (
                downloaded_side.read_text(encoding="utf-8", errors="replace")
                .strip()
                .split()[0]
                .lower()
            )
            if side_hash != checksum:
                raise RuntimeError("sidecar_remoto")
            uploader.run_pg_restore_list(downloaded)
    except Exception as exc:
        write_evidence(
            evidence, dump_path, now, checksum, size, "FAIL", type(exc).__name__, now + 900
        )
        return "fail"

    write_evidence(evidence, dump_path, now, checksum, size, "OK", "verified", now)
    return "ok"


def run_uploader(uploader_path: Path, dump_path: Path, state_dir: Path) -> int:
    result = subprocess.run(
        [
            sys.executable,
            str(uploader_path),
            "--mode",
            "recover",
            "--dump",
            str(dump_path),
            "--state-dir",
            str(state_dir),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=3600,
    )
    if result.stdout:
        print(result.stdout.rstrip(), flush=True)
    if result.stderr:
        print(result.stderr.rstrip(), file=sys.stderr, flush=True)
    return result.returncode


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Recupera backups S3 pendientes o incompletos.")
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    parser.add_argument("--backups-dir", type=Path, default=DEFAULT_BACKUPS_DIR)
    parser.add_argument("--uploader", type=Path, default=DEFAULT_UPLOADER)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    state_dir: Path = args.state_dir
    backups_dir: Path = args.backups_dir
    uploader_path: Path = args.uploader

    try:
        uploader = load_uploader(uploader_path)
        client = uploader.s3_client()
    except Exception as exc:
        print(f"S3_RECOVERY_CONFIG_ERROR {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 10

    now = int(dt.datetime.now(dt.UTC).timestamp())
    processed = 0
    for dump_path in discovery_candidates(backups_dir):
        if processed >= MAX_PER_RUN:
            break
        age = now - int(dump_path.stat().st_mtime)
        if age < MIN_AGE_SECONDS:
            print(f"S3_RECOVERY_SKIP reason=too_recent dump={dump_path}", flush=True)
            continue

        failed_path = failure_path_for(state_dir, dump_path)
        try:
            failure = read_failure(failed_path)
        except ValueError as exc:
            print(f"S3_RECOVERY_FATAL {exc}", file=sys.stderr, flush=True)
            continue
        if failure and now < failure["next_retry_epoch"]:
            print(f"S3_RECOVERY_DEFER reason={failure['reason']} dump={dump_path}", flush=True)
            continue

        marker = uploader.marker_path_for(state_dir, dump_path)
        marker_valid = (
            uploader.validate_marker_file(marker, dump_path) if marker.exists() else False
        )
        checksum = uploader.sha256_file(dump_path)
        size = dump_path.stat().st_size

        if marker_valid:
            outcome = deep_check(uploader, client, dump_path, state_dir, checksum, size, now)
            if outcome == "ok":
                clear_failure(failed_path)
                continue

        code = run_uploader(uploader_path, dump_path, state_dir)
        processed += 1
        if code in (0, EXIT_ALREADY_OK):
            clear_failure(failed_path)
            print(f"S3_RECOVERY_OK rc={code} dump={dump_path}", flush=True)
            continue
        if code == EXIT_LOCK_BUSY:
            count = failure["count"] if failure else 0
            write_failure(failed_path, now, count, "LOCK_BUSY", now + 900)
            print(f"S3_RECOVERY_DEFER reason=LOCK_BUSY dump={dump_path}", flush=True)
            continue
        count = (failure["count"] if failure else 0) + 1
        write_failure(failed_path, now, count, f"RC_{code}", now + 900 * (2 ** (count - 1)))
        print(
            f"S3_RECOVERY_FAILED rc={code} count={count} dump={dump_path}",
            file=sys.stderr,
            flush=True,
        )

    print(f"S3_RECOVERY_DONE processed={processed} max={MAX_PER_RUN}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
