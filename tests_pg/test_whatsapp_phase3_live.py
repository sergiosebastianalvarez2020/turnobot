"""Pruebas PostgreSQL reales de Fase 3 WhatsApp."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest

import services.appointments as appointments_svc
import services.whatsapp.accounts as accounts_svc
import services.whatsapp.flows as flows_svc
import services.whatsapp.inbox as inbox_svc
import services.whatsapp.outbox as outbox_svc
import services.whatsapp.webhooks as webhooks_svc
from services.whatsapp.accounts import set_business_whatsapp_enabled
from services.whatsapp.crypto import encrypt_secret
from services.whatsapp.worker import process_one_inbox_event
from tests_pg._helpers import make_pg_proxy

pytestmark = pytest.mark.skipif(
    not os.environ.get("TURNOBOT_PG_URL"), reason="TURNOBOT_PG_URL no configurada"
)


def _sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_pg_whatsapp_phase3_end_to_end(pg_pool, pg_seed, monkeypatch):
    monkeypatch.setenv("META_APP_SECRET", "pg-secret-p3")
    monkeypatch.setenv("WHATSAPP_ENCRYPTION_KEY", base64.urlsafe_b64encode(b"p" * 32).decode())
    for mod in (accounts_svc, inbox_svc, outbox_svc, flows_svc, webhooks_svc, appointments_svc):
        monkeypatch.setattr(mod, "get_connection", lambda: make_pg_proxy(pg_pool))

    from application import create_app

    business_id = pg_seed["business_id"]
    pg_app_client = create_app().test_client()

    conn = make_pg_proxy(pg_pool)
    try:
        conn.execute(
            """
            INSERT INTO services (business_id, name, duration, price, active)
            VALUES (?, 'Corte PG', 30, 5000, TRUE)
            ON CONFLICT DO NOTHING
            """,
            (business_id,),
        )
        conn.execute(
            """
            INSERT INTO weekly_schedules (business_id, day_of_week, is_open, morning_start, morning_end)
            VALUES (?, 0, TRUE, '09:00', '18:00')
            ON CONFLICT DO NOTHING
            """,
            (business_id,),
        )
        conn.execute(
            """
            INSERT INTO business_whatsapp_accounts
                (business_id, waba_id, phone_number_id, messaging_account_id,
                 status, access_token_encrypted)
            VALUES (?, 'waba-pg-910', 'pn-pg-910', 'ma-pg-910', 'connected', ?)
            ON CONFLICT (business_id) DO NOTHING
            """,
            (business_id, encrypt_secret("pg-token-910")),
        )
        conn.commit()
    finally:
        conn.close()

    set_business_whatsapp_enabled(business_id, True)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "ma-pg-910",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "pn-pg-910"},
                            "messages": [
                                {
                                    "id": "wamid.pg.1",
                                    "from_user_id": "bsuid-pg-1",
                                    "type": "text",
                                    "text": {"body": "RESERVAR"},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }
    raw = json.dumps(payload).encode()
    resp = pg_app_client.post(
        "/webhooks/whatsapp", data=raw, headers={"X-Hub-Signature-256": _sign(raw, "pg-secret-p3")}
    )
    assert resp.status_code == 200

    mock_resp = MagicMock(status_code=200, content=b'{"messages":[{"id":"wamid.pg.out1"}]}')
    mock_resp.json.return_value = {"messages": [{"id": "wamid.pg.out1"}]}
    mock_post = MagicMock(return_value=mock_resp)
    assert process_one_inbox_event(http_post=mock_post) is True

    flow_token = mock_post.call_args.kwargs["json"]["interactive"]["action"]["parameters"][
        "flow_token"
    ]
    days_ahead = (7 - date.today().weekday()) % 7 or 7
    target_date = (date.today() + timedelta(days=days_ahead)).isoformat()
    nfm = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "ma-pg-910",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "pn-pg-910"},
                            "messages": [
                                {
                                    "id": "wamid.pg.nfm1",
                                    "from_user_id": "bsuid-pg-1",
                                    "type": "interactive",
                                    "interactive": {
                                        "type": "nfm_reply",
                                        "nfm_reply": {
                                            "response_json": json.dumps(
                                                {
                                                    "flow_token": flow_token,
                                                    "service": "Corte PG",
                                                    "date": target_date,
                                                    "time": "10:00",
                                                    "customer_name": "Cliente PG",
                                                }
                                            )
                                        },
                                    },
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }
    raw_nfm = json.dumps(nfm).encode()
    assert (
        pg_app_client.post(
            "/webhooks/whatsapp",
            data=raw_nfm,
            headers={"X-Hub-Signature-256": _sign(raw_nfm, "pg-secret-p3")},
        ).status_code
        == 200
    )
    assert process_one_inbox_event(http_post=mock_post) is True
    assert mock_post.call_count == 2
