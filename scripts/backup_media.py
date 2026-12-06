"""Backup de archivos de media (imágenes de identidad visual).

Crea un tarball comprimido (tar.gz) de todos los archivos en el directorio de
media configurado por TURNOBOT_MEDIA_DIR, genera un manifiesto JSON con
SHA-256 por archivo, sube el paquete a S3 bajo el prefijo media/YYYY/MM/,
verifica la copia remota y deja un marcador .uploaded en
state/s3_backup_uploads/.

No conserva copias permanentes en el filesystem que contiene las imágenes: el
tarball se genera en un área de staging junto al directorio configurado, se sube
a S3, se verifica remotamente y luego se limpia el área de staging. El script no
determina si ese filesystem es raíz o un volumen montado.

Consistencia:
- El script comparte con la aplicación el lock exclusivo del árbol de media.
- Se comparan tamaño y SHA-256 de cada archivo al recopilarlo y archivarlo;
  un cambio detectado hace fallar el backup, no publica una copia incompleta.

No modifica scripts existentes de PostgreSQL ni de subida S3; es un script
independiente y autónomo.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import re
import stat as stat_module
import sys
import tarfile
import tempfile
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO

from application.media_lock import (
    MediaLockError,
    MediaLockTimeoutError,
    exclusive_media_lock,
    resolve_media_dir,
)
from scripts.verify_media_backup import verify_backup

try:
    import boto3  # type: ignore[import-untyped]
    from botocore.config import Config  # type: ignore[import-untyped]
    from botocore.exceptions import (  # type: ignore[import-untyped]
        ClientError,
        ConnectionClosedError,
        ConnectTimeoutError,
        EndpointConnectionError,
        ReadTimeoutError,
    )
    from botocore.exceptions import ConnectionError as BotocoreConnectionError

    HAS_BOTO3 = True
except ImportError:  # pragma: no cover - boto3 opcional en entornos sin AWS
    HAS_BOTO3 = False

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

BUCKET = "turnobot-backups-528120377808-us-east-2-an"
REGION = "us-east-2"
MEDIA_S3_PREFIX = "media"
CHUNK_SIZE = 1024 * 1024
MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 1.0
UUID4_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
FILENAME_RE = re.compile(r"^[A-Z0-9_-]+\.(?:png|jpe?g|webp|ico|gif)$", re.IGNORECASE)
BUSINESS_DIR_RE = re.compile(r"^business_\d+$")
TEMP_UPLOAD_NAME_RE = re.compile(r"^\.[0-9a-f]{32}\.tmp$")

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_FILE_INVALID = 3
EXIT_EMPTY = 4
EXIT_S3_UPLOAD = 6
EXIT_REMOTE_VERIFY = 7
EXIT_STATE = 8
EXIT_UNVERIFIED = 9
EXIT_CONFIG = 10
EXIT_LOCK_BUSY = 75
EXIT_UNEXPECTED = 1

MANIFEST_NAME = "manifest.json"
SIDECAR_SUFFIX = ".sha256"
MARKER_SUFFIX = ".uploaded"
STAGING_DIR_NAME = ".backup-staging"
MAX_MARKER_BYTES = 512
MAX_TOTAL_BYTES = 1024 * 1024 * 1024  # 1 GB máximo por backup de media
MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB máximo por archivo individual
MAX_FILE_COUNT = 100_000


def sha256_file(path: Path) -> str:
    """Calcula el SHA-256 de un archivo leyéndolo por chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_valid_sha256_hex(value: str) -> bool:
    """Valida que una cadena sea exactamente 64 caracteres hexadecimales."""
    return bool(SHA256_HEX_RE.fullmatch(value))


def is_safe_member_name(name: str) -> bool:
    """Valida que un nombre de archivo dentro del tarball sea seguro.

    Rechaza:
    - Rutas absolutas.
    - Referencias .. (path traversal).
    - Enlaces simbólicos y hardlinks (verificados por separado en el tar).
    - Nombres que escapen de business_<id>/.
    """
    if not name or name.startswith("/") or ".." in name.split("/"):
        return False
    parts = name.split("/")
    if len(parts) != 2:
        return False
    directory_name, file_name = parts
    if not BUSINESS_DIR_RE.fullmatch(directory_name):
        return False
    if not FILENAME_RE.fullmatch(file_name):
        return False
    return True


