"""Customer Resolution — resolución de identidades y vinculación (Fase 2B).

Capa que determina:
- Si existe una identidad global.
- Si el contacto está verificado.
- Si el cliente tiene una relación con el comercio actual.
- Si la identidad puede vincularse.
- Si existe una relación provisional pendiente.
- Si hay ambigüedad que requiere intervención del cliente.
"""

from __future__ import annotations

from typing import Any

from services.identity.business_customers import (
    IdentityNotEnabledError,
    create_provisional_link,
    get_business_customer,
    get_provisional_link,
    verify_link,
)
from services.identity.channels import (
    ChannelError,
    add_channel,
    get_channel_by_value,
    get_shared_channels_for_value,
    normalize_phone_e164,
    verify_channel_with_evidence,
)
from services.identity.consent import require_consent
from services.identity.registry import (
    IdentityError,
    find_customer_by_verified_channel,
    get_customer_by_id,
    get_customer_root,
    get_verified_channels,
)

_EVIDENCE_DESTINATION_MISMATCH = "El destino de la evidencia no coincide con el canal"


class ResolutionError(IdentityError):
    """Error base de resolución de identidades."""


class NoIdentityFoundError(ResolutionError):
    """No se encontró identidad para el contacto."""


class IdentityNotAuthenticatedError(ResolutionError):
    """No hay autenticación válida para resolver la identidad."""


class IdentityNotLinkableError(ResolutionError):
    """La identidad no puede vincularse (falta consentimiento, verificación, etc.)."""


class AmbiguousIdentityError(ResolutionError):
    """Múltiples identidades candidatas para un contacto."""


class ProvisionalLinkExistsError(ResolutionError):
    """Ya existe un vínculo provisional para este contacto/comercio."""


def _authenticated_booking_result(
    conn: Any, business_id: int, authenticated_customer_id: int
) -> dict[str, Any]:
    """Resuelve la reserva para un cliente ya autenticado (con o sin vínculo previo)."""
    customer = get_customer_by_id(conn, authenticated_customer_id)
    if customer is None:
        raise IdentityError("Cliente autenticado no encontrado")
    if customer["status"] == "merged":
        raise IdentityNotLinkableError("Cliente fusionado, usar raíz")
    if customer["status"] == "blocked" or customer["anonymized_at"] is not None:
        raise IdentityNotLinkableError("Identidad no disponible")

    link = get_business_customer(conn, business_id, authenticated_customer_id)
    if link is not None:
        if link["link_status"] == "verified":
            return {
                "customer_id": authenticated_customer_id,
                "link_id": link["id"],
                "is_new": False,
                "is_provisional": False,
                "requires_verification": False,
                "channel_status": "verified",
                "authenticated": True,
                "candidate_customer_id": None,
            }
        if link["link_status"] == "blocked":
            raise IdentityNotLinkableError("Cliente bloqueado en este comercio")

    # Cliente autenticado pero sin vínculo verificado en este comercio:
    # verificar consentimiento antes de vincular.
    require_consent(conn, authenticated_customer_id, "identity_link", business_id)
    link_id = verify_link(conn, business_id, authenticated_customer_id)
    return {
        "customer_id": authenticated_customer_id,
        "link_id": link_id,
        "is_new": False,
        "is_provisional": False,
        "requires_verification": False,
        "channel_status": "verified",
        "authenticated": True,
        "candidate_customer_id": None,
    }


def _anonymous_booking_result(conn: Any, business_id: int, phone_e164: str) -> dict[str, Any]:
    """Resuelve la reserva sin autenticación: candidato, provisional o nuevo provisional.

    Una coincidencia telefónica verificada nunca autentica ni vincula por sí
    sola: se devuelve únicamente como candidata (`candidate_customer_id`).
    """
    existing_customer_id = find_customer_by_verified_channel(conn, "phone", phone_e164)

    if existing_customer_id is not None:
        customer_root = get_customer_root(conn, existing_customer_id)
        link = get_business_customer(conn, business_id, customer_root)
        return {
            "customer_id": None,
            "link_id": link["id"] if link else None,
            "is_new": False,
            "is_provisional": True,
            "requires_verification": True,
            "channel_status": "pending",
            "authenticated": False,
            "candidate_customer_id": customer_root,
        }

    provisional = get_provisional_link(conn, business_id, phone_e164)
    if provisional is not None:
        return {
            "customer_id": None,
            "link_id": provisional["id"],
            "is_new": False,
            "is_provisional": True,
            "requires_verification": True,
            "channel_status": "pending",
            "authenticated": False,
            "candidate_customer_id": None,
        }

    # No hay identidad ni provisional: crear solo vínculo provisional local.
    # NO crear identidad global (A-17).
    link_id = create_provisional_link(conn, business_id, phone_e164)
    return {
        "customer_id": None,
        "link_id": link_id,
        "is_new": True,
        "is_provisional": True,
        "requires_verification": True,
        "channel_status": "unverified",
        "authenticated": False,
        "candidate_customer_id": None,
    }


