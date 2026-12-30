"""Bounded local parsing for authenticated customer chat commands."""

import pytest

from services.identity.chat import (
    _is_appointment_query,
    _parse_appointment_command,
    _parse_booking_request,
)

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "Reservar Consulta de control 2031-02-05 09:00",
            ("Consulta de control", "2031-02-05", "09:00"),
        ),
        ("reservar 2031-02-05 09:00", None),
        ("reservar Consulta 2031/02/05 09:00", None),
        ("reservar Consulta 2031-02-05 9:00", None),
    ],
)
def test_booking_request_parser(message, expected):
    assert _parse_booking_request(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("cancelar mi turno #42", ("cancel", 42, None, None)),
        (
            "Por favor reprogramá el turno #42 al 2031-02-05 a las 09:40",
            ("reschedule", 42, "2031-02-05", "09:40"),
        ),
        ("reprogramar turno 42", ("reschedule", 42, None, None)),
        ("cancelar turno #no", None),
        ("mover turno 42 2031/02/05 09:40", None),
        ("necesito revisar mi agenda", None),
    ],
)
def test_appointment_command_parser(message, expected):
    assert _parse_appointment_command(message) == expected


@pytest.mark.parametrize("message", ["Mis turnos", "Mostrame mis próximos turnos", "Mi historial"])
def test_private_appointment_queries_are_recognized(message):
    assert _is_appointment_query(message.lower())
