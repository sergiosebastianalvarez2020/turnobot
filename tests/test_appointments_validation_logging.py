"""Regresión de Log Injection en validate_appointment_date."""

import logging

import pytest

from services.appointments import validate_appointment_date

pytestmark = pytest.mark.no_pg

MALICIOUS_DATE = "2025-01-01\r\nFAKE-LOG-ENTRY: admin autenticado\n2025-01-01"


def test_invalid_date_with_crlf_is_not_logged(caplog):
    """Una fecha con CR/LF no debe inyectar líneas falsas en el log."""
    with caplog.at_level(logging.ERROR, logger="services.appointments"):
        result = validate_appointment_date(MALICIOUS_DATE, 1)

    assert result == {"valid": False, "reason": "invalid_date"}
    assert "FAKE-LOG-ENTRY" not in caplog.text
    assert MALICIOUS_DATE not in caplog.text
    assert "2025-01-01" not in caplog.text
    assert "\r" not in caplog.records[0].getMessage()
    assert "\n" not in caplog.records[0].getMessage()
