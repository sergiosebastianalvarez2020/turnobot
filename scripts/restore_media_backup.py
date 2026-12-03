"""Restauración de backups de media.

Restaura un tarball de backup de media (turnobot-media-*.tar.gz) a un directorio
de destino. Todo el proceso se realiza en un directorio temporal y los archivos
se publican solo después de verificar el manifiesto y todos los SHA-256.

Protecciones de seguridad:
- Rechaza rutas absolutas.
- Rechaza path traversal (referencias ..).
- Rechaza enlaces simbólicos y hardlinks.
- Rechaza archivos especiales (dispositivos, FIFOs, sockets).
- Rechaza rutas que escapen de business_<id>/.
- No utiliza extracción tar sin validar las entradas previamente.
- Restaura primero en un directorio temporal y publica solo después de
  verificar el manifiesto y todos los SHA-256.
- Prepara y verifica el árbol completo antes de publicarlo mediante rename.
- Conserva el árbol previo como rollback al reemplazar un destino existente.
- Registra un journal para recuperar interrupciones antes de aceptar escrituras.

No modifica scripts existentes de PostgreSQL ni de subida S3; es un script
independiente y autónomo.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
import uuid
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from application.media_lock import (
    MediaLockError,
    exclusive_media_lock,
    resolve_media_dir,
    restore_journal_path,
)
from scripts.verify_media_backup import verify_backup

CHUNK_SIZE = 1024 * 1024
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
BUSINESS_DIR_RE = re.compile(r"^business_\d+$")
FILENAME_RE = re.compile(r"^[A-Za-z0-9_\-]+\.(?:png|jpe?g|webp|ico|gif)$", re.IGNORECASE)
MANIFEST_NAME = "manifest.json"
MAX_TOTAL_BYTES = 1024 * 1024 * 1024  # 1 GB máximo por backup de media
MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB máximo por archivo individual
MAX_FILE_COUNT = 100_000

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


def verify_restored_files(dest_dir: Path, manifest: dict[str, Any]) -> list[str]:
    """Verifica SHA-256 de cada archivo restaurado contra el manifiesto.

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
            errors.append(f"Archivo faltante o no regular tras restauración: {rel_path}")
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


def _verify_media_tree(media_root: Path, manifest: dict[str, Any]) -> list[str]:
    expected = set(manifest["files"])
    actual: set[str] = set()
    for path in media_root.rglob("*"):
        if path.is_symlink():
            return [f"Symlink inesperado en el árbol preparado: {path.name}"]
        if path.is_file():
            actual.add(path.relative_to(media_root).as_posix())
    if expected != actual:
        return ["El árbol preparado no coincide con las rutas del manifiesto"]
    return verify_restored_files(media_root, manifest)


def _prepare_media_tree(
    extracted_root: Path, prepared_root: Path, manifest: dict[str, Any]
) -> None:
    prepared_root.mkdir()
    for rel_path in manifest["files"]:
        if not isinstance(rel_path, str) or not is_safe_member_name(rel_path):
            raise ValueError(f"Ruta insegura en manifiesto: {rel_path}")
        source = extracted_root / rel_path
        if not source.is_file() or source.is_symlink():
            raise ValueError(f"Archivo faltante o no regular: {rel_path}")
        business_dir_name, file_name = rel_path.split("/")
        business_dir = prepared_root / business_dir_name
        business_dir.mkdir(exist_ok=True)
        destination = business_dir / file_name
        with source.open("rb") as src, destination.open("xb") as dst:
            for chunk in iter(lambda: src.read(CHUNK_SIZE), b""):
                dst.write(chunk)
        destination.chmod(0o644)

    errors = _verify_media_tree(prepared_root, manifest)
    if errors:
        raise ValueError("; ".join(errors))


