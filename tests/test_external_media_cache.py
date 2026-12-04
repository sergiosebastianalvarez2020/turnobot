"""Pruebas de caché externa regenerable y de publicación atómica."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest
from flask import Flask

import application.media as media
from application.media_lock import exclusive_media_lock
from routes.register_media import register
from scripts.backup_media import collect_media_files

pytestmark = pytest.mark.no_pg


def make_png(path: Path) -> None:
    from PIL import Image

    Image.new("RGB", (8, 8), (10, 20, 30)).save(path, format="PNG")


def _create_symlink_or_skip(target: Path, link: Path, *, is_directory: bool = False) -> None:
    try:
        os.symlink(target, link, target_is_directory=is_directory)
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows no permite crear symlinks sin privilegios; ejecutar en Linux")
        raise


def _media_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "persistent" / "media"
    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(root))
    monkeypatch.delenv("TURNOBOT_MEDIA_LOCK_PATH", raising=False)
    return root


def _force_descriptor_reuse(descriptor: int, sentinel_path: Path, payload: bytes) -> None:
    """Hace que ``descriptor`` apunte al centinela, reutilizando el número real."""
    sentinel_path.write_bytes(payload)
    sentinel_descriptor = os.open(sentinel_path, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        if sentinel_descriptor != descriptor:
            os.dup2(sentinel_descriptor, descriptor)
    finally:
        if sentinel_descriptor != descriptor:
            os.close(sentinel_descriptor)


def _assert_descriptor_has_bytes(descriptor: int, payload: bytes) -> None:
    """Comprueba que el descriptor sigue abierto y apunta al centinela."""
    current = os.fstat(descriptor)
    assert current.st_size == len(payload)
    os.lseek(descriptor, 0, os.SEEK_SET)
    assert os.read(descriptor, len(payload)) == payload


def _close_descriptor_if_open(descriptor: int) -> None:
    try:
        os.close(descriptor)
    except OSError:
        pass


def test_external_cache_is_sibling_and_deterministic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _media_root(tmp_path, monkeypatch)
    first = media.external_image_cache_path("https://cdn.example/logo.png")

    assert first == media.external_image_cache_path("https://cdn.example/logo.png")
    assert first.parent == root.parent / "external-cache"
    assert first.parent != root
    assert root not in first.parents
    if os.name != "nt":
        assert first.parent.stat().st_mode & 0o777 == 0o700


def test_external_cache_uses_development_media_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TURNOBOT_MEDIA_DIR", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    cache_path = media.external_image_cache_path("https://cdn.example/logo.png")

    assert cache_path.parent == tmp_path / ".turnobot" / "external-cache"
    assert cache_path.parent != tmp_path / ".turnobot" / "media" / "external"


def test_external_cache_rejects_media_root_named_external_cache_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "persistent" / "external-cache"
    root.mkdir(parents=True)
    business_dir = root / "business_1"
    business_dir.mkdir()
    sentinel = business_dir / "existing-media.png"
    sentinel.write_bytes(b"existing business media")
    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(root))

    with pytest.raises(OSError, match="debe estar fuera de TURNOBOT_MEDIA_DIR"):
        media.external_image_cache_path("https://cdn.example/logo.png")

    assert set(root.rglob("*")) == {business_dir, sentinel}


def test_external_cache_rejects_symlink_resolving_inside_media_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _media_root(tmp_path, monkeypatch)
    root.mkdir(parents=True)
    internal_cache = root / "internal-cache"
    internal_cache.mkdir()
    _create_symlink_or_skip(internal_cache, root.parent / "external-cache", is_directory=True)

    with pytest.raises(OSError, match="debe estar fuera de TURNOBOT_MEDIA_DIR"):
        media.external_image_cache_path("https://cdn.example/logo.png")

    assert list(internal_cache.iterdir()) == []


def test_external_cache_atomic_write_and_no_orphan_temporaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"
    target = media.write_external_image_cache(url, b"complete image bytes")

    assert target.read_bytes() == b"complete image bytes"
    assert media.read_external_image_cache(url) == b"complete image bytes"
    assert list(target.parent.glob(f".{target.name}.*.tmp")) == []
    if os.name != "nt":
        assert target.parent.stat().st_mode & 0o777 == 0o700
        assert target.stat().st_mode & 0o777 == 0o600


def test_failed_cache_publication_preserves_previous_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"
    target = media.write_external_image_cache(url, b"previous valid cache")

    def fail_replace(_source: Path, _destination: Path) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(media, "read_external_image_cache", lambda _url: None)
    monkeypatch.setattr(media.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        media.write_external_image_cache(url, b"new cache")

    assert target.read_bytes() == b"previous valid cache"
    assert list(target.parent.glob(f".{target.name}.*.tmp")) == []


def test_concurrent_cache_writes_publish_only_complete_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"
    payloads = [bytes([index]) * (64 * 1024 + index) for index in range(1, 9)]
    errors: list[BaseException] = []

    def write(payload: bytes) -> None:
        try:
            media.write_external_image_cache(url, payload)
        except BaseException as exc:  # pragma: no cover - assertion reports worker error
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(payload,)) for payload in payloads]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    target = media.external_image_cache_path(url)
    assert not errors, errors
    assert target.read_bytes() in payloads
    assert list(target.parent.glob(f".{target.name}.*.tmp")) == []


def test_external_cache_does_not_take_business_media_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"

    with exclusive_media_lock(root):
        media.write_external_image_cache(url, b"external cache")

    assert media.read_external_image_cache(url) == b"external cache"


def test_external_cache_refuses_symlinked_cache_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"
    target = media.external_image_cache_path(url)
    outside = tmp_path / "outside.img"
    outside.write_bytes(b"outside")
    _create_symlink_or_skip(outside, target)

    with pytest.raises(OSError, match="no es seguro"):
        media.read_external_image_cache(url)


def test_external_cache_refuses_symlinked_cache_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _media_root(tmp_path, monkeypatch)
    root.parent.mkdir(parents=True)
    outside = tmp_path / "outside-cache"
    outside.mkdir()
    _create_symlink_or_skip(outside, root.parent / "external-cache", is_directory=True)

    with pytest.raises(OSError, match="directorio de caché externa no es seguro"):
        media.external_image_cache_path("https://cdn.example/logo.png")


def test_external_cache_refuses_hardlinked_cache_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"
    target = media.write_external_image_cache(url, b"cache bytes")
    os.link(target, tmp_path / "linked-cache.img")

    with pytest.raises(OSError, match="no es seguro"):
        media.read_external_image_cache(url)


def test_media_external_route_serves_and_reuses_atomic_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _media_root(tmp_path, monkeypatch)
    app = Flask(__name__)
    register(app)
    calls = 0

    def fetch(_url: str) -> tuple[bytes, None]:
        nonlocal calls
        calls += 1
        return b"\x89PNG\r\n\x1a\nimage-data", None

    monkeypatch.setattr("routes.media.fetch_external_image", fetch)
    client = app.test_client()
    url = "/media/external?url=https%3A%2F%2Fcdn.example%2Flogo.png"

    first = client.get(url)
    second = client.get(url)

    assert first.status_code == second.status_code == 200
    assert first.data == second.data == b"\x89PNG\r\n\x1a\nimage-data"
    assert first.mimetype == second.mimetype == "image/png"
    assert calls == 1


def test_media_external_route_returns_not_found_for_ssrf_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _media_root(tmp_path, monkeypatch)
    app = Flask(__name__)
    register(app)
    monkeypatch.setattr("routes.media.fetch_external_image", lambda _url: (None, "SSRF blocked"))

    response = app.test_client().get("/media/external?url=http%3A%2F%2F127.0.0.1%2F")

    assert response.status_code == 404
    assert list((tmp_path / "persistent" / "external-cache").glob("*")) == []


def test_backup_skips_only_normal_legacy_external_cache(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    business = media_root / "business_7"
    legacy = media_root / "external"
    business.mkdir(parents=True)
    legacy.mkdir()
    make_png(business / f"logo_{'a' * 32}.png")
    (legacy / "cached.img").write_bytes(b"regenerable")

    files = collect_media_files(media_root)

    assert [entry[1] for entry in files] == [f"business_7/logo_{'a' * 32}.png"]


def test_backup_rejects_legacy_external_symlink(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    media_root.mkdir()
    target = tmp_path / "external-cache"
    target.mkdir()
    _create_symlink_or_skip(target, media_root / "external", is_directory=True)

    with pytest.raises(ValueError, match="symlinks ni reparse points"):
        collect_media_files(media_root)


def test_backup_rejects_legacy_external_file(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    media_root.mkdir()
    (media_root / "external").write_text("unexpected file", encoding="utf-8")

    with pytest.raises(ValueError, match="Entrada inesperada"):
        collect_media_files(media_root)


def test_backup_rejects_unrecognized_directory_beside_legacy_cache(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    (media_root / "external").mkdir(parents=True)
    (media_root / "unexpected").mkdir()

    with pytest.raises(ValueError, match="Directorio de negocio inesperado"):
        collect_media_files(media_root)


def test_new_external_cache_never_enters_business_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _media_root(tmp_path, monkeypatch)
    business = root / "business_3"
    business.mkdir(parents=True)
    make_png(business / f"cover_{'b' * 32}.png")
    external_image = tmp_path / "external-image.png"
    make_png(external_image)
    cache_path = media.write_external_image_cache(
        "https://cdn.example/logo.png", external_image.read_bytes()
    )

    assert cache_path.parent != root
    assert root not in cache_path.parents
    assert (
        media.read_external_image_cache("https://cdn.example/logo.png")
        == external_image.read_bytes()
    )

    files = collect_media_files(root)

    assert [entry[1] for entry in files] == [f"business_3/cover_{'b' * 32}.png"]
    assert files[0][2] > 0


def test_external_cache_stays_outside_business_archive_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _media_root(tmp_path, monkeypatch)
    media.write_external_image_cache("https://cdn.example/logo.png", b"cache")
    business = root / "business_11"
    business.mkdir(parents=True)
    make_png(business / f"logo_{'c' * 32}.png")

    files = collect_media_files(root)

    assert len(files) == 1
    assert files[0][1].startswith("business_11/")
    assert all("external-cache" not in item[1] for item in files)


def test_write_external_cache_flush_failure_cleans_up_and_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fallo en flush() limpia el temporal y propaga el error sin doble cierre."""
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"

    original_fdopen = media.os.fdopen
    captured: list[int] = []

    class FailingHandle:
        def __init__(self, real_handle):
            self._real = real_handle

        def write(self, data: bytes) -> int:
            return self._real.write(data)

        def flush(self) -> None:
            raise OSError("simulated flush failure")

        def fileno(self) -> int:
            return self._real.fileno()

        def close(self) -> None:
            self._real.close()

    def failing_fdopen(fd: int, mode: str):
        if "w" in mode:
            captured.append(fd)
            real = original_fdopen(fd, mode)
            return FailingHandle(real)
        return original_fdopen(fd, mode)

    monkeypatch.setattr(media.os, "fdopen", failing_fdopen)

    with pytest.raises(OSError, match="simulated flush failure"):
        media.write_external_image_cache(url, b"test data")

    assert captured
    with pytest.raises(OSError):
        os.fstat(captured[0])
    cache_dir = tmp_path / "persistent" / "external-cache"
    assert list(cache_dir.glob("*.tmp")) == []


