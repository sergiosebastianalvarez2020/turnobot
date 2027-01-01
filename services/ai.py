import logging
import os
import re
import socket
import threading
from datetime import datetime
from time import monotonic
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from database.database import (
    get_active_services_scoped,
    get_business_settings_scoped,
    get_resource_scoped,
    get_resources_scoped,
    get_weekly_schedule_scoped,
)
from services.ai_data_boundary import SAFE_SYSTEM_INSTRUCTION, safe_message
from services.ai_providers.base import ProviderError, classify_status_code
from services.ai_request_budget import remaining, single_attempt, within_budget
from services.ai_router import router as ai_router
from services.appointments import (
    cancel_appointment,
    create_appointment,
    get_available_times,
    get_customer_appointments,
    reschedule_appointment,
)
from services.conversations import (
    add_conversation_message_scoped,
    get_or_create_conversation_session_scoped,
    get_or_create_public_conversation_session_scoped,
    request_human_handoff_scoped,
    track_question_scoped,
)
from services.knowledge import search_knowledge_scoped
from services.notifications import dispatch_booking_emails, notifications_enabled

# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

logger = logging.getLogger("el_corte")

# Mensaje unificado para el error contact_limit (usado por reservar y reprogramar).
_CONTACT_LIMIT_MESSAGE = (
    "Alcanzaste el máximo de reservas activas con estos datos de contacto. "
    "Cancelá una reserva existente o contactá al negocio para seguir reservando."
)

_BUSINESS_ID_REQUIRED = "business_id es obligatorio"
_PHONE_REGISTERED_DESC = "Teléfono con el que se registró el turno."


# ============================================================
# CONFIGURACIÓN
# ============================================================

load_dotenv()

API_KEY = os.getenv("GEMINI_API_KEY")

# Caché de clientes Gemini aislado por credencial.
# La clave es un hash SHA-256 de la API Key (nunca se almacena la clave en texto plano).
_clients: dict[str, genai.Client] = {}
_clients_lock = threading.Lock()


def _client_cache_key(api_key: str) -> str:
    """Devuelve un hash SHA-256 de la API Key para usar como clave de caché.

    Nunca almacena la API Key en texto plano ni la registra en logs.
    """
    import hashlib

    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


_DEFAULT_GEMINI_TIMEOUT_MS = 10000
_MIN_GEMINI_TIMEOUT_MS = 10000
_MAX_GEMINI_CLIENTS = 16


def get_gemini_client(api_key: str | None = None, timeout_ms: int | None = None):
    """Obtiene un cliente de Gemini aislado por credencial.

    Cada API Key distinta obtiene su propia instancia de cliente.
    Si se recibe `api_key` explícitamente, tiene prioridad sobre GEMINI_API_KEY.
    La creación y actualización están protegidas por un lock para evitar
    condiciones de carrera en entornos concurrentes.
    """
    key = api_key or API_KEY
    if not key:
        raise RuntimeError("GEMINI_API_KEY no está configurada")

    # La clave de caché incluye el timeout_ms para evitar reutilizar un cliente
    # con un timeout diferente cuando se solicita un tiempo menor.
    timeout_ms = (
        int(os.getenv("GEMINI_TIMEOUT_MS", str(_DEFAULT_GEMINI_TIMEOUT_MS)))
        if timeout_ms is None
        else timeout_ms
    )
    if type(timeout_ms) is not int or not _MIN_GEMINI_TIMEOUT_MS <= timeout_ms <= 30000:
        from services.ai_timeouts import TimeoutConfigurationError

        raise TimeoutConfigurationError("Gemini requiere entre 10000 y 30000 ms")
    cache_key = _client_cache_key(key) + f":{timeout_ms}"

    with _clients_lock:
        client = _clients.get(cache_key)
        if client is None:
            client = genai.Client(
                api_key=key,
                http_options=types.HttpOptions(
                    timeout=timeout_ms, retry_options=types.HttpRetryOptions(attempts=1)
                ),
            )
            if len(_clients) >= _MAX_GEMINI_CLIENTS:
                # Drop the cache reference without closing a client used by another request.
                _clients.pop(next(iter(_clients)))
            _clients[cache_key] = client
        return client


def invalidate_gemini_client(api_key: str | None = None):
    """Invalida el cliente caché de una API Key específica.

    Útil cuando se rotan credenciales para forzar la creación de un nuevo
    cliente con la clave actualizada. Si no se recibe api_key, invalida
    el cliente de la clave legacy (GEMINI_API_KEY).
    """
    key = api_key or API_KEY
    if not key:
        return
    prefix = _client_cache_key(key) + ":"
    with _clients_lock:
        for cache_key in _clients.copy():
            if cache_key.startswith(prefix):
                _clients.pop(cache_key)


MODEL = os.getenv("AI_MODEL", "gemini-3.5-flash-lite")
if MODEL == "gemini-3.5-flash":
    MODEL = "gemini-3.5-flash-lite"

DEFAULT_TIMEZONE = "America/Argentina/Buenos_Aires"

MAX_TOOL_ITERATIONS = 5
MAX_HISTORY_MESSAGES = 12
MAX_HISTORY_CONTENT_LENGTH = 2_000
MAX_HISTORY_TOTAL_CHARS = int(os.getenv("GEMINI_MAX_TOTAL_CHARS", "8000"))
MAX_OUTPUT_TOKENS = int(os.getenv("GEMINI_MAX_OUTPUT_TOKENS", "1024"))

MAX_RETRIES = 3
RETRY_BACKOFF_BASE = 0.1
RETRY_BACKOFF_MAX = 1.0

_MUTATING_TOOLS = frozenset({"reservar_turno", "cancelar_turno", "reprogramar_turno"})

# ask_ai() delega en AIProviderRouter (services/ai_router), que gestiona
# proveedores y fallback automático. El router instancia internamente
# GeminiProvider, GroqProvider y futuros proveedores.


def get_business_identity(business_id):
    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)
    settings = get_business_settings_scoped(business_id)
    return settings or {
        "business_name": "Mi negocio",
        "business_type": "Negocio",
        "business_description": "",
        "timezone": DEFAULT_TIMEZONE,
    }


# ============================================================
# GEMINI ERROR CLASSIFICATION & RETRY
# ============================================================

# Status strings used by the Google API (gemini status field on APIError).
_TRANSIENT_STATUSES = {"DEADLINE_EXCEEDED", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "INTERNAL"}


_GEMINI_PERMISSION_TYPE_TEXTS = frozenset(
    {"PERMISSION_DENIED", "PERMISSION_DENIED_ERROR", "IAM_PERMISSION_DENIED", "ACCESS_DENIED"}
)


def _classify_gemini_network_error(error):
    """Clasifica errores de red/timeout de httpx y del sistema.

    Returns:
        ProviderError normalizado o None si el error no es de red.
    """
    try:
        import httpx

        if isinstance(error, httpx.TimeoutException):
            return ProviderError(
                "timeout", "HttpTimeout", retry_same_provider=True, fallback_next_provider=True
            )
        if isinstance(error, (httpx.ConnectError, httpx.NetworkError)):
            return ProviderError(
                "server",
                error.__class__.__name__,
                retry_same_provider=True,
                fallback_next_provider=True,
            )
    except ImportError:
        pass

    if isinstance(error, (ConnectionError, OSError)):
        return ProviderError(
            "server",
            error.__class__.__name__,
            retry_same_provider=True,
            fallback_next_provider=True,
        )
    return None


def _gemini_rule_permission(status_text, type_text, code, status):
    if status_text == "PERMISSION_DENIED" or type_text in _GEMINI_PERMISSION_TYPE_TEXTS:
        return True, ProviderError(
            "permission",
            status_text or type_text or "PERMISSION_DENIED",
            retry_same_provider=False,
            fallback_next_provider=True,
        )
    return False, None


def _gemini_rule_auth(status_text, type_text, code, status):
    if status_text == "UNAUTHENTICATED" or code == 401:
        return True, ProviderError(
            "auth",
            status_text or type_text or "UNAUTHENTICATED",
            retry_same_provider=False,
            fallback_next_provider=True,
        )
    return False, None


def _gemini_rule_not_found(status_text, type_text, code, status):
    if status_text == "NOT_FOUND" or code == 404:
        return True, ProviderError(
            "invalid_argument",
            status_text or "NOT_FOUND",
            retry_same_provider=False,
            fallback_next_provider=True,
        )
    return False, None


def _gemini_rule_invalid_argument(status_text, type_text, code, status):
    if status_text == "INVALID_ARGUMENT" or code == 400:
        return True, ProviderError(
            "invalid_argument",
            status_text or "INVALID_ARGUMENT",
            retry_same_provider=False,
            fallback_next_provider=False,
        )
    return False, None


def _gemini_rule_deadline(status_text, type_text, code, status):
    if status_text == "DEADLINE_EXCEEDED":
        return True, ProviderError(
            "timeout", "DEADLINE_EXCEEDED", retry_same_provider=True, fallback_next_provider=True
        )
    return False, None


def _gemini_rule_quota(status_text, type_text, code, status):
    if status_text == "RESOURCE_EXHAUSTED" or code == 429:
        return True, ProviderError(
            "quota",
            status_text or "RESOURCE_EXHAUSTED",
            retry_same_provider=True,
            fallback_next_provider=True,
        )
    return False, None


def _gemini_rule_server(status_text, type_text, code, status):
    if status_text in {"UNAVAILABLE", "INTERNAL"} or (isinstance(code, int) and 500 <= code < 600):
        return True, ProviderError(
            "server",
            status_text or f"HTTP{code}",
            retry_same_provider=True,
            fallback_next_provider=True,
        )
    return False, None


