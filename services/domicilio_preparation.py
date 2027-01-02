"""Service and business scoped preparation instructions for home visits."""

from __future__ import annotations

from database.database import acquire_business_write_lock, get_connection
from services import domicilio


def settings(conn, business_id: int) -> dict:
    row = conn.execute(
        "SELECT enabled,include_in_notices FROM domicilio_preparation_settings WHERE business_id=?",
        (business_id,),
    ).fetchone()
    return dict(row) if row else {"enabled": 0, "include_in_notices": 0}


def _service_id(conn, business_id: int, service_id: int) -> bool:
    return bool(
        conn.execute(
            "SELECT 1 FROM services s JOIN domicilio_service_modes m "
            "ON m.service_id=s.id AND m.business_id=s.business_id "
            "WHERE s.id=? AND s.business_id=? AND s.active=TRUE AND m.mode IN ('domicilio','ambas')",
            (service_id, business_id),
        ).fetchone()
    )


def list_for_service(conn, business_id: int, service_id: int) -> list[dict]:
    if (
        not domicilio.feature_active(conn, business_id)
        or not settings(conn, business_id)["enabled"]
    ):
        return []
    if not _service_id(conn, business_id, service_id):
        return []
    return [
        dict(row)
        for row in conn.execute(
            "SELECT id,instruction,position FROM domicilio_preparation_items "
            "WHERE business_id=? AND service_id=? AND active=TRUE ORDER BY position,id",
            (business_id, service_id),
        ).fetchall()
    ]


def public_for_service_name(conn, business_id: int, service_name: str) -> list[str]:
    row = conn.execute(
        "SELECT id FROM services WHERE business_id=? AND name=? AND active=TRUE",
        (business_id, service_name),
    ).fetchone()
    return (
        [item["instruction"] for item in list_for_service(conn, business_id, row["id"])]
        if row
        else []
    )


def included_in_notices(conn, business_id: int, service_name: str) -> list[str]:
    pref = settings(conn, business_id)
    if not pref["enabled"] or not pref["include_in_notices"]:
        return []
    return public_for_service_name(conn, business_id, service_name)


def configure(business_id: int, actor_id: int, enabled: bool, include_in_notices: bool) -> None:
    if type(enabled) is not bool or type(include_in_notices) is not bool:
        raise ValueError("Configuración inválida")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        if enabled and not domicilio.feature_active(conn, business_id):
            raise ValueError("Se requiere Domicilio autorizado y activo")
        conn.execute(
            "INSERT INTO domicilio_preparation_settings(business_id,enabled,include_in_notices,updated_by) "
            "VALUES(?,?,?,?) ON CONFLICT(business_id) DO UPDATE SET enabled=excluded.enabled,"
            "include_in_notices=excluded.include_in_notices,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP "
            "RETURNING business_id",
            (business_id, enabled, include_in_notices, actor_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def admin_items(conn, business_id: int) -> list[dict]:
    return [
        dict(row)
        for row in conn.execute(
            "SELECT i.id,i.service_id,i.instruction,i.position,i.active,s.name AS service_name "
            "FROM domicilio_preparation_items i JOIN services s ON s.id=i.service_id AND s.business_id=i.business_id "
            "WHERE i.business_id=? ORDER BY s.name,i.position,i.id",
            (business_id,),
        ).fetchall()
    ]


def save_item(
    business_id: int, item_id: int | None, service_id: int, instruction: str, position: int
) -> None:
    text = " ".join(instruction.split()) if isinstance(instruction, str) else ""
    if not text or len(text) > 240 or type(position) is not int or not 0 <= position <= 1000:
        raise ValueError("La instrucción debe tener entre 1 y 240 caracteres y un orden válido")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        pref = settings(conn, business_id)
        if not domicilio.feature_active(conn, business_id) or not pref["enabled"]:
            raise ValueError("Activá Domicilio y las listas de preparación antes de editar")
        if not _service_id(conn, business_id, service_id):
            raise ValueError("Servicio domiciliario no disponible")
        if item_id is None:
            rows = conn.execute(
                "SELECT id FROM domicilio_preparation_items WHERE business_id=? AND service_id=? ORDER BY position,id",
                (business_id, service_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id FROM domicilio_preparation_items WHERE business_id=? AND service_id=? AND id<>? ORDER BY position,id",
                (business_id, service_id, item_id),
            ).fetchall()
        ids = [int(row[0]) for row in rows]
        if item_id is not None:
            owned = conn.execute(
                "SELECT id FROM domicilio_preparation_items WHERE id=? AND business_id=?",
                (item_id, business_id),
            ).fetchone()
            if not owned:
                raise ValueError("Instrucción no encontrada")
        target = min(position, len(ids))
        if item_id is None:
            result = conn.execute(
                "INSERT INTO domicilio_preparation_items(business_id,service_id,instruction,position) VALUES(?,?,?,?)",
                (business_id, service_id, text, -1),
            )
            item_id = int(result.lastrowid)
        else:
            conn.execute(
                "UPDATE domicilio_preparation_items SET service_id=?,instruction=?,position=-1 WHERE id=? AND business_id=?",
                (service_id, text, item_id, business_id),
            )
        ids.insert(target, item_id)
        conn.execute(
            "UPDATE domicilio_preparation_items SET position=-(id+1000000) WHERE business_id=? AND service_id=?",
            (business_id, service_id),
        )
        for index, current_id in enumerate(ids):
            conn.execute(
                "UPDATE domicilio_preparation_items SET position=? WHERE id=? AND business_id=?",
                (index, current_id, business_id),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_item(business_id: int, item_id: int) -> None:
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        conn.execute(
            "DELETE FROM domicilio_preparation_items WHERE id=? AND business_id=?",
            (item_id, business_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