def get_media_dir() -> Path:
    """Devuelve el directorio de media configurado.

    TURNOBOT_MEDIA_DIR tiene prioridad; si no, ~/.turnobot/media.
    """
    return resolve_media_dir()


def get_staging_dir() -> Path:
    """Directorio de preparación temporal para el backup de media."""
    media_dir = get_media_dir()
    return media_dir.parent / STAGING_DIR_NAME


def get_state_dir() -> Path:
    """Directorio de marcadores .uploaded."""
    media_dir = get_media_dir()
    return media_dir.parent / "state" / "s3_backup_uploads"


def _is_link_or_reparse_point(path_stat: os.stat_result) -> bool:
    reparse_flag = getattr(stat_module, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    attributes = getattr(path_stat, "st_file_attributes", 0)
    return stat_module.S_ISLNK(path_stat.st_mode) or bool(attributes & reparse_flag)


def _validate_regular_media_stat(path: Path, path_stat: os.stat_result) -> None:
    if _is_link_or_reparse_point(path_stat):
        raise ValueError(f"No se permiten symlinks ni reparse points en media: {path}")
    if not stat_module.S_ISREG(path_stat.st_mode):
        raise ValueError(f"Se esperaba un archivo regular de media: {path}")
    if path_stat.st_nlink > 1:
        raise ValueError(f"No se permiten hardlinks de origen en media: {path}")


def _same_file_snapshot(first: os.stat_result, second: os.stat_result) -> bool:
    return (
        first.st_dev == second.st_dev
        and first.st_ino == second.st_ino
        and first.st_size == second.st_size
        and first.st_mtime_ns == second.st_mtime_ns
        and first.st_nlink == second.st_nlink
    )


def _open_validated_media_file(
    path: Path, media_root: Path, inspected_stat: os.stat_result
) -> BinaryIO:
    try:
        relative = path.relative_to(media_root).as_posix()
        resolved = path.resolve(strict=True)
        resolved_relative = resolved.relative_to(media_root).as_posix()
        current_stat = path.lstat()
    except (OSError, ValueError) as exc:
        raise ValueError(f"No se pudo inspeccionar el archivo de media: {path}") from exc

    _validate_regular_media_stat(path, current_stat)
    if relative != resolved_relative or not _same_file_snapshot(inspected_stat, current_stat):
        raise ValueError(f"El archivo cambió durante el backup: {relative}")

    flags = os.O_RDONLY
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise ValueError(f"No se pudo abrir el archivo de media: {relative}") from exc

    try:
        opened_stat = os.fstat(descriptor)
        _validate_regular_media_stat(path, opened_stat)
        if not _same_file_snapshot(current_stat, opened_stat):
            raise ValueError(f"El archivo cambió al abrirlo para el backup: {relative}")
        return os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)
        raise


def _iter_business_directories(media_root: Path) -> Iterator[Path]:
    try:
        business_entries = sorted(os.scandir(media_root), key=lambda entry: entry.name)
    except OSError as exc:
        raise ValueError(f"No se pudo inspeccionar el directorio de media: {media_root}") from exc

    for business_entry in business_entries:
        business_path = media_root / business_entry.name
        try:
            business_stat = business_entry.stat(follow_symlinks=False)
        except OSError as exc:
            raise ValueError(
                f"No se pudo inspeccionar la entrada de media: {business_path}"
            ) from exc
        if _is_link_or_reparse_point(business_stat):
            raise ValueError(f"No se permiten symlinks ni reparse points en media: {business_path}")
        if not stat_module.S_ISDIR(business_stat.st_mode):
            raise ValueError(f"Entrada inesperada en el directorio de media: {business_path}")
        if business_entry.name == "external":
            # Omitir solo el nombre legacy exacto después de validar el directorio.
            continue
        if not BUSINESS_DIR_RE.fullmatch(business_entry.name):
            raise ValueError(f"Directorio de negocio inesperado en media: {business_path}")
        yield business_path


