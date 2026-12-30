"""Payment instructions and requests for human commercial review."""

from __future__ import annotations

from typing import Any

from database import database as db
from services import billing

REQUEST_LABELS = {
    "renewal": "Renovación",
    "plan_change": "Cambio de plan",
    "cancellation": "Cancelación",
}


def payment_instructions() -> dict[str, str]:
    with billing._read_conn() as conn:
        rows = conn.execute(
            "SELECT method, instructions FROM billing_payment_instructions"
        ).fetchall()
        return {row["method"]: row["instructions"] for row in rows}


def save_payment_instructions(method: str, instructions: str, actor: dict[str, Any]) -> None:
    instructions = instructions.strip()
    if method not in billing.PAYMENT_METHOD_LABELS or len(instructions) > 2000:
        raise billing.BillingValidationError("Medio o instrucciones de pago inválidos.")
    with billing._write_tx(None) as conn:
        if instructions:
            conn.execute(
                """INSERT INTO billing_payment_instructions (method, instructions) VALUES (?, ?)
                   ON CONFLICT (method) DO UPDATE SET instructions = excluded.instructions
                   RETURNING method""",
                (method, instructions),
            )
        else:
            conn.execute("DELETE FROM billing_payment_instructions WHERE method = ?", (method,))
        billing._audit(
            conn, actor, "billing_payment_instructions_updated", method, business_id=None
        )


def submit_request(business_id: int, user_id: int, kind: str, details: str) -> bool:
    details = details.strip()
    if kind not in REQUEST_LABELS or len(details) > 1000:
        raise billing.BillingValidationError("Tipo de solicitud o detalle inválido.")
    with billing._write_tx(business_id) as conn:
        result = conn.execute(
            """INSERT INTO subscription_commercial_requests
                   (business_id, requested_by, request_kind, details)
               VALUES (?, ?, ?, ?)
               ON CONFLICT (business_id, request_kind) WHERE reviewed_at IS NULL DO NOTHING
               RETURNING id""",
            (business_id, user_id, kind, details),
        )
        if db.get_backend() == "postgresql":
            return result.lastrowid is not None
        return result.fetchone() is not None


def list_requests(business_id: int | None = None) -> list[dict[str, Any]]:
    with billing._read_conn() as conn:
        if business_id is None:
            rows = conn.execute(
                """SELECT r.id, r.business_id, b.name AS business_name, r.request_kind,
                          r.details, r.created_at
                   FROM subscription_commercial_requests r
                   JOIN businesses b ON b.id = r.business_id
                   WHERE r.reviewed_at IS NULL ORDER BY r.id"""
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT request_kind, created_at, reviewed_at FROM subscription_commercial_requests
                   WHERE business_id = ? ORDER BY id DESC LIMIT 50""",
                (business_id,),
            ).fetchall()
        return [dict(row) for row in rows]


def review_request(request_id: int, actor: dict[str, Any]) -> bool:
    with billing._write_tx(None) as conn:
        row = conn.execute(
            """UPDATE subscription_commercial_requests SET reviewed_at = CURRENT_TIMESTAMP
               WHERE id = ? AND reviewed_at IS NULL RETURNING business_id""",
            (request_id,),
        ).fetchone()
        if row is None:
            return False
        db._insert_platform_action(
            conn,
            actor["id"],
            actor["email"],
            row["business_id"],
            "subscription_request_reviewed",
            str(request_id),
            actor["ip"],
        )
        return True
