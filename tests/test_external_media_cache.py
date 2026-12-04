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
