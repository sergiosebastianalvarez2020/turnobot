"""Planificador local de retención de backups PostgreSQL.

Implementa la política 3/2/2 con un máximo de 7 puntos de recuperación:
3 diarios, 2 semanales ISO y 2 mensuales de meses distintos. Nunca elimina
por defecto; ``--apply`` exige un manifiesto explícito y verificado.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

try:
    from scripts.upload_s3_backup import (
        BUCKET,
        DEFAULT_STATE_DIR,
        MIN_BACKUP_BYTES,
        is_valid_sha256_hex,
        marker_path_for,
        run_pg_restore_list,
        sha256_file,
        validate_dump_path,
        validate_marker_file,
    )
except ImportError:
    BUCKET = "turnobot-backups-528120377808-us-east-2-an"
    DEFAULT_STATE_DIR = Path("/home/ubuntu/turnobot/state/s3_backup_uploads")
    MIN_BACKUP_BYTES = 1024
    SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
    DUMP_NAME_RE_FALLBACK = re.compile(r"^turnobot-pg-[0-9]{8}-[0-9]{6}\.dump$")

    def sha256_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def is_valid_sha256_hex(value: str) -> bool:
        return bool(SHA256_HEX_RE.fullmatch(value))

    def validate_dump_path(path_str: str | Path) -> Path:
        path = Path(path_str)
        if not path.exists():
            raise FileNotFoundError(f"Archivo no encontrado: {path}")
        if path.is_symlink():
            raise ValueError(f"Se rechaza archivo simbólico: {path}")
        if not path.is_file():
            raise ValueError(f"No es un archivo regular: {path}")
        if not DUMP_NAME_RE_FALLBACK.match(path.name):
            raise ValueError(f"Nombre de dump inválido: {path.name}")
        size = path.stat().st_size
        if size <= 0:
            raise ValueError(f"Backup vacío: {path}")
        if size < MIN_BACKUP_BYTES:
            raise ValueError(f"Backup demasiado pequeño ({size} bytes): {path}")
        return path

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
            raise RuntimeError("pg_restore --list falló")

    def marker_path_for(state_dir: Path, dump_path: Path) -> Path:
        return state_dir / f"{dump_path.name}.uploaded"

    def validate_marker_file(marker_path: Path, dump_path: Path) -> bool:
        if not marker_path.is_file() or marker_path.is_symlink():
            return False
        try:
            with marker_path.open("r", encoding="utf-8", errors="replace") as handle:
                raw = handle.read(MAX_MARKER_BYTES + 1)
        except OSError:
            return False
        if len(raw) > MAX_MARKER_BYTES:
            return False
        parts = raw.split()
        if len(parts) != 2:
            return False
        checksum, uri = parts
        if not is_valid_sha256_hex(checksum):
            return False
        stamp = dt.datetime.strptime(dump_path.stem.split("turnobot-pg-", 1)[1], "%Y%m%d-%H%M%S")
        key = f"postgres/{stamp:%Y}/{stamp:%m}/{dump_path.name}"
        if uri != f"s3://{BUCKET}/{key}":
            return False
        try:
            return sha256_file(dump_path) == checksum
        except OSError:
            return False


try:
    MODULE_PATH = Path(__file__).resolve()
except NameError:
    MODULE_PATH = Path.cwd() / "scripts" / "backup_retention.py"
PROJECT_ROOT = MODULE_PATH.parents[1]
DEFAULT_BACKUPS_DIR = PROJECT_ROOT / "backups_pg"
DEFAULT_LOCK_PATH = Path("/run/lock/turnobot-backup-retention.lock")
DEFAULT_WINDOWS_LOCK_PATH = Path(tempfile.gettempdir()) / "turnobot-backup-retention.lock"
LOCK_BYTE_OFFSET = 0
CUSTOM_MAGIC = b"PGDMP"
MAX_RECOVERY_POINTS = 7
DAILY_KEEP = 3
WEEKLY_KEEP = 2
MONTHLY_KEEP = 2
RECENT_SECONDS = 3600
SIDECAR_BYTES = 99
MAX_MARKER_BYTES = 512
MAX_REMOTE_DUMP_BYTES = 1024 * 1024 * 1024
DUMP_STAMP_FORMAT = "%Y%m%d-%H%M%S"
REGION = "us-east-2"
MANIFEST_KEY_ENV = "TURNOBOT_RETENTION_MANIFEST_KEY"
MANIFEST_TTL_SECONDS = 900
CANONICAL_DUMP_RE = re.compile(r"^turnobot-pg-[0-9]{8}-[0-9]{6}\.dump$")
CANONICAL_SIDECAR_RE = re.compile(r"^turnobot-pg-[0-9]{8}-[0-9]{6}\.dump\.sha256$")

INVESTIGATION_NO_SIDECAR = "NO_VALID_SIDECAR"
INVESTIGATION_NO_REMOTE = "NO_VERIFIED_REMOTE_COPY"
INVESTIGATION_REMOTE_MARKER = "REMOTE_BACKUP_MARKER_WITHOUT_LOCAL_COPY"
INVESTIGATION_EMPTY = "EMPTY_OR_TOO_SMALL"
INVESTIGATION_SQL_PLAIN = "SQL_PLAIN_BACKUP"
INVESTIGATION_NON_CANONICAL = "NON_CANONICAL_NAME"
INVESTIGATION_OTHER = "OTHER"
INVESTIGATION_CATEGORIES = frozenset(
    {
        INVESTIGATION_NO_SIDECAR,
        INVESTIGATION_NO_REMOTE,
        INVESTIGATION_REMOTE_MARKER,
        INVESTIGATION_EMPTY,
        INVESTIGATION_SQL_PLAIN,
        INVESTIGATION_NON_CANONICAL,
        INVESTIGATION_OTHER,
    }
)

INITIAL_PROTECTED = frozenset(
    {
        "turnobot-pg-20261117-051614.dump",
        "turnobot-pg-20261118-033055.dump",
        "turnobot-pg-20261120-033055.dump",
        "turnobot-pg-20261124-033055.dump",
        "turnobot-pg-20261127-033055.dump",
        "turnobot-pg-20261128-033055.dump",
        "turnobot-pg-20261129-033055.dump",
    }
)

CLASSIFICATION_PROTECTED_VALID = "PROTECTED_VALID"
CLASSIFICATION_PROTECTED_INVALID = "PROTECTED_INVALID"

EXIT_OK = 0
EXIT_PLAN_FAILED = 1
EXIT_USAGE = 2
EXIT_MANIFEST_INVALID = 3
EXIT_REMOTE_VERIFICATION_FAILED = 4
EXIT_LOCK_BUSY = 75

PgRestoreRunner = Callable[[Path], None]
RemoteEvidenceProvider = Callable[[str, dict[str, Any]], dict[str, Any]]


class LockBusy(RuntimeError):
    pass


class RemoteVerificationError(RuntimeError):
    pass


def _call_remote_evidence(
    provider: RemoteEvidenceProvider | None, name: str, record: dict[str, Any]
) -> dict[str, Any]:
    if provider is None:
        raise RemoteVerificationError("proveedor remoto no disponible")
    try:
        evidence = provider(name, record)
    except Exception as exc:
        raise RemoteVerificationError(f"proveedor remoto falló ({exc.__class__.__name__})") from exc
    if not isinstance(evidence, dict):
        raise RemoteVerificationError("evidencia remota inválida (se esperaba un diccionario)")
    if evidence.get("verified") is not True:
        raise RemoteVerificationError("evidencia remota no verificada")
    return evidence


def parse_dump_timestamp(name: str) -> dt.datetime | None:
    if CANONICAL_DUMP_RE.fullmatch(name) is None:
        return None
    prefix = "turnobot-pg-"
    suffix = ".dump"
    stamp = name[len(prefix) : -len(suffix)]
    try:
        return dt.datetime.strptime(stamp, DUMP_STAMP_FORMAT)
    except ValueError:
        return None


def _naive_datetime(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(dt.UTC).replace(tzinfo=None)


def _utc_naive_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(tzinfo=None)


def parse_now(value: str) -> dt.datetime:
    return _naive_datetime(dt.datetime.fromisoformat(value.replace("Z", "+00:00")))


def _record_base(path: Path, kind: str) -> dict[str, Any]:
    try:
        stat = path.stat()
        size = stat.st_size
        mtime = stat.st_mtime
    except OSError:
        size = -1
        mtime = 0.0
    return {
        "name": path.name,
        "path": str(path),
        "kind": kind,
        "timestamp": None,
        "size": size,
        "sha256": "",
        "format": "N/A",
        "integrity_ok": False,
        "integrity_reason": "NOT_INSPECTED",
        "sidecar_present": False,
        "sidecar_valid": False,
        "marker_present": False,
        "marker_valid": False,
        "remote_evidence": False,
        "canonical": False,
        "regular": False,
        "symlink": False,
        "recent": False,
        "protected": False,
        "recoverable": False,
        "classification": "PRESERVED",
        "investigation_category": None,
        "reasons": [],
        "mtime": mtime,
    }


def _record_is_recoverable(record: dict[str, Any]) -> bool:
    return (
        record.get("kind") == "DUMP"
        and record.get("canonical") is True
        and record.get("regular") is True
        and record.get("symlink") is False
        and record.get("format") == "CUSTOM"
        and record.get("integrity_ok") is True
    )


def _remote_verification_failure(record: dict[str, Any]) -> str | None:
    if record.get("remote_evidence") is True:
        return None
    details = record.get("remote_evidence_details")
    if not isinstance(details, dict):
        return None
    if details.get("verified") is True and not details.get("error"):
        return None
    return str(details.get("error") or "no verificado")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _manifest_key(key: bytes | None) -> bytes:
    if key is not None:
        return key
    raw = os.environ.get(MANIFEST_KEY_ENV)
    if not raw:
        raise ValueError("manifiesto inválido: falta clave de firma")
    return raw.encode("utf-8")


def sign_manifest_document(document: dict[str, Any], key: bytes | None = None) -> dict[str, Any]:
    payload = _manifest_payload(document)
    checksum = hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()
    signed = {"payload": payload, "checksum": checksum}
    signature = hmac.new(
        _manifest_key(key), _canonical_json(signed).encode("utf-8"), hashlib.sha256
    ).hexdigest()
    result = dict(document)
    result["checksum"] = checksum
    result["signature"] = {"algorithm": "hmac-sha256", "value": signature}
    return result


def parse_upload_marker(marker_path: Path, dump_name: str) -> dict[str, Any]:
    record = _record_base(marker_path, "MARKER")
    record["name"] = dump_name
    record["marker_present"] = marker_path.exists()
    record["marker_valid"] = False
    record["remote_evidence"] = False
    if not marker_path.is_file() or marker_path.is_symlink():
        record["classification"] = "INVESTIGATE"
        record["investigation_category"] = INVESTIGATION_NO_REMOTE
        record["reasons"] = ["MARKER_INVALID"]
        return record
    try:
        with marker_path.open("r", encoding="utf-8", errors="replace") as handle:
            raw = handle.read(MAX_MARKER_BYTES + 1)
    except OSError:
        record["classification"] = "INVESTIGATE"
        record["investigation_category"] = INVESTIGATION_NO_REMOTE
        record["reasons"] = ["MARKER_UNREADABLE"]
        return record
    if len(raw) > MAX_MARKER_BYTES:
        record["classification"] = "INVESTIGATE"
        record["investigation_category"] = INVESTIGATION_NO_REMOTE
        record["reasons"] = ["MARKER_TOO_LARGE"]
        return record
    parts = raw.split()
    if len(parts) != 2:
        record["classification"] = "INVESTIGATE"
        record["investigation_category"] = INVESTIGATION_NO_REMOTE
        record["reasons"] = ["MARKER_FORMAT_INVALID"]
        return record
    sha, uri = parts
    timestamp = parse_dump_timestamp(dump_name)
    expected_uri = ""
    if timestamp is not None:
        key = f"postgres/{timestamp:%Y}/{timestamp:%m}/{dump_name}"
        expected_uri = f"s3://{BUCKET}/{key}"
    record["sha256"] = sha
    record["uri"] = uri
    record["expected_uri"] = expected_uri
    valid = is_valid_sha256_hex(sha) and bool(expected_uri) and uri == expected_uri
    record["marker_valid"] = valid
    if not valid:
        record["classification"] = "INVESTIGATE"
        record["investigation_category"] = INVESTIGATION_NO_REMOTE
        record["reasons"] = ["MARKER_URI_OR_CHECKSUM_INVALID"]
    return record


def s3_remote_evidence_provider() -> RemoteEvidenceProvider:
    boto3: Any = importlib.import_module("boto3")
    config_module: Any = importlib.import_module("botocore.config")
    client: Any = boto3.client(
        "s3",
        region_name=REGION,
        config=config_module.Config(
            connect_timeout=10, read_timeout=60, retries={"max_attempts": 3, "mode": "standard"}
        ),
    )
    prefix = f"s3://{BUCKET}/"

    def provider(name: str, marker: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {
            "verified": False,
            "remote_dump_exists": False,
            "remote_sidecar_exists": False,
            "size_ok": False,
            "metadata_sha_matches_marker": False,
            "remote_sha_matches_marker": False,
            "sidecar_sha_matches_marker": False,
            "sidecar_name_matches": False,
            "sidecar_size_ok": False,
        }
        uri = str(marker.get("uri", ""))
        marker_sha = str(marker.get("sha256", "")).lower()
        timestamp = parse_dump_timestamp(name)
        if not uri.startswith(prefix) or timestamp is None:
            return result
        key = uri[len(prefix) :]
        expected_key = f"postgres/{timestamp:%Y}/{timestamp:%m}/{name}"
        if key != expected_key or ".." in key:
            return result
        sidecar_body: Any = None
        dump_body: Any = None
        try:
            dump_head = client.head_object(Bucket=BUCKET, Key=key)
            sidecar_head = client.head_object(Bucket=BUCKET, Key=f"{key}.sha256")
            dump_size = int(dump_head["ContentLength"])
            sidecar_size = int(sidecar_head["ContentLength"])
            result["size_ok"] = MIN_BACKUP_BYTES <= dump_size <= MAX_REMOTE_DUMP_BYTES
            result["sidecar_size_ok"] = sidecar_size == SIDECAR_BYTES
            if not result["size_ok"] or not result["sidecar_size_ok"]:
                return result
            sidecar_body = client.get_object(Bucket=BUCKET, Key=f"{key}.sha256")["Body"]
            sidecar_raw = sidecar_body.read(SIDECAR_BYTES + 1)
            if len(sidecar_raw) != SIDECAR_BYTES:
                result["sidecar_size_ok"] = False
                return result
            sidecar_parts = sidecar_raw.decode("utf-8", "replace").strip().split()
            digest = hashlib.sha256()
            dump_body = client.get_object(Bucket=BUCKET, Key=key)["Body"]
            streamed = 0
            for chunk in iter(lambda: dump_body.read(1024 * 1024), b""):
                streamed += len(chunk)
                if streamed > dump_size:
                    raise ValueError("remote_dump_size_mismatch")
                digest.update(chunk)
            if streamed != dump_size:
                raise ValueError("remote_dump_size_mismatch")
        except Exception as exc:
            result["error"] = exc.__class__.__name__
            return result
        finally:
            for stream in (sidecar_body, dump_body):
                close = getattr(stream, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:
                        pass
        remote_sha = digest.hexdigest().lower()
        metadata_sha = str((dump_head.get("Metadata") or {}).get("sha256", "")).lower()
        sidecar_sha = sidecar_parts[0].lower() if sidecar_parts else ""
        sidecar_name = sidecar_parts[1] if len(sidecar_parts) > 1 else ""
        result.update(
            {
                "remote_dump_exists": True,
                "remote_sidecar_exists": True,
                "remote_sha256": remote_sha,
                "metadata_sha256": metadata_sha,
                "sidecar_sha256": sidecar_sha,
                "metadata_sha_matches_marker": metadata_sha == marker_sha,
                "remote_sha_matches_marker": remote_sha == marker_sha,
                "sidecar_sha_matches_marker": sidecar_sha == marker_sha,
                "sidecar_name_matches": sidecar_name == name,
            }
        )
        result["verified"] = all(
            (
                result["size_ok"],
                result["metadata_sha_matches_marker"],
                result["remote_sha_matches_marker"],
                result["sidecar_sha_matches_marker"],
                result["sidecar_name_matches"],
                result["sidecar_size_ok"],
            )
        )
        return result

    return provider


def _detect_format(path: Path) -> str:
    try:
        with path.open("rb") as handle:
            head = handle.read(5)
    except OSError:
        return "UNREADABLE"
    if not head:
        return "EMPTY"
    if head.startswith(CUSTOM_MAGIC):
        return "CUSTOM"
    if head.startswith(b"--"):
        return "SQL_PLAIN"
    return "UNKNOWN"


def _validate_plain_sql(path: Path) -> bool:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            header_ok = "-- PostgreSQL database dump" in handle.read(2000)
            handle.seek(0)
            copy_starts = 0
            copy_ends = 0
            while True:
                line = handle.readline(4096)
                if not line:
                    break
                if line.startswith("COPY "):
                    copy_starts += 1
                elif line.strip() == r"\.":
                    copy_ends += 1
    except OSError:
        return False
    return header_ok and copy_starts == copy_ends


def _validate_integrity(
    path: Path, backup_format: str, pg_restore_runner: PgRestoreRunner
) -> tuple[bool, str]:
    try:
        size = path.stat().st_size
    except OSError as exc:
        return False, f"STAT_FAILED:{exc.__class__.__name__}"
    if size == 0:
        return False, "EMPTY"
    if size < MIN_BACKUP_BYTES:
        return False, "TOO_SMALL"
    if backup_format == "CUSTOM":
        try:
            pg_restore_runner(path)
        except Exception as exc:
            return False, f"PG_RESTORE_LIST_FAILED:{exc.__class__.__name__}"
        return True, "PG_RESTORE_LIST_OK"
    if backup_format == "SQL_PLAIN":
        if _validate_plain_sql(path):
            return True, "SQL_HEADER_AND_COPY_BLOCKS_OK"
        return False, "SQL_HEADER_OR_COPY_BLOCKS_INVALID"
    return False, f"UNSUPPORTED_FORMAT:{backup_format}"


def _validate_sidecar(path: Path, checksum: str) -> tuple[bool, bool]:
    sidecar = Path(f"{path}.sha256")
    if not sidecar.exists():
        return False, False
    if sidecar.is_symlink() or not sidecar.is_file():
        return False, True
    try:
        if sidecar.stat().st_size != SIDECAR_BYTES:
            return False, True
        parts = sidecar.read_text(encoding="utf-8", errors="replace").split()
    except OSError:
        return False, True
    if len(parts) != 2:
        return False, True
    sidecar_hash, sidecar_name = parts
    valid = (
        is_valid_sha256_hex(sidecar_hash)
        and sidecar_hash.lower() == checksum.lower()
        and sidecar_name == path.name
    )
    return valid, True


def _inspect_dump(
    path: Path,
    state_dir: Path,
    now: dt.datetime,
    protected: frozenset[str],
    pg_restore_runner: PgRestoreRunner,
    lock_busy: bool,
    remote_evidence: RemoteEvidenceProvider | None = None,
    transitional: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    record = _record_base(path, "DUMP")
    timestamp = parse_dump_timestamp(path.name)
    category: str | None = None
    record["canonical"] = True
    record["protected"] = path.name in protected
    record["protection_reason"] = (
        "TRANSITIONAL" if path.name in transitional else "MANIFEST" if record["protected"] else None
    )
    record["timestamp"] = timestamp.isoformat() if timestamp is not None else None
    record["symlink"] = path.is_symlink()
    record["regular"] = path.is_file() and not path.is_symlink()
    backup_format = _detect_format(path)
    record["format"] = backup_format

    if path.is_symlink():
        record["integrity_reason"] = "SYMLINK_REJECTED"
        record["reasons"] = ["SYMLINK_REJECTED"]
        if record["protected"]:
            record["classification"] = CLASSIFICATION_PROTECTED_INVALID
            record["investigation_category"] = INVESTIGATION_OTHER
        else:
            record["classification"] = "INVESTIGATE"
            record["investigation_category"] = INVESTIGATION_OTHER
        return record

    try:
        validate_dump_path(str(path))
    except Exception as exc:
        reason = f"DUMP_PATH_INVALID:{exc.__class__.__name__}"
        if backup_format == "EMPTY" or "pequeño" in str(exc) or "vacío" in str(exc):
            category = INVESTIGATION_EMPTY
        elif timestamp is None:
            category = INVESTIGATION_NON_CANONICAL
        else:
            category = INVESTIGATION_OTHER
        record["integrity_reason"] = reason
        record["reasons"] = [reason]
        if record["protected"]:
            record["classification"] = CLASSIFICATION_PROTECTED_INVALID
            record["investigation_category"] = category or INVESTIGATION_OTHER
        else:
            record["classification"] = "INVESTIGATE"
            record["investigation_category"] = category
        if timestamp is None:
            record["format"] = "NON_CANONICAL"
        return record

    try:
        record["sha256"] = sha256_file(path)
    except OSError:
        record["integrity_reason"] = "SHA256_FAILED"
        record["reasons"] = ["SHA256_FAILED"]
        if record["protected"]:
            record["classification"] = CLASSIFICATION_PROTECTED_INVALID
            record["investigation_category"] = INVESTIGATION_OTHER
        else:
            record["classification"] = "INVESTIGATE"
            record["investigation_category"] = INVESTIGATION_OTHER
        return record

    integrity_ok, integrity_reason = _validate_integrity(path, backup_format, pg_restore_runner)
    record["integrity_ok"] = integrity_ok
    record["integrity_reason"] = integrity_reason

    sidecar_valid, sidecar_present = _validate_sidecar(path, record["sha256"])
    record["sidecar_present"] = sidecar_present
    record["sidecar_valid"] = sidecar_valid

    marker = marker_path_for(state_dir, path)
    record["marker_present"] = marker.exists()
    marker_valid = False
    if record["marker_present"]:
        try:
            marker_valid = marker.stat().st_size <= MAX_MARKER_BYTES and validate_marker_file(
                marker, path
            )
        except OSError:
            marker_valid = False
    record["marker_valid"] = marker_valid
    record["remote_evidence"] = False
    if remote_evidence is not None and record["marker_valid"]:
        marker_record = parse_upload_marker(marker, path.name)
        record["uri"] = str(marker_record.get("uri", ""))
        record["expected_uri"] = str(marker_record.get("expected_uri", ""))
        try:
            evidence = _call_remote_evidence(remote_evidence, path.name, record)
        except RemoteVerificationError as exc:
            record["remote_evidence_details"] = {"verified": False, "error": str(exc)}
        else:
            record["remote_evidence"] = True
            record["remote_evidence_details"] = evidence

    try:
        mtime = dt.datetime.fromtimestamp(record["mtime"], dt.UTC).replace(tzinfo=None)
        age = (now - mtime).total_seconds()
        record["recent"] = age < RECENT_SECONDS
    except (OSError, ValueError, TypeError):
        record["recent"] = True

    if backup_format == "EMPTY" or integrity_reason in ("EMPTY", "TOO_SMALL"):
        category = INVESTIGATION_EMPTY
    elif backup_format == "SQL_PLAIN" or integrity_reason.startswith("SQL_"):
        category = INVESTIGATION_SQL_PLAIN
    elif not sidecar_valid:
        category = INVESTIGATION_NO_SIDECAR
    elif not record["marker_valid"]:
        category = INVESTIGATION_NO_REMOTE
    elif not record["remote_evidence"]:
        category = INVESTIGATION_NO_REMOTE
    elif not integrity_ok or backup_format != "CUSTOM":
        category = INVESTIGATION_OTHER

    reasons: list[str] = []
    if record["protected"]:
        reasons.append(str(record["protection_reason"] or "PROTECTED"))
    if not integrity_ok:
        reasons.append(integrity_reason)
    if not sidecar_valid:
        reasons.append("SIDECAR_INVALID_OR_MISSING")
    if not record["marker_valid"]:
        reasons.append("NO_VALID_LOCAL_UPLOAD_MARKER")
    if not record["remote_evidence"]:
        reasons.append("REMOTE_EVIDENCE_NOT_VERIFIED")
    if record["recent"]:
        reasons.append("RECENT_FILE")
    if lock_busy:
        reasons.append("LOCK_BUSY")

    if record["protected"]:
        if _record_is_recoverable(record):
            record["classification"] = CLASSIFICATION_PROTECTED_VALID
            category = None
        else:
            record["classification"] = CLASSIFICATION_PROTECTED_INVALID
            category = category or INVESTIGATION_OTHER
    elif record["recent"] or lock_busy:
        record["classification"] = "INVESTIGATE"
        category = category or INVESTIGATION_OTHER
    elif (
        backup_format != "CUSTOM"
        or not integrity_ok
        or not sidecar_valid
        or not record["marker_valid"]
        or not record["remote_evidence"]
    ):
        record["classification"] = "INVESTIGATE"
        category = category or INVESTIGATION_OTHER
    else:
        record["classification"] = "DELETE_CANDIDATE_PENDING_POLICY"
        category = None

    record["investigation_category"] = category
    record["reasons"] = reasons
    record["recoverable"] = record["classification"] in ("KEEP", CLASSIFICATION_PROTECTED_VALID)
    return record


def _apply_protection_to_records(
    records: dict[str, dict[str, Any]], protected: frozenset[str], transitional: frozenset[str]
) -> None:
    for name in protected:
        record = records.get(name)
        if record is None or record.get("kind") != "DUMP":
            continue
        reason = "TRANSITIONAL" if name in transitional else "MANIFEST"
        record["protected"] = True
        record["protection_reason"] = reason
        reasons = list(record.get("reasons") or [])
        if reason not in reasons:
            reasons.append(reason)
        record["reasons"] = reasons
        if _record_is_recoverable(record):
            record["classification"] = CLASSIFICATION_PROTECTED_VALID
            record["investigation_category"] = None
            record["recoverable"] = True
        else:
            record["classification"] = CLASSIFICATION_PROTECTED_INVALID
            if record.get("investigation_category") is None:
                record["investigation_category"] = INVESTIGATION_OTHER
            record["recoverable"] = False


def _latest_by_group(names: list[str], key_fn: Callable[[dt.datetime], Any]) -> list[str]:
    groups: dict[Any, tuple[dt.datetime, str]] = {}
    for name in names:
        timestamp = parse_dump_timestamp(name)
        if timestamp is None:
            continue
        key = key_fn(timestamp)
        current = groups.get(key)
        if current is None or timestamp > current[0]:
            groups[key] = (timestamp, name)
    ordered = sorted(groups.values(), key=lambda item: item[0], reverse=True)
    return [name for _, name in ordered]


def _usable_record_names(
    records: dict[str, dict[str, Any]], *, exclude: frozenset[str] = frozenset()
) -> list[str]:
    usable: list[str] = []
    for name, record in records.items():
        if name in exclude or record.get("kind") != "DUMP":
            continue
        if not record.get("canonical") or not record.get("regular"):
            continue
        if record.get("symlink") is True:
            continue
        if record.get("format") != "CUSTOM" or not record.get("integrity_ok"):
            continue
        if not record.get("sidecar_valid") or not record.get("marker_valid"):
            continue
        if record.get("remote_evidence") is not True:
            continue
        usable.append(name)
    return usable


def _select_points(usable: list[str]) -> dict[str, Any]:
    daily = _latest_by_group(usable, lambda ts: ts.date())[:DAILY_KEEP]
    weekly = _latest_by_group(usable, lambda ts: ts.isocalendar()[:2])[:WEEKLY_KEEP]
    monthly = _latest_by_group(usable, lambda ts: (ts.year, ts.month))[:MONTHLY_KEEP]
    return {"daily": daily, "weekly": weekly, "monthly": monthly}


def _select_disjoint_points(usable: list[str]) -> dict[str, Any]:
    independent = _select_points(usable)
    daily = independent["daily"]
    used = set(daily)
    weekly_pool = [name for name in usable if name not in used]
    weekly = _latest_by_group(weekly_pool, lambda ts: ts.isocalendar()[:2])[:WEEKLY_KEEP]
    used.update(weekly)
    monthly_pool = [name for name in usable if name not in used]
    monthly = _latest_by_group(monthly_pool, lambda ts: (ts.year, ts.month))[:MONTHLY_KEEP]
    complete = (
        len(daily) == DAILY_KEEP and len(weekly) == WEEKLY_KEEP and len(monthly) == MONTHLY_KEEP
    )
    points = {"daily": daily, "weekly": weekly, "monthly": monthly} if complete else independent
    missing_weekly = len(independent["weekly"]) < WEEKLY_KEEP
    missing_monthly = len(independent["monthly"]) < MONTHLY_KEEP
    coverage_guard = (
        list(
            dict.fromkeys(
                _latest_by_group(usable, lambda ts: ts.isocalendar()[:2])
                + _latest_by_group(usable, lambda ts: (ts.year, ts.month))
            )
        )
        if missing_weekly or missing_monthly
        else []
    )
    return {
        "daily": points["daily"],
        "weekly": points["weekly"],
        "monthly": points["monthly"],
        "coverage_guard": coverage_guard,
        "missing_weekly": missing_weekly,
        "missing_monthly": missing_monthly,
        "disjoint": complete,
    }


def _replacement_ready(records: dict[str, dict[str, Any]]) -> bool:
    usable = _usable_record_names(records, exclude=INITIAL_PROTECTED)
    points = _select_disjoint_points(usable)
    return bool(points["disjoint"])


def resolve_protected(
    records: dict[str, dict[str, Any]], protected: frozenset[str] = frozenset()
) -> tuple[frozenset[str], frozenset[str], bool]:
    ready = _replacement_ready(records)
    explicit = frozenset(name for name in protected if name in records)
    transitional = frozenset() if ready else INITIAL_PROTECTED & frozenset(records)
    return explicit | transitional, transitional, ready


def select_retention(
    records: dict[str, dict[str, Any]],
    now: dt.datetime | None = None,
    protected: frozenset[str] = frozenset(),
    max_points: int = MAX_RECOVERY_POINTS,
) -> dict[str, Any]:
    del now
    usable = _usable_record_names(records)
    usable_names = set(usable)
    points = _select_disjoint_points(usable)
    daily = points["daily"]
    weekly = points["weekly"]
    monthly = points["monthly"]
    coverage_guard = points["coverage_guard"]

    missing: list[str] = []
    if points["missing_weekly"]:
        missing.append("weekly_second_point_missing")
    if points["missing_monthly"]:
        missing.append("monthly_second_point_missing")

    protected_present = sorted(name for name in protected if name in usable_names)
    order: list[str] = []
    for name in [*protected_present, *daily, *weekly, *monthly, *coverage_guard]:
        if name not in order:
            order.append(name)

    capped = False
    if len(order) > max_points:
        capped = True

        def priority(name: str) -> int:
            if name in protected_present:
                return 0
            if name in coverage_guard:
                return 1
            if name in daily:
                return 2
            if name in weekly:
                return 3
            return 4

        def timestamp_value(name: str) -> float:
            timestamp = parse_dump_timestamp(name)
            return timestamp.timestamp() if timestamp is not None else float("-inf")

        rest = sorted(
            (name for name in order if name not in protected_present),
            key=lambda name: (priority(name), -timestamp_value(name)),
        )
        order = [*protected_present, *rest[: max(0, max_points - len(protected_present))]]
        order = list(dict.fromkeys(order))

    return {
        "daily": daily,
        "weekly": weekly,
        "monthly": monthly,
        "coverage_guard": coverage_guard,
        "retained": order,
        "missing": missing,
        "capped": capped,
        "protected_present": protected_present,
        "replacement_ready": _replacement_ready(records),
    }


def plan(
    backups_dir: Path | str,
    state_dir: Path | str = DEFAULT_STATE_DIR,
    now: dt.datetime | None = None,
    pg_restore_runner: PgRestoreRunner | None = None,
    protected: frozenset[str] = frozenset(),
    lock_busy: bool = False,
    remote_evidence: RemoteEvidenceProvider | None = None,
) -> dict[str, Any]:
    backups = Path(backups_dir)
    state = Path(state_dir)
    runner: PgRestoreRunner = pg_restore_runner or run_pg_restore_list
    current = _naive_datetime(now) if now is not None else _utc_naive_now()

    if not backups.is_dir():
        raise FileNotFoundError(f"Directorio de backups no encontrado: {backups}")

    records: dict[str, dict[str, Any]] = {}
    for path in sorted(backups.iterdir()):
        name = path.name
        if path.is_dir():
            records[name] = _record_base(path, "DIR")
            continue
        if name.endswith(".dump.sha256"):
            sidecar_record = _record_base(path, "SIDECAR")
            sidecar_record["sidecar_present"] = True
            records[name] = sidecar_record
            continue
        if parse_dump_timestamp(name) is not None:
            records[name] = _inspect_dump(
                path, state, current, frozenset(), runner, lock_busy, remote_evidence
            )
            continue
        record = _record_base(path, "FILE")
        if name.endswith(".dump"):
            record["format"] = "NON_CANONICAL"
            record["investigation_category"] = INVESTIGATION_NON_CANONICAL
        records[name] = record

    effective_protected, transitional, replacement_ready = resolve_protected(records, protected)
    _apply_protection_to_records(records, effective_protected, transitional)
    selection = select_retention(records, current, effective_protected)
    retained = set(selection["retained"])
    keep: list[str] = []
    delete_candidates: list[str] = []
    investigate: list[str] = []
    preserved: list[str] = []
    orphan_markers: list[str] = []
    remote_markers: list[str] = []

    if state.is_dir():
        for marker in sorted(state.glob("*.dump.uploaded")):
            dump_name = marker.name[: -len(".uploaded")]
            if records.get(dump_name, {}).get("kind") == "DUMP":
                continue
            marker_record = parse_upload_marker(marker, dump_name)
            if remote_evidence is not None and marker_record["marker_valid"]:
                try:
                    evidence = _call_remote_evidence(remote_evidence, dump_name, marker_record)
                except RemoteVerificationError as exc:
                    marker_record["remote_evidence_details"] = {
                        "verified": False,
                        "error": str(exc),
                    }
                else:
                    marker_record["remote_evidence"] = True
                    marker_record["remote_evidence_details"] = evidence
                    marker_record["classification"] = INVESTIGATION_REMOTE_MARKER
                    marker_record["investigation_category"] = INVESTIGATION_REMOTE_MARKER
                    marker_record["reasons"] = ["REMOTE_DUMP_AND_SIDECAR_VERIFIED"]
            if not marker_record["remote_evidence"]:
                marker_record["classification"] = "INVESTIGATE"
                marker_record["investigation_category"] = INVESTIGATION_NO_REMOTE
                reasons = list(marker_record.get("reasons") or [])
                if "REMOTE_EVIDENCE_NOT_VERIFIED" not in reasons:
                    reasons.append("REMOTE_EVIDENCE_NOT_VERIFIED")
                marker_record["reasons"] = reasons
            records[dump_name] = marker_record
            if marker_record["classification"] == INVESTIGATION_REMOTE_MARKER:
                remote_markers.append(dump_name)
            else:
                orphan_markers.append(dump_name)
                investigate.append(dump_name)

    for name, record in records.items():
        if record["kind"] == "MARKER":
            continue
        if record["kind"] != "DUMP":
            preserved.append(name)
            continue
        remote_unverified = "REMOTE_EVIDENCE_NOT_VERIFIED" in record.get("reasons", [])
        if (
            name in retained
            and not record["protected"]
            and not record["recent"]
            and not lock_busy
            and not remote_unverified
        ):
            record["classification"] = "KEEP"
            record["investigation_category"] = None
            record["recoverable"] = True
            if "RETAINED_BY_POLICY" not in record["reasons"]:
                record["reasons"].append("RETAINED_BY_POLICY")
        if record["classification"] == "DELETE_CANDIDATE_PENDING_POLICY":
            record["classification"] = "DELETE_CANDIDATE"

        classification = record["classification"]
        if classification in ("KEEP", CLASSIFICATION_PROTECTED_VALID):
            keep.append(name)
        elif classification == "DELETE_CANDIDATE":
            delete_candidates.append(name)
        elif classification == "PRESERVED":
            preserved.append(name)
        else:
            investigate.append(name)

    protected_valid = sorted(
        name
        for name, record in records.items()
        if record.get("classification") == CLASSIFICATION_PROTECTED_VALID
    )
    protected_invalid = sorted(
        name
        for name, record in records.items()
        if record.get("classification") == CLASSIFICATION_PROTECTED_INVALID
    )
    investigation_categories = {
        category: sum(
            1 for record in records.values() if record.get("investigation_category") == category
        )
        for category in sorted(INVESTIGATION_CATEGORIES)
    }

    findings = list(selection["missing"])
    if selection["capped"]:
        findings.append("retained_points_capped")
    if lock_busy:
        findings.append("retention_lock_busy")
    if orphan_markers:
        findings.append("orphan_upload_markers_present")
    if remote_markers:
        findings.append("remote_backup_markers_without_local_copy_present")

    space_reclaimable = sum(
        records[name]["size"] for name in delete_candidates if records[name]["size"] > 0
    )

    return {
        "generated_at": current.isoformat(),
        "remote_verification_enabled": remote_evidence is not None,
        "backups_dir": str(backups.resolve()),
        "state_dir": str(state.resolve()),
        "bucket": BUCKET,
        "protected": sorted(effective_protected),
        "transitional_protection_active": bool(transitional),
        "replacement_ready": replacement_ready,
        "protected_valid": protected_valid,
        "protected_invalid": protected_invalid,
        "records": records,
        "selection": selection,
        "keep": sorted(keep),
        "delete_candidates": sorted(delete_candidates),
        "investigate": sorted(set(investigate)),
        "preserved": sorted(preserved),
        "orphan_markers": sorted(orphan_markers),
        "remote_markers_without_local_copy": sorted(remote_markers),
        "investigation_categories": investigation_categories,
        "findings": findings,
        "space_reclaimable": space_reclaimable,
    }


def _manifest_payload(manifest: dict[str, Any]) -> dict[str, Any]:
    payload = manifest.get("payload")
    if not isinstance(payload, dict):
        raise ValueError("manifiesto inválido: falta payload")
    return payload


def _sidecar_cleanup_entries(report: dict[str, Any]) -> list[dict[str, Any]]:
    backups = Path(report["backups_dir"])
    entries: list[dict[str, Any]] = []
    for name in report["delete_candidates"]:
        sidecar_name = f"{name}.sha256"
        sidecar = backups / sidecar_name
        if sidecar.is_symlink() or not sidecar.is_file():
            continue
        stat = sidecar.stat()
        entries.append(
            {
                "name": sidecar_name,
                "size": stat.st_size,
                "sha256": sha256_file(sidecar),
                "mtime": stat.st_mtime,
            }
        )
    return entries


def build_manifest(
    report: dict[str, Any],
    path: Path | str,
    *,
    now: dt.datetime | None = None,
    key: bytes | None = None,
) -> Path:
    if not report.get("remote_verification_enabled"):
        raise ValueError("manifiesto requiere verificación remota")
    generated = _naive_datetime(now or dt.datetime.fromisoformat(report["generated_at"]))
    payload = {
        "version": 1,
        "generated_at": generated.isoformat(),
        "remote_verified": True,
        "expires_at": (generated + dt.timedelta(seconds=MANIFEST_TTL_SECONDS)).isoformat(),
        "backups_dir": report["backups_dir"],
        "state_dir": report["state_dir"],
        "protected": report["protected"],
        "keep": report["keep"],
        "delete": [
            {
                "name": name,
                "size": report["records"][name]["size"],
                "sha256": report["records"][name]["sha256"],
                "mtime": report["records"][name]["mtime"],
            }
            for name in report["delete_candidates"]
        ],
        "investigate": report["investigate"],
        "sidecar_cleanup": _sidecar_cleanup_entries(report),
    }
    document = sign_manifest_document({"payload": payload}, key)
    manifest_path = Path(path)
    temp_path = manifest_path.with_name(f"{manifest_path.name}.tmp")
    temp_path.write_text(
        json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    os.replace(temp_path, manifest_path)
    os.chmod(manifest_path, 0o600)
    return manifest_path


def load_manifest(
    path: Path | str, *, key: bytes | None = None, now: dt.datetime | None = None
) -> dict[str, Any]:
    manifest_path = Path(path)
    try:
        document = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"manifiesto inválido: no se pudo leer: {exc}") from exc
    if not isinstance(document, dict):
        raise ValueError("manifiesto inválido: estructura incorrecta")
    payload = _manifest_payload(document)
    checksum = hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()
    if document.get("checksum") != checksum:
        raise ValueError("manifiesto inválido: checksum no coincide")
    signature = document.get("signature")
    if not isinstance(signature, dict) or signature.get("algorithm") != "hmac-sha256":
        raise ValueError("manifiesto inválido: firma ausente o inválida")
    signed = {"payload": payload, "checksum": checksum}
    expected_signature = hmac.new(
        _manifest_key(key), _canonical_json(signed).encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(str(signature.get("value", "")), expected_signature):
        raise ValueError("manifiesto inválido: firma no coincide")
    if payload.get("version") != 1:
        raise ValueError("manifiesto inválido: versión no soportada")
    if not isinstance(payload.get("sidecar_cleanup", []), list):
        raise ValueError("manifiesto inválido: sidecar_cleanup debe ser una lista")
    generated_at = payload.get("generated_at")
    expires_at = payload.get("expires_at")
    if not isinstance(generated_at, str):
        raise ValueError("manifiesto inválido: falta generación")
    if not isinstance(expires_at, str):
        raise ValueError("manifiesto inválido: falta vigencia")
    try:
        generated = _naive_datetime(dt.datetime.fromisoformat(generated_at))
        expiry = _naive_datetime(dt.datetime.fromisoformat(expires_at))
    except ValueError as exc:
        raise ValueError("manifiesto inválido: vigencia mal formada") from exc
    ttl = expiry - generated
    if ttl <= dt.timedelta(0) or ttl > dt.timedelta(seconds=MANIFEST_TTL_SECONDS):
        raise ValueError("manifiesto inválido: vigencia superior al TTL permitido")
    current = _naive_datetime(now) if now is not None else _utc_naive_now()
    if current > expiry:
        raise ValueError(f"manifiesto inválido: expirado en {expires_at}")
    if generated > current + dt.timedelta(seconds=60):
        raise ValueError("manifiesto inválido: generado en el futuro")
    return document


@contextmanager
def retention_lock(lock_path: str | None = None) -> Iterator[None]:
    default_path = DEFAULT_WINDOWS_LOCK_PATH if os.name == "nt" else DEFAULT_LOCK_PATH
    path = Path(lock_path or default_path)
    try:
        fcntl = importlib.import_module("fcntl")
    except ImportError:
        try:
            msvcrt = importlib.import_module("msvcrt")
        except ImportError as exc:
            raise LockBusy("no hay backend de bloqueo disponible") from exc
        try:
            windows_handle = path.open("a+b")
        except OSError as exc:
            raise LockBusy(f"no se pudo abrir lock {path}: {exc}") from exc
        acquired = False
        try:
            try:
                windows_handle.seek(0)
                if windows_handle.read(1) == b"":
                    windows_handle.write(b"0")
                    windows_handle.flush()
                windows_handle.seek(LOCK_BYTE_OFFSET)
            except OSError as exc:
                raise LockBusy(f"no se pudo inicializar lock {path}: {exc}") from exc
            try:
                msvcrt.locking(windows_handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise LockBusy(f"lock ocupado: {path}") from exc
            acquired = True
            yield
        finally:
            try:
                if acquired:
                    try:
                        windows_handle.seek(LOCK_BYTE_OFFSET)
                    except OSError:
                        pass
                    else:
                        try:
                            msvcrt.locking(windows_handle.fileno(), msvcrt.LK_UNLCK, 1)
                        except OSError:
                            pass
            finally:
                windows_handle.close()
        return
    flock = getattr(fcntl, "flock")
    lock_ex = getattr(fcntl, "LOCK_EX")
    lock_nb = getattr(fcntl, "LOCK_NB")
    try:
        fcntl_handle = path.open("a+")
    except OSError as exc:
        raise LockBusy(f"no se pudo abrir lock {path}: {exc}") from exc
    try:
        try:
            flock(fcntl_handle.fileno(), lock_ex | lock_nb)
        except BlockingIOError as exc:
            raise LockBusy(f"lock ocupado: {path}") from exc
        yield
    finally:
        fcntl_handle.close()


def _validate_sidecar_entry(expected_backups: Path, item: dict[str, Any]) -> Path:
    name = str(item.get("name", ""))
    if not CANONICAL_SIDECAR_RE.fullmatch(name):
        raise ValueError(f"manifiesto inválido: sidecar inseguro: {name}")
    sidecar = expected_backups / name
    if sidecar.parent.resolve() != expected_backups:
        raise ValueError(f"manifiesto inválido: ruta de sidecar fuera de backups_pg: {name}")
    if sidecar.is_symlink() or not sidecar.is_file():
        raise ValueError(f"manifiesto inválido: sidecar no regular: {name}")
    stat = sidecar.stat()
    if (
        stat.st_size != item.get("size")
        or stat.st_mtime != item.get("mtime")
        or sha256_file(sidecar) != str(item.get("sha256", ""))
    ):
        raise ValueError(f"manifiesto inválido: checksum del sidecar cambió: {name}")
    return sidecar


def apply_manifest(
    manifest_path: Path | str,
    backups_dir: Path | str | None = None,
    state_dir: Path | str | None = None,
    pg_restore_runner: PgRestoreRunner | None = None,
    lock_path: str | None = None,
    remote_evidence: RemoteEvidenceProvider | None = None,
    *,
    signing_key: bytes | None = None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    document = load_manifest(manifest_path, key=signing_key)
    payload = _manifest_payload(document)
    expected_backups = Path(backups_dir or str(payload.get("backups_dir", ""))).resolve()
    expected_state = Path(state_dir or str(payload.get("state_dir", ""))).resolve()
    if Path(str(payload.get("backups_dir", ""))).resolve() != expected_backups:
        raise ValueError("manifiesto inválido: backups_dir no coincide")
    if Path(str(payload.get("state_dir", ""))).resolve() != expected_state:
        raise ValueError("manifiesto inválido: state_dir no coincide")
    runner = pg_restore_runner or run_pg_restore_list
    delete_items = payload.get("delete", [])
    if not isinstance(delete_items, list):
        raise ValueError("manifiesto inválido: delete debe ser una lista")
    if payload.get("remote_verified") is not True:
        raise ValueError("manifiesto inválido: sin verificación remota")
    if remote_evidence is None:
        raise ValueError("apply requiere verificación remota activa")
    protected_items = payload.get("protected", [])
    if not isinstance(protected_items, list):
        raise ValueError("manifiesto inválido: protected debe ser una lista")
    protected = frozenset(str(item) for item in protected_items)
    if any(not CANONICAL_DUMP_RE.fullmatch(name) for name in protected):
        raise ValueError("manifiesto inválido: protected contiene nombres inseguros")
    delete_names = {str(item.get("name", "")) for item in delete_items if isinstance(item, dict)}
    if len(delete_names) != sum(isinstance(item, dict) for item in delete_items):
        raise ValueError("manifiesto inválido: entradas delete duplicadas")
    if protected & delete_names:
        raise ValueError("manifiesto inválido: candidato protegido")

    sidecar_items = payload.get("sidecar_cleanup", [])
    if not isinstance(sidecar_items, list) or any(
        not isinstance(item, dict) for item in sidecar_items
    ):
        raise ValueError("manifiesto inválido: sidecar_cleanup incorrecto")
    sidecar_by_dump: dict[str, dict[str, Any]] = {}
    for item in sidecar_items:
        sidecar_name = str(item.get("name", ""))
        if not CANONICAL_SIDECAR_RE.fullmatch(sidecar_name):
            raise ValueError(f"manifiesto inválido: sidecar inseguro: {sidecar_name}")
        dump_name = sidecar_name[: -len(".sha256")]
        if dump_name not in delete_names:
            raise ValueError(f"manifiesto inválido: sidecar sin candidato: {sidecar_name}")
        sidecar_by_dump[dump_name] = item

    deleted: list[str] = []
    sidecar_deleted: list[str] = []
    validated: list[tuple[str, Path, dict[str, Any], dict[str, Any] | None]] = []
    with retention_lock(lock_path):
        report = plan(
            expected_backups,
            expected_state,
            now=now,
            pg_restore_runner=runner,
            protected=protected,
            remote_evidence=remote_evidence,
        )
        allowed = set(report["delete_candidates"])
        for item in delete_items:
            if not isinstance(item, dict):
                raise ValueError("manifiesto inválido: entrada delete incorrecta")
            name = str(item.get("name", ""))
            if not CANONICAL_DUMP_RE.fullmatch(name):
                raise ValueError(f"manifiesto inválido: nombre de candidato inseguro: {name}")
            target = expected_backups / name
            if target.parent.resolve() != expected_backups:
                raise ValueError(f"manifiesto inválido: ruta fuera de backups_pg: {name}")
            if target.is_symlink() or not target.is_file():
                raise ValueError(f"manifiesto inválido: candidato no regular: {name}")
            record = report["records"].get(name)
            if record is None:
                raise ValueError(f"manifiesto inválido: candidato no existe en preflight: {name}")
            if record["size"] != item.get("size"):
                raise ValueError(f"manifiesto inválido: tamaño del candidato cambió: {name}")
            if record["sha256"] != str(item.get("sha256", "")):
                raise ValueError(f"manifiesto inválido: checksum del candidato cambió: {name}")
            if record["mtime"] != item.get("mtime"):
                raise ValueError(f"manifiesto inválido: mtime del candidato cambió: {name}")
            sidecar_item = sidecar_by_dump.get(name)
            if sidecar_item is not None:
                _validate_sidecar_entry(expected_backups, sidecar_item)
            if name not in allowed:
                failure = _remote_verification_failure(record)
                if failure is not None:
                    raise RemoteVerificationError(
                        f"verificación remota falló para {name}: {failure}"
                    )
                raise ValueError(f"manifiesto inválido: {name} ya no es candidato válido")
            validated.append((name, target, dict(item), sidecar_item))

        fresh_report = plan(
            expected_backups,
            expected_state,
            now=now,
            pg_restore_runner=runner,
            protected=protected,
            remote_evidence=remote_evidence,
        )
        fresh_allowed = set(fresh_report["delete_candidates"])

        def validate_before_unlink(item: dict[str, Any], target: Path, name: str) -> None:
            if target.is_symlink() or not target.is_file():
                raise ValueError(f"manifiesto inválido: candidato cambió antes de borrarlo: {name}")
            final_stat = target.stat()
            if (
                final_stat.st_size != item.get("size")
                or final_stat.st_mtime != item.get("mtime")
                or sha256_file(target) != str(item.get("sha256", ""))
            ):
                raise ValueError(f"manifiesto inválido: contenido del candidato cambió: {name}")

        for name, target, item, sidecar_item in validated:
            if name not in fresh_allowed:
                fresh_record = fresh_report["records"].get(name) or {}
                failure = _remote_verification_failure(fresh_record)
                if failure is not None:
                    raise RemoteVerificationError(
                        f"verificación remota falló para {name}: {failure}"
                    )
                raise ValueError(f"manifiesto inválido: {name} ya no es candidato válido")
            validate_before_unlink(item, target, name)
            fresh_record = fresh_report["records"][name]
            evidence = _call_remote_evidence(remote_evidence, name, fresh_record)
            remote_record = {
                **fresh_record,
                "remote_evidence": True,
                "remote_evidence_details": evidence,
            }
            failure = _remote_verification_failure(remote_record)
            if failure is not None:
                raise RemoteVerificationError(f"verificación remota falló para {name}: {failure}")
            if sidecar_item is not None:
                _validate_sidecar_entry(expected_backups, sidecar_item)
                validate_before_unlink(item, target, name)
            target.unlink()
            deleted.append(name)
            if sidecar_item is not None:
                sidecar = _validate_sidecar_entry(expected_backups, sidecar_item)
                sidecar.unlink()
                sidecar_deleted.append(str(sidecar_item["name"]))

    return {"deleted": deleted, "sidecar_deleted": sidecar_deleted, "manifest": str(manifest_path)}


def _runner_from_arg(value: str) -> PgRestoreRunner:
    if value == "ok":
        return lambda path: None
    return run_pg_restore_list


def _print_report(report: dict[str, Any]) -> None:
    print(f"GENERATED_AT={report['generated_at']}")
    print(f"REMOTE_VERIFICATION_ENABLED={report['remote_verification_enabled']}")
    print(f"BACKUPS_DIR={report['backups_dir']}")
    print(f"STATE_DIR={report['state_dir']}")
    print(f"KEEP_COUNT={len(report['keep'])}")
    print(f"KEEP={','.join(report['keep'])}")
    print(f"DELETE_CANDIDATES_COUNT={len(report['delete_candidates'])}")
    print(f"DELETE_CANDIDATES={','.join(report['delete_candidates'])}")
    print(f"INVESTIGATE_COUNT={len(report['investigate'])}")
    print(f"INVESTIGATE={','.join(report['investigate'])}")
    print(f"PRESERVED_COUNT={len(report['preserved'])}")
    print(f"ORPHAN_MARKERS={','.join(report['orphan_markers'])}")
    print(
        f"REMOTE_MARKERS_WITHOUT_LOCAL_COPY={','.join(report['remote_markers_without_local_copy'])}"
    )
    print(
        f"INVESTIGATION_CATEGORIES={json.dumps(report['investigation_categories'], sort_keys=True)}"
    )
    print(f"FINDINGS={','.join(report['findings'])}")
    print(f"SPACE_RECLAIMABLE={report['space_reclaimable']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Planificador local de retención de backups PostgreSQL"
    )
    parser.add_argument("--mode", choices=("dry-run", "plan", "apply"), default="dry-run")
    parser.add_argument("--backups-dir", type=Path, default=DEFAULT_BACKUPS_DIR)
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    parser.add_argument("--now", type=parse_now, default=None)
    parser.add_argument("--pg-restore-runner", choices=("system", "ok"), default="system")
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--emit-manifest", type=Path, default=None)
    parser.add_argument("--lock-path", default=None)
    parser.add_argument("--remote-verify", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.mode == "apply":
        if args.manifest is None:
            print("ERROR: --apply exige --manifest explícito", file=sys.stderr)
            return EXIT_USAGE
        if not args.remote_verify:
            print("ERROR: --apply exige --remote-verify", file=sys.stderr)
            return EXIT_USAGE
        if args.emit_manifest is not None:
            print("ERROR: --apply no permite --emit-manifest", file=sys.stderr)
            return EXIT_USAGE
    if args.emit_manifest is not None and not args.remote_verify:
        print("ERROR: --emit-manifest exige --remote-verify", file=sys.stderr)
        return EXIT_USAGE

    remote_evidence: RemoteEvidenceProvider | None = None
    if args.remote_verify:
        try:
            remote_evidence = s3_remote_evidence_provider()
        except Exception as exc:
            print(f"ERROR: remote-verify no disponible: {exc}", file=sys.stderr)
            return EXIT_PLAN_FAILED

    if args.mode == "apply":
        try:
            result = apply_manifest(
                args.manifest,
                backups_dir=args.backups_dir,
                state_dir=args.state_dir,
                pg_restore_runner=_runner_from_arg(args.pg_restore_runner),
                lock_path=args.lock_path,
                remote_evidence=remote_evidence,
                now=args.now,
            )
        except LockBusy as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return EXIT_LOCK_BUSY
        except RemoteVerificationError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return EXIT_REMOTE_VERIFICATION_FAILED
        except (OSError, TypeError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return EXIT_MANIFEST_INVALID
        if args.json:
            print(
                json.dumps(
                    {"deleted": result["deleted"], "manifest": result["manifest"]}, sort_keys=True
                )
            )
        else:
            print(f"APPLY_OK deleted={','.join(result['deleted'])}")
        return EXIT_OK

    try:
        report = plan(
            args.backups_dir,
            args.state_dir,
            now=args.now,
            pg_restore_runner=_runner_from_arg(args.pg_restore_runner),
            remote_evidence=remote_evidence,
        )
    except (FileNotFoundError, OSError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_PLAN_FAILED

    if args.emit_manifest is not None:
        try:
            manifest_path = build_manifest(report, args.emit_manifest, now=args.now)
        except (OSError, TypeError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return EXIT_MANIFEST_INVALID
        if args.json:
            print(f"MANIFEST={manifest_path}", file=sys.stderr)
        else:
            print(f"MANIFEST={manifest_path}")

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False))
        return EXIT_OK

    _print_report(report)
    if args.mode == "plan":
        print("PLAN_MODE sin cambios en disco")
    else:
        print("DRY_RUN sin cambios en disco")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