def test_write_external_cache_fsync_failure_cleans_up_and_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fallo en fsync() limpia el temporal y propaga el error sin doble cierre."""
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"

    original_fsync = media.os.fsync
    original_fdopen = media.os.fdopen
    captured: list[int] = []

    def failing_fsync(fd: int) -> None:
        raise OSError("simulated fsync failure")

    def tracking_fdopen(fd: int, mode: str):
        if "w" in mode:
            captured.append(fd)
        return original_fdopen(fd, mode)

    monkeypatch.setattr(media.os, "fsync", failing_fsync)
    monkeypatch.setattr(media.os, "fdopen", tracking_fdopen)

    with pytest.raises(OSError, match="simulated fsync failure"):
        media.write_external_image_cache(url, b"test data")

    assert captured
    with pytest.raises(OSError):
        os.fstat(captured[0])
    cache_dir = tmp_path / "persistent" / "external-cache"
    assert list(cache_dir.glob("*.tmp")) == []

    monkeypatch.setattr(media.os, "fsync", original_fsync)
    monkeypatch.setattr(media.os, "fdopen", original_fdopen)


def test_write_external_cache_descriptor_not_double_closed_on_flush_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica que el descriptor no se cierre dos veces tras fallo de flush()."""
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"

    close_calls: list[int] = []
    original_close = media.os.close

    def tracking_close(fd: int) -> None:
        close_calls.append(fd)
        original_close(fd)

    monkeypatch.setattr(media.os, "close", tracking_close)

    original_fdopen = media.os.fdopen
    captured: list[int] = []

    class FailingHandle:
        def __init__(self, real_handle):
            self._real = real_handle

        def write(self, data: bytes) -> int:
            return self._real.write(data)

        def flush(self) -> None:
            raise OSError("simulated flush failure")

        def fileno(self) -> int:
            return self._real.fileno()

        def close(self) -> None:
            self._real.close()

    def failing_fdopen(fd: int, mode: str):
        if "w" in mode:
            captured.append(fd)
            real = original_fdopen(fd, mode)
            return FailingHandle(real)
        return original_fdopen(fd, mode)

    monkeypatch.setattr(media.os, "fdopen", failing_fdopen)

    with pytest.raises(OSError, match="simulated flush failure"):
        media.write_external_image_cache(url, b"test data")

    assert captured
    assert captured[0] not in close_calls, (
        "El descriptor ya transferido no debe cerrarse manualmente"
    )
    with pytest.raises(OSError):
        os.fstat(captured[0])