def resolve_identity_for_booking(
    conn: Any,
    business_id: int,
    phone: str,
    *,
    region: str | None = None,
    authenticated_customer_id: int | None = None,
) -> dict[str, Any]:
    """Resuelve una identidad para una reserva sin autenticar automáticamente.

    Una coincidencia telefónica NO autentica al cliente. Solo se resuelve
    automáticamente si se proporciona ``authenticated_customer_id`` (sesión
    autenticada o evidencia válida de control del canal).

    Args:
        conn: Conexión a la BD (transacción abierta por el llamador).
        business_id: ID del comercio.
        phone: Teléfono del cliente (se normaliza a E.164).
        region: Región para normalización telefónica.
        authenticated_customer_id: ID de identidad global ya autenticada.

    Returns:
        Dict con:
            - customer_id: ID de la identidad global (None si no autenticada).
            - link_id: ID del vínculo business_customers (None si provisional).
            - is_new: True si se creó nueva entidad provisional.
            - is_provisional: True si el vínculo es provisional.
            - requires_verification: True si necesita verificación.
            - channel_status: Estado del canal usado.
            - authenticated: True si la identidad está autenticada.
            - candidate_customer_id: ID candidato si hay coincidencia telefónica
              pero sin autenticación.

    Raises:
        IdentityNotEnabledError: Si identidad deshabilitada para el comercio.
        InvalidPhoneError: Si el teléfono no es normalizable.
        ResolutionError: Para otros errores de resolución.
    """
    from database.customer_identity import is_identity_enabled

    if not is_identity_enabled(conn, business_id):
        raise IdentityNotEnabledError(f"Identidad deshabilitada para comercio {business_id}")

    phone_e164 = normalize_phone_e164(phone, region)

    if authenticated_customer_id is not None:
        return _authenticated_booking_result(conn, business_id, authenticated_customer_id)
    return _anonymous_booking_result(conn, business_id, phone_e164)


def _assert_channel_verified(
    conn: Any,
    *,
    business_id: int,
    customer_id: int,
    channel_row: dict[str, Any],
    destination: str,
    verification_evidence_id: str | None,
    verification_evidence_destination: str | None,
) -> bool:
    """Devuelve True si el canal ya está verificado; si no, lo verifica con evidencia real."""
    if channel_row["status"] == "active" and channel_row["verified_at"] is not None:
        return True
    if not verification_evidence_id or not verification_evidence_destination:
        raise ChannelError("Se requiere evidencia real para verificar el canal")
    if verification_evidence_destination != destination:
        raise ChannelError(_EVIDENCE_DESTINATION_MISMATCH)
    verify_channel_with_evidence(
        conn,
        int(channel_row["id"]),
        evidence_conversation_id=str(verification_evidence_id),
        evidence_customer_id=int(customer_id),
        evidence_destination=destination,
        evidence_business_id=int(business_id),
        evidence_purpose="channel_link",
        verified_at=None,
    )
    refreshed = get_channel_by_value(
        conn, str(channel_row["channel"]), destination, active_only=False
    )
    return bool(refreshed and refreshed["verified_at"] is not None)


