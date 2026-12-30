"""Platform directory data and authorization on both database engines."""

from contextlib import closing

import pytest

import app as application
import application.tenant as tenant
from database import database
from services import platform, platform_management, visual_identity
from tests.test_google_calendar_hybrid import db_connect  # noqa: F401

pytestmark = pytest.mark.no_pg
EMAIL = "platform-a151@example.test"
PASSWORD = "synthetic-platform-a151-pass"


@pytest.fixture
def management(db_connect, monkeypatch):  # noqa: F811
    for module in (database, platform_management, visual_identity, application, tenant):
        monkeypatch.setattr(module, "get_connection", db_connect)
    application.rate_limit_state.clear()
    platform.create_superadmin(EMAIL, PASSWORD, "Platform QA")
    with closing(db_connect()) as db:
        active = db.execute(
            "INSERT INTO businesses(name,slug,active,pending) VALUES ('A151 Alfa','a151-alfa',TRUE,FALSE)"
        ).lastrowid
        pending = db.execute(
            "INSERT INTO businesses(name,slug,active,pending) VALUES ('A151 Beta','a151-beta',FALSE,TRUE)"
        ).lastrowid
        db.execute(
            "INSERT INTO businesses(name,slug,active,pending) VALUES ('A151 Gamma','a151-gamma',FALSE,FALSE)"
        )
        db.execute(
            "INSERT INTO business_settings(business_id,business_name,business_type,timezone) VALUES (?,'Alfa','Peluquería','UTC')",
            (active,),
        )
        db.execute("INSERT INTO services(business_id,name) VALUES (?,'Servicio Alfa')", (active,))
        db.execute(
            "INSERT INTO services(business_id,name) VALUES (?,'Servicio privado Beta')", (pending,)
        )
        db.execute(
            "INSERT INTO weekly_schedules(business_id,day_of_week,is_open,morning_start,morning_end) VALUES (?,0,TRUE,'09:00','18:00')",
            (active,),
        )
        db.execute(
            "INSERT INTO audit_log(business_id,action) VALUES (?,'a151_alfa'),(?,'a151_beta')",
            (active, pending),
        )
        account = db.execute(
            "INSERT INTO users(email,password_hash) VALUES ('owner-a151@example.test','irrelevant')"
        ).lastrowid
        for expires, revoked in [
            ("2090-01-01", None),
            ("2000-01-01", None),
            ("2090-01-01", "2020-01-01"),
        ]:
            db.execute(
                """INSERT INTO invitations(business_id,user_id,email,token_hash,expires_at,revoked_at)
                VALUES (?,?,'owner-a151@example.test','synthetic-secret-hash',?,?)""",
                (pending, account, expires, revoked),
            )
        db.commit()
    return active, pending


def platform_login(client):
    client.get("/superadmin/login")
    with client.session_transaction() as cookie:
        csrf = cookie["csrf_token"]
    response = client.post(
        "/superadmin/login", data={"email": EMAIL, "password": PASSWORD, "csrf_token": csrf}
    )
    assert response.status_code == 302
    return csrf


def test_directory_data_filters_and_pagination(management, monkeypatch):
    active, pending = management
    monkeypatch.setattr(platform_management, "PAGE_SIZE", 1)
    first = platform_management.directory(" A151 ", "", "name", 1)
    assert first["count"] == 3
    assert first["pages"] == 3
    assert first["businesses"][0]["id"] == active
    assert first["businesses"][0]["completed"] == 3
    assert first["indicators"]["invited"] == 1
    assert first["indicators"]["active"] >= 1
    assert first["indicators"]["inactive"] >= 1
    assert first["indicators"]["pending"] >= 1
    assert first["indicators"]["incomplete"] >= 2
    invited = platform_management.directory("a151", "invited", "progress", 999)
    assert invited["count"] == 1
    assert invited["page"] == 1
    assert invited["businesses"][0]["id"] == pending
    assert invited["businesses"][0]["completed"] == 1
    assert platform_management.directory("a151%", "", "bad-order", -1)["count"] == 0


def test_platform_gate_csrf_and_business_scope(management):
    active, pending = management
    client = application.app.test_client()
    with client.session_transaction() as cookie:
        cookie["user_id"] = 1
        cookie["business_id"] = active
        cookie["role"] = "owner"
    for path in ("/superadmin", f"/superadmin/negocios/{pending}"):
        assert "/superadmin/login" in client.get(path).location
    csrf = platform_login(client)
    directory = client.get("/superadmin?q=a151&status=active")
    assert directory.status_code == 200
    assert "A151 Alfa" in directory.text
    assert "A151 Beta" not in directory.text
    detail = client.get(f"/superadmin/negocios/{active}?business_id={pending}")
    assert detail.status_code == 200
    assert "Servicio Alfa" in detail.text
    assert "Servicio privado Beta" not in detail.text
    assert "a151 alfa" in detail.text
    assert "a151 beta" not in detail.text
    assert "data:image/png;base64," in detail.text
    invite_page = client.get(f"/superadmin/negocios/{pending}").text
    assert "Vencida" in invite_page
    assert "Revocada" in invite_page
    assert "synthetic-secret-hash" not in invite_page
    assert client.get("/superadmin/negocios/999999").status_code == 404
    assert client.post(f"/superadmin/negocios/{active}/desactivar").status_code == 400
    assert (
        client.post("/superadmin/identidad/999999/preset", data={"csrf_token": csrf}).status_code
        == 404
    )
    assert (
        client.post("/superadmin/negocios/999999/activar", data={"csrf_token": csrf}).status_code
        == 404
    )
    blocked = client.post(f"/superadmin/negocios/{pending}/activar", data={"csrf_token": csrf})
    assert "error=" in blocked.location
    assert not platform.get_business_by_id_platform(pending)["active"]
    assert platform.get_business_by_id_platform(active)["active"]
    changed = client.post(
        f"/superadmin/negocios/{active}/desactivar",
        data={"csrf_token": csrf, "business_id": pending},
    )
    assert changed.status_code == 302
    assert not platform.get_business_by_id_platform(active)["active"]
    assert platform.get_business_by_id_platform(pending)["pending"]
    assert "business_disabled" in {
        entry["action"] for entry in platform_management.detail(active)["business_audit"]
    }
    assert "business_disabled" not in {
        entry["action"] for entry in platform_management.detail(pending)["business_audit"]
    }