def _inspect_media_entry(
    entry: os.DirEntry[str], business_path: Path, media_root: Path
) -> tuple[Path, str, os.stat_result] | None:
    path = business_path / entry.name
    rel_str = path.relative_to(media_root).as_posix()
    try:
        entry_stat = entry.stat(follow_symlinks=False)
    except OSError as exc:
        raise ValueError(f"No se pudo inspeccionar el archivo de media: {rel_str}") from exc
    if _is_link_or_reparse_point(entry_stat):
        raise ValueError(f"No se permiten symlinks ni reparse points en media: {path}")
    try:
        before = path.lstat()
    except OSError as exc:
        raise ValueError(f"No se pudo inspeccionar el archivo de media: {rel_str}") from exc
    _validate_regular_media_stat(path, before)

    if TEMP_UPLOAD_NAME_RE.fullmatch(entry.name):
        return None
    if not FILENAME_RE.fullmatch(entry.name) or not is_safe_member_name(rel_str):
        raise ValueError(f"Entrada de media inesperada o con extensión no permitida: {rel_str}")
    return path, rel_str, before


def _hash_validated_media_file(
    path: Path, rel_str: str, media_root: Path, before: os.stat_result
) -> str:
    digest = hashlib.sha256()
    try:
        with _open_validated_media_file(path, media_root, before) as handle:
            for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
                digest.update(chunk)
            after_handle = os.fstat(handle.fileno())
        after_path = path.lstat()
    except OSError as exc:
        raise ValueError(f"No se pudo leer el archivo de media: {rel_str}") from exc
    _validate_regular_media_stat(path, after_path)
    if not _same_file_snapshot(before, after_handle) or not _same_file_snapshot(before, after_path):
        raise ValueError(f"El archivo cambió durante el backup: {rel_str}")
    return digest.hexdigest()


def _collect_media_entry(
    entry: os.DirEntry[str],
    business_path: Path,
    media_root: Path,
    collected_count: int,
    total_size: int,
) -> tuple[Path, str, int, str] | None:
    inspected = _inspect_media_entry(entry, business_path, media_root)
    if inspected is None:
        return None
    path, rel_str, before = inspected

    if before.st_size <= 0 or before.st_size > MAX_FILE_BYTES:
        raise ValueError(f"Tamaño no permitido para el archivo de media: {rel_str}")
    if collected_count >= MAX_FILE_COUNT:
        raise ValueError("El directorio de media excede la cantidad máxima de archivos")
    if total_size + before.st_size > MAX_TOTAL_BYTES:
        raise ValueError("El directorio de media excede el tamaño total máximo")

    file_sha = _hash_validated_media_file(path, rel_str, media_root, before)
    return path, rel_str, before.st_size, file_sha


def _collect_business_media(
    business_path: Path, media_root: Path, collected_count: int, total_size: int
) -> tuple[list[tuple[Path, str, int, str]], int]:
    try:
        media_entries = sorted(os.scandir(business_path), key=lambda entry: entry.name)
    except OSError as exc:
        raise ValueError(
            f"No se pudo inspeccionar el directorio de media: {business_path}"
        ) from exc

    collected: list[tuple[Path, str, int, str]] = []
    business_size = 0
    for entry in media_entries:
        media_file = _collect_media_entry(
            entry,
            business_path,
            media_root,
            collected_count + len(collected),
            total_size + business_size,
        )
        if media_file is not None:
            collected.append(media_file)
            business_size += media_file[2]
    return collected, business_size


def collect_media_files(media_dir: Path) -> list[tuple[Path, str, int, str]]:
    """Recopila archivos regulares seguros de negocios bajo media_dir.

    Devuelve lista de (ruta_absoluta, ruta_relativa, tamaño, sha256).
    Solo omite el directorio legacy external si es un directorio normal;
    rechaza symlinks, archivos especiales, nombres inseguros y rutas que
    escapen de business_<id>/.
    """
    try:
        root_stat = media_dir.lstat()
    except FileNotFoundError:
        return []
    if _is_link_or_reparse_point(root_stat) or not stat_module.S_ISDIR(root_stat.st_mode):
        raise ValueError(f"El directorio raíz de media no es un directorio regular: {media_dir}")
    media_root = media_dir.resolve(strict=True)
    collected: list[tuple[Path, str, int, str]] = []
    total_size = 0

    for business_path in _iter_business_directories(media_root):
        business_files, business_size = _collect_business_media(
            business_path, media_root, len(collected), total_size
        )
        collected.extend(business_files)
        total_size += business_size

    return collected