def _link_verified_channel(
    conn: Any,
    *,
    business_id: int,
    customer_id: int,
    channel_type: str,
    value: str,
    owner_conflict_message: str,
    verification_evidence_id: str | None,
    verification_evidence_destination: str | None,
) -> dict[str, Any]:
    """Crea (con evidencia) o reutiliza un canal del cliente y lo deja verificado."""
    channel = get_channel_by_value(conn, channel_type, value, active_only=False)

    if channel is None:
        if not verification_evidence_id or not verification_evidence_destination:
            raise ChannelError("No se puede agregar un canal sin evidencia de verificación real")
        if verification_evidence_destination != value:
            raise ChannelError(_EVIDENCE_DESTINATION_MISMATCH)
        channel_id = add_channel(conn, customer_id, channel_type, value, is_shared=False)
        created = get_channel_by_value(conn, channel_type, value, active_only=False)
        if created is None:
            raise ChannelError("No se pudo cargar el canal creado")
        verified = _assert_channel_verified(
            conn,
            business_id=business_id,
            customer_id=customer_id,
            channel_row=created,
            destination=value,
            verification_evidence_id=verification_evidence_id,
            verification_evidence_destination=verification_evidence_destination,
        )
        return {"channel": channel_type, "channel_id": channel_id, "verified": verified}

    if int(channel["customer_id"]) != int(customer_id):
        raise ChannelError(owner_conflict_message)

    verified = _assert_channel_verified(
        conn,
        business_id=business_id,
        customer_id=customer_id,
        channel_row=channel,
        destination=value,
        verification_evidence_id=verification_evidence_id,
        verification_evidence_destination=verification_evidence_destination,
    )
    return {"channel": channel_type, "channel_id": int(channel["id"]), "verified": verified}


def verify_and_link_customer(
    conn: Any,
    business_id: int,
    customer_id: int,
    *,
    phone: str | None = None,
    email: str | None = None,
    verification_evidence_id: str | None = None,
    verification_evidence_destination: str | None = None,
    consent_purpose: str = "identity_link",
    consent_source: str = "api",
) -> dict[str, Any]:
    """Verifica un cliente y crea/actualiza el vínculo con el comercio.

    `consent_source` se conserva como parámetro de la API pública (exportada en
    `services.identity`) para compatibilidad con llamadas por keyword; el
    consentimiento real se exige por `consent_purpose` y nunca por el origen
    declarado por el llamador, por lo que este valor se ignora deliberadamente
    y se marca explícitamente como no-usado (compatibilidad A-11.40).

    El orden lógico es:
    1. Comprobar que el comercio tiene habilitada Identidad TurnoBot.
    2. Validar la existencia y el estado de la identidad.
    3. Comprobar el consentimiento vigente y específico del comercio.
    4. Validar evidencia y realizar modificaciones de canal.
    5. Crear o actualizar la relación comercial.
    6. Actualizar el estado del cliente solo si quedó verificado con evidencia real.

    Todo se ejecuta como una operación transaccional coherente.

    Args:
        conn: Conexión a la BD (transacción abierta por el llamador).
        business_id: ID del comercio.
        customer_id: ID de la identidad global a verificar.
        phone: Teléfono a verificar (opcional).
        email: Email a verificar (opcional).
        verification_evidence_id: ID de la evidencia de contact_verifications.
        verification_evidence_destination: Destino normalizado de la evidencia.
        consent_purpose: Finalidad del consentimiento requerido.
        consent_source: Origen del consentimiento.

    Returns:
        Dict con customer_id, link_id, verified_channels.

    Raises:
        IdentityNotEnabledError: Si identidad deshabilitada para el comercio.
        ConsentRequiredError: Si falta consentimiento.
        IdentityError: Si el cliente no existe o está fusionado.
        ChannelError: Si la evidencia de verificación es inválida.
    """
    from database.customer_identity import is_identity_enabled

    # Compatibilidad de firma (A-11.40): el origen no autoriza nada; se ignora.
    _ = consent_source

    # 1. Comprobar que el comercio tiene habilitada Identidad TurnoBot
    if not is_identity_enabled(conn, business_id):
        raise IdentityNotEnabledError(f"Identidad deshabilitada para comercio {business_id}")

    # 2. Validar la existencia y el estado de la identidad
    customer = get_customer_by_id(conn, customer_id)
    if customer is None:
        raise IdentityError("Cliente no encontrado")
    if customer["status"] == "merged":
        raise IdentityError("Cliente fusionado, usar raíz")

    # 3. Comprobar el consentimiento vigente y específico del comercio (ANTES de mutaciones)
    require_consent(conn, customer_id, consent_purpose, business_id)

    # 4. Validar evidencia y realizar modificaciones de canales
    verified_channels: list[dict[str, Any]] = []

    if phone:
        verified_channels.append(
            _link_verified_channel(
                conn,
                business_id=business_id,
                customer_id=customer_id,
                channel_type="phone",
                value=normalize_phone_e164(phone),
                owner_conflict_message=("El teléfono ya está asociado a otra identidad global"),
                verification_evidence_id=verification_evidence_id,
                verification_evidence_destination=verification_evidence_destination,
            )
        )

    if email:
        verified_channels.append(
            _link_verified_channel(
                conn,
                business_id=business_id,
                customer_id=customer_id,
                channel_type="email",
                value=email.strip().lower(),
                owner_conflict_message="El email ya está asociado a otra identidad global",
                verification_evidence_id=verification_evidence_id,
                verification_evidence_destination=verification_evidence_destination,
            )
        )

    # 5. Verificar/crear vínculo
    link_id = verify_link(conn, business_id, customer_id)

    # 6. Actualizar estado a verified solo con prueba real en un canal personal y activo.
    personal_verified = [
        c for c in get_verified_channels(conn, customer_id) if not int(c.get("is_shared") or 0)
    ]
    if not personal_verified:
        raise ChannelError("No se puede marcar verificado sin un canal personal verificado real")
    if customer["status"] != "verified":
        from services.identity.registry import set_customer_status

        set_customer_status(conn, customer_id, "verified")

    return {
        "customer_id": customer_id,
        "link_id": link_id,
        "verified_channels": verified_channels,
        "is_new_link": True,
    }


