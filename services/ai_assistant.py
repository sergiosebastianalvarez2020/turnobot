"""Asistente IA para el módulo "Mi agenda y avisos".

Provee herramientas de solo lectura para que un asistente IA pueda responder
consultas del comerciante sobre su propia agenda, sin posibilidad de modificar
reservas ni ejecutar SQL arbitrario.

Todas las funciones están scoped por business_id (multi-tenant estricto).
Las herramientas disponibles son:
- get_appointment_summary: resumen de citas por período
- get_client_statistics: estadísticas de clientes
- get_professional_occupancy: ocupación por profesional
- get_service_popularidad: popularidad de servicios

Ninguna herramienta permite escritura en la base de datos.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from google.genai import types  # noqa: E402

from database.database import get_connection

DEFAULT_SERVICE_NAME = "Sin servicio"


def _positive_business_id(business_id: int) -> int:
    try:
        bid = int(business_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("business_id debe ser entero positivo") from exc
    if bid <= 0:
        raise ValueError("business_id debe ser entero positivo")
    return bid


def get_appointment_summary(
    business_id: int, *, start_date: str | None = None, end_date: str | None = None
) -> dict[str, Any]:
    """Devuelve un resumen de citas para un período dado.

    Solo lectura. No modifica nada.
    """
    business_id = _positive_business_id(business_id)
    today = date.today().isoformat()
    start = start_date or today
    end = end_date or (date.today() + timedelta(days=30)).isoformat()

    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT id, customer_name, service, appointment_date, appointment_time,
                   status
            FROM appointments
            WHERE business_id = ?
              AND appointment_date BETWEEN ? AND ?
            ORDER BY appointment_date ASC, appointment_time ASC
            """,
            (business_id, start, end),
        ).fetchall()

        total = len(rows)
        by_status: dict[str, int] = {}
        by_service: dict[str, int] = {}
        by_professional: dict[str, int] = {}

        default_service = DEFAULT_SERVICE_NAME
        for r in rows:
            service_name = r["service"] or default_service
            by_status[r["status"]] = by_status.get(r["status"], 0) + 1
            by_service[service_name] = by_service.get(service_name, 0) + 1
            prof = "Sin asignar"
            by_professional[prof] = by_professional.get(prof, 0) + 1

        return {
            "business_id": business_id,
            "period": {"start": start, "end": end},
            "total": total,
            "by_status": by_status,
            "by_service": by_service,
            "by_professional": by_professional,
            "appointments": [
                {
                    "id": r["id"],
                    "customer_name": r["customer_name"],
                    "service": r["service"],
                    "appointment_date": r["appointment_date"],
                    "appointment_time": r["appointment_time"],
                    "status": r["status"],
                    "professional": "Sin asignar",
                }
                for r in rows
            ],
        }
    finally:
        connection.close()


def get_client_statistics(business_id: int) -> dict[str, Any]:
    """Devuelve estadísticas de clientes para un comercio.

    Solo lectura. No modifica nada.
    """
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT customer_name, phone AS customer_phone,
                   COUNT(*) AS total_citas,
                   MAX(appointment_date) AS ultima_cita,
                   MIN(appointment_date) AS primera_cita
            FROM appointments
            WHERE business_id = ?
            GROUP BY customer_name, phone
            ORDER BY total_citas DESC, ultima_cita DESC
            LIMIT 50
            """,
            (business_id,),
        ).fetchall()

        total_clients = connection.execute(
            "SELECT COUNT(DISTINCT phone) AS c FROM appointments WHERE business_id = ?",
            (business_id,),
        ).fetchone()["c"]

        return {
            "business_id": business_id,
            "total_unique_clients": total_clients,
            "clients": [
                {
                    "name": r["customer_name"],
                    "phone": r["customer_phone"],
                    "email": None,
                    "total_appointments": r["total_citas"],
                    "last_appointment": r["ultima_cita"],
                    "first_appointment": r["primera_cita"],
                }
                for r in rows
            ],
        }
    finally:
        connection.close()


def get_professional_occupancy(
    business_id: int, *, start_date: str | None = None, end_date: str | None = None
) -> dict[str, Any]:
    """Devuelve la ocupación por profesional para un período.

    Solo lectura. No modifica nada.
    """
    business_id = _positive_business_id(business_id)
    today = date.today().isoformat()
    start = start_date or today
    end = end_date or (date.today() + timedelta(days=30)).isoformat()

    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT 'Sin asignar' AS professional,
                   COUNT(*) AS total_citas,
                   SUM(CASE WHEN status = 'confirmed' THEN 1 ELSE 0 END) AS confirmadas,
                   SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pendientes,
                   SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS canceladas
            FROM appointments
            WHERE business_id = ?
              AND appointment_date BETWEEN ? AND ?
            GROUP BY professional
            ORDER BY total_citas DESC
            """,
            (business_id, start, end),
        ).fetchall()

        return {
            "business_id": business_id,
            "period": {"start": start, "end": end},
            "professionals": [
                {
                    "name": r["professional"],
                    "total_appointments": r["total_citas"],
                    "confirmed": r["confirmadas"],
                    "pending": r["pendientes"],
                    "cancelled": r["canceladas"],
                }
                for r in rows
            ],
        }
    finally:
        connection.close()


