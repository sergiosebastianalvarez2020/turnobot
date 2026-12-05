"""Pruebas para el sistema de backup y restauración de media (scripts/backup_media.py,
scripts/verify_backup_backup.py, scripts/restore_media_backup.py).

Utiliza Pillow para generar imágenes PNG de prueba sin usar credenciales ni el bucket
de producción.
"""

from __future__ import annotations

import hashlib
import io
import json
import multiprocessing
import os
import subprocess
import sys
import tarfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import boto3  # type: ignore[import-untyped]
import boto3.s3.transfer  # type: ignore[import-untyped]
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError  # type: ignore[import-untyped]
from botocore.stub import Stubber  # type: ignore[import-untyped]
from PIL import Image

import scripts.backup_media as backup_media_script
import scripts.backup_postgresql as backup_postgresql_script
import scripts.backup_retention as backup_retention_script
import scripts.restore_media_backup as restore_media_script
import scripts.upload_s3_backup as upload_s3_backup_script
from application.media import get_media_dir as app_get_media_dir
from application.media_lock import (
    MediaLockError,
    exclusive_media_lock,
    media_lock_path,
    resolve_media_dir,
    restore_journal_path,
    shared_media_write_lock,
)
from scripts import backup_recovery_set as recovery_set_script
from scripts.backup_media import (
    EXIT_EMPTY,
    EXIT_OK,
    EXIT_REMOTE_VERIFY,
    EXIT_S3_UPLOAD,
    EXIT_UNVERIFIED,
    backup_media,
    build_manifest,
    cleanup_staging,
    collect_media_files,
    create_tarball,
    is_safe_member_name,
    marker_path_for,
    remote_key_for,
    run_new_upload,
    sha256_file,
    upload_object,
    validate_marker_file,
    write_sidecar_atomic,
)
from scripts.restore_media_backup import restore_media
from scripts.verify_media_backup import verify_backup
from tests.media_lock_worker import (
    attempt_exclusive_lock,
    attempt_shared_lock,
    attempt_then_hold_shared_lock,
    exit_while_holding_shared_lock,
    hold_shared_lock,
)

pytestmark = pytest.mark.no_pg

# ---------------------------------------------------------------------------
# Utilidades de prueba
# ---------------------------------------------------------------------------


def make_png(
    path: Path, size: tuple[int, int] = (64, 64), color: tuple[int, int, int] = (255, 0, 0)
) -> None:
    """Crea un archivo PNG válido en la ruta dada."""
    img = Image.new("RGB", size, color)
    img.save(path, format="PNG")


def make_valid_backup_dir(tmp_path: Path, num_files: int = 3) -> Path:
    """Crea un directorio de media con imágenes PNG de prueba."""
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    for i in range(num_files):
        business_dir = media_dir / f"business_{i + 1}"
        business_dir.mkdir(parents=True)
        make_png(business_dir / f"logo_{'a' * 32}.png")
        make_png(business_dir / f"cover_{'b' * 32}.png")
    return media_dir


def read_tarball_member(tarball_path: Path, member_name: str) -> bytes:
    """Lee un miembro del tarball y devuelve sus bytes."""
    with tarfile.open(tarball_path, "r:gz") as tar:
        member = tar.getmember(member_name)
        f = tar.extractfile(member)
        assert f is not None
        return f.read()


class MockS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], tuple[bytes, dict[str, str]]] = {}
        self.upload_calls: list[str] = []
        self.content_types: dict[str, str] = {}
        self.download_calls: list[str] = []
        self.head_calls: list[str] = []
        self.upload_failures = 0
        self.download_failures: dict[str, int] = {}
        self.corrupt_download_keys: set[str] = set()
        self.sidecar_override: str | None = None

    def upload_file(
        self, filename: str, bucket: str, key: str, ExtraArgs: dict[str, Any], Config: Any
    ) -> None:
        self.upload_calls.append(key)
        self.content_types[key] = ExtraArgs["ContentType"]
        if self.upload_failures:
            self.upload_failures -= 1
            raise EndpointConnectionError(endpoint_url="https://s3.mock.invalid")
        body = Path(filename).read_bytes()
        if key.endswith(".sha256") and self.sidecar_override is not None:
            body = self.sidecar_override.encode("utf-8")
        self.objects[(bucket, key)] = (body, ExtraArgs["Metadata"])

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, object]:
        self.head_calls.append(Key)
        try:
            body, metadata = self.objects[(Bucket, Key)]
        except KeyError as exc:
            raise ClientError(
                {
                    "Error": {"Code": "404", "Message": "Not found"},
                    "ResponseMetadata": {"HTTPStatusCode": 404},
                },
                "HeadObject",
            ) from exc
        return {"ContentLength": len(body), "Metadata": metadata}

    def download_file(self, bucket: str, key: str, filename: str) -> None:
        self.download_calls.append(key)
        remaining = self.download_failures.get(key, 0)
        if remaining:
            self.download_failures[key] = remaining - 1
            raise EndpointConnectionError(endpoint_url="https://s3.mock.invalid")
        body, _metadata = self.objects[(bucket, key)]
        if key in self.corrupt_download_keys and body:
            body = body[:-1] + bytes([body[-1] ^ 1])
        Path(filename).write_bytes(body)

    def delete_object(self, *, Bucket: str, Key: str) -> None:
        self.objects.pop((Bucket, Key), None)


class RecoverySetFailureS3Client(MockS3Client):
    def __init__(self, failure_point: str) -> None:
        super().__init__()
        self.failure_point = failure_point

    def upload_file(
        self, filename: str, bucket: str, key: str, ExtraArgs: dict[str, Any], Config: Any
    ) -> None:
        self.upload_calls.append(key)
        self.content_types[key] = ExtraArgs["ContentType"]
        fail_before_store = (
            (self.failure_point == "file_upload" and not key.endswith(".sha256"))
            or (self.failure_point == "sidecar_upload" and key.endswith(".sha256"))
            or (
                self.failure_point == "manifest_sidecar_upload"
                and key.startswith("recovery-sets/")
                and key.endswith(".json.sha256")
                and ".complete.json" not in key
            )
            or (
                self.failure_point == "marker_sidecar_upload"
                and key.endswith(".complete.json.sha256")
            )
            or (self.failure_point == "final_publish" and key.endswith(".complete.json"))
        )
        if fail_before_store:
            raise RuntimeError(f"simulated upload failure: {key}")
        body = Path(filename).read_bytes()
        self.objects[(bucket, key)] = (body, ExtraArgs["Metadata"])
        if self.failure_point == "marker_after_store" and key.endswith(".complete.json"):
            raise RuntimeError(f"simulated lost upload response: {key}")

    def download_file(self, bucket: str, key: str, filename: str) -> None:
        self.download_calls.append(key)
        if (
            self.failure_point == "download"
            and key.startswith("recovery-sets/")
            and key.endswith(".json")
            and ".complete.json" not in key
        ):
            raise RuntimeError(f"simulated download failure: {key}")
        if self.failure_point == "completion_download" and key.endswith(".complete.json"):
            raise RuntimeError(f"simulated completion marker download failure: {key}")
        body, _metadata = self.objects[(bucket, key)]
        if (
            self.failure_point == "hash"
            and key.startswith("recovery-sets/")
            and key.endswith(".json")
            and ".complete.json" not in key
            and body
        ):
            body = body[:-1] + bytes([body[-1] ^ 1])
        Path(filename).write_bytes(body)


def make_s3_upload(tmp_path: Path) -> tuple[Path, Path, str, int]:
    tarball = tmp_path / "turnobot-media-20261201-235000.tar.gz"
    tarball.write_bytes(b"mocked-backup-payload")
    checksum = sha256_file(tarball)
    sidecar = write_sidecar_atomic(tarball, checksum)
    return tarball, sidecar, checksum, tarball.stat().st_size


def seal_tarball(tarball: Path) -> Path:
    return write_sidecar_atomic(tarball, sha256_file(tarball))


# ---------------------------------------------------------------------------
# Pruebas de backup_media.py
# ---------------------------------------------------------------------------


def test_sha256_file(tmp_path: Path) -> None:
    """Debe calcular el SHA-256 correcto de un archivo."""
    f = tmp_path / "test.txt"
    f.write_text("hello world")
    expected = hashlib.sha256(b"hello world").hexdigest()
    assert sha256_file(f) == expected


def test_app_backup_and_restore_share_canonical_lock_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    media_root = tmp_path / "persistent" / "media"
    expected_lock = tmp_path / "persistent" / ".media.lock"
    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_root))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_PATH", str(expected_lock))

    assert app_get_media_dir() == media_root
    assert backup_media_script.get_media_dir() == media_root
    assert media_lock_path() == expected_lock
    assert media_lock_path(app_get_media_dir()) == expected_lock
    assert media_lock_path(backup_media_script.get_media_dir()) == expected_lock

    observed_lock_paths: list[Path] = []
    actual_backup_lock = backup_media_script.exclusive_media_lock
    actual_restore_lock = restore_media_script.exclusive_media_lock

    @contextmanager
    def observe_lock(target: str | Path, **kwargs: Any):
        observed_lock_paths.append(media_lock_path(target))
        actual_lock = (
            actual_restore_lock if kwargs.get("allow_pending_restore") else actual_backup_lock
        )
        with actual_lock(target, **kwargs):
            yield

    monkeypatch.setattr(backup_media_script, "exclusive_media_lock", observe_lock)
    monkeypatch.setattr(restore_media_script, "exclusive_media_lock", observe_lock)

    make_valid_backup_dir(media_root.parent, num_files=1)
    backup_result = backup_media_script.backup_media(media_root, remote_verify=False)
    assert backup_result["status"] == "UNVERIFIED"
    result = restore_media(str(backup_result["tarball_path"]), replace_existing=True)

    assert result["status"] == "OK"
    assert observed_lock_paths == [expected_lock, expected_lock]
    assert expected_lock.is_file()
    assert app_get_media_dir() == resolve_media_dir()


def test_lock_defaults_are_shared_when_lock_variable_is_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "user-home"
    monkeypatch.setattr(Path, "home", lambda *_args: home)
    monkeypatch.delenv("TURNOBOT_MEDIA_DIR", raising=False)
    monkeypatch.delenv("TURNOBOT_MEDIA_LOCK_PATH", raising=False)

    expected_media = home / ".turnobot" / "media"
    expected_lock = home / ".turnobot" / ".media.lock"
    assert app_get_media_dir() == expected_media
    assert backup_media_script.get_media_dir() == expected_media
    assert restore_media_script.resolve_media_dir() == expected_media
    assert media_lock_path() == expected_lock
    assert media_lock_path(backup_media_script.get_media_dir()) == expected_lock
    with shared_media_write_lock(app_get_media_dir()):
        assert expected_lock.is_file()
    with exclusive_media_lock(backup_media_script.get_media_dir()):
        assert media_lock_path() == expected_lock


