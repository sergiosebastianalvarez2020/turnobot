"""Ejecutor de métricas agregadas A-G con el rol de solo lectura (A-11.45 / C5).

Las consultas provienen del diseño aprobado
``docs/audits/IDENTIDAD_CLIENTES_A119_DISENO_METRICAS_RO.md``. Este módulo no
ejecuta nada contra producción por sí mismo: recibe una conexión ya abierta con
el DSN exclusivo de métricas (C4) y se limita a consultas SELECT de agregados.

Reglas de seguridad:

- Solo se aceptan sentencias SELECT/WITH de una única instrucción.
- Se rechazan palabras de escritura/DDL fuera de literales y comentarios.
- No se consultan columnas personales de ``appointments``.
- Los resultados se serializan a JSON sin objetos psycopg ni Decimal crudos.
- Un fallo parcial no oculta las métricas que sí pudieron obtenerse.
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import decimal
import re
import uuid
from collections.abc import Mapping
from typing import Any

from database.pg_pool import METRICS_APPLICATION_NAME, sanitize_database_url

# ============================================================
# DEFINICIÓN DE MÉTRICAS (A-G)
# ============================================================


@dataclasses.dataclass(frozen=True)
class MetricQuery:
    """Una consulta individual dentro de una métrica."""

    label: str
    sql: str


@dataclasses.dataclass(frozen=True)
class MetricDefinition:
    """Una métrica A-G con sus consultas en orden de presentación."""

    key: str
    title: str
    queries: tuple[MetricQuery, ...]


_METRICS: tuple[MetricDefinition, ...] = (
    MetricDefinition(
        key="A",
        title="Identidad, tamaño, conexiones y parámetros",
        queries=(
            MetricQuery(
                label="identity",
                sql=(
                    "SELECT current_database() AS database, "
                    "current_user AS usuario, "
                    "current_setting('server_version') AS server_version, "
                    "current_setting('server_version_num') AS server_version_num, "
                    "pg_size_pretty(pg_database_size(current_database())) AS db_size, "
                    "pg_database_size(current_database()) AS db_size_bytes"
                ),
            ),
            MetricQuery(
                label="settings",
                sql=(
                    "SELECT name, setting, unit FROM pg_settings WHERE name IN ("
                    "'max_connections', 'superuser_reserved_connections', "
                    "'shared_buffers', 'work_mem', 'maintenance_work_mem', "
                    "'effective_cache_size', 'max_wal_size', 'checkpoint_timeout', "
                    "'statement_timeout', 'lock_timeout', "
                    "'idle_in_transaction_session_timeout', 'TimeZone', "
                    "'standard_conforming_strings') ORDER BY name"
                ),
            ),
            MetricQuery(
                label="connections",
                sql=(
                    "SELECT count(*) AS connections_total, "
                    "count(*) FILTER (WHERE state = 'active') AS active, "
                    "count(*) FILTER (WHERE state = 'idle in transaction') "
                    "AS idle_in_transaction, "
                    "count(*) FILTER (WHERE state = 'idle') AS idle "
                    "FROM pg_stat_activity WHERE datname = current_database()"
                ),
            ),
        ),
    ),
    MetricDefinition(
        key="B",
        title="Turnos: total, tamaño y distribución por estado",
        queries=(
            MetricQuery(
                label="total", sql="SELECT count(status) AS total_turnos FROM public.appointments"
            ),
            MetricQuery(
                label="sizes",
                sql=(
                    "SELECT pg_size_pretty(pg_total_relation_size("
                    "'public.appointments')) AS total, "
                    "pg_size_pretty(pg_relation_size('public.appointments')) AS heap, "
                    "pg_size_pretty(pg_indexes_size('public.appointments')) AS indices"
                ),
            ),
            MetricQuery(
                label="by_status",
                sql=(
                    "SELECT status, count(*) AS n, "
                    "round(100.0 * count(*) / sum(count(*)) OVER (), 2) AS pct "
                    "FROM public.appointments GROUP BY status ORDER BY n DESC"
                ),
            ),
        ),
    ),
    MetricDefinition(
        key="C",
        title="Distribución temporal (created_at)",
        queries=(
            MetricQuery(
                label="windows",
                sql=(
                    "SELECT count(created_at) FILTER (WHERE created_at >= "
                    "now() - INTERVAL '30 days') AS ultimos_30d, "
                    "count(created_at) FILTER (WHERE created_at >= "
                    "now() - INTERVAL '90 days') AS ultimos_90d, "
                    "count(created_at) FILTER (WHERE created_at >= "
                    "now() - INTERVAL '365 days') AS ultimos_365d, "
                    "count(status) AS total, "
                    "min(created_at) AS primer_registro, "
                    "max(created_at) AS ultimo_registro "
                    "FROM public.appointments"
                ),
            ),
            MetricQuery(
                label="monthly",
                sql=(
                    "SELECT date_trunc('month', created_at) AS mes, "
                    "count(created_at) AS n FROM public.appointments "
                    "GROUP BY 1 ORDER BY 1 DESC LIMIT 13"
                ),
            ),
        ),
    ),
    MetricDefinition(
        key="D",
        title="Duplicados (clave exacta de 010; solo agregados)",
        queries=(
            MetricQuery(
                label="duplicates",
                sql=(
                    "WITH dup AS ("
                    "SELECT business_id, appointment_date, appointment_time, "
                    "COALESCE(resource_id, -1) AS rid, count(*) AS n "
                    "FROM public.appointments "
                    "WHERE status IN ('confirmed', 'pending_verification') "
                    "GROUP BY 1, 2, 3, 4 HAVING count(*) > 1) "
                    "SELECT count(*) AS grupos_duplicados, "
                    "COALESCE(sum(n - 1), 0) AS filas_extra, "
                    "COALESCE(sum(n), 0) AS filas_involucradas FROM dup"
                ),
            ),
        ),
    ),
    MetricDefinition(
        key="E",
        title="Índices de appointments",
        queries=(
            MetricQuery(
                label="indexes",
                sql=(
                    "SELECT am.amname AS tipo_indice, i.indisunique AS es_unico, "
                    "i.indisvalid AS es_valido, i.indisready AS esta_listo, "
                    "i.indislive AS esta_vivo, i.indnkeyatts AS columnas_clave, "
                    "pg_relation_size(c.oid) AS tamano_bytes, "
                    "i.indisprimary AS es_primaria "
                    "FROM pg_index i "
                    "JOIN pg_class c ON c.oid = i.indexrelid "
                    "JOIN pg_am am ON am.oid = c.relam "
                    "WHERE i.indrelid = 'public.appointments'::regclass "
                    "ORDER BY c.relname"
                ),
            ),
        ),
    ),
    MetricDefinition(
        key="F",
        title="Migraciones y estado de 010",
        queries=(
            MetricQuery(
                label="current_version",
                sql="SELECT max(version) AS version_actual FROM public.schema_migrations",
            ),
            MetricQuery(
                label="migrations_9_10",
                sql=(
                    "SELECT version, name, checksum, applied_at "
                    "FROM public.schema_migrations WHERE version IN (9, 10) "
                    "ORDER BY version"
                ),
            ),
            MetricQuery(
                label="applied_010",
                sql=(
                    "SELECT EXISTS (SELECT 1 FROM public.schema_migrations "
                    "WHERE version = 10) AS v10_aplicada"
                ),
            ),
        ),
    ),
    MetricDefinition(
        key="G",
        title="Distribución agregada por comercio",
        queries=(
            MetricQuery(
                label="per_business",
                sql=(
                    "WITH per_business AS ("
                    "SELECT business_id, count(*) AS n "
                    "FROM public.appointments GROUP BY business_id) "
                    "SELECT count(*) AS negocios_con_turnos, "
                    "round(avg(n), 2) AS promedio, "
                    "percentile_cont(0.5) WITHIN GROUP (ORDER BY n) AS mediana, "
                    "percentile_cont(0.9) WITHIN GROUP (ORDER BY n) AS p90, "
                    "percentile_cont(0.95) WITHIN GROUP (ORDER BY n) AS p95, "
                    "max(n) AS maximo FROM per_business"
                ),
            ),
        ),
    ),
)

METRICS = _METRICS

# ============================================================
# GUARDAS DE SOLO LECTURA Y PRIVACIDAD
# ============================================================

_FORBIDDEN_KEYWORDS = re.compile(
    r"\b(?:insert|update|delete|merge|truncate|create|alter|drop|grant|revoke|"
    r"copy|call|do|vacuum|analyze|refresh|reindex|cluster|comment|listen|"
    r"notify|load|lock|set|reset|begin|commit|rollback|savepoint|release)\b",
    re.IGNORECASE,
)

_PII_COLUMNS = re.compile(
    r"\b(?:customer_name|customer_email|phone|management_token_hash|customer_id|external_customer_id)\b",
    re.IGNORECASE,
)


def _mask_literals_and_comments(sql: str) -> str:
    """Quita literales y comentarios para inspeccionar solo el código SQL."""
    masked = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    masked = re.sub(r"--[^\n]*", " ", masked)
    masked = re.sub(r"'(?:''|[^'])*'", "''", masked)
    masked = re.sub(r'"(?:""|[^"])*"', '""', masked)
    return masked


class ReadOnlyQueryError(ValueError):
    """La sentencia no es una consulta de lectura permitida."""


def ensure_read_only_query(sql: str) -> None:
    """Valida que ``sql`` sea una única sentencia SELECT/WITH de lectura.

    Es defensa en profundidad: las consultas son constantes, pero el ejecutor
    también la aplica en tiempo de ejecución y los tests la usan para demostrar
    que una sentencia de escritura es rechazada.
    """
    masked = _mask_literals_and_comments(sql).strip()
    if not masked:
        raise ReadOnlyQueryError("La consulta está vacía")
    without_trailing = masked.rstrip(";").rstrip()
    if ";" in without_trailing:
        raise ReadOnlyQueryError("No se permiten múltiples sentencias")
    match = re.match(r"([A-Za-z]+)", without_trailing)
    if match is None or match.group(1).upper() not in {"SELECT", "WITH"}:
        raise ReadOnlyQueryError("Solo se permite SELECT/WITH")
    forbidden = _FORBIDDEN_KEYWORDS.search(without_trailing)
    if forbidden is not None:
        raise ReadOnlyQueryError(
            f"Palabra no permitida en consulta de métricas: {forbidden.group(0)}"
        )


def ensure_no_pii_columns(sql: str) -> None:
    """Rechaza referencias directas a columnas personales de ``appointments``."""
    match = _PII_COLUMNS.search(sql)
    if match is not None:
        raise ReadOnlyQueryError(f"Columna personal no permitida: {match.group(0)}")


for _metric in METRICS:
    for _query in _metric.queries:
        ensure_read_only_query(_query.sql)
        ensure_no_pii_columns(_query.sql)

# ============================================================
# EJECUCIÓN Y SERIALIZACIÓN
# ============================================================


def _safe_error(error: BaseException) -> str:
    """Mensaje de error sin DSN/contraseña y acotado para el JSON."""
    text = sanitize_database_url(str(error)) or type(error).__name__
    return text[:300]


def _json_value(value: Any) -> Any:
    """Convierte valores PostgreSQL/psycopg a tipos JSON simples."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return str(value)