def _write_restore_journal(journal_path: Path, document: dict[str, Any]) -> None:
    temporary = journal_path.with_name(f".{journal_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            json.dump(document, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(0o600)
        os.replace(temporary, journal_path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def _journal_child(target: Path, name: Any, suffix: str) -> Path | None:
    if not isinstance(name, str) or not name:
        return None
    if Path(name).name != name or not name.startswith(f".{target.name}.{suffix}-"):
        raise ValueError("Nombre de ruta inválido en el journal de restauración")
    return target.parent / name


def _recover_pending_restore(target: Path) -> str | None:
    journal = restore_journal_path(target)
    if not journal.exists():
        return None
    if journal.is_symlink() or not journal.is_file():
        raise ValueError(f"Journal de restauración no regular: {journal}")
    document = json.loads(journal.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("target") != target.name:
        raise ValueError("Journal de restauración inválido")

    rollback = _journal_child(target, document.get("rollback"), "rollback")
    work = _journal_child(target, document.get("work"), "restore-work")
    failed = _journal_child(target, document.get("failed"), "failed")
    had_target = document.get("had_target")
    phase = document.get("phase")
    files = document.get("files")
    if type(had_target) is not bool or not isinstance(phase, str):
        raise ValueError("Journal de restauración incompleto")
    if not isinstance(files, dict):
        raise ValueError("El journal no contiene el manifiesto esperado")
    journal_manifest = {"files": files}

    if target.is_symlink():
        raise ValueError("El destino de la restauración es un symlink")

    action: str
    if had_target:
        rollback_exists = rollback is not None and rollback.is_dir() and not rollback.is_symlink()
        if not target.exists() and rollback_exists:
            assert rollback is not None
            os.replace(rollback, target)
            action = "previous_directory_restored"
            document["phase"] = "rollback_restored"
            _write_restore_journal(journal, document)
        elif target.is_dir() and rollback_exists:
            errors = _verify_media_tree(target, journal_manifest)
            if errors:
                if failed is None or failed.exists():
                    raise RuntimeError("No hay una ruta segura para conservar el árbol fallido")
                assert rollback is not None
                os.replace(target, failed)
                os.replace(rollback, target)
                action = "previous_directory_restored_after_failed_publish"
            else:
                action = "new_directory_published"
        elif target.is_dir() and not rollback_exists and phase in ("prepared", "rollback_restored"):
            action = "previous_directory_unchanged"
        elif target.is_dir() and not rollback_exists and phase == "old_directory_moved":
            errors = _verify_media_tree(target, journal_manifest)
            action = "previous_directory_restored" if errors else "new_directory_published"
        else:
            raise RuntimeError(
                f"Estado ambiguo de restauración; conservar journal y revisar {journal}"
            )
    elif target.is_dir():
        errors = _verify_media_tree(target, journal_manifest)
        if errors:
            if failed is None or failed.exists():
                raise RuntimeError("No hay una ruta segura para conservar el árbol fallido")
            assert failed is not None
            os.replace(target, failed)
            action = "failed_new_directory_removed"
        else:
            action = "new_directory_published"
    elif not target.exists():
        if phase != "prepared":
            raise RuntimeError(
                f"El destino publicado no existe según el journal; conservar {journal}"
            )
        action = "publication_not_started"
    else:
        raise RuntimeError(f"Destino de restauración inválido: {target}")

    if work is not None and work.exists():
        if work.is_symlink() or not work.is_dir():
            raise ValueError("El directorio temporal del journal no es seguro")
        shutil.rmtree(work)
    journal.unlink()
    return action


def _publish_media_tree(
    prepared_root: Path,
    target: Path,
    manifest: dict[str, Any],
    *,
    replace_existing: bool,
    work_dir: Path,
) -> Path | None:
    had_target = target.exists()
    if had_target and not replace_existing:
        raise FileExistsError(
            f"El destino ya existe; use replace_existing=True tras validar el punto de recuperación: {target}"
        )
    if had_target and (target.is_symlink() or not target.is_dir()):
        raise ValueError(f"El destino existente no es un directorio regular: {target}")

    rollback = (
        target.with_name(f".{target.name}.rollback-{uuid.uuid4().hex}") if had_target else None
    )
    failed = target.with_name(f".{target.name}.failed-{uuid.uuid4().hex}")
    journal_path = restore_journal_path(target)
    journal: dict[str, Any] = {
        "version": 1,
        "target": target.name,
        "rollback": rollback.name if rollback else "",
        "work": work_dir.name,
        "failed": failed.name,
        "had_target": had_target,
        "phase": "prepared",
        "files": manifest["files"],
    }

    _write_restore_journal(journal_path, journal)
    try:
        if rollback is not None:
            os.replace(target, rollback)
            journal["phase"] = "old_directory_moved"
            _write_restore_journal(journal_path, journal)
        os.replace(prepared_root, target)
        journal["phase"] = "new_directory_published"
        _write_restore_journal(journal_path, journal)
        errors = _verify_media_tree(target, manifest)
        if errors:
            raise ValueError("; ".join(errors))
    except Exception as exc:
        try:
            if rollback is not None and rollback.exists():
                if target.exists():
                    os.replace(target, failed)
                os.replace(rollback, target)
            elif not had_target and target.exists():
                os.replace(target, failed)
            elif had_target and not target.exists():
                raise RuntimeError("El directorio anterior no está disponible para rollback")
            journal_path.unlink(missing_ok=True)
        except Exception as rollback_exc:
            raise RuntimeError(
                f"Falló la publicación ({exc}) y también el rollback ({rollback_exc}); "
                f"conservar journal {journal_path} y directorio anterior {rollback}"
            ) from rollback_exc
        raise RuntimeError(
            f"Publicación fallida; el destino anterior fue preservado/restaurado: {exc}"
        ) from exc

    try:
        journal_path.unlink()
    except OSError as exc:
        raise RuntimeError(
            f"El árbol se publicó, pero quedó pendiente el journal {journal_path}; "
            "las escrituras quedan bloqueadas hasta recuperarlo"
        ) from exc
    return rollback


def restore_media(
    tarball_path: str | Path,
    target_media_dir: str | Path | None = None,
    staging_dir: str | Path | None = None,
    *,
    replace_existing: bool = False,
) -> dict[str, Any]:
    """Restaura un backup de media desde un tarball.

    Extrae a un directorio temporal, verifica manifiesto y SHA-256 de cada
    archivo, y publica solo después de pasar todas las verificaciones.

    Returns un dict con el resultado de la operación.
    """
    tarball = Path(tarball_path).expanduser()
    result: dict[str, Any] = {
        "status": "FAILED",
        "tarball_path": str(tarball_path),
        "target_media_dir": str(target_media_dir or ""),
        "file_count": 0,
        "total_size": 0,
        "published_files": [],
        "rollback_dir": None,
        "recovery_action": None,
        "errors": [],
    }
    if target_media_dir is not None and Path(target_media_dir).expanduser().name in ("", ".", ".."):
        result["errors"].append("El destino debe ser un directorio de media nombrado")
        return result
    try:
        target = resolve_media_dir(target_media_dir)
        result["target_media_dir"] = str(target)
    except MediaLockError as exc:
        result["errors"].append(f"Configuración de media inválida: {exc}")
        return result
    staging = Path(staging_dir).expanduser().resolve() if staging_dir else target.parent

    # 1. Validar existencia del tarball
    if not tarball.exists():
        result["errors"].append(f"Tarball no encontrado: {tarball_path}")
        return result
    if not target.name or target == target.parent:
        result["errors"].append("El destino debe ser un directorio de media nombrado")
        return result
    if tarball.is_symlink() or not tarball.is_file():
        result["errors"].append(f"No es un archivo regular: {tarball_path}")
        return result
    sidecar = Path(f"{tarball}.sha256")
    verification = verify_backup(tarball, sidecar)
    if verification["status"] != "OK":
        result["errors"].extend(
            [f"Backup o sidecar inválido: {error}" for error in verification["errors"]]
        )
        return result

    if staging != target.parent:
        result["errors"].append("El staging debe estar en el mismo directorio padre que el destino")
        return result
    if target.is_symlink():
        result["errors"].append(f"El destino de restauración es un symlink: {target}")
        return result

    target.parent.mkdir(parents=True, exist_ok=True)
    staging.mkdir(parents=True, exist_ok=True)
    if staging.is_symlink():
        result["errors"].append(f"El staging no puede ser un symlink: {staging}")
        return result

    try:
        with exclusive_media_lock(target, allow_pending_restore=True):
            try:
                result["recovery_action"] = _recover_pending_restore(target)
            except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
                result["errors"].append(f"Recuperación previa requerida: {exc}")
                return result

            if target.exists() and not replace_existing:
                result["errors"].append(
                    "El destino ya existe; la restauración no sobrescribe sin replace_existing=True"
                )
                return result
            if target.exists() and (target.is_symlink() or not target.is_dir()):
                result["errors"].append(f"El destino existente no es un directorio: {target}")
                return result

            work_dir = Path(tempfile.mkdtemp(prefix=f".{target.name}.restore-work-", dir=staging))
            extract_dir = work_dir / "extract"
            prepared_root = work_dir / "prepared"
            extract_dir.mkdir()
            try:
                extracted = extract_tarball_safely(tarball, extract_dir)
                manifest = load_manifest(extract_dir)
                result["file_count"] = manifest["file_count"]
                result["total_size"] = manifest["total_size"]
                member_errors = verify_manifest_members(extracted, manifest)
                file_errors = verify_restored_files(extract_dir, manifest)
                if member_errors or file_errors:
                    raise ValueError("; ".join(member_errors + file_errors))

                _prepare_media_tree(extract_dir, prepared_root, manifest)
                rollback = _publish_media_tree(
                    prepared_root,
                    target,
                    manifest,
                    replace_existing=replace_existing,
                    work_dir=work_dir,
                )
                result["rollback_dir"] = str(rollback) if rollback else None
                result["published_files"] = [
                    str(target / rel_path) for rel_path in manifest["files"]
                ]
            except (OSError, ValueError, RuntimeError, tarfile.TarError) as exc:
                result["errors"].append(f"Restauración fallida: {exc}")
                return result
            finally:
                if work_dir.exists() and not work_dir.is_symlink():
                    shutil.rmtree(work_dir)
    except (OSError, RuntimeError, ValueError) as exc:
        result["errors"].append(f"No se pudo adquirir o completar el lock de restauración: {exc}")
        return result

    result["status"] = "OK"
    return result


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    tarball_path: str | None = None
    target_media_dir: str | None = None
    replace_existing = False

    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--tarball" and i + 1 < len(args):
            tarball_path = args[i + 1]
            i += 2
        elif arg == "--target-dir" and i + 1 < len(args):
            target_media_dir = args[i + 1]
            i += 2
        elif arg == "--replace-existing":
            replace_existing = True
            i += 1
        elif arg in ("-h", "--help"):
            print(
                "Uso: python scripts/restore_media_backup.py --tarball RUTA "
                "[--target-dir RUTA] [--replace-existing]"
            )
            return 0
        else:
            print(f"Argumento desconocido: {arg}", file=sys.stderr)
            return EXIT_USAGE

    if not tarball_path:
        print("Falta --tarball RUTA", file=sys.stderr)
        return EXIT_USAGE

    result = restore_media(tarball_path, target_media_dir, replace_existing=replace_existing)

    if result["status"] == "OK":
        print(
            f"RESTORE_MEDIA_OK files={result['file_count']} "
            f"published={len(result['published_files'])} "
            f"target={result['target_media_dir']}"
        )
        return EXIT_OK
    else:
        for err in result["errors"]:
            print(f"RESTORE_MEDIA_FAIL: {err}", file=sys.stderr)
        print(f"RESTORE_MEDIA_FAIL tarball={result['tarball_path']}", file=sys.stderr)
        return EXIT_FILE_INVALID


if __name__ == "__main__":
    raise SystemExit(main())