def test_relative_media_and_lock_paths_are_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    relative_media = Path("..") / "turnobot-lock-test" / "media"
    project_root = Path(__file__).resolve().parents[1]
    expected_media = (project_root / relative_media).resolve()
    expected_lock = expected_media.parent / ".media.lock"
    monkeypatch.chdir(project_root.parent)
    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(relative_media))
    monkeypatch.setenv(
        "TURNOBOT_MEDIA_LOCK_PATH", str(Path("..") / "turnobot-lock-test" / ".media.lock")
    )

    assert resolve_media_dir() == expected_media
    assert media_lock_path() == expected_lock


def test_lock_rejects_configuration_mismatch_and_repository_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    media_root = tmp_path / "media"
    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_root))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_PATH", str(tmp_path / "other.lock"))

    with pytest.raises(MediaLockError, match="ruta canónica"):
        media_lock_path()
    with pytest.raises(MediaLockError, match="no coincide con TURNOBOT_MEDIA_DIR"):
        media_lock_path(tmp_path / "other-media")

    monkeypatch.delenv("TURNOBOT_MEDIA_LOCK_PATH")
    monkeypatch.delenv("TURNOBOT_MEDIA_DIR")
    with pytest.raises(MediaLockError, match="dentro del repositorio"):
        media_lock_path(Path(__file__).resolve().parents[1] / "media")

    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_PATH", "")
    with pytest.raises(MediaLockError, match="definida pero vacía"):
        media_lock_path()
    monkeypatch.delenv("TURNOBOT_MEDIA_LOCK_PATH")
    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", "")
    with pytest.raises(MediaLockError, match="TURNOBOT_MEDIA_DIR está definida pero vacía"):
        resolve_media_dir()


def test_lock_open_failure_is_explicit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    non_directory = tmp_path / "not-a-directory"
    non_directory.write_text("block parent creation", encoding="utf-8")
    media_root = non_directory / "media"
    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_root))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_PATH", str(non_directory / ".media.lock"))

    with pytest.raises(MediaLockError) as error:
        with exclusive_media_lock():
            pytest.fail("un lock no disponible no debe ejecutarse")
    assert "lock" in str(error.value).lower() or "directorio" in str(error.value).lower()