def test_read_external_cache_fstat_failure_before_fdopen_closes_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fallo en fstat() antes de fdopen() cierra el descriptor manualmente."""
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"
    media.write_external_image_cache(url, b"valid cache")

    original_fstat = media.os.fstat
    captured: list[int] = []

    def failing_fstat(fd: int):
        captured.append(fd)
        raise OSError("simulated fstat failure")

    monkeypatch.setattr(media.os, "fstat", failing_fstat)

    with pytest.raises(OSError, match="simulated fstat failure"):
        media.read_external_image_cache(url)

    assert captured
    monkeypatch.setattr(media.os, "fstat", original_fstat)
    with pytest.raises(OSError):
        os.fstat(captured[0])


def test_read_external_cache_fdopen_failure_closes_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fallo en fdopen() cierra el descriptor manualmente."""
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"
    media.write_external_image_cache(url, b"valid cache")

    original_fdopen = media.os.fdopen
    captured: list[int] = []

    def failing_fdopen(fd: int, mode: str):
        if "r" in mode:
            captured.append(fd)
            raise OSError("simulated fdopen failure")
        return original_fdopen(fd, mode)

    monkeypatch.setattr(media.os, "fdopen", failing_fdopen)

    with pytest.raises(OSError, match="simulated fdopen failure"):
        media.read_external_image_cache(url)

    assert captured
    monkeypatch.setattr(media.os, "fdopen", original_fdopen)
    with pytest.raises(OSError):
        os.fstat(captured[0])


