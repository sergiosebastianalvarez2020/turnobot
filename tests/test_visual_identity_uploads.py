"""Carga segura de imágenes para la identidad visual del negocio."""

import io
import re
import threading
from pathlib import Path

import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage

import app as application
import routes.admin as admin_routes
from application.media import business_media_dir, save_business_image
from application.media_lock import exclusive_media_lock
from database.database import get_connection
from services import platform as platform_service
from services import visual_identity

pytestmark = pytest.mark.no_pg

SLUG = "visual-upload-biz"
EMAIL = "upload-owner@test-vi.com"
PASSWORD = "clave-segura-123"
FIELD_KEYS = {
    "logo": "logo_url",
    "favicon": "favicon_url",
    "cover": "cover_image_url",
    "header_bg": "header_bg_image_url",
}
FIELD_LIMITS = {
    "logo": 512 * 1024,
    "favicon": 64 * 1024,
    "cover": 2 * 1024 * 1024,
    "header_bg": 2 * 1024 * 1024,
}


def _png_bytes(size=(80, 48)):
    output = io.BytesIO()
    Image.new("RGBA", size, (20, 90, 160, 255)).save(output, format="PNG")
    return output.getvalue()


def _encoded_image(format_name):
    output = io.BytesIO()
    image = Image.new("RGBA", (80, 48), (20, 90, 160, 255))
    if format_name == "JPEG":
        image = image.convert("RGB")
    options = {"sizes": [(16, 16), (32, 32)]} if format_name == "ICO" else {}
    image.save(output, format=format_name, **options)
    return output.getvalue()


def _provision(slug, email):
    result = platform_service.provision_business("Upload Biz", slug, email)
    approved = platform_service.approve_business(result["business_id"])
    token = approved["invitation_url"].rsplit("/", 1)[-1]
    platform_service.accept_invitation(result["business_id"], token, PASSWORD)
    return result["business_id"]


@pytest.fixture
def media_admin(sqlite_temp_db, monkeypatch, tmp_path):
    monkeypatch.setenv("TURNOBOT_MEDIA_DIR", str(tmp_path))
    application.rate_limit_state.clear()
    client = application.app.test_client()
    business_id = _provision(SLUG, EMAIL)
    login_page = client.get(f"/b/{SLUG}/login")
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', login_page.text).group(1)
    client.post(f"/b/{SLUG}/login", data={"email": EMAIL, "password": PASSWORD, "csrf_token": csrf})
    with client.session_transaction() as session:
        csrf = session["csrf_token"]
    return client, business_id, csrf, tmp_path


def _upload(client, field, csrf, payload=None, filename="image.png", mimetype="image/png"):
    data = {"csrf_token": csrf}
    if payload is not None:
        data["image"] = (io.BytesIO(payload), filename, mimetype)
    return client.post(
        f"/b/{SLUG}/admin/identidad/media/{field}", data=data, content_type="multipart/form-data"
    )


@pytest.mark.parametrize("field,key", FIELD_KEYS.items())
def test_uploads_each_image_slot_and_persists_under_tenant(media_admin, field, key):
    client, business_id, csrf, _media_dir = media_admin
    response = _upload(client, field, csrf, _png_bytes())

    assert response.status_code == 200
    url = response.get_json()["url"]
    config, _locked = visual_identity.load_identity(business_id)
    assert config[key] == url
    assert url.startswith(f"/media/business_{business_id}/")
    image = client.get(url)
    assert image.status_code == 200
    assert image.data.startswith(b"\x00\x00\x01\x00" if field == "favicon" else b"\x89PNG")

    if field == "favicon":
        from PIL import Image

        with Image.open(io.BytesIO(image.data)) as icon:
            assert {16, 32, 48}.issubset({size[0] for size in icon.ico.sizes()})


@pytest.mark.parametrize(
    "format_name,extension,mimetype",
    [
        ("PNG", "png", "image/png"),
        ("JPEG", "jpg", "image/jpeg"),
        ("WEBP", "webp", "image/webp"),
        ("ICO", "ico", "image/x-icon"),
        ("GIF", "gif", "image/gif"),
    ],
)
def test_supported_image_formats_can_be_uploaded(media_admin, format_name, extension, mimetype):
    client, business_id, csrf, _media_dir = media_admin

    response = _upload(
        client, "logo", csrf, _encoded_image(format_name), f"selected.{extension}", mimetype
    )

    assert response.status_code == 200
    url = response.get_json()["url"]
    assert re.search(rf"logo_[a-f0-9]{{32}}\.{extension}$", url)
    assert (business_media_dir(business_id) / Path(url).name).is_file()


