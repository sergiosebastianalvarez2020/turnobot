"""Verificación de integridad de backups de media.

Comprueba que un tarball de backup de media (turnobot-media-*.tar.gz) es válido:
- Existe y es un archivo regular (no symlink).
- Contiene un manifiesto JSON válido (manifest.json).
- Cada archivo listado en el manifiesto existe dentro del tarball.
- El SHA-256 de cada archivo extraído coincide con el manifiesto.
- El SHA-256 del tarball coincide con el sidecar .sha256.

Trabaja SIEMPRE sobre una copia temporal extraída del tarball; nunca modifica
el archivo original ni el directorio de media activo.

La verificación es read-only: nunca crea ni elimina bases de datos, ni toca
archivos de producción fuera del área temporal de verificación.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

CHUNK_SIZE = 1024 * 1024
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
BUSINESS_DIR_RE = re.compile(r"^business_\d+$")
FILENAME_RE = re.compile(r"^[A-Za-z0-9_\-]+\.(?:png|jpe?g|webp|ico|gif)$", re.IGNORECASE)
MANIFEST_NAME = "manifest.json"
MAX_FILE_COUNT = 100_000
MAX_TOTAL_BYTES = 1024 * 1024 * 1024
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
MAX_SIDECAR_BYTES = 512

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_FILE_INVALID = 3


def sha256_file(path: Path) -> str:
    """Calcula el SHA-256 de un archivo leyéndolo por chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_valid_sha256_hex(value: str) -> bool:
    """Valida que una cadena sea exactamente 64 caracteres hexadecimales."""
    return bool(SHA256_HEX_RE.fullmatch(value))


def is_safe_member_name(name: str) -> bool:
    """Valida que un nombre de archivo dentro del tarball sea seguro.

    Rechaza:
    - Rutas absolutas.
    - Referencias .. (path traversal).
    - Nombres que escapen de business_<id>/.
    """
    if not name or "\\" in name or name.startswith("/") or ".." in name.split("/"):
        return False
    parts = name.split("/")
    if len(parts) != 2:
        return False
    directory_name, file_name = parts
    return bool(BUSINESS_DIR_RE.fullmatch(directory_name) and FILENAME_RE.fullmatch(file_name))


def extract_tarball_safely(tarball_path: Path, dest_dir: Path) -> list[str]:
    """Extrae un tarball a un directorio destino validando cada entrada.

    Rechaza:
    - Enlaces simbólicos y hardlinks.
    - Archivos especiales (dispositivos, FIFOs, sockets).
    - Rutas absolutas o con .. (path traversal).
    - Rutas que escapen de business_<id>/.
    - Bombas de descompresión (tamaño excesivo).

    Devuelve la lista de rutas relativas extraídas.
    """
    extracted: list[str] = []
    seen: set[str] = set()
    total_size = 0

    with tarfile.open(tarball_path, "r|gz") as tar:
        for member in tar:
            if len(extracted) >= MAX_FILE_COUNT + 1:
                raise ValueError("Tarball excede la cantidad máxima de archivos")
            if member.name in seen:
                raise ValueError(f"Miembro duplicado en tarball: {member.name}")
            seen.add(member.name)

            # Rechazar enlaces y archivos especiales
            if member.issym() or member.islnk() or member.isdev():
                raise ValueError(f"Miembro no permitido en tarball: {member.name} (tipo especial)")
            if not member.isfile():
                raise ValueError(f"Miembro no permitido en tarball: {member.name}")

            # Validar nombre de ruta
            if member.name != MANIFEST_NAME and not is_safe_member_name(member.name):
                raise ValueError(f"Ruta insegura en tarball: {member.name}")

            # Validar tamaño
            if member.size <= 0 or member.size > MAX_FILE_BYTES:
                raise ValueError(
                    f"Tamaño no permitido en tarball: {member.name} ({member.size} bytes)"
                )
            total_size += member.size
            if total_size > MAX_TOTAL_BYTES:
                raise ValueError("Tarball excede el tamaño máximo permitido")

            # Extraer miembro
            tar.extract(member, dest_dir, filter="data")
            extracted.append(member.name)

    return extracted