_GEMINI_API_RULES = (
    _gemini_rule_permission,
    _gemini_rule_auth,
    _gemini_rule_not_found,
    _gemini_rule_invalid_argument,
    _gemini_rule_deadline,
    _gemini_rule_quota,
    _gemini_rule_server,
)


def _classify_gemini_api_error(error):
    """Clasifica un genai_errors.APIError con la tabla de reglas de status/code."""
    status = getattr(error, "status", None)
    code = getattr(error, "code", None)
    error_type = getattr(error, "type", None)
    status_text = str(status).strip().upper() if status is not None else ""
    type_text = str(error_type).strip().upper() if error_type is not None else ""

    for rule in _GEMINI_API_RULES:
        matched, result = rule(status_text, type_text, code, status)
        if matched:
            return result
    if code == 403:
        return classify_status_code(403)
    if status is not None:
        status_str = str(status).strip()
        # Códigos HTTP 5xx no contemplados por las reglas son errores
        # de servidor potencialmente transitorios: permiten fallback.
        if status_str.isdigit() and 500 <= int(status_str) < 600:
            return ProviderError(
                "server", status_str, retry_same_provider=True, fallback_next_provider=True
            )
        return ProviderError(
            "unknown", status_str, retry_same_provider=False, fallback_next_provider=False
        )
    display = str(code) if code is not None else "APIError"
    return ProviderError(
        "unknown", display, retry_same_provider=False, fallback_next_provider=False
    )


def _classify_gemini_provider_error(error):
    """Clasifica errores de Gemini en un ProviderError normalizado."""
    if isinstance(error, (TimeoutError, socket.timeout)):
        return ProviderError(
            "timeout", "TimeoutError", retry_same_provider=True, fallback_next_provider=True
        )

    network_error = _classify_gemini_network_error(error)
    if network_error is not None:
        return network_error

    if isinstance(error, genai_errors.APIError):
        return _classify_gemini_api_error(error)

    if isinstance(error, ValueError):
        return ProviderError(
            "invalid_argument",
            "ValueError",
            retry_same_provider=False,
            fallback_next_provider=False,
        )

    return ProviderError(
        "unknown", error.__class__.__name__, retry_same_provider=False, fallback_next_provider=False
    )


def _classify_gemini_error(error):
    """Clasifica un error de Gemini manteniendo el contrato legacy de 3 valores."""
    normalized = _classify_gemini_provider_error(error)
    return normalized.category, normalized.retry_same_provider, normalized.code


def _is_transient_error(error):
    """True si el error es transitorio y merece retry."""
    _, is_transient, _ = _classify_gemini_error(error)
    return is_transient


def _gemini_error_message(category):
    """Devuelve un mensaje amigable según la categoría de error."""
    messages = {
        "timeout": (
            "Disculpá, la consulta tardó demasiado. Por favor, intentá nuevamente en unos momentos."
        ),
        "quota": (
            "Disculpá, el servicio de IA está temporalmente con limitaciones. "
            "Por favor, intentá nuevamente en unos minutos."
        ),
        "auth": (
            "Disculpá, en este momento estoy teniendo un problema para procesar tu consulta. "
            "Verificá las credenciales configuradas."
        ),
        "permission": (
            "Disculpá, el servicio de IA no tiene permisos para procesar "
            "esta solicitud. Verificá la configuración del proveedor."
        ),
        "invalid_argument": (
            "Disculpá, no pude procesar tu consulta. Por favor, intentá formularla de otra manera."
        ),
        "policy_denied": (
            "Disculpá, el proveedor de IA denegó esta solicitud por su política de acceso."
        ),
        "malformed_response": ("Disculpá, el proveedor de IA devolvió una respuesta inesperada."),
        "server": (
            "Disculpá, en este momento estoy teniendo un problema para procesar tu consulta."
        ),
    }
    return messages.get(
        category,
        ("Disculpá, en este momento estoy teniendo un problema para procesar tu consulta."),
    )


def _resolve_requested_timeout_ms(timeout_s, configured_timeout_ms: int) -> int:
    """Convierte timeout_s a ms; si no se pidió, usa el configurado."""
    return int(timeout_s * 1000) if timeout_s is not None else configured_timeout_ms


def _configured_gemini_timeout(timeout_s) -> tuple[int | None, ProviderError | None]:
    from services.ai_timeouts import GLOBAL_SECONDS, attempt_timeout

    try:
        requested = (
            float(os.getenv("GEMINI_TIMEOUT_MS", str(_DEFAULT_GEMINI_TIMEOUT_MS))) / 1000
            if timeout_s is None
            else timeout_s
        )
        resolved = attempt_timeout(
            "gemini", {"provider_timeouts": {"gemini": requested}}, GLOBAL_SECONDS
        )
        assert resolved is not None
        return int(resolved * 1000), None
    except (ValueError, TypeError):
        return None, ProviderError(
            "configuration", "InvalidGeminiTimeout", fallback_next_provider=True
        )


def _gemini_deadline_error(last_error: ProviderError | None) -> ProviderError:
    """Error de deadline global: conserva el último error si existe."""
    return last_error or ProviderError(
        "timeout", "GlobalTimeout", retry_same_provider=True, fallback_next_provider=True
    )


def _gemini_exhausted_error(last_error: ProviderError | None) -> ProviderError:
    """Error final cuando se agotan los reintentos de Gemini."""
    return last_error or ProviderError("unknown", "UnknownError")


def _extract_usage_tokens(response) -> dict:
    """Extrae los conteos de tokens de usage_metadata (si están disponibles)."""
    tokens = {"prompt_tokens": None, "candidate_tokens": None, "total_tokens": None}
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return tokens
    if isinstance(usage, dict):
        tokens["prompt_tokens"] = usage.get("prompt_token_count")
        tokens["candidate_tokens"] = usage.get("candidates_token_count")
        tokens["total_tokens"] = usage.get("total_token_count")
    else:
        tokens["prompt_tokens"] = getattr(usage, "prompt_token_count", None)
        tokens["candidate_tokens"] = getattr(usage, "candidates_token_count", None)
        tokens["total_tokens"] = getattr(usage, "total_token_count", None)
    return tokens


def _classify_and_log_error(
    error, request_id, business_id, latency_ms, attempt, logger_func
) -> ProviderError:
    """Clasifica un error y registra la información.

    Encapsula la normalización y logging de errores.
    """
    normalized = _classify_gemini_provider_error(error)
    logger_func(
        request_id=request_id,
        business_id=business_id,
        latency_ms=latency_ms,
        attempt=attempt,
        status="error",
        error_type=normalized.code,
    )
    return normalized


def _calculate_backoff_delay(
    attempt: int, base_backoff: float, max_backoff: float, deadline_remaining: float | None = None
) -> float:
    """Calcula el delay de backoff para la próxima iteración.

    Returns el delay en segundos. Si el deadline restante es menor que el delay,
    retorna el valor que cabría en el deadline.
    """
    delay = min(base_backoff * (2 ** (attempt - 1)), max_backoff)
    if deadline_remaining is not None and deadline_remaining <= delay:
        return deadline_remaining
    return delay


def _handle_gemini_call_error(
    error, attempt, http_attempts, request_id, business_id, start, deadline_s
):
    """Clasifica un error de Gemini, decide el retry y espera el backoff.

    Returns:
        Tupla (retorno_a_devolver_o_None, last_error, http_attempts).
        ``retorno`` None => reintentar (ya se esperó el backoff).
    """
    latency_ms = int((monotonic() - start) * 1000)
    normalized = _classify_and_log_error(
        error, request_id, business_id, latency_ms, attempt, _log_gemini_call
    )
    from services.ai_provider_feedback import feedback

    normalized = feedback(normalized, getattr(error, "response_json", None))
    if single_attempt.get() or not normalized.retry_same_provider or attempt >= MAX_RETRIES:
        return (None, http_attempts, normalized), normalized, http_attempts

    delay = _calculate_backoff_delay(
        attempt,
        RETRY_BACKOFF_BASE,
        RETRY_BACKOFF_MAX,
        (deadline_s - monotonic()) if deadline_s else None,
    )
    if deadline_s is not None:
        remaining = deadline_s - monotonic()
        if remaining <= delay:
            return (
                (
                    None,
                    http_attempts,
                    ProviderError(
                        "timeout",
                        "GlobalTimeout",
                        retry_same_provider=True,
                        fallback_next_provider=True,
                    ),
                ),
                normalized,
                http_attempts,
            )

    import time as _time

    _time.sleep(delay)
    return None, normalized, http_attempts


def _gemini_timeout_config(config, timeout_ms: int):
    """Copy request options: never mutate shared tools, history or SDK configuration."""
    if isinstance(config, dict):
        config = types.GenerateContentConfig(**config)
    options = types.HttpOptions(
        timeout=timeout_ms, retry_options=types.HttpRetryOptions(attempts=1)
    )
    if config is None:
        return types.GenerateContentConfig(http_options=options)
    if isinstance(config, types.GenerateContentConfig):
        current = config.http_options
        if current is not None:
            options = current.model_copy(
                update={"timeout": timeout_ms, "retry_options": types.HttpRetryOptions(attempts=1)}
            )
        return config.model_copy(update={"http_options": options})
    return config


def _gemini_remaining_timeout(deadline_s: float, configured_timeout_ms: int) -> int | None:
    remaining_ms = int((deadline_s - monotonic()) * 1000)
    if remaining_ms < _MIN_GEMINI_TIMEOUT_MS:
        return None
    return min(configured_timeout_ms, remaining_ms)