def test_read_external_cache_read_failure_propagates_without_double_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fallo en read() propaga el error sin doble cierre del descriptor."""
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"
    media.write_external_image_cache(url, b"valid cache")

    close_calls: list[int] = []
    original_close = media.os.close

    def tracking_close(fd: int) -> None:
        close_calls.append(fd)
        original_close(fd)

    monkeypatch.setattr(media.os, "close", tracking_close)

    original_fdopen = media.os.fdopen
    captured: list[int] = []

    class FailingReadHandle:
        def __init__(self, real_handle):
            self._real = real_handle

        def read(self, size: int) -> bytes:
            raise OSError("simulated read failure")

        def fileno(self) -> int:
            return self._real.fileno()

        def close(self) -> None:
            self._real.close()

    def failing_fdopen(fd: int, mode: str):
        if "r" in mode:
            captured.append(fd)
            real = original_fdopen(fd, mode)
            return FailingReadHandle(real)
        return original_fdopen(fd, mode)

    monkeypatch.setattr(media.os, "fdopen", failing_fdopen)

    with pytest.raises(OSError, match="simulated read failure"):
        media.read_external_image_cache(url)

    assert captured
    assert captured[0] not in close_calls, (
        "El descriptor ya transferido no debe cerrarse manualmente"
    )
    with pytest.raises(OSError):
        os.fstat(captured[0])

    monkeypatch.setattr(media.os, "fdopen", original_fdopen)
    monkeypatch.setattr(media.os, "close", original_close)


def test_read_external_cache_post_read_validation_failure_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fallo en validación post-lectura (tamaño/mtime) propaga el error."""
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"
    media.write_external_image_cache(url, b"valid cache")

    original_fstat = media.os.fstat
    original_fdopen = media.os.fdopen
    captured: list[int] = []

    class ModifiedStatResult:
        def __init__(self, base: media.os.stat_result):
            for attr in dir(base):
                if not attr.startswith("_"):
                    setattr(self, attr, getattr(base, attr))
            self.st_size = base.st_size + 100
            self.st_mtime_ns = base.st_mtime_ns + 1

    def modified_fstat(fd: int):
        return ModifiedStatResult(original_fstat(fd))

    def tracking_fdopen(fd: int, mode: str):
        if "r" in mode:
            captured.append(fd)
        return original_fdopen(fd, mode)

    monkeypatch.setattr(media.os, "fstat", modified_fstat)
    monkeypatch.setattr(media.os, "fdopen", tracking_fdopen)

    with pytest.raises(OSError, match="tamaño de la caché externa no es válido"):
        media.read_external_image_cache(url)

    assert captured
    monkeypatch.setattr(media.os, "fstat", original_fstat)
    monkeypatch.setattr(media.os, "fdopen", original_fdopen)
    with pytest.raises(OSError):
        os.fstat(captured[0])


