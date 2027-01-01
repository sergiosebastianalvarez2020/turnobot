"""Confirmación previa del cliente para visitas domiciliarias."""

from __future__ import annotations

from datetime import UTC, datetime

from database.database import acquire_business_write_lock, get_connection
from services.domicilio import globally_enabled
from services.domicilio_visits import NOTICE_LIFETIME, _expires_at


def _active_appointment(conn, business_id: int, appointment_id: int, customer_id: int):
    if not globally_enabled():
        return None
    row = conn.execute(
        "SELECT a.id,a.business_id,a.customer_id,a.appointment_date,a.appointment_time "
        "FROM appointments a JOIN domicilio_appointment_details d "
        "ON d.appointment_id=a.id AND d.business_id=a.business_id "
        "JOIN domicilio_settings s ON s.business_id=a.business_id "
        "WHERE a.id=? AND a.business_id=? AND a.customer_id=? "
        "AND a.status='confirmed' AND a.modality='domicilio' "
        "AND s.authorized=1 AND s.module_active=1",
        (appointment_id, business_id, customer_id),
    ).fetchone()
    if row is None or datetime.now(UTC) >= _expires_at(conn, business_id, row) - NOTICE_LIFETIME:
        return None
    return row


def get_confirmation(conn, business_id: int, appointment_id: int, customer_id: int):
    """Return only a matching active customer's confirmation record."""
    appt = _active_appointment(conn, business_id, appointment_id, customer_id)
    if appt is None:
        return None
    row = conn.execute(
        "SELECT appointment_id,business_id,customer_id,appointment_date,appointment_time,"
        "status,requested_at,responded_at FROM domicilio_visit_confirmations "
        "WHERE appointment_id=? AND business_id=? AND customer_id=?",
        (appointment_id, business_id, customer_id),
    ).fetchone()
    if row is None or (
        str(row["appointment_date"])[:10] != str(appt["appointment_date"])[:10]
        or str(row["appointment_time"])[:5] != str(appt["appointment_time"])[:5]
    ):
        return None
    return dict(row)


def request_confirmation(business_id: int, appointment_id: int, customer_id: int):
    """Create an idempotent pending request; unanswered requests do not alter bookings."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, appointment_id)
        appt = _active_appointment(conn, business_id, appointment_id, customer_id)
        if appt is None:
            raise ValueError("Visita inexistente o no autorizada")
        conn.execute(
            "INSERT INTO domicilio_visit_confirmations(appointment_id,business_id,customer_id,"
            "appointment_date,appointment_time,status) VALUES(?,?,?,?,?,'pending') "
            "ON CONFLICT(appointment_id) DO NOTHING RETURNING appointment_id",
            (
                appointment_id,
                business_id,
                customer_id,
                str(appt["appointment_date"])[:10],
                str(appt["appointment_time"])[:5],
            ),
        )
        row = conn.execute(
            "SELECT appointment_id,business_id,customer_id,appointment_date,appointment_time,"
            "status,requested_at,responded_at FROM domicilio_visit_confirmations "
            "WHERE appointment_id=? AND business_id=? AND customer_id=?",
            (appointment_id, business_id, customer_id),
        ).fetchone()
        if row is None:
            raise ValueError("La solicitud pertenece a otro cliente o comercio")
        conn.commit()
        return dict(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def confirm_attendance(business_id: int, appointment_id: int, customer_id: int):
    """Idempotently record attendance confirmation for the current booking slot."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        acquire_business_write_lock(conn, business_id, appointment_id)
        appt = _active_appointment(conn, business_id, appointment_id, customer_id)
        if appt is None:
            raise ValueError("Visita inexistente o no autorizada")
        requested = conn.execute(
            "SELECT status,appointment_date,appointment_time FROM domicilio_visit_confirmations "
            "WHERE appointment_id=? AND business_id=? AND customer_id=?",
            (appointment_id, business_id, customer_id),
        ).fetchone()
        if requested is None:
            raise ValueError("No existe una solicitud pendiente")
        if (
            str(requested["appointment_date"])[:10] != str(appt["appointment_date"])[:10]
            or str(requested["appointment_time"])[:5] != str(appt["appointment_time"])[:5]
        ):
            conn.execute(
                "DELETE FROM domicilio_visit_confirmations WHERE appointment_id=?",
                (appointment_id,),
            )
            conn.commit()
            raise ValueError("La reserva cambió; solicitá una nueva confirmación")
        if requested["status"] != "confirmed":
            conn.execute(
                "UPDATE domicilio_visit_confirmations SET status='confirmed',responded_at=? "
                "WHERE appointment_id=? AND business_id=? AND customer_id=?",
                (datetime.now(UTC).isoformat(), appointment_id, business_id, customer_id),
            )
        row = conn.execute(
            "SELECT appointment_id,business_id,customer_id,appointment_date,appointment_time,"
            "status,requested_at,responded_at FROM domicilio_visit_confirmations "
            "WHERE appointment_id=? AND business_id=? AND customer_id=?",
            (appointment_id, business_id, customer_id),
        ).fetchone()
        conn.commit()
        return dict(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def confirm_for_principal(conn, business_id: int, appointment_id: int, principal):
    """Confirm using an authenticated server principal, never request JSON identity."""
    customer_id = getattr(principal, "customer_id", None)
    if type(customer_id) is not int or customer_id <= 0:
        raise ValueError("Identidad de cliente no verificada")
    # This entry point is intended for a route that already resolved the
    # principal with services.identity.authorization.customer(db, business_id).
    conn.execute("BEGIN IMMEDIATE")
    try:
        acquire_business_write_lock(conn, business_id, appointment_id)
        appt = _active_appointment(conn, business_id, appointment_id, customer_id)
        if appt is None:
            raise ValueError("Visita inexistente o no autorizada")
        cur = conn.execute(
            "UPDATE domicilio_visit_confirmations SET status='confirmed',responded_at=? "
            "WHERE appointment_id=? AND business_id=? AND customer_id=? AND status='pending' "
            "AND appointment_date=? AND appointment_time=?",
            (
                datetime.now(UTC).isoformat(),
                appointment_id,
                business_id,
                customer_id,
                str(appt["appointment_date"])[:10],
                str(appt["appointment_time"])[:5],
            ),
        )
        if cur.rowcount == 0:
            current = get_confirmation(conn, business_id, appointment_id, customer_id)
            if current is None or current["status"] != "confirmed":
                raise ValueError("No existe una solicitud pendiente para esta reserva")
        result = get_confirmation(conn, business_id, appointment_id, customer_id)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise


def invalidate_confirmation(conn, business_id: int, appointment_id: int) -> bool:
    """Delete a stale response within the caller's reschedule/cancel transaction."""
    cursor = conn.execute(
        "DELETE FROM domicilio_visit_confirmations WHERE business_id=? AND appointment_id=?",
        (business_id, appointment_id),
    )
    return cursor.rowcount > 0