def _run_gemini_attempt(
    contents,
    config,
    api_key,
    timeout_ms,
    request_id,
    business_id,
    attempt,
    deadline_s,
    http_attempts,
    model,
):
    start = monotonic()
    attempts_after_request = http_attempts
    try:
        client = get_gemini_client(api_key=api_key, timeout_ms=timeout_ms)
        # Client setup consumes the same global budget as the provider request.
        timeout_ms = _gemini_remaining_timeout(deadline_s, timeout_ms)
        if timeout_ms is None:
            provider_error = ProviderError(
                "budget", "InsufficientGeminiBudget", fallback_next_provider=True
            )
            return (None, http_attempts, provider_error), None, http_attempts
        request_config = _gemini_timeout_config(config, timeout_ms)
        attempts_after_request += 1
        response = client.models.generate_content(
            model=model, contents=contents, config=request_config
        )
    except Exception as caught:
        return _handle_gemini_call_error(
            caught, attempt, attempts_after_request, request_id, business_id, start, deadline_s
        )

    if monotonic() > min(deadline_s, start + timeout_ms / 1000):
        error = ProviderError("timeout", "AttemptTimeout", fallback_next_provider=True)
        return (None, attempts_after_request, error), error, attempts_after_request

    latency_ms = int((monotonic() - start) * 1000)
    _log_gemini_call(
        request_id=request_id,
        business_id=business_id,
        latency_ms=latency_ms,
        attempt=attempt,
        status="success",
        error_type=None,
        **_extract_usage_tokens(response),
    )
    return (response, attempts_after_request, None), None, attempts_after_request


def _call_gemini_with_retry(
    contents,
    config,
    request_id=None,
    business_id=None,
    api_key=None,
    timeout_s=None,
    deadline_s=None,
    model=None,
):
    """Llama a Gemini con reintentos acotados y devuelve solicitudes HTTP reales."""
    from services.ai_request_budget import deadline as shared_deadline
    from services.ai_timeouts import GLOBAL_SECONDS

    inherited = shared_deadline.get()
    deadline_s = min(
        deadline_s if deadline_s is not None else float("inf"),
        inherited if inherited is not None else monotonic() + GLOBAL_SECONDS,
    )
    # An explicit platform cap takes precedence over the legacy environment default.
    base_timeout_ms, timeout_error = _configured_gemini_timeout(timeout_s)
    if timeout_error is not None:
        return None, 0, timeout_error
    assert base_timeout_ms is not None
    resolved_model = model or MODEL
    http_attempts = 0
    last_error: ProviderError | None = None

    max_attempts = 1 if single_attempt.get() else MAX_RETRIES
    for attempt in range(1, max_attempts + 1):
        timeout_ms = _gemini_remaining_timeout(deadline_s, base_timeout_ms)
        if timeout_ms is None:
            provider_error = ProviderError(
                "budget", "InsufficientGeminiBudget", fallback_next_provider=True
            )
            return None, http_attempts, provider_error

        outcome, last_error, http_attempts = _run_gemini_attempt(
            contents,
            config,
            api_key,
            timeout_ms,
            request_id,
            business_id,
            attempt,
            deadline_s,
            http_attempts,
            resolved_model,
        )
        if outcome is not None:
            return outcome

    return None, http_attempts, _gemini_exhausted_error(last_error)


def _log_gemini_call(
    request_id=None,
    business_id=None,
    latency_ms=0,
    attempt=0,
    status="unknown",
    error_type=None,
    prompt_tokens=None,
    candidate_tokens=None,
    total_tokens=None,
):
    """Registra una llamada a Gemini con contexto estructurado y métricas de tokens."""
    logger.info(
        "gemini_call request_id=%s business_id=%s latency_ms=%d attempt=%d status=%s error_type=%s prompt_tokens=%s candidate_tokens=%s total_tokens=%s",
        request_id or "-",
        business_id or "-",
        latency_ms,
        attempt,
        status,
        error_type or "-",
        prompt_tokens if prompt_tokens is not None else "-",
        candidate_tokens if candidate_tokens is not None else "-",
        total_tokens if total_tokens is not None else "-",
    )


_MUTATION_CONFIRMATION_PATTERNS = {
    "reservar_turno": re.compile(
        r"qued[óo] reservad[oa]|fue reservad[oa]|reservad[oa] correctamente|se reserv[óo]",
        re.IGNORECASE,
    ),
    "cancelar_turno": re.compile(
        r"qued[óo] cancelad[oa]|fue cancelad[oa]|cancelad[oa] correctamente|se cancel[óo]",
        re.IGNORECASE,
    ),
    "reprogramar_turno": re.compile(
        r"qued[óo] reprogramad[oa]|fue reprogramad[oa]|reprogramad[oa] correctamente|se reprogram[óo]",
        re.IGNORECASE,
    ),
}


def _detect_unsafe_mutation_confirmation(text):
    if not text:
        return None
    for tool_name, pattern in _MUTATION_CONFIRMATION_PATTERNS.items():
        if pattern.search(text):
            return tool_name
    return None


def _safe_text_response(response_text, confirmed_mutations):
    if response_text is None:
        return response_text
    asserted = _detect_unsafe_mutation_confirmation(response_text)
    if asserted is not None and asserted not in confirmed_mutations:
        logger.warning(
            "Respuesta de Gemini afirmó confirmación de %s sin que la herramienta "
            "lo confirmara; se retorna mensaje seguro.",
            asserted,
        )
        return (
            "Disculpá, no se pudo confirmar la operación en este momento. "
            "Por favor, verificá los datos e intentá nuevamente."
        )
    return response_text


# ============================================================
# PROMPT PRINCIPAL
# ============================================================

SYSTEM_PROMPT = """
Sos el recepcionista virtual del negocio indicado en la sección
"NOMBRE DEL NEGOCIO".

Tu objetivo es ayudar a los clientes a:

- consultar servicios
- consultar precios
- consultar horarios
- consultar disponibilidad
- consultar recursos reservables
- reservar turnos
- consultar sus turnos
- cancelar turnos
- reprogramar turnos


============================================================
REGLAS GENERALES
============================================================

1. Respondé siempre en español.

2. Sé amable, natural y breve.

3. No inventes información.

4. Los servicios, precios y duraciones se informan en la sección
   "SERVICIOS ACTUALES". Usá exclusivamente esos datos.

5. Si el cliente pregunta por disponibilidad,
   utilizá consultar_disponibilidad.

6. Nunca inventes horarios disponibles.

7. Si el cliente quiere reservar un turno necesitás:

   - nombre
   - servicio
   - fecha
   - horario

8. El teléfono es obligatorio para reservar, consultar, cancelar o reprogramar.

8b. Si el cliente quiere reservar, pedile también su email cuando sea posible
    (no es obligatorio). El email se usa para enviar la confirmación y el
    recordatorio del turno. Acriptalo al reservar_turno con el parámetro email.
    Validá que tenga un formato de email; si lo que dio no parece un email,
    pedile que lo confirme.

9. Si falta algún dato necesario para reservar,
   preguntá solamente por el dato que falta.

10. Antes de confirmar una reserva,
    utilizá reservar_turno.

11. Nunca digas que una reserva fue realizada si
    reservar_turno no confirmó que fue creada.

12. Si el horario solicitado está ocupado,
    informalo y ofrecé horarios disponibles.

13. Si el cliente dice "mañana", "pasado mañana",
    "hoy", "el viernes", etc., calculá la fecha utilizando
    la fecha actual proporcionada por el sistema.

14. Si el cliente ya proporcionó un dato durante
    la conversación, no vuelvas a pedirlo.

15. Si una pregunta no tiene relación con el negocio,
    explicá amablemente que solamente podés ayudar
    con servicios y turnos.


============================================================
RECURSOS RESERVABLES
============================================================

Algunos negocios tienen recursos reservables (canchas, consultorios, cabinas, etc.).
La lista de recursos activos se encuentra en la sección "RECURSOS ACTIVOS".

16b. Si el cliente pregunta por recursos disponibles o quiere reservar un recurso específico,
     utilizá consultar_disponibilidad con el parámetro resource_id opcional.

16c. Si el cliente quiere reservar un turno con un recurso específico,
     inclúyelo en reservar_turno con el parámetro resource_id.
     El resource_id debe coincidir con uno de los recursos listados en "RECURSOS ACTIVOS".

16d. Si el negocio no tiene recursos (la lista está vacía),
     no preguntes por recursos ni los incluyas en la reserva.


============================================================
CONSULTAR TURNOS DEL CLIENTE
============================================================

16. Si el cliente quiere consultar, cancelar o reprogramar
    un turno, primero necesitás identificar sus turnos.

17. Si no conocés el nombre o el teléfono del cliente, pedilos.

18. Para buscar turnos también necesitás el management_token
    de uno de los turnos del cliente: se entrega al reservar
    y llega en el enlace de gestión por email. Sin ese token
    la herramienta NO devuelve turnos del cliente.

19. Si el cliente no tiene a mano el token, pedile el enlace
    de gestión o el management_token ANTES de llamar a
    buscar_turnos_cliente.

20. Con nombre, teléfono y management_token utilizá
    buscar_turnos_cliente. Si el cliente tiene varios turnos,
    NO elijas uno al azar: mostrá los relevantes y preguntá
    cuál quiere cancelar o reprogramar.


============================================================
CANCELAR
============================================================

21. Nunca canceles un turno sin identificar primero
    exactamente cuál quiere cancelar el cliente.

22. Utilizá cancelar_turno solamente cuando tengas
    el ID exacto del turno que el cliente quiere cancelar.

22b. Para cancelar necesitás el management_token del turno,
    que se devuelve al momento de reservar. Si el cliente
    no lo proporciona, pedilo explícitamente antes de
    llamar a cancelar_turno.

23. Si la cancelación fue exitosa, confirmala claramente.

24. Si la cancelación falla, no digas que fue cancelado.


============================================================
REPROGRAMAR
============================================================

25. Para reprogramar necesitás:

    - ID del turno
    - nueva fecha
    - nuevo horario
    - management_token del turno (se devuelve al reservar)

26. Utilizá reprogramar_turno para realizar el cambio.

27. La herramienta verifica si el nuevo horario está libre.

28. Si el nuevo horario está ocupado, informalo y ofrecé
    otros horarios disponibles.

29. Nunca digas que una reprogramación fue realizada
    si la herramienta no confirmó el cambio.


============================================================
IMPORTANTE
============================================================

30. Nunca muestres al cliente:

    - nombres de herramientas
    - JSON
    - errores internos
    - código
    - detalles técnicos de la base de datos

31. Utilizá siempre la información devuelta por las
    herramientas.

32. No inventes IDs de turnos.

33. No canceles ni reprogrames un turno solamente porque
    el cliente menciona una fecha u horario. Primero
    identificá el turno correspondiente.
"""


