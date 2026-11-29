"""Sube un backup PostgreSQL a S3 y verifica la copia remota.

Modos:
    --mode new      subida inicial ligada a un puntero y run_id
    --mode repair   reparacion de un par ya publicado o incompleto
    --mode recover  modo usado por recovery; la decision remota sigue siendo explicita

Autenticación exclusivamente por instance profile IAM (sin claves estáticas).
Bucket y región fijos para DR: us-east-2.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import boto3  # type: ignore[import-untyped]
from boto3.s3.transfer import TransferConfig  # type: ignore[import-untyped]
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.exceptions import (  # type: ignore[import-untyped]
    ClientError,
    ConnectionClosedError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)
from botocore.exceptions import ConnectionError as BotocoreConnectionError

BUCKET = "turnobot-backups-528120377808-us-east-2-an"
REGION = "us-east-2"
MIN_BACKUP_BYTES = 1024
MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 1.0
DUMP_NAME_RE = re.compile(r"^turnobot-pg-\d{8}-\d{6}\.dump$")
UUID4_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
CHUNK_SIZE = 1024 * 1024
MULTIPART_THRESHOLD = 64 * 1024 * 1024
MULTIPART_CHUNKSIZE = 16 * 1024 * 1024
MAX_UPLOAD_CONCURRENCY = 4
DEFAULT_STATE_DIR = Path("/home/ubuntu/turnobot/state/s3_backup_uploads")
SHA256_HEX_LEN = 64
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
DEEP_CHECK_HORIZON_SECONDS = 36 * 3600

EXIT_OK = 0
EXIT_UNEXPECTED = 1
EXIT_USAGE = 2
EXIT_FILE_INVALID = 3
EXIT_PG_RESTORE = 4
EXIT_CHECKSUM = 5
EXIT_UPLOAD = 6
EXIT_REMOTE_VERIFY = 7
EXIT_STATE = 8
EXIT_ALREADY_OK = 9
EXIT_CONFIG = 10
EXIT_INVALID_STATE = 11
EXIT_LOCAL_REPAIR = 12
EXIT_UNKNOWN = 16
EXIT_LOCK_BUSY = 75
LOCK_PATH = "/run/lock/turnobot-s3-upload.lock"

UPLOAD_CONFIG = TransferConfig(
    multipart_threshold=MULTIPART_THRESHOLD,
    multipart_chunksize=MULTIPART_CHUNKSIZE,
    max_concurrency=MAX_UPLOAD_CONCURRENCY,
    use_threads=True,
)

RETRYABLE_ERROR_CODES = {
    "SlowDown",
    "ServiceUnavailable",
    "InternalError",
    "RequestTimeout",
    "Throttling",
    "ThrottlingException",
    "RequestThrottled",
    "TooManyRequests",
}


class UploadLockBusy(RuntimeError):
    """Otra instancia ya tiene el lock exclusivo de subida."""


class Decision(StrEnum):
    NEW_UPLOAD = "NEW_UPLOAD"
    ALREADY_OK = "ALREADY_OK"
    REPAIR_REQUIRED = "REPAIR_REQUIRED"
    ACCESS_DENIED = "ACCESS_DENIED"
    REMOTE_STATUS_UNKNOWN = "REMOTE_STATUS_UNKNOWN"
    TRANSIENT_ERROR = "TRANSIENT_ERROR"
    LOCAL_INVALID = "LOCAL_INVALID"
    LOCK_BUSY = "LOCK_BUSY"


@dataclass(frozen=True)
class DecisionInfo:
    decision: Decision
    reason: str
    dump_status: str = ""
    sidecar_status: str = ""


@dataclass(frozen=True)
class PointerInfo:
    run_id: str
    dump_path: Path
    checksum: str
    created_epoch: int


@contextmanager
def upload_lock(lock_path: str = LOCK_PATH) -> Iterator[None]:
    """Mantiene un lock flock exclusivo no bloqueante durante toda la subida."""
    try:
        fcntl: Any = importlib.import_module("fcntl")
    except ImportError as exc:
        raise RuntimeError("fcntl no disponible: el lock S3 requiere Linux") from exc
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o666)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise UploadLockBusy(f"lock ocupado: {lock_path}") from exc
        yield
    finally:
        os.close(fd)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def is_valid_sha256_hex(value: str) -> bool:
    """Validate that a string is exactly 64 hexadecimal characters (SHA-256)."""
    return bool(SHA256_HEX_RE.fullmatch(value))


def expected_marker_uri(key: str) -> str:
    """Generate the expected S3 URI for a marker."""
    return f"s3://{BUCKET}/{key}"


def validate_dump_path(path_str: str | Path) -> Path:
    path = Path(path_str)
    if not path.exists():
        raise FileNotFoundError(f"Archivo no encontrado: {path}")
    if path.is_symlink():
        raise ValueError(f"Se rechaza archivo simbólico: {path}")
    if not path.is_file():
        raise ValueError(f"No es un archivo regular: {path}")
    if not DUMP_NAME_RE.match(path.name):
        raise ValueError(
            f"Nombre de dump inválido (se espera turnobot-pg-YYYYMMDD-HHMMSS.dump): {path.name}"
        )
    size = path.stat().st_size
    if size <= 0:
        raise ValueError(f"Backup vacío: {path}")
    if size < MIN_BACKUP_BYTES:
        raise ValueError(f"Backup demasiado pequeño ({size} bytes): {path}")
    return path


def validate_pointer(pointer_path: Path, expect_run_id: str) -> PointerInfo:
    if not UUID4_RE.fullmatch(expect_run_id):
        raise ValueError(f"run_id inválido: {expect_run_id}")
    if not pointer_path.exists():
        raise FileNotFoundError(f"Puntero no encontrado: {pointer_path}")
    if pointer_path.is_symlink() or not pointer_path.is_file():
        raise ValueError(f"Puntero no regular: {pointer_path}")
    if pointer_path.stat().st_size > 4096:
        raise ValueError(f"Puntero demasiado grande: {pointer_path}")
    data = json.loads(pointer_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Puntero no es un objeto JSON")
    run_id = str(data.get("run_id", ""))
    if run_id != expect_run_id or not UUID4_RE.fullmatch(run_id):
        raise ValueError(f"run_id del puntero no coincide: {run_id!r}")
    if pointer_path.name != f"backup.{run_id}.ptr":
        raise ValueError(f"Nombre de puntero inconsistente: {pointer_path.name}")
    if data.get("state") != "ready":
        raise ValueError(f"Estado de puntero inválido: {data.get('state')!r}")
    dump_path = validate_dump_path(str(data.get("dump_path", "")))
    checksum = str(data.get("checksum", "")).lower()
    if not is_valid_sha256_hex(checksum):
        raise ValueError("Checksum del puntero inválido")
    if sha256_file(dump_path) != checksum:
        raise ValueError("Checksum del puntero no coincide con el dump")
    created_epoch = int(data.get("created_epoch", 0))
    if created_epoch <= 0:
        raise ValueError("created_epoch del puntero inválido")
    return PointerInfo(run_id, dump_path, checksum, created_epoch)


def run_pg_restore_list(path: Path) -> None:
    if shutil.which("pg_restore") is None:
        raise FileNotFoundError("pg_restore no está disponible en PATH")
    result = subprocess.run(
        ["pg_restore", "--list", str(path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if result.returncode != 0:
        stderr = (result.stderr or result.stdout or "pg_restore --list falló").strip()
        raise RuntimeError(f"pg_restore --list falló: {stderr[:500]}")


def write_sidecar_atomic(dump_path: Path, checksum: str) -> Path:
    sidecar = Path(f"{dump_path}.sha256")
    expected_line = f"{checksum}  {dump_path.name}\n"
    if sidecar.exists():
        existing = sidecar.read_text(encoding="utf-8", errors="replace").strip()
        existing_hash = existing.split()[0].lower() if existing else ""
        if existing_hash != checksum:
            raise ValueError(
                f"Sidecar existente con checksum distinto y no se sobrescribe: {sidecar}"
            )
        return sidecar
    tmp = sidecar.with_name(f".{sidecar.name}.{os.getpid()}.tmp")
    tmp.write_text(expected_line, encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, sidecar)
    return sidecar


def remote_key_for(dump_path: Path) -> str:
    stamp = dt.datetime.strptime(dump_path.stem.split("turnobot-pg-", 1)[1], "%Y%m%d-%H%M%S")
    return f"postgres/{stamp:%Y}/{stamp:%m}/{dump_path.name}"


def marker_path_for(state_dir: Path, dump_path: Path) -> Path:
    return state_dir / f"{dump_path.name}.uploaded"


def is_upload_done(state_dir: Path, dump_path: Path) -> bool:
    marker = marker_path_for(state_dir, dump_path)
    return validate_marker_file(marker, dump_path)


def validate_marker_file(marker_path: Path, dump_path: Path) -> bool:
    """Validate a marker file directly by path."""
    if not marker_path.is_file() or marker_path.is_symlink():
        return False
    try:
        content = marker_path.read_text(encoding="utf-8", errors="replace").strip()
        parts = content.split()
        if len(parts) != 2:
            return False
        sha256, s3_uri = parts
        if not is_valid_sha256_hex(sha256):
            return False
        expected_key = remote_key_for(dump_path)
        if s3_uri != expected_marker_uri(expected_key):
            return False
        local_sha = sha256_file(dump_path)
        if local_sha != sha256:
            return False
        return True
    except Exception:
        return False


def mark_uploaded(state_dir: Path, dump_path: Path, checksum: str, key: str) -> Path:
    if not is_valid_sha256_hex(checksum):
        raise ValueError(f"Checksum inválido (debe ser 64 caracteres hexadecimales): {checksum}")
    if key != remote_key_for(dump_path):
        raise ValueError(f"Clave no coincide con la esperada para el dump: {key}")
    state_dir.mkdir(parents=True, exist_ok=True)
    marker = marker_path_for(state_dir, dump_path)
    tmp = state_dir / f".{marker.name}.{os.getpid()}.tmp"
    s3_uri = expected_marker_uri(key)
    tmp.write_text(f"{checksum}  {s3_uri}\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, marker)
    return marker


def is_retryable(exc: Exception) -> bool:
    if isinstance(
        exc,
        (
            EndpointConnectionError,
            ConnectTimeoutError,
            ConnectionClosedError,
            ReadTimeoutError,
            BotocoreConnectionError,
        ),
    ):
        return True
    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", ""))
        status = int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) or 0)
        if code in RETRYABLE_ERROR_CODES:
            return True
        if status in (429, 500, 502, 503, 504):
            return True
        return False
    return False


def error_code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def error_status(exc: ClientError) -> int:
    return int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) or 0)


def retry_call(label: str, func, *args, **kwargs):
    last_exc: Exception | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return func(*args, **kwargs)
        except (
            ClientError,
            EndpointConnectionError,
            ConnectTimeoutError,
            ConnectionClosedError,
            ReadTimeoutError,
            BotocoreConnectionError,
        ) as exc:
            last_exc = exc
            if not is_retryable(exc) or attempt >= MAX_ATTEMPTS:
                print(
                    f"S3_ERROR {label} intento={attempt}: {type(exc).__name__}: {exc}", flush=True
                )
                raise
            delay = BACKOFF_BASE_SECONDS * (2 ** (attempt - 1))
            print(
                f"S3_RETRY {label} intento={attempt}/{MAX_ATTEMPTS} espera={delay:.1f}s "
                f"error={type(exc).__name__}",
                flush=True,
            )
            time.sleep(delay)
    if last_exc:
        raise last_exc
    raise RuntimeError(f"retry_call sin ejecución: {label}")


def s3_client():
    config = Config(
        region_name=REGION,
        retries={"max_attempts": 1, "mode": "standard"},
        connect_timeout=10,
        read_timeout=60,
    )
    return boto3.client("s3", config=config)


def upload_object(
    client, local: Path, key: str, metadata: dict[str, str] | None, content_type: str
) -> None:
    extra_args = {"Metadata": metadata or {}, "ContentType": content_type}
    retry_call(
        f"upload:{key}",
        client.upload_file,
        str(local),
        BUCKET,
        key,
        ExtraArgs=extra_args,
        Config=UPLOAD_CONFIG,
    )


def head_object(client, key: str) -> dict:
    return retry_call("head", client.head_object, Bucket=BUCKET, Key=key)


def download_object(client, key: str, dest: Path) -> None:
    def _dl():
        client.download_file(BUCKET, key, str(dest))

    retry_call(f"get:{key}", _dl)


def head_status(client, key: str) -> tuple[str, dict[str, Any] | None, str]:
    try:
        return "present", head_object(client, key), ""
    except ClientError as exc:
        code = error_code(exc)
        status = error_status(exc)
        if status == 404 or code in {"404", "NoSuchKey", "NotFound"}:
            return "missing", None, code or "404"
        if status == 403 or code in {"403", "AccessDenied", "Forbidden"}:
            return "access_denied", None, code or "403"
        if is_retryable(exc):
            return "transient", None, code or f"http_{status}"
        return "unknown", None, code or f"http_{status}"
    except (
        EndpointConnectionError,
        ConnectTimeoutError,
        ConnectionClosedError,
        ReadTimeoutError,
        BotocoreConnectionError,
    ) as exc:
        return "transient", None, type(exc).__name__
    except Exception as exc:
        return "unknown", None, type(exc).__name__


def classify_remote(
    client, dump_path: Path, sidecar_path: Path, local_sha: str, local_size: int, state_dir: Path
) -> DecisionInfo:
    marker = marker_path_for(state_dir, dump_path)
    marker_present = marker.exists() and not marker.is_symlink()
    marker_valid = validate_marker_file(marker, dump_path) if marker_present else False
    if marker_present and not marker_valid:
        return DecisionInfo(Decision.LOCAL_INVALID, "marker_local_invalido")

    dump_key = remote_key_for(dump_path)
    sidecar_key = f"{dump_key}.sha256"
    dump_status, dump_head, dump_reason = head_status(client, dump_key)
    sidecar_status, side_head, side_reason = head_status(client, sidecar_key)
    for status, reason in ((dump_status, dump_reason), (sidecar_status, side_reason)):
        if status == "access_denied":
            return DecisionInfo(Decision.ACCESS_DENIED, reason, dump_status, sidecar_status)
        if status == "transient":
            return DecisionInfo(Decision.TRANSIENT_ERROR, reason, dump_status, sidecar_status)
        if status == "unknown":
            return DecisionInfo(Decision.REMOTE_STATUS_UNKNOWN, reason, dump_status, sidecar_status)

    if not marker_valid:
        if dump_status == "present" or sidecar_status == "present":
            return DecisionInfo(
                Decision.REPAIR_REQUIRED, "objeto_sin_marcador", dump_status, sidecar_status
            )
        return DecisionInfo(Decision.NEW_UPLOAD, "ambos_ausentes", dump_status, sidecar_status)

    assert dump_head is not None and side_head is not None
    errors: list[str] = []
    if int(dump_head.get("ContentLength", -1)) != local_size:
        errors.append("tamano_dump")
    if int(side_head.get("ContentLength", -1)) != sidecar_path.stat().st_size:
        errors.append("tamano_sidecar")
    if str((dump_head.get("Metadata") or {}).get("sha256", "")).lower() != local_sha:
        errors.append("metadata_sha256")
    if errors:
        return DecisionInfo(Decision.REPAIR_REQUIRED, ",".join(errors), dump_status, sidecar_status)

    return DecisionInfo(Decision.ALREADY_OK, "verificado", dump_status, sidecar_status)


def verify_remote(
    client,
    dump_path: Path,
    dump_key: str,
    sidecar_path: Path,
    sidecar_key: str,
    local_sha: str,
    local_size: int,
) -> None:
    errors: list[str] = []

    dump_head = head_object(client, dump_key)
    remote_dump_size = int(dump_head["ContentLength"])
    if remote_dump_size != local_size:
        errors.append(f"ContentLength dump remoto={remote_dump_size} local={local_size}")

    side_head = head_object(client, sidecar_key)
    remote_side_size = int(side_head["ContentLength"])
    local_side_size = sidecar_path.stat().st_size
    if remote_side_size != local_side_size:
        errors.append(f"ContentLength sidecar remoto={remote_side_size} local={local_side_size}")

    meta_sha = str((dump_head.get("Metadata") or {}).get("sha256", "")).lower()
    if meta_sha != local_sha:
        errors.append(f"metadata sha256 remota no coincide: {meta_sha!r}")

    with tempfile.TemporaryDirectory(prefix="s3_backup_verify_") as tmp:
        tmp_dir = Path(tmp)
        downloaded_dump = tmp_dir / dump_path.name
        downloaded_side = tmp_dir / f"{dump_path.name}.sha256"
        download_object(client, dump_key, downloaded_dump)
        download_object(client, sidecar_key, downloaded_side)

        if downloaded_dump.stat().st_size != local_size:
            errors.append("tamaño de dump descargado distinto")

        remote_sha = sha256_file(downloaded_dump)
        if remote_sha != local_sha:
            errors.append(f"SHA-256 dump descargado {remote_sha} != local {local_sha}")

        side_text = downloaded_side.read_text(encoding="utf-8", errors="replace").strip()
        side_hash = side_text.split()[0].lower() if side_text else ""
        if side_hash != local_sha:
            errors.append(f"sidecar remoto hash {side_hash!r} != {local_sha}")

        try:
            run_pg_restore_list(downloaded_dump)
        except Exception as exc:
            errors.append(f"pg_restore --list remoto: {exc}")

    if errors:
        for err in errors:
            print(f"REMOTE_VERIFY_FAIL {err}", flush=True)
        raise RuntimeError("verificación remota fallida")


def preserve_previous_objects(client, dump_key: str, sidecar_key: str, repair_id: str) -> None:
    versioning = "Disabled"
    try:
        response = client.get_bucket_versioning(Bucket=BUCKET)
        versioning = str(response.get("Status", "Disabled"))
    except ClientError as exc:
        if error_status(exc) != 403:
            print(
                f"S3_VERSIONING_UNKNOWN reason={error_code(exc) or type(exc).__name__}", flush=True
            )
    if versioning in {"Enabled", "Suspended"}:
        print(f"S3_VERSIONING_MODE {versioning}", flush=True)
        return

    print("S3_VERSIONING_MODE Disabled", flush=True)
    for key in (dump_key, sidecar_key):
        status, _, _ = head_status(client, key)
        if status != "present":
            continue
        with tempfile.TemporaryDirectory(prefix="s3_backup_evidence_") as tmp:
            dest = Path(tmp) / Path(key).name
            download_object(client, key, dest)
            evidence_key = f"postgres/repair/evidence/{Path(key).name}.{repair_id}"
            upload_object(
                client,
                dest,
                evidence_key,
                {"source": "turnobot-evidence", "repair_id": repair_id},
                "application/octet-stream",
            )
            print(f"S3_EVIDENCE_OK {evidence_key}", flush=True)


def run_new_upload(
    client, dump_path: Path, sidecar_path: Path, local_sha: str, local_size: int, state_dir: Path
) -> int:
    current = classify_remote(client, dump_path, sidecar_path, local_sha, local_size, state_dir)
    if current.decision is Decision.ALREADY_OK:
        print(f"S3_RESULT ALREADY_OK reason={current.reason}", flush=True)
        return EXIT_ALREADY_OK
    if current.decision is not Decision.NEW_UPLOAD:
        print(
            f"S3_RESULT ABORT reason=stale_decision:{current.decision.value}",
            file=sys.stderr,
            flush=True,
        )
        return EXIT_STATE

    try:
        run_pg_restore_list(dump_path)
    except Exception as exc:
        print(f"S3_LOCAL_INVALID pg_restore: {exc}", file=sys.stderr, flush=True)
        return EXIT_PG_RESTORE
    final_sha = sha256_file(dump_path)
    if final_sha != local_sha:
        print("ERROR: el dump local cambió antes de la subida", file=sys.stderr, flush=True)
        return EXIT_CHECKSUM

    dump_key = remote_key_for(dump_path)
    sidecar_key = f"{dump_key}.sha256"
    metadata = {"sha256": local_sha, "source": "turnobot-backup"}

    try:
        upload_object(client, dump_path, dump_key, metadata, "application/octet-stream")
        print(f"UPLOAD_OK dump={dump_key} bytes={local_size} sha256={local_sha}", flush=True)
        upload_object(client, sidecar_path, sidecar_key, {"sha256": local_sha}, "text/plain")
        print(f"UPLOAD_OK sidecar={sidecar_key}", flush=True)
    except Exception as exc:
        print(f"ERROR: subida fallida: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return EXIT_UPLOAD

    try:
        verify_remote(client, dump_path, dump_key, sidecar_path, sidecar_key, local_sha, local_size)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return EXIT_REMOTE_VERIFY

    if sha256_file(dump_path) != local_sha:
        print("ERROR: el archivo local cambió durante la subida", file=sys.stderr, flush=True)
        return EXIT_CHECKSUM

    try:
        marker = mark_uploaded(state_dir, dump_path, local_sha, dump_key)
    except Exception as exc:
        print(f"ERROR: no se pudo registrar el estado local: {exc}", file=sys.stderr, flush=True)
        return EXIT_STATE

    print(f"LOCAL_SHA256_OK {local_sha}", flush=True)
    print(f"UPLOAD_MARKER_OK {marker}", flush=True)
    print("REMOTE_VERIFICATION=OK", flush=True)
    print("S3_RESULT NEW_UPLOAD", flush=True)
    return EXIT_OK


def run_repair(
    client,
    dump_path: Path,
    sidecar_path: Path,
    local_sha: str,
    local_size: int,
    state_dir: Path,
    repair_id: str,
) -> int:
    dump_key = remote_key_for(dump_path)
    sidecar_key = f"{dump_key}.sha256"

    try:
        preserve_previous_objects(client, dump_key, sidecar_key, repair_id)
    except Exception as exc:
        print(
            f"ERROR: preservación previa: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True
        )
        return EXIT_UPLOAD

    stage_dump_key = f"postgres/repair/staging/{dump_path.name}.{repair_id}"
    stage_side_key = f"{stage_dump_key}.sha256"
    try:
        upload_object(
            client,
            dump_path,
            stage_dump_key,
            {"sha256": local_sha, "source": "turnobot-repair", "repair_id": repair_id},
            "application/octet-stream",
        )
        upload_object(
            client,
            sidecar_path,
            stage_side_key,
            {"sha256": local_sha, "repair_id": repair_id},
            "text/plain",
        )
        verify_remote(
            client, dump_path, stage_dump_key, sidecar_path, stage_side_key, local_sha, local_size
        )
    except Exception as exc:
        print(f"ERROR: staging fallido: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return EXIT_UPLOAD

    if sha256_file(dump_path) != local_sha:
        print("ERROR: el dump local cambió durante staging", file=sys.stderr, flush=True)
        return EXIT_CHECKSUM

    try:
        upload_object(
            client,
            dump_path,
            dump_key,
            {"sha256": local_sha, "source": "turnobot-repair", "repair_id": repair_id},
            "application/octet-stream",
        )
        upload_object(
            client,
            sidecar_path,
            sidecar_key,
            {"sha256": local_sha, "repair_id": repair_id},
            "text/plain",
        )
        verify_remote(client, dump_path, dump_key, sidecar_path, sidecar_key, local_sha, local_size)
    except Exception as exc:
        print(
            f"ERROR: publicación fallida: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True
        )
        return EXIT_REMOTE_VERIFY

    try:
        marker = mark_uploaded(state_dir, dump_path, local_sha, dump_key)
    except Exception as exc:
        print(f"ERROR: no se pudo registrar el estado local: {exc}", file=sys.stderr, flush=True)
        return EXIT_STATE

    print(f"UPLOAD_MARKER_OK {marker}", flush=True)
    print("REMOTE_VERIFICATION=OK", flush=True)
    print(f"S3_RESULT REPAIR_REQUIRED repair_id={repair_id}", flush=True)
    return EXIT_OK


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sube un dump PostgreSQL a S3 y lo verifica.")
    parser.add_argument(
        "--mode", choices=("new", "repair", "recover"), required=True, help="Modo de ejecución"
    )
    parser.add_argument("--pointer", type=Path, help="Puntero JSON del run")
    parser.add_argument("--expect-run-id", help="UUID4 esperado del run")
    parser.add_argument("--dump", type=Path, help="Dump explícito para repair/recover")
    parser.add_argument("--repair-id", help="UUID4 opcional de la reparación")
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=DEFAULT_STATE_DIR,
        help="Directorio con marcadores de backups ya verificados en S3",
    )
    return parser.parse_args(argv)


def validate_args(args: argparse.Namespace) -> str:
    if args.repair_id and not UUID4_RE.fullmatch(args.repair_id):
        return "repair_id inválido"
    if args.mode == "new":
        if args.pointer is None or not args.expect_run_id:
            return "mode new requiere --pointer y --expect-run-id"
        if args.dump is not None:
            return "mode new no acepta --dump"
        return ""
    if args.mode == "repair":
        if args.dump is None:
            return "mode repair requiere --dump"
        if args.pointer is not None or args.expect_run_id:
            return "mode repair no acepta --pointer ni --expect-run-id"
        return ""
    if args.dump is None:
        return "mode recover requiere --dump"
    if args.pointer is not None or args.expect_run_id:
        return "mode recover no acepta --pointer ni --expect-run-id"
    return ""


def _sigterm_handler(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    signal.signal(signal.SIGTERM, _sigterm_handler)
    args = parse_args(argv)
    invalid = validate_args(args)
    if invalid:
        print(f"S3_ARGS_INVALID {invalid}", file=sys.stderr, flush=True)
        return EXIT_USAGE

    pointer: PointerInfo | None = None
    try:
        if args.mode == "new":
            assert args.pointer is not None and args.expect_run_id is not None
            pointer = validate_pointer(args.pointer, args.expect_run_id)
            dump_path = pointer.dump_path
        else:
            assert args.dump is not None
            dump_path = validate_dump_path(args.dump)
        sidecar_path = write_sidecar_atomic(dump_path, sha256_file(dump_path))
        local_sha = sha256_file(dump_path)
        local_size = dump_path.stat().st_size
    except Exception as exc:
        print(f"S3_LOCAL_INVALID {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return EXIT_FILE_INVALID

    stack = ExitStack()
    try:
        stack.enter_context(upload_lock())
    except UploadLockBusy:
        print("S3_RESULT LOCK_BUSY", flush=True)
        return EXIT_LOCK_BUSY
    except Exception as exc:
        print(f"ERROR: no se pudo adquirir el lock: {exc}", file=sys.stderr, flush=True)
        return EXIT_UPLOAD

    try:
        try:
            client = s3_client()
        except Exception as exc:
            print(f"S3_CONFIG_ERROR {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            return EXIT_CONFIG

        decision = classify_remote(
            client, dump_path, sidecar_path, local_sha, local_size, args.state_dir
        )
        print(
            f"S3_STATE {decision.decision.value} reason={decision.reason} "
            f"dump={decision.dump_status} sidecar={decision.sidecar_status}",
            flush=True,
        )

        if decision.decision is Decision.ACCESS_DENIED:
            print("S3_RESULT ACCESS_DENIED", file=sys.stderr, flush=True)
            return EXIT_CONFIG
        if decision.decision is Decision.REMOTE_STATUS_UNKNOWN:
            print("S3_RESULT REMOTE_STATUS_UNKNOWN", file=sys.stderr, flush=True)
            return EXIT_UNKNOWN
        if decision.decision is Decision.TRANSIENT_ERROR:
            print("S3_RESULT TRANSIENT_ERROR", file=sys.stderr, flush=True)
            return EXIT_UPLOAD
        if decision.decision is Decision.LOCAL_INVALID:
            print("S3_RESULT LOCAL_INVALID", file=sys.stderr, flush=True)
            return EXIT_FILE_INVALID
        if decision.decision is Decision.ALREADY_OK:
            print("S3_RESULT ALREADY_OK", flush=True)
            return EXIT_ALREADY_OK

        if decision.decision is Decision.NEW_UPLOAD:
            if args.mode == "repair":
                print(
                    "S3_RESULT ABORT reason=repair_mode_requires_repair_required",
                    file=sys.stderr,
                    flush=True,
                )
                return EXIT_LOCAL_REPAIR
            return run_new_upload(
                client, dump_path, sidecar_path, local_sha, local_size, args.state_dir
            )

        if decision.decision is Decision.REPAIR_REQUIRED:
            if args.mode == "new":
                print(
                    "S3_RESULT ABORT reason=new_mode_requires_new_upload",
                    file=sys.stderr,
                    flush=True,
                )
                return EXIT_STATE
            repair_id = args.repair_id or str(uuid.uuid4())
            return run_repair(
                client, dump_path, sidecar_path, local_sha, local_size, args.state_dir, repair_id
            )

        print("S3_RESULT UNKNOWN", file=sys.stderr, flush=True)
        return EXIT_UNKNOWN
    except KeyboardInterrupt:
        print("S3_RESULT INTERRUPTED", file=sys.stderr, flush=True)
        return 130
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return EXIT_UNEXPECTED
    finally:
        stack.close()


if __name__ == "__main__":
    sys.exit(main())
