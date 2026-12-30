"""Worker asíncrono para procesar eventos del inbox durable de WhatsApp."""

from __future__ import annotations

import json
import time
from typing import Any

from services.appointments import create_appointment
from services.whatsapp.flows import (
    FlowTokenError,
    create_flow_session,
    mark_flow_session_completed,
    validate_flow_token,
)
from services.whatsapp.inbox import (
    claim_next_inbox_event,
    mark_inbox_processed,
    mark_inbox_retry_or_failed,
)
from services.whatsapp.outbox import (
    apply_status_webhook,
    build_flow_message_payload,
    build_text_confirmation_payload,
    enqueue_outbox_message,
    send_outbox_message,
)


def _process_status_event(event_id: int, account_id: Any, payload: dict[str, Any]) -> None:
    meta_msg_id = str(payload.get("id") or "")
    status_val = str(payload.get("status") or "")
    if meta_msg_id and status_val:
        apply_status_webhook(int(account_id), meta_msg_id, status_val)
    mark_inbox_processed(event_id)


def _enqueue_and_send(
    *,
    business_id: Any,
    account_id: Any,
    sender_bsuid: Any,
    sender_phone: Any,
    message_type: str,
    idempotency_key: str,
    out_payload: dict[str, Any],
    http_post: Any,
) -> None:
    out_id, created = enqueue_outbox_message(
        business_id=int(business_id),
        account_id=int(account_id),
        recipient_bsuid=sender_bsuid,
        recipient_phone=sender_phone,
        message_type=message_type,
        idempotency_key=idempotency_key,
        payload=out_payload,
    )
    if created:
        send_outbox_message(out_id, http_post=http_post)


def _handle_text_message(
    *,
    event_id: int,
    business_id: Any,
    account_id: Any,
    sender_bsuid: Any,
    sender_phone: Any,
    msg: dict[str, Any],
    default_flow_id: str,
    http_post: Any,
) -> None:
    body = str((msg.get("text") or {}).get("body") or "").strip().upper()
    if body == "RESERVAR":
        flow_token, _ = create_flow_session(
            business_id=int(business_id),
            account_id=int(account_id),
            sender_bsuid=sender_bsuid,
            sender_phone=sender_phone,
            flow_id=default_flow_id,
        )
        out_payload = build_flow_message_payload(
            recipient_bsuid=sender_bsuid,
            recipient_phone=sender_phone,
            flow_id=default_flow_id,
            flow_token=flow_token,
        )
        _enqueue_and_send(
            business_id=business_id,
            account_id=account_id,
            sender_bsuid=sender_bsuid,
            sender_phone=sender_phone,
            message_type="flow",
            idempotency_key=f"reply-flow:{msg.get('id') or event_id}",
            out_payload=out_payload,
            http_post=http_post,
        )
        return
    out_payload = build_text_confirmation_payload(
        recipient_bsuid=sender_bsuid,
        recipient_phone=sender_phone,
        body_text="Escribí RESERVAR para iniciar tu reserva.",
    )
    _enqueue_and_send(
        business_id=business_id,
        account_id=account_id,
        sender_bsuid=sender_bsuid,
        sender_phone=sender_phone,
        message_type="text",
        idempotency_key=f"reply-help:{msg.get('id') or event_id}",
        out_payload=out_payload,
        http_post=http_post,
    )


def _process_message_event(
    *,
    event_id: int,
    business_id: Any,
    account_id: Any,
    event: dict[str, Any],
    payload: dict[str, Any],
    default_flow_id: str,
    http_post: Any,
) -> None:
    msg = payload.get("message") or {}
    msg_type = msg.get("type")
    sender_bsuid = event.get("sender_bsuid")
    sender_phone = event.get("sender_phone")

    if msg_type == "interactive":
        interactive = msg.get("interactive") or {}
        nfm = interactive.get("nfm_reply")
        if isinstance(nfm, dict):
            _handle_nfm_reply(
                business_id=int(business_id),
                account_id=int(account_id),
                sender_bsuid=sender_bsuid,
                sender_phone=sender_phone,
                nfm_reply=nfm,
                http_post=http_post,
            )
            return

    if msg_type == "text":
        _handle_text_message(
            event_id=event_id,
            business_id=business_id,
            account_id=account_id,
            sender_bsuid=sender_bsuid,
            sender_phone=sender_phone,
            msg=msg,
            default_flow_id=default_flow_id,
            http_post=http_post,
        )


