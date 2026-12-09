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
    ChannelAlreadyExistsError,
    add_channel,
    get_channel_by_value,
    get_shared_channels_for_value,
    normalize_phone_e164,
    verify_channel,
)
from services.identity.consent import require_consent
from services.identity.registry import (
    IdentityError,
    create_customer,
    find_customer_by_verified_channel,
    get_customer_by_id,
    get_customer_root,
    get_verified_channels,
)


class ResolutionError(IdentityError):
    """Error base de resolución de identidades."""


class NoIdentityFoundError(ResolutionError):
    """No se encontró identidad para el contacto."""


class IdentityNotLinkableError(ResolutionError):
    """La identidad no puede vincularse (falta consentimiento, verificación, etc.)."""


class ProvisionalLinkExistsError(ResolutionError):
    """Ya existe un vínculo provisional para este contacto/comercio."""


def resolve_identity_for_booking(
    conn: Any,
    business_id: int,
    phone: str,
    email: str | None = None,
    *,
    region: str | None = None,
    require_verified: bool = True,
) -> dict[str, Any]:
    """Resuelve o crea una identidad para una reserva.

    Esta es la función principal para el flujo de reserva con identidad.

    Args:
        conn: Conexión a la BD (transacción abierta).
        business_id: ID del comercio.
        phone: Teléfono del cliente (se normaliza a E.164).
        email: Email opcional.
        region: Región para normalización telefónica.
        require_verified: Si True, exige canal verificado (nivel 2/3).

    Returns:
        Dict con:
            - customer_id: ID de la identidad global.
            - link_id: ID del vínculo business_customers (None si provisional).
            - is_new: True si se creó nueva identidad.
            - is_provisional: True si el vínculo es provisional.
            - requires_verification: True si necesita verificación.
            - channel_status: Estado del canal usado.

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

    # 3. Buscar identidad existente por teléfono verificado
    existing_customer_id = find_customer_by_verified_channel(conn, "phone", phone_e164)

    if existing_customer_id is not None:
        # Identidad encontrada con teléfono verificado
        customer_id = get_customer_root(conn, existing_customer_id)

        # Verificar vínculo con este comercio
        link = get_business_customer(conn, business_id, customer_id)

        if link is not None:
            if link["link_status"] == "verified":
                return {
                    "customer_id": customer_id,
                    "link_id": link["id"],
                    "is_new": False,
                    "is_provisional": False,
                    "requires_verification": False,
                    "channel_status": "verified",
                }
            elif link["link_status"] == "blocked":
                raise IdentityNotLinkableError("Cliente bloqueado en este comercio")
            # provisional no debería ocurrir si hay customer_id, pero por seguridad
        else:
            # Cliente global existe pero sin vínculo en este comercio
            # Crear provisional o verificar según requerimientos
            pass

    # 4. Buscar provisional existente en este comercio
    provisional = get_provisional_link(conn, business_id, phone_e164)

    if provisional is not None:
        # Ya hay un provisional para este teléfono en este comercio
        if existing_customer_id is not None:
            # Hay identidad global con teléfono verificado -> verificar vínculo
            customer_id = get_customer_root(conn, existing_customer_id)
            link_id = verify_link(conn, business_id, customer_id)
            return {
                "customer_id": customer_id,
                "link_id": link_id,
                "is_new": False,
                "is_provisional": False,
                "requires_verification": False,
                "channel_status": "verified",
            }
        else:
            # Solo provisional, necesita verificación
            return {
                "customer_id": None,
                "link_id": provisional["id"],
                "is_new": False,
                "is_provisional": True,
                "requires_verification": require_verified,
                "channel_status": "pending",
            }

    # 5. No hay identidad ni provisional
    # Si hay email, buscar por email verificado
    if email:
        email_norm = email.strip().lower()
        existing_email_customer = find_customer_by_verified_channel(conn, "email", email_norm)
        if existing_email_customer is not None:
            customer_id = get_customer_root(conn, existing_email_customer)
            # Añadir teléfono como canal a esta identidad
            try:
                add_channel(
                    conn,
                    customer_id,
                    "phone",
                    phone_e164,
                    verification_method="import",
                    is_shared=False,
                )
            except ChannelAlreadyExistsError:
                pass  # Ya existe, no es error

            # Verificar vínculo
            link = get_business_customer(conn, business_id, customer_id)
            if link is None:
                link_id = verify_link(conn, business_id, customer_id)
            else:
                link_id = link["id"]

            return {
                "customer_id": customer_id,
                "link_id": link_id,
                "is_new": False,
                "is_provisional": False,
                "requires_verification": False,
                "channel_status": "verified",
            }

    # 6. Crear nueva identidad global
    customer_id = create_customer(conn, display_name="", status="unverified")

    # Añadir teléfono como canal no verificado
    add_channel(conn, customer_id, "phone", phone_e164, is_shared=False)

    # Añadir email si se proporcionó
    if email:
        email_norm = email.strip().lower()
        add_channel(conn, customer_id, "email", email_norm, is_shared=False)

    # Crear vínculo provisional en este comercio
    link_id = create_provisional_link(conn, business_id, phone_e164)

    return {
        "customer_id": customer_id,
        "link_id": link_id,
        "is_new": True,
        "is_provisional": True,
        "requires_verification": require_verified,
        "channel_status": "unverified",
    }


def verify_and_link_customer(
    conn: Any,
    business_id: int,
    customer_id: int,
    *,
    phone: str | None = None,
    email: str | None = None,
    verification_method: str = "import",
    consent_purpose: str = "booking",
    consent_policy_version: str = "v1",
    consent_source: str = "api",
) -> dict[str, Any]:
    """Verifica un cliente y crea/actualiza el vínculo con el comercio.

    Args:
        conn: Conexión a la BD (transacción abierta).
        business_id: ID del comercio.
        customer_id: ID de la identidad global a verificar.
        phone: Teléfono a verificar (opcional, si ya está en canales).
        email: Email a verificar (opcional).
        verification_method: Método de verificación usado.
        consent_purpose: Finalidad del consentimiento requerido.
        consent_policy_version: Versión de política.
        consent_source: Origen del consentimiento.

    Returns:
        Dict con customer_id, link_id, channel_ids.

    Raises:
        ConsentRequiredError: Si falta consentimiento.
        IdentityError: Si el cliente no existe o está fusionado.
    """
    customer = get_customer_by_id(conn, customer_id)
    if customer is None:
        raise IdentityError("Cliente no encontrado")
    if customer["status"] == "merged":
        raise IdentityError("Cliente fusionado, usar raíz")

    verified_channels = []

    # Verificar teléfono si se proporciona
    if phone:
        phone_e164 = normalize_phone_e164(phone)
        channel = get_channel_by_value(conn, "phone", phone_e164, active_only=False)

        if channel is None:
            # Añadir y verificar
            channel_id = add_channel(conn, customer_id, "phone", phone_e164, is_shared=False)
            verify_channel(conn, channel_id, verification_method=verification_method)
            verified_channels.append({"channel": "phone", "channel_id": channel_id})
        elif channel["customer_id"] != customer_id:
            # El teléfono pertenece a otro cliente -> reasignación
            from services.identity.channels import reassign_channel

            reassign_channel(
                conn,
                channel["customer_id"],
                customer_id,
                "phone",
                phone_e164,
                verification_method=verification_method,
            )
            verified_channels.append({"channel": "phone", "channel_id": channel["id"]})
        else:
            # Ya es de este cliente, verificar si no lo está
            if channel["status"] != "active" or channel["verified_at"] is None:
                verify_channel(conn, channel["id"], verification_method=verification_method)
            verified_channels.append({"channel": "phone", "channel_id": channel["id"]})

    # Verificar email si se proporciona
    if email:
        email_norm = email.strip().lower()
        channel = get_channel_by_value(conn, "email", email_norm, active_only=False)

        if channel is None:
            channel_id = add_channel(conn, customer_id, "email", email_norm, is_shared=False)
            verify_channel(conn, channel_id, verification_method=verification_method)
            verified_channels.append({"channel": "email", "channel_id": channel_id})
        elif channel["customer_id"] != customer_id:
            from services.identity.channels import reassign_channel

            reassign_channel(
                conn,
                channel["customer_id"],
                customer_id,
                "email",
                email_norm,
                verification_method=verification_method,
            )
            verified_channels.append({"channel": "email", "channel_id": channel["id"]})
        else:
            if channel["status"] != "active" or channel["verified_at"] is None:
                verify_channel(conn, channel["id"], verification_method=verification_method)
            verified_channels.append({"channel": "email", "channel_id": channel["id"]})

    # Exigir consentimiento para la vinculación
    require_consent(conn, customer_id, consent_purpose, business_id)

    # Verificar/crear vínculo
    link_id = verify_link(conn, business_id, customer_id)

    # Actualizar estado del cliente a verified si no lo está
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

    # Buscar identidad global por teléfono verificado
    global_customer_id = find_customer_by_verified_channel(conn, "phone", phone_e164)

    # Buscar provisional en este comercio
    provisional = get_provisional_link(conn, business_id, phone_e164)

    # Buscar canales compartidos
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

    # Por teléfono
    channel = get_channel_by_value(conn, "phone", phone_e164, active_only=False)
    if channel is not None:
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
