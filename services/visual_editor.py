"""Draft, publication and version history for the existing visual identity."""

from __future__ import annotations

import json
from contextlib import closing
from urllib.parse import urlsplit

from application.media_lock import shared_media_write_lock
from application.themes import MEDIA_KEYS
from database.database import acquire_business_write_lock, get_backend, get_connection
from email_validation import is_valid_email
from services import visual_identity

PRESENTATION_LIMITS = {
    "business_name": 100,
    "business_description": 500,
    "welcome_label": 100,
    "welcome_title": 160,
    "welcome_description": 500,
    "initial_message": 500,
    "contact_email": 160,
    "contact_phone": 80,
    "instagram_url": 300,
    "facebook_url": 300,
    "website_url": 300,
    "cta_label": 80,
    "cta_url": 300,
}
URL_KEYS = frozenset({"instagram_url", "facebook_url", "website_url", "cta_url"})
_LOCK_KEY = 3_000_000_001


class VisualEditorError(ValueError):
    """Safe message intended for the platform editor."""


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _parse(value):
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise VisualEditorError("La configuración guardada no es válida.")
    return parsed


def validate_presentation(raw):
    if not isinstance(raw, dict):
        raise VisualEditorError("Los textos no son válidos.")
    result = {}
    for key, maximum in PRESENTATION_LIMITS.items():
        value = str(raw.get(key, "") or "").strip()
        if len(value) > maximum:
            raise VisualEditorError(f"{key}: excede {maximum} caracteres.")
        if key == "contact_email" and value and not is_valid_email(value):
            raise VisualEditorError("contact_email: usá un email válido.")
        if key in URL_KEYS and value:
            parts = urlsplit(value)
            if parts.scheme != "https" or not parts.netloc or parts.username or parts.password:
                raise VisualEditorError(f"{key}: usá una URL HTTPS válida.")
        result[key] = value
    return result


def _validate_media_scope(business_id, visual):
    for key in MEDIA_KEYS:
        value = visual.get(key, "")
        if value.startswith("/media/business_") and not value.startswith(
            f"/media/business_{business_id}/"
        ):
            raise VisualEditorError(f"{key}: la imagen pertenece a otro comercio.")


def _audit(conn, actor, business_id, action, detail):
    conn.execute(
        """INSERT INTO audit_log(platform_user_id,actor_email,business_id,action,detail,ip_address)
           VALUES (?,?,?,?,?,'')""",
        (actor["id"], actor["email"], business_id, action, detail),
    )


def _transaction(conn, business_id):
    if get_backend() != "postgresql":
        conn.execute("BEGIN IMMEDIATE")
    acquire_business_write_lock(conn, business_id, _LOCK_KEY)


def load(business_id):
    visual, locked = visual_identity.load_identity(business_id)
    with closing(get_connection()) as conn:
        draft = conn.execute(
            "SELECT visual_config,presentation,updated_at FROM business_visual_drafts WHERE business_id=?",
            (business_id,),
        ).fetchone()
        published = conn.execute(
            "SELECT presentation FROM business_public_presentation WHERE business_id=?",
            (business_id,),
        ).fetchone()
        versions = conn.execute(
            """SELECT id,version,published_at FROM business_visual_versions
               WHERE business_id=? ORDER BY version DESC""",
            (business_id,),
        ).fetchall()
    return {
        "visual": visual,
        "locked": locked,
        "presentation": _parse(published["presentation"]) if published else {},
        "draft": {
            "visual": _parse(draft["visual_config"]),
            "presentation": _parse(draft["presentation"]),
            "updated_at": draft["updated_at"],
        }
        if draft
        else None,
        "versions": [dict(row) for row in versions],
    }


def public_presentation(business_id, connection_factory=None):
    with closing((connection_factory or get_connection)()) as conn:
        row = conn.execute(
            "SELECT presentation FROM business_public_presentation WHERE business_id=?",
            (business_id,),
        ).fetchone()
    return _parse(row["presentation"]) if row else {}


