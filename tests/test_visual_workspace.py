"""Visual drafts and sanitized business templates on isolated databases."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from threading import Barrier

import pytest

import app as application
import routes.customer_identity as customer_identity
import services.business_templates as templates
import services.knowledge as knowledge
import services.product as product
import services.visual_editor as editor
import services.visual_identity as visual_identity
from application.themes import get_preset
from database import database
from tests.test_superadmin_management import db_connect, management, platform_login  # noqa: F401

pytestmark = pytest.mark.no_pg
ACTOR = {"id": 1, "email": "platform-a151@example.test"}


@pytest.fixture(autouse=True)
def isolated_connections(db_connect, monkeypatch):  # noqa: F811
    for module in (editor, templates, customer_identity, knowledge, product):
        monkeypatch.setattr(module, "get_connection", db_connect)
    monkeypatch.setattr(editor, "shared_media_write_lock", nullcontext)
    monkeypatch.setattr(visual_identity, "shared_media_write_lock", nullcontext)


def test_visual_draft_publish_restore_and_media_scope(management, db_connect):  # noqa: F811
    business_id, other_id = management
    current = editor.load(business_id)
    original = current["visual"]
    changed = get_preset("urbano")
    changed["logo_url"] = f"/media/business_{other_id}/logo.png"
    with pytest.raises(editor.VisualEditorError, match="otro comercio"):
        editor.save_draft(business_id, changed, {}, ACTOR)
    changed["logo_url"] = f"/media/business_{business_id}/logo.png"
    editor.save_draft(business_id, changed, {"welcome_title": "Tu estilo empieza acá"}, ACTOR)
    assert editor.load(business_id)["visual"] == original
    assert editor.public_presentation(business_id, db_connect) == {}
    assert editor.media_referenced_by_version(business_id, changed["logo_url"])
    version = editor.publish(business_id, ACTOR)
    assert version == 1
    assert editor.load(business_id)["draft"] is None
    assert (
        editor.public_presentation(business_id, db_connect)["welcome_title"]
        == "Tu estilo empieza acá"
    )
    assert editor.media_referenced_by_version(business_id, changed["logo_url"])
    editor.restore_to_draft(business_id, 1, ACTOR)
    assert editor.load(business_id)["draft"] is not None
    assert editor.publish(business_id, ACTOR) == 2
    editor.save_draft(business_id, original, {}, ACTOR)
    editor.discard(business_id, ACTOR)
    assert editor.load(business_id)["draft"] is None
    with pytest.raises(editor.VisualEditorError):
        editor.restore_to_draft(other_id, 1, ACTOR)


def test_locked_visual_requires_explicit_override(management):  # noqa: F811
    business_id, _ = management
    current = editor.load(business_id)["visual"]
    assert visual_identity.save_locked_options(business_id, ["primary_color"])["success"]
    proposal = get_preset("elegante")
    editor.save_draft(business_id, proposal, {}, ACTOR)
    with pytest.raises(editor.VisualEditorError, match="bloqueadas"):
        editor.publish(business_id, ACTOR)
    assert editor.load(business_id)["visual"]["primary_color"] == current["primary_color"]
    assert editor.publish(business_id, ACTOR, override_locked=True) == 1
    with closing(database.get_connection()) as conn:
        row = conn.execute(
            "SELECT detail FROM audit_log WHERE business_id=? AND action='visual_published'",
            (business_id,),
        ).fetchone()
    assert "primary_color" in row["detail"]


def test_template_library_sanitization_partial_apply_and_idempotency(management):  # noqa: F811
    business_id, other_id = management
    source = templates.starter_payload("Barbería")
    template_id = templates.save_template("Barbería inicial", "Barbería", source, ACTOR)
    duplicate_id = templates.duplicate(template_id, "Barbería copia", ACTOR)
    templates.archive(duplicate_id, ACTOR)
    assert all(row["id"] != duplicate_id for row in templates.list_templates())
    with closing(database.get_connection()) as conn:
        conn.execute(
            "INSERT INTO resources(business_id,name) VALUES (?,'Sergio Responsable')",
            (business_id,),
        )
        conn.commit()
    source_visual = editor.load(business_id)["visual"]
    source_visual["primary_color"] = "#123456"
    source_visual["logo_url"] = f"/media/business_{business_id}/private-logo.png"
    assert visual_identity.save_identity(business_id, source_visual)["success"]
    from_id = templates.from_business(business_id, "Desde comercio", "Barbería", ACTOR)
    snapshot = templates.get_template(from_id)["payload"]
    assert snapshot["visual"]["logo_url"] == ""
    assert snapshot["visual"]["primary_color"] != "#123456"
    assert snapshot["texts"]["business_name"] == ""
    assert snapshot["texts"]["contact_email"] == ""
    assert "owner-a151@example.test" not in str(snapshot)
    assert "Sergio Responsable" not in str(snapshot)
    with closing(database.get_connection()) as conn:
        before = conn.execute(
            "SELECT COUNT(*) FROM services WHERE business_id=?", (business_id,)
        ).fetchone()[0]
    key = "a154-template-apply-once"
    assert templates.apply(
        business_id, template_id, ACTOR, {"services", "resources", "appearance"}, key
    )
    assert not templates.apply(
        business_id, template_id, ACTOR, {"services", "resources", "appearance"}, key
    )
    with closing(database.get_connection()) as conn:
        after = conn.execute(
            "SELECT COUNT(*) FROM services WHERE business_id=?", (business_id,)
        ).fetchone()[0]
        other = conn.execute(
            "SELECT COUNT(*) FROM services WHERE business_id=?", (other_id,)
        ).fetchone()[0]
        applications = conn.execute(
            "SELECT COUNT(*) FROM business_template_applications WHERE business_id=?",
            (business_id,),
        ).fetchone()[0]
    assert after > before
    assert other == 1
    assert applications == 1
    assert editor.load(business_id)["draft"] is not None
    assert editor.load(business_id)["visual"]["theme_preset"] != "urbano"


def test_workspace_routes_gate_csrf_and_preview(management):  # noqa: F811
    business_id, other_id = management
    client = application.app.test_client()
    path = f"/superadmin/negocios/{business_id}/visual"
    assert client.get(path).status_code == 302
    csrf = platform_login(client)
    assert client.get(path).status_code == 200
    assert client.post(path + "/borrador").status_code == 400
    assert (
        client.post(
            path + "/borrador",
            data={"csrf_token": csrf},
            headers={"Origin": "https://foreign.example"},
        ).status_code
        == 403
    )
    payload = {**get_preset("urbano"), "csrf_token": csrf, "welcome_title": "Vista de prueba"}
    assert client.post(path + "/borrador", data=payload).status_code == 302
    assert client.get(path + "/vista-previa").status_code == 200
    assert client.get(f"/superadmin/negocios/{other_id}/visual/vista-previa").status_code == 404
    assert client.post(path + "/publicar", data={"csrf_token": csrf}).status_code == 400
    assert (
        client.post(path + "/publicar", data={"csrf_token": csrf, "confirm": "on"}).status_code
        == 302
    )


def test_inactive_business_is_editable_only_under_valid_delegation(management):  # noqa: F811
    _, pending_id = management
    with closing(database.get_connection()) as conn:
        conn.execute(
            "INSERT INTO business_settings(business_id,business_name) VALUES (?,'Borrador A154')",
            (pending_id,),
        )
        conn.commit()
    client = application.app.test_client()
    csrf = platform_login(client)
    assert client.get("/b/a151-beta").status_code == 404
    started = client.post(f"/superadmin/negocios/{pending_id}/gestionar", data={"csrf_token": csrf})
    assert started.status_code == 302
    assert client.get("/b/a151-beta/admin").status_code == 200
    assert client.get("/b/a151-beta/admin/visual").status_code == 200
    assert client.get("/b/a151-beta").status_code == 404
    assert client.get("/b/a151-alfa/admin/visual").status_code == 403


def test_expired_inactive_delegation_clears_stale_context(management, monkeypatch):  # noqa: F811
    _, pending_id = management
    client = application.app.test_client()
    csrf = platform_login(client)
    assert (
        client.post(
            f"/superadmin/negocios/{pending_id}/gestionar", data={"csrf_token": csrf}
        ).status_code
        == 302
    )
    from services import platform_delegation

    monkeypatch.setattr(platform_delegation, "current", lambda *_args: None)
    assert client.get("/b/a151-beta/admin/visual").status_code == 404
    with client.session_transaction() as cookie:
        assert "delegated_token" not in cookie
    assert client.get("/superadmin").status_code == 200


def test_template_validation_and_existing_configuration_are_preserved(management):  # noqa: F811
    business_id, _ = management
    with pytest.raises(templates.TemplateError, match="Rubro"):
        templates.starter_payload("Rubro inventado")
    proposal = templates.starter_payload("Barbería")
    proposal["hours"] = [
        {"day_of_week": 0, "is_open": True, "morning_start": "09:00:30", "morning_end": "18:00"}
    ]
    with pytest.raises(templates.TemplateError, match="horario"):
        templates.validate_payload(proposal)
    proposal["hours"] = []
    proposal["texts"]["website_url"] = "javascript:alert(1)"
    with pytest.raises(editor.VisualEditorError, match="HTTPS"):
        templates.validate_payload(proposal)
    proposal["texts"] = {}
    template_id = templates.save_template("No sobrescribir", "Barbería", proposal, ACTOR)
    current = editor.load(business_id)["visual"]
    assert visual_identity.save_identity(business_id, current)["success"]
    key = "a154-preserve-existing-visual"
    assert templates.apply(business_id, template_id, ACTOR, {"appearance"}, key)
    assert editor.load(business_id)["draft"]["visual"] == current
    assert editor.load(business_id)["visual"] == current


def test_template_apply_rolls_back_after_failed_audit(management, monkeypatch, db_connect):  # noqa: F811
    business_id, _ = management
    template_id = templates.save_template(
        "Rollback", "Barbería", templates.starter_payload("Barbería"), ACTOR
    )
    with closing(db_connect()) as conn:
        original = conn.execute(
            "SELECT id,name FROM services WHERE business_id=? ORDER BY id", (business_id,)
        ).fetchall()

    def audit_failure(*_args):
        raise RuntimeError("fallo simulado antes del commit")

    monkeypatch.setattr(templates, "_audit", audit_failure)
    with pytest.raises(RuntimeError, match="fallo simulado"):
        templates.apply(
            business_id, template_id, ACTOR, {"services", "resources"}, "a154-rollback-key"
        )
    with closing(db_connect()) as conn:
        preserved = conn.execute(
            "SELECT id,name FROM services WHERE business_id=? ORDER BY id", (business_id,)
        ).fetchall()
        applied = conn.execute(
            "SELECT COUNT(*) FROM business_template_applications WHERE business_id=?",
            (business_id,),
        ).fetchone()[0]
    assert [(row["id"], row["name"]) for row in preserved] == [
        (row["id"], row["name"]) for row in original
    ]
    assert applied == 0


def test_concurrent_template_replay_creates_one_application(management, db_connect):  # noqa: F811
    business_id, _ = management
    template_id = templates.save_template(
        "Concurrencia", "Barbería", templates.starter_payload("Barbería"), ACTOR
    )
    barrier = Barrier(2)

    def apply_once():
        barrier.wait(timeout=5)
        return templates.apply(
            business_id, template_id, ACTOR, {"services"}, "a154-concurrent-request"
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _index: apply_once(), range(2)))
    assert sorted(results) == [False, True]
    with closing(db_connect()) as conn:
        applications = conn.execute(
            "SELECT COUNT(*) FROM business_template_applications WHERE business_id=?",
            (business_id,),
        ).fetchone()[0]
        suggested = conn.execute(
            "SELECT COUNT(*) FROM services WHERE business_id=? AND name='Corte'", (business_id,)
        ).fetchone()[0]
    assert applications == 1
    assert suggested == 1


def test_template_apply_requires_confirmation_and_delegated_scope(management):  # noqa: F811
    business_id, other_id = management
    template_id = templates.save_template(
        "Seguridad", "Barbería", templates.starter_payload("Barbería"), ACTOR
    )
    client = application.app.test_client()
    csrf = platform_login(client)
    path = f"/superadmin/negocios/{business_id}/plantillas/{template_id}/aplicar"
    assert client.post(path).status_code == 400
    assert client.post(path, data={"csrf_token": csrf, "components": "services"}).status_code == 400
    assert (
        client.post(
            path,
            data={
                "csrf_token": csrf,
                "confirm": "on",
                "components": "services",
                "request_key": "a154-route-valid-key",
            },
            headers={"Origin": "https://foreign.example"},
        ).status_code
        == 403
    )
    start = client.post(f"/superadmin/negocios/{business_id}/gestionar", data={"csrf_token": csrf})
    assert start.status_code == 302
    assert client.get(f"/b/a151-alfa/admin/plantillas/{template_id}").status_code == 200
    assert (
        client.get(f"/superadmin/negocios/{other_id}/plantillas/{template_id}").status_code == 403
    )
    assert client.get(f"/b/a151-beta/admin/plantillas/{template_id}").status_code == 404


def test_template_library_edit_compare_and_apply_routes(management, db_connect):  # noqa: F811
    business_id, _ = management
    client = application.app.test_client()
    csrf = platform_login(client)
    assert client.get(f"/superadmin/plantillas?business_id={business_id}").status_code == 200
    created = client.post(
        "/superadmin/plantillas/base", data={"csrf_token": csrf, "category": "Barbería"}
    )
    assert created.status_code == 302
    detail_url = created.location
    assert client.get(detail_url).status_code == 200
    template_id = int(detail_url.rstrip("/").split("/")[-1])
    form = {
        "csrf_token": csrf,
        "name": "Barbería personalizada",
        "category": "Barbería",
        "theme_preset": "moderno",
        "primary_color": "#132e50",
        "welcome_title": "Reservá tu visita",
        "welcome_description": "Atención de ejemplo",
        "cta_label": "Elegir horario",
        "services_text": "Corte de prueba | 45 | Consulta inicial",
        "resources_text": "Profesional de prueba",
        "hours_json": '[{"day_of_week":1,"is_open":true,"morning_start":"09:00","morning_end":"17:00"}]',
        "slot_duration": "30",
        "break_between_slots": "5",
    }
    assert client.post(detail_url + "/guardar", data=form).status_code == 302
    template = templates.get_template(template_id)
    assert template["payload"]["visual"]["primary_color"] == "#132E50"
    assert template["payload"]["texts"]["cta_label"] == "Elegir horario"
    assert template["payload"]["hours"][0]["day_of_week"] == 1
    comparison_url = f"/superadmin/negocios/{business_id}/plantillas/{template_id}"
    comparison = client.get(comparison_url)
    assert comparison.status_code == 200
    assert "Corte de prueba" in comparison.text or "servicios" in comparison.text
    with closing(db_connect()) as conn:
        prior = conn.execute(
            "SELECT id,name FROM services WHERE business_id=? ORDER BY id", (business_id,)
        ).fetchall()
    applied = client.post(
        comparison_url + "/aplicar",
        data={
            "csrf_token": csrf,
            "confirm": "on",
            "components": ["appearance", "texts", "services", "resources", "hours", "rules"],
            "request_key": "a154-route-apply-complete",
        },
    )
    assert applied.status_code == 302
    assert (
        client.post(
            comparison_url + "/aplicar",
            data={
                "csrf_token": csrf,
                "confirm": "on",
                "components": ["appearance", "texts", "services", "resources", "hours", "rules"],
                "request_key": "a154-route-apply-complete",
            },
        ).status_code
        == 302
    )
    with closing(db_connect()) as conn:
        after = conn.execute(
            "SELECT id,name FROM services WHERE business_id=? ORDER BY id", (business_id,)
        ).fetchall()
        application_count = conn.execute(
            "SELECT COUNT(*) FROM business_template_applications WHERE business_id=?",
            (business_id,),
        ).fetchone()[0]
    assert [(row["id"], row["name"]) for row in after[: len(prior)]] == [
        (row["id"], row["name"]) for row in prior
    ]
    assert len(after) == len(prior) + 1
    assert application_count == 1
    assert editor.load(business_id)["draft"] is not None
    duplicate = client.post(
        detail_url + "/duplicar", data={"csrf_token": csrf, "name": "Copia controlada"}
    )
    assert duplicate.status_code == 302
    assert client.post(detail_url + "/archivar", data={"csrf_token": csrf}).status_code == 302
    assert client.get(detail_url).status_code == 200
    from_business = client.post(
        f"/superadmin/negocios/{business_id}/plantilla/crear",
        data={"csrf_token": csrf, "name": "Modelo anónimo", "category": "Barbería"},
    )
    assert from_business.status_code == 302
    assert client.get(from_business.location).status_code == 200


def test_visual_route_discard_restore_and_missing_version(management):  # noqa: F811
    business_id, _ = management
    client = application.app.test_client()
    csrf = platform_login(client)
    path = f"/superadmin/negocios/{business_id}/visual"
    assert client.get(path + "/vista-previa").status_code == 404
    assert client.post(path + "/restaurar/999", data={"csrf_token": csrf}).status_code == 302
    payload = {**get_preset("urbano"), "csrf_token": csrf, "welcome_title": "Versión de prueba"}
    assert client.post(path + "/borrador", data=payload).status_code == 302
    assert client.post(path + "/descartar", data={"csrf_token": csrf}).status_code == 302
    assert editor.load(business_id)["draft"] is None
    assert client.post(path + "/borrador", data=payload).status_code == 302
    assert (
        client.post(path + "/publicar", data={"csrf_token": csrf, "confirm": "on"}).status_code
        == 302
    )
    assert client.post(path + "/restaurar/1", data={"csrf_token": csrf}).status_code == 302
    assert editor.load(business_id)["draft"] is not None


def test_invalid_template_inputs_reject_without_persistence(management, db_connect):  # noqa: F811
    business_id, _ = management
    with pytest.raises(templates.TemplateError):
        templates.validate_payload("invalid")
    base = templates.starter_payload("Barbería")
    invalid = [
        {**base, "services": "not a list"},
        {**base, "services": [{}] * 41},
        {**base, "services": [None]},
        {**base, "services": [{"name": ""}]},
        {**base, "services": [{"name": "Prueba", "duration": "bad"}]},
        {**base, "services": [{"name": "Prueba", "duration": 1}]},
        {**base, "resources": [{"name": "X" * 121}]},
        {**base, "hours": [{"day_of_week": 7, "is_open": True}]},
        {**base, "hours": [{"day_of_week": 0}, {"day_of_week": 0}]},
        {**base, "hours": [{"day_of_week": 1, "is_open": True, "morning_start": "bad"}]},
        {**base, "rules": "bad"},
        {**base, "rules": {"slot_duration": "bad"}},
        {**base, "rules": {"slot_duration": 999}},
    ]
    for candidate in invalid:
        with pytest.raises(templates.TemplateError):
            templates.validate_payload(candidate)
    duplicate_names = {**base, "resources": [{"name": "Barbero"}, {"name": "barbero"}]}
    assert len(templates.validate_payload(duplicate_names)["resources"]) == 1
    with pytest.raises(templates.TemplateError):
        templates.save_template("", "Barbería", base, ACTOR)
    templates.save_template("Nombre único", "Barbería", base, ACTOR)
    with pytest.raises(templates.TemplateError, match="Ya existe"):
        templates.save_template("Nombre único", "Barbería", base, ACTOR)
    with pytest.raises(templates.TemplateError):
        templates.get_template(999999)
    with pytest.raises(templates.TemplateError):
        templates.apply(business_id, 999999, ACTOR, [], "short")
    with closing(db_connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM business_templates").fetchone()[0] == 1


def test_visual_publication_failure_is_atomic(management, monkeypatch, db_connect):  # noqa: F811
    business_id, _ = management
    original = editor.load(business_id)["visual"]
    editor.save_draft(business_id, get_preset("urbano"), {"welcome_title": "No publicar"}, ACTOR)

    def fail_after_validation(*_args):
        raise RuntimeError("fallo simulado de identidad")

    monkeypatch.setattr(visual_identity, "persist_identity_in_transaction", fail_after_validation)
    with pytest.raises(RuntimeError, match="fallo simulado"):
        editor.publish(business_id, ACTOR)
    assert editor.load(business_id)["visual"] == original
    assert editor.load(business_id)["draft"] is not None
    with closing(db_connect()) as conn:
        versions = conn.execute(
            "SELECT COUNT(*) FROM business_visual_versions WHERE business_id=?", (business_id,)
        ).fetchone()[0]
        published = conn.execute(
            "SELECT COUNT(*) FROM business_public_presentation WHERE business_id=?", (business_id,)
        ).fetchone()[0]
    assert versions == 0
    assert published == 0


def test_visual_editor_rejects_invalid_presentation_and_empty_publication(management):  # noqa: F811
    business_id, other_id = management
    with pytest.raises(editor.VisualEditorError, match="email válido"):
        editor.validate_presentation({"contact_email": "bad address"})
    with pytest.raises(editor.VisualEditorError, match="excede"):
        editor.validate_presentation({"welcome_title": "X" * 161})
    with pytest.raises(editor.VisualEditorError, match="HTTPS"):
        editor.validate_presentation({"cta_url": "http://example.test"})
    with pytest.raises(editor.VisualEditorError, match="pendientes"):
        editor.publish(business_id, ACTOR)
    assert not editor.media_referenced_by_version(business_id, "")
    assert not editor.media_referenced_by_version(
        business_id, f"/media/business_{other_id}/logo.png"
    )


def test_template_routes_reject_invalid_content_and_missing_targets(management):  # noqa: F811
    business_id, _ = management
    client = application.app.test_client()
    csrf = platform_login(client)
    assert client.get("/superadmin/plantillas/999999").status_code == 404
    assert client.get(f"/superadmin/negocios/{business_id}/plantillas/999999").status_code == 404
    assert (
        client.post("/superadmin/plantillas/999999/archivar", data={"csrf_token": csrf}).status_code
        == 404
    )
    bad = client.post(
        "/superadmin/plantillas/base", data={"csrf_token": csrf, "category": "Rubro inventado"}
    )
    assert bad.status_code == 302
    bad = client.post(
        "/superadmin/plantillas/guardar",
        data={"csrf_token": csrf, "name": "Sin rubro", "category": "Rubro inventado"},
    )
    assert bad.status_code == 302
    bad = client.post(
        f"/superadmin/negocios/{business_id}/plantilla/crear",
        data={"csrf_token": csrf, "name": "Nombre", "category": "Rubro inventado"},
    )
    assert bad.status_code == 302
    template_id = templates.save_template(
        "Validación", "Barbería", templates.starter_payload("Barbería"), ACTOR
    )
    assert (
        client.post(
            "/superadmin/plantillas/base", data={"csrf_token": csrf, "category": "Barbería"}
        ).status_code
        == 302
    )
    repeated_starter = client.post(
        "/superadmin/plantillas/base", data={"csrf_token": csrf, "category": "Barbería"}
    )
    assert repeated_starter.status_code == 302
    assert "error=" in repeated_starter.location
    path = f"/superadmin/negocios/{business_id}/plantillas/{template_id}"
    rejected = client.post(
        path + "/aplicar",
        data={
            "csrf_token": csrf,
            "confirm": "on",
            "components": "unknown",
            "request_key": "a154-invalid-component",
        },
    )
    assert rejected.status_code == 302
    assert "error=" in rejected.location
    assert (
        client.post(
            f"/superadmin/plantillas/{template_id}/guardar",
            data={"csrf_token": csrf, "name": "Bad", "category": "Barbería", "hours_json": "{"},
        ).status_code
        == 302
    )