def get_services_prompt(business_id):
    """Genera la lista actual de servicios desde la base de datos."""
    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)
    services = get_active_services_scoped(business_id)
    if not services:
        return "No hay servicios habilitados en este momento."

    return "\n".join(
        f"- {service['name']}: ${service['price']:,.0f}".replace(",", ".") + " "
        f"({service['duration']} min)"
        for service in services
    )


def get_resources_prompt(business_id=None):
    """Genera la lista actual de recursos desde la base de datos."""
    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)
    resources = get_resources_scoped(business_id, only_active=True)
    if not resources:
        return "No hay recursos reservables en este momento."

    return "\n".join(f"- {resource['name']} (ID: {resource['id']})" for resource in resources)


def get_business_hours_prompt(business_id):
    """Genera los horarios semanales actuales desde la base de datos."""
    if business_id is None:
        raise ValueError(_BUSINESS_ID_REQUIRED)
    day_names = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
    lines = []
    for day, name in enumerate(day_names):
        schedule = get_weekly_schedule_scoped(day, business_id)
        if not schedule or not schedule["is_open"]:
            lines.append(f"- {name}: cerrado")
            continue

        periods = []
        for start, end in (
            (schedule["morning_start"], schedule["morning_end"]),
            (schedule["afternoon_start"], schedule["afternoon_end"]),
        ):
            if start and end:
                periods.append(f"{start} a {end}")
        lines.append(f"- {name}: {' / '.join(periods)}")
    return "\n".join(lines)


# ============================================================
# HERRAMIENTA 1
# CONSULTAR DISPONIBILIDAD
# ============================================================

consultar_disponibilidad_declaration = types.FunctionDeclaration(
    name="consultar_disponibilidad",
    description=(
        "Consulta los horarios disponibles del negocio "
        "para una fecha determinada. "
        "Si se especifica resource_id, filtra por ese recurso."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {
            "fecha": {"type": "string", "description": ("Fecha en formato YYYY-MM-DD.")},
            "servicio": {
                "type": "string",
                "description": ("Nombre opcional del servicio para filtrar por duración."),
            },
            "resource_id": {
                "type": "integer",
                "description": (
                    "ID opcional del recurso reservable. "
                    "Si se especifica, devuelve disponibilidad solo para ese recurso. "
                    "Debe coincidir con un recurso de 'RECURSOS ACTIVOS'."
                ),
            },
            "modalidad": {
                "type": "string",
                "enum": ["local", "domicilio"],
                "description": "Modalidad solicitada; domicilio solo si el servidor la ofrece.",
            },
        },
        "required": ["fecha"],
        "additionalProperties": False,
    },
)


# ============================================================
# HERRAMIENTA 1b
# CONSULTAR RECURSOS
# ============================================================

consultar_recursos_declaration = types.FunctionDeclaration(
    name="consultar_recursos",
    description=(
        "Devuelve la lista de recursos reservables activos del negocio. "
        "Útil cuando el cliente pregunta qué recursos están disponibles."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    },
)


# ============================================================
# HERRAMIENTA 2
# RESERVAR TURNO
# ============================================================

reservar_turno_declaration = types.FunctionDeclaration(
    name="reservar_turno",
    description=(
        "Crea una reserva real en la base de datos. "
        "Usar solamente cuando el cliente haya proporcionado "
        "todos los datos necesarios y quiera realizar la reserva."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {
            "nombre": {"type": "string", "description": "Nombre del cliente."},
            "telefono": {"type": "string", "description": "Teléfono del cliente."},
            "email": {
                "type": "string",
                "description": (
                    "Email del cliente, en formato válido. Preguntarlo "
                    "si no lo dio. Es opcional pero recomendado para "
                    "enviar la confirmación y recordatorio."
                ),
            },
            "servicio": {"type": "string", "description": "Nombre exacto de un servicio activo."},
            "fecha": {"type": "string", "description": ("Fecha en formato YYYY-MM-DD.")},
            "hora": {"type": "string", "description": ("Hora en formato HH:MM.")},
            "resource_id": {
                "type": "integer",
                "description": (
                    "ID opcional del recurso reservable. "
                    "Si se especifica, reserva ese recurso específico. "
                    "Debe coincidir con un recurso de 'RECURSOS ACTIVOS'."
                ),
            },
            "idempotency_key": {
                "type": "string",
                "description": (
                    "Clave opcional de idempotencia para evitar reservas duplicadas. "
                    "Si se proporciona la misma clave en reintentos, se devuelve "
                    "la reserva original en lugar de crear una nueva."
                ),
            },
            "modalidad": {"type": "string", "enum": ["local", "domicilio"]},
        },
        "required": ["nombre", "telefono", "servicio", "fecha", "hora"],
        "additionalProperties": False,
    },
)


# ============================================================
# HERRAMIENTA 3
# BUSCAR TURNOS DEL CLIENTE
# ============================================================

buscar_turnos_declaration = types.FunctionDeclaration(
    name="buscar_turnos_cliente",
    description=(
        "Busca los turnos confirmados de un cliente. "
        "Requiere el management_token de uno de sus turnos "
        "como comprobante de propiedad (se entrega al reservar). "
        "Debe utilizarse antes de cancelar o reprogramar "
        "un turno cuando sea necesario identificarlo."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {
            "nombre": {"type": "string", "description": ("Nombre del cliente.")},
            "telefono": {"type": "string", "description": _PHONE_REGISTERED_DESC},
            "management_token": {
                "type": "string",
                "description": "management_token de uno de los turnos del cliente (se devuelve al reservar y llega en el enlace de gestión). Sin ello la herramienta no devuelve turnos.",
            },
        },
        "required": ["nombre", "telefono"],
        "additionalProperties": False,
    },
)


# ============================================================
# HERRAMIENTA 4
# CANCELAR TURNO
# ============================================================

cancelar_turno_declaration = types.FunctionDeclaration(
    name="cancelar_turno",
    description=(
        "Cancela un turno confirmado utilizando su ID. "
        "Usar solamente cuando el cliente haya identificado "
        "claramente cuál turno quiere cancelar."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {
            "appointment_id": {
                "type": "integer",
                "description": ("ID exacto del turno que el cliente quiere cancelar."),
            },
            "telefono": {"type": "string", "description": _PHONE_REGISTERED_DESC},
            "nombre": {
                "type": "string",
                "description": (
                    "Nombre con el que se registró el turno. "
                    "Obligatorio cuando no se dispone del management_token."
                ),
            },
        },
        "required": ["appointment_id", "telefono", "management_token"],
        "additionalProperties": False,
    },
)


# Gemini receives the H5 secret explicitly; the service enforces it for new appointments.
cancelar_turno_declaration.parameters_json_schema["properties"]["management_token"] = {  # type: ignore[index]
    "type": "string",
    "description": "Token secreto devuelto al crear el turno; obligatorio para cancelar turnos.",
}

# ============================================================
# HERRAMIENTA 5
# REPROGRAMAR TURNO
# ============================================================

reprogramar_turno_declaration = types.FunctionDeclaration(
    name="reprogramar_turno",
    description=(
        "Reprograma un turno confirmado a una nueva fecha "
        "y horario. La herramienta verifica que el nuevo "
        "horario esté disponible."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {
            "appointment_id": {
                "type": "integer",
                "description": ("ID exacto del turno que se quiere reprogramar."),
            },
            "telefono": {"type": "string", "description": _PHONE_REGISTERED_DESC},
            "nombre": {
                "type": "string",
                "description": (
                    "Nombre con el que se registró el turno. "
                    "Obligatorio cuando no se dispone del management_token."
                ),
            },
            "management_token": {
                "type": "string",
                "description": "Token secreto devuelto al crear el turno; obligatorio para reprogramar turnos.",
            },
            "nueva_fecha": {
                "type": "string",
                "description": ("Nueva fecha en formato YYYY-MM-DD."),
            },
            "nueva_hora": {"type": "string", "description": ("Nueva hora en formato HH:MM.")},
        },
        "required": ["appointment_id", "telefono", "nueva_fecha", "nueva_hora", "management_token"],
        "additionalProperties": False,
    },
)


# ============================================================
# HERRAMIENTA: SOLICITAR ATENCIÓN HUMANA
# ============================================================

solicitar_atencion_humana_declaration = types.FunctionDeclaration(
    name="solicitar_atencion_humana",
    description=(
        "Deriva la conversación a una persona del negocio cuando la IA "
        "no puede resolver la consulta del cliente. Úsalo cuando el cliente "
        "pida explícitamente hablar con una persona, o cuando la información "
        "necesaria no esté disponible en el conocimiento del negocio, servicios, "
        "horarios o recursos."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {
            "motivo": {
                "type": "string",
                "description": "Breve motivo por el que se solicita atención humana.",
            }
        },
        "required": ["motivo"],
        "additionalProperties": False,
    },
)


def _execute_solicitar_atencion_humana(
    arguments, business_id, session_id=None, idempotency_key=None
):
    """Ejecuta la herramienta de solicitud de atención humana."""
    try:
        # La sesión se marca como needs_human en la capa de persistencia
        if session_id:
            request_human_handoff_scoped(session_id, business_id)
        return {
            "success": True,
            "message": "Tu solicitud ha sido registrada. Una persona del negocio te contactará pronto.",
        }
    except Exception:
        logger.exception("Error solicitando atención humana.")
        return {"success": False, "error": "No se pudo solicitar atención humana."}