def test_lock_rejects_a_symlinked_lock_file(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    media_root.mkdir()
    lock_path = media_lock_path(media_root)
    target = tmp_path / "target"
    target.write_text("unchanged", encoding="utf-8")
    try:
        lock_path.symlink_to(target)
    except OSError:
        pytest.skip("el entorno no permite crear symlinks")

    with pytest.raises(MediaLockError, match="symlink"):
        with exclusive_media_lock(media_root):
            pytest.fail("el lock no debe seguir un symlink")
    assert target.read_text(encoding="utf-8") == "unchanged"


def test_lock_timeout_configuration_rejects_nonpositive_and_nonfinite_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_INTERACTIVE_TIMEOUT_SECONDS", "0")
    with pytest.raises(MediaLockError, match="mayor que cero"):
        with shared_media_write_lock(tmp_path / "media"):
            pytest.fail("un timeout inválido no debe adquirir el lock")

    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_LONG_TIMEOUT_SECONDS", "inf")
    with pytest.raises(MediaLockError, match="finito"):
        with exclusive_media_lock(tmp_path / "media"):
            pytest.fail("un timeout inválido no debe adquirir el lock")


def test_lock_timeout_configuration_rejects_non_numeric_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_INTERACTIVE_TIMEOUT_SECONDS", "not-a-number")
    with pytest.raises(MediaLockError, match="Timeout de lock inválido"):
        with shared_media_write_lock(tmp_path / "media"):
            pytest.fail("un timeout no numérico no debe adquirir el lock")


def test_lock_file_is_persistent_and_not_replaced(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    path = media_lock_path(media_root)
    with shared_media_write_lock(media_root):
        assert path.is_file()
        original_stat = path.stat()
    with exclusive_media_lock(media_root):
        assert path.is_file()
    final_stat = path.stat()

    assert final_stat.st_ino == original_stat.st_ino


def test_media_locks_reject_pending_restore_journal(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    journal = restore_journal_path(media_root)
    journal.write_text("{}", encoding="utf-8")

    with pytest.raises(MediaLockError, match="restauración de media pendiente"):
        with shared_media_write_lock(media_root):
            pytest.fail("no se deben permitir escrituras durante una restauración pendiente")

    with pytest.raises(MediaLockError, match="restauración de media pendiente"):
        with exclusive_media_lock(media_root):
            pytest.fail("no se debe iniciar un backup con una restauración pendiente")

    with exclusive_media_lock(media_root, allow_pending_restore=True):
        assert journal.is_file()


def test_is_safe_member_name() -> None:
    """Debe validar nombres de archivo seguros y rechazar inseguros."""
    assert is_safe_member_name("business_1/logo_abcd.png") is True
    assert is_safe_member_name("business_1/Logo-Main_1.PnG") is True
    assert is_safe_member_name("business_999/cover_xyz.jpg") is True
    assert is_safe_member_name("../escape.png") is False
    assert is_safe_member_name("/absolute/path.png") is False
    assert is_safe_member_name("not_business/file.png") is False
    assert is_safe_member_name("business_1/../escape.png") is False
    assert is_safe_member_name("business_1/script.html") is False
    assert is_safe_member_name("business_1\\logo.png") is False


def test_collect_media_files(tmp_path: Path) -> None:
    """Debe recolectar archivos PNG válidos de un directorio de media."""
    media_dir = make_valid_backup_dir(tmp_path, num_files=2)
    files = collect_media_files(media_dir)
    assert len(files) == 4  # 2 business * 2 files each
    for abs_path, rel_str, size, file_sha in files:
        assert abs_path.is_file()
        assert rel_str.startswith("business_")
        assert size > 0
        assert len(file_sha) == 64  # SHA-256 hex


def _create_symlink_or_skip(target: Path, link: Path, *, is_directory: bool = False) -> None:
    try:
        os.symlink(target, link, target_is_directory=is_directory)
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows no permite crear symlinks sin privilegios; ejecutar en Linux")
        raise


def test_collect_media_files_rejects_source_hardlinks(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    business_dir = media_dir / "business_1"
    business_dir.mkdir(parents=True)
    external_file = tmp_path / "external.png"
    make_png(external_file)
    os.link(external_file, business_dir / "logo.png")

    with pytest.raises(ValueError, match="hardlinks de origen"):
        collect_media_files(media_dir)


def test_collect_media_files_rejects_file_symlinks(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    business_dir = media_dir / "business_1"
    business_dir.mkdir(parents=True)
    external_file = tmp_path / "external.png"
    make_png(external_file)
    _create_symlink_or_skip(external_file, business_dir / "logo.png")

    with pytest.raises(ValueError, match="symlinks ni reparse points"):
        collect_media_files(media_dir)


def test_collect_media_files_rejects_directory_symlinks(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    external_dir = tmp_path / "external-business"
    external_dir.mkdir()
    make_png(external_dir / "logo.png")
    _create_symlink_or_skip(external_dir, media_dir / "business_1", is_directory=True)

    with pytest.raises(ValueError, match="symlinks ni reparse points"):
        collect_media_files(media_dir)


def test_collect_media_files_rejects_symlinked_media_root(tmp_path: Path) -> None:
    actual_media_dir = tmp_path / "actual-media"
    actual_media_dir.mkdir()
    media_link = tmp_path / "media-link"
    _create_symlink_or_skip(actual_media_dir, media_link, is_directory=True)

    with pytest.raises(ValueError, match="directorio raíz de media"):
        collect_media_files(media_link)


@pytest.mark.parametrize(
    ("entry_name", "is_directory", "message"),
    [
        ("unexpected.txt", False, "Entrada inesperada en el directorio"),
        ("not_a_business", True, "Directorio de negocio inesperado"),
    ],
)
def test_collect_media_files_rejects_unexpected_root_entries(
    tmp_path: Path, entry_name: str, is_directory: bool, message: str
) -> None:
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    unexpected_entry = media_dir / entry_name
    if is_directory:
        unexpected_entry.mkdir()
    else:
        unexpected_entry.write_text("unexpected", encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        collect_media_files(media_dir)


def test_collect_media_files_rejects_special_files(tmp_path: Path) -> None:
    if not hasattr(os, "mkfifo"):
        pytest.skip("Windows no expone mkfifo; ejecutar este caso en Linux")
    media_dir = tmp_path / "media"
    business_dir = media_dir / "business_1"
    business_dir.mkdir(parents=True)
    os.mkfifo(business_dir / "pipe.png")

    with pytest.raises(ValueError, match="archivo regular"):
        collect_media_files(media_dir)


def test_collect_media_files_rejects_unexpected_extensions(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    business_dir = media_dir / "business_1"
    business_dir.mkdir(parents=True)
    (business_dir / "logo.svg").write_text("<svg/>", encoding="utf-8")

    with pytest.raises(ValueError, match="extensión no permitida"):
        collect_media_files(media_dir)


def test_collect_media_files_rejects_file_over_size_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    media_dir = tmp_path / "media"
    business_dir = media_dir / "business_1"
    business_dir.mkdir(parents=True)
    image_path = business_dir / "logo.png"
    make_png(image_path)
    monkeypatch.setattr(backup_media_script, "MAX_FILE_BYTES", image_path.stat().st_size - 1)

    with pytest.raises(ValueError, match="Tamaño no permitido"):
        collect_media_files(media_dir)


def test_collect_media_files_rejects_excess_file_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    monkeypatch.setattr(backup_media_script, "MAX_FILE_COUNT", 1)

    with pytest.raises(ValueError, match="cantidad máxima de archivos"):
        collect_media_files(media_dir)


def test_collect_media_files_rejects_excess_total_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    total_size = sum(path.stat().st_size for path in media_dir.rglob("*.png"))
    monkeypatch.setattr(backup_media_script, "MAX_TOTAL_BYTES", total_size - 1)

    with pytest.raises(ValueError, match="tamaño total máximo"):
        collect_media_files(media_dir)


def test_collect_media_files_excludes_only_known_upload_temps(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    business_dir = media_dir / "business_1"
    temp_upload = business_dir / ".0123456789abcdef0123456789abcdef.tmp"
    temp_upload.write_bytes(b"partial upload")

    files = collect_media_files(media_dir)

    assert len(files) == 2
    assert all(path != temp_upload for path, _relative, _size, _digest in files)


def test_create_tarball(tmp_path: Path) -> None:
    """Debe crear un tarball válido con manifiesto y archivos."""
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    original_contents = {path: path.read_bytes() for path, _, _, _ in files}
    assert "media_dir" not in manifest
    assert all(not Path(rel).is_absolute() for rel in manifest["files"])
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()
    tarball_path = create_tarball(media_dir, files, manifest, staging_dir)
    assert tarball_path.exists()
    assert tarball_path.suffix == ".gz"

    # Verificar que el manifiesto está dentro
    manifest_data = read_tarball_member(tarball_path, "manifest.json")
    parsed = json.loads(manifest_data)
    assert parsed["file_count"] == len(files)
    assert "business_1" in str(parsed["files"])
    assert {path: path.read_bytes() for path, _, _, _ in files} == original_contents


def test_create_tarball_fails_if_source_changes_after_collection(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    changed_file = files[0][0]
    changed_file.write_bytes(b"changed after collection")
    changed_bytes = changed_file.read_bytes()

    with pytest.raises(ValueError, match="cambió durante el backup"):
        create_tarball(media_dir, files, manifest, tmp_path / "staging")

    assert changed_file.read_bytes() == changed_bytes
    assert not list((tmp_path / "staging").glob("turnobot-media-*.tar.gz"))


def test_create_tarball_fails_if_source_is_deleted_after_collection(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    files[0][0].unlink()

    with pytest.raises(ValueError, match="No se pudo leer|cambió"):
        create_tarball(media_dir, files, manifest, tmp_path / "staging")


@pytest.mark.parametrize(
    ("limit_name", "limit_value", "message"),
    [
        ("MAX_FILE_BYTES", 0, "tamaño no permitido"),
        ("MAX_FILE_COUNT", 0, "cantidad máxima"),
        ("MAX_TOTAL_BYTES", 0, "tamaño total máximo"),
    ],
)
def test_create_tarball_rejects_files_over_configured_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit_name: str, limit_value: int, message: str
) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    monkeypatch.setattr(backup_media_script, limit_name, limit_value)

    with pytest.raises(ValueError, match=message):
        create_tarball(media_dir, files, build_manifest(files), tmp_path / "staging")


def test_create_tarball_rejects_oversized_manifest_and_cleans_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    monkeypatch.setattr(backup_media_script, "MAX_FILE_BYTES", 10)

    with pytest.raises(ValueError, match="manifiesto excede el tamaño máximo"):
        create_tarball(media_dir, [], {"payload": "x" * 100}, tmp_path / "staging")

    assert not list((tmp_path / "staging").iterdir())


def test_backup_media_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Prueba completa de backup: crear, verificar integridad."""
    media_dir = make_valid_backup_dir(tmp_path, num_files=2)
    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_dir))

    result = backup_media(
        media_dir=str(media_dir), state_dir=str(tmp_path / "state"), remote_verify=False
    )

    assert result["status"] == "UNVERIFIED"
    assert result["exit_code"] == EXIT_UNVERIFIED
    assert result["file_count"] == 4  # 2 business * 2 files
    assert result["tarball_path"] is not None
    assert result["tarball_sha256"] != ""

    # Verificar que el tarball existe y tiene manifiesto
    tarball_path = Path(result["tarball_path"])
    assert tarball_path.exists()
    manifest_data = read_tarball_member(tarball_path, "manifest.json")
    parsed = json.loads(manifest_data)
    assert parsed["file_count"] == 4
    assert "media_dir" not in parsed
    assert verify_backup(tarball_path, result["sidecar_path"])["status"] == "OK"


def test_backup_media_uses_injected_s3_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_dir))

    clients: list[object] = []

    def fake_run_new_upload(client: object, *_args: object) -> int:
        clients.append(client)
        return 0

    monkeypatch.setattr("scripts.backup_media.HAS_BOTO3", True)
    monkeypatch.setattr("scripts.backup_media.run_new_upload", fake_run_new_upload)
    injected_client = object()

    result = backup_media(
        media_dir=str(media_dir), state_dir=str(tmp_path / "state"), s3_client=injected_client
    )

    assert result["status"] == "OK"
    assert clients == [injected_client]


def test_run_new_upload_verifies_remote_and_marks_success(tmp_path: Path) -> None:
    tarball, sidecar, checksum, size = make_s3_upload(tmp_path)
    client = MockS3Client()
    state_dir = tmp_path / "state"

    result = run_new_upload(client, tarball, sidecar, checksum, size, state_dir)

    tarball_key = remote_key_for(tarball)
    assert result == EXIT_OK
    assert client.upload_calls == [tarball_key, f"{tarball_key}.sha256"]
    assert client.head_calls == [tarball_key, f"{tarball_key}.sha256"]
    assert client.download_calls == [tarball_key, f"{tarball_key}.sha256"]
    assert validate_marker_file(marker_path_for(state_dir, tarball), tarball)


def test_run_new_upload_retries_transient_upload_and_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tarball, sidecar, checksum, size = make_s3_upload(tmp_path)
    client = MockS3Client()
    tarball_key = remote_key_for(tarball)
    client.upload_failures = 1
    client.download_failures[tarball_key] = 1
    sleeps: list[float] = []
    monkeypatch.setattr(backup_media_script.time, "sleep", sleeps.append)

    result = run_new_upload(client, tarball, sidecar, checksum, size, tmp_path / "state")

    assert result == EXIT_OK
    assert client.upload_calls.count(tarball_key) == 2
    assert client.download_calls.count(tarball_key) == 2
    assert sleeps == [1.0, 1.0]


def test_run_new_upload_failure_does_not_create_marker(tmp_path: Path) -> None:
    tarball, sidecar, checksum, size = make_s3_upload(tmp_path)
    client = MockS3Client()
    client.upload_failures = 3
    state_dir = tmp_path / "state"

    result = run_new_upload(client, tarball, sidecar, checksum, size, state_dir)

    assert result == EXIT_S3_UPLOAD
    assert not marker_path_for(state_dir, tarball).exists()


def test_run_new_upload_rejects_remote_sidecar_filename_mismatch(tmp_path: Path) -> None:
    tarball, sidecar, checksum, size = make_s3_upload(tmp_path)
    client = MockS3Client()
    wrong_name = f"{tarball.name[:-1]}x"
    client.sidecar_override = f"{checksum}  {wrong_name}\r\n"
    state_dir = tmp_path / "state"

    result = run_new_upload(client, tarball, sidecar, checksum, size, state_dir)

    assert result == EXIT_REMOTE_VERIFY
    assert not marker_path_for(state_dir, tarball).exists()


def test_run_new_upload_rejects_corrupted_remote_tarball(tmp_path: Path) -> None:
    tarball, sidecar, checksum, size = make_s3_upload(tmp_path)
    client = MockS3Client()
    client.corrupt_download_keys.add(remote_key_for(tarball))
    state_dir = tmp_path / "state"

    result = run_new_upload(client, tarball, sidecar, checksum, size, state_dir)

    assert result == EXIT_REMOTE_VERIFY
    assert not marker_path_for(state_dir, tarball).exists()


def test_cleanup_staging_removes_only_the_uploaded_backup(tmp_path: Path) -> None:
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()
    tarball = staging_dir / "turnobot-media-20261201-235000.tar.gz"
    sidecar = Path(f"{tarball}.sha256")
    unrelated_temp = staging_dir / ".another-backup.tar.gz.random.tmp"
    tarball.write_bytes(b"archive")
    sidecar.write_bytes(b"checksum")
    unrelated_temp.write_bytes(b"in progress")

    cleanup_staging(staging_dir, tarball)

    assert not tarball.exists()
    assert not sidecar.exists()
    assert unrelated_temp.exists()


def test_multipart_upload_failure_aborts_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from boto3.s3.transfer import TransferConfig

    def small_multipart_config(**kwargs: Any) -> Any:
        kwargs.update(
            multipart_threshold=1,
            multipart_chunksize=5 * 1024 * 1024,
            max_concurrency=1,
            use_threads=False,
        )
        return TransferConfig(**kwargs)

    monkeypatch.setattr(boto3.s3.transfer, "TransferConfig", small_multipart_config)
    client = boto3.client(
        "s3",
        region_name="us-east-2",
        aws_access_key_id="test-only",
        aws_secret_access_key="test-only",
    )
    stubber = Stubber(client)
    key = "media/2026/12/mock.tar.gz"
    upload_id = "mock-upload-id"
    stubber.add_response("create_multipart_upload", {"UploadId": upload_id})
    stubber.add_client_error("upload_part", service_error_code="AccessDenied", http_status_code=403)
    stubber.add_response("abort_multipart_upload", {})
    source = tmp_path / "multipart.bin"
    source.write_bytes(b"x")

    with stubber:
        with pytest.raises(Exception):
            upload_object(client, source, key, None, "application/octet-stream")
        stubber.assert_no_pending_responses()


@pytest.mark.parametrize("directory_exists", [False, True], ids=["missing", "empty"])
def test_backup_media_empty_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, directory_exists: bool
) -> None:
    """El comando independiente conserva EMPTY para directorios ausentes o vacíos."""
    media_dir = tmp_path / "media"
    if directory_exists:
        media_dir.mkdir()
    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_dir))
    result = backup_media(media_dir=str(media_dir), remote_verify=False)
    assert result["status"] == "EMPTY"
    assert result["file_count"] == 0
    assert result["exit_code"] == EXIT_EMPTY


def test_shared_writers_can_overlap_in_threads(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    barrier = threading.Barrier(2)
    active = 0
    max_active = 0
    guard = threading.Lock()

    def writer() -> None:
        nonlocal active, max_active
        with shared_media_write_lock(media_dir):
            with guard:
                active += 1
                max_active = max(max_active, active)
            barrier.wait(timeout=3)
            with guard:
                active -= 1

    threads = [threading.Thread(target=writer) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert all(not thread.is_alive() for thread in threads)
    assert max_active == 2


def test_shared_writers_can_overlap_in_processes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    media_dir = tmp_path / "media"
    expected_lock = tmp_path / ".media.lock"
    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_PATH", str(expected_lock))
    started_paths = [tmp_path / f"started-{index}" for index in range(2)]
    release_paths = [tmp_path / f"release-{index}" for index in range(2)]
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                "-m",
                "tests.media_lock_worker",
                "hold-shared",
                str(media_dir),
                str(started_paths[index]),
                str(release_paths[index]),
            ],
            cwd=Path(__file__).resolve().parents[1],
        )
        for index in range(2)
    ]
    try:
        deadline = time.monotonic() + 30
        while not all(path.exists() for path in started_paths) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert all(path.exists() for path in started_paths), [
            process.poll() for process in processes
        ]
        acquired = [path.read_text(encoding="utf-8").split("|", 1) for path in started_paths]
        assert len({pid for pid, _lock_path in acquired}) == 2
        assert {Path(lock_path) for _pid, lock_path in acquired} == {expected_lock}
    finally:
        for path in release_paths:
            path.touch()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=2)

    assert all(process.returncode == 0 for process in processes)


def test_backup_waits_for_writers_and_blocks_new_writers(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    writer_started = threading.Event()
    writer_release = threading.Event()
    backup_attempted = threading.Event()
    backup_acquired = threading.Event()
    backup_release = threading.Event()
    late_writer_attempted = threading.Event()
    late_writer_acquired = threading.Event()

    def writer() -> None:
        with shared_media_write_lock(media_dir):
            writer_started.set()
            assert writer_release.wait(5)

    def backup() -> None:
        backup_attempted.set()
        with exclusive_media_lock(media_dir):
            backup_acquired.set()
            assert backup_release.wait(5)

    def late_writer() -> None:
        late_writer_attempted.set()
        with shared_media_write_lock(media_dir):
            late_writer_acquired.set()

    active_writer = threading.Thread(target=writer)
    backup_thread = threading.Thread(target=backup)
    blocked_writer = threading.Thread(target=late_writer)
    active_writer.start()
    assert writer_started.wait(2)
    backup_thread.start()
    assert backup_attempted.wait(2)
    assert not backup_acquired.wait(0.15)

    writer_release.set()
    assert backup_acquired.wait(3)
    blocked_writer.start()
    assert late_writer_attempted.wait(2)
    assert not late_writer_acquired.wait(0.15)

    backup_release.set()
    for thread in (active_writer, backup_thread, blocked_writer):
        thread.join(timeout=5)
    assert all(not thread.is_alive() for thread in (active_writer, backup_thread, blocked_writer))
    assert late_writer_acquired.is_set()


def test_nested_shared_lock_does_not_deadlock_behind_waiting_backup(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    backup_attempted = threading.Event()
    backup_acquired = threading.Event()
    backup_release = threading.Event()

    with shared_media_write_lock(media_dir):

        def backup() -> None:
            backup_attempted.set()
            with exclusive_media_lock(media_dir):
                backup_acquired.set()
                backup_release.wait(3)

        thread = threading.Thread(target=backup)
        thread.start()
        assert backup_attempted.wait(2)
        time.sleep(0.05)
        with shared_media_write_lock(media_dir):
            assert not backup_acquired.is_set()

    assert backup_acquired.wait(3)
    backup_release.set()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_exception_releases_shared_and_exclusive_locks(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    with pytest.raises(RuntimeError, match="simulated"):
        with shared_media_write_lock(media_dir):
            raise RuntimeError("simulated writer failure")

    with pytest.raises(RuntimeError, match="simulated"):
        with exclusive_media_lock(media_dir):
            raise RuntimeError("simulated backup failure")

    with shared_media_write_lock(media_dir):
        pass


def test_exclusive_lock_times_out_waiting_for_local_writer(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    attempted = threading.Event()
    acquired = threading.Event()
    finished = threading.Event()
    errors: list[MediaLockError] = []

    def contend_for_exclusive_lock() -> None:
        attempted.set()
        try:
            with exclusive_media_lock(media_dir, timeout_seconds=0.1):
                acquired.set()
        except MediaLockError as exc:
            errors.append(exc)
        finally:
            finished.set()

    with exclusive_media_lock(media_dir):
        thread = threading.Thread(target=contend_for_exclusive_lock)
        thread.start()
        assert attempted.wait(2)
        assert finished.wait(2)
    thread.join(timeout=2)

    assert not thread.is_alive()
    assert not acquired.is_set()
    assert len(errors) == 1
    assert "Timeout" in str(errors[0])
    with exclusive_media_lock(media_dir, timeout_seconds=1):
        pass


def test_process_exit_releases_media_lock(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    media_dir = tmp_path / "media"
    started = context.Event()
    release = context.Event()
    process = context.Process(
        target=exit_while_holding_shared_lock, args=(str(media_dir), started, release)
    )
    process.start()
    if not started.wait(12):
        process.join(timeout=1)
        pytest.fail(f"worker did not acquire the shared lock; exitcode={process.exitcode}")
    release.set()
    process.join(timeout=5)

    assert process.exitcode == 23
    with exclusive_media_lock(media_dir):
        assert media_lock_path(media_dir).is_file()


def test_exclusive_lock_timeout_releases_gate_and_can_be_reacquired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = multiprocessing.get_context("spawn")
    media_dir = tmp_path / "media"
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_LONG_TIMEOUT_SECONDS", "0.3")
    owner_started = context.Event()
    owner_release = context.Event()
    owner = context.Process(
        target=hold_shared_lock, args=(str(media_dir), owner_started, owner_release)
    )
    owner.start()
    assert owner_started.wait(12)

    attempted = context.Event()
    acquired = context.Event()
    timed_out = context.Event()
    contender = context.Process(
        target=attempt_exclusive_lock, args=(str(media_dir), None, attempted, acquired, timed_out)
    )
    contender.start()
    try:
        assert attempted.wait(5)
        contender.join(timeout=5)
        assert contender.exitcode == 0
        assert timed_out.is_set()
        assert not acquired.is_set()
        assert owner.is_alive()
    finally:
        owner_release.set()
        owner.join(timeout=5)
        if owner.is_alive():
            owner.terminate()
            owner.join(timeout=2)

    assert owner.exitcode == 0
    with exclusive_media_lock(media_dir, timeout_seconds=1):
        assert media_lock_path(media_dir).is_file()


def test_interactive_lock_timeout_uses_its_own_environment_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = multiprocessing.get_context("spawn")
    media_dir = tmp_path / "media"
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_INTERACTIVE_TIMEOUT_SECONDS", "0.3")
    attempted = context.Event()
    acquired = context.Event()
    timed_out = context.Event()
    process = context.Process(
        target=attempt_shared_lock, args=(str(media_dir), attempted, acquired, timed_out)
    )

    with exclusive_media_lock(media_dir, timeout_seconds=1):
        process.start()
        assert attempted.wait(5)
        process.join(timeout=5)

    assert process.exitcode == 0
    assert timed_out.is_set()
    assert not acquired.is_set()
    with shared_media_write_lock(media_dir, timeout_seconds=1):
        assert media_lock_path(media_dir).is_file()


def test_postgres_backup_refuses_to_overwrite_an_existing_timestamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 2, 16, 0, 0, tzinfo=tz)

    calls: list[Path] = []

    def fake_pg_dump(command, **_kwargs):
        target = Path(command[-1])
        target.write_bytes(b"x" * backup_postgresql_script.MIN_BACKUP_BYTES)
        calls.append(target)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(backup_postgresql_script.dt, "datetime", FixedDateTime)
    monkeypatch.setattr(
        backup_postgresql_script, "get_database_url", lambda: "postgresql://test/db"
    )
    monkeypatch.setattr(backup_postgresql_script.shutil, "which", lambda _name: "pg_dump")
    monkeypatch.setattr(backup_postgresql_script, "build_pg_env", lambda _url: {})
    monkeypatch.setattr(
        backup_postgresql_script,
        "build_pg_dump_command",
        lambda _url, target: ["pg_dump", str(target)],
    )
    monkeypatch.setattr(backup_postgresql_script.subprocess, "run", fake_pg_dump)

    backup_dir = tmp_path / "postgres"
    first = backup_postgresql_script.backup_database(backup_dir, prepare_upload=False)
    original_bytes = first.read_bytes()

    with pytest.raises(FileExistsError, match="se rechaza sobrescribirlo"):
        backup_postgresql_script.backup_database(backup_dir, prepare_upload=False)

    assert first.read_bytes() == original_bytes
    assert calls == [first]


def test_posix_backend_uses_nonblocking_flock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name == "nt":
        pytest.skip("LockFileEx se valida en Windows; flock requiere Linux/POSIX")
    fcntl = __import__("fcntl")

    original_flock = fcntl.flock
    operations: list[int] = []

    def observe_flock(descriptor: int, operation: int) -> None:
        operations.append(operation)
        original_flock(descriptor, operation)

    monkeypatch.setattr(fcntl, "flock", observe_flock)
    media_dir = tmp_path / "media"
    with shared_media_write_lock(media_dir, timeout_seconds=1):
        pass
    with exclusive_media_lock(media_dir, timeout_seconds=1):
        pass

    assert any(operation & fcntl.LOCK_SH for operation in operations)
    assert any(operation & fcntl.LOCK_EX for operation in operations)
    acquisitions = [
        operation for operation in operations if operation & (fcntl.LOCK_SH | fcntl.LOCK_EX)
    ]
    assert acquisitions
    assert all(operation & fcntl.LOCK_NB for operation in acquisitions)


def test_exclusive_lock_blocks_writer_in_another_process(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    media_dir = tmp_path / "media"
    attempted = context.Event()
    started = context.Event()
    release = context.Event()
    process = context.Process(
        target=attempt_then_hold_shared_lock, args=(str(media_dir), attempted, started, release)
    )

    with exclusive_media_lock(media_dir):
        process.start()
        assert attempted.wait(12)
        assert not started.is_set()

    try:
        if not started.wait(12):
            process.join(timeout=1)
            pytest.fail(f"worker did not acquire the shared lock; exitcode={process.exitcode}")
    finally:
        release.set()
        process.join(timeout=5)
        if process.is_alive():
            process.terminate()
            process.join(timeout=2)
    assert process.exitcode == 0


def test_exclusive_lock_is_reentrant_in_same_thread(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    with exclusive_media_lock(media_dir):
        with exclusive_media_lock(media_dir):
            pass


def test_application_writers_cannot_upgrade_to_exclusive_lock(tmp_path: Path) -> None:
    with shared_media_write_lock(tmp_path / "media"):
        with pytest.raises(MediaLockError, match="convertir"):
            with exclusive_media_lock(tmp_path / "media"):
                pytest.fail("un upgrade de lock no debe ejecutarse")


# ---------------------------------------------------------------------------
# Pruebas de verify_media_backup.py
# ---------------------------------------------------------------------------


def test_verify_valid_backup(tmp_path: Path) -> None:
    """Debe verificar correctamente un backup válido."""
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()
    tarball_path = create_tarball(media_dir, files, manifest, staging_dir)
    sidecar_path = staging_dir / f"{tarball_path.name}.sha256"
    sidecar_path.write_text(f"{sha256_file(tarball_path)}  {tarball_path.name}\n")

    result = verify_backup(str(tarball_path), str(sidecar_path))
    assert result["status"] == "OK"
    assert result["file_count"] == 2


def test_verify_backup_requires_sidecar_for_recoverable_set(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    tarball = create_tarball(media_dir, files, build_manifest(files), tmp_path / "staging")

    result = verify_backup(tarball)

    assert result["status"] == "FAILED"
    assert "tarball_sidecar" in result["missing_elements"]
    assert any("Sidecar no encontrado" in error for error in result["errors"])


def test_verify_backup_explicit_local_archive_mode_is_weaker_and_visible(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    tarball = create_tarball(media_dir, files, build_manifest(files), tmp_path / "staging")

    result = verify_backup(tarball, allow_missing_sidecar=True)

    assert result["status"] == "OK"
    assert result["verification_mode"] == "local_archive_only"
    assert "tarball_sidecar" in result["missing_elements"]
    assert "tarball_sidecar_sha256" not in result["verified_elements"]


def test_verify_backup_never_waives_an_explicit_missing_sidecar(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    tarball = create_tarball(media_dir, files, build_manifest(files), tmp_path / "staging")

    result = verify_backup(
        tarball, sidecar_path=tmp_path / "missing.sha256", allow_missing_sidecar=True
    )

    assert result["status"] == "FAILED"
    assert any("Sidecar no encontrado" in error for error in result["errors"])


def test_verify_backup_tampered_sidecar(tmp_path: Path) -> None:
    """Debe rechazar un sidecar con SHA-256 incorrecto."""
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()
    tarball_path = create_tarball(media_dir, files, manifest, staging_dir)
    sidecar_path = staging_dir / f"{tarball_path.name}.sha256"
    sidecar_path.write_text(f"{'0' * 64}  {tarball_path.name}\n")

    result = verify_backup(str(tarball_path), str(sidecar_path))
    assert result["status"] == "FAILED"
    assert len(result["errors"]) > 0


def test_verify_backup_missing_tarball(tmp_path: Path) -> None:
    """Debe fallar si el tarball no existe."""
    result = verify_backup(str(tmp_path / "nonexistent.tar.gz"))
    assert result["status"] == "FAILED"
    assert any("no encontrado" in err for err in result["errors"])


def test_verify_backup_tampered_file(tmp_path: Path) -> None:
    """Debe detectar cuando un archivo dentro del tarball tiene SHA-256 diferente."""
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    manifest["files"] = {
        rel: {"size": size, "sha256": "0" * 64, "mtime": 0.0} for _, rel, size, _sha in files
    }
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()
    tarball_path = create_tarball(media_dir, files, manifest, staging_dir)

    result = verify_backup(str(tarball_path))
    assert result["status"] == "FAILED"
    assert any("SHA-256 distinto" in err for err in result["errors"])


def test_verify_backup_rejects_absolute_manifest_path(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    manifest["media_dir"] = str(media_dir.resolve())
    tarball = create_tarball(media_dir, files, manifest, tmp_path / "staging")

    result = verify_backup(tarball)

    assert result["status"] == "FAILED"
    assert any("ruta local absoluta" in error for error in result["errors"])


def test_verify_and_restore_reject_unmanifested_tar_members(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    first_rel, first_size, first_sha = files[0][1], files[0][2], files[0][3]
    manifest["files"] = {first_rel: {"size": first_size, "sha256": first_sha, "mtime": 0.0}}
    manifest["file_count"] = 1
    manifest["total_size"] = first_size
    tarball = create_tarball(media_dir, files, manifest, tmp_path / "staging")
    seal_tarball(tarball)

    verification = verify_backup(tarball)
    restoration = restore_media(str(tarball), str(tmp_path / "target"))

    assert verification["status"] == "FAILED"
    assert restoration["status"] == "FAILED"
    assert not (tmp_path / "target").exists()


# ---------------------------------------------------------------------------
# Pruebas de restore_media_backup.py
# ---------------------------------------------------------------------------


def test_restore_valid_backup(tmp_path: Path) -> None:
    """Debe restaurar correctamente un backup válido."""
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()
    tarball_path = create_tarball(media_dir, files, manifest, staging_dir)
    seal_tarball(tarball_path)

    restore_dir = tmp_path / "restore_target"
    existing = restore_dir / files[0][1]
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"old image")
    result = restore_media(str(tarball_path), str(restore_dir), replace_existing=True)

    assert result["status"] == "OK"
    assert result["file_count"] == 2
    assert len(result["published_files"]) == 2
    rollback = Path(result["rollback_dir"])
    assert rollback.is_dir()
    assert (rollback / files[0][1]).read_bytes() == b"old image"

    # Verificar que los archivos existen en el destino
    for _, rel_str, _, _ in files:
        assert (restore_dir / rel_str).is_file()
        # Verificar SHA-256
        original_sha = sha256_file(media_dir / rel_str)
        restored_sha = sha256_file(restore_dir / rel_str)
        assert original_sha == restored_sha
    assert existing.read_bytes() == (media_dir / files[0][1]).read_bytes()


def test_restore_never_accepts_a_missing_sidecar(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    tarball = create_tarball(media_dir, files, build_manifest(files), tmp_path / "staging")
    target_dir = tmp_path / "restore_target"

    result = restore_media(str(tarball), str(target_dir))

    assert result["status"] == "FAILED"
    assert any("Sidecar no encontrado" in error for error in result["errors"])
    assert not target_dir.exists()


def test_restore_publication_failure_rolls_back_and_can_be_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    tarball = create_tarball(media_dir, files, build_manifest(files), tmp_path / "staging")
    seal_tarball(tarball)
    target_dir = tmp_path / "restore_target"
    previous_file = target_dir / "business_99" / "old.png"
    previous_file.parent.mkdir(parents=True)
    previous_file.write_bytes(b"previous media")
    original_replace = os.replace
    failed = False

    def fail_on_second_replace(
        source: str | os.PathLike[str], target: str | os.PathLike[str]
    ) -> None:
        nonlocal failed
        if Path(target) == target_dir and Path(source).name == "prepared" and not failed:
            failed = True
            raise OSError("simulated interruption")
        original_replace(source, target)

    monkeypatch.setattr("scripts.restore_media_backup.os.replace", fail_on_second_replace)

    result = restore_media(str(tarball), str(target_dir), replace_existing=True)

    assert result["status"] == "FAILED"
    assert result["published_files"] == []
    assert result["errors"]
    assert previous_file.read_bytes() == b"previous media"
    assert not list(tmp_path.glob(".restore_target.rollback-*"))

    monkeypatch.setattr("scripts.restore_media_backup.os.replace", original_replace)
    retry = restore_media(str(tarball), str(target_dir), replace_existing=True)
    assert retry["status"] == "OK"
    assert Path(retry["rollback_dir"]).joinpath("business_99/old.png").read_bytes() == (
        b"previous media"
    )


def test_restore_rejects_path_traversal(tmp_path: Path) -> None:
    """Debe rechazar un tarball con rutas que contienen .."""
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()
    create_tarball(media_dir, files, manifest, staging_dir)

    # Inyectar un archivo con path traversal en el tarball
    bad_tarball = tmp_path / "bad.tar.gz"
    with tarfile.open(bad_tarball, "w:gz") as tar:
        # Añadir manifiesto
        manifest_bytes = json.dumps(manifest).encode("utf-8")
        info = tarfile.TarInfo(name="manifest.json")
        info.size = len(manifest_bytes)
        tar.addfile(info, io.BytesIO(manifest_bytes))
        # Añadir archivo con path traversal
        bad_content = b"malicious"
        info = tarfile.TarInfo(name="../escape.png")
        info.size = len(bad_content)
        tar.addfile(info, io.BytesIO(bad_content))
        # Añadir archivos originales
        for abs_path, _rel_str, _size, _file_sha in files:
            info = tar.gettarinfo(str(abs_path), arcname=_rel_str)
            with abs_path.open("rb") as fh:
                tar.addfile(info, fh)

    seal_tarball(bad_tarball)
    result = restore_media(str(bad_tarball), str(tmp_path / "restore_target"))
    assert result["status"] == "FAILED"
    assert any("insegura" in err or "path traversal" in err.lower() for err in result["errors"])


def test_restore_rejects_path_traversal_in_manifest(tmp_path: Path) -> None:
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()
    outside_source = staging_dir / "source.png"
    outside_source.write_bytes(b"outside source")
    target_dir = tmp_path / "target"
    tarball = tmp_path / "bad_manifest.tar.gz"
    outside_sha = hashlib.sha256(outside_source.read_bytes()).hexdigest()
    manifest = {
        "version": 1,
        "created_at": "2026-12-01T00:00:00Z",
        "file_count": 1,
        "total_size": outside_source.stat().st_size,
        "files": {
            "../source.png": {
                "size": outside_source.stat().st_size,
                "sha256": outside_sha,
                "mtime": 0.0,
            }
        },
    }

    with tarfile.open(tarball, "w:gz") as tar:
        manifest_bytes = json.dumps(manifest).encode("utf-8")
        manifest_info = tarfile.TarInfo(name="manifest.json")
        manifest_info.size = len(manifest_bytes)
        tar.addfile(manifest_info, io.BytesIO(manifest_bytes))
        safe_info = tarfile.TarInfo(name="business_1/placeholder.png")
        safe_info.size = 1
        tar.addfile(safe_info, io.BytesIO(b"x"))

    seal_tarball(tarball)
    result = restore_media(str(tarball), str(target_dir), str(target_dir.parent))

    assert result["status"] == "FAILED"
    assert not (tmp_path / "source.png").exists()


def test_restore_never_overwrites_existing_destination_without_consent(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    tarball = create_tarball(media_dir, files, build_manifest(files), tmp_path / "staging")
    seal_tarball(tarball)
    target_dir = tmp_path / "target"
    old_file = target_dir / "business_1" / "old.png"
    old_file.parent.mkdir(parents=True)
    old_file.write_bytes(b"existing")

    result = restore_media(str(tarball), str(target_dir))

    assert result["status"] == "FAILED"
    assert old_file.read_bytes() == b"existing"
    assert not list(tmp_path.glob(".target.rollback-*"))


def test_restore_publishes_to_missing_and_empty_destinations(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    tarball = create_tarball(media_dir, files, build_manifest(files), tmp_path / "staging")
    seal_tarball(tarball)

    missing_target = tmp_path / "missing-target"
    missing_result = restore_media(str(tarball), str(missing_target))
    assert missing_result["status"] == "OK"
    assert len(missing_result["published_files"]) == len(files)
    assert missing_result["rollback_dir"] is None

    empty_target = tmp_path / "empty-target"
    empty_target.mkdir()
    empty_denied = restore_media(str(tarball), str(empty_target))
    assert empty_denied["status"] == "FAILED"
    assert list(empty_target.iterdir()) == []

    empty_result = restore_media(str(tarball), str(empty_target), replace_existing=True)
    assert empty_result["status"] == "OK"
    assert Path(empty_result["rollback_dir"]).is_dir()
    assert list(Path(empty_result["rollback_dir"]).iterdir()) == []


def test_restore_rejects_symlinked_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    tarball = create_tarball(media_dir, files, build_manifest(files), tmp_path / "staging")
    seal_tarball(tarball)
    target_dir = tmp_path / "target"
    target_dir.mkdir()
    original_is_symlink = Path.is_symlink

    def report_target_as_symlink(path: Path) -> bool:
        return path == target_dir or original_is_symlink(path)

    monkeypatch.setattr(Path, "is_symlink", report_target_as_symlink)
    result = restore_media(str(tarball), str(target_dir))

    assert result["status"] == "FAILED"
    assert result["published_files"] == []
    assert list(target_dir.iterdir()) == []


@pytest.mark.parametrize("failure_point", ["extract", "prepare"])
def test_restore_failure_before_publication_preserves_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_point: str
) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    tarball = create_tarball(media_dir, files, build_manifest(files), tmp_path / "staging")
    seal_tarball(tarball)
    target_dir = tmp_path / "target"
    previous_file = target_dir / "business_1" / "old.png"
    previous_file.parent.mkdir(parents=True)
    previous_file.write_bytes(b"previous")

    def fail(*_args, **_kwargs):
        raise OSError("simulated interruption")

    function = (
        "scripts.restore_media_backup.extract_tarball_safely"
        if failure_point == "extract"
        else "scripts.restore_media_backup._prepare_media_tree"
    )
    monkeypatch.setattr(function, fail)
    result = restore_media(str(tarball), str(target_dir), replace_existing=True)

    assert result["status"] == "FAILED"
    assert previous_file.read_bytes() == b"previous"
    assert not list(tmp_path.glob(".target.rollback-*"))


def test_restore_recovers_old_directory_after_process_interruption(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    tarball = create_tarball(media_dir, files, build_manifest(files), tmp_path / "staging")
    seal_tarball(tarball)
    manifest = build_manifest(files)
    target_dir = tmp_path / "target"
    target_dir.mkdir()
    (target_dir / "sentinel").write_bytes(b"previous")
    rollback = tmp_path / ".target.rollback-interrupted"
    os.replace(target_dir, rollback)
    restore_journal_path(target_dir).write_text(
        json.dumps(
            {
                "version": 1,
                "target": "target",
                "rollback": rollback.name,
                "work": "",
                "failed": ".target.failed-interrupted",
                "had_target": True,
                "phase": "old_directory_moved",
                "files": manifest["files"],
            }
        ),
        encoding="utf-8",
    )

    result = restore_media(str(tarball), str(target_dir), replace_existing=True)

    assert result["status"] == "OK"
    assert result["recovery_action"] == "previous_directory_restored"
    assert Path(result["rollback_dir"]).joinpath("sentinel").read_bytes() == b"previous"


def test_restore_retries_after_interruption_during_old_tree_recovery(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    tarball = create_tarball(media_dir, files, manifest, tmp_path / "staging")
    seal_tarball(tarball)
    target_dir = tmp_path / "target"
    previous_file = target_dir / "business_99" / "old.png"
    previous_file.parent.mkdir(parents=True)
    previous_file.write_bytes(b"previous")
    journal = restore_journal_path(target_dir)
    journal.write_text(
        json.dumps(
            {
                "version": 1,
                "target": "target",
                "rollback": ".target.rollback-interrupted",
                "work": "",
                "failed": ".target.failed-interrupted",
                "had_target": True,
                "phase": "old_directory_moved",
                "files": manifest["files"],
            }
        ),
        encoding="utf-8",
    )

    result = restore_media(str(tarball), str(target_dir), replace_existing=True)

    assert result["status"] == "OK"
    assert result["recovery_action"] == "previous_directory_restored"
    assert Path(result["rollback_dir"]).joinpath("business_99/old.png").read_bytes() == (
        b"previous"
    )


def test_restore_recovers_previous_tree_if_published_tree_is_corrupt(tmp_path: Path) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    tarball = create_tarball(media_dir, files, manifest, tmp_path / "staging")
    seal_tarball(tarball)

    target_dir = tmp_path / "target"
    target_file = target_dir / files[0][1]
    target_file.parent.mkdir(parents=True)
    target_file.write_bytes(b"corrupt published tree")
    rollback = tmp_path / ".target.rollback-interrupted"
    rollback.mkdir()
    previous_file = rollback / "business_99" / "old.png"
    previous_file.parent.mkdir()
    previous_file.write_bytes(b"previous")
    failed = tmp_path / ".target.failed-interrupted"
    restore_journal_path(target_dir).write_text(
        json.dumps(
            {
                "version": 1,
                "target": "target",
                "rollback": rollback.name,
                "work": "",
                "failed": failed.name,
                "had_target": True,
                "phase": "new_directory_published",
                "files": manifest["files"],
            }
        ),
        encoding="utf-8",
    )

    result = restore_media(str(tarball), str(target_dir), replace_existing=True)

    assert result["status"] == "OK"
    assert result["recovery_action"] == "previous_directory_restored_after_failed_publish"
    assert (failed / files[0][1]).read_bytes() == b"corrupt published tree"
    assert Path(result["rollback_dir"]).joinpath("business_99/old.png").read_bytes() == (
        b"previous"
    )


def test_backup_recovery_set_pairs_verified_artifacts_after_releasing_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    pg_dir = tmp_path / "postgres"
    sets_dir = tmp_path / "sets"
    state_dir = tmp_path / "state"
    dump_path = pg_dir / "turnobot-pg-20261201-235000.dump"
    acquire_after_capture = []
    stub_client = MockS3Client()

    def fake_pg_backup(destination: Path, *, prepare_upload: bool) -> Path:
        assert prepare_upload is False
        destination.mkdir(parents=True, exist_ok=True)
        dump_path.write_bytes(b"postgres dump")
        return dump_path

    actual_upload = recovery_set_script.upload_s3_backup.upload_object

    def observe_upload(client, local, key, *args, **kwargs):
        acquired = threading.Event()

        def acquire_shared() -> None:
            with shared_media_write_lock(media_dir):
                acquired.set()

        thread = threading.Thread(target=acquire_shared)
        thread.start()
        thread.join(timeout=3)
        acquire_after_capture.append(acquired.is_set())
        assert not thread.is_alive()
        actual_upload(client, local, key, *args, **kwargs)

    monkeypatch.setattr(recovery_set_script.backup_postgresql, "backup_database", fake_pg_backup)
    monkeypatch.setattr(
        recovery_set_script.verify_backup_postgresql, "verify_backup", lambda _path: True
    )
    monkeypatch.setattr(recovery_set_script.upload_s3_backup, "upload_object", observe_upload)

    result = recovery_set_script.backup_recovery_set(
        media_dir=media_dir,
        postgres_dir=pg_dir,
        set_dir=sets_dir,
        state_dir=state_dir,
        s3_client=stub_client,
    )

    assert result["status"] == "OK"
    assert acquire_after_capture and all(acquire_after_capture)
    manifest_path = Path(result["manifest_path"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["remote_status"] == "verified"
    assert manifest["postgres"]["sha256"] == sha256_file(dump_path)
    assert manifest["media"]["file_count"] == 2
    assert len(manifest["set_id"].rsplit("-", 1)[-1]) == 32
    assert not Path(manifest["postgres"]["filename"]).is_absolute()
    assert not Path(manifest["media"]["filename"]).is_absolute()
    assert str(tmp_path) not in manifest_path.read_text(encoding="utf-8")
    assert not stub_client.upload_calls[0].endswith(".sha256")
    assert not stub_client.upload_calls[1].endswith(".sha256")
    assert stub_client.upload_calls[2].endswith(".sha256")
    assert stub_client.upload_calls[3].endswith(".sha256")
    assert all(
        stub_client.content_types[key] == recovery_set_script.SIDECAR_CONTENT_TYPE
        for key in stub_client.upload_calls
        if key.endswith(".sha256")
    )

    bucket = recovery_set_script.upload_s3_backup.BUCKET
    remote_manifest_key = manifest["manifest_remote_key"]
    remote_manifest = json.loads(stub_client.objects[(bucket, remote_manifest_key)][0])
    assert remote_manifest["remote_status"] == "pending"
    manifest_sha = hashlib.sha256(stub_client.objects[(bucket, remote_manifest_key)][0]).hexdigest()
    assert stub_client.objects[(bucket, f"{remote_manifest_key}.sha256")][0].decode("utf-8") == (
        f"{manifest_sha}  {Path(remote_manifest_key).name}\n"
    )
    completion_key = manifest["completion_marker_key"]
    completion = json.loads(stub_client.objects[(bucket, completion_key)][0])
    assert completion["status"] == "complete"
    assert completion["set_id"] == manifest["set_id"]
    assert completion["manifest"]["key"] == remote_manifest_key
    assert (
        completion["manifest"]["sha256"]
        == hashlib.sha256(stub_client.objects[(bucket, remote_manifest_key)][0]).hexdigest()
    )
    marker_sha = hashlib.sha256(stub_client.objects[(bucket, completion_key)][0]).hexdigest()
    assert stub_client.objects[(bucket, f"{completion_key}.sha256")][0].decode("utf-8") == (
        f"{marker_sha}  {Path(completion_key).name}\n"
    )
    assert not manifest_path.with_name(f".{manifest_path.name}.uploading").exists()


def _run_recovery_set_with_test_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    client: MockS3Client,
    media_dir: Path | None = None,
) -> dict[str, Any]:
    if media_dir is None:
        media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    pg_dir = tmp_path / "postgres"
    pg_dir.mkdir(parents=True, exist_ok=True)
    (pg_dir / "turnobot-pg-existing.dump").write_bytes(b"preserve existing dump")
    dump_path = pg_dir / "turnobot-pg-20261201-235000.dump"

    def fake_pg_backup(destination: Path, *, prepare_upload: bool) -> Path:
        assert prepare_upload is False
        destination.mkdir(parents=True, exist_ok=True)
        dump_path.write_bytes(b"postgres dump")
        return dump_path

    monkeypatch.setattr(recovery_set_script.backup_postgresql, "backup_database", fake_pg_backup)
    monkeypatch.setattr(
        recovery_set_script.verify_backup_postgresql, "verify_backup", lambda _path: True
    )
    return recovery_set_script.backup_recovery_set(
        media_dir=media_dir,
        postgres_dir=pg_dir,
        set_dir=tmp_path / "sets",
        state_dir=tmp_path / "state",
        s3_client=client,
    )


@pytest.mark.parametrize("directory_exists", [False, True], ids=["missing", "empty"])
def test_recovery_set_publishes_and_restores_empty_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, directory_exists: bool
) -> None:
    media_dir = tmp_path / "media"
    if directory_exists:
        media_dir.mkdir()
    client = MockS3Client()

    result = _run_recovery_set_with_test_client(tmp_path, monkeypatch, client, media_dir)

    assert result["status"] == "OK"
    manifest = result["manifest"]
    assert manifest["remote_status"] == "verified"
    assert manifest["media"]["file_count"] == 0
    dump_path = tmp_path / "postgres" / "turnobot-pg-20261201-235000.dump"
    assert dump_path.read_bytes() == b"postgres dump"
    assert (tmp_path / "postgres" / "turnobot-pg-existing.dump").read_bytes() == (
        b"preserve existing dump"
    )

    bucket = recovery_set_script.upload_s3_backup.BUCKET
    media_key = manifest["media"]["remote_key"]
    media_body = client.objects[(bucket, media_key)][0]
    media_sidecar_body = client.objects[(bucket, f"{media_key}.sha256")][0]
    media_tarball = tmp_path / Path(media_key).name
    media_tarball.write_bytes(media_body)
    media_sidecar = Path(f"{media_tarball}.sha256")
    media_sidecar.write_bytes(media_sidecar_body)
    verification = verify_backup(media_tarball, media_sidecar)
    assert verification["status"] == "OK"
    assert verification["file_count"] == 0
    assert verification["tarball_sha256"] == manifest["media"]["sha256"]
    empty_manifest = json.loads(read_tarball_member(media_tarball, "manifest.json"))
    assert empty_manifest["file_count"] == 0
    assert empty_manifest["total_size"] == 0
    assert empty_manifest["files"] == {}

    completion = json.loads(client.objects[(bucket, manifest["completion_marker_key"])][0])
    assert completion["status"] == "complete"
    assert completion["artifacts"]["media"]["sha256"] == manifest["media"]["sha256"]

    target = tmp_path / "restored-media"
    restored = restore_media(str(media_tarball), str(target))
    assert restored["status"] == "OK"
    assert restored["file_count"] == 0
    assert restored["published_files"] == []
    assert target.is_dir()
    assert list(target.iterdir()) == []

    existing_target = tmp_path / "existing-media"
    previous_file = existing_target / "business_99" / "old.png"
    previous_file.parent.mkdir(parents=True)
    previous_file.write_bytes(b"previous media")
    denied = restore_media(str(media_tarball), str(existing_target))
    assert denied["status"] == "FAILED"
    assert previous_file.read_bytes() == b"previous media"

    replaced = restore_media(str(media_tarball), str(existing_target), replace_existing=True)
    assert replaced["status"] == "OK"
    assert list(existing_target.iterdir()) == []
    assert Path(replaced["rollback_dir"]).joinpath("business_99/old.png").read_bytes() == (
        b"previous media"
    )


@pytest.mark.parametrize(
    "failure_point",
    [
        "file_upload",
        "sidecar_upload",
        "manifest_sidecar_upload",
        "marker_sidecar_upload",
        "download",
        "hash",
        "final_publish",
        "completion_download",
    ],
)
def test_recovery_set_failures_never_publish_false_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_point: str
) -> None:
    client = RecoverySetFailureS3Client(failure_point)
    result = _run_recovery_set_with_test_client(tmp_path, monkeypatch, client)

    assert result["status"] == "FAILED"
    assert result["manifest"]["remote_status"] == "failed"
    assert not [key for _bucket, key in client.objects if key.endswith(".complete.json")]
    assert (
        tmp_path / "postgres" / "turnobot-pg-20261201-235000.dump"
    ).read_bytes() == b"postgres dump"
    assert (tmp_path / "postgres" / "turnobot-pg-existing.dump").read_bytes() == (
        b"preserve existing dump"
    )
    remote_set_manifests = [
        json.loads(body)
        for (_bucket, key), (body, _metadata) in client.objects.items()
        if key.startswith("recovery-sets/")
        and key.endswith(".json")
        and ".complete.json" not in key
    ]
    assert all(item["remote_status"] == "pending" for item in remote_set_manifests)


def test_recovery_set_interruption_before_completion_leaves_only_pending_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = MockS3Client()

    def interrupt_before_completion(*_args, **_kwargs) -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr(
        recovery_set_script, "_publish_completion_marker", interrupt_before_completion
    )
    with pytest.raises(KeyboardInterrupt):
        _run_recovery_set_with_test_client(tmp_path, monkeypatch, client)

    remote_set_manifests = [
        json.loads(body)
        for (_bucket, key), (body, _metadata) in client.objects.items()
        if key.startswith("recovery-sets/")
        and key.endswith(".json")
        and ".complete.json" not in key
    ]
    assert remote_set_manifests
    assert all(item["remote_status"] == "pending" for item in remote_set_manifests)
    assert not [key for _bucket, key in client.objects if key.endswith(".complete.json")]


def test_recovery_set_lost_marker_response_reconciles_verified_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = RecoverySetFailureS3Client("marker_after_store")
    result = _run_recovery_set_with_test_client(tmp_path, monkeypatch, client)

    assert result["status"] == "OK"
    assert result["manifest"]["remote_status"] == "verified"
    bucket = recovery_set_script.upload_s3_backup.BUCKET
    marker_key = next(key for _bucket, key in client.objects if key.endswith(".complete.json"))
    marker_body = client.objects[(bucket, marker_key)][0]
    marker = json.loads(marker_body)
    marker_sha = hashlib.sha256(marker_body).hexdigest()
    sidecar_body = client.objects[(bucket, f"{marker_key}.sha256")][0]
    assert sidecar_body.decode("utf-8") == f"{marker_sha}  {Path(marker_key).name}\n"
    assert marker["status"] == "complete"
    assert json.loads(client.objects[(bucket, marker["manifest"]["key"])][0])["remote_status"] == (
        "pending"
    )
    for artifact in marker["artifacts"].values():
        body = client.objects[(bucket, artifact["key"])][0]
        assert hashlib.sha256(body).hexdigest() == artifact["sha256"]
        sidecar = client.objects[(bucket, artifact["sidecar_key"])][0]
        assert hashlib.sha256(sidecar).hexdigest() == artifact["sidecar_sha256"]


def test_restore_rejects_symlink(tmp_path: Path) -> None:
    """Debe rechazar un tarball con enlaces simbólicos."""
    media_dir = make_valid_backup_dir(tmp_path, num_files=1)
    files = collect_media_files(media_dir)
    manifest = build_manifest(files)
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir()
    create_tarball(media_dir, files, manifest, staging_dir)

    # Inyectar un symlink
    bad_tarball = tmp_path / "bad_symlink.tar.gz"
    with tarfile.open(bad_tarball, "w:gz") as tar:
        # Añadir manifiesto
        manifest_bytes = json.dumps(manifest).encode("utf-8")
        info = tarfile.TarInfo(name="manifest.json")
        info.size = len(manifest_bytes)
        tar.addfile(info, io.BytesIO(manifest_bytes))
        # Añadir symlink
        info = tarfile.TarInfo(name="business_1/symlink.png")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)
        # Añadir archivos originales
        for abs_path, _rel_str, _size, _file_sha in files:
            info = tar.gettarinfo(str(abs_path), arcname=_rel_str)
            with abs_path.open("rb") as fh:
                tar.addfile(info, fh)

    seal_tarball(bad_tarball)
    result = restore_media(str(bad_tarball), str(tmp_path / "restore_target"))
    assert result["status"] == "FAILED"
    assert any("no permitido" in err for err in result["errors"])


@pytest.mark.parametrize(
    "member_type", [tarfile.LNKTYPE, tarfile.FIFOTYPE], ids=["hardlink", "fifo"]
)
def test_restore_rejects_hardlinks_and_special_files(tmp_path: Path, member_type: bytes) -> None:
    tarball = tmp_path / "special_member.tar.gz"
    manifest = {
        "version": 1,
        "created_at": "2026-12-01T00:00:00Z",
        "file_count": 0,
        "total_size": 0,
        "files": {},
    }

    with tarfile.open(tarball, "w:gz") as tar:
        manifest_bytes = json.dumps(manifest).encode("utf-8")
        manifest_info = tarfile.TarInfo(name="manifest.json")
        manifest_info.size = len(manifest_bytes)
        tar.addfile(manifest_info, io.BytesIO(manifest_bytes))
        special = tarfile.TarInfo(name="business_1/special.png")
        special.type = member_type
        if member_type == tarfile.LNKTYPE:
            special.linkname = "/etc/passwd"
        tar.addfile(special)

    seal_tarball(tarball)
    result = restore_media(str(tarball), str(tmp_path / "target"))

    assert result["status"] == "FAILED"
    assert result["published_files"] == []


def test_restore_rejects_oversized_compressed_member(tmp_path: Path) -> None:
    tarball = tmp_path / "oversized_member.tar.gz"
    manifest = {
        "version": 1,
        "created_at": "2026-12-01T00:00:00Z",
        "file_count": 0,
        "total_size": 0,
        "files": {},
    }
    oversized_content = b"x" * (10 * 1024 * 1024 + 1)

    with tarfile.open(tarball, "w:gz") as tar:
        manifest_bytes = json.dumps(manifest).encode("utf-8")
        manifest_info = tarfile.TarInfo(name="manifest.json")
        manifest_info.size = len(manifest_bytes)
        tar.addfile(manifest_info, io.BytesIO(manifest_bytes))
        oversized = tarfile.TarInfo(name="business_1/large.png")
        oversized.size = len(oversized_content)
        tar.addfile(oversized, io.BytesIO(oversized_content))

    seal_tarball(tarball)
    result = restore_media(str(tarball), str(tmp_path / "target"))

    assert result["status"] == "FAILED"
    assert not (tmp_path / "target").exists()


def test_restore_missing_tarball(tmp_path: Path) -> None:
    """Debe fallar si el tarball no existe."""
    result = restore_media(str(tmp_path / "nonexistent.tar.gz"))
    assert result["status"] == "FAILED"
    assert any("no encontrado" in err for err in result["errors"])


def test_restore_rejects_parent_directory_as_destination(tmp_path: Path) -> None:
    tarball = tmp_path / "backup.tar.gz"
    tarball.write_bytes(b"not reached because target validation comes first")

    result = restore_media(str(tarball), str(tmp_path / "target" / ".."))

    assert result["status"] == "FAILED"
    assert any("directorio de media nombrado" in error for error in result["errors"])


SHARED_STATE_DIR = "/home/ubuntu/turnobot/state/s3_backup_uploads"
REPO_ROOT = Path(__file__).resolve().parents[1]


def test_coordinated_backup_shares_postgres_state_dir() -> None:
    """La unidad coordinada debe usar el estado compartido de PostgreSQL y retención."""
    recovery_unit = (
        REPO_ROOT / "deploy/systemd-aws-proposal/turnobot-backup-recovery-set.service"
    ).read_text(encoding="utf-8")
    s3_unit = (REPO_ROOT / "deploy/systemd-aws-proposal/turnobot-backup-s3.service").read_text(
        encoding="utf-8"
    )

    exec_start = next(line for line in recovery_unit.splitlines() if line.startswith("ExecStart="))
    assert f"--state-dir {SHARED_STATE_DIR}" in exec_start
    assert f"state={SHARED_STATE_DIR}" in s3_unit
    assert upload_s3_backup_script.DEFAULT_STATE_DIR == Path(SHARED_STATE_DIR)
    assert backup_retention_script.DEFAULT_STATE_DIR == Path(SHARED_STATE_DIR)


def test_recovery_set_cli_accepts_state_dir(capsys: pytest.CaptureFixture[str]) -> None:
    """El CLI del recovery set debe documentar y aceptar --state-dir."""
    assert recovery_set_script.main(["--help"]) == recovery_set_script.EXIT_OK
    assert "--state-dir" in capsys.readouterr().out


def test_backup_media_cli_success_creates_marker_and_cleans_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Ejecución CLI exitosa con archivos reales, subida S3, marcador y limpieza de staging."""
    media_dir = tmp_path / "var" / "media"
    business_dir = media_dir / "business_1"
    business_dir.mkdir(parents=True)
    (business_dir / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"payload" * 16)
    state_dir = tmp_path / "state"
    lock_path = tmp_path / "var" / ".media.lock"
    fake_s3 = MockS3Client()

    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_PATH", str(lock_path))
    monkeypatch.setattr(backup_media_script, "HAS_BOTO3", True)
    monkeypatch.setattr(backup_media_script, "create_s3_client", lambda: fake_s3)

    rc = backup_media_script.main(["--media-dir", str(media_dir), "--state-dir", str(state_dir)])

    assert rc == backup_media_script.EXIT_OK
    out = capsys.readouterr().out
    assert "BACKUP_MEDIA_OK files=1" in out
    markers = list(state_dir.glob("turnobot-media-*.tar.gz.uploaded"))
    assert len(markers) == 1
    staging_dir = media_dir.parent / backup_media_script.STAGING_DIR_NAME
    assert not list(staging_dir.glob("turnobot-media-*.tar.gz"))


def test_backup_media_cli_empty_dir_returns_exit_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Directorio de media vacío debe devolver EXIT_EMPTY sin crear marcadores."""
    media_dir = tmp_path / "var" / "media"
    media_dir.mkdir(parents=True)
    state_dir = tmp_path / "state"
    lock_path = tmp_path / "var" / ".media.lock"

    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_PATH", str(lock_path))

    rc = backup_media_script.main(["--media-dir", str(media_dir), "--state-dir", str(state_dir)])

    assert rc == backup_media_script.EXIT_EMPTY
    assert "BACKUP_MEDIA_EMPTY" in capsys.readouterr().err
    assert not state_dir.exists() or not list(state_dir.glob("*.uploaded"))


def test_backup_media_cli_upload_failure_does_not_create_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Un fallo de subida S3 debe devolver EXIT_S3_UPLOAD y no crear marcador."""
    media_dir = tmp_path / "var" / "media"
    business_dir = media_dir / "business_2"
    business_dir.mkdir(parents=True)
    (business_dir / "hero.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"img" * 20)
    state_dir = tmp_path / "state"
    lock_path = tmp_path / "var" / ".media.lock"
    failing_s3 = MockS3Client()
    failing_s3.upload_failures = 10

    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_PATH", str(lock_path))
    monkeypatch.setattr(backup_media_script, "HAS_BOTO3", True)
    monkeypatch.setattr(backup_media_script, "create_s3_client", lambda: failing_s3)
    monkeypatch.setattr(backup_media_script.time, "sleep", lambda _s: None)

    rc = backup_media_script.main(["--media-dir", str(media_dir), "--state-dir", str(state_dir)])

    assert rc == backup_media_script.EXIT_S3_UPLOAD
    assert "BACKUP_MEDIA_FAIL" in capsys.readouterr().err
    assert not list(state_dir.glob("*.uploaded"))


def test_backup_media_cli_retries_transient_s3_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Errores transitorios de S3 deben reintentarse y completar el backup y marcador."""
    media_dir = tmp_path / "var" / "media"
    business_dir = media_dir / "business_3"
    business_dir.mkdir(parents=True)
    (business_dir / "icon.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBP")
    state_dir = tmp_path / "state"
    lock_path = tmp_path / "var" / ".media.lock"
    flaky_s3 = MockS3Client()
    flaky_s3.upload_failures = 1

    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_PATH", str(lock_path))
    monkeypatch.setattr(backup_media_script, "HAS_BOTO3", True)
    monkeypatch.setattr(backup_media_script, "create_s3_client", lambda: flaky_s3)
    monkeypatch.setattr(backup_media_script.time, "sleep", lambda _s: None)

    rc = backup_media_script.main(["--media-dir", str(media_dir), "--state-dir", str(state_dir)])

    assert rc == backup_media_script.EXIT_OK
    assert len(list(state_dir.glob("turnobot-media-*.tar.gz.uploaded"))) == 1


def test_backup_media_cli_lock_busy_returns_exit_75(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Si el lock exclusivo de media está ocupado, el CLI debe devolver EXIT_LOCK_BUSY (75)."""
    media_dir = tmp_path / "var" / "media"
    media_dir.mkdir(parents=True)
    state_dir = tmp_path / "state"
    lock_path = tmp_path / "var" / ".media.lock"

    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_PATH", str(lock_path))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_LONG_TIMEOUT_SECONDS", "0.05")

    entered = threading.Event()
    release = threading.Event()

    def _hold_lock() -> None:
        with exclusive_media_lock(media_dir, timeout_seconds=5.0):
            entered.set()
            release.wait(timeout=5.0)

    holder = threading.Thread(target=_hold_lock, daemon=True)
    holder.start()
    assert entered.wait(timeout=2.0)
    try:
        rc = backup_media_script.main(
            ["--media-dir", str(media_dir), "--state-dir", str(state_dir)]
        )
    finally:
        release.set()
        holder.join(timeout=2.0)

    assert rc == backup_media_script.EXIT_LOCK_BUSY
    assert "BACKUP_MEDIA_LOCK_BUSY" in capsys.readouterr().err


@pytest.mark.parametrize("raw_timeout", ["abc", "nan", "inf", "0", "-5"])
def test_backup_media_cli_invalid_timeout_config_returns_exit_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    raw_timeout: str,
) -> None:
    """Timeouts de configuración inválidos, no finitos o <= 0 deben devolver EXIT_CONFIG."""
    media_dir = tmp_path / "var" / "media"
    media_dir.mkdir(parents=True)
    state_dir = tmp_path / "state"
    lock_path = tmp_path / "var" / ".media.lock"

    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_PATH", str(lock_path))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_LONG_TIMEOUT_SECONDS", raw_timeout)

    rc = backup_media_script.main(["--media-dir", str(media_dir), "--state-dir", str(state_dir)])

    assert rc == backup_media_script.EXIT_CONFIG
    assert "BACKUP_MEDIA_LOCK_ERROR" in capsys.readouterr().err


def test_backup_media_cli_lock_path_error_returns_exit_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Una ruta de lock inválida o no canónica debe devolver EXIT_CONFIG."""
    media_dir = tmp_path / "var" / "media"
    media_dir.mkdir(parents=True)
    state_dir = tmp_path / "state"
    wrong_lock = tmp_path / "var" / "other.lock"

    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("TURNOBOT_MEDIA_LOCK_PATH", str(wrong_lock))

    rc = backup_media_script.main(["--media-dir", str(media_dir), "--state-dir", str(state_dir)])

    assert rc == backup_media_script.EXIT_CONFIG
    assert "BACKUP_MEDIA_LOCK_ERROR" in capsys.readouterr().err


def test_media_and_retention_systemd_units_alignment() -> None:
    """Las unidades propuestas de media y retención deben estar alineadas y sin solapamientos."""
    proposal_dir = REPO_ROOT / "deploy/systemd-aws-proposal"
    media_service = (proposal_dir / "turnobot-backup-media.service").read_text(encoding="utf-8")
    media_timer = (proposal_dir / "turnobot-backup-media.timer").read_text(encoding="utf-8")
    ret_plan_service = (proposal_dir / "turnobot-backup-retention-plan.service").read_text(
        encoding="utf-8"
    )
    ret_plan_timer = (proposal_dir / "turnobot-backup-retention-plan.timer").read_text(
        encoding="utf-8"
    )
    ret_apply_service = (proposal_dir / "turnobot-backup-retention-apply.service").read_text(
        encoding="utf-8"
    )

    # Media service & timer
    assert "/home/ubuntu/turnobot/.venv312/bin/python" in media_service
    assert "/home/ubuntu/turnobot/scripts/backup_media.py" in media_service
    assert "--media-dir /var/lib/turnobot/media" in media_service
    assert f"--state-dir {SHARED_STATE_DIR}" in media_service
    assert "EnvironmentFile=/etc/turnobot.env" in media_service
    assert "turnobot-backup.service" in media_service
    assert "turnobot-backup-recovery-set.service" in media_service
    assert "OnCalendar=*-*-* 05:00:00" in media_timer

    # No legacy prune units in AWS proposal
    assert not (proposal_dir / "turnobot-backup-prune.service").exists()
    assert not (proposal_dir / "turnobot-backup-prune.timer").exists()

    # Retention plan timer is strictly non-destructive
    ret_plan_exec = next(
        line for line in ret_plan_service.splitlines() if line.startswith("ExecStart=")
    )
    assert "backup_retention.py --mode plan --remote-verify" in ret_plan_exec
    assert "--mode apply" not in ret_plan_exec
    assert "--emit-manifest" not in ret_plan_exec
    assert "OnCalendar=*-*-* 04:00:00" in ret_plan_timer
    assert "Unit=turnobot-backup-retention-plan.service" in ret_plan_timer

    # Retention apply service requires manifest + remote-verify and has no timer
    assert "backup_retention.py --mode apply" in ret_apply_service
    assert "--remote-verify" in ret_apply_service
    assert "TURNOBOT_RETENTION_MANIFEST_KEY" in ret_apply_service
    assert "TURNOBOT_RETENTION_MANIFEST_PATH" in ret_apply_service
    assert not (proposal_dir / "turnobot-backup-retention-apply.timer").exists()
