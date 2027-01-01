"""Tests del directorio controlado 001-010 y del manifiesto (A-11.45 / C8-C12)."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

import scripts.migrate_pg as migrate_pg
import scripts.prepare_pg_migration_window as prepare_cli
from database import migration_window as mw
from database.pg_migrator import migration_checksum

pytestmark = pytest.mark.no_pg

REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / "migrations_pg"
PG_URL = "postgresql://turnobot:secret@localhost:5432/turnobot"


def _copy_source(tmp_path: Path) -> Path:
    source = tmp_path / "source"
    source.mkdir()
    for name in list(mw.EXPECTED_NAMES.values()) + list(mw.EXCLUDED_NAMES.values()):
        shutil.copyfile(SOURCE / name, source / name)
    return source


def _hash(path: Path) -> str:
    return migration_checksum(path.read_text(encoding="utf-8"))


def test_prepare_exactly_ten_with_manifest_and_no_011_to_015(tmp_path):
    destination = tmp_path / "window"
    original_hash = _hash(SOURCE / "010_customer_identity.sql")

    manifest = mw.prepare_migration_window(destination, source_dir=SOURCE)

    assert manifest["window"] == "001-010"
    assert [item["version"] for item in manifest["files"]] == list(range(1, 11))
    assert manifest["approved_sha256"]["010"] == mw.APPROVED_SHA256_010
    assert [item["version"] for item in manifest["excluded"]] == list(
        range(11, max(mw.EXCLUDED_NAMES) + 1)
    )
    assert (destination / mw.MANIFEST_FILENAME).is_file()

    sql_names = {path.name for path in destination.glob("*.sql")}
    assert sql_names == set(mw.EXPECTED_NAMES.values())
    assert mw.EXCLUDED_NAMES[11] not in sql_names
    assert mw.EXCLUDED_NAMES[12] not in sql_names
    assert mw.EXCLUDED_NAMES[13] not in sql_names
    assert mw.EXCLUDED_NAMES[14] not in sql_names
    assert mw.EXCLUDED_NAMES[15] not in sql_names
    assert mw.EXCLUDED_NAMES[22] not in sql_names
    assert _hash(destination / "010_customer_identity.sql") == mw.APPROVED_SHA256_010
    assert _hash(SOURCE / "010_customer_identity.sql") == original_hash


def test_missing_migration_is_rejected(tmp_path):
    source = _copy_source(tmp_path)
    (source / mw.EXPECTED_NAMES[9]).unlink()

    with pytest.raises(mw.MigrationWindowError, match="Faltan migraciones"):
        mw.prepare_migration_window(tmp_path / "window", source_dir=source)


def test_unexpected_migration_name_is_rejected(tmp_path):
    source = _copy_source(tmp_path)
    (source / "013_unexpected.sql").write_text("SELECT 1;\n", encoding="utf-8")

    with pytest.raises(mw.MigrationWindowError, match="inesperada"):
        mw.prepare_migration_window(tmp_path / "window", source_dir=source)


def test_unexpected_014_migration_is_rejected(tmp_path):
    source = _copy_source(tmp_path)
    (source / "014_agenda_future.sql").write_text("SELECT 1;\n", encoding="utf-8")

    with pytest.raises(mw.MigrationWindowError, match="inesperada"):
        mw.prepare_migration_window(tmp_path / "window", source_dir=source)


def test_duplicate_version_is_rejected(tmp_path):
    source = _copy_source(tmp_path)
    shutil.copyfile(source / mw.EXPECTED_NAMES[10], source / "010_other.sql")

    with pytest.raises(mw.MigrationWindowError, match="inesperada|duplicada"):
        mw.prepare_migration_window(tmp_path / "window", source_dir=source)


def test_wrong_010_hash_is_rejected(tmp_path):
    source = _copy_source(tmp_path)
    path = source / mw.EXPECTED_NAMES[10]
    path.write_text(path.read_text(encoding="utf-8") + "\n-- alterado\n", encoding="utf-8")

    with pytest.raises(mw.MigrationWindowError, match="SHA-256 de 010"):
        mw.prepare_migration_window(tmp_path / "window", source_dir=source)


def test_existing_destination_is_not_overwritten(tmp_path):
    source = _copy_source(tmp_path)
    destination = tmp_path / "window"
    destination.mkdir()
    sentinel = destination / "sentinel.txt"
    sentinel.write_text("no tocar", encoding="utf-8")

    with pytest.raises(mw.MigrationWindowError, match="ya existe"):
        mw.prepare_migration_window(destination, source_dir=source)

    assert sentinel.read_text(encoding="utf-8") == "no tocar"
    assert list(destination.iterdir()) == [sentinel]


def test_manifest_detects_tampered_checksum(tmp_path):
    destination = tmp_path / "window"
    mw.prepare_migration_window(destination, source_dir=SOURCE)
    manifest_path = destination / mw.MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][0]["sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(mw.MigrationWindowError, match="Checksum"):
        mw.validate_window_manifest(destination, manifest_path)


@pytest.mark.parametrize("version", [11, 12, 13, 14, 15, 22, *range(35, 44)])
def test_manifest_detects_extra_sql(tmp_path, version):
    destination = tmp_path / "window"
    mw.prepare_migration_window(destination, source_dir=SOURCE)
    shutil.copyfile(SOURCE / mw.EXCLUDED_NAMES[version], destination / mw.EXCLUDED_NAMES[version])

    with pytest.raises(mw.MigrationWindowError, match="fuera de la ventana"):
        mw.validate_window_manifest(destination, destination / mw.MANIFEST_FILENAME)


def test_manifest_detects_missing_file(tmp_path):
    destination = tmp_path / "window"
    mw.prepare_migration_window(destination, source_dir=SOURCE)
    (destination / mw.EXPECTED_NAMES[1]).unlink()

    with pytest.raises(mw.MigrationWindowError, match="faltan"):
        mw.validate_window_manifest(destination, destination / mw.MANIFEST_FILENAME)


def test_symlink_in_source_is_rejected(tmp_path):
    source = _copy_source(tmp_path)
    link = source / "013_link.sql"
    try:
        os.symlink(source / mw.EXPECTED_NAMES[1], link)
    except (OSError, NotImplementedError):
        pytest.skip("El sistema no permite crear enlaces simbólicos")

    with pytest.raises(mw.MigrationWindowError, match="simbólica"):
        mw.prepare_migration_window(tmp_path / "window", source_dir=source)


def test_prepare_cli_creates_window(tmp_path, capsys):
    destination = tmp_path / "cli-window"

    code = prepare_cli.main(["--source-dir", str(SOURCE), "--output-dir", str(destination)])

    assert code == 0
    captured = capsys.readouterr().out
    assert "Ventana preparada" in captured
    assert "011 a 015 excluidas" in captured
    assert (destination / mw.MANIFEST_FILENAME).is_file()


def test_runner_rejects_repo_directory_with_manifest(tmp_path, monkeypatch):
    destination = tmp_path / "window"
    mw.prepare_migration_window(destination, source_dir=SOURCE)
    manifest_path = destination / mw.MANIFEST_FILENAME

    def _must_not_run(*args, **kwargs):
        raise AssertionError("run_migrations no debe ejecutarse si la ventana es inválida")

    monkeypatch.setattr(migrate_pg, "run_migrations", _must_not_run)

    code = migrate_pg.main(
        [
            "--url",
            PG_URL,
            "--migrations-dir",
            str(SOURCE),
            "--require-window-manifest",
            str(manifest_path),
        ]
    )

    assert code == 1


def test_runner_accepts_valid_controlled_window(tmp_path, monkeypatch):
    destination = tmp_path / "window"
    mw.prepare_migration_window(destination, source_dir=SOURCE)
    manifest_path = destination / mw.MANIFEST_FILENAME
    captured = {}

    def _fake_run(url, **kwargs):
        captured.update(kwargs)
        from database.pg_migrator import MigrationResult

        return MigrationResult(dry_run=True, adopted=[], applied=[], pending=[], current_version=0)

    monkeypatch.setattr(migrate_pg, "run_migrations", _fake_run)

    code = migrate_pg.main(
        [
            "--url",
            PG_URL,
            "--dry-run",
            "--migrations-dir",
            str(destination),
            "--allow-external-migrations-dir",
            "--require-window-manifest",
            str(manifest_path),
        ]
    )

    assert code == 0
    assert captured["migrations_dir"] == str(destination)
