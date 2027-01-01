"""Preparación y validación de la ventana de migraciones 001-010 (A-11.45 / C8-C12).

``migrations_pg/`` contiene 011 a 043, fuera de la ventana autorizada de
la migración 010. Este módulo construye un directorio controlado
con exactamente las diez migraciones 001-010, verifica sus nombres y checksums,
genera un manifiesto y permite que el runner valide ese manifiesto antes de
conectarse a cualquier base.

No modifica los archivos originales ni se conecta a PostgreSQL.
"""

from __future__ import annotations

import datetime as _dt
import json
import shutil
from pathlib import Path
from typing import Any

from database.pg_migrator import MIGRATIONS_PG_DIR, migration_checksum

EXPECTED_NAMES: dict[int, str] = {
    1: "001_initial_schema.sql",
    2: "002_notification_retry_policy.sql",
    3: "003_business_domains.sql",
    4: "004_business_visual_identity.sql",
    5: "005_platform_ai_providers.sql",
    6: "006_ai_encryption_key_version.sql",
    7: "007_whatsapp_foundation.sql",
    8: "008_whatsapp_embedded_signup.sql",
    9: "009_whatsapp_phase3.sql",
    10: "010_customer_identity.sql",
}
EXCLUDED_NAMES: dict[int, str] = {
    11: "011_customer_identity_hardening.sql",
    12: "012_customer_identity_enabled.sql",
    13: "013_agenda_notices.sql",
    14: "014_password_reset_queue.sql",
    15: "015_google_calendar_oauth.sql",
    16: "016_google_calendar_sync.sql",
    17: "017_google_calendar_hybrid.sql",
    18: "018_conversation_flow_state.sql",
    19: "019_terms_acceptances.sql",
    20: "020_adaptive_ai_router.sql",
    21: "021_ai_usage_rollups.sql",
    22: "022_persistent_customer_sessions.sql",
    23: "023_assisted_business_onboarding.sql",
    24: "024_platform_delegations.sql",
    25: "025_commercial_plans_pricing.sql",
    26: "026_visual_editor_templates.sql",
    27: "027_business_subscriptions.sql",
    28: "028_business_billing.sql",
    29: "029_subscription_portal.sql",
    30: "030_billing_notices.sql",
    31: "031_domicilio.sql",
    32: "032_domicilio_agenda.sql",
    33: "033_domicilio_reservas.sql",
    34: "034_domicilio_visits.sql",
    35: "035_domicilio_saved_addresses.sql",
    36: "036_domicilio_visit_confirmations.sql",
    37: "037_domicilio_confirmation_notices.sql",
    38: "038_domicilio_confirmation_enabled_boolean.sql",
    39: "039_domicilio_preparation_lists.sql",
    40: "040_domicilio_group_bookings.sql",
    41: "041_domicilio_technical_visits.sql",
    42: "042_domicilio_route_estimation.sql",
    43: "043_domicilio_distance_pricing.sql",
}
WINDOW_VERSIONS: tuple[int, ...] = tuple(range(1, 11))
APPROVED_SHA256_010 = "4df164a74da221478092080249ee4d848233eac446dace35cfe6d5939fd5b556"
MANIFEST_FILENAME = "MANIFEST.json"


class MigrationWindowError(RuntimeError):
    """La ventana de migraciones no coincide exactamente con 001-010."""


def _sha256_file(path: Path) -> str:
    return migration_checksum(path.read_text(encoding="utf-8"))


def _validate_source(source_dir: Path) -> dict[int, Path]:
    """Valida el directorio origen y devuelve ``{version: path}`` para 001-010."""
    if not source_dir.is_dir():
        raise MigrationWindowError(f"El directorio de migraciones no existe: {source_dir}")

    found: dict[int, Path] = {}
    excluded_present = set()
    for path in sorted(source_dir.iterdir()):
        if path.suffix != ".sql":
            continue
        if path.is_symlink():
            raise MigrationWindowError(
                f"No se permite una migración simbólica en el origen: {path.name}"
            )
        if path.name in EXCLUDED_NAMES.values():
            excluded_present.add(path.name)
            continue
        versions = [v for v, name in EXPECTED_NAMES.items() if name == path.name]
        if not versions:
            raise MigrationWindowError(f"Migración inesperada en el origen: {path.name}")
        version = versions[0]
        if version in found:
            raise MigrationWindowError(f"Versión de migración duplicada: {version}")
        found[version] = path

    missing = [name for version, name in EXPECTED_NAMES.items() if version not in found]
    if missing:
        raise MigrationWindowError(
            "Faltan migraciones obligatorias de la ventana: " + ", ".join(missing)
        )
    if sorted(found) != list(WINDOW_VERSIONS):
        raise MigrationWindowError(
            f"La ventana debe contener exactamente las versiones {list(WINDOW_VERSIONS)}"
        )
    # Las migraciones conocidas fuera de 001-010 se enumeran explícitamente
    # como excluidas; cualquier nombre nuevo continúa fallando de forma cerrada.
    _ = excluded_present
    return found


def _manifest_for(files: list[dict[str, Any]], source_dir: Path) -> dict[str, Any]:
    return {
        "tool": "prepare_pg_migration_window",
        "window": "001-010",
        "created_at": _dt.datetime.now(_dt.UTC).isoformat(),
        "source": str(source_dir),
        "approved_sha256": {"010": APPROVED_SHA256_010},
        "files": files,
        "excluded": [
            {"version": version, "name": name} for version, name in EXCLUDED_NAMES.items()
        ],
    }