def _column_names(cursor: Any) -> list[str]:
    names: list[str] = []
    for index, column in enumerate(getattr(cursor, "description", None) or []):
        name = getattr(column, "name", None)
        if not name and isinstance(column, (tuple, list)) and column:
            name = column[0]
        names.append(str(name) if name else f"col_{index + 1}")
    return names


def _row_to_dict(row: Any, columns: list[str]) -> dict[str, Any]:
    if isinstance(row, Mapping):
        return {name: _json_value(row.get(name)) for name in columns}
    return {
        name: _json_value(row[index] if index < len(row) else None)
        for index, name in enumerate(columns)
    }


def _extract_schema_version(metric_key: str, query: MetricQuery, rows: list[dict[str, Any]]) -> Any:
    if metric_key != "F" or query.label != "current_version" or not rows:
        return None
    candidate = rows[0].get("version_actual")
    if candidate is None:
        return None
    try:
        return int(candidate)
    except (TypeError, ValueError):
        return None


def _execute_metric_queries(conn, metric):
    results: list[dict[str, Any]] = []
    failures = 0
    database: Any = None
    schema_version: Any = None
    for query in metric.queries:
        try:
            ensure_read_only_query(query.sql)
            cursor = conn.execute(query.sql)
            columns = _column_names(cursor)
            rows = [_row_to_dict(row, columns) for row in (cursor.fetchall() or [])]
            results.append({"label": query.label, "status": "ok", "columns": columns, "rows": rows})
            if metric.key == "A" and query.label == "identity" and rows:
                database = rows[0].get("database")
            extracted = _extract_schema_version(metric.key, query, rows)
            if extracted is not None and schema_version is None:
                schema_version = extracted
        except Exception as error:  # noqa: BLE001 - fallo parcial intencional
            failures += 1
            results.append({"label": query.label, "status": "error", "error": _safe_error(error)})
    return results, failures, database, schema_version


