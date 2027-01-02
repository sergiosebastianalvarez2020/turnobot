"""Private diagnostic visits and immutable, versioned technical estimates."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from database.database import acquire_business_write_lock, get_connection
from services import domicilio


def settings(conn, business_id: int, service_id: int) -> dict:
    row = conn.execute(
        "SELECT enabled,visit_fee_cents,duration_minutes,currency "
        "FROM domicilio_technical_visit_settings WHERE business_id=? AND service_id=?",
        (business_id, service_id),
    ).fetchone()
    return (
        dict(row)
        if row
        else {"enabled": 0, "visit_fee_cents": 0, "duration_minutes": 60, "currency": "ARS"}
    )


def configure_service(
    business_id: int,
    service_id: int,
    actor_id: int,
    enabled: bool,
    visit_fee_cents: int,
    duration_minutes: int,
    currency: str = "ARS",
) -> None:
    if (
        type(enabled) is not bool
        or type(visit_fee_cents) is not int
        or visit_fee_cents < 0
        or type(duration_minutes) is not int
        or not 15 <= duration_minutes <= 480
        or not isinstance(currency, str)
        or len(currency) != 3
        or not currency.isalpha()
    ):
        raise ValueError("Configuración de visita técnica inválida")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        service = conn.execute(
            "SELECT id FROM services WHERE id=? AND business_id=? AND active=TRUE",
            (service_id, business_id),
        ).fetchone()
        if (
            not service
            or not domicilio.feature_active(conn, business_id)
            or not domicilio.mode_permitted(conn, business_id, service_id, "domicilio")
        ):
            raise ValueError("Servicio domiciliario no disponible")
        conn.execute(
            "INSERT INTO domicilio_technical_visit_settings "
            "(business_id,service_id,enabled,visit_fee_cents,duration_minutes,currency,updated_by) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(business_id,service_id) DO UPDATE SET "
            "enabled=excluded.enabled,visit_fee_cents=excluded.visit_fee_cents,"
            "duration_minutes=excluded.duration_minutes,currency=excluded.currency,"
            "updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP RETURNING service_id",
            (
                business_id,
                service_id,
                enabled,
                visit_fee_cents,
                duration_minutes,
                currency.upper(),
                actor_id,
            ),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def public_config(conn, business_id: int) -> dict[int, dict]:
    rows = conn.execute(
        "SELECT service_id,enabled,visit_fee_cents,duration_minutes,currency "
        "FROM domicilio_technical_visit_settings WHERE business_id=? AND enabled=TRUE",
        (business_id,),
    ).fetchall()
    return {int(row["service_id"]): dict(row) for row in rows}


def admin_service_settings(conn, business_id: int) -> list[dict]:
    return [
        {
            **dict(row),
            "enabled": bool(row["enabled"]),
            "visit_fee_cents": int(row["visit_fee_cents"] or 0),
            "duration_minutes": int(row["duration_minutes"] or 60),
            "currency": row["currency"] or "ARS",
        }
        for row in conn.execute(
            "SELECT s.id,s.name,s.active,COALESCE(t.enabled,FALSE) AS enabled,"
            "COALESCE(t.visit_fee_cents,0) AS visit_fee_cents,"
            "COALESCE(t.duration_minutes,60) AS duration_minutes,COALESCE(t.currency,'ARS') AS currency "
            "FROM services s LEFT JOIN domicilio_technical_visit_settings t "
            "ON t.business_id=s.business_id AND t.service_id=s.id "
            "JOIN domicilio_service_modes m ON m.business_id=s.business_id AND m.service_id=s.id "
            "WHERE s.business_id=? AND s.active=TRUE AND m.mode IN ('domicilio','ambas') "
            "ORDER BY s.name",
            (business_id,),
        ).fetchall()
    ]


def configuration_for_booking(conn, business_id: int, service_name: str) -> dict | None:
    row = conn.execute(
        "SELECT s.id AS service_id,s.name,t.visit_fee_cents,t.duration_minutes,t.currency "
        "FROM domicilio_technical_visit_settings t JOIN services s "
        "ON s.id=t.service_id AND s.business_id=t.business_id "
        "JOIN domicilio_service_modes m ON m.business_id=s.business_id AND m.service_id=s.id "
        "WHERE t.business_id=? AND s.name=? AND s.active=TRUE AND t.enabled=TRUE "
        "AND m.mode IN ('domicilio','ambas')",
        (business_id, service_name),
    ).fetchone()
    if not row or not domicilio.feature_active(conn, business_id):
        return None
    return dict(row)


def record_diagnostic_visit(
    conn,
    business_id: int,
    appointment_id: int,
    customer_id: int,
    service_id: int,
    description: str,
    fee_cents: int,
    currency: str,
) -> int:
    cleaned = " ".join(description.split()) if isinstance(description, str) else ""
    if not 10 <= len(cleaned) <= 3000:
        raise ValueError("Describí el problema con entre 10 y 3000 caracteres")
    cursor = conn.execute(
        "INSERT INTO domicilio_technical_visits "
        "(business_id,diagnostic_appointment_id,customer_id,service_id,problem_description,visit_fee_cents,currency) "
        "VALUES(?,?,?,?,?,?,?) RETURNING id",
        (business_id, appointment_id, customer_id, service_id, cleaned, fee_cents, currency),
    )
    row = cursor.fetchone()
    return int(row["id"] if row is not None else cursor.lastrowid)


def _money_cents(value, field: str) -> int:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Importe inválido: {field}") from exc
    if not amount.is_finite() or amount < 0 or amount > Decimal("999999999.99"):
        raise ValueError(f"Importe inválido: {field}")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def create_estimate(
    business_id: int,
    appointment_id: int,
    actor_id: int,
    work_description: str,
    items: list[dict],
    valid_until: str,
    execution_duration_minutes: int,
    observations: str = "",
) -> dict:
    if not isinstance(work_description, str) or not 1 <= len(work_description.strip()) <= 3000:
        raise ValueError("Descripción de trabajo inválida")
    if not isinstance(observations, str) or len(observations) > 2000:
        raise ValueError("Observaciones inválidas")
    if type(execution_duration_minutes) is not int or not 15 <= execution_duration_minutes <= 480:
        raise ValueError("La duración de ejecución debe estar entre 15 y 480 minutos")
    if not isinstance(items, list) or not 1 <= len(items) <= 50:
        raise ValueError("El presupuesto debe tener entre 1 y 50 conceptos")
    try:
        expiry = datetime.fromisoformat(valid_until.replace("Z", "+00:00"))
    except (ValueError, AttributeError) as exc:
        raise ValueError("Vigencia inválida") from exc
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    if not datetime.now(UTC) < expiry <= datetime.now(UTC) + timedelta(days=365):
        raise ValueError("La vigencia debe estar entre ahora y un año")

    normalized = []
    labor_cents = 0
    materials_cents = 0
    for position, item in enumerate(items):
        if not isinstance(item, dict) or item.get("type") not in {"labor", "material"}:
            raise ValueError("Concepto de presupuesto inválido")
        description = " ".join(str(item.get("description", "")).split())
        if not 1 <= len(description) <= 240:
            raise ValueError("La descripción de cada concepto debe tener entre 1 y 240 caracteres")
        try:
            quantity = Decimal(str(item.get("quantity", "")))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("Cantidad inválida") from exc
        if not quantity.is_finite() or not Decimal("0") < quantity <= Decimal("10000"):
            raise ValueError("Cantidad inválida")
        if quantity != quantity.quantize(Decimal("0.01")):
            raise ValueError("La cantidad admite hasta dos decimales")
        unit_cents = _money_cents(item.get("unit_amount"), "unit_amount")
        total_cents = int((quantity * unit_cents).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        if item["type"] == "labor":
            labor_cents += total_cents
        else:
            materials_cents += total_cents
        normalized.append(
            (position, item["type"], description, str(quantity), unit_cents, total_cents)
        )

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        visit = conn.execute(
            "SELECT v.id,v.customer_id,v.currency,v.status AS visit_status,a.status,a.modality "
            "FROM domicilio_technical_visits v JOIN appointments a "
            "ON a.id=v.diagnostic_appointment_id AND a.business_id=v.business_id "
            "WHERE v.business_id=? AND v.diagnostic_appointment_id=?",
            (business_id, appointment_id),
        ).fetchone()
        if (
            not visit
            or visit["status"] != "confirmed"
            or visit["modality"] != "domicilio"
            or visit["visit_status"] in {"execution_scheduled", "cancelled"}
        ):
            raise ValueError("Visita técnica no disponible")
        latest = conn.execute(
            "SELECT version FROM domicilio_technical_estimates WHERE business_id=? AND visit_id=? "
            "ORDER BY version DESC LIMIT 1",
            (business_id, visit["id"]),
        ).fetchone()
        version = int(latest["version"]) + 1 if latest else 1
        conn.execute(
            "UPDATE domicilio_technical_estimates SET status='superseded' "
            "WHERE business_id=? AND visit_id=? AND status IN ('pending','clarification')",
            (business_id, visit["id"]),
        )
        total = labor_cents + materials_cents
        estimate_cursor = conn.execute(
            "INSERT INTO domicilio_technical_estimates "
            "(business_id,visit_id,version,work_description,labor_cents,materials_cents,total_cents,execution_duration_minutes,currency,valid_until,observations,created_by) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id",
            (
                business_id,
                visit["id"],
                version,
                work_description.strip(),
                labor_cents,
                materials_cents,
                total,
                execution_duration_minutes,
                visit["currency"],
                expiry.astimezone(UTC).isoformat(),
                observations.strip(),
                actor_id,
            ),
        )
        estimate = estimate_cursor.fetchone()
        estimate_id = int(estimate["id"] if estimate is not None else estimate_cursor.lastrowid)
        for normalized_item in normalized:
            conn.execute(
                "INSERT INTO domicilio_technical_estimate_items "
                "(business_id,estimate_id,position,item_type,description,quantity,unit_cents,total_cents) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (business_id, estimate_id, *normalized_item),
            )
        conn.execute(
            "UPDATE domicilio_technical_visits SET status='estimate_pending' "
            "WHERE id=? AND business_id=?",
            (visit["id"], business_id),
        )
        conn.commit()
        return {
            "id": estimate_id,
            "visit_id": int(visit["id"]),
            "version": version,
            "labor_cents": labor_cents,
            "materials_cents": materials_cents,
            "total_cents": total,
            "currency": visit["currency"],
            "status": "pending",
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def visit_for_customer(
    conn, business_id: int, appointment_id: int, customer_id: int
) -> dict | None:
    row = conn.execute(
        "SELECT v.*,a.appointment_date,a.appointment_time,a.status AS appointment_status,a.service "
        "FROM domicilio_technical_visits v JOIN appointments a "
        "ON a.id=v.diagnostic_appointment_id AND a.business_id=v.business_id "
        "WHERE v.business_id=? AND v.diagnostic_appointment_id=? AND v.customer_id=?",
        (business_id, appointment_id, customer_id),
    ).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["estimates"] = _estimate_versions(conn, business_id, int(row["id"]))
    result["execution"] = conn.execute(
        "SELECT e.appointment_id,a.appointment_date,a.appointment_time,a.appointment_end,a.status "
        "FROM domicilio_technical_executions e JOIN appointments a "
        "ON a.id=e.appointment_id AND a.business_id=e.business_id "
        "WHERE e.business_id=? AND e.visit_id=?",
        (business_id, row["id"]),
    ).fetchone()
    return result


def visit_for_admin(conn, business_id: int, appointment_id: int) -> dict | None:
    row = conn.execute(
        "SELECT v.*,a.appointment_date,a.appointment_time,a.status AS appointment_status,a.service "
        "FROM domicilio_technical_visits v JOIN appointments a "
        "ON a.id=v.diagnostic_appointment_id AND a.business_id=v.business_id "
        "WHERE v.business_id=? AND v.diagnostic_appointment_id=?",
        (business_id, appointment_id),
    ).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["estimates"] = _estimate_versions(conn, business_id, int(row["id"]))
    return result


def execution_for_booking(
    conn, business_id: int, estimate_id: int, customer_id: int, idempotency_key: str | None = None
) -> dict | None:
    row = conn.execute(
        "SELECT e.id AS estimate_id,e.visit_id,e.total_cents,e.currency,e.execution_duration_minutes,"
        "e.status,e.valid_until,v.customer_id,v.diagnostic_appointment_id,v.service_id,"
        "a.service,a.status AS appointment_status "
        "FROM domicilio_technical_estimates e JOIN domicilio_technical_visits v "
        "ON v.id=e.visit_id AND v.business_id=e.business_id JOIN appointments a "
        "ON a.id=v.diagnostic_appointment_id AND a.business_id=v.business_id "
        "WHERE e.id=? AND e.business_id=? AND v.customer_id=?",
        (estimate_id, business_id, customer_id),
    ).fetchone()
    if not row or row["status"] != "accepted" or row["appointment_status"] != "confirmed":
        return None
    execution = conn.execute(
        "SELECT appointment_id,idempotency_key FROM domicilio_technical_executions "
        "WHERE business_id=? AND estimate_id=?",
        (business_id, estimate_id),
    ).fetchone()
    if execution:
        if idempotency_key and idempotency_key == execution["idempotency_key"]:
            result = dict(row)
            result["existing_appointment_id"] = int(execution["appointment_id"])
            return result
        return None
    latest = conn.execute(
        "SELECT id FROM domicilio_technical_estimates WHERE business_id=? AND visit_id=? "
        "ORDER BY version DESC LIMIT 1",
        (business_id, row["visit_id"]),
    ).fetchone()
    if not latest or int(latest["id"]) != estimate_id:
        return None
    expiry = row["valid_until"]
    expiry_dt = (
        expiry
        if isinstance(expiry, datetime)
        else datetime.fromisoformat(str(expiry).replace("Z", "+00:00"))
    )
    if expiry_dt.tzinfo is None:
        expiry_dt = expiry_dt.replace(tzinfo=UTC)
    if expiry_dt <= datetime.now(UTC):
        return None
    return dict(row)


def record_execution(
    conn, business_id: int, summary: dict, appointment_id: int, idempotency_key: str
) -> None:
    conn.execute(
        "INSERT INTO domicilio_technical_executions "
        "(business_id,visit_id,estimate_id,appointment_id,idempotency_key,accepted_total_cents) "
        "VALUES(?,?,?,?,?,?)",
        (
            business_id,
            summary["visit_id"],
            summary["estimate_id"],
            appointment_id,
            idempotency_key,
            summary["total_cents"],
        ),
    )
    conn.execute(
        "UPDATE domicilio_technical_visits SET status='execution_scheduled' "
        "WHERE id=? AND business_id=?",
        (summary["visit_id"], business_id),
    )


def _estimate_versions(conn, business_id: int, visit_id: int) -> list[dict]:
    versions = conn.execute(
        "SELECT * FROM domicilio_technical_estimates WHERE business_id=? AND visit_id=? "
        "ORDER BY version DESC",
        (business_id, visit_id),
    ).fetchall()
    result = []
    for version in versions:
        item = dict(version)
        item["items"] = [
            dict(row)
            for row in conn.execute(
                "SELECT position,item_type,description,quantity,unit_cents,total_cents "
                "FROM domicilio_technical_estimate_items WHERE business_id=? AND estimate_id=? "
                "ORDER BY position",
                (business_id, version["id"]),
            ).fetchall()
        ]
        result.append(item)
    return result


def respond_to_estimate(
    business_id: int,
    appointment_id: int,
    customer_id: int,
    estimate_id: int,
    action: str,
    clarification: str = "",
) -> dict:
    if action not in {"accept", "reject", "clarify"}:
        raise ValueError("Respuesta inválida")
    text = " ".join(clarification.split()) if isinstance(clarification, str) else ""
    if action == "clarify" and not 5 <= len(text) <= 1000:
        raise ValueError("La aclaración debe tener entre 5 y 1000 caracteres")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, 0)
        row = conn.execute(
            "SELECT e.*,v.customer_id,v.status AS visit_status,a.status AS appointment_status "
            "FROM domicilio_technical_estimates e JOIN domicilio_technical_visits v "
            "ON v.id=e.visit_id AND v.business_id=e.business_id "
            "JOIN appointments a ON a.id=v.diagnostic_appointment_id AND a.business_id=v.business_id "
            "WHERE e.id=? AND e.business_id=? AND v.diagnostic_appointment_id=? AND v.customer_id=?",
            (estimate_id, business_id, appointment_id, customer_id),
        ).fetchone()
        if not row or row["appointment_status"] != "confirmed":
            raise ValueError("Presupuesto no disponible")
        latest = conn.execute(
            "SELECT id FROM domicilio_technical_estimates WHERE business_id=? AND visit_id=? "
            "ORDER BY version DESC LIMIT 1",
            (business_id, row["visit_id"]),
        ).fetchone()
        if not latest or int(latest["id"]) != estimate_id:
            raise ValueError("Solo se puede responder a la última versión")
        target_status = {"accept": "accepted", "reject": "rejected", "clarify": "clarification"}[
            action
        ]
        if row["status"] == target_status and action in {"accept", "reject"}:
            conn.rollback()
            return {
                "estimate_id": estimate_id,
                "status": target_status,
                "total_cents": int(row["total_cents"]),
                "idempotent_replay": True,
            }
        if row["status"] not in {"pending", "clarification"}:
            raise ValueError("El presupuesto ya no admite respuestas")
        expiry = row["valid_until"]
        expiry_dt = (
            expiry
            if isinstance(expiry, datetime)
            else datetime.fromisoformat(str(expiry).replace("Z", "+00:00"))
        )
        if expiry_dt.tzinfo is None:
            expiry_dt = expiry_dt.replace(tzinfo=UTC)
        if expiry_dt <= datetime.now(UTC):
            conn.execute(
                "UPDATE domicilio_technical_estimates SET status='expired' WHERE id=? AND business_id=?",
                (estimate_id, business_id),
            )
            conn.commit()
            raise ValueError("El presupuesto venció")
        status = target_status
        conn.execute(
            "UPDATE domicilio_technical_estimates SET status=?,clarification=?,responded_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND business_id=? AND status IN ('pending','clarification')",
            (status, text if action == "clarify" else "", estimate_id, business_id),
        )
        if action == "accept":
            conn.execute(
                "UPDATE domicilio_technical_visits SET status='estimate_accepted' WHERE id=? AND business_id=?",
                (row["visit_id"], business_id),
            )
        elif action == "reject":
            conn.execute(
                "UPDATE domicilio_technical_visits SET status='estimate_rejected' WHERE id=? AND business_id=?",
                (row["visit_id"], business_id),
            )
        conn.commit()
        return {
            "estimate_id": estimate_id,
            "status": status,
            "total_cents": int(row["total_cents"]),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
