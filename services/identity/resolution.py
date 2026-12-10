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


def resolve_identity_for_booking(
    conn: Any,
    business_id: int,
    phone: str,
    email: str | None = None,
    *,
    region: str | None = None,
    authenticated_customer_id: int | None = None,
    require_verified: bool = True,
) -> dict[str, Any]:
    """Resuelve una identidad para una reserva sin autenticar automáticamente.

    Una coincidencia telefónica NO autentica al cliente. Solo se resuelve
    automáticamente si se proporciona ``authenticated_customer_id`` (sesión
    autenticada o evidencia válida de control del canal).

    Args:
        conn: Conexión a la BD (transacción abierta por el llamador).
        business_id: ID del comercio.
        phone: Teléfono del cliente (se normaliza a E.164).
        email: Email opcional.
        region: Región para normalización telefónica.
        authenticated_customer_id: ID de identidad global ya autenticada.
        require_verified: Si True, exige canal verificado para vinculación.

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

    # 1. Verificar que identidad esté habilitada para el comercio
    if not is_identity_enabled(conn, business_id):
        raise IdentityNotEnabledError(f"Identidad deshabilitada para comercio {business_id}")

    # 2. Normalizar teléfono
    phone_e164 = normalize_phone_e164(phone, region)

    # 3. Si hay cliente autenticado, verificar vínculo con este comercio
    if authenticated_customer_id is not None:
        customer = get_customer_by_id(conn, authenticated_customer_id)
        if customer is None:
            raise IdentityError("Cliente autenticado no encontrado")
        if customer["status"] == "merged":
            raise IdentityError("Cliente fusionado, usar raíz")

        # Verificar vínculo existente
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
            elif link["link_status"] == "blocked":
                raise IdentityNotLinkableError("Cliente bloqueado en este comercio")

        # Cliente autenticado pero sin vínculo en este comercio
        # Verificar consentimiento antes de vincular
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

    # 4. No hay autenticación: buscar coincidencia telefónica (solo candidato)
    existing_customer_id = find_customer_by_verified_channel(conn, "phone", phone_e164)

    if existing_customer_id is not None:
        # Coincidencia telefónica pero NO autenticado -> candidato, no vínculo
        customer_root = get_customer_root(conn, existing_customer_id)
        customer = get_customer_by_id(conn, customer_root)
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

    # 5. No hay coincidencia telefónica verificada
    # Buscar provisional existente en este comercio (sin crear identidad global)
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

    # 6. No hay identidad ni provisional: crear solo vínculo provisional local
    # NO crear identidad global (A-17)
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
    consent_policy_version: str = "v1",
    consent_source: str = "api",
) -> dict[str, Any]:
    """Verifica un cliente y crea/actualiza el vínculo con el comercio.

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
        consent_policy_version: Versión de política.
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

    def _verify_or_assert(channel_row: dict[str, Any], *, destination: str) -> bool:
        is_verified = channel_row["status"] == "active" and channel_row["verified_at"] is not None
        if is_verified:
            return True
        if not verification_evidence_id or not verification_evidence_destination:
            raise ChannelError("Se requiere evidencia real para verificar el canal")
        if verification_evidence_destination != destination:
            raise ChannelError("El destino de la evidencia no coincide con el canal")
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

    if phone:
        phone_e164 = normalize_phone_e164(phone)
        channel = get_channel_by_value(conn, "phone", phone_e164, active_only=False)

        if channel is None:
            if not verification_evidence_id or not verification_evidence_destination:
                raise ChannelError(
                    "No se puede agregar un canal sin evidencia de verificación real"
                )
            if verification_evidence_destination != phone_e164:
                raise ChannelError("El destino de la evidencia no coincide con el canal")
            channel_id = add_channel(conn, customer_id, "phone", phone_e164, is_shared=False)
            created = get_channel_by_value(conn, "phone", phone_e164, active_only=False)
            if created is None:
                raise ChannelError("No se pudo cargar el canal creado")
            verified = _verify_or_assert(created, destination=phone_e164)
            verified_channels.append(
                {"channel": "phone", "channel_id": channel_id, "verified": verified}
            )
        elif int(channel["customer_id"]) != int(customer_id):
            raise ChannelError("El teléfono ya está asociado a otra identidad global")
        else:
            verified = _verify_or_assert(channel, destination=phone_e164)
            verified_channels.append(
                {"channel": "phone", "channel_id": int(channel["id"]), "verified": verified}
            )

    if email:
        email_norm = email.strip().lower()
        channel = get_channel_by_value(conn, "email", email_norm, active_only=False)

        if channel is None:
            if not verification_evidence_id or not verification_evidence_destination:
                raise ChannelError(
                    "No se puede agregar un canal sin evidencia de verificación real"
                )
            if verification_evidence_destination != email_norm:
                raise ChannelError("El destino de la evidencia no coincide con el canal")
            channel_id = add_channel(conn, customer_id, "email", email_norm, is_shared=False)
            created = get_channel_by_value(conn, "email", email_norm, active_only=False)
            if created is None:
                raise ChannelError("No se pudo cargar el canal creado")
            verified = _verify_or_assert(created, destination=email_norm)
            verified_channels.append(
                {"channel": "email", "channel_id": channel_id, "verified": verified}
            )
        elif int(channel["customer_id"]) != int(customer_id):
            raise ChannelError("El email ya está asociado a otra identidad global")
        else:
            verified = _verify_or_assert(channel, destination=email_norm)
            verified_channels.append(
                {"channel": "email", "channel_id": int(channel["id"]), "verified": verified}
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


def detect_duplicate_candidates(
    conn: Any, phone: str, email: str | None = None, region: str | None = None
) -> list[dict[str, Any]]:
    """Detecta posibles duplicados para un contacto.

    Busca identidades globales que tengan el mismo teléfono o email
    (verificados o no) para alertar sobre posibles duplicados.
    """
    phone_e164 = normalize_phone_e164(phone, region)

    candidates = []

    # Por teléfono (solo canales personales, no compartidos)
    channel = get_channel_by_value(conn, "phone", phone_e164, active_only=False)
    if channel is not None and int(channel["is_shared"]) == 0:
        customer = get_customer_by_id(conn, channel["customer_id"])
        if customer:
            candidates.append(
                {
                    "customer_id": customer["id"],
                    "public_id": customer["public_id"],
                    "display_name": customer["display_name"],
                    "status": customer["status"],
                    "match_channel": "phone",
                    "match_value": phone_e164,
                    "channel_verified": channel["status"] == "active"
                    and channel["verified_at"] is not None,
                }
            )

    # Por email
    if email:
        email_norm = email.strip().lower()
        channel = get_channel_by_value(conn, "email", email_norm, active_only=False)
        if channel is not None:
            customer = get_customer_by_id(conn, channel["customer_id"])
            if customer:
                # Evitar duplicado si ya está en la lista
                if not any(c["customer_id"] == customer["id"] for c in candidates):
                    candidates.append(
                        {
                            "customer_id": customer["id"],
                            "public_id": customer["public_id"],
                            "display_name": customer["display_name"],
                            "status": customer["status"],
                            "match_channel": "email",
                            "match_value": email_norm,
                            "channel_verified": channel["status"] == "active"
                            and channel["verified_at"] is not None,
                        }
                    )

    return candidates
