"""Crea backups PostgreSQL y media pertenecientes al mismo punto de recuperación."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import uuid
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from application.media import get_media_dir
from application.media_lock import exclusive_media_lock, resolve_media_dir
from scripts import backup_media as media_backup
from scripts import backup_postgresql, upload_s3_backup, verify_backup_postgresql

EXIT_OK = 0
EXIT_UNVERIFIED = 1
EXIT_FAILED = 2
SIDECAR_CONTENT_TYPE = "text/plain"


def _atomic_json(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(_json_bytes(document))
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(0o600)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _json_bytes(document: dict[str, Any]) -> bytes:
    return (json.dumps(document, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _create_json_exclusive(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(_json_bytes(document))
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_remote_keys_absent(client: Any, keys: list[str]) -> None:
    for key in keys:
        existing = upload_s3_backup.retry_call(
            "recovery-key-preflight", _head_remote_if_present, client, key
        )
        if existing is not None:
            raise FileExistsError(f"Se rechaza sobrescribir un objeto S3 existente: {key}")


def _head_remote_if_present(client: Any, key: str) -> dict[str, Any] | None:
    try:
        return client.head_object(Bucket=upload_s3_backup.BUCKET, Key=key)
    except upload_s3_backup.ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        status = int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) or 0)
        if status == 404 or code in {"404", "NoSuchKey", "NotFound"}:
            return None
        raise


def _write_remote_sidecar(local_path: Path, checksum: str, remote_name: str) -> Path:
    sidecar_path = Path(f"{local_path}.sha256")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{sidecar_path.name}.", suffix=".tmp", dir=sidecar_path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(f"{checksum}  {remote_name}\n".encode())
            handle.flush()
            os.fsync(handle.fileno())
        temporary_path.chmod(0o600)
        os.replace(temporary_path, sidecar_path)
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise
    return sidecar_path


def _verify_remote_file(
    client: Any,
    local_path: Path,
    remote_key: str,
    expected_sha256: str,
    expected_metadata_sha256: str,
) -> None:
    metadata = upload_s3_backup.head_object(client, remote_key)
    if int(metadata.get("ContentLength", -1)) != local_path.stat().st_size:
        raise RuntimeError(f"Tamaño remoto incorrecto para {remote_key}")
    remote_metadata_sha = str((metadata.get("Metadata") or {}).get("sha256", "")).lower()
    if remote_metadata_sha != expected_metadata_sha256:
        raise RuntimeError(f"Metadata SHA-256 remota incorrecta para {remote_key}")

    with tempfile.TemporaryDirectory(prefix="recovery-set-verify-") as directory:
        downloaded = Path(directory) / local_path.name
        upload_s3_backup.download_object(client, remote_key, downloaded)
        if (
            downloaded.stat().st_size != local_path.stat().st_size
            or _sha256_file(downloaded) != expected_sha256
        ):
            raise RuntimeError(
                f"El archivo remoto no coincide con el SHA-256 esperado: {remote_key}"
            )


def _verify_uploaded_manifest(
    client: Any, manifest_path: Path, remote_key: str, checksum: str
) -> dict[str, str]:
    sidecar_path = _write_remote_sidecar(manifest_path, checksum, Path(remote_key).name)
    sidecar_key = f"{remote_key}.sha256"
    _require_remote_keys_absent(client, [remote_key, sidecar_key])
    sidecar_checksum = _sha256_file(sidecar_path)
    upload_s3_backup.upload_object(
        client,
        manifest_path,
        remote_key,
        {"sha256": checksum, "source": "turnobot-recovery-set"},
        "application/json",
    )
    upload_s3_backup.upload_object(
        client, sidecar_path, sidecar_key, {"sha256": checksum}, SIDECAR_CONTENT_TYPE
    )

    _verify_remote_file(client, manifest_path, remote_key, checksum, checksum)
    _verify_remote_file(client, sidecar_path, sidecar_key, sidecar_checksum, checksum)
    return {"sidecar_key": sidecar_key, "sidecar_sha256": sidecar_checksum}


def _remove_unverified_completion_objects(client: Any, marker_key: str, sidecar_key: str) -> None:
    """Retira y confirma la ausencia de marcadores incompletos de este conjunto."""
    for key in (marker_key, sidecar_key):
        upload_s3_backup.retry_call(
            "delete-unverified-recovery-marker",
            client.delete_object,
            Bucket=upload_s3_backup.BUCKET,
            Key=key,
        )
        if _head_remote_if_present(client, key) is not None:
            raise RuntimeError(f"El objeto S3 no desapareció después de eliminarlo: {key}")


@dataclass(frozen=True)
class _RecoveryArtifact:
    name: str
    path: Path
    sidecar_path: Path
    key: str
    sha256: str


def _upload_recovery_artifacts(
    client: Any,
    postgres_dump: Path,
    postgres_sha: str,
    media_result: dict[str, Any],
    upload_state: Path,
) -> dict[str, dict[str, str]]:
    media_tarball = Path(media_result["tarball_path"])
    media_sidecar = Path(media_result["sidecar_path"])
    media_sha = str(media_result["tarball_sha256"])
    artifacts = [
        _RecoveryArtifact(
            "postgres",
            postgres_dump,
            upload_s3_backup.write_sidecar_atomic(postgres_dump, postgres_sha),
            upload_s3_backup.remote_key_for(postgres_dump),
            postgres_sha,
        ),
        _RecoveryArtifact(
            "media",
            media_tarball,
            media_sidecar,
            media_backup.remote_key_for(media_tarball),
            media_sha,
        ),
    ]

    _require_remote_keys_absent(
        client, [key for artifact in artifacts for key in (artifact.key, f"{artifact.key}.sha256")]
    )

    for artifact in artifacts:
        upload_s3_backup.upload_object(
            client,
            artifact.path,
            artifact.key,
            {"sha256": artifact.sha256, "source": "turnobot-recovery-set"},
            "application/octet-stream",
        )

    for artifact in artifacts:
        upload_s3_backup.upload_object(
            client,
            artifact.sidecar_path,
            f"{artifact.key}.sha256",
            {"sha256": artifact.sha256},
            SIDECAR_CONTENT_TYPE,
        )

    result: dict[str, dict[str, str]] = {}
    for artifact in artifacts:
        sidecar_path = artifact.sidecar_path
        sidecar_key = f"{artifact.key}.sha256"
        sidecar_sha = _sha256_file(sidecar_path)
        _verify_remote_file(client, artifact.path, artifact.key, artifact.sha256, artifact.sha256)
        _verify_remote_file(client, sidecar_path, sidecar_key, sidecar_sha, artifact.sha256)
        result[artifact.name] = {
            "key": artifact.key,
            "sha256": artifact.sha256,
            "sidecar_key": sidecar_key,
            "sidecar_sha256": sidecar_sha,
        }

    upload_state.mkdir(parents=True, exist_ok=True)
    upload_s3_backup.mark_uploaded(upload_state, postgres_dump, postgres_sha, artifacts[0].key)
    media_backup.mark_uploaded(upload_state, media_tarball, media_sha, artifacts[1].key)
    return result


def _publish_completion_marker(
    client: Any, local_path: Path, remote_key: str, document: dict[str, Any]
) -> dict[str, str]:
    sidecar_key = f"{remote_key}.sha256"
    _require_remote_keys_absent(client, [remote_key, sidecar_key])
    _create_json_exclusive(local_path, document)
    sidecar_path = Path(f"{local_path}.sha256")
    try:
        marker_sha = _sha256_file(local_path)
        sidecar_path = _write_remote_sidecar(local_path, marker_sha, Path(remote_key).name)
        sidecar_sha = _sha256_file(sidecar_path)
        upload_s3_backup.upload_object(
            client, sidecar_path, sidecar_key, {"sha256": marker_sha}, SIDECAR_CONTENT_TYPE
        )
        _verify_remote_file(client, sidecar_path, sidecar_key, sidecar_sha, marker_sha)

        upload_error: Exception | None = None
        try:
            upload_s3_backup.upload_object(
                client,
                local_path,
                remote_key,
                {"sha256": marker_sha, "source": "turnobot-recovery-set-completion"},
                "application/json",
            )
        except Exception as exc:
            upload_error = exc

        try:
            _verify_remote_file(client, local_path, remote_key, marker_sha, marker_sha)
        except Exception as verification_error:
            try:
                _remove_unverified_completion_objects(client, remote_key, sidecar_key)
            except Exception as cleanup_error:
                raise RuntimeError(
                    "No se pudo verificar el marcador y tampoco se confirmó su limpieza "
                    f"remota: {cleanup_error}"
                ) from verification_error
            if upload_error is not None:
                raise RuntimeError(
                    "Falló la subida y no se pudo verificar el marcador; se retiraron el "
                    f"marcador y su sidecar: {verification_error}"
                ) from upload_error
            raise RuntimeError(
                "El marcador remoto no pasó la verificación; se retiraron el marcador y su sidecar"
            ) from verification_error
    finally:
        local_path.unlink(missing_ok=True)
        sidecar_path.unlink(missing_ok=True)
    return {
        "key": remote_key,
        "sha256": marker_sha,
        "sidecar_key": sidecar_key,
        "sidecar_sha256": sidecar_sha,
    }


def backup_recovery_set(
    *,
    media_dir: str | Path | None = None,
    postgres_dir: str | Path | None = None,
    set_dir: str | Path | None = None,
    state_dir: str | Path | None = None,
    s3_client: Any | None = None,
    remote_verify: bool = True,
) -> dict[str, Any]:
    """Captura y registra una pareja consistente de backup PostgreSQL y media."""
    media_root = resolve_media_dir(media_dir) if media_dir is not None else get_media_dir()
    postgres_root = (
        Path(postgres_dir).expanduser() if postgres_dir else backup_postgresql.DEFAULT_BACKUPS_DIR
    )
    recovery_sets = Path(set_dir).expanduser() if set_dir else postgres_root / "recovery_sets"
    upload_state = (
        Path(state_dir).expanduser()
        if state_dir
        else media_root.parent / "state" / "s3_backup_uploads"
    )
    staging_dir = media_root.parent / media_backup.STAGING_DIR_NAME

    with exclusive_media_lock(media_root):
        postgres_dump = backup_postgresql.backup_database(postgres_root, prepare_upload=False)
        verify_backup_postgresql.verify_backup(postgres_dump)
        postgres_sha = backup_postgresql.sha256_file(postgres_dump)
        media_result = media_backup._create_local_backup_locked(
            media_root, staging_dir, allow_empty=True
        )
        if media_result["status"] != "LOCAL_VERIFIED":
            raise RuntimeError(
                f"No se pudo crear el backup local de media: {media_result['status']}"
            )

    media_tarball = Path(media_result["tarball_path"])
    media_sha = media_result["tarball_sha256"]
    captured_at = datetime.now(UTC)
    set_id = f"{captured_at.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex}"
    document: dict[str, Any] = {
        "version": 1,
        "set_id": set_id,
        "captured_at": captured_at.isoformat(),
        "consistency": "PostgreSQL dump and media snapshot created under the exclusive media lock",
        "postgres": {
            "filename": postgres_dump.name,
            "sha256": postgres_sha,
            "remote_key": upload_s3_backup.remote_key_for(postgres_dump),
        },
        "media": {
            "filename": media_tarball.name,
            "sha256": media_sha,
            "file_count": media_result["file_count"],
            "remote_key": media_backup.remote_key_for(media_tarball),
        },
        "remote_status": "pending" if remote_verify else "not_requested",
    }
    manifest_path = recovery_sets / f"recovery-set-{set_id}.json"
    _create_json_exclusive(manifest_path, document)

    if not remote_verify:
        return {
            "status": "UNVERIFIED",
            "exit_code": EXIT_UNVERIFIED,
            "manifest_path": str(manifest_path),
            "manifest": document,
        }

    client = s3_client
    remote_manifest_path = manifest_path.with_name(f".{manifest_path.name}.uploading")
    remote_manifest_sidecar = Path(f"{remote_manifest_path}.sha256")
    try:
        if client is None:
            client = media_backup.create_s3_client()
        artifact_objects = _upload_recovery_artifacts(
            client, postgres_dump, postgres_sha, media_result, upload_state
        )
        remote_document = deepcopy(document)
        remote_manifest_key = f"recovery-sets/{captured_at:%Y/%m}/{manifest_path.name}"
        completion_marker_key = (
            f"recovery-sets/{captured_at:%Y/%m}/recovery-set-{set_id}.complete.json"
        )
        remote_document["remote_status"] = "pending"
        remote_document["manifest_remote_key"] = remote_manifest_key
        remote_document["completion_marker_key"] = completion_marker_key
        _create_json_exclusive(remote_manifest_path, remote_document)
        manifest_sha = _sha256_file(remote_manifest_path)
        manifest_integrity = _verify_uploaded_manifest(
            client, remote_manifest_path, remote_manifest_key, manifest_sha
        )
        completion_marker = {
            "version": 1,
            "status": "complete",
            "set_id": set_id,
            "manifest": {"key": remote_manifest_key, "sha256": manifest_sha, **manifest_integrity},
            "artifacts": artifact_objects,
        }
        marker_local_path = manifest_path.with_name(f".{manifest_path.stem}.complete.uploading")
        completion_integrity = _publish_completion_marker(
            client, marker_local_path, completion_marker_key, completion_marker
        )
        remote_document["remote_status"] = "verified"
        remote_document["manifest_sha256"] = manifest_sha
        remote_document["completion_marker"] = completion_integrity
        document = remote_document
        _atomic_json(manifest_path, document)
        remote_manifest_path.unlink(missing_ok=True)
        remote_manifest_sidecar.unlink(missing_ok=True)
        media_backup.cleanup_staging(staging_dir, media_tarball)
    except Exception as exc:
        remote_manifest_path.unlink(missing_ok=True)
        remote_manifest_sidecar.unlink(missing_ok=True)
        document["remote_status"] = "failed"
        document["remote_error"] = f"{type(exc).__name__}: {exc}"
        _atomic_json(manifest_path, document)
        return {
            "status": "FAILED",
            "exit_code": EXIT_FAILED,
            "manifest_path": str(manifest_path),
            "manifest": document,
            "errors": [document["remote_error"]],
        }

    return {
        "status": "OK",
        "exit_code": EXIT_OK,
        "manifest_path": str(manifest_path),
        "manifest": document,
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    options: dict[str, str] = {}
    no_remote = False
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--no-remote":
            no_remote = True
            index += 1
        elif arg in ("--media-dir", "--postgres-dir", "--set-dir", "--state-dir"):
            if index + 1 >= len(args):
                print(f"Falta el valor para {arg}", file=sys.stderr)
                return EXIT_FAILED
            options[arg[2:].replace("-", "_")] = args[index + 1]
            index += 2
        elif arg in ("-h", "--help"):
            print(
                "Uso: python scripts/backup_recovery_set.py "
                "[--media-dir RUTA] [--postgres-dir RUTA] [--set-dir RUTA] "
                "[--state-dir RUTA] [--no-remote]"
            )
            return EXIT_OK
        else:
            print(f"Argumento desconocido: {arg}", file=sys.stderr)
            return EXIT_FAILED

    try:
        result = backup_recovery_set(**options, remote_verify=not no_remote)
    except Exception as exc:
        print(f"RECOVERY_SET_FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_FAILED
    print(f"RECOVERY_SET_{result['status']} manifest={result['manifest_path']}", flush=True)
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
