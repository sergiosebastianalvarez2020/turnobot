"""Control financiero compartido por las escrituras de reservas."""

from typing import Any

from database import database as db
from services.subscriptions import _SUBSCRIPTION_LOCK_BASE


def lock_business(connection: Any, business_id: int) -> None:
    """Serializa reservas y decisiones financieras en el mismo comercio."""
    if db.get_backend() == "postgresql":
        connection.execute(
            "SELECT pg_advisory_xact_lock(?::bigint)", (_SUBSCRIPTION_LOCK_BASE + int(business_id),)
        )


def booking_allowed(connection: Any, business_id: int) -> bool:
    row = connection.execute(
        "SELECT active FROM billing_financial_holds WHERE business_id = ?", (business_id,)
    ).fetchone()
    if row and row["active"]:
        return False
    subscription = connection.execute(
        "SELECT operational_status FROM business_subscriptions WHERE business_id = ? "
        "AND commercial_status != 'canceled' ORDER BY id DESC LIMIT 1",
        (business_id,),
    ).fetchone()
    return not subscription or subscription["operational_status"] != "suspended"