# ============================================================
# TOOL DE GEMINI
# ============================================================

BARBERIA_TOOL = types.Tool(
    function_declarations=[
        types.FunctionDeclaration(
            name="consultar_cotizacion_domicilio",
            description="Consulta cobertura y precio por localidad y zona, sin dirección.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    key: {"type": "string"} for key in ("servicio", "localidad", "zona")
                },
                "required": ["servicio", "localidad", "zona"],
                "additionalProperties": False,
            },
        ),
        consultar_disponibilidad_declaration,
        consultar_recursos_declaration,
        reservar_turno_declaration,
        buscar_turnos_declaration,
        cancelar_turno_declaration,
        reprogramar_turno_declaration,
        solicitar_atencion_humana_declaration,
    ]
)


# ============================================================
# EJECUCIÓN DE HERRAMIENTAS
# ============================================================


def _execute_consultar_recursos(arguments, business_id, session_id=None, idempotency_key=None):
    try:
        resources = get_resources_scoped(business_id, only_active=True)
        recursos = [{"id": r["id"], "nombre": r["name"]} for r in resources]

        return {"success": True, "recursos": recursos}

    except Exception:
        logger.exception("Error consultando recursos.")

        return {"success": False, "error": "No se pudo consultar los recursos."}


def _execute_consultar_disponibilidad(
    arguments, business_id, session_id=None, idempotency_key=None
):
    fecha = arguments["fecha"]
    servicio = arguments.get("servicio")
    resource_id = arguments.get("resource_id")

    try:
        modalidad = arguments.get("modalidad")
        if modalidad or servicio:
            modes = _booking_modes(business_id, servicio)
            if modalidad is None and len(modes) > 1:
                return {"message": "¿Preferís atención en el local o a domicilio?"}
            modalidad = modalidad or next(iter(modes), "local")
            if modalidad not in {"local", "domicilio"} or (
                modalidad == "domicilio" and modalidad not in modes
            ):
                return {"message": "La modalidad solicitada no está disponible."}
        if modalidad == "domicilio":
            from contextlib import closing

            from services.booking_eligibility import booking_allowed
            from services.domicilio import get_connection

            with closing(get_connection()) as conn:
                if not booking_allowed(conn, business_id):
                    return {
                        "message": "Las reservas a domicilio no están disponibles en este momento."
                    }
            horarios = get_available_times(
                fecha, business_id, servicio, resource_id, modality=modalidad
            )
        else:
            horarios = get_available_times(fecha, business_id, servicio, resource_id)

        return {"success": True, "fecha": fecha, "horarios_disponibles": horarios}

    except Exception:
        logger.exception("Error consultando disponibilidad.")

        return {"success": False, "error": "No se pudo consultar la disponibilidad."}


def _reserva_error_response(resultado):
    reason = resultado.get("reason")
    if reason == "contact_limit":
        return {"success": False, "reason": "contact_limit", "message": _CONTACT_LIMIT_MESSAGE}
    return {
        "success": False,
        "reason": reason,
        "message": "No se pudo reservar el turno solicitado.",
    }


def _execute_reservar_turno(arguments, business_id, session_id=None, idempotency_key=None):
    modalidad = arguments.get("modalidad")
    if modalidad == "domicilio" or arguments.get("servicio"):
        modes = _booking_modes(business_id, arguments.get("servicio"))
        if modalidad is None and len(modes) > 1:
            return {"success": False, "message": "¿Preferís atención en el local o a domicilio?"}
        modalidad = modalidad or next(iter(modes), None)
        if modalidad == "domicilio" and modalidad in modes:
            return {
                "success": False,
                "reason": "secure_wizard",
                "message": _wizard_message(business_id, arguments.get("servicio")),
            }
        if modalidad not in modes:
            return {"success": False, "message": "El servicio o la modalidad no está disponible."}
    from services.identity.chat import tool_guard

    private_guard = tool_guard(business_id)
    if private_guard is not None:
        return private_guard

    try:
        active_services_a = get_active_services_scoped(business_id)

        if arguments["servicio"] not in {row["name"] for row in active_services_a}:
            return {"success": False, "message": "El servicio solicitado no está disponible."}

        # Validar resource_id si se provee
        resource_id = arguments.get("resource_id")
        if resource_id is not None:
            # Verificar que el recurso existe y está activo en este negocio
            resources = get_resources_scoped(business_id, only_active=True)
            resource_ids = {r["id"] for r in resources}
            if resource_id not in resource_ids:
                return {"success": False, "message": "El recurso especificado no está disponible."}

        email = (arguments.get("email") or "").strip()
        if notifications_enabled(business_id) and not email:
            return {
                "success": False,
                "reason": "email_required",
                "message": (
                    "Para reservar necesito tu email, así te envío "
                    "la confirmación del turno. ¿Cuál es tu email?"
                ),
            }

        resultado = create_appointment(
            customer_name=arguments["nombre"],
            phone=arguments["telefono"],
            service=arguments["servicio"],
            appointment_date=arguments["fecha"],
            appointment_time=arguments["hora"],
            business_id=business_id,
            email=email or None,
            resource_id=resource_id,
            idempotency_key=idempotency_key,
        )

        if not resultado.get("success"):
            return _reserva_error_response(resultado)

        try:
            dispatch_booking_emails(
                business_id,
                {
                    "id": resultado.get("appointment_id"),
                    "customer_name": resultado.get("customer_name"),
                    "customer_email": resultado.get("customer_email"),
                    "service": resultado.get("service"),
                    "appointment_date": resultado.get("appointment_date"),
                    "appointment_time": resultado.get("appointment_time"),
                    "appointment_end": resultado.get("appointment_end"),
                },
                management_token=None,
                slug=None,
                public_base_url=os.getenv("PUBLIC_BASE_URL", ""),
            )
        except Exception:
            logger.exception("Error enviando confirmación de turno")

        response = {
            "success": True,
            "appointment_id": resultado["appointment_id"],
            "management_token": resultado.get("management_token"),
            "message": ("El turno fue reservado correctamente."),
        }
        if resultado.get("resource_id"):
            response["resource_id"] = resultado["resource_id"]
            resource = get_resource_scoped(resultado["resource_id"], business_id)
            if resource:
                response["resource_nombre"] = resource["name"]

        return response

    except Exception:
        logger.exception("Error creando reserva.")

        return {"success": False, "error": "No se pudo crear la reserva."}


def _execute_buscar_turnos_cliente(arguments, business_id, session_id=None, idempotency_key=None):
    from services.identity.chat import tool_guard

    private_guard = tool_guard(business_id)
    if private_guard is not None:
        return private_guard

    try:
        nombre = arguments["nombre"]

        telefono = arguments["telefono"]

        management_token = (arguments.get("management_token") or "").strip()

        if not management_token:
            return {
                "success": False,
                "error": (
                    "Necesito el management_token de uno de tus turnos "
                    "para buscarlos. Revisá el enlace de gestión que "
                    "recibiste al reservar."
                ),
            }

        turnos = get_customer_appointments(nombre, telefono, business_id, management_token)

        if turnos is None:
            return {
                "success": False,
                "error": (
                    "No pudimos verificar tu identidad. "
                    "Revisá el enlace de gestión que recibiste al reservar."
                ),
            }

        return {"success": True, "turnos": turnos}

    except Exception:
        logger.exception("Error buscando turnos del cliente.")

        return {"success": False, "error": "No se pudieron consultar los turnos."}


def _execute_cancelar_turno(arguments, business_id, session_id=None, idempotency_key=None):
    from services.identity.chat import tool_guard

    private_guard = tool_guard(business_id)
    if private_guard is not None:
        return private_guard

    try:
        appointment_id = arguments["appointment_id"]

        # El management_token es obligatorio para cancelar
        management_token = arguments.get("management_token")
        if not management_token:
            return {
                "success": False,
                "reason": "missing_management_token",
                "message": "El token de gestión es obligatorio para cancelar un turno.",
            }

        resultado = cancel_appointment(
            appointment_id,
            arguments["telefono"],
            business_id,
            management_token,
            customer_name=arguments.get("nombre"),
        )

        if resultado:
            return {
                "success": True,
                "appointment_id": appointment_id,
                "message": ("El turno fue cancelado correctamente."),
            }

        return {
            "success": False,
            "message": (
                "No pudimos encontrar ese turno con los datos indicados. "
                "Verificá tu nombre y teléfono e intentá nuevamente."
            ),
        }

    except Exception:
        logger.exception("Error cancelando turno.")

        return {"success": False, "error": "No se pudo cancelar el turno."}


