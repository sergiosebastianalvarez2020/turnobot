"""Lectura de métricas administrativas globales (A-11.56).

Solo consulta vistas agregadas aprobadas en schema `metrics_admin`.
Nunca consulta tablas base ni columnas PII.
"""

from __future__ import annotations

import datetime as _dt
from typing import Any

from database.metrics_ro import _column_names, _json_value, _row_to_dict, _safe_error

ADMIN_METRICS_VIEWS: tuple[tuple[str, str], ...] = (
    ("global_summary", "SELECT * FROM metrics_admin.v_global_summary"),
    ("status_counts", "SELECT * FROM metrics_admin.v_status_counts"),
    ("monthly_counts", "SELECT * FROM metrics_admin.v_monthly_counts"),
    ("duplicate_summary", "SELECT * FROM metrics_admin.v_duplicate_summary"),
    ("migration_status", "SELECT * FROM metrics_admin.v_migration_status"),
)

# Columnas que jamás deben aparecer en el payload administrativo.
_FORBIDDEN_OUTPUT_KEYS = {
    "customer_name",
    "customer_email",
    "phone",
    "customer_id",
    "external_customer_id",
    "management_token_hash",
    "idempotency_key",
    "business_id",
    "appointment_date",
    "appointment_time",
    "resource_id",
}


def _sanitize_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clean: list[dict[str, Any]] = []
    for row in rows:
        clean.append({k: _json_value(v) for k, v in row.items() if k not in _FORBIDDEN_OUTPUT_KEYS})
    return clean


def run_admin_metrics(conn: Any, *, generated_at: _dt.datetime | None = None) -> dict[str, Any]:
    """Ejecuta solo consultas sobre vistas agregadas aprobadas."""
    generated = generated_at or _dt.datetime.now(_dt.UTC)
    metrics: dict[str, Any] = {}
    failures = 0

    for label, sql in ADMIN_METRICS_VIEWS:
        try:
            cursor = conn.execute(sql)
            raw_rows = [
                _row_to_dict(row, _column_names(cursor)) for row in (cursor.fetchall() or [])
            ]
            rows = _sanitize_rows(raw_rows)
            metrics[label] = {"status": "ok", "rows": rows}
        except Exception as error:  # noqa: BLE001 - fail closed per metric
            failures += 1
            metrics[label] = {"status": "error", "error": _safe_error(error)}

    if failures == 0:
        status = "ok"
    elif failures == len(ADMIN_METRICS_VIEWS):
        status = "error"
    else:
        status = "partial"
    return {
        "status": status,
        "generated_at": generated.isoformat(),
        "scope": "global_aggregate_only",
        "suppression_threshold": 3,
        "metrics": metrics,
    }
