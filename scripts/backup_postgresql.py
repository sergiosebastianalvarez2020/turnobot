"""Backup PostgreSQL mediante pg_dump.

Usa el cliente nativo de PostgreSQL para producir un archivo custom, comprimido y
restaurable con pg_restore. Se evita incluir credenciales en la línea de comandos
porque la contraseña se inyecta en el entorno del proceso mediante variables
libpq (PGPASSWORD, PGHOST, PGPORT, PGDATABASE, PGUSER).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlparse

from database.pg_pool import normalize_database_url

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BACKUPS_DIR = PROJECT_ROOT / "backups_pg"
MIN_BACKUP_BYTES = 1024
RUNTIME_DIR = Path("/run/turnobot-backup")
CURRENT_RUN_ID_PATH = RUNTIME_DIR / "current_run_id"
UUID4_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def build_pg_env(url: str) -> dict[str, str]:
    """Construye el entorno libpq necesario para ejecutar pg_dump/pg_restore."""
    normalized = normalize_database_url(url)
    if not normalized or not normalized.startswith(("postgresql://", "postgres://")):
        raise ValueError("DATABASE_URL no es una URL PostgreSQL válida")

    parsed = urlparse(normalized)
    username = parsed.username or "turnobot"
    password = parsed.password or ""
    host = parsed.hostname or "localhost"
    port = str(parsed.port or 5432)
    database = (parsed.path or "/").lstrip("/") or "postgres"

    env = os.environ.copy()
    env["PGHOST"] = host
    env["PGPORT"] = port
    env["PGDATABASE"] = database
    env["PGUSER"] = username
    if password:
        env["PGPASSWORD"] = password
    return env


def sanitize_pg_env(env: dict[str, str]) -> dict[str, str]:
    """Mascara los secretos antes de mostrarlos en logs o errores."""
    sanitized = dict(env)
    if "PGPASSWORD" in sanitized:
        sanitized["PGPASSWORD"] = "***"
    return sanitized


def get_database_url() -> str:
    """Devuelve la URL PostgreSQL normalizada desde el entorno."""
    url = os.environ.get("DATABASE_URL") or os.environ.get("TURNOBOT_PG_URL")
    if not url:
        raise ValueError("DATABASE_URL o TURNOBOT_PG_URL debe estar configurada")
    normalized = normalize_database_url(url)
    if not normalized or not normalized.startswith(("postgresql://", "postgres://")):
        raise ValueError("DATABASE_URL no es una URL PostgreSQL válida")
    return normalized


def build_pg_dump_command(url: str, destination: Path | str) -> list[str]:
    """Construye el comando de pg_dump con formato custom y compresión."""
    normalized = normalize_database_url(url) or ""
    parsed = urlparse(normalized)
    username = parsed.username or "turnobot"
    host = parsed.hostname or "localhost"
    port = parsed.port or 5432
    database = (parsed.path or "/").lstrip("/") or "postgres"
    dsn_without_password = f"postgresql://{username}@{host}:{port}/{database}"
    destination_path = str(Path(destination)).replace("\\", "/")
    return [
        "pg_dump",
        "--format=c",
        "--compress=9",
        f"--dbname={dsn_without_password}",
        f"--file={destination_path}",
    ]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_text(path: Path, content: str) -> None:
    if path.parent.is_symlink():
        raise ValueError(f"Directorio symlink no permitido: {path.parent}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def invalidate_current_run_id() -> None:
    if not RUNTIME_DIR.is_dir() or RUNTIME_DIR.is_symlink():
        return
    try:
        CURRENT_RUN_ID_PATH.unlink()
    except FileNotFoundError:
        return


def unit_is_active(run_id: str) -> bool:
    if not UUID4_RE.fullmatch(run_id):
        return True
    result = subprocess.run(
        ["systemctl", "is-active", "--quiet", f"turnobot-backup-s3@{run_id}.service"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    return result.returncode == 0


def cleanup_runtime_files(run_id: str, now: float) -> None:
    if not RUNTIME_DIR.is_dir() or RUNTIME_DIR.is_symlink():
        return
    for pointer in RUNTIME_DIR.glob("backup.*.ptr"):
        if pointer.is_symlink() or not pointer.is_file():
            continue
        candidate = pointer.name[len("backup.") : -len(".ptr")]
        if candidate == run_id:
            continue
        try:
            age = now - pointer.stat().st_mtime
        except OSError:
            continue
        if age <= 86400 or unit_is_active(candidate):
            continue
        try:
            pointer.unlink()
        except OSError:
            pass
    for tmp in RUNTIME_DIR.glob(".*.tmp"):
        if tmp.is_symlink() or not tmp.is_file():
            continue
        try:
            age = now - tmp.stat().st_mtime
        except OSError:
            continue
        if age > 3600:
            try:
                tmp.unlink()
            except OSError:
                pass


def prepare_s3_handoff(dump_path: Path) -> None:
    if not RUNTIME_DIR.is_dir() or RUNTIME_DIR.is_symlink():
        return
    run_id = str(uuid.uuid4())
    now = dt.datetime.now(dt.UTC).timestamp()
    invalidate_current_run_id()
    cleanup_runtime_files(run_id, now)
    checksum = sha256_file(dump_path)
    pointer = {
        "run_id": run_id,
        "dump_path": str(dump_path.resolve()),
        "checksum": checksum,
        "created_epoch": int(now),
        "state": "ready",
    }
    pointer_path = RUNTIME_DIR / f"backup.{run_id}.ptr"
    atomic_write_text(pointer_path, json.dumps(pointer, sort_keys=True) + "\n")
    atomic_write_text(CURRENT_RUN_ID_PATH, run_id + "\n")
    print(f"S3_HANDOFF_READY {run_id} {pointer_path}", flush=True)


def backup_database(destination: str | Path | None = None, *, prepare_upload: bool = True) -> Path:
    """Crea un backup PostgreSQL valido con pg_dump y comprime el artefacto."""
    url = get_database_url()
    backup_dir = Path(destination) if destination else DEFAULT_BACKUPS_DIR
    backup_dir.mkdir(parents=True, exist_ok=True)

    if shutil.which("pg_dump") is None:
        raise FileNotFoundError("pg_dump no está disponible en PATH")

    timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = backup_dir / f"turnobot-pg-{timestamp}.dump"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    try:
        descriptor = os.open(target, flags, 0o666)
    except FileExistsError as exc:
        raise FileExistsError(
            f"Ya existe un backup PostgreSQL con el identificador {target.name}; "
            "se rechaza sobrescribirlo"
        ) from exc
    try:
        reservation_stat = os.fstat(descriptor)
    finally:
        os.close(descriptor)

    try:
        env = build_pg_env(url)
        cmd = build_pg_dump_command(url, target)
        result = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            stderr = (result.stderr or result.stdout or "pg_dump falló").strip()
            raise RuntimeError(f"pg_dump falló: {stderr}")

        if not target.exists():
            raise FileNotFoundError(f"No se generó el backup: {target}")

        file_size = target.stat().st_size
        if file_size < MIN_BACKUP_BYTES:
            raise RuntimeError(
                f"El backup parece demasiado pequeño para ser válido ({file_size} bytes): {target}"
            )
    except BaseException:
        try:
            current_stat = target.lstat()
            if (
                current_stat.st_dev == reservation_stat.st_dev
                and current_stat.st_ino == reservation_stat.st_ino
            ):
                target.unlink()
        except FileNotFoundError:
            pass
        raise

    print(f"Backup creado: {target}")
    print(f"Tamaño: {file_size} bytes ({file_size / 1024:.1f} KB)")
    print(f"Base: {Path(urlparse(url).path).name or 'postgres'}")
    print("Formato: custom (pg_dump -Fc)")

    if prepare_upload:
        try:
            prepare_s3_handoff(target)
        except Exception as exc:
            print(f"WARNING: handoff S3 no disponible: {exc}", file=sys.stderr, flush=True)
    return target


if __name__ == "__main__":
    try:
        backup_database()
    except Exception as exc:  # pragma: no cover - CLI failure path
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