def _metric_status(failures: int, query_count: int) -> str:
    if failures == 0:
        return "ok"
    if failures == query_count:
        return "error"
    return "partial"


def run_metrics(conn: Any, *, generated_at: _dt.datetime | None = None) -> dict[str, Any]:
    """Ejecuta A-G sobre una conexión de solo lectura y devuelve un payload JSON.

    ``conn`` solo necesita exponer ``execute(sql)`` devolviendo un cursor con
    ``description`` y ``fetchall()``. Los fallos por consulta se registran como
    ``status="error"`` y no impiden recolectar las demás métricas.
    """
    generated = generated_at or _dt.datetime.now(_dt.UTC)
    metrics_payload: dict[str, Any] = {}
    database: Any = None
    schema_version: Any = None
    ok_metrics = 0
    partial_metrics = 0
    error_metrics = 0

    for metric in METRICS:
        results, failures, metric_database, metric_schema_version = _execute_metric_queries(
            conn, metric
        )
        if metric_database is not None:
            database = metric_database
        if metric_schema_version is not None and schema_version is None:
            schema_version = metric_schema_version

        status = _metric_status(failures, len(metric.queries))
        ok_metrics += status == "ok"
        partial_metrics += status == "partial"
        error_metrics += status == "error"
        metrics_payload[metric.key] = {"title": metric.title, "status": status, "results": results}

    if partial_metrics or error_metrics:
        overall = "partial" if ok_metrics else "error"
    else:
        overall = "ok"

    return {
        "generated_at": generated.isoformat(),
        "application_name": METRICS_APPLICATION_NAME,
        "database": database,
        "schema_version": schema_version,
        "status": overall,
        "metrics": metrics_payload,
    }
