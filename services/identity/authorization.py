"""Backend identity authorization shared by web, AI and native booking services."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
from typing import Any

from flask import has_request_context, request

from database.customer_identity import (
    get_security_level,
    get_unverified_fallback,
    is_identity_enabled,
)
from services.identity import sessions
from services.identity.business_customers import get_business_customer
from services.identity.channels import normalize_phone_e164
from services.identity.consent import require_consent
from services.identity.resolution import IdentityNotLinkableError, resolve_identity_for_booking

_operator: ContextVar[int | None] = ContextVar("identity_authorized_operator", default=None)


class AuthorizationError(ValueError):
    pass


@contextmanager
def operator_booking(business_id: int) -> Iterator[None]:
    """Only the existing permission-checked admin route enters this context."""
    token = _operator.set(business_id)
    try:
        yield
    finally:
        _operator.reset(token)


def cookie_present() -> bool:
    return has_request_context() and bool(request.cookies.get(sessions.SESSION_COOKIE))


def csrf_value() -> str:
    data = request.get_json(silent=True)
    return request.headers.get("X-Customer-CSRF") or (
        data.get("customer_csrf", "")
        if isinstance(data, dict)
        else request.form.get("customer_csrf", "")
    )


def _require_customer_write_csrf(conn: Any, principal: sessions.Principal) -> None:
    nonce = csrf_value()
    origin = request.headers.get("Origin")
    if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
        raise AuthorizationError("csrf_required")
    valid = (
        isinstance(nonce, str)
        and bool(request.cookies.get(sessions.CSRF_COOKIE))
        and sessions.check_csrf(conn, principal, nonce)
        and secrets.compare_digest(request.cookies[sessions.CSRF_COOKIE], nonce)
    )
    if not valid:
        raise AuthorizationError("csrf_required")


def _require_recent_authentication(
    conn: Any, business_id: int | None, principal: sessions.Principal, *, force: bool = False
) -> None:
    if not force and (business_id is None or get_security_level(conn, business_id) != 3):
        return
    from services.identity import config

    if sessions.now() - principal.authenticated_at > timedelta(
        minutes=config.load(conn)["recent_minutes"]
    ):
        raise AuthorizationError("step_up_required")


def customer(
    conn: Any, business_id: int | None = None, *, write: bool = False, risk: bool = False
) -> sessions.Principal | None:
    if not has_request_context():
        return None
    if business_id is not None and not is_identity_enabled(conn, business_id):
        return None
    principal = sessions.resolve(
        conn,
        request.cookies.get(sessions.SESSION_COOKIE, ""),
        request.cookies.get(sessions.DEVICE_COOKIE, ""),
    )
    if principal is None:
        return None
    if business_id is not None:
        link = get_business_customer(conn, business_id, principal.customer_id)
        if link and link["link_status"] == "blocked":
            raise AuthorizationError("identity_blocked")
    if write:
        _require_customer_write_csrf(conn, principal)
    if risk or (business_id is not None and get_security_level(conn, business_id) == 3):
        _require_recent_authentication(conn, business_id, principal, force=risk)
    return principal


def booking_customer(
    conn: Any,
    business_id: int,
    phone: str,
    otp_customer_id: int | None,
    email: str | None = None,
    authenticated_customer_id: int | None = None,
) -> tuple[int | None, dict[str, Any] | None]:
    if not is_identity_enabled(conn, business_id):
        return otp_customer_id, None
    if _operator.get() == business_id:
        return None, None
    principal = customer(conn, business_id, write=True)
    if principal is None and otp_customer_id is not None:
        from services.identity import config

        if config.load(conn)["enabled"]:
            raise AuthorizationError("verification_required")
    customer_id = principal.customer_id if principal else otp_customer_id
    if customer_id is None:
        from services.identity.whatsapp import current_verified_customer

        customer_id = current_verified_customer(conn, business_id, phone)
    if authenticated_customer_id is not None and customer_id != authenticated_customer_id:
        raise AuthorizationError("identity_mismatch")
    if customer_id is not None:
        return _resolve_verified_booking_customer(conn, business_id, phone, email, customer_id)
    if _operator.get() == business_id:
        return None, None
    if (
        get_security_level(conn, business_id) >= 2
        and get_unverified_fallback(conn, business_id) == "block_until_verified"
    ):
        raise AuthorizationError("verification_required")
    return None, resolve_identity_for_booking(conn, business_id, phone, region="AR")


def _resolve_verified_booking_customer(
    conn: Any, business_id: int, phone: str, email: str | None, customer_id: int
) -> tuple[int, dict[str, Any]]:
    channels = conn.execute(
        "SELECT channel,normalized_value FROM customer_channels WHERE customer_id=? AND status='active' AND verified_at IS NOT NULL AND is_shared=FALSE",
        (customer_id,),
    ).fetchall()
    phones = {row[1] for row in channels if row[0] == "phone"}
    emails = {row[1] for row in channels if row[0] == "email"}
    _validate_verified_booking_channel(phone, email, phones, emails)
    require_consent(conn, customer_id, "identity_link", business_id)
    try:
        resolved = resolve_identity_for_booking(
            conn, business_id, phone, region="AR", authenticated_customer_id=customer_id
        )
    except IdentityNotLinkableError:
        raise AuthorizationError("identity_blocked") from None
    return customer_id, resolved


def _validate_verified_booking_channel(
    phone: str, email: str | None, phones: set[str], emails: set[str]
) -> None:
    if phones:
        from services.identity.channels import ChannelError

        try:
            matches = normalize_phone_e164(phone, "AR") in phones
        except ChannelError:
            raise AuthorizationError("invalid_phone") from None
        if not matches:
            raise AuthorizationError("identity_mismatch")
    elif not email or email.strip().lower() not in emails:
        raise AuthorizationError("identity_mismatch")


def booking_verification(conn: Any, business_id: int, verification_id: int) -> int | None:
    """An active session outlives its initial one-use booking challenge.

    Never ignore another identity's proof. The caller still checks write CSRF,
    ownership and consent in this same reservation transaction.
    """
    principal = customer(conn, business_id)
    if principal is None:
        return verification_id
    row = conn.execute(
        "SELECT customer_id,status,expires_at FROM contact_verifications WHERE id=? AND business_id=? AND purpose='booking'",
        (verification_id, business_id),
    ).fetchone()
    if row and row[0] == principal.customer_id:
        if row[1] == "consumed":
            return None
        if row[1] == "pending" and sessions.parse(row[2]) <= sessions.now():
            conn.execute(
                "UPDATE contact_verifications SET status='expired' WHERE id=? AND status='pending'",
                (verification_id,),
            )
            return None
    return verification_id


def management_hash(conn: Any, appointment_id: int, business_id: int) -> str | None:
    principal = customer(conn, business_id, write=True)
    if principal is None:
        return None
    row = conn.execute(
        "SELECT management_token_hash FROM appointments WHERE id=? AND business_id=? AND customer_id=?",
        (appointment_id, business_id, principal.customer_id),
    ).fetchone()
    return row[0] if row else None


def replay_allowed(
    conn: Any, business_id: int, appointment_id: int, customer_id: int | None
) -> bool:
    if not is_identity_enabled(conn, business_id) or _operator.get() == business_id:
        return True
    principal = customer(conn, business_id, write=True)
    if principal is not None:
        return principal.customer_id == customer_id
    if customer_id is not None:
        from services.identity import config

        if config.load(conn)["enabled"]:
            return False
        if not conn.execute(
            "SELECT 1 FROM customers WHERE id=? AND status NOT IN ('blocked','merged') AND anonymized_at IS NULL",
            (customer_id,),
        ).fetchone():
            return False
    if not has_request_context():
        return False
    from flask import session

    receipts = session.get("customer_booking_receipts", {})
    if appointment_id in receipts.get(str(business_id), []):
        return True
    context = session.get("verified_identity", {})
    if context.get("business_id") != business_id:
        return False
    row = conn.execute(
        "SELECT customer_id,evidence_ref,expires_at FROM contact_verifications WHERE id=? AND business_id=?",
        (context.get("verification_id"), business_id),
    ).fetchone()
    return bool(
        row
        and row[0] == customer_id
        and row[1].startswith("otp-confirmed:")
        and sessions.parse(row[2]) > sessions.now()
    )


def record_booking_receipt(business_id: int, appointment_id: int) -> None:
    if not has_request_context():
        return
    from flask import session

    receipts = dict(session.get("customer_booking_receipts", {}))
    receipts[str(business_id)] = [appointment_id, *receipts.get(str(business_id), [])][:10]
    session["customer_booking_receipts"] = receipts
