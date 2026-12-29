"""Server-bound platform delegation on SQLite and disposable PostgreSQL."""

from contextlib import closing

import pytest

import app as application
import routes.customer_identity as customer_identity
import services.knowledge as knowledge
import services.product as product
from database import database
from services import platform_delegation
from tests.test_superadmin_management import db_connect, management, platform_login  # noqa: F401

pytestmark = pytest.mark.no_pg


@pytest.fixture(autouse=True)
def isolated_connection(db_connect, monkeypatch):  # noqa: F811
    for module in (customer_identity, knowledge, product):
        monkeypatch.setattr(module, "get_connection", db_connect)


def test_delegated_access_is_scoped_audited_and_revocable(management):  # noqa: F811
    business_id, other_id = management
    client = application.app.test_client()
    start_url = f"/superadmin/negocios/{business_id}/gestionar"
    assert client.post(start_url).status_code == 302
    csrf = platform_login(client)
    assert (
        client.post("/superadmin/negocios/999999/gestionar", data={"csrf_token": csrf}).status_code
        == 404
    )
    assert platform_delegation.current(None, None, None) is None
    assert client.post("/superadmin/gestionar/salir", data={"csrf_token": csrf}).status_code == 403
    assert client.post(start_url).status_code == 400
    foreign = client.post(
        start_url, data={"csrf_token": csrf}, headers={"Origin": "https://foreign.example"}
    )
    assert foreign.status_code == 403

    started = client.post(start_url, data={"csrf_token": csrf})
    assert started.status_code == 302
    assert started.location.endswith("/b/a151-alfa/admin")
    with client.session_transaction() as browser_session:
        raw_token = browser_session["delegated_token"]
        platform_user_id = browser_session["platform_user_id"]
    with closing(database.get_connection()) as conn:
        stored = conn.execute(
            "SELECT token_hash, platform_user_id FROM platform_delegations WHERE business_id=?",
            (business_id,),
        ).fetchone()
    assert stored["token_hash"] != raw_token
    assert stored["platform_user_id"] == platform_user_id
    assert client.post(start_url, data={"csrf_token": csrf}).status_code == 409
    panel = client.get(started.location)
    assert panel.status_code == 200
    assert "Modo gestión asistida" in panel.text
    assert "Volver al superadministrador" in panel.text
    assert "owner-a151@example.test" not in panel.text
    assert "synthetic-secret-hash" not in panel.text

    with closing(database.get_connection()) as conn:
        other_active = conn.execute(
            "INSERT INTO businesses(name,slug,active,pending) VALUES ('A153 Otro','a153-otro',TRUE,FALSE)"
        ).lastrowid
        conn.commit()
    assert client.get(f"/b/a153-otro/admin?business_id={business_id}").status_code == 403
    assert client.get(f"/superadmin/negocios/{other_id}").status_code == 403
    assert client.get("/superadmin").status_code == 403
    assert client.get("/b/a151-alfa").status_code == 200
    assert client.get("/admin").status_code == 403
    assert client.get("/b/a151-alfa/admin/usuarios").status_code == 403
    assert client.get("/b/a151-alfa/admin/fidelizacion").status_code == 403
    assert client.get("/b/a151-alfa/admin/agenda").status_code == 403
    assert client.get("/b/a151-alfa/admin/metricas").status_code == 403
    assert (
        client.post("/b/a151-alfa/admin/turnos/crear", data={"csrf_token": csrf}).status_code == 403
    )
    assert (
        client.post("/b/a151-alfa/admin/servicios/guardar", data={"csrf_token": "bad"}).status_code
        == 400
    )
    assert (
        client.post(
            "/b/a151-alfa/admin/servicios/guardar",
            data={"csrf_token": csrf},
            headers={"Origin": "https://foreign.example"},
        ).status_code
        == 403
    )
    saved = client.post(
        "/b/a151-alfa/admin/servicios/guardar",
        data={
            "csrf_token": csrf,
            "name": "Servicio delegado",
            "price": "100",
            "duration": "30",
            "description": "Atención asistida",
            "active": "1",
        },
    )
    assert saved.status_code == 302
    resource = client.post(
        "/b/a151-alfa/admin/recursos/crear",
        data={"csrf_token": csrf, "name": "Profesional delegado"},
    )
    assert resource.status_code == 302
    schedule = client.post(
        "/b/a151-alfa/admin/horarios/guardar",
        data={
            "csrf_token": csrf,
            "day_0_open": "1",
            "day_0_morning_start": "10:00",
            "day_0_morning_end": "17:00",
        },
    )
    assert schedule.status_code == 302
    with closing(database.get_connection()) as conn:
        service = conn.execute(
            "SELECT id,description FROM services WHERE business_id=? AND name='Servicio delegado'",
            (business_id,),
        ).fetchone()
        denied_audits = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE business_id=? AND action='delegation_denied'",
            (business_id,),
        ).fetchone()[0]
        operation_audits = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE business_id=? AND action='delegation_operation'",
            (business_id,),
        ).fetchone()[0]
        attributed_audits = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE business_id=? AND platform_user_id=? AND action LIKE 'delegation_%'",
            (business_id, platform_user_id),
        ).fetchone()[0]
        saved_resource = conn.execute(
            "SELECT id FROM resources WHERE business_id=? AND name='Profesional delegado'",
            (business_id,),
        ).fetchone()
        saved_schedule = conn.execute(
            "SELECT morning_start FROM weekly_schedules WHERE business_id=? AND day_of_week=0",
            (business_id,),
        ).fetchone()
    assert service is not None
    assert service["description"] == "Atención asistida"
    assert saved_resource is not None
    assert str(saved_schedule["morning_start"]).startswith("10:00")
    assert denied_audits >= 4
    assert operation_audits >= 1
    assert attributed_audits >= operation_audits

    stopped = client.post("/superadmin/gestionar/salir", data={"csrf_token": csrf})
    assert stopped.status_code == 302
    assert stopped.location.endswith(f"/superadmin/negocios/{business_id}")
    with closing(database.get_connection()) as conn:
        row = conn.execute(
            "SELECT revoked_at FROM platform_delegations WHERE business_id=?", (business_id,)
        ).fetchone()
        other_service = conn.execute(
            "SELECT 1 FROM services WHERE business_id=? AND name='Servicio delegado'", (other_id,)
        ).fetchone()
    assert row["revoked_at"] is not None
    assert other_service is None
    assert other_active != business_id
    assert client.get(started.location).status_code == 302


def test_delegation_expires_and_logout_ends_access(management):  # noqa: F811
    business_id, _ = management
    client = application.app.test_client()
    csrf = platform_login(client)
    start_url = f"/superadmin/negocios/{business_id}/gestionar"
    first = client.post(start_url, data={"csrf_token": csrf})
    assert first.status_code == 302
    with closing(database.get_connection()) as conn:
        conn.execute(
            "UPDATE platform_delegations SET expires_at='2000-01-01' WHERE business_id=?",
            (business_id,),
        )
        conn.commit()
    assert client.get(first.location).status_code == 403
    second = client.post(start_url, data={"csrf_token": csrf})
    assert second.status_code == 302
    assert client.post("/superadmin/logout", data={"csrf_token": "bad"}).status_code == 400
    assert client.get(second.location).status_code == 200
    assert client.post("/superadmin/logout", data={"csrf_token": csrf}).status_code == 302
    with closing(database.get_connection()) as conn:
        latest = conn.execute(
            "SELECT revoked_at FROM platform_delegations WHERE business_id=? ORDER BY id DESC LIMIT 1",
            (business_id,),
        ).fetchone()
    assert latest["revoked_at"] is not None
    assert client.get(second.location).status_code == 302