def process_one_inbox_event(
    *, http_post: Any = None, default_flow_id: str = "booking_flow"
) -> bool:
    """Procesa un evento pendiente del inbox; devuelve True si tomó uno."""
    event = claim_next_inbox_event()
    if event is None:
        return False

    event_id = int(event["id"])
    business_id = event["business_id"]
    account_id = event["account_id"]
    payload = event["payload"]

    try:
        if business_id is None or account_id is None:
            mark_inbox_processed(event_id)
            return True

        if event["event_type"] == "status":
            _process_status_event(event_id, account_id, payload)
            return True

        if event["event_type"] == "message":
            _process_message_event(
                event_id=event_id,
                business_id=business_id,
                account_id=account_id,
                event=event,
                payload=payload,
                default_flow_id=default_flow_id,
                http_post=http_post,
            )

        mark_inbox_processed(event_id)
        return True
    except Exception as exc:
        mark_inbox_retry_or_failed(event_id, int(event["attempts"]), type(exc).__name__)
        return True


def _create_flow_appointment(business_id, sender_bsuid, sender_phone, data, flow_session):
    from services.legal_acceptance import optional_terms_acceptance

    terms_acceptance, terms_error = optional_terms_acceptance(
        data,
        subject_type="customer",
        subject_id=str(sender_phone or sender_bsuid or "unknown"),
        channel="whatsapp_flow",
    )
    if terms_error is not None:
        return None
    result = create_appointment(
        customer_name=str(data.get("customer_name") or "Cliente WhatsApp").strip(),
        phone=sender_phone,
        service=str(data.get("service") or ""),
        appointment_date=str(data.get("date") or ""),
        appointment_time=str(data.get("time") or ""),
        business_id=business_id,
        email=data.get("email"),
        resource_id=data.get("resource_id"),
        idempotency_key=flow_session["idempotency_key"],
        external_customer_id=sender_bsuid,
        terms_acceptance=terms_acceptance,
    )
    if not result.get("success"):
        return None
    appointment_id = int(result["appointment_id"])
    mark_flow_session_completed(flow_session["id"], appointment_id)
    return appointment_id


def _handle_nfm_reply(
    *,
    business_id: int,
    account_id: int,
    sender_bsuid: str | None,
    sender_phone: str | None,
    nfm_reply: dict[str, Any],
    http_post: Any,
) -> None:
    raw_json = nfm_reply.get("response_json")
    data = json.loads(raw_json) if isinstance(raw_json, str) else (raw_json or {})
    if not isinstance(data, dict):
        return
    flow_token = str(data.get("flow_token") or "")
    try:
        session = validate_flow_token(flow_token, business_id=business_id, allow_completed=True)
    except FlowTokenError:
        return

    appointment_id = session.get("appointment_id")
    if appointment_id is None:
        appointment_id = _create_flow_appointment(
            business_id, sender_bsuid, sender_phone, data, session
        )
        if appointment_id is None:
            return

    confirm_text = (
        f"Turno confirmado (#{appointment_id}) para "
        f"{data.get('service', '')} el {data.get('date', '')} a las {data.get('time', '')}."
    )
    out_payload = build_text_confirmation_payload(
        recipient_bsuid=sender_bsuid, recipient_phone=sender_phone, body_text=confirm_text
    )
    out_id, created = enqueue_outbox_message(
        business_id=business_id,
        account_id=account_id,
        recipient_bsuid=sender_bsuid,
        recipient_phone=sender_phone,
        message_type="text",
        idempotency_key=f"confirm-flow:{session['idempotency_key']}",
        payload=out_payload,
    )
    if created:
        send_outbox_message(out_id, http_post=http_post)


def run_worker_loop(*, poll_interval: float = 1.0, max_iterations: int | None = None) -> None:
    """Loop ejecutable independientemente del servidor web."""
    iterations = 0
    while max_iterations is None or iterations < max_iterations:
        processed = process_one_inbox_event()
        iterations += 1
        if not processed:
            time.sleep(poll_interval)


if __name__ == "__main__":
    run_worker_loop()
