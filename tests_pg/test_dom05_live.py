"""Exercise the assistant's scoped quote on disposable PostgreSQL."""

import psycopg
import pytest

from services import ai
from tests_pg.test_domicilio_live import _configure_pg_agenda

pytestmark = pytest.mark.pg_live


def test_dom05_quote_on_postgresql(pg_pool, pg_seed, monkeypatch):
    business_id, _, _, _ = _configure_pg_agenda(pg_seed, pg_pool, monkeypatch)
    with psycopg.connect(pg_seed["url"]) as conn:
        conn.execute(
            "INSERT INTO domicilio_zones(business_id,locality,name,fee_cents) VALUES(%s,%s,%s,750)",
            (business_id, "Catamarca", "Centro"),
        )
    args = {"servicio": "Corte", "localidad": "Catamarca", "zona": "Centro"}
    assert (
        "Traslado ARS 7.50"
        in ai.execute_tool("consultar_cotizacion_domicilio", args, business_id)["message"]
    )
    assert (
        "No pude cotizar"
        in ai.execute_tool("consultar_cotizacion_domicilio", {**args, "zona": "Otra"}, business_id)[
            "message"
        ]
    )