def test_upload_uses_random_storage_name_for_untrusted_filename(media_admin):
    client, business_id, csrf, media_dir = media_admin

    response = _upload(client, "logo", csrf, _png_bytes(), "..\\..\\outside.png")

    assert response.status_code == 200
    url = response.get_json()["url"]
    assert re.fullmatch(rf"/media/business_{business_id}/logo_[a-f0-9]{{32}}\.png", url)
    assert not (media_dir / "outside.png").exists()


@pytest.mark.parametrize("field,limit", FIELD_LIMITS.items())
def test_upload_rejects_file_over_field_limit(media_admin, field, limit):
    client, _business_id, csrf, _media_dir = media_admin
    valid_image = _png_bytes()
    payload = valid_image + (b"x" * (limit + 1 - len(valid_image)))

    response = _upload(client, field, csrf, payload)

    assert response.status_code == 400
    assert "supera el máximo" in response.get_json()["error"]


@pytest.mark.parametrize(
    ("payload", "filename", "mimetype", "message"),
    [
        (b"<html>no es una imagen</html>", "logo.png", "image/png", "no coincide"),
        (_png_bytes(), "logo.svg", "image/svg+xml", "Formato no permitido"),
        (_png_bytes(), "logo.png", "image/jpeg", "MIME"),
        (b"", "logo.png", "image/png", "vacío"),
        (b"\x89PNG\r\n\x1a\nnot a real png", "logo.png", "image/png", "dañada"),
    ],
)
def test_upload_rejects_invalid_format_mime_empty_and_malformed_files(
    media_admin, payload, filename, mimetype, message
):
    client, _business_id, csrf, _media_dir = media_admin

    response = _upload(client, "logo", csrf, payload, filename, mimetype)

    assert response.status_code == 400
    assert message.lower() in response.get_json()["error"].lower()


def test_upload_request_above_route_body_limit_is_rejected(media_admin):
    client, _business_id, csrf, _media_dir = media_admin
    payload = _png_bytes() + (b"x" * (FIELD_LIMITS["cover"] + 64 * 1024))

    response = _upload(client, "cover", csrf, payload)

    assert response.status_code == 413


