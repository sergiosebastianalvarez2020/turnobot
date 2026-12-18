"""Pruebas de Fase 3 WhatsApp: inbox durable, outbox, worker, Flow Endpoint y reservas BSUID."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from unittest.mock import MagicMock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app import create_app
from database.database import get_connection
from services.whatsapp.accounts import set_business_whatsapp_enabled
from services.whatsapp.crypto import encrypt_secret
from services.whatsapp.flows import create_flow_session, ensure_flow_keypair
from services.whatsapp.outbox import enqueue_outbox_message, send_outbox_message
from services.whatsapp.worker import process_one_inbox_event


def _sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class WhatsAppPhase3Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._tmp.close()
        self._env_backup = {
            k: os.environ.get(k)
            for k in (
                "DB_PATH",
                "DB_BACKEND",
                "META_APP_SECRET",
                "META_WEBHOOK_VERIFY_TOKEN",
                "WHATSAPP_ENCRYPTION_KEY",
            )
        }
        os.environ["DB_PATH"] = self._tmp.name
        os.environ["DB_BACKEND"] = "sqlite"
        os.environ["META_APP_SECRET"] = "test-secret-phase3"
        os.environ["META_WEBHOOK_VERIFY_TOKEN"] = "verify-phase3"
        os.environ["WHATSAPP_ENCRYPTION_KEY"] = base64.urlsafe_b64encode(b"k" * 32).decode()
        self.app = create_app()
        self.client = self.app.test_client()

        conn = get_connection()
        try:
            conn.execute(
                """
                INSERT INTO businesses (id, name, slug, active)
                VALUES (10, 'Barberia Demo', 'barberia-demo', 1)
                ON CONFLICT(id) DO NOTHING
                """
            )
            conn.execute(
                """
                INSERT INTO services (business_id, name, duration, price, active)
                VALUES (10, 'Corte', 30, 5000, 1)
                """
            )
            conn.execute(
                """
                INSERT INTO weekly_schedules (business_id, day_of_week, is_open, morning_start, morning_end)
                VALUES (10, 0, TRUE, '09:00', '18:00')
                ON CONFLICT DO NOTHING
                """
            )
            conn.execute(
                """
                INSERT INTO business_whatsapp_accounts
                    (id, business_id, waba_id, phone_number_id, messaging_account_id,
                     status, access_token_encrypted)
                VALUES (100, 10, 'waba-10', 'pn-10', 'ma-10', 'connected', ?)
                ON CONFLICT(id) DO NOTHING
                """,
                (encrypt_secret("token-demo-10"),),
            )
            conn.execute(
                "DELETE FROM whatsapp_inbox_events WHERE messaging_account_id IN ('ma-10', 'ma-unknown')"
            )
            conn.execute("DELETE FROM whatsapp_outbox_messages WHERE business_id = 10")
            conn.execute("DELETE FROM whatsapp_flow_sessions WHERE business_id = 10")
            conn.execute("DELETE FROM appointments WHERE business_id = 10")
            conn.commit()
        finally:
            conn.close()
        set_business_whatsapp_enabled(10, True)

    def tearDown(self):
        for k, v in self._env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        try:
            os.unlink(self._tmp.name)
        except OSError:
            pass

    def test_webhook_persists_bsuid_message_and_deduplicates(self):
        payload = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "ma-10",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "metadata": {"phone_number_id": "pn-10"},
                                "messages": [
                                    {
                                        "id": "wamid.1",
                                        "from_user_id": "bsuid-user-99",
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
        headers = {"X-Hub-Signature-256": _sign(raw, "test-secret-phase3")}
        r1 = self.client.post("/webhooks/whatsapp", data=raw, headers=headers)
        r2 = self.client.post("/webhooks/whatsapp", data=raw, headers=headers)
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)

        conn = get_connection()
        try:
            rows = conn.execute("SELECT * FROM whatsapp_inbox_events").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["business_id"], 10)
            self.assertEqual(rows[0]["sender_bsuid"], "bsuid-user-99")
            self.assertIsNone(rows[0]["sender_phone"])
            self.assertEqual(rows[0]["status"], "queued")
            self.assertNotIn("RESERVAR", rows[0]["payload_encrypted"])
        finally:
            conn.close()

    def test_webhook_challenge_valid_and_invalid(self):
        valid = self.client.get(
            "/webhooks/whatsapp",
            query_string={
                "hub.mode": "subscribe",
                "hub.verify_token": "verify-phase3",
                "hub.challenge": "challenge-123",
            },
        )
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(valid.data, b"challenge-123")

        invalid_queries = (
            {"hub.mode": "subscribe", "hub.verify_token": "token-incorrecto", "hub.challenge": "x"},
            {"hub.mode": "unsubscribe", "hub.verify_token": "verify-phase3", "hub.challenge": "x"},
            {"hub.mode": "subscribe", "hub.challenge": "x"},
        )
        for query in invalid_queries:
            with self.subTest(query=query):
                invalid = self.client.get("/webhooks/whatsapp", query_string=query)
                self.assertEqual(invalid.status_code, 403)

    def test_webhook_rejects_invalid_signature_and_invalid_json(self):
        raw = b'{"object": "whatsapp_business_account"}'
        bad_signature = self.client.post(
            "/webhooks/whatsapp", data=raw, headers={"X-Hub-Signature-256": "sha256=deadbeef"}
        )
        self.assertEqual(bad_signature.status_code, 403)

        invalid_json = b"esto-no-es-json"
        bad_json = self.client.post(
            "/webhooks/whatsapp",
            data=invalid_json,
            headers={"X-Hub-Signature-256": _sign(invalid_json, "test-secret-phase3")},
        )
        self.assertEqual(bad_json.status_code, 400)

    def test_webhook_rejects_unexpected_object_and_non_dict_payload(self):
        for payload in ({"object": "page"}, ["no-es-un-dict"]):
            with self.subTest(payload=payload):
                raw = json.dumps(payload).encode()
                resp = self.client.post(
                    "/webhooks/whatsapp",
                    data=raw,
                    headers={"X-Hub-Signature-256": _sign(raw, "test-secret-phase3")},
                )
                self.assertEqual(resp.status_code, 400)

    def test_flow_endpoint_unknown_token_returns_404(self):
        body = json.dumps({"encrypted_aes_key": "x"}).encode()
        resp = self.client.post(
            "/webhooks/whatsapp/flows/token-inexistente",
            data=body,
            headers={"X-Hub-Signature-256": _sign(body, "test-secret-phase3")},
        )
        self.assertEqual(resp.status_code, 404)

    @staticmethod
    def _encrypted_flow_body(public_key, payload):
        aes_key = os.urandom(16)
        iv = os.urandom(16)
        enc_aes = public_key.encrypt(
            aes_key,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None
            ),
        )
        enc_data = AESGCM(aes_key).encrypt(iv, json.dumps(payload).encode(), None)
        return json.dumps(
            {
                "encrypted_aes_key": base64.b64encode(enc_aes).decode(),
                "encrypted_flow_data": base64.b64encode(enc_data).decode(),
                "initial_vector": base64.b64encode(iv).decode(),
            }
        ).encode()

    def test_flow_endpoint_signature_json_and_token_errors(self):
        key_info = ensure_flow_keypair(10, 100, "ma-10")
        url = f"/webhooks/whatsapp/flows/{key_info['endpoint_token']}"
        public_key = serialization.load_pem_public_key(key_info["public_key_pem"].encode())

        bad_signature = self.client.post(
            url, data=b"{}", headers={"X-Hub-Signature-256": "sha256=deadbeef"}
        )
        self.assertEqual(bad_signature.status_code, 403)

        for invalid_body in (b"no-es-json", b"[]"):
            with self.subTest(body=invalid_body):
                invalid = self.client.post(
                    url,
                    data=invalid_body,
                    headers={"X-Hub-Signature-256": _sign(invalid_body, "test-secret-phase3")},
                )
                self.assertEqual(invalid.status_code, 400)

        unauthorized_body = self._encrypted_flow_body(
            public_key, {"action": "INIT", "flow_token": "token-inexistente"}
        )
        unauthorized = self.client.post(
            url,
            data=unauthorized_body,
            headers={"X-Hub-Signature-256": _sign(unauthorized_body, "test-secret-phase3")},
        )
        self.assertEqual(unauthorized.status_code, 401)

    def test_unknown_account_is_quarantined_as_ignored(self):
        payload = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "ma-unknown",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "metadata": {"phone_number_id": "pn-unknown"},
                                "messages": [
                                    {"id": "wamid.x", "type": "text", "text": {"body": "hi"}}
                                ],
                            },
                        }
                    ],
                }
            ],
        }
        raw = json.dumps(payload).encode()
        r = self.client.post(
            "/webhooks/whatsapp",
            data=raw,
            headers={"X-Hub-Signature-256": _sign(raw, "test-secret-phase3")},
        )
        self.assertEqual(r.status_code, 200)
        conn = get_connection()
        try:
            row = conn.execute("SELECT status, business_id FROM whatsapp_inbox_events").fetchone()
            self.assertEqual(row["status"], "ignored")
            self.assertIsNone(row["business_id"])
        finally:
            conn.close()

    def test_worker_reservar_sends_flow_and_nfm_reply_creates_bsuid_appointment(self):
        # 1. Cliente envía RESERVAR con BSUID sin teléfono
        payload = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "ma-10",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "metadata": {"phone_number_id": "pn-10"},
                                "messages": [
                                    {
                                        "id": "wamid.res1",
                                        "from_user_id": "bsuid-cli-1",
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
        self.client.post(
            "/webhooks/whatsapp",
            data=raw,
            headers={"X-Hub-Signature-256": _sign(raw, "test-secret-phase3")},
        )
        mock_resp = MagicMock(status_code=200, content=b'{"messages":[{"id":"wamid.out1"}]}')
        mock_resp.json.return_value = {"messages": [{"id": "wamid.out1"}]}
        mock_post = MagicMock(return_value=mock_resp)

        self.assertTrue(process_one_inbox_event(http_post=mock_post))
        self.assertEqual(mock_post.call_count, 1)
        sent_json = mock_post.call_args.kwargs["json"]
        self.assertEqual(sent_json["recipient"], "bsuid-cli-1")
        flow_token = sent_json["interactive"]["action"]["parameters"]["flow_token"]

        # 2. Cliente completa el Flow (nfm_reply)
        days_ahead = (7 - date.today().weekday()) % 7 or 7
        target_date = (date.today() + timedelta(days=days_ahead)).isoformat()
        nfm_payload = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "ma-10",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "metadata": {"phone_number_id": "pn-10"},
                                "messages": [
                                    {
                                        "id": "wamid.nfm1",
                                        "from_user_id": "bsuid-cli-1",
                                        "type": "interactive",
                                        "interactive": {
                                            "type": "nfm_reply",
                                            "nfm_reply": {
                                                "response_json": json.dumps(
                                                    {
                                                        "flow_token": flow_token,
                                                        "service": "Corte",
                                                        "date": target_date,
                                                        "time": "10:00",
                                                        "customer_name": "Juan BSUID",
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
        raw_nfm = json.dumps(nfm_payload).encode()
        self.client.post(
            "/webhooks/whatsapp",
            data=raw_nfm,
            headers={"X-Hub-Signature-256": _sign(raw_nfm, "test-secret-phase3")},
        )
        self.assertTrue(process_one_inbox_event(http_post=mock_post))
        self.assertEqual(mock_post.call_count, 2)

        # 3. Replay del mismo nfm_reply no debe duplicar turno ni confirmación
        nfm_replay = json.loads(json.dumps(nfm_payload))
        nfm_replay["entry"][0]["changes"][0]["value"]["messages"][0]["id"] = "wamid.nfm1.replay"
        raw_replay = json.dumps(nfm_replay).encode()
        self.client.post(
            "/webhooks/whatsapp",
            data=raw_replay,
            headers={"X-Hub-Signature-256": _sign(raw_replay, "test-secret-phase3")},
        )
        self.assertTrue(process_one_inbox_event(http_post=mock_post))
        self.assertEqual(mock_post.call_count, 2)

        conn = get_connection()
        try:
            appts = conn.execute(
                "SELECT customer_name, phone, external_customer_id FROM appointments WHERE business_id = 10"
            ).fetchall()
            self.assertEqual(len(appts), 1)
            appt = appts[0]
            self.assertEqual(appt["customer_name"], "Juan BSUID")
            self.assertIsNone(appt["phone"])
            self.assertEqual(appt["external_customer_id"], "bsuid-cli-1")
            outbox_count = conn.execute(
                "SELECT COUNT(*) AS c FROM whatsapp_outbox_messages WHERE business_id = 10"
            ).fetchone()["c"]
            self.assertEqual(outbox_count, 2)
        finally:
            conn.close()

    def test_flow_endpoint_encryption_and_ping_and_init(self):
        key_info = ensure_flow_keypair(10, 100, "ma-10")
        endpoint_token = key_info["endpoint_token"]
        pub_key = serialization.load_pem_public_key(key_info["public_key_pem"].encode())

        aes_key = os.urandom(16)
        iv = os.urandom(16)
        enc_aes = pub_key.encrypt(
            aes_key,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None
            ),
        )
        flow_token, _ = create_flow_session(
            business_id=10, account_id=100, sender_bsuid="bsuid-1", sender_phone=None
        )
        req_plain = json.dumps({"action": "INIT", "flow_token": flow_token}).encode()
        enc_data = AESGCM(aes_key).encrypt(iv, req_plain, None)
        body = json.dumps(
            {
                "encrypted_aes_key": base64.b64encode(enc_aes).decode(),
                "encrypted_flow_data": base64.b64encode(enc_data).decode(),
                "initial_vector": base64.b64encode(iv).decode(),
            }
        ).encode()

        resp = self.client.post(
            f"/webhooks/whatsapp/flows/{endpoint_token}",
            data=body,
            headers={"X-Hub-Signature-256": _sign(body, "test-secret-phase3")},
        )
        self.assertEqual(resp.status_code, 200)
        flipped_iv = bytes(b ^ 0xFF for b in iv)
        dec = AESGCM(aes_key).decrypt(flipped_iv, base64.b64decode(resp.data), None)
        parsed = json.loads(dec.decode())
        self.assertEqual(parsed["screen"], "SELECT_SERVICE")
        self.assertEqual(parsed["data"]["services"][0]["title"], "Corte")

        # Bad decryption -> 421
        bad_body = json.dumps(
            {
                "encrypted_aes_key": base64.b64encode(b"bad").decode(),
                "encrypted_flow_data": base64.b64encode(b"bad").decode(),
                "initial_vector": base64.b64encode(iv).decode(),
            }
        ).encode()
        bad_resp = self.client.post(
            f"/webhooks/whatsapp/flows/{endpoint_token}",
            data=bad_body,
            headers={"X-Hub-Signature-256": _sign(bad_body, "test-secret-phase3")},
        )
        self.assertEqual(bad_resp.status_code, 421)

    def test_outbox_ambiguous_error_and_idempotency(self):
        out_id, created1 = enqueue_outbox_message(
            business_id=10,
            account_id=100,
            recipient_bsuid="bsuid-1",
            recipient_phone=None,
            message_type="text",
            idempotency_key="idem-1",
            payload={"text": {"body": "hola"}},
        )
        out_id2, created2 = enqueue_outbox_message(
            business_id=10,
            account_id=100,
            recipient_bsuid="bsuid-1",
            recipient_phone=None,
            message_type="text",
            idempotency_key="idem-1",
            payload={"text": {"body": "hola"}},
        )
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertEqual(out_id, out_id2)

        resp_500 = MagicMock(status_code=500, content=b"")
        status = send_outbox_message(out_id, http_post=MagicMock(return_value=resp_500))
        self.assertEqual(status, "ambiguous")


if __name__ == "__main__":
    unittest.main()
