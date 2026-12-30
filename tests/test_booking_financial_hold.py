from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from services import appointments, billing, billing_notices
from tests.test_superadmin_management import db_connect, management  # noqa: F401

pytestmark = [pytest.mark.no_pg, pytest.mark.parametrize("db_connect", ["sqlite"], indirect=True)]
ACTOR = {"id": 1, "email": "platform@example.test", "ip": "127.0.0.1"}


def test_hold_blocks_all_booking_writes_but_preserves_existing(management):  # noqa: F811
    business, other = management
    today = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()
    day = today + timedelta(days=(7 - today.weekday()) % 7 + 7)
    date = day.isoformat()
    first = appointments.create_appointment(
        "Ana Pérez",
        "3838439222",
        "Servicio Alfa",
        date,
        "09:00",
        business,
        idempotency_key="original",
    )
    assert first["success"], first
    now = datetime.now(UTC)
    billing.create_manual_charge(
        business,
        10000,
        now - timedelta(days=30),
        "Cargo de prueba",
        ACTOR,
        idempotency_key="charge",
        at_time=now,
    )
    billing_notices.transition_hold(
        business,
        suspend=True,
        automatic=False,
        actor=ACTOR,
        reason="Revisión",
        operation_key="hold",
        now=now,
    )
    assert appointments.create_appointment(
        "Ana Pérez",
        "3838439222",
        "Servicio Alfa",
        date,
        "09:00",
        business,
        idempotency_key="original",
    )["success"]
    assert (
        appointments.create_appointment(
            "Juan Pérez", "3838439333", "Servicio Alfa", date, "11:00", business
        )["reason"]
        == "booking_unavailable"
    )
    assert (
        appointments.reschedule_appointment(
            first["appointment_id"],
            date,
            "11:00",
            "3838439222",
            business,
            first["management_token"],
            customer_name="Ana Pérez",
        )["reason"]
        == "booking_unavailable"
    )
    assert (
        appointments.reschedule_appointment_admin(first["appointment_id"], date, "11:00", business)[
            "reason"
        ]
        == "booking_unavailable"
    )
    assert appointments.cancel_appointment(
        first["appointment_id"],
        "3838439222",
        business,
        first["management_token"],
        customer_name="Ana Pérez",
    )
    billing_notices.transition_hold(
        business,
        suspend=False,
        automatic=False,
        actor=ACTOR,
        reason="Revisión",
        operation_key="release",
        now=now,
    )
    assert appointments.create_appointment(
        "Juan Pérez", "3838439333", "Servicio Alfa", date, "11:00", business
    )["success"]