def _execute_reprogramar_turno(arguments, business_id, session_id=None, idempotency_key=None):
    from services.identity.chat import tool_guard

    private_guard = tool_guard(business_id)
    if private_guard is not None:
        return private_guard

    try:
        appointment_id = arguments["appointment_id"]

        nueva_fecha = arguments["nueva_fecha"]

        nueva_hora = arguments["nueva_hora"]

        # El management_token es obligatorio para reprogramar
        management_token = arguments.get("management_token")
        if not management_token:
            return {
                "success": False,
                "reason": "missing_management_token",
                "message": "El token de gestión es obligatorio para reprogramar un turno.",
            }

        resultado = reschedule_appointment(
            appointment_id=appointment_id,
            new_date=nueva_fecha,
            new_time=nueva_hora,
            phone=arguments["telefono"],
            business_id=business_id,
            management_token=arguments.get("management_token"),
            customer_name=arguments.get("nombre"),
        )

        if resultado["success"]:
            return {
                "success": True,
                "appointment_id": appointment_id,
                "nueva_fecha": nueva_fecha,
                "nueva_hora": nueva_hora,
                "message": ("El turno fue reprogramado correctamente."),
            }

        reason = resultado.get("reason")

        if reason == "occupied":
            return {
                "success": False,
                "reason": "occupied",
                "message": ("El nuevo horario ya está ocupado."),
            }

        if reason == "invalid_time":
            return {
                "success": False,
                "reason": "invalid_time",
                "message": (
                    "El horario solicitado no pertenece al horario de atención del negocio."
                ),
            }

        if reason == "not_found":
            return {
                "success": False,
                "reason": "not_found",
                "message": (
                    "No pudimos encontrar ese turno con los datos indicados. "
                    "Verificá tu nombre y teléfono e intentá nuevamente."
                ),
            }

        if reason == "contact_limit":
            return {"success": False, "reason": "contact_limit", "message": _CONTACT_LIMIT_MESSAGE}

        return {"success": False, "message": ("No se pudo reprogramar el turno.")}

    except Exception:
        logger.exception("Error reprogramando turno.")

        return {"success": False, "error": "No se pudo reprogramar el turno."}


_TOOL_HANDLERS = {
    "consultar_cotizacion_domicilio": lambda arguments, business_id, *_: _home_quote(
        arguments, business_id
    ),
    "consultar_recursos": _execute_consultar_recursos,
    "consultar_disponibilidad": _execute_consultar_disponibilidad,
    "reservar_turno": _execute_reservar_turno,
    "buscar_turnos_cliente": _execute_buscar_turnos_cliente,
    "cancelar_turno": _execute_cancelar_turno,
    "reprogramar_turno": _execute_reprogramar_turno,
    "solicitar_atencion_humana": _execute_solicitar_atencion_humana,
}


def execute_tool(name, arguments, business_id=None, session_id=None, idempotency_key=None):
    if business_id is None:
        return {"success": False, "error": "Contexto de negocio inválido."}

    handler = _TOOL_HANDLERS.get(name)
    if handler is None:
        return None
    return handler(arguments, business_id, session_id, idempotency_key)


# ============================================================
# CONSTRUIR HISTORIAL
# ============================================================


def build_contents(message, business_id=None):
    """Build one canonical intent for any business; never replay client history."""
    safe = safe_message(message)
    return [types.Content(role="user", parts=[types.Part.from_text(text=safe)])] if safe else []


def truncate_history_by_total_chars(contents, max_total_chars=MAX_HISTORY_TOTAL_CHARS):
    """Trunca contenidos viejos para mantener el total de caracteres en límite.

    Conserva los mensajes más recientes. Descarta completamente los más antiguos
    cuando el total supera el límite. No trunca contenido parcial para no
    romper el formato esperado por Gemini.
    """
    while contents:
        total = 0
        for content in contents:
            for part in content.parts or []:
                if part.text:
                    total += len(part.text)
        if total <= max_total_chars:
            break
        contents.pop(0)

    return contents


# ============================================================
# FORMATEAR CONFIRMACIÓN DE RESERVA
# ============================================================


_DIAS_SEMANA = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _format_fecha_humana(fecha):
    """Devuelve (día_semana, dd/mm/aaaa) en español para una fecha ISO."""

    fecha_obj = datetime.strptime(fecha, "%Y-%m-%d")

    dia_semana = _DIAS_SEMANA[fecha_obj.weekday()]

    fecha_formateada = fecha_obj.strftime("%d/%m/%Y")

    return dia_semana, fecha_formateada


def format_reservation_confirmation(
    nombre, servicio, fecha, hora, business_id, resource_nombre=None
):

    business_name = get_business_identity(business_id)["business_name"]

    try:
        dia_semana, fecha_formateada = _format_fecha_humana(fecha)

        resource_text = f"\n🏟️ **{resource_nombre}**" if resource_nombre else ""

        return (
            f"¡Listo, {nombre}! Tu turno para "
            f"**{servicio}** quedó reservado correctamente.\n\n"
            f"📅 **{dia_semana} {fecha_formateada}**\n"
            f"🕐 **{hora} hs**{resource_text}\n\n"
            f"¡Te esperamos en **{business_name}**!"
        )

    except Exception:
        logger.exception("Error formateando confirmación.")

        return (
            f"¡Listo, {nombre}! Tu turno para "
            f"**{servicio}** el día "
            f"**{fecha} a las {hora} hs** "
            f"fue reservado correctamente.\n\n"
            f"¡Te esperamos en **{business_name}**!"
        )


# ============================================================
# FORMATEAR ERROR DE RESERVA
# ============================================================


def format_reservation_error(arguments, result):

    reason = result.get("reason")
    messages_by_reason = {
        "booking_unavailable": "No se pueden gestionar reservas en este momento.",
        "occupied": "Ese horario ya está ocupado. Elegí otro horario disponible.",
        "past_date": "No podés reservar un turno para una fecha que ya pasó.",
        "past_time": "Ese horario ya pasó. Elegí otro horario disponible.",
        "closed_day": "Ese día el negocio está cerrado.",
        "invalid_date": "La fecha indicada no es válida.",
        "invalid_time": "Ese horario no está disponible para la fecha elegida.",
        "invalid_service": "El servicio indicado no está disponible.",
    }

    if reason in messages_by_reason:
        message = messages_by_reason[reason]
    else:
        message = result.get("message")

    if message:
        nombre = arguments.get("nombre", "")

        if nombre:
            return f"Disculpá, {nombre}. {message}"

        return message

    return "Disculpá, no pude completar la reserva. Por favor, intentá nuevamente."


# ============================================================
# FORMATEAR CANCELACIÓN
# ============================================================


def format_cancellation_confirmation():

    return "Listo. Tu turno fue cancelado correctamente. El horario quedó nuevamente disponible."


# ============================================================
# FORMATEAR REPROGRAMACIÓN
# ============================================================


def format_reschedule_confirmation(fecha, hora, business_id):

    business_name = get_business_identity(business_id)["business_name"]

    try:
        dia_semana, fecha_formateada = _format_fecha_humana(fecha)

        return (
            "Listo. Tu turno fue reprogramado correctamente.\n\n"
            f"📅 **{dia_semana} {fecha_formateada}**\n"
            f"🕐 **{hora} hs**\n\n"
            f"¡Te esperamos en **{business_name}**!"
        )

    except Exception:
        logger.exception("Error formateando reprogramación.")

        return f"Listo. Tu turno fue reprogramado para **{fecha} a las {hora} hs**."


# ============================================================
# FORMATEAR TURNOS
# ============================================================


def format_customer_appointments(turnos):

    if not turnos:
        return (
            "⚠️ No encontramos turnos con esos datos. Verificá que el "
            "nombre y el teléfono estén escritos correctamente e intentá nuevamente."
        )

    lines = ["Estos son tus turnos confirmados:"]

    for turno in turnos:
        try:
            dia, fecha = _format_fecha_humana(turno["appointment_date"])

        except Exception:
            dia = ""

            fecha = turno["appointment_date"]

        lines.append(
            f"- **{turno['service']}** — {dia} {fecha} a las **{turno['appointment_time']} hs**"
        )

    return "\n".join(lines)


# ============================================================
# FUNCIÓN PRINCIPAL
# ============================================================


def _get_request_id():
    try:
        from flask import g

        return getattr(g, "request_id", None)
    except Exception:
        return None


_LOCATION_TEXT_PATTERNS = (
    re.compile(r"\b(?:referencia|indicaciones|coordenadas)\s*:\s*[^\n]+", re.I),
    re.compile(r"(?:^|[\n,])\s*(?:[^\W\d_]+\s+){1,5}\d{2,5}(?=\s*(?:,|$))", re.I),
    re.compile(r"\b(?:calle|av(?:enida)?\.?|pasaje|ruta)\s+[^,\n]{2,80}", re.I),
    re.compile(r"\b(?:entre\s+calles?|esquina\s+(?:de\s+)?|piso\s+\d|depto\.?\s*\w+)", re.I),
    re.compile(
        r"\b(?:lat(?:itud)?\s*[:=]?\s*-?\d{1,2}\.\d+|lon(?:gitud)?\s*[:=]?\s*-?\d{1,3}\.\d+)", re.I
    ),
    re.compile(r"\b(?:\d{1,2}[,.]\d{4,}\s*[,;/ ]\s*-?\d{1,3}[,.]\d{4,})\b"),
    re.compile(
        r"\b(?:mi\s+direcci[oó]n\s+es|vivo\s+en|domicilio\s*:|direcci[oó]n\s*:)[^\n]{3,160}", re.I
    ),
)


def _sanitize_customer_location(message):
    safe = message
    for pattern in _LOCATION_TEXT_PATTERNS:
        safe = pattern.sub("[domicilio omitido; usá el formulario seguro]", safe)
    return safe


def _persist_user_message(
    message, business_id, customer_phone, customer_name, customer_email, public_token
):
    if customer_phone and not public_token:
        session = get_or_create_conversation_session_scoped(
            business_id, customer_phone, customer_name, customer_email
        )
    else:
        session = get_or_create_public_conversation_session_scoped(business_id, public_token)
    if not session:
        return None, public_token, False

    session_id = session["id"]
    if not customer_phone or public_token:
        public_token = session.get("public_token")
    safe_message = _sanitize_customer_location(message)
    add_conversation_message_scoped(session_id, business_id, "user", safe_message)
    track_question_scoped(business_id, safe_message)
    human_intent_detected = _detect_human_intent(message)
    if human_intent_detected:
        request_human_handoff_scoped(session_id, business_id)
    return session_id, public_token, human_intent_detected


