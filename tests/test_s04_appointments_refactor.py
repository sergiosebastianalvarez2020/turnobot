"""Regression coverage for the extracted admin reschedule steps."""

import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services import appointments

pytestmark = pytest.mark.no_pg


class _RowsConnection:
    def __init__(self, rows):
        self.rows = iter(rows)

    def execute(self, _sql, _params):
        row = next(self.rows)
        return SimpleNamespace(fetchone=lambda: row)


@pytest.mark.parametrize(
    ("scenario", "expected_reason"),
    [
        ("missing_origin", "not_found"),
        ("busy", "busy"),
        ("missing_appointment", "not_found"),
        ("suspended", "booking_unavailable"),
        ("invalid_resource", "invalid_resource"),
        ("valid", None),
    ],
)
def test_load_admin_reschedule_outcomes(monkeypatch, scenario, expected_reason):
    origin = {"appointment_date": "2031-02-05", "resource_id": 3, "modality": "local"}
    appointment = {"resource_id": 3, "duration": 30, "service": "Consulta", "modality": "local"}
    rows = [None] if scenario == "missing_origin" else [origin]
    if scenario not in {"missing_origin", "busy"}:
        rows.append(None if scenario == "missing_appointment" else appointment)
    connection = _RowsConnection(rows)

    def acquire(*_args):
        if scenario == "busy":
            raise sqlite3.OperationalError("synthetic lock conflict")

    monkeypatch.setattr(appointments, "_acquire_day_locks", acquire)
    monkeypatch.setattr(
        appointments.domicilio, "professional_for_resource", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(appointments, "booking_allowed", lambda *_args: scenario != "suspended")
    resource_error = {"success": False, "reason": "invalid_resource"}
    monkeypatch.setattr(
        appointments,
        "_resolve_target_resource",
        lambda *_args: (None, resource_error) if scenario == "invalid_resource" else (7, None),
    )

    loaded, resource_id, error = appointments._load_admin_reschedule_appointment(
        connection, 9, "2031-02-06", 2, 7
    )

    if expected_reason is None:
        assert loaded == appointment
        assert resource_id == 7
        assert error is None
    else:
        if scenario == "invalid_resource":
            assert loaded is appointment
        else:
            assert loaded is None
        assert error["reason"] == expected_reason


@pytest.mark.parametrize(
    ("scenario", "expected_reason"),
    [
        ("invalid_date", "past_date"),
        ("invalid_time", "closed_day"),
        ("unavailable", "invalid_time"),
        ("outside_hours", "invalid_time"),
        ("occupied", "occupied"),
        ("valid", None),
    ],
)
def test_validate_admin_reschedule_target_outcomes(monkeypatch, scenario, expected_reason):
    monkeypatch.setattr(
        appointments,
        "validate_appointment_date",
        lambda *_args, **_kwargs: {"valid": scenario != "invalid_date", "reason": "past_date"},
    )
    monkeypatch.setattr(
        appointments,
        "validate_appointment_time",
        lambda *_args, **_kwargs: (scenario != "invalid_time", "closed_day"),
    )
    monkeypatch.setattr(
        appointments,
        "get_available_slots",
        lambda *_args, **_kwargs: [] if scenario == "unavailable" else ["09:00"],
    )
    monkeypatch.setattr(
        appointments, "_fits_closing", lambda *_args, **_kwargs: scenario != "outside_hours"
    )
    monkeypatch.setattr(
        appointments, "_find_reschedule_overlap", lambda *_args: scenario == "occupied"
    )

    error, new_end = appointments._validate_admin_reschedule_target(
        Mock(),
        9,
        {"duration": 30, "service": "Consulta", "modality": "local"},
        2,
        "2031-02-06",
        "09:00",
        7,
    )

    assert new_end == "09:30"
    if expected_reason is None:
        assert error is None
    else:
        assert error["reason"] == expected_reason


@pytest.mark.parametrize("rowcount", [0, 1])
def test_save_admin_reschedule_only_queues_after_update(monkeypatch, rowcount):
    connection = Mock()
    connection.execute.side_effect = [
        SimpleNamespace(fetchone=lambda: ("2031-02-05", "09:00:00")),
        SimpleNamespace(rowcount=rowcount),
    ]
    enqueued = Mock()
    monkeypatch.setattr("services.appointment_changes.enqueue_change", enqueued)

    error = appointments._save_admin_reschedule(
        connection, 9, 2, "2031-02-06", "09:40", "10:10", 7, "Consulta", 30
    )

    if rowcount:
        assert error is None
        enqueued.assert_called_once_with(
            connection, 2, 9, "appointment_rescheduled", ("2031-02-05", "09:00")
        )
    else:
        assert error["reason"] == "not_found"
        enqueued.assert_not_called()


@pytest.mark.parametrize("failure", [sqlite3.IntegrityError("duplicate"), RuntimeError("failure")])
def test_admin_reschedule_rolls_back_and_closes_on_begin_error(monkeypatch, failure):
    connection = Mock()
    connection.execute.side_effect = failure
    monkeypatch.setattr(appointments, "get_connection", lambda: connection)

    if isinstance(failure, sqlite3.IntegrityError):
        result = appointments.reschedule_appointment_admin(9, "2031-02-06", "09:40", 2)
        assert result == {"success": False, "reason": "occupied"}
    else:
        with pytest.raises(RuntimeError, match="failure"):
            appointments.reschedule_appointment_admin(9, "2031-02-06", "09:40", 2)

    connection.rollback.assert_called_once()
    connection.close.assert_called_once()


def test_admin_reschedule_validates_identifier_before_opening_connection(monkeypatch):
    connection = Mock()
    monkeypatch.setattr(appointments, "get_connection", lambda: connection)

    with pytest.raises(ValueError, match="business_id"):
        appointments.reschedule_appointment_admin(9, "2031-02-06", "09:40")
    invalid_text = appointments.reschedule_appointment_admin(
        "not-an-id", "2031-02-06", "09:40", business_id=2
    )
    invalid_number = appointments.reschedule_appointment_admin(
        0, "2031-02-06", "09:40", business_id=2
    )

    assert invalid_text["reason"] == "invalid_appointment_id"
    assert invalid_number["reason"] == "invalid_appointment_id"
    connection.execute.assert_not_called()


def test_admin_reschedule_rolls_back_target_validation_rejection(monkeypatch):
    connection = Mock()
    monkeypatch.setattr(appointments, "get_connection", lambda: connection)
    monkeypatch.setattr(appointments, "lock_billing_business", Mock())
    monkeypatch.setattr(
        appointments,
        "_load_admin_reschedule_appointment",
        lambda *_args: ({"duration": 30, "service": "Consulta", "modality": "local"}, 7, None),
    )
    rejection = {"success": False, "reason": "invalid_time"}
    monkeypatch.setattr(
        appointments, "_validate_admin_reschedule_target", lambda *_args: (rejection, "10:10")
    )
    save = Mock()
    monkeypatch.setattr(appointments, "_save_admin_reschedule", save)

    result = appointments.reschedule_appointment_admin(9, "2031-02-06", "09:40", 2)

    assert result is rejection
    connection.rollback.assert_called_once()
    connection.commit.assert_not_called()
    connection.close.assert_called_once()
    save.assert_not_called()