def build_manifest(files: list[tuple[Path, str, int, str]]) -> dict[str, Any]:
    """Construye el manifiesto JSON del backup de media."""
    entries: dict[str, dict[str, Any]] = {}
    total_size = 0
    for abs_path, rel_str, size, file_sha in files:
        try:
            file_stat = abs_path.lstat()
            _validate_regular_media_stat(abs_path, file_stat)
            mtime = file_stat.st_mtime
        except OSError as exc:
            raise ValueError(f"No se pudo inspeccionar el archivo de media: {rel_str}") from exc
        entries[rel_str] = {"size": size, "sha256": file_sha, "mtime": mtime}
        total_size += size

    return {
        "version": 1,
        "created_at": dt.datetime.now(dt.UTC).isoformat(),
        "file_count": len(entries),
        "total_size": total_size,
        "files": entries,
    }


def _validate_tarball_files(files: list[tuple[Path, str, int, str]]) -> None:
    if len(files) > MAX_FILE_COUNT:
        raise ValueError("El backup excede la cantidad máxima de archivos")
    if any(size <= 0 or size > MAX_FILE_BYTES for _, _, size, _ in files):
        raise ValueError("El backup contiene un archivo con tamaño no permitido")
    if sum(size for _, _, size, _ in files) > MAX_TOTAL_BYTES:
        raise ValueError("El backup excede el tamaño total máximo")


def _add_manifest_to_tar(tar: tarfile.TarFile, manifest: dict[str, Any]) -> None:
    manifest_bytes = json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False).encode(
        "utf-8"
    )
    if len(manifest_bytes) > MAX_FILE_BYTES:
        raise ValueError("El manifiesto excede el tamaño máximo permitido")
    manifest_info = tarfile.TarInfo(name=MANIFEST_NAME)
    manifest_info.size = len(manifest_bytes)
    manifest_info.mtime = dt.datetime.now(dt.UTC).timestamp()
    tar.addfile(manifest_info, io.BytesIO(manifest_bytes))


def _read_validated_tarball_file(
    media_root: Path, path: Path, rel_str: str, expected_size: int, expected_sha: str
) -> bytes:
    if not is_safe_member_name(rel_str):
        raise ValueError(f"Ruta de media insegura: {rel_str}")
    try:
        before = path.lstat()
        _validate_regular_media_stat(path, before)
        with _open_validated_media_file(path, media_root, before) as handle:
            content = handle.read(MAX_FILE_BYTES + 1)
            after_handle = os.fstat(handle.fileno())
        after_path = path.lstat()
        relative = path.relative_to(media_root).as_posix()
    except (OSError, ValueError) as exc:
        raise ValueError(f"No se pudo leer el archivo de media: {rel_str}") from exc

    actual_sha = hashlib.sha256(content).hexdigest()
    if (
        relative != rel_str
        or len(content) > MAX_FILE_BYTES
        or len(content) <= 0
        or len(content) != expected_size
        or actual_sha != expected_sha
        or not _same_file_snapshot(before, after_handle)
        or not _same_file_snapshot(before, after_path)
    ):
        raise ValueError(f"El archivo cambió durante el backup: {rel_str}")
    return content


def _add_media_file_to_tar(
    tar: tarfile.TarFile, media_root: Path, media_file: tuple[Path, str, int, str], total_size: int
) -> int:
    abs_path, rel_str, expected_size, expected_sha = media_file
    content = _read_validated_tarball_file(
        media_root, abs_path, rel_str, expected_size, expected_sha
    )
    next_total_size = total_size + len(content)
    if next_total_size > MAX_TOTAL_BYTES:
        raise ValueError("El backup excede los límites de archivos o tamaño")

    info = tarfile.TarInfo(name=rel_str)
    info.size = len(content)
    info.mode = 0o644
    info.mtime = dt.datetime.now(dt.UTC).timestamp()
    tar.addfile(info, io.BytesIO(content))
    return next_total_size