def prepare_migration_window(
    output_dir: Path | str, *, source_dir: Path | str = MIGRATIONS_PG_DIR
) -> dict[str, Any]:
    """Crea un directorio controlado con exactamente 001-010 y su manifiesto.

    El destino debe NO existir: se falla de forma cerrada para no sobrescribir
    un directorio previo sin autorización explícita. Los archivos se copian
    (nunca se enlazan), de modo que el directorio resultante no puede escapar
    del conjunto autorizado.
    """
    source = Path(source_dir).resolve()
    destination = Path(output_dir).resolve()
    if destination.exists():
        raise MigrationWindowError(
            f"El directorio de destino ya existe y no se sobrescribe: {destination}"
        )

    paths = _validate_source(source)
    files: list[dict[str, Any]] = []
    for version in WINDOW_VERSIONS:
        path = paths[version]
        checksum = _sha256_file(path)
        files.append({"version": version, "name": path.name, "sha256": checksum})

    checksum_010 = next(item["sha256"] for item in files if item["version"] == 10)
    if checksum_010 != APPROVED_SHA256_010:
        raise MigrationWindowError(
            "El SHA-256 de 010_customer_identity.sql no coincide con el aprobado"
        )

    created = False
    try:
        destination.mkdir(parents=True, exist_ok=False)
        created = True
        for item in files:
            source_path = paths[item["version"]]
            target_path = destination / item["name"]
            shutil.copyfile(source_path, target_path)
            if target_path.is_symlink() or target_path.resolve().parent != destination:
                raise MigrationWindowError(
                    f"El archivo copiado escapó del directorio controlado: {item['name']}"
                )
            if _sha256_file(target_path) != item["sha256"]:
                raise MigrationWindowError(f"El checksum copiado no coincide para {item['name']}")

        manifest = _manifest_for(files, source)
        manifest_path = destination / MANIFEST_FILENAME
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        validate_window_manifest(destination, manifest_path)
        return manifest
    except Exception:
        if created:
            shutil.rmtree(destination, ignore_errors=True)
        raise


def _manifest_files_by_version(raw_files: list[Any]) -> dict[int, dict[str, Any]]:
    by_version: dict[int, dict[str, Any]] = {}
    for item in raw_files:
        if not isinstance(item, dict):
            raise MigrationWindowError("Entrada de manifiesto inválida")
        try:
            version = int(item["version"])
            name = str(item["name"])
            checksum = str(item["sha256"])
        except (KeyError, TypeError, ValueError) as error:
            raise MigrationWindowError("Entrada de manifiesto incompleta") from error
        if version not in EXPECTED_NAMES or name != EXPECTED_NAMES[version]:
            raise MigrationWindowError(f"Nombre/versión inesperada en manifiesto: {name}")
        if version in by_version:
            raise MigrationWindowError(f"Versión duplicada en manifiesto: {version}")
        if len(checksum) != 64:
            raise MigrationWindowError(f"Checksum inválido en manifiesto para {name}")
        by_version[version] = item

    return by_version


def _window_sql_names(directory_path: Path) -> set[str]:
    actual_names = set()
    for path in sorted(directory_path.iterdir()):
        if path.suffix != ".sql":
            continue
        if path.is_symlink():
            raise MigrationWindowError(f"Archivo simbólico no permitido: {path.name}")
        if path.name not in EXPECTED_NAMES.values():
            raise MigrationWindowError(f"Migración fuera de la ventana: {path.name}")
        actual_names.add(path.name)

    return actual_names


def validate_window_manifest(directory: Path | str, manifest_path: Path | str) -> dict[str, Any]:
    """Valida un directorio controlado contra su manifiesto.

    Comprueba que haya exactamente 001-010, que los nombres y checksums
    coincidan, que 010 tenga el SHA aprobado y que no existan archivos .sql
    adicionales (011/012 u otros).
    """
    directory_path = Path(directory).resolve()
    manifest_file = Path(manifest_path)
    if not directory_path.is_dir():
        raise MigrationWindowError(f"Directorio controlado inexistente: {directory_path}")
    if not manifest_file.is_file():
        raise MigrationWindowError(f"Manifiesto inexistente: {manifest_file}")

    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise MigrationWindowError("El manifiesto no es JSON válido") from error
    if not isinstance(manifest, dict) or manifest.get("window") != "001-010":
        raise MigrationWindowError("El manifiesto no declara la ventana 001-010")
    raw_files = manifest.get("files")
    if not isinstance(raw_files, list) or len(raw_files) != len(WINDOW_VERSIONS):
        raise MigrationWindowError("El manifiesto debe listar exactamente 10 migraciones")

    by_version = _manifest_files_by_version(raw_files)

    if sorted(by_version) != list(WINDOW_VERSIONS):
        raise MigrationWindowError("El manifiesto no cubre exactamente 001-010")
    approved = manifest.get("approved_sha256")
    if not isinstance(approved, dict) or approved.get("010") != APPROVED_SHA256_010:
        raise MigrationWindowError("El manifiesto no declara el SHA aprobado de 010")
    if by_version[10]["sha256"] != approved["010"]:
        raise MigrationWindowError("El manifiesto no contiene el SHA aprobado de 010")

    actual_names = _window_sql_names(directory_path)

    expected_names = set(EXPECTED_NAMES.values())
    if actual_names != expected_names:
        missing = sorted(expected_names - actual_names)
        raise MigrationWindowError(
            "El directorio controlado no coincide con la ventana; faltan: " + ", ".join(missing)
        )

    for version in WINDOW_VERSIONS:
        path = directory_path / EXPECTED_NAMES[version]
        if _sha256_file(path) != by_version[version]["sha256"]:
            raise MigrationWindowError(f"Checksum del archivo copiado no coincide: {path.name}")
    return manifest