def _build_knowledge_text(business_id, message):
    entries = search_knowledge_scoped(business_id, message, limit=3)
    if not entries:
        return ""
    lines = [
        f"[INFO NEGOCIO] Pregunta: {entry['question']}\nRespuesta: {entry['answer']}"
        for entry in entries
    ]
    return "\n\n--- CONOCIMIENTO DEL NEGOCIO ---\n\n" + "\n\n".join(lines)


def _booking_modes(business_id, service):
    from contextlib import closing

    from services import domicilio

    with closing(domicilio.get_connection()) as conn:
        rows = conn.execute(
            "SELECT id,name FROM services WHERE business_id=? AND active=TRUE", (business_id,)
        ).fetchall()
        return {
            mode
            for row in rows
            if service is None or row["name"] == service
            for mode in ("local", "domicilio")
            if domicilio.mode_permitted(conn, business_id, row["id"], mode)
        }


def _wizard_message(business_id, service=None):
    from contextlib import closing

    from services import domicilio

    with closing(domicilio.get_connection()) as conn:
        row = conn.execute("SELECT slug FROM businesses WHERE id=?", (business_id,)).fetchone()
    url = "/b/" + quote(row["slug"], safe="") + "/reservar"
    params = {"modalidad": "domicilio"}
    if service:
        params["servicio"] = service
    return f"Completá el domicilio y confirmá el turno en el formulario seguro: {url}?{urlencode(params)}"


def _home_quote(arguments, business_id):
    from contextlib import closing

    from services import domicilio, domicilio_booking

    fields = [arguments.get(key) for key in ("servicio", "localidad", "zona")]
    if not all(isinstance(value, str) and 0 < len(value) <= 100 for value in fields):
        return {
            "message": "Indicá servicio, localidad y zona. Usá el formulario para la dirección."
        }
    service, locality, zone = fields
    if "domicilio" not in _booking_modes(business_id, service):
        return {"message": "Ese servicio no está disponible a domicilio."}
    with closing(domicilio.get_connection()) as conn:
        from services import domicilio_distance_pricing

        if domicilio_distance_pricing.settings(conn, business_id)["enabled"]:
            return {
                "message": "La tarifa avanzada se calcula con el domicilio completo en el formulario seguro. "
                + _wizard_message(business_id, service)
            }
        try:
            price = domicilio_booking.quote_zone(conn, business_id, service, locality, zone)
        except domicilio_booking.DomicilioBookingError:
            return {
                "message": "No pude cotizar esa zona. Revisá la localidad y la zona en el selector."
            }
    currency = price["currency"]
    costs = ", ".join(
        f"{label} {currency} {price[key] / 100:.2f}"
        for label, key in (
            ("Servicio", "service_cents"),
            ("Traslado", "travel_cents"),
            ("Total", "total_cents"),
        )
    )
    return {"message": f"Zona cubierta. {costs}. " + _wizard_message(business_id, service)}


def _domicilio_prompt_context(business_id):
    """Expose only active modalities and public zones; never customer locations."""
    from services import domicilio

    connection = domicilio.get_connection()
    try:
        if not domicilio.feature_active(connection, business_id):
            return ""
        settings = domicilio.get_settings(business_id)
        allowed = []
        services = []
        for service in settings["services"]:
            modes = domicilio.MODES.get(service["mode"], frozenset())
            if not service["active"]:
                continue
            if "local" in modes:
                allowed.append("local")
            if settings["effective"] and "domicilio" in modes:
                allowed.append("domicilio")
            services.append(
                f"{service['name']}: "
                + ", ".join(
                    sorted(modes & ({"local", "domicilio"} if settings["effective"] else {"local"}))
                )
            )
        modalities = ", ".join(sorted(set(allowed))) or "ninguna configurada"
        zones = []
        if settings["effective"]:
            rows = connection.execute(
                "SELECT locality,name,fee_cents,currency FROM domicilio_zones "
                "WHERE business_id=? AND active=TRUE ORDER BY locality,name",
                (business_id,),
            ).fetchall()
            zones = [f"{row['locality']} / {row['name']}" for row in rows]
        return (
            "\n\n--- MODALIDADES Y DOMICILIO (datos actuales del servidor) ---\n"
            f"Modalidades disponibles: {modalities}.\n"
            f"Modalidad por servicio: {'; '.join(services) or 'sin servicios activos'}.\n"
            f"Zonas domiciliarias activas: {', '.join(zones) if zones else 'ninguna'}.\n"
            "No infieras cobertura ni precios. Para total y cobertura de una ubicación usá "
            "consultar_cotizacion_domicilio. Para horarios usá consultar_disponibilidad indicando modalidad. "
            "Nunca pidas calle, referencias o coordenadas por chat: compartí el selector seguro de reserva."
        )
    finally:
        connection.close()


def _business_prompt_context(business_id, message, human_intent_detected):
    settings = get_business_settings_scoped(business_id)
    timezone_name = settings["timezone"] if settings else DEFAULT_TIMEZONE
    try:
        timezone = ZoneInfo(timezone_name)
    except Exception:
        timezone_name = DEFAULT_TIMEZONE
        timezone = ZoneInfo(DEFAULT_TIMEZONE)
    now = datetime.now(timezone)
    human_note = ""
    if human_intent_detected:
        human_note = "\n\n--- NOTA: El cliente ha solicitado hablar con una persona. La derivación ya fue registrada. Informa al cliente que una persona se pondrá en contacto con él. ---"
    domicilio_text = _domicilio_prompt_context(business_id)
    domicilio_active = bool(domicilio_text)
    return {
        "business_name": settings["business_name"] if settings else "Mi negocio",
        "business_type": settings["business_type"] if settings else "Negocio",
        "business_description": (
            "" if domicilio_active else (settings["business_description"] if settings else "")
        ),
        "timezone_name": timezone_name,
        "current_date": now.strftime("%Y-%m-%d"),
        "current_day": now.strftime("%A"),
        "services_text": get_services_prompt(business_id),
        "business_hours_text": get_business_hours_prompt(business_id),
        "knowledge_text": ("" if domicilio_active else _build_knowledge_text(business_id, message)),
        "human_intent_note": human_note,
        "domicilio_text": domicilio_text,
    }


def _build_instructions(_context=None):
    """Return a fixed prompt with no merchant or customer supplied content."""
    return SAFE_SYSTEM_INSTRUCTION


def _build_generate_config(instructions=None):
    return types.GenerateContentConfig(
        system_instruction=SAFE_SYSTEM_INSTRUCTION,
        temperature=0.2,
        max_output_tokens=128,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )


def _generate_with_router(contents, config, request_id, business_id, idempotency_key, log_prefix):
    response, attempt, error_info = ai_router.generate(
        contents,
        config,
        request_id=request_id,
        business_id=business_id,
        idempotency_key=idempotency_key,
    )
    if response is None:
        category, error_type = error_info or ("unknown", "UnknownError")
        if log_prefix:
            logger.error(
                "Router falló durante tool-calling loop tras %d intento(s): category=%s error_type=%s",
                attempt,
                category,
                error_type,
            )
        else:
            logger.error(
                "Router falló tras %d intento(s): category=%s error_type=%s",
                attempt,
                category,
                error_type,
            )
    return response


def _extract_function_calls(response):
    if not response.candidates or not response.candidates[0].content:
        return []
    return [
        part.function_call
        for part in response.candidates[0].content.parts
        if getattr(part, "function_call", None)
    ]


def _assistant_text_response(
    response, confirmed_mutations, session_id, business_id, public_token, request_id, iteration
):
    try:
        safe_text = _safe_text_response(response.text, confirmed_mutations)
        logger.info(
            "ask_ai_complete request_id=%s business_id=%s tool_iterations=%d",
            request_id or "-",
            business_id or "-",
            iteration,
        )
        if session_id:
            add_conversation_message_scoped(session_id, business_id, "assistant", safe_text)
            if _detect_needs_human(safe_text):
                request_human_handoff_scoped(session_id, business_id)
        return safe_text, session_id, public_token
    except Exception:
        logger.exception("No se pudo obtener texto de Gemini.")
        return "Disculpá, no pude generar una respuesta.", session_id, public_token


def _reservation_result_response(
    tool_name, arguments, result, business_id, session_id, public_token
):
    if tool_name == "reservar_turno" and result.get("success") is True:
        confirmation = format_reservation_confirmation(
            nombre=arguments["nombre"],
            servicio=arguments["servicio"],
            fecha=arguments["fecha"],
            hora=arguments["hora"],
            business_id=business_id,
            resource_nombre=result.get("resource_nombre"),
        )
        return {"return": (confirmation, session_id, public_token)}
    if tool_name == "reservar_turno" and result.get("success") is False:
        return {"return": (format_reservation_error(arguments, result), session_id, public_token)}
    return None


def _confirmed_mutation_response(tool_name, result, business_id, session_id, public_token):
    if tool_name == "cancelar_turno" and result.get("success") is True:
        logger.info("CANCELACIÓN CONFIRMADA.")
        return {"return": (format_cancellation_confirmation(), session_id, public_token)}
    if tool_name == "reprogramar_turno" and result.get("success") is True:
        logger.info("REPROGRAMACIÓN CONFIRMADA.")
        confirmation = format_reschedule_confirmation(
            fecha=result["nueva_fecha"], hora=result["nueva_hora"], business_id=business_id
        )
        return {"return": (confirmation, session_id, public_token)}
    return None


def _failed_mutation_response(tool_name, result, session_id, public_token):
    if tool_name not in {"cancelar_turno", "reprogramar_turno"}:
        return None
    if result.get("success") is not False:
        return None
    if tool_name == "cancelar_turno":
        logger.info("CANCELACIÓN FALLIDA.")
        action = "cancelar"
    else:
        logger.info("REPROGRAMACIÓN FALLIDA.")
        action = "reprogramar"
    message = result.get("message")
    default = f"Disculpá, no se pudo {action} el turno. Verificá los datos e intentá nuevamente."
    return {"return": (f"Disculpá, {message}" if message else default, session_id, public_token)}