def get_customer_resolution_context(
    conn: Any, business_id: int, phone: str, region: str | None = None
) -> dict[str, Any]:
    """Obtiene contexto completo de resolución para un teléfono/comercio.

    Útil para diagnóstico y decisiones de UI.
    """
    phone_e164 = normalize_phone_e164(phone, region)

    # Buscar identidad global por teléfono verificado (solo personales, no compartidos)
    global_customer_id = find_customer_by_verified_channel(conn, "phone", phone_e164)

    # Buscar provisional en este comercio
    provisional = get_provisional_link(conn, business_id, phone_e164)

    # Buscar canales compartidos (para diagnóstico, no para resolución automática)
    shared = get_shared_channels_for_value(conn, "phone", phone_e164)

    context = {
        "phone_e164": phone_e164,
        "global_customer_id": global_customer_id,
        "has_global_identity": global_customer_id is not None,
        "provisional_link": provisional,
        "has_provisional": provisional is not None,
        "shared_channels_count": len(shared),
        "shared_channels": shared,
        "identity_enabled": False,
    }

    if global_customer_id is not None:
        root_id = get_customer_root(conn, global_customer_id)
        customer = get_customer_by_id(conn, root_id)
        context["customer_status"] = customer["status"] if customer else "unknown"
        context["verified_channels"] = get_verified_channels(conn, root_id)

        # Verificar vínculo con este comercio
        link = get_business_customer(conn, business_id, root_id)
        context["business_link"] = link

    from database.customer_identity import is_identity_enabled

    context["identity_enabled"] = is_identity_enabled(conn, business_id)

    return context


def _duplicate_candidate(
    conn: Any, channel_type: str, value: str, *, require_personal: bool
) -> dict[str, Any] | None:
    """Arma el candidato duplicado para un canal, o None si no aplica.

    `require_personal` preserva la asimetría histórica: el teléfono solo
    cuenta si el canal no es compartido; el email cuenta en ambos casos.
    """
    channel = get_channel_by_value(conn, channel_type, value, active_only=False)
    if channel is None:
        return None
    if require_personal and int(channel["is_shared"]) != 0:
        return None
    customer = get_customer_by_id(conn, channel["customer_id"])
    if not customer:
        return None
    return {
        "customer_id": customer["id"],
        "public_id": customer["public_id"],
        "display_name": customer["display_name"],
        "status": customer["status"],
        "match_channel": channel_type,
        "match_value": value,
        "channel_verified": channel["status"] == "active" and channel["verified_at"] is not None,
    }


def detect_duplicate_candidates(
    conn: Any, phone: str, email: str | None = None, region: str | None = None
) -> list[dict[str, Any]]:
    """Detecta posibles duplicados para un contacto.

    Busca identidades globales que tengan el mismo teléfono o email
    (verificados o no) para alertar sobre posibles duplicados.
    """
    candidates: list[dict[str, Any]] = []

    phone_candidate = _duplicate_candidate(
        conn, "phone", normalize_phone_e164(phone, region), require_personal=True
    )
    if phone_candidate is not None:
        candidates.append(phone_candidate)

    if email:
        email_candidate = _duplicate_candidate(
            conn, "email", email.strip().lower(), require_personal=False
        )
        # Evitar duplicado si ya está en la lista
        if email_candidate is not None and not any(
            c["customer_id"] == email_candidate["customer_id"] for c in candidates
        ):
            candidates.append(email_candidate)

    return candidates