def test_read_external_cache_descriptor_not_double_closed_on_read_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica que el descriptor no se cierre dos veces tras fallo de read()."""
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"
    media.write_external_image_cache(url, b"valid cache")

    close_calls: list[int] = []
    original_close = media.os.close

    def tracking_close(fd: int) -> None:
        close_calls.append(fd)
        original_close(fd)

    monkeypatch.setattr(media.os, "close", tracking_close)

    original_fdopen = media.os.fdopen
    captured: list[int] = []

    class FailingReadHandle:
        def __init__(self, real_handle):
            self._real = real_handle

        def read(self, size: int) -> bytes:
            raise OSError("simulated read failure")

        def fileno(self) -> int:
            return self._real.fileno()

        def close(self) -> None:
            self._real.close()

    def failing_fdopen(fd: int, mode: str):
        if "r" in mode:
            captured.append(fd)
            real = original_fdopen(fd, mode)
            return FailingReadHandle(real)
        return original_fdopen(fd, mode)

    monkeypatch.setattr(media.os, "fdopen", failing_fdopen)

    with pytest.raises(OSError, match="simulated read failure"):
        media.read_external_image_cache(url)

    assert captured
    assert captured[0] not in close_calls, (
        "El descriptor ya transferido no debe cerrarse manualmente"
    )
    with pytest.raises(OSError):
        os.fstat(captured[0])

    monkeypatch.setattr(media.os, "fdopen", original_fdopen)
    monkeypatch.setattr(media.os, "close", original_close)


def test_write_external_cache_fdopen_failure_closes_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fallo en fdopen() antes de transferir propiedad cierra el descriptor manualmente."""
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"

    original_fdopen = media.os.fdopen
    captured: list[int] = []

    def failing_fdopen(fd: int, mode: str):
        if "w" in mode:
            captured.append(fd)
            raise OSError("simulated fdopen failure")
        return original_fdopen(fd, mode)

    monkeypatch.setattr(media.os, "fdopen", failing_fdopen)

    with pytest.raises(OSError, match="simulated fdopen failure"):
        media.write_external_image_cache(url, b"test data")

    assert captured
    monkeypatch.setattr(media.os, "fdopen", original_fdopen)
    with pytest.raises(OSError):
        os.fstat(captured[0])
    cache_dir = tmp_path / "persistent" / "external-cache"
    assert list(cache_dir.glob("*.tmp")) == []


