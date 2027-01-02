"""The assistant delegates home bookings and keeps location text local."""

import pytest

from services import ai
from tests.test_domicilio import _configure_agenda


@pytest.mark.no_pg
def test_home_tool_uses_secure_wizard_and_scoped_quote(sqlite_temp_db, monkeypatch):
    from database.database import get_connection

    service, _, _ = _configure_agenda(monkeypatch)
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) VALUES(1,?,?,?)",
            ("Catamarca", "Centro", 700),
        )
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(ai, "create_appointment", lambda **_: pytest.fail("Unexpected mutation"))
    args = {"servicio": service["name"]}
    assert "Preferís" in ai.execute_tool("reservar_turno", args, 1)["message"]
    result = ai.execute_tool("reservar_turno", {**args, "modalidad": "domicilio"}, 1)
    assert result["reason"] == "secure_wizard"
    assert "modalidad=domicilio" in result["message"]
    quote = ai.execute_tool(
        "consultar_cotizacion_domicilio", {**args, "localidad": "Catamarca", "zona": "Centro"}, 1
    )
    assert "Traslado ARS 7.00" in quote["message"]


@pytest.mark.parametrize(
    "message", ["Calle Falsa 123", "Mi dirección es Mitre 450", "-28.12345,-65.12345"]
)
def test_address_never_reaches_provider_or_history(monkeypatch, message):
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")

    def unexpected(*args, **kwargs):
        pytest.fail("Private location left the chat boundary")

    monkeypatch.setattr(ai, "_persist_user_message", unexpected)
    monkeypatch.setattr(ai, "_generate_with_router", unexpected)
    text, _, _ = ai.ask_ai(message, business_id=1)
    assert "formulario seguro" in text