def create_tarball(
    media_dir: Path,
    files: list[tuple[Path, str, int, str]],
    manifest: dict[str, Any],
    staging_dir: Path,
) -> Path:
    """Crea un tarball comprimido (tar.gz) con el manifiesto y los archivos.

    Escribe primero en un archivo temporal y luego lo publica atómicamente.
    """
    staging_dir.mkdir(parents=True, exist_ok=True)
    timestamp = dt.datetime.now(dt.UTC).strftime("%Y%m%d-%H%M%S-%f")
    tarball_name = f"turnobot-media-{timestamp}-{uuid.uuid4().hex}.tar.gz"
    tarball_path = staging_dir / tarball_name
    tmp_path = staging_dir / f".{tarball_name}.{uuid.uuid4().hex}.tmp"
    media_root = media_dir.resolve()
    _validate_tarball_files(files)

    try:
        with tarfile.open(tmp_path, "w:gz") as tar:
            _add_manifest_to_tar(tar, manifest)
            total_size = 0
            for media_file in files:
                total_size = _add_media_file_to_tar(tar, media_root, media_file, total_size)

        tmp_path.chmod(0o600)
        os.replace(tmp_path, tarball_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return tarball_path


def compute_tarball_sha256(tarball_path: Path) -> str:
    """Calcula el SHA-256 del archivo tarball."""
    return sha256_file(tarball_path)


def write_sidecar_atomic(tarball_path: Path, checksum: str) -> Path:
    """Escribe el archivo sidecar .sha256 de forma atómica."""
    sidecar = Path(f"{tarball_path}.sha256")
    expected_line = f"{checksum}  {tarball_path.name}\n"
    tmp = sidecar.with_name(f".{sidecar.name}.{os.getpid()}.tmp")
    tmp.write_text(expected_line, encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, sidecar)
    return sidecar


def remote_key_for(tarball_path: Path) -> str:
    """Genera la clave S3 para el tarball de media."""
    match = re.fullmatch(
        r"turnobot-media-(\d{8}-\d{6})(?:-\d{6})?(?:-[0-9a-f]{32})?\.tar\.gz", tarball_path.name
    )
    if not match:
        raise ValueError(f"Nombre de tarball inválido: {tarball_path.name}")
    stamp = dt.datetime.strptime(match.group(1), "%Y%m%d-%H%M%S")
    return f"{MEDIA_S3_PREFIX}/{stamp:%Y}/{stamp:%m}/{tarball_path.name}"


def marker_path_for(state_dir: Path, tarball_path: Path) -> Path:
    return state_dir / f"{tarball_path.name}.uploaded"


def mark_uploaded(state_dir: Path, tarball_path: Path, checksum: str, key: str) -> Path:
    """Escribe el marcador .uploaded de forma atómica."""
    if not is_valid_sha256_hex(checksum):
        raise ValueError(f"Checksum inválido: {checksum}")
    if key != remote_key_for(tarball_path):
        raise ValueError(f"Clave S3 no coincide: {key}")
    state_dir.mkdir(parents=True, exist_ok=True)
    marker = marker_path_for(state_dir, tarball_path)
    tmp = state_dir / f".{marker.name}.{os.getpid()}.tmp"
    s3_uri = f"s3://{BUCKET}/{key}"
    tmp.write_text(f"{checksum}  {s3_uri}\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, marker)
    return marker


def validate_marker_file(marker_path: Path, tarball_path: Path) -> bool:
    """Valida un archivo marcador .uploaded directamente por ruta."""
    if not marker_path.is_file() or marker_path.is_symlink():
        return False
    try:
        if marker_path.stat().st_size > MAX_MARKER_BYTES:
            return False
        content = marker_path.read_text(encoding="utf-8", errors="replace").strip()
        parts = content.split()
        if len(parts) != 2:
            return False
        sha256, s3_uri = parts
        if not is_valid_sha256_hex(sha256):
            return False
        expected_key = remote_key_for(tarball_path)
        if s3_uri != f"s3://{BUCKET}/{expected_key}":
            return False
        local_sha = sha256_file(tarball_path)
        if local_sha != sha256:
            return False
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# S3 (opcional: se importa boto3 solo si está disponible)
# ---------------------------------------------------------------------------


def create_s3_client() -> Any:
    """Crea un cliente S3 usando el instance profile IAM (sin claves estáticas)."""
    if not HAS_BOTO3:
        raise RuntimeError("boto3 no está instalado; no se puede subir a S3")
    config = Config(
        region_name=REGION,
        retries={"max_attempts": 1, "mode": "standard"},
        connect_timeout=10,
        read_timeout=60,
    )
    return boto3.client("s3", config=config)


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
        if code in {
            "SlowDown",
            "ServiceUnavailable",
            "InternalError",
            "RequestTimeout",
            "Throttling",
            "ThrottlingException",
            "RequestThrottled",
            "TooManyRequests",
        }:
            return True
        if status in (429, 500, 502, 503, 504):
            return True
        return False
    return False


def retry_call(label: str, func, *args, **kwargs):
    """Ejecuta una función con reintentos exponenciales para errores transitorios."""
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


def upload_object(
    client: Any, local: Path, key: str, metadata: dict[str, str] | None, content_type: str
) -> None:
    """Sube un archivo a S3 con retry y multipart."""
    extra_args = {"Metadata": metadata or {}, "ContentType": content_type}
    transfer_config = __import__("boto3.s3.transfer", fromlist=["TransferConfig"]).TransferConfig(
        multipart_threshold=64 * 1024 * 1024,
        multipart_chunksize=16 * 1024 * 1024,
        max_concurrency=4,
        use_threads=True,
    )
    retry_call(
        f"upload:{key}",
        client.upload_file,
        str(local),
        BUCKET,
        key,
        ExtraArgs=extra_args,
        Config=transfer_config,
    )


def head_object(client: Any, key: str) -> dict:
    return retry_call("head", client.head_object, Bucket=BUCKET, Key=key)


def download_object(client: Any, key: str, dest: Path) -> None:
    def _dl() -> None:
        client.download_file(BUCKET, key, str(dest))

    retry_call(f"get:{key}", _dl)


def verify_remote(
    client: Any,
    tarball_path: Path,
    tarball_key: str,
    sidecar_path: Path,
    sidecar_key: str,
    local_sha: str,
    local_size: int,
) -> None:
    """Verifica la copia remota del tarball y el sidecar."""
    errors: list[str] = []

    dump_head = head_object(client, tarball_key)
    remote_size = int(dump_head["ContentLength"])
    if remote_size != local_size:
        raise RuntimeError(f"ContentLength tarball remoto={remote_size} local={local_size}")

    side_head = head_object(client, sidecar_key)
    remote_side_size = int(side_head["ContentLength"])
    local_side_size = sidecar_path.stat().st_size
    if remote_side_size > MAX_MARKER_BYTES or local_side_size > MAX_MARKER_BYTES:
        raise RuntimeError("sidecar supera el tamaño máximo permitido")
    elif remote_side_size != local_side_size:
        raise RuntimeError(
            f"ContentLength sidecar remoto={remote_side_size} local={local_side_size}"
        )

    meta_sha = str((dump_head.get("Metadata") or {}).get("sha256", "")).lower()
    if meta_sha != local_sha:
        raise RuntimeError(f"metadata sha256 remota no coincide: {meta_sha!r}")

    with tempfile.TemporaryDirectory(prefix="s3_backup_verify_") as tmp:
        tmp_dir = Path(tmp)
        downloaded_tarball = tmp_dir / tarball_path.name
        downloaded_side = tmp_dir / f"{tarball_path.name}.sha256"
        download_object(client, tarball_key, downloaded_tarball)
        download_object(client, sidecar_key, downloaded_side)

        if downloaded_tarball.stat().st_size != local_size:
            errors.append("tamaño de tarball descargado distinto")

        remote_sha = sha256_file(downloaded_tarball)
        if remote_sha != local_sha:
            errors.append(f"SHA-256 tarball remoto {remote_sha} != local {local_sha}")

        side_text = downloaded_side.read_text(encoding="utf-8", errors="replace").strip()
        expected_sidecar = f"{local_sha}  {tarball_path.name}"
        if side_text != expected_sidecar:
            errors.append("sidecar remoto no coincide con el tarball verificado")

    if errors:
        for err in errors:
            print(f"REMOTE_VERIFY_FAIL {err}", flush=True)
        raise RuntimeError("verificación remota fallida")


def run_new_upload(
    client: Any,
    tarball_path: Path,
    sidecar_path: Path,
    local_sha: str,
    local_size: int,
    state_dir: Path,
) -> int:
    """Ejecuta una subida nueva de backup de media a S3."""
    tarball_key = remote_key_for(tarball_path)
    sidecar_key = f"{tarball_key}.sha256"
    metadata = {"sha256": local_sha, "source": "turnobot-media-backup"}

    try:
        upload_object(client, tarball_path, tarball_key, metadata, "application/octet-stream")
        print(f"UPLOAD_OK tarball={tarball_key} bytes={local_size} sha256={local_sha}", flush=True)
        upload_object(client, sidecar_path, sidecar_key, {"sha256": local_sha}, "text/plain")
        print(f"UPLOAD_OK sidecar={sidecar_key}", flush=True)
    except Exception as exc:
        print(f"ERROR: subida fallida: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return EXIT_S3_UPLOAD

    try:
        verify_remote(
            client, tarball_path, tarball_key, sidecar_path, sidecar_key, local_sha, local_size
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return EXIT_REMOTE_VERIFY

    if sha256_file(tarball_path) != local_sha:
        print("ERROR: el archivo local cambió durante la subida", file=sys.stderr, flush=True)
        return EXIT_FILE_INVALID

    try:
        marker = mark_uploaded(state_dir, tarball_path, local_sha, tarball_key)
    except Exception as exc:
        print(f"ERROR: no se pudo registrar el estado local: {exc}", file=sys.stderr, flush=True)
        return EXIT_STATE

    print(f"LOCAL_SHA256_OK {local_sha}", flush=True)
    print(f"UPLOAD_MARKER_OK {marker}", flush=True)
    print("REMOTE_VERIFICATION=OK", flush=True)
    print("S3_RESULT NEW_UPLOAD", flush=True)
    return EXIT_OK


def cleanup_staging(staging_dir: Path, tarball_path: Path) -> None:
    """Elimina el área de staging después de una subida exitosa."""
    sidecar_path = Path(f"{tarball_path}{SIDECAR_SUFFIX}")
    for artifact in (tarball_path, sidecar_path):
        try:
            artifact.unlink(missing_ok=True)
        except OSError as exc:
            print(f"WARNING: no se pudo limpiar staging {artifact}: {exc}", file=sys.stderr)

    if staging_dir.is_dir():
        for pattern in (f".{tarball_path.name}.*.tmp", f".{sidecar_path.name}.*.tmp"):
            for tmp in staging_dir.glob(pattern):
                try:
                    tmp.unlink()
                except OSError as exc:
                    print(f"WARNING: no se pudo limpiar staging {tmp}: {exc}", file=sys.stderr)


def _create_local_backup_locked(
    media_path: Path, staging_dir: Path, *, allow_empty: bool = False
) -> dict[str, Any]:
    """Crea y verifica localmente un backup; el llamador debe poseer el lock exclusivo."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    files = collect_media_files(media_path)
    if not files and not allow_empty:
        print("BACKUP_MEDIA: No hay archivos para respaldar", flush=True)
        return {"status": "EMPTY", "file_count": 0, "tarball_path": None, "exit_code": EXIT_EMPTY}

    manifest = build_manifest(files)
    tarball_path = create_tarball(media_path, files, manifest, staging_dir)
    tarball_sha = compute_tarball_sha256(tarball_path)
    sidecar_path = write_sidecar_atomic(tarball_path, tarball_sha)
    local_verification = verify_backup(tarball_path, sidecar_path)
    if local_verification["status"] != "OK":
        return {
            "status": "FAILED",
            "file_count": len(files),
            "tarball_path": str(tarball_path),
            "sidecar_path": str(sidecar_path),
            "tarball_sha256": tarball_sha,
            "exit_code": EXIT_FILE_INVALID,
            "errors": local_verification["errors"],
        }

    return {
        "status": "LOCAL_VERIFIED",
        "file_count": len(files),
        "tarball_path": str(tarball_path),
        "sidecar_path": str(sidecar_path),
        "tarball_sha256": tarball_sha,
        "exit_code": EXIT_OK,
        "manifest": manifest,
    }


def _complete_backup_upload(
    result: dict[str, Any],
    state_path: Path,
    staging_dir: Path,
    s3_client: Any | None,
    remote_verify: bool,
) -> dict[str, Any]:
    if result["status"] != "LOCAL_VERIFIED":
        return result

    tarball_path = Path(result["tarball_path"])
    sidecar_path = Path(result["sidecar_path"])
    tarball_sha = result["tarball_sha256"]
    exit_code = EXIT_UNVERIFIED
    if remote_verify and HAS_BOTO3:
        state_path.mkdir(parents=True, exist_ok=True)
        client = s3_client if s3_client is not None else create_s3_client()
        exit_code = run_new_upload(
            client, tarball_path, sidecar_path, tarball_sha, tarball_path.stat().st_size, state_path
        )
        if exit_code == EXIT_OK:
            cleanup_staging(staging_dir, tarball_path)
    elif remote_verify:
        print("WARNING: boto3 no disponible; subida a S3 omitida", file=sys.stderr, flush=True)
        exit_code = EXIT_CONFIG

    result["exit_code"] = exit_code
    if exit_code == EXIT_OK:
        result["status"] = "OK"
    elif exit_code == EXIT_UNVERIFIED:
        result["status"] = "UNVERIFIED"
    else:
        result["status"] = "FAILED"
    return result


def backup_media(
    media_dir: str | Path | None = None,
    state_dir: str | Path | None = None,
    s3_client: Any | None = None,
    remote_verify: bool = True,
) -> dict[str, Any]:
    """Crea un backup verificado y, si se solicita, lo publica en S3."""
    media_path = resolve_media_dir(media_dir) if media_dir is not None else get_media_dir()
    media_root = media_path.resolve()
    state_path = Path(state_dir) if state_dir else media_root.parent / "state" / "s3_backup_uploads"
    staging_dir = media_root.parent / STAGING_DIR_NAME

    with exclusive_media_lock(media_path):
        result = _create_local_backup_locked(media_path, staging_dir)

    return _complete_backup_upload(result, state_path, staging_dir, s3_client, remote_verify)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    media_dir: str | None = None
    state_dir: str | Path | None = None
    no_remote = False

    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--media-dir" and i + 1 < len(args):
            media_dir = args[i + 1]
            i += 2
        elif arg == "--state-dir" and i + 1 < len(args):
            state_dir = args[i + 1]
            i += 2
        elif arg == "--no-remote":
            no_remote = True
            i += 1
        elif arg in ("-h", "--help"):
            print(
                "Uso: python scripts/backup_media.py [--media-dir RUTA] [--state-dir RUTA] [--no-remote]"
            )
            return 0
        else:
            print(f"Argumento desconocido: {arg}", file=sys.stderr)
            return EXIT_USAGE

    try:
        result = backup_media(media_dir=media_dir, state_dir=state_dir, remote_verify=not no_remote)
    except MediaLockTimeoutError as exc:
        print(f"BACKUP_MEDIA_LOCK_BUSY: {exc}", file=sys.stderr)
        return EXIT_LOCK_BUSY
    except MediaLockError as exc:
        print(f"BACKUP_MEDIA_LOCK_ERROR: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    if result["status"] == "EMPTY":
        print("BACKUP_MEDIA_EMPTY: no hay archivos para respaldar", file=sys.stderr)
        return result["exit_code"]
    if result["status"] == "OK":
        print(
            f"BACKUP_MEDIA_OK files={result['file_count']} "
            f"sha256={result['tarball_sha256']} "
            f"tarball={result['tarball_path']}"
        )
        return EXIT_OK

    label = "BACKUP_MEDIA_UNVERIFIED" if result["status"] == "UNVERIFIED" else "BACKUP_MEDIA_FAIL"
    print(
        f"{label} exit_code={result['exit_code']} tarball={result['tarball_path']}", file=sys.stderr
    )
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