def save_draft(business_id, raw_visual, raw_presentation, actor):
    current, _ = visual_identity.load_identity(business_id)
    visual, errors = visual_identity.validate_config(raw_visual, base=current)
    if errors:
        raise VisualEditorError("; ".join(errors))
    contrast = visual_identity.check_contrast(visual)
    if contrast:
        raise VisualEditorError("; ".join(contrast))
    _validate_media_scope(business_id, visual)
    presentation = validate_presentation(raw_presentation)
    with closing(get_connection()) as conn:
        try:
            _transaction(conn, business_id)
            conn.execute(
                """INSERT INTO business_visual_drafts(business_id,visual_config,presentation,updated_by)
                   VALUES (?,?,?,?) ON CONFLICT(business_id) DO UPDATE SET
                   visual_config=excluded.visual_config,presentation=excluded.presentation,
                   updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP
                   RETURNING business_id""",
                (business_id, _json(visual), _json(presentation), actor["id"]),
            )
            _audit(conn, actor, business_id, "visual_draft_saved", "Borrador visual guardado")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return visual


def discard(business_id, actor):
    with closing(get_connection()) as conn:
        try:
            _transaction(conn, business_id)
            conn.execute("DELETE FROM business_visual_drafts WHERE business_id=?", (business_id,))
            _audit(conn, actor, business_id, "visual_draft_discarded", "Borrador visual descartado")
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def publish(business_id, actor, *, override_locked=False):
    with shared_media_write_lock(), closing(get_connection()) as conn:
        try:
            _transaction(conn, business_id)
            draft = conn.execute(
                "SELECT visual_config,presentation FROM business_visual_drafts WHERE business_id=?",
                (business_id,),
            ).fetchone()
            if draft is None:
                raise VisualEditorError("No hay cambios pendientes para publicar.")
            current, locked = visual_identity.load_identity(business_id)
            visual, errors = visual_identity.validate_config(
                _parse(draft["visual_config"]), base=current
            )
            if errors or visual_identity.check_contrast(visual):
                raise VisualEditorError("El borrador visual no supera la validación.")
            _validate_media_scope(business_id, visual)
            changed_locked = [key for key in locked if current.get(key) != visual.get(key)]
            if changed_locked and not override_locked:
                raise VisualEditorError(
                    "Hay opciones bloqueadas. Confirmá el override para publicarlas."
                )
            presentation = validate_presentation(_parse(draft["presentation"]))
            visual_identity.persist_identity_in_transaction(conn, business_id, visual, locked)
            conn.execute(
                """INSERT INTO business_public_presentation(business_id,presentation)
                   VALUES (?,?) ON CONFLICT(business_id) DO UPDATE SET presentation=excluded.presentation
                   RETURNING business_id""",
                (business_id, _json(presentation)),
            )
            last = conn.execute(
                "SELECT COALESCE(MAX(version),0) FROM business_visual_versions WHERE business_id=?",
                (business_id,),
            ).fetchone()[0]
            version = int(last) + 1
            conn.execute(
                """INSERT INTO business_visual_versions
                   (business_id,version,visual_config,presentation,published_by) VALUES (?,?,?,?,?)""",
                (business_id, version, _json(visual), _json(presentation), actor["id"]),
            )
            conn.execute("DELETE FROM business_visual_drafts WHERE business_id=?", (business_id,))
            detail = f"Versión {version}" + (
                f"; override: {', '.join(changed_locked)}" if changed_locked else ""
            )
            _audit(conn, actor, business_id, "visual_published", detail)
            conn.commit()
            return version
        except Exception:
            conn.rollback()
            raise


def restore_to_draft(business_id, version, actor):
    with closing(get_connection()) as conn:
        row = conn.execute(
            """SELECT visual_config,presentation FROM business_visual_versions
               WHERE business_id=? AND version=?""",
            (business_id, version),
        ).fetchone()
    if row is None:
        raise VisualEditorError("La versión no existe en este comercio.")
    return save_draft(business_id, _parse(row["visual_config"]), _parse(row["presentation"]), actor)


def media_referenced_by_version(business_id, url, connection_factory=None):
    if not url or not url.startswith(f"/media/business_{business_id}/"):
        return False
    with closing((connection_factory or get_connection)()) as conn:
        versions = conn.execute(
            "SELECT visual_config FROM business_visual_versions WHERE business_id=?", (business_id,)
        ).fetchall()
        draft = conn.execute(
            "SELECT visual_config FROM business_visual_drafts WHERE business_id=?", (business_id,)
        ).fetchone()
    return any(
        url == _parse(row["visual_config"]).get(key)
        for row in [*versions, *([draft] if draft else [])]
        for key in MEDIA_KEYS
    )