def load_manifest(dest_dir: Path) -> dict[str, Any]:
    """Lee y valida el manifiesto JSON del tarball extraído."""
    manifest_path = dest_dir / MANIFEST_NAME
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise FileNotFoundError(f"Manifiesto no encontrado en el tarball: {MANIFEST_NAME}")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Manifiesto inválido (JSON mal formado): {exc}") from exc

    if not isinstance(manifest, dict):
        raise ValueError("Manifiesto inválido: no es un objeto JSON")

    required_keys = {"version", "created_at", "file_count", "total_size", "files"}
    missing = required_keys - set(manifest.keys())
    if missing:
        raise ValueError(f"Manifiesto incompleto: faltan claves {sorted(missing)}")

    if type(manifest.get("version")) is not int or manifest["version"] != 1:
        raise ValueError("Versión de manifiesto no compatible")

    media_dir = manifest.get("media_dir")
    if media_dir is not None and (
        not isinstance(media_dir, str)
        or Path(media_dir).is_absolute()
        or PurePosixPath(media_dir).is_absolute()
        or PureWindowsPath(media_dir).is_absolute()
    ):
        raise ValueError("El manifiesto contiene una ruta local absoluta")

    files = manifest.get("files")
    if not isinstance(files, dict):
        raise ValueError("Manifiesto inválido: 'files' debe ser un objeto")
    file_count = manifest.get("file_count")
    total_size = manifest.get("total_size")
    if type(file_count) is not int or file_count != len(files) or file_count > MAX_FILE_COUNT:
        raise ValueError("Cantidad de archivos inválida en manifiesto")
    if type(total_size) is not int or total_size < 0 or total_size > MAX_TOTAL_BYTES:
        raise ValueError("Tamaño total inválido en manifiesto")

    calculated_total = 0
    for rel_path, file_info in files.items():
        if not isinstance(rel_path, str) or not is_safe_member_name(rel_path):
            raise ValueError(f"Ruta insegura en manifiesto: {rel_path}")
        if not isinstance(file_info, dict):
            raise ValueError(f"Entrada de manifiesto inválida para {rel_path}")
        size = file_info.get("size")
        sha256 = file_info.get("sha256")
        if type(size) is not int or size <= 0 or size > MAX_FILE_BYTES:
            raise ValueError(f"Tamaño inválido en manifiesto para {rel_path}")
        if not isinstance(sha256, str) or not is_valid_sha256_hex(sha256):
            raise ValueError(f"SHA-256 inválido en manifiesto para {rel_path}")
        calculated_total += size
    if calculated_total != total_size:
        raise ValueError("Tamaño total del manifiesto no coincide con sus archivos")

    return manifest


def verify_manifest_members(extracted: list[str], manifest: dict[str, Any]) -> list[str]:
    """Comprueba que el tarball y el manifiesto describan exactamente los mismos archivos."""
    expected = set(manifest["files"])
    actual = set(extracted) - {MANIFEST_NAME}
    if expected != actual:
        return ["Los miembros del tarball no coinciden con las rutas del manifiesto"]
    return []


def verify_file_integrity(dest_dir: Path, manifest: dict[str, Any]) -> list[str]:
    """Verifica SHA-256 de cada archivo extraído contra el manifiesto.

    Devuelve lista de errores (vacía si todo está bien).
    """
    errors: list[str] = []
    files = manifest.get("files", {})

    for rel_path, file_info in files.items():
        if not isinstance(rel_path, str) or not is_safe_member_name(rel_path):
            errors.append(f"Ruta insegura en manifiesto: {rel_path}")
            continue
        if not isinstance(file_info, dict):
            errors.append(f"Entrada de manifiesto inválida para {rel_path}: no es un objeto")
            continue

        expected_sha = file_info.get("sha256")
        expected_size = file_info.get("size")

        if not is_valid_sha256_hex(str(expected_sha or "")):
            errors.append(f"SHA-256 inválido en manifiesto para {rel_path}")
            continue

        file_path = dest_dir / rel_path
        if not file_path.is_file() or file_path.is_symlink():
            errors.append(f"Archivo faltante o no regular en extracción: {rel_path}")
            continue

        try:
            actual_size = file_path.stat().st_size
        except OSError:
            errors.append(f"No se puede leer tamaño de {rel_path}")
            continue

        if expected_size is not None and actual_size != expected_size:
            errors.append(
                f"Tamaño distinto para {rel_path}: esperado={expected_size} actual={actual_size}"
            )
            continue

        actual_sha = sha256_file(file_path)
        if actual_sha != expected_sha:
            errors.append(
                f"SHA-256 distinto para {rel_path}: esperado={expected_sha} actual={actual_sha}"
            )

    return errors