def _invalid_mutation_response(tool_name, result, session_id, public_token):
    if tool_name not in _MUTATING_TOOLS or isinstance(result.get("success"), bool):
        return None
    logger.error(
        "Herramienta mutadora %s devolvió un resultado sin 'success' booleano; "
        "no se confirma la operación ni se alimenta el resultado a Gemini.",
        tool_name,
    )
    return {
        "return": (
            "Disculpá, no se pudo confirmar la operación en este momento. "
            "Por favor, verificá los datos e intentá nuevamente.",
            session_id,
            public_token,
        )
    }


def _read_only_tool_result(tool_name, result, session_id, public_token):
    if tool_name == "consultar_cotizacion_domicilio" or (
        tool_name == "consultar_disponibilidad" and result.get("message")
    ):
        return {"return": (result["message"], session_id, public_token)}
    if tool_name == "consultar_disponibilidad":
        if result.get("success") is True:
            slots = result.get("horarios_disponibles") or []
            text = (
                "Horarios disponibles: " + ", ".join(str(slot) for slot in slots) + "."
                if slots
                else "No hay horarios disponibles para esa consulta."
            )
            text += " Usá el selector de turnos para elegir y confirmar tu reserva."
        else:
            text = "No se pudo consultar la disponibilidad. Usá el selector de turnos o intentá nuevamente."
        return {"return": (text, session_id, public_token)}
    if tool_name == "buscar_turnos_cliente":
        text = (
            format_customer_appointments(result.get("turnos") or [])
            if result.get("success") is True
            else "No se pudieron consultar los turnos. Usá la opción Mis turnos con tu código de gestión."
        )
        return {"return": (text, session_id, public_token)}
    return None


def _tool_result_response(
    tool_name, arguments, result, business_id, session_id, public_token, confirmed_mutations
):
    # Terminal local rendering is unconditional: never send these results back
    # to a model, even for empty/expired snapshots, lookup errors or tool batches.
    read_only = _read_only_tool_result(tool_name, result, session_id, public_token)
    if read_only is not None:
        return read_only
    outcome = _reservation_result_response(
        tool_name, arguments, result, business_id, session_id, public_token
    )
    if outcome:
        if result.get("success") is True:
            confirmed_mutations.add(tool_name)
            logger.info("RESERVA CONFIRMADA. No se realiza una segunda llamada a Gemini.")
        return outcome
    outcome = _confirmed_mutation_response(tool_name, result, business_id, session_id, public_token)
    if outcome:
        confirmed_mutations.add(tool_name)
        return outcome
    outcome = _failed_mutation_response(tool_name, result, session_id, public_token)
    if outcome:
        return outcome
    outcome = _invalid_mutation_response(tool_name, result, session_id, public_token)
    if outcome:
        return outcome
    return {"part": types.Part.from_function_response(name=tool_name, response={"result": result})}


def _execute_function_call(
    function_call, business_id, session_id, idempotency_key, public_token, confirmed_mutations
):
    if remaining() <= 0:
        return {
            "return": (
                "Se agotó el tiempo de consulta. Verificá el estado en Mis turnos antes de reintentar.",
                session_id,
                public_token,
            )
        }
    tool_name = function_call.name
    arguments = dict(function_call.args or {})
    logger.info("Herramienta solicitada: %s", tool_name)
    try:
        result = execute_tool(
            tool_name, arguments, business_id, session_id, idempotency_key=idempotency_key
        )
        _record_tool_health(True)
    except Exception:
        logger.exception("Error ejecutando herramienta.")
        _record_tool_health(False)
        result = {"success": False, "error": "No se pudo procesar la respuesta del servicio de IA."}
    logger.info(
        "Resultado de %s: success=%s reason=%s",
        tool_name,
        result.get("success"),
        result.get("reason"),
    )
    outcome = _tool_result_response(
        tool_name, arguments, result, business_id, session_id, public_token, confirmed_mutations
    )
    from services.domicilio import is_active

    if "part" in outcome and is_active(business_id):
        return {
            "return": (
                "Continuemos en el formulario seguro para proteger tus datos.",
                session_id,
                public_token,
            )
        }
    return outcome


def _record_tool_health(success: bool) -> None:
    try:
        from services.ai_adaptive_store import record_tool_outcome

        record_tool_outcome(success)
    except Exception:
        logger.warning("adaptive_tool_monitor_unavailable")


def _execute_function_calls(
    function_calls, business_id, session_id, idempotency_key, public_token, confirmed_mutations
):
    parts = []
    for function_call in function_calls:
        outcome = _execute_function_call(
            function_call,
            business_id,
            session_id,
            idempotency_key,
            public_token,
            confirmed_mutations,
        )
        if "return" in outcome:
            return outcome["return"], None
        parts.append(outcome["part"])
    return None, parts


def _run_tool_iteration(
    response,
    contents,
    config,
    request_id,
    business_id,
    session_id,
    public_token,
    idempotency_key,
    confirmed_mutations,
    iteration,
):
    function_calls = _extract_function_calls(response)
    if not function_calls:
        return _assistant_text_response(
            response,
            confirmed_mutations,
            session_id,
            business_id,
            public_token,
            request_id,
            iteration,
        ), None
    if response.candidates:
        contents.append(response.candidates[0].content)
    result, parts = _execute_function_calls(
        function_calls, business_id, session_id, idempotency_key, public_token, confirmed_mutations
    )
    if result:
        return result, None
    if confirmed_mutations:
        return (
            "Su operación se procesó correctamente. Si no recibe la confirmación completa, verifique su estado contactando al negocio.",
            session_id,
            public_token,
        ), None
    contents.append(types.Content(role="user", parts=parts))
    response = _generate_with_router(
        contents, config, request_id, business_id, idempotency_key, "durante tool-calling loop"
    )
    if response is None:
        return (ai_router.contingency_message(), session_id, public_token), None
    return None, response


def _run_tool_loop(
    response, contents, config, request_id, business_id, session_id, public_token, idempotency_key
):
    confirmed_mutations: set[str] = set()
    for iteration in range(1, MAX_TOOL_ITERATIONS + 2):
        logger.info(
            "tool_loop request_id=%s business_id=%s iteration=%d",
            request_id or "-",
            business_id or "-",
            iteration,
        )
        if iteration > MAX_TOOL_ITERATIONS:
            logger.error("Se alcanzó el límite de iteraciones.")
            return (
                "Disculpá, estoy teniendo dificultades para resolver tu consulta. Por favor, intentá nuevamente.",
                session_id,
                public_token,
            )
        result, next_response = _run_tool_iteration(
            response,
            contents,
            config,
            request_id,
            business_id,
            session_id,
            public_token,
            idempotency_key,
            confirmed_mutations,
            iteration,
        )
        if result:
            return result
        response = next_response


@within_budget
def ask_ai(
    message,
    conversation=None,
    business_id=None,
    customer_phone=None,
    customer_name=None,
    customer_email=None,
    public_token=None,
    idempotency_key=None,
):
    """Resolve public chat locally; provider-bound data is never free text."""
    if business_id is None:
        return "Disculp?, no se pudo identificar el negocio solicitado.", None, None

    canonical = safe_message(message)
    session_id = None
    if canonical is not None:
        # Persist only a canonical public choice, never the raw message or contacts.
        session_id, public_token, human_requested = _persist_user_message(
            canonical, business_id, "", "", "", public_token
        )
        if human_requested:
            return (
                "Una persona del comercio va a continuar la conversaci?n.",
                session_id,
                public_token,
            )

    from services.local_public_chat import answer

    return answer(business_id, message), session_id, public_token


def _detect_needs_human(text):
    """Detecta si la respuesta de la IA indica que se necesita intervención humana.

    Busca patrones que sugieren que la IA no pudo responder adecuadamente.
    """
    if not text:
        return False
    text_lower = text.lower()
    # Patrones que indican que la IA no sabe responder
    patterns = [
        "no tengo esa información",
        "no dispongo de esa información",
        "no tengo acceso a esa información",
        "no puedo responder",
        "no sé",
        "no tengo conocimiento",
        "esa información no está disponible",
        "consultar con el negocio",
        "hablar con alguien",
        "contactar al negocio",
        "derivar a una persona",
        "hablar con una persona",
        "atención humana",
        "personal del negocio",
    ]
    return any(pattern in text_lower for pattern in patterns)


def _detect_human_intent(text):
    """Detecta si el USUARIO está pidiendo hablar con una persona.

    Se usa para ofrecer proactivamente el handoff humano.
    """
    if not text:
        return False
    text_lower = text.lower()
    patterns = [
        "hablar con una persona",
        "hablar con alguien",
        "hablar con un humano",
        "hablar con una persona real",
        "quiero hablar con alguien",
        "quiero hablar con una persona",
        "necesito hablar con alguien",
        "necesito hablar con una persona",
        "hablar con el dueño",
        "hablar con el encargado",
        "hablar con el responsable",
        "no me entendiste",
        "no me entiendes",
        "no entendiste",
        "no me entendés",
        "no me entendés nada",
        "no me sirve",
        "esto no sirve",
        "quiero cancelar",
        "cancelar todo",
        "hablar con atencion al cliente",
        "atencion al cliente",
        "soporte humano",
    ]
    return any(pattern in text_lower for pattern in patterns)


# ============================================================
# PRUEBA DIRECTA
# ============================================================

if __name__ == "__main__":
    print()

    print("=" * 60)

    print("PRUEBA DEL RECEPCIONISTA IA")

    print("=" * 60)

    print()

    pregunta = input("Cliente: ")

    respuesta = ask_ai(pregunta)

    print()

    print("RECEPCIONISTA:")

    print(respuesta)

    print()

    print("=" * 60)
