"""Ejecuta las métricas A-G con el DSN exclusivo de solo lectura.

Uso:
    TURNOBOT_METRICS_PG_URL=postgresql://turnobot_metrics_ro@127.0.0.1/turnobot \\
        python scripts/run_metrics_ro.py --output metrics.json --pretty

No acepta DATABASE_URL como sustituto: si TURNOBOT_METRICS_PG_URL falta o es
idéntica al DSN principal, el proceso falla de forma controlada. Las consultas
son de solo lectura y no devuelven datos personales.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database.metrics_ro import run_metrics  # noqa: E402
from database.pg_pool import (  # noqa: E402
    MetricsPoolConfigError,
    close_metrics_pg_pool,
    init_metrics_pg_pool,
    sanitize_database_url,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Métricas PostgreSQL A-G de solo lectura")
    parser.add_argument(
        "--output", default=None, help="Archivo JSON de salida (por defecto stdout)"
    )
    parser.add_argument("--pretty", action="store_true", help="Indenta el JSON de salida")
    parser.add_argument(
        "--force", action="store_true", help="Permite sobrescribir --output si ya existe"
    )
    return parser


def _safe_error(error: BaseException) -> str:
    return sanitize_database_url(str(error)) or type(error).__name__


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    output_path = Path(args.output) if args.output else None
    if output_path is not None and output_path.exists() and not args.force:
        print(
            f"ERROR: el archivo de salida ya existe: {output_path} (use --force)", file=sys.stderr
        )
        return 1

    try:
        pool = init_metrics_pg_pool()
    except MetricsPoolConfigError as error:
        print(f"ERROR: {_safe_error(error)}", file=sys.stderr)
        return 1

    try:
        with pool.connection() as connection:
            connection.read_only = True
            payload = run_metrics(connection)
    except Exception as error:  # noqa: BLE001 - reporte controlado sin DSN
        print(f"ERROR: {_safe_error(error)}", file=sys.stderr)
        return 1
    finally:
        close_metrics_pg_pool()

    text = json.dumps(
        payload, ensure_ascii=False, indent=2 if args.pretty else None, sort_keys=False
    )
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(text + "\n", encoding="utf-8")
        print(f"Métricas escritas en {output_path}")
    else:
        print(text)
    return 0 if payload.get("status") == "ok" else 2


if __name__ == "__main__":
    sys.exit(main())