def verify_backup(
    tarball_path: str | Path,
    sidecar_path: str | Path | None = None,
    *,
    allow_missing_sidecar: bool = False,
) -> dict[str, Any]:
    """Valida un backup de media completo.

    Devuelve un dict con el resultado:
    {
        "status": "OK" | "FAILED",
        "tarball_path": str,
        "sidecar_path": str | None,
        "file_count": int,
        "total_size": int,
        "tarball_sha256": str,
        "errors": list[str],
    }
    """
    tarball = Path(tarball_path)
    sidecar = Path(sidecar_path) if sidecar_path else Path(f"{tarball_path}.sha256")

    result: dict[str, Any] = {
        "status": "FAILED",
        "tarball_path": str(tarball_path),
        "sidecar_path": str(sidecar),
        "file_count": 0,
        "total_size": 0,
        "tarball_sha256": "",
        "verification_mode": "recoverable_set",
        "verified_elements": [],
        "missing_elements": [],
        "errors": [],
    }

    # 1. Validar existencia del tarball
    if not tarball.exists():
        result["errors"].append(f"Tarball no encontrado: {tarball_path}")
        return result
    if tarball.is_symlink() or not tarball.is_file():
        result["errors"].append(f"No es un archivo regular: {tarball_path}")
        return result
    if tarball.stat().st_size > MAX_ARCHIVE_BYTES:
        result["errors"].append("Tarball supera el tamaño comprimido máximo permitido")
        return result

    # 2. Extraer a directorio temporal
    with tempfile.TemporaryDirectory(prefix="s3_backup_verify_") as tmp:
        tmp_dir = Path(tmp)
        try:
            extracted = extract_tarball_safely(tarball, tmp_dir)
        except (tarfile.TarError, ValueError, OSError) as exc:
            result["errors"].append(f"Error extrayendo tarball: {exc}")
            return result

        # 3. Cargar manifiesto
        try:
            manifest = load_manifest(tmp_dir)
        except (FileNotFoundError, ValueError) as exc:
            result["errors"].append(str(exc))
            return result

        result["file_count"] = manifest.get("file_count", 0)
        result["total_size"] = manifest.get("total_size", 0)
        result["tarball_sha256"] = sha256_file(tarball)

        # 4. Verificar integridad de cada archivo
        result["verified_elements"].append("archive_manifest")
        member_errors = verify_manifest_members(extracted, manifest)
        if not member_errors:
            result["verified_elements"].append("archive_membership")
        result["errors"].extend(member_errors)
        file_errors = verify_file_integrity(tmp_dir, manifest)
        if not file_errors:
            result["verified_elements"].append("member_sha256")
        result["errors"].extend(file_errors)

        # 5. Verificar SHA-256 del tarball contra sidecar
        if not sidecar.exists():
            if allow_missing_sidecar and sidecar_path is None:
                result["verification_mode"] = "local_archive_only"
                result["missing_elements"].append("tarball_sidecar")
            else:
                result["errors"].append(f"Sidecar no encontrado: {sidecar_path}")
                result["missing_elements"].append("tarball_sidecar")
        elif sidecar.is_symlink() or not sidecar.is_file():
            result["errors"].append(f"Sidecar no es un archivo regular: {sidecar_path}")
        else:
            try:
                if sidecar.stat().st_size > MAX_SIDECAR_BYTES:
                    raise ValueError("Sidecar excede el tamaño máximo permitido")
                sidecar_content = sidecar.read_text(encoding="utf-8", errors="replace").strip()
                parts = sidecar_content.split()
                if len(parts) != 2:
                    result["errors"].append(f"Sidecar con formato inválido: {sidecar_path}")
                else:
                    sidecar_sha, sidecar_name = parts
                    if sidecar_name != tarball.name:
                        result["errors"].append(
                            f"Sidecar referencia archivo distinto: {sidecar_name} != {tarball.name}"
                        )
                    if not is_valid_sha256_hex(sidecar_sha):
                        result["errors"].append(f"SHA-256 inválido en sidecar: {sidecar_sha}")
                    elif sidecar_sha.lower() != result["tarball_sha256"]:
                        result["errors"].append(
                            f"SHA-256 sidecar {sidecar_sha} != tarball {result['tarball_sha256']}"
                        )
                    else:
                        result["verified_elements"].append("tarball_sidecar_sha256")
            except (OSError, ValueError) as exc:
                result["errors"].append(f"No se puede leer sidecar: {exc}")

    if result["errors"]:
        result["status"] = "FAILED"
    else:
        result["status"] = "OK"

    return result


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    tarball_path: str | None = None
    sidecar_path: str | Path | None = None
    allow_missing_sidecar = False

    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--tarball" and i + 1 < len(args):
            tarball_path = args[i + 1]
            i += 2
        elif arg == "--sidecar" and i + 1 < len(args):
            sidecar_path = args[i + 1]
            i += 2
        elif arg == "--local-archive-only":
            allow_missing_sidecar = True
            i += 1
        elif arg in ("-h", "--help"):
            print(
                "Uso: python scripts/verify_media_backup.py --tarball RUTA "
                "[--sidecar RUTA] [--local-archive-only]"
            )
            return 0
        else:
            print(f"Argumento desconocido: {arg}", file=sys.stderr)
            return EXIT_USAGE

    if not tarball_path:
        print("Falta --tarball RUTA", file=sys.stderr)
        return EXIT_USAGE

    result = verify_backup(tarball_path, sidecar_path, allow_missing_sidecar=allow_missing_sidecar)

    if result["status"] == "OK":
        print(
            f"VERIFY_MEDIA_OK mode={result['verification_mode']} "
            f"checks={','.join(result['verified_elements'])} "
            f"missing={','.join(result['missing_elements']) or 'none'} "
            f"files={result['file_count']} "
            f"size={result['total_size']} "
            f"sha256={result['tarball_sha256']} "
            f"tarball={result['tarball_path']}"
        )
        return EXIT_OK
    else:
        for err in result["errors"]:
            print(f"VERIFY_MEDIA_FAIL: {err}", file=sys.stderr)
        print(f"VERIFY_MEDIA_FAIL tarball={result['tarball_path']}", file=sys.stderr)
        return EXIT_FILE_INVALID


if __name__ == "__main__":
    raise SystemExit(main())