def test_upload_requires_csrf_and_authorized_membership(media_admin):
    client, business_id, _csrf, _media_dir = media_admin
    response = client.post(
        f"/b/{SLUG}/admin/identidad/media/logo",
        data={"image": (io.BytesIO(_png_bytes()), "logo.png", "image/png")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 400

    other_slug = "other-visual-upload-biz"
    _provision(other_slug, "other-upload-owner@test-vi.com")
    response = client.post(
        f"/b/{other_slug}/admin/identidad/media/logo",
        data={
            "csrf_token": _csrf,
            "business_id": business_id,
            "image": (io.BytesIO(_png_bytes()), "logo.png", "image/png"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 302
    assert visual_identity.load_identity(business_id)[0]["logo_url"] == ""


def test_replace_and_delete_remove_only_owned_files(media_admin):
    client, business_id, csrf, _media_dir = media_admin
    first = _upload(client, "logo", csrf, _png_bytes()).get_json()["url"]
    first_path = business_media_dir(business_id) / Path(first).name
    assert first_path.is_file()

    second_response = _upload(client, "logo", csrf, _png_bytes((96, 48)))
    assert second_response.status_code == 200
    second = second_response.get_json()["url"]
    assert second != first
    assert not first_path.exists()
    second_path = business_media_dir(business_id) / Path(second).name
    assert second_path.is_file()

    deleted = client.post(
        f"/b/{SLUG}/admin/identidad/media/logo", data={"csrf_token": csrf, "action": "delete"}
    )
    assert deleted.status_code == 200
    assert deleted.get_json()["url"] == ""
    assert visual_identity.load_identity(business_id)[0]["logo_url"] == ""
    assert not second_path.exists()


def test_previous_image_is_deleted_under_lock_and_public_reads_remain_available(
    media_admin, monkeypatch
):
    client, business_id, csrf, media_dir = media_admin
    first_url = _upload(client, "logo", csrf, _png_bytes()).get_json()["url"]
    first_path = business_media_dir(business_id) / Path(first_url).name
    original_delete = admin_routes.delete_business_image
    lock_attempted = threading.Event()
    exclusive_acquired = threading.Event()
    lock_thread = None
    blocked_during_delete = []

    def observe_delete(owner_id, url):
        def acquire_exclusive():
            lock_attempted.set()
            with exclusive_media_lock(media_dir):
                exclusive_acquired.set()

        nonlocal lock_thread
        lock_thread = threading.Thread(target=acquire_exclusive)
        lock_thread.start()
        assert lock_attempted.wait(2)
        blocked_during_delete.append(not exclusive_acquired.wait(0.15))
        return original_delete(owner_id, url)

    monkeypatch.setattr("routes.admin.delete_business_image", observe_delete)
    replacement = _upload(client, "logo", csrf, _png_bytes((96, 48)))

    assert replacement.status_code == 200
    assert blocked_during_delete == [True]
    assert exclusive_acquired.wait(3)
    assert lock_thread is not None
    lock_thread.join(timeout=3)
    assert not lock_thread.is_alive()
    assert not first_path.exists()

    current_url = replacement.get_json()["url"]
    with exclusive_media_lock(media_dir):
        assert client.get(current_url).status_code == 200


def test_external_legacy_url_remains_supported(media_admin):
    client, business_id, _csrf, _media_dir = media_admin
    legacy_url = "https://images.example.test/legacy-logo.png"
    assert visual_identity.save_identity(business_id, {"logo_url": legacy_url})["success"]

    page = client.get(f"/b/{SLUG}/admin")

    assert page.status_code == 200
    assert f'value="{legacy_url}"' in page.text
    assert "Opción avanzada: usar una URL" in page.text


def test_locked_image_cannot_be_uploaded(media_admin):
    client, business_id, csrf, _media_dir = media_admin
    assert visual_identity.save_locked_options(business_id, ["logo_url"])["success"]

    response = _upload(client, "logo", csrf, _png_bytes())

    assert response.status_code == 403
    assert "bloqueada" in response.get_json()["error"]
    assert visual_identity.load_identity(business_id)[0]["logo_url"] == ""


def test_database_failure_cleans_new_upload(media_admin, monkeypatch):
    client, business_id, csrf, _media_dir = media_admin

    def fail_save(*_args, **_kwargs):
        return {"success": False, "reason": "storage_error"}

    monkeypatch.setattr(visual_identity, "save_identity", fail_save)
    response = _upload(client, "logo", csrf, _png_bytes())

    assert response.status_code == 500
    assert list(business_media_dir(business_id).iterdir()) == []


def test_visual_identity_upload_controls_and_preview_render(media_admin):
    client, _business_id, _csrf, _media_dir = media_admin

    page = client.get(f"/b/{SLUG}/admin")

    assert page.status_code == 200
    assert page.text.count('data-vi-media-field="') == 4
    assert 'accept="image/*,.ico"' in page.text
    assert "data-vi-crop-canvas" in page.text
    assert "data-vi-preview-logo" in page.text
    assert "data-vi-preview-cover" in page.text
    assert "data-vi-preview-header" in page.text


def test_media_storage_failure_does_not_change_visual_identity(media_admin, monkeypatch):
    client, business_id, csrf, _media_dir = media_admin
    old_url = save_business_image(
        business_id,
        FileStorage(stream=io.BytesIO(_png_bytes()), filename="old.png", content_type="image/png"),
        "logo",
    )
    assert visual_identity.save_identity(business_id, {"logo_url": old_url})["success"]

    def fail_save(*_args, **_kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr("routes.admin.save_business_image", fail_save)
    response = _upload(client, "logo", csrf, _png_bytes())

    assert response.status_code == 500
    assert visual_identity.load_identity(business_id)[0]["logo_url"] == old_url
    assert (business_media_dir(business_id) / Path(old_url).name).is_file()
    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT logo_url FROM business_settings WHERE business_id = ?", (business_id,)
        ).fetchone()
    finally:
        connection.close()
    assert row["logo_url"] == old_url
