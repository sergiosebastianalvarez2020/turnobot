"""Customer technical summaries preserve serializable private estimate details."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from routes import customer_identity
from services import domicilio_technical_visits

pytestmark = pytest.mark.no_pg


def test_technical_visit_summary_serializes_dates_and_decimal_quantities(monkeypatch):
    visit = {
        "status": "diagnosed",
        "problem_description": "Revisar equipo",
        "visit_fee_cents": 2500,
        "currency": "ARS",
        "created_at": datetime(2031, 2, 1, 9),
        "appointment_date": date(2031, 2, 5),
        "appointment_time": "09:00",
        "estimates": [
            {
                "valid_until": date(2031, 3, 1),
                "created_at": datetime(2031, 2, 5, 10),
                "responded_at": None,
                "items": [{"quantity": Decimal("1.25"), "description": "Material"}],
            }
        ],
        "execution": {
            "appointment_date": date(2031, 2, 8),
            "appointment_time": "11:00",
            "appointment_end": "12:00",
        },
    }
    monkeypatch.setattr(
        domicilio_technical_visits,
        "visit_for_customer",
        lambda _db, _business, _appointment, _customer: visit,
    )
    summary = customer_identity._technical_visit_summary(None, 1, 2, 3)
    assert summary["status"] == "diagnosed"
    assert summary["estimates"][0]["valid_until"] == "2031-03-01"
    assert summary["estimates"][0]["created_at"] == "2031-02-05T10:00:00"
    assert summary["estimates"][0]["items"][0]["quantity"] == "1.25"
    assert summary["execution"]["appointment_date"] == "2031-02-08"
    assert summary["execution"]["appointment_time"] == "11:00"
    assert summary["execution"]["appointment_end"] == "12:00"
    assert summary["problem_description"] == "Revisar equipo"


def test_technical_visit_summary_does_not_disclose_other_customer(monkeypatch):
    monkeypatch.setattr(
        domicilio_technical_visits,
        "visit_for_customer",
        lambda _db, _business, _appointment, _customer: None,
    )
    assert customer_identity._technical_visit_summary(None, 1, 2, 999) is None
