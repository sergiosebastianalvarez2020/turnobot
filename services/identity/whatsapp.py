"""Bridge only an authenticated Meta Flow to an already verified, consenting relationship."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from services.identity.channels import normalize_phone_e164
from services.identity.consent import has_consent

_sender: ContextVar[tuple[int, str] | None] = ContextVar("verified_meta_flow_sender", default=None)


@contextmanager
def authenticated_flow_sender(
    business_id: int, phone: str | None, bsuid: str | None
) -> Iterator[None]:
    """Called exclusively after the existing encrypted Flow/session checks.

    A plain phone field in a public request never enters this context. A BSUID
    without an already verified phone is deliberately insufficient to join identities.
    """
    value = None
    if phone and bsuid:
        value = (business_id, phone)
    token = _sender.set(value)
    try:
        yield
    finally:
        _sender.reset(token)


def current_verified_customer(conn: Any, business_id: int, phone: str) -> int | None:
    proof = _sender.get()
    if proof is None or proof[0] != business_id:
        return None
    from services.identity.channels import ChannelError

    try:
        canonical = normalize_phone_e164(proof[1], "AR")
        if normalize_phone_e164(phone, "AR") != canonical:
            return None
    except ChannelError:
        return None
    row = conn.execute(
        """SELECT c.id FROM customers c JOIN customer_channels ch ON ch.customer_id=c.id
        JOIN business_customers b ON b.customer_id=c.id AND b.business_id=? AND b.link_status='verified'
        WHERE c.status='verified' AND c.anonymized_at IS NULL AND c.merged_into_id IS NULL
        AND ch.channel='phone' AND ch.normalized_value=? AND ch.status='active' AND ch.verified_at IS NOT NULL
        AND ch.verification_method='whatsapp' AND ch.is_shared=FALSE""",
        (business_id, canonical),
    ).fetchone()
    return (
        int(row[0])
        if row and has_consent(conn, int(row[0]), "identity_link", business_id)
        else None
    )