def get_service_popularity(business_id: int) -> dict[str, Any]:
    """Devuelve la popularidad de servicios para un comercio.

    Solo lectura. No modifica nada.
    """
    business_id = _positive_business_id(business_id)
    connection = get_connection()
    try:
        rows = connection.execute(
            """
            SELECT service,
                   COUNT(*) AS total_citas,
                   SUM(CASE WHEN status = 'confirmed' THEN 1 ELSE 0 END) AS confirmadas,
                   SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS canceladas
            FROM appointments
            WHERE business_id = ?
            GROUP BY service
            ORDER BY total_citas DESC
            """,
            (business_id,),
        ).fetchall()

        total = sum(r["total_citas"] for r in rows)

        return {
            "business_id": business_id,
            "total_appointments": total,
            "services": [
                {
                    "name": r["service"] or DEFAULT_SERVICE_NAME,
                    "total_appointments": r["total_citas"],
                    "confirmed": r["confirmadas"],
                    "cancelled": r["canceladas"],
                    "percentage": round((r["total_citas"] / total * 100) if total else 0, 1),
                }
                for r in rows
            ],
        }
    finally:
        connection.close()


# ============================================================
# Declaraciones de herramientas para el asistente IA (Gemini Function Calling)
# Todas son de solo lectura.
# ============================================================


get_appointment_summary_declaration = types.FunctionDeclaration(
    name="get_appointment_summary",
    description=(
        "Devuelve un resumen de citas del comercio para un período dado. "
        "Incluye totales, distribución por estado, servicio y profesional."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {
            "start_date": {
                "type": "string",
                "description": "Fecha de inicio en formato YYYY-MM-DD.",
            },
            "end_date": {"type": "string", "description": "Fecha de fin en formato YYYY-MM-DD."},
        },
        "required": [],
        "additionalProperties": False,
    },
)

get_client_statistics_declaration = types.FunctionDeclaration(
    name="get_client_statistics",
    description=(
        "Devuelve estadísticas de clientes: total de clientes únicos, "
        "citas por cliente, primera y última cita."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    },
)

get_professional_occupancy_declaration = types.FunctionDeclaration(
    name="get_professional_occupancy",
    description=(
        "Devuelve la ocupación de citas por profesional para un período, "
        "incluyendo confirmadas, pendientes y canceladas."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {
            "start_date": {
                "type": "string",
                "description": "Fecha de inicio en formato YYYY-MM-DD.",
            },
            "end_date": {"type": "string", "description": "Fecha de fin en formato YYYY-MM-DD."},
        },
        "required": [],
        "additionalProperties": False,
    },
)

get_service_popularity_declaration = types.FunctionDeclaration(
    name="get_service_popularity",
    description=(
        "Devuelve la popularidad de servicios: cuántas citas tiene cada uno, "
        "cuántas confirmadas y canceladas, y el porcentaje sobre el total."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    },
)

AI_ASSISTANT_TOOLS = types.Tool(
    function_declarations=[
        get_appointment_summary_declaration,
        get_client_statistics_declaration,
        get_professional_occupancy_declaration,
        get_service_popularity_declaration,
    ]
)

# Mapeo de nombre de herramienta a función ejecutora (solo lectura)
AI_ASSISTANT_TOOL_HANDLERS = {
    "get_appointment_summary": get_appointment_summary,
    "get_client_statistics": get_client_statistics,
    "get_professional_occupancy": get_professional_occupancy,
    "get_service_popularity": get_service_popularity,
}

# Herramientas permitidas por defecto (solo lectura)
DEFAULT_ALLOWED_TOOLS = frozenset(AI_ASSISTANT_TOOL_HANDLERS.keys())

# Herramientas mutantes (NUNCA permitidas para el asistente de agenda)
MUTATING_TOOLS = frozenset(
    {
        "reservar_turno",
        "cancelar_turno",
        "reprogramar_turno",
        "create_appointment",
        "cancel_appointment",
        "reschedule_appointment",
    }
)


def execute_ai_assistant_tool(
    name: str, arguments: dict[str, Any], business_id: int
) -> dict[str, Any]:
    """Ejecuta una herramienta de asistente IA de solo lectura.

    Rechaza cualquier herramienta mutante o no reconocida.
    """
    try:
        business_id = _positive_business_id(business_id)
    except ValueError:
        return {"success": False, "error": "business_id inválido"}

    if name in MUTATING_TOOLS:
        return {
            "success": False,
            "error": "Herramienta no permitida: operaciones de escritura bloqueadas.",
        }

    if name not in AI_ASSISTANT_TOOL_HANDLERS:
        return {"success": False, "error": f"Herramienta no reconocida: {name}"}

    handler = AI_ASSISTANT_TOOL_HANDLERS[name]
    try:
        result = handler(business_id, **arguments)
        return {"success": True, **result} if isinstance(result, dict) else result
    except Exception:
        return {"success": False, "error": f"Error ejecutando {name}"}
