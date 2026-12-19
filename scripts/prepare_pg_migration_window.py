"""Genera un directorio controlado con las migraciones PostgreSQL 001-010.

Uso:
    python scripts/prepare_pg_migration_window.py --output-dir RUTA
    python scripts/prepare_pg_migration_window.py --output-dir RUTA --source-dir migrations_pg

El destino debe no existir. Si se omite --output-dir se crea un directorio
temporal y se imprime su ruta. No se conecta a PostgreSQL ni modifica los
archivos originales.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database.migration_window import (  # noqa: E402
    MANIFEST_FILENAME,
    MigrationWindowError,
    prepare_migration_window,
)
from database.pg_migrator import MIGRATIONS_PG_DIR  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Prepara la ventana de migraciones 001-010")
    parser.add_argument(
        "--source-dir",
        default=str(MIGRATIONS_PG_DIR),
        help="Directorio de migraciones original (por defecto migrations_pg/)",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Directorio de destino (debe no existir). Si se omite, se usa uno temporal.",
    )
    parser.add_argument(
        "--json", action="store_true", help="Imprime el manifiesto completo en JSON"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    destination = args.output_dir
    if destination is None:
        base = tempfile.mkdtemp(prefix="turnobot-pg-window-")
        destination = str(Path(base) / "window")
    try:
        manifest = prepare_migration_window(destination, source_dir=args.source_dir)
    except MigrationWindowError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"ERROR: no se pudo preparar la ventana: {error}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(f"Ventana preparada: {destination}")
        print(f"Manifiesto: {Path(destination) / MANIFEST_FILENAME}")
        print(f"Migraciones: {len(manifest['files'])} (001-010)")
        print(f"SHA-256 de 010: {manifest['approved_sha256']['010']}")
        print("011, 012 y 013 excluidas explícitamente.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