def test_descriptor_reuse_not_closed_accidentally_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simula reutilización real de descriptor tras fallo de flush()."""
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"
    sentinel_path = tmp_path / "sentinel-write.bin"
    sentinel_payload = b"sentinel write descriptor"

    original_fdopen = media.os.fdopen
    captured: list[int] = []

    class FailingHandle:
        def __init__(self, real_handle, descriptor: int):
            self._real = real_handle
            self._descriptor = descriptor

        def write(self, data: bytes) -> int:
            return self._real.write(data)

        def flush(self) -> None:
            raise OSError("simulated flush failure")

        def fileno(self) -> int:
            return self._real.fileno()

        def close(self) -> None:
            self._real.close()
            _force_descriptor_reuse(self._descriptor, sentinel_path, sentinel_payload)

    def failing_fdopen(fd: int, mode: str):
        if "w" in mode:
            captured.append(fd)
            real = original_fdopen(fd, mode)
            return FailingHandle(real, fd)
        return original_fdopen(fd, mode)

    monkeypatch.setattr(media.os, "fdopen", failing_fdopen)

    with pytest.raises(OSError, match="simulated flush failure"):
        media.write_external_image_cache(url, b"test data")

    assert captured
    descriptor = captured[0]
    try:
        _assert_descriptor_has_bytes(descriptor, sentinel_payload)
    finally:
        _close_descriptor_if_open(descriptor)
    cache_dir = tmp_path / "persistent" / "external-cache"
    assert list(cache_dir.glob("*.tmp")) == []


def test_descriptor_reuse_not_closed_accidentally_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simula reutilización real de descriptor tras fallo de read()."""
    _media_root(tmp_path, monkeypatch)
    url = "https://cdn.example/logo.png"
    media.write_external_image_cache(url, b"valid cache")
    sentinel_path = tmp_path / "sentinel-read.bin"
    sentinel_payload = b"sentinel read descriptor"

    original_fdopen = media.os.fdopen
    captured: list[int] = []

    class FailingReadHandle:
        def __init__(self, real_handle, descriptor: int):
            self._real = real_handle
            self._descriptor = descriptor

        def read(self, size: int) -> bytes:
            raise OSError("simulated read failure")

        def fileno(self) -> int:
            return self._real.fileno()

        def close(self) -> None:
            self._real.close()
            _force_descriptor_reuse(self._descriptor, sentinel_path, sentinel_payload)

    def failing_fdopen(fd: int, mode: str):
        if "r" in mode:
            captured.append(fd)
            real = original_fdopen(fd, mode)
            return FailingReadHandle(real, fd)
        return original_fdopen(fd, mode)

    monkeypatch.setattr(media.os, "fdopen", failing_fdopen)

    with pytest.raises(OSError, match="simulated read failure"):
        media.read_external_image_cache(url)

    assert captured
    descriptor = captured[0]
    try:
        _assert_descriptor_has_bytes(descriptor, sentinel_payload)
    finally:
        _close_descriptor_if_open(descriptor)
