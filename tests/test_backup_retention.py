from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts import backup_retention

CUSTOM_MAGIC = b"PGDMP"
NOW = datetime(2026, 11, 30, 12, 0, 0)
pytestmark = pytest.mark.no_pg


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backup_retention, "_utc_naive_now", lambda: NOW)


def dump_name(stamp: str) -> str:
    return f"turnobot-pg-{stamp}.dump"


def write_dump(directory: Path, stamp: str, content: bytes | None = None) -> Path:
    path = directory / dump_name(stamp)
    path.write_bytes(content if content is not None else CUSTOM_MAGIC + b"x" * 2048)
    return path


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def key_for(dump: Path) -> str:
    stamp = datetime.strptime(
        dump.name.removeprefix("turnobot-pg-").removesuffix(".dump"), "%Y%m%d-%H%M%S"
    )
    return f"postgres/{stamp:%Y}/{stamp:%m}/{dump.name}"


def write_sidecar(dump: Path, checksum: str) -> None:
    Path(f"{dump}.sha256").write_bytes(f"{checksum}  {dump.name}\n".encode())


def write_marker(state_dir: Path, dump: Path, checksum: str) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    marker = state_dir / f"{dump.name}.uploaded"
    marker.write_text(
        f"{checksum}  s3://{backup_retention.BUCKET}/{key_for(dump)}\n", encoding="utf-8"
    )


@pytest.fixture(autouse=True)
def manifest_signing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(backup_retention.MANIFEST_KEY_ENV, "fixture-key-not-a-production-secret")


@pytest.fixture(autouse=True)
def isolated_retention_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Aislamiento entre workers de xdist: cada test usa su propio archivo de
    # bloqueo dentro de tmp_path, ejercitando el mecanismo real (flock/msvcrt)
    # sin competir por el lock global del sistema.
    lock_path = tmp_path / "turnobot-backup-retention.lock"
    monkeypatch.setattr(backup_retention, "DEFAULT_LOCK_PATH", lock_path)
    monkeypatch.setattr(backup_retention, "DEFAULT_WINDOWS_LOCK_PATH", lock_path)


def ok_runner(path: Path) -> None:
    return None


def bad_runner(path: Path) -> None:
    raise RuntimeError("pg_restore --list inválido")


def marker_for(name: str, *, sha: str = "a" * 64, stamp: str | None = None) -> str:
    value = stamp or name.removeprefix("turnobot-pg-").removesuffix(".dump")
    timestamp = datetime.strptime(value, "%Y%m%d-%H%M%S")
    key = f"postgres/{timestamp:%Y}/{timestamp:%m}/{name}"
    return f"s3://{backup_retention.BUCKET}/{key}"


def write_orphan_marker(
    state_dir: Path, stamp: str, *, sha: str = "a" * 64, verified: bool = True
) -> str:
    state_dir.mkdir(parents=True, exist_ok=True)
    name = dump_name(stamp)
    uri = marker_for(name, sha=sha)
    (state_dir / f"{name}.uploaded").write_text(f"{sha}  {uri}\n", encoding="utf-8")
    return name


def verified_provider(
    names: set[str], *, verified: bool = True
) -> Callable[[str, dict[str, Any]], dict[str, Any]]:
    def provider(name: str, marker: dict[str, Any]) -> dict[str, Any]:
        return {
            "verified": verified and name in names,
            "remote_dump_exists": verified and name in names,
            "remote_sidecar_exists": verified and name in names,
            "remote_sha256": marker.get("sha256", ""),
            "metadata_sha256": marker.get("sha256", ""),
            "sidecar_sha256": marker.get("sha256", ""),
        }

    return provider


def all_verified_provider() -> Callable[[str, dict[str, Any]], dict[str, Any]]:
    def provider(name: str, marker: dict[str, Any]) -> dict[str, Any]:
        checksum = str(marker.get("sha256", ""))
        uri = str(marker.get("uri") or marker_for(name, sha=checksum))
        return {
            "verified": True,
            "remote_dump_exists": True,
            "remote_sidecar_exists": True,
            "remote_sha256": checksum,
            "metadata_sha256": checksum,
            "sidecar_sha256": checksum,
            "uri": uri,
            "expected_uri": uri,
            "metadata_sha_matches_marker": True,
            "remote_sha_matches_marker": True,
            "sidecar_sha_matches_marker": True,
            "sidecar_name_matches": True,
            "sidecar_size_ok": True,
        }

    return provider


def sign_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return backup_retention.sign_manifest_document({"payload": payload})


def write_delete_manifest(
    path: Path,
    backups: Path,
    state: Path,
    names: list[str],
    *,
    sha: str = "a" * 64,
    size: int = 2048,
    mtime: float = 0,
    backups_dir: Path | None = None,
    protected: list[str] | None = None,
) -> Path:
    payload = {
        "version": 1,
        "generated_at": NOW.isoformat(),
        "expires_at": (NOW + timedelta(minutes=15)).isoformat(),
        "remote_verified": True,
        "backups_dir": str(backups_dir or backups),
        "state_dir": str(state),
        "protected": protected or [],
        "keep": [],
        "delete": [{"name": name, "size": size, "sha256": sha, "mtime": mtime} for name in names],
        "investigate": [],
    }
    path.write_text(json.dumps(sign_payload(payload), indent=2), encoding="utf-8")
    return path


def prepare_apply_case(tmp_path: Path) -> tuple[Path, Path, str]:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    for stamp in ("20261125-033055", "20261120-033055", "20261115-033055", "20261015-033055"):
        make_valid(backups, state, stamp)
    candidate = make_valid(backups, state, "20261001-033055")
    old_mtime = datetime(2026, 11, 20, tzinfo=UTC).timestamp()
    for path in backups.iterdir():
        os.utime(path, (old_mtime, old_mtime))
    return backups, state, candidate


def make_valid(
    backups_dir: Path,
    state_dir: Path,
    stamp: str,
    *,
    sidecar: bool = True,
    marker: bool = True,
    content: bytes | None = None,
) -> str:
    dump = write_dump(backups_dir, stamp, content)
    checksum = sha256_of(dump)
    if sidecar:
        write_sidecar(dump, checksum)
    if marker:
        write_marker(state_dir, dump, checksum)
    return dump.name


def report_for(backups_dir: Path, state_dir: Path, **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("now", NOW)
    kwargs.setdefault("pg_restore_runner", ok_runner)
    kwargs.setdefault("remote_evidence", all_verified_provider())
    return backup_retention.plan(backups_dir, state_dir, **kwargs)


def snapshot(directory: Path) -> dict[str, tuple[int, str]]:
    return {
        path.name: (path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())
        for path in directory.iterdir()
        if path.is_file()
    }


def set_old_mtime(directory: Path) -> None:
    old_mtime = (NOW - timedelta(days=2)).replace(tzinfo=UTC).timestamp()
    for path in directory.iterdir():
        if path.is_file():
            os.utime(path, (old_mtime, old_mtime))


def group_representatives(names: list[str], key_fn: Callable[[datetime], Any]) -> set[str]:
    return set(backup_retention._latest_by_group(names, key_fn))


def seed_replacement_history(backups: Path, state: Path) -> list[str]:
    for name in sorted(backup_retention.INITIAL_PROTECTED):
        stamp = name.removeprefix("turnobot-pg-").removesuffix(".dump")
        make_valid(backups, state, stamp)
    stamps = [
        "20261201-033055",
        "20261215-033055",
        "20270101-033055",
        "20270115-033055",
        "20270201-033055",
        "20270215-033055",
        "20270301-033055",
        "20270315-033055",
        "20270401-033055",
        "20270501-033055",
    ]
    for stamp in stamps:
        make_valid(backups, state, stamp)
    set_old_mtime(backups)
    return [dump_name(stamp) for stamp in stamps]


def test_selects_three_daily_valid_backups(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    stamps = ["20261001-033055", "20261127-033055", "20261128-033055", "20261129-033055"]
    for stamp in stamps:
        make_valid(backups, state, stamp)

    report = report_for(backups, state)

    assert report["selection"]["daily"] == [dump_name(stamp) for stamp in stamps[-1:-4:-1]]


def test_selects_two_distinct_iso_weeks(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    for stamp in ("20261102-033055", "20261109-033055", "20261116-033055"):
        make_valid(backups, state, stamp)

    report = report_for(backups, state)
    weeks = {
        timestamp.isocalendar()[:2]
        for name in report["selection"]["weekly"]
        if (timestamp := backup_retention.parse_dump_timestamp(name)) is not None
    }

    assert len(weeks) == 2


def test_selects_two_distinct_months(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    for stamp in ("20260901-033055", "20261001-033055", "20261101-033055"):
        make_valid(backups, state, stamp)

    report = report_for(backups, state)
    months = {
        (timestamp.year, timestamp.month)
        for name in report["selection"]["monthly"]
        if (timestamp := backup_retention.parse_dump_timestamp(name)) is not None
    }

    assert len(months) == 2


def test_avoids_duplicates_between_categories(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    for stamp in ("20261116-033055", "20261123-033055", "20261129-033055"):
        make_valid(backups, state, stamp)

    report = report_for(backups, state)

    assert len(report["selection"]["retained"]) == len(set(report["selection"]["retained"]))
    assert len(report["keep"]) == len(set(report["keep"]))


def test_initial_protection_ends_when_replacement_set_is_valid(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    replacement = seed_replacement_history(backups, state)

    report = report_for(backups, state)
    selection = report["selection"]

    assert selection["replacement_ready"] is True
    assert report["transitional_protection_active"] is False
    assert not set(report["protected"]) & backup_retention.INITIAL_PROTECTED
    assert set(report["delete_candidates"]) & backup_retention.INITIAL_PROTECTED
    assert dump_name("20270501-033055") in report["keep"]
    assert dump_name("20270501-033055") not in report["delete_candidates"]
    assert len(selection["daily"]) == backup_retention.DAILY_KEEP == 3
    assert len(selection["weekly"]) == backup_retention.WEEKLY_KEEP == 2
    assert len(selection["monthly"]) == backup_retention.MONTHLY_KEEP == 2
    categories = [set(selection[key]) for key in ("daily", "weekly", "monthly")]
    assert sum(map(len, categories)) == len(set.union(*categories)) == 7
    assert len(selection["retained"]) == backup_retention.MAX_RECOVERY_POINTS
    assert all(report["records"][name]["remote_evidence"] is True for name in replacement)


def test_initial_protection_stays_active_without_remote_verification(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    replacement = seed_replacement_history(backups, state)

    report = report_for(backups, state, remote_evidence=None)

    assert report["replacement_ready"] is False
    assert report["transitional_protection_active"] is True
    assert set(backup_retention.INITIAL_PROTECTED) <= set(report["protected"])
    assert set(backup_retention.INITIAL_PROTECTED) <= set(report["protected_valid"])
    assert all(
        report["records"][name]["format"] == "CUSTOM"
        and report["records"][name]["sidecar_valid"] is True
        and report["records"][name]["marker_valid"] is True
        and report["records"][name]["remote_evidence"] is False
        for name in replacement
    )
    assert not set(replacement) & set(report["selection"]["retained"])


def test_initial_protection_stays_active_when_remote_verification_fails(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    replacement = seed_replacement_history(backups, state)

    report = report_for(backups, state, remote_evidence=verified_provider(set(), verified=False))

    assert report["replacement_ready"] is False
    assert report["transitional_protection_active"] is True
    assert set(backup_retention.INITIAL_PROTECTED) <= set(report["protected"])
    assert all(report["records"][name]["remote_evidence"] is False for name in replacement)
    assert all(
        report["records"][name]["investigation_category"]
        == backup_retention.INVESTIGATION_NO_REMOTE
        for name in replacement
    )
    assert not set(replacement) & set(report["selection"]["retained"])
    assert report["delete_candidates"] == []


def test_invalid_initial_protection_does_not_consume_recovery_slots(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    initial = sorted(backup_retention.INITIAL_PROTECTED)
    for name in initial:
        stamp = name.removeprefix("turnobot-pg-").removesuffix(".dump")
        write_dump(backups, stamp, content=b"")
    alternatives = [
        make_valid(backups, state, stamp)
        for stamp in ("20261201-033055", "20261208-033055", "20261215-033055", "20261222-033055")
    ]
    set_old_mtime(backups)
    before = snapshot(backups)

    report = report_for(backups, state, remote_evidence=all_verified_provider())

    assert report["replacement_ready"] is False
    assert report["transitional_protection_active"] is True
    assert set(report["protected_invalid"]) == set(initial)
    assert not set(report["selection"]["protected_present"]) & set(initial)
    assert not set(report["delete_candidates"]) & set(alternatives)
    assert set(alternatives) <= set(report["keep"])
    assert snapshot(backups) == before


def test_unverified_initial_protection_does_not_consume_recovery_slots(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    initial = sorted(
        make_valid(
            backups,
            state,
            name.removeprefix("turnobot-pg-").removesuffix(".dump"),
            sidecar=False,
            marker=False,
        )
        for name in backup_retention.INITIAL_PROTECTED
    )
    alternatives = [
        make_valid(backups, state, stamp)
        for stamp in (
            "20261201-033055",
            "20261208-033055",
            "20261215-033055",
            "20270105-033055",
            "20270202-033055",
            "20270302-033055",
        )
    ]
    set_old_mtime(backups)
    before = snapshot(backups)

    report = report_for(backups, state)

    assert report["replacement_ready"] is False
    assert report["transitional_protection_active"] is True
    assert set(report["protected_valid"]) == set(initial)
    assert report["selection"]["protected_present"] == []
    assert not set(initial) & set(report["delete_candidates"])
    assert set(alternatives) & set(report["keep"])
    assert set(alternatives) & set(report["delete_candidates"]) != set(alternatives)
    assert snapshot(backups) == before


def test_rotation_selects_distinct_categories_after_november_2026(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    replacement = seed_replacement_history(backups, state)

    report = report_for(backups, state)
    selection = report["selection"]
    categories = (selection["daily"], selection["weekly"], selection["monthly"])
    after_november = datetime(2026, 11, 30, 23, 59, 59)

    assert set(replacement) >= set(selection["retained"])
    for names in categories:
        assert all(
            (timestamp := backup_retention.parse_dump_timestamp(name)) is not None
            and timestamp > after_november
            for name in names
        )
    assert not set(selection["daily"]) & set(selection["weekly"])
    assert not set(selection["daily"]) & set(selection["monthly"])
    assert not set(selection["weekly"]) & set(selection["monthly"])
    assert len(set(selection["retained"])) == backup_retention.MAX_RECOVERY_POINTS


def test_missing_weekly_or_monthly_point_preserves_existing_coverage(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    stamps = [
        "20261201-033055",
        "20261208-033055",
        "20261215-033055",
        "20261222-033055",
        "20261229-033055",
    ]
    for stamp in stamps:
        make_valid(backups, state, stamp)
    set_old_mtime(backups)
    names = [dump_name(stamp) for stamp in stamps]

    report = report_for(backups, state)
    week_reps = group_representatives(names, lambda value: value.isocalendar()[:2])
    month_reps = group_representatives(names, lambda value: (value.year, value.month))
    preserved = (
        set(report["keep"]) | set(report["protected_valid"]) | set(report["protected_invalid"])
    )

    assert "monthly_second_point_missing" in report["selection"]["missing"]
    assert week_reps <= preserved
    assert month_reps <= preserved
    assert not set(report["delete_candidates"]) & (week_reps | month_reps)


def test_protected_valid_and_invalid_are_classified_explicitly(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    valid = make_valid(backups, state, "20261201-033055")
    invalid = make_valid(backups, state, "20261202-033055", content=b"")
    protected = frozenset({valid, invalid})

    report = report_for(backups, state, protected=protected)
    records = report["records"]

    assert records[valid]["classification"] == "PROTECTED_VALID"
    assert records[invalid]["classification"] == "PROTECTED_INVALID"
    assert valid in report["protected_valid"]
    assert valid in report["keep"]
    assert invalid in report["protected_invalid"]
    assert invalid not in report["keep"]
    assert invalid not in report["delete_candidates"]
    assert records[invalid]["recoverable"] is False


def test_insufficient_month_history_reports_missing_second_point(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    for stamp in ("20261105-033055", "20261115-033055", "20261125-033055"):
        make_valid(backups, state, stamp)

    report = report_for(backups, state)

    assert "monthly_second_point_missing" in report["selection"]["missing"]


def test_sidecar_incorrect_is_investigate(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = make_valid(backups, state, "20261001-033055")
    (backups / f"{name}.sha256").write_text("0" * 64 + f"  {name}\n", encoding="utf-8")

    report = report_for(backups, state)

    assert report["records"][name]["sidecar_valid"] is False
    assert report["records"][name]["classification"] == "INVESTIGATE"


def test_empty_dump_is_investigate(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = make_valid(backups, state, "20261001-033055", content=b"")

    report = report_for(backups, state)

    assert report["records"][name]["format"] == "EMPTY"
    assert report["records"][name]["classification"] == "INVESTIGATE"


def test_invalid_custom_dump_is_investigate(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = make_valid(backups, state, "20261001-033055", content=CUSTOM_MAGIC + b"x" * 2048)

    report = report_for(backups, state, pg_restore_runner=bad_runner)

    assert report["records"][name]["integrity_ok"] is False
    assert report["records"][name]["classification"] == "INVESTIGATE"


def test_plain_sql_recognized_without_marking_corrupt(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    sql = (
        b"-- PostgreSQL database dump\nSET client_encoding = 'UTF8';\n"
        b"COPY public.t (id) FROM stdin;\n1\n\\.\n"
    ).ljust(2048, b" ")
    name = make_valid(backups, state, "20261001-033055", content=sql)

    report = report_for(backups, state)

    assert report["records"][name]["format"] == "SQL_PLAIN"
    assert report["records"][name]["integrity_ok"] is True
    assert report["records"][name]["classification"] != "DELETE_CANDIDATE"


def test_backup_without_remote_evidence_is_investigate(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = make_valid(backups, state, "20261001-033055", marker=False)

    report = report_for(backups, state)

    assert report["records"][name]["marker_valid"] is False
    assert report["records"][name]["classification"] == "INVESTIGATE"


def test_marker_without_local_dump_is_reported_not_error(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = dump_name("20261001-033055")
    key = key_for(backups / name)
    (state / f"{name}.uploaded").write_text(
        f"{'a' * 64}  s3://{backup_retention.BUCKET}/{key}\n", encoding="utf-8"
    )

    report = report_for(backups, state, remote_evidence=None)

    assert name in report["orphan_markers"]
    assert report["delete_candidates"] == []


def test_symlink_is_investigate(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    target = backups / "real-target.dump"
    target.write_bytes(CUSTOM_MAGIC + b"x" * 2048)
    link = backups / dump_name("20261001-033055")
    try:
        link.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlinks no disponibles: {exc}")

    report = report_for(backups, state)

    assert report["records"][link.name]["symlink"] is True
    assert report["records"][link.name]["classification"] == "INVESTIGATE"


def test_recent_file_is_investigate(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = make_valid(backups, state, "20261001-033055")
    recent_mtime = NOW.replace(tzinfo=UTC).timestamp()
    os.utime(backups / name, (recent_mtime, recent_mtime))

    report = report_for(backups, state)

    assert report["records"][name]["recent"] is True
    assert report["records"][name]["classification"] == "INVESTIGATE"


def test_non_canonical_name_is_preserved(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = "turnobot-pg-20261001-033055-manual.dump"
    (backups / name).write_bytes(CUSTOM_MAGIC + b"x" * 2048)

    report = report_for(backups, state)

    assert name in report["preserved"]
    assert report["records"][name]["classification"] == "PRESERVED"


def test_lock_busy_prevents_apply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = make_valid(backups, state, "20261001-033055")
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json")

    @contextmanager
    def busy_lock(path: str | None = None) -> Iterator[None]:
        raise backup_retention.LockBusy("lock ocupado")
        yield

    monkeypatch.setattr(backup_retention, "retention_lock", busy_lock)
    provider = all_verified_provider()

    with pytest.raises(backup_retention.LockBusy):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
        )
    assert (backups / name).exists()


def test_retention_lock_fails_closed_without_os_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_import(name: str, package: str | None = None) -> Any:
        raise ImportError(name)

    monkeypatch.setattr(backup_retention.importlib, "import_module", fake_import)

    with pytest.raises(backup_retention.LockBusy, match="bloqueo|lock"):
        with backup_retention.retention_lock(str(tmp_path / "retention.lock")):
            pass


def test_retention_lock_uses_windows_backend_when_fcntl_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state: dict[str, bool] = {"locked": False}

    class FakeMsvcrt:
        LK_NBLCK = 1
        LK_UNLCK = 2

        def locking(self, fd: int, mode: int, nbytes: int) -> None:
            del fd, nbytes
            if mode == self.LK_NBLCK:
                if state["locked"]:
                    raise OSError("lock ocupado")
                state["locked"] = True
            else:
                state["locked"] = False

    backend = FakeMsvcrt()

    def fake_import(name: str, package: str | None = None) -> Any:
        if name == "fcntl":
            raise ImportError("fcntl no disponible")
        if name == "msvcrt":
            return backend
        raise ImportError(name)

    monkeypatch.setattr(backup_retention.importlib, "import_module", fake_import)
    lock_path = str(tmp_path / "retention.lock")

    with backup_retention.retention_lock(lock_path):
        assert state["locked"] is True
        with pytest.raises(backup_retention.LockBusy, match="ocupado|lock"):
            with backup_retention.retention_lock(lock_path):
                pass
    assert state["locked"] is False


def test_retention_lock_preserves_lockbusy_when_unlock_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state: dict[str, bool] = {"locked": False}
    unlock_calls: dict[str, int] = {"count": 0}

    class FakeMsvcrt:
        LK_NBLCK = 1
        LK_UNLCK = 2

        def locking(self, fd: int, mode: int, nbytes: int) -> None:
            del fd, nbytes
            if mode == self.LK_NBLCK:
                if state["locked"]:
                    raise OSError("lock ocupado")
                state["locked"] = True
                return
            unlock_calls["count"] += 1
            if unlock_calls["count"] == 1:
                raise OSError("unlock inválido")
            state["locked"] = False

    backend = FakeMsvcrt()

    def fake_import(name: str, package: str | None = None) -> Any:
        if name == "fcntl":
            raise ImportError("fcntl no disponible")
        if name == "msvcrt":
            return backend
        raise ImportError(name)

    monkeypatch.setattr(backup_retention.importlib, "import_module", fake_import)
    lock_path = str(tmp_path / "retention.lock")

    with backup_retention.retention_lock(lock_path):
        with pytest.raises(backup_retention.LockBusy, match="ocupado|lock"):
            with backup_retention.retention_lock(lock_path):
                pass

    assert unlock_calls["count"] == 1


def test_retention_lock_uses_fixed_byte_position(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state: dict[str, bool] = {"locked": False}
    positions: list[int] = []

    class FakeMsvcrt:
        LK_NBLCK = 1
        LK_UNLCK = 2

        def locking(self, fd: int, mode: int, nbytes: int) -> None:
            del nbytes
            positions.append(os.lseek(fd, 0, os.SEEK_CUR))
            if mode == self.LK_NBLCK:
                if state["locked"]:
                    raise OSError("lock ocupado")
                state["locked"] = True
            else:
                state["locked"] = False

    def fake_import(name: str, package: str | None = None) -> Any:
        if name == "fcntl":
            raise ImportError("fcntl no disponible")
        if name == "msvcrt":
            return FakeMsvcrt()
        raise ImportError(name)

    monkeypatch.setattr(backup_retention.importlib, "import_module", fake_import)

    with backup_retention.retention_lock(str(tmp_path / "retention.lock")):
        pass

    assert positions == [backup_retention.LOCK_BYTE_OFFSET, backup_retention.LOCK_BYTE_OFFSET]


def test_windows_lock_concurrent_empty_file_initialization_uses_same_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "retention.lock"
    barrier = threading.Barrier(2)
    release_barrier = threading.Barrier(2)
    guard = threading.Lock()
    locked = {"value": False}
    positions: list[int] = []
    results: list[str] = []
    errors: list[BaseException] = []

    class FakeMsvcrt:
        LK_NBLCK = 1
        LK_UNLCK = 2

        def locking(self, fd: int, mode: int, nbytes: int) -> None:
            del nbytes
            with guard:
                positions.append(os.lseek(fd, 0, os.SEEK_CUR))
            if mode == self.LK_NBLCK:
                barrier.wait(timeout=10)
                with guard:
                    acquired = not locked["value"]
                    if acquired:
                        locked["value"] = True
                release_barrier.wait(timeout=10)
                if not acquired:
                    raise OSError("lock ocupado")
            else:
                with guard:
                    locked["value"] = False

    backend = FakeMsvcrt()

    def fake_import(name: str, package: str | None = None) -> Any:
        if name == "fcntl":
            raise ImportError("fcntl no disponible")
        if name == "msvcrt":
            return backend
        raise ImportError(name)

    monkeypatch.setattr(backup_retention.importlib, "import_module", fake_import)

    def attempt() -> None:
        try:
            with backup_retention.retention_lock(str(lock_path)):
                results.append("ok")
        except backup_retention.LockBusy:
            results.append("busy")
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert not any(thread.is_alive() for thread in threads)
    assert not errors
    assert sorted(results) == ["busy", "ok"]
    assert positions
    assert all(position == backup_retention.LOCK_BYTE_OFFSET for position in positions)
    assert lock_path.read_bytes()[:1] == b"0"


def test_windows_lock_initialization_failure_is_lockbusy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locking_calls: list[int] = []

    class FakeMsvcrt:
        LK_NBLCK = 1
        LK_UNLCK = 2

        def locking(self, fd: int, mode: int, nbytes: int) -> None:
            del fd, mode, nbytes
            locking_calls.append(1)

    class FailingHandle:
        def __init__(self) -> None:
            self.closed = False

        def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
            del offset, whence
            raise OSError("seek falló")

        def close(self) -> None:
            self.closed = True

    handle = FailingHandle()

    class FailingLockPath:
        def __init__(self, value: str | Path) -> None:
            self.value = value

        def open(self, mode: str) -> FailingHandle:
            del mode
            return handle

        def __str__(self) -> str:
            return str(self.value)

    def fake_import(name: str, package: str | None = None) -> Any:
        if name == "fcntl":
            raise ImportError("fcntl no disponible")
        if name == "msvcrt":
            return FakeMsvcrt()
        raise ImportError(name)

    monkeypatch.setattr(backup_retention.importlib, "import_module", fake_import)
    monkeypatch.setattr(backup_retention, "Path", FailingLockPath)

    lock_path = str(tmp_path / "retention.lock")
    with pytest.raises(backup_retention.LockBusy, match="inicializar"):
        with backup_retention.retention_lock(lock_path):
            pass

    assert not locking_calls
    assert handle.closed


def test_apply_fails_closed_without_lock_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    provider = all_verified_provider()

    def fake_import(name: str, package: str | None = None) -> Any:
        raise ImportError(name)

    monkeypatch.setattr(backup_retention.importlib, "import_module", fake_import)

    with pytest.raises(backup_retention.LockBusy, match="bloqueo|lock"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )
    assert (backups / candidate).exists()


def test_manifest_tampered_rejected(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = make_valid(backups, state, "20261001-033055")
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json")
    raw = manifest.read_text(encoding="utf-8")
    manifest.write_text(raw.replace(name, "turnobot-pg-19990101-000000.dump"), encoding="utf-8")

    with pytest.raises(ValueError, match="manifiesto"):
        backup_retention.load_manifest(manifest)
    assert (backups / name).exists()


def test_apply_deletes_only_exact_manifest_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    for stamp in ("20261125-033055", "20261120-033055", "20261115-033055", "20261015-033055"):
        make_valid(backups, state, stamp)
    candidate = make_valid(backups, state, "20261001-033055")
    old_mtime = datetime(2026, 11, 20, 0, 0, 0, tzinfo=UTC).timestamp()
    for path in backups.iterdir():
        os.utime(path, (old_mtime, old_mtime))
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json")

    @contextmanager
    def unlocked_lock(path: str | None = None) -> Iterator[None]:
        yield

    monkeypatch.setattr(backup_retention, "retention_lock", unlocked_lock)

    result = backup_retention.apply_manifest(
        manifest,
        backups_dir=backups,
        state_dir=state,
        pg_restore_runner=ok_runner,
        remote_evidence=all_verified_provider(),
    )

    assert result["deleted"] == [candidate]
    assert result["sidecar_deleted"] == [f"{candidate}.sha256"]
    assert not (backups / candidate).exists()
    assert not (backups / f"{candidate}.sha256").exists()
    assert (state / f"{candidate}.uploaded").exists()
    assert (backups / dump_name("20261125-033055")).exists()


def test_initial_protected_points_always_kept(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    protected = "turnobot-pg-20261124-033055.dump"
    write_dump(backups, "20261124-033055")

    report = report_for(backups, state)

    assert protected in backup_retention.INITIAL_PROTECTED
    assert report["records"][protected]["classification"] == "PROTECTED_VALID"
    assert protected in report["protected_valid"]


def test_dry_run_does_not_modify_files(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    make_valid(backups, state, "20261001-033055")
    before = snapshot(backups)

    rc = backup_retention.main(
        [
            "--mode",
            "dry-run",
            "--backups-dir",
            str(backups),
            "--state-dir",
            str(state),
            "--now",
            NOW.isoformat(),
            "--pg-restore-runner",
            "ok",
        ]
    )

    assert rc == backup_retention.EXIT_OK
    assert snapshot(backups) == before


def test_apply_requires_manifest_without_execution(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    make_valid(backups, state, "20261001-033055")
    before = snapshot(backups)

    rc = backup_retention.main(["--mode", "apply", "--backups-dir", str(backups)])

    assert rc == backup_retention.EXIT_USAGE
    assert snapshot(backups) == before


def test_delete_candidate_requires_all_conditions(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    make_valid(backups, state, "20261125-033055")
    make_valid(backups, state, "20261120-033055")
    make_valid(backups, state, "20261115-033055")
    make_valid(backups, state, "20261015-033055")
    candidate = make_valid(backups, state, "20261001-033055")
    old_mtime = (NOW - timedelta(days=1)).replace(tzinfo=UTC).timestamp()
    for path in backups.iterdir():
        os.utime(path, (old_mtime, old_mtime))

    report = report_for(backups, state)

    assert report["records"][candidate]["classification"] == "DELETE_CANDIDATE"
    assert report["records"][candidate]["integrity_ok"] is True
    assert report["records"][candidate]["sidecar_valid"] is True
    assert report["records"][candidate]["marker_valid"] is True


def test_verified_marker_without_local_dump_is_classified(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = write_orphan_marker(state, "20261118-061126")
    before = snapshot(state)

    report = report_for(backups, state, remote_evidence=verified_provider({name}))

    record = report["records"][name]
    assert record["kind"] == "MARKER"
    assert record["classification"] == backup_retention.INVESTIGATION_REMOTE_MARKER
    assert record["investigation_category"] == backup_retention.INVESTIGATION_REMOTE_MARKER
    assert record["remote_evidence"] is True
    assert name in report["remote_markers_without_local_copy"]
    assert name not in report["orphan_markers"]
    assert name not in report["delete_candidates"]
    assert name not in report["investigate"]
    assert snapshot(state) == before


def test_unverified_marker_without_local_dump_remains_orphan(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = write_orphan_marker(state, "20261119-033055")

    report = report_for(backups, state, remote_evidence=verified_provider(set()))

    assert name in report["orphan_markers"]
    assert name not in report["remote_markers_without_local_copy"]
    assert report["records"][name]["investigation_category"] == (
        backup_retention.INVESTIGATION_NO_REMOTE
    )
    assert "orphan_upload_markers_present" in report["findings"]


def test_two_november_dates_are_not_two_monthly_points(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    for stamp in ("20261105-033055", "20261110-033055", "20261120-033055"):
        make_valid(backups, state, stamp)

    report = report_for(backups, state)

    months = {
        (timestamp.year, timestamp.month)
        for name in report["selection"]["monthly"]
        if (timestamp := backup_retention.parse_dump_timestamp(name)) is not None
    }
    assert len(months) == len(report["selection"]["monthly"])
    assert "monthly_second_point_missing" in report["selection"]["missing"]


def test_missing_month_does_not_add_delete_candidates(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    for stamp in (
        "20261101-033055",
        "20261102-033055",
        "20261109-033055",
        "20261116-033055",
        "20261123-033055",
        "20261129-033055",
    ):
        make_valid(backups, state, stamp)

    report = report_for(backups, state)

    assert "monthly_second_point_missing" in report["selection"]["missing"]
    assert len(report["selection"]["monthly"]) == 1
    assert all(
        (timestamp.year, timestamp.month) == (2026, 11)
        for name in report["delete_candidates"]
        if (timestamp := backup_retention.parse_dump_timestamp(name)) is not None
    )
    assert not (set(report["delete_candidates"]) & set(backup_retention.INITIAL_PROTECTED))


def test_protected_points_kept_when_history_missing(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    protected = sorted(backup_retention.INITIAL_PROTECTED)
    for name in protected:
        stamp = name.removeprefix("turnobot-pg-").removesuffix(".dump")
        write_dump(backups, stamp, content=b"")

    report = report_for(backups, state)

    assert all(name in report["protected_invalid"] for name in protected)
    assert all(name not in report["keep"] for name in protected)
    assert all(name not in report["delete_candidates"] for name in protected)
    assert all((backups / name).exists() for name in protected)


def test_investigation_categories_are_structured(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    no_sidecar = make_valid(backups, state, "20261101-033055", sidecar=False)
    no_remote = make_valid(backups, state, "20261102-033055", marker=False)
    empty = make_valid(backups, state, "20261103-033055", content=b"")
    sql = (
        b"-- PostgreSQL database dump\nSET client_encoding = 'UTF8';\n"
        b"COPY public.t (id) FROM stdin;\n1\n\\.\n"
    ).ljust(2048, b" ")
    plain_sql = make_valid(backups, state, "20261104-033055", content=sql)
    other = make_valid(backups, state, "20261105-033055", content=b"UNKNOWN" * 400)
    noncanonical = "turnobot-pg-20261106-033055-manual.dump"
    (backups / noncanonical).write_bytes(CUSTOM_MAGIC + b"x" * 2048)

    report = report_for(backups, state)

    assert report["records"][no_sidecar]["investigation_category"] == (
        backup_retention.INVESTIGATION_NO_SIDECAR
    )
    assert report["records"][no_remote]["investigation_category"] == (
        backup_retention.INVESTIGATION_NO_REMOTE
    )
    assert report["records"][empty]["investigation_category"] == (
        backup_retention.INVESTIGATION_EMPTY
    )
    assert report["records"][plain_sql]["investigation_category"] == (
        backup_retention.INVESTIGATION_SQL_PLAIN
    )
    assert report["records"][other]["investigation_category"] == (
        backup_retention.INVESTIGATION_OTHER
    )
    assert report["records"][noncanonical]["investigation_category"] == (
        backup_retention.INVESTIGATION_NON_CANONICAL
    )
    categories = report["investigation_categories"]
    assert categories[backup_retention.INVESTIGATION_NO_SIDECAR] >= 1
    assert categories[backup_retention.INVESTIGATION_NO_REMOTE] >= 1
    assert categories[backup_retention.INVESTIGATION_EMPTY] >= 1
    assert categories[backup_retention.INVESTIGATION_SQL_PLAIN] >= 1
    assert categories[backup_retention.INVESTIGATION_OTHER] >= 1
    assert categories[backup_retention.INVESTIGATION_NON_CANONICAL] >= 1
    assert report["delete_candidates"] == []


def test_manifest_signing_key_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(backup_retention.MANIFEST_KEY_ENV, raising=False)
    with pytest.raises(ValueError, match="clave|firma"):
        backup_retention.sign_manifest_document({"payload": {}})


def test_expired_manifest_rejected(tmp_path: Path) -> None:
    backups, state, _ = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    later = NOW + timedelta(hours=1)

    with pytest.raises(ValueError, match="expirado"):
        backup_retention.load_manifest(manifest, now=later)


def test_manifest_without_signature_rejected(tmp_path: Path) -> None:
    backups, state, _ = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    document = json.loads(manifest.read_text(encoding="utf-8"))
    document.pop("signature")
    manifest.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(ValueError, match="firma"):
        backup_retention.load_manifest(manifest, now=NOW)


def test_manifest_signature_tampering_rejected(tmp_path: Path) -> None:
    backups, state, _ = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    document = json.loads(manifest.read_text(encoding="utf-8"))
    document["payload"]["keep"].append("turnobot-pg-19990101-000000.dump")
    manifest.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(ValueError, match="manifiesto|firma"):
        backup_retention.load_manifest(manifest, now=NOW)


@pytest.mark.parametrize(
    "bad_name",
    [
        "../outside.dump",
        "/tmp/turnobot-pg-20261101-000000.dump",
        "state/turnobot-pg-20261101-000000.dump.uploaded",
        "turnobot-pg-20261101-000000.dump.sha256",
        "s3://bucket/turnobot-pg-20261101-000000.dump",
        "turnobot-pg-20261101-000000.dump/../outside.dump",
    ],
)
def test_apply_rejects_unsafe_names(tmp_path: Path, bad_name: str) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    manifest = write_delete_manifest(tmp_path / "manifest.json", backups, state, [bad_name])
    provider = all_verified_provider()

    with pytest.raises(ValueError, match="manifiesto|ruta|nombre"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )


def test_apply_rejects_symlink_candidate(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = dump_name("20261101-033055")
    outside = tmp_path / "outside.dump"
    outside.write_bytes(CUSTOM_MAGIC + b"x" * 2048)
    link = backups / name
    try:
        link.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"symlinks no disponibles: {exc}")
    manifest = write_delete_manifest(tmp_path / "manifest.json", backups, state, [name])
    provider = all_verified_provider()

    with pytest.raises(ValueError, match="simbólico|regular"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )
    assert link.exists()


def test_apply_rejects_content_changed_after_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    (backups / candidate).write_bytes(CUSTOM_MAGIC + b"y" * 4096)

    @contextmanager
    def unlocked_lock(path: str | None = None) -> Iterator[None]:
        yield

    monkeypatch.setattr(backup_retention, "retention_lock", unlocked_lock)
    provider = all_verified_provider()

    with pytest.raises(ValueError, match="checksum|tamaño|cambió"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )
    assert (backups / candidate).exists()


def test_apply_rejects_mtime_changed_after_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    future = NOW.replace(tzinfo=UTC).timestamp() + 600
    os.utime(backups / candidate, (future, future))

    @contextmanager
    def unlocked_lock(path: str | None = None) -> Iterator[None]:
        yield

    monkeypatch.setattr(backup_retention, "retention_lock", unlocked_lock)
    provider = all_verified_provider()

    with pytest.raises(ValueError, match="mtime|cambió"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )
    assert (backups / candidate).exists()


def test_apply_holds_lock_through_preflight_and_deletion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    active = {"locked": False}

    @contextmanager
    def tracked_lock(path: str | None = None) -> Iterator[None]:
        active["locked"] = True
        try:
            yield
        finally:
            active["locked"] = False

    original_plan = backup_retention.plan
    original_unlink = Path.unlink

    def checked_plan(*args: Any, **kwargs: Any) -> dict[str, Any]:
        assert active["locked"] is True
        return original_plan(*args, **kwargs)

    def checked_unlink(path: Path, *args: Any, **kwargs: Any) -> None:
        assert active["locked"] is True
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(backup_retention, "retention_lock", tracked_lock)
    monkeypatch.setattr(backup_retention, "plan", checked_plan)
    monkeypatch.setattr(Path, "unlink", checked_unlink)

    result = backup_retention.apply_manifest(
        manifest,
        backups_dir=backups,
        state_dir=state,
        pg_restore_runner=ok_runner,
        remote_evidence=all_verified_provider(),
        now=NOW,
    )

    assert result["deleted"] == [candidate]
    assert active["locked"] is False


def test_apply_manifest_excludes_markers_sidecars_and_s3(tmp_path: Path) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    document = json.loads(manifest.read_text(encoding="utf-8"))

    delete_names = [item["name"] for item in document["payload"]["delete"]]
    assert candidate in delete_names
    assert all(name.endswith(".dump") for name in delete_names)
    assert all("/" not in name and "\\" not in name for name in delete_names)
    assert all(
        not name.endswith(".sha256") and not name.endswith(".uploaded") for name in delete_names
    )
    assert "s3://" not in json.dumps(document["payload"]["delete"])
    sidecar_names = [item["name"] for item in document["payload"]["sidecar_cleanup"]]
    assert sidecar_names == [f"{candidate}.sha256"]
    assert all(name.endswith(".dump.sha256") for name in sidecar_names)


def test_apply_cleans_manifest_sidecar_and_keeps_upload_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)

    @contextmanager
    def unlocked_lock(path: str | None = None) -> Iterator[None]:
        yield

    monkeypatch.setattr(backup_retention, "retention_lock", unlocked_lock)

    result = backup_retention.apply_manifest(
        manifest,
        backups_dir=backups,
        state_dir=state,
        pg_restore_runner=ok_runner,
        remote_evidence=all_verified_provider(),
        now=NOW,
    )

    assert result["sidecar_deleted"] == [f"{candidate}.sha256"]
    assert not (backups / candidate).exists()
    assert not (backups / f"{candidate}.sha256").exists()
    assert (state / f"{candidate}.uploaded").exists()


def test_apply_rejects_sidecar_changed_after_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    sidecar = backups / f"{candidate}.sha256"
    sidecar.write_text("0" * 64 + f"  {candidate}\n", encoding="utf-8")

    @contextmanager
    def unlocked_lock(path: str | None = None) -> Iterator[None]:
        yield

    monkeypatch.setattr(backup_retention, "retention_lock", unlocked_lock)
    provider = all_verified_provider()

    with pytest.raises(ValueError, match="sidecar|checksum|cambió"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )
    assert (backups / candidate).exists()
    assert sidecar.exists()


def test_apply_revalidates_candidate_before_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    original_plan = backup_retention.plan
    calls: dict[str, int] = {"count": 0}

    def plan_then_mutate(*args: Any, **kwargs: Any) -> dict[str, Any]:
        calls["count"] += 1
        if calls["count"] == 2:
            (backups / candidate).write_bytes(CUSTOM_MAGIC + b"z" * 4096)
        return original_plan(*args, **kwargs)

    @contextmanager
    def unlocked_lock(path: str | None = None) -> Iterator[None]:
        yield

    monkeypatch.setattr(backup_retention, "retention_lock", unlocked_lock)
    monkeypatch.setattr(backup_retention, "plan", plan_then_mutate)
    provider = all_verified_provider()

    with pytest.raises(ValueError, match="candidato|cambió|checksum"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )
    assert (backups / candidate).exists()
    assert calls["count"] >= 2


def test_apply_revalidates_candidate_after_sidecar_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    original_validate = backup_retention._validate_sidecar_entry
    calls: dict[str, int] = {"count": 0}

    def validate_then_mutate(expected_backups: Path, item: dict[str, Any]) -> Path:
        calls["count"] += 1
        result = original_validate(expected_backups, item)
        if calls["count"] == 2:
            (backups / candidate).write_bytes(CUSTOM_MAGIC + b"z" * 4096)
        return result

    @contextmanager
    def unlocked_lock(path: str | None = None) -> Iterator[None]:
        yield

    monkeypatch.setattr(backup_retention, "retention_lock", unlocked_lock)
    monkeypatch.setattr(backup_retention, "_validate_sidecar_entry", validate_then_mutate)

    remote_evidence = all_verified_provider()
    with pytest.raises(ValueError, match="contenido|cambió|checksum"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=remote_evidence,
            now=NOW,
        )
    assert (backups / candidate).exists()


def test_apply_rejects_manifest_for_another_backups_dir(tmp_path: Path) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    other = tmp_path / "other-backups"
    other.mkdir()
    manifest = write_delete_manifest(
        tmp_path / "manifest.json", backups, state, [candidate], backups_dir=other
    )
    provider = all_verified_provider()

    with pytest.raises(ValueError, match="backups_dir|manifiesto"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )
    assert (backups / candidate).exists()


def test_main_dry_run_json_and_text(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    common = [
        "--backups-dir",
        str(backups),
        "--state-dir",
        str(state),
        "--now",
        NOW.isoformat(),
        "--pg-restore-runner",
        "ok",
    ]

    assert backup_retention.main([*common, "--json"]) == backup_retention.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["generated_at"] == NOW.isoformat()

    assert backup_retention.main(common) == backup_retention.EXIT_OK
    output = capsys.readouterr().out
    assert "GENERATED_AT=" in output
    assert "DRY_RUN sin cambios en disco" in output


def test_main_plan_mode_prints_plan_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()

    code = backup_retention.main(
        [
            "--mode",
            "plan",
            "--backups-dir",
            str(backups),
            "--state-dir",
            str(state),
            "--now",
            NOW.isoformat(),
            "--pg-restore-runner",
            "ok",
        ]
    )

    assert code == backup_retention.EXIT_OK
    assert "PLAN_MODE sin cambios en disco" in capsys.readouterr().out


def test_main_reports_plan_failure(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = backup_retention.main(
        [
            "--backups-dir",
            str(tmp_path / "missing"),
            "--state-dir",
            str(tmp_path / "state"),
            "--now",
            NOW.isoformat(),
        ]
    )

    assert code == backup_retention.EXIT_PLAN_FAILED
    assert "ERROR:" in capsys.readouterr().err


def test_main_apply_requires_manifest(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = backup_retention.main(
        ["--mode", "apply", "--backups-dir", str(tmp_path), "--state-dir", str(tmp_path)]
    )

    assert code == backup_retention.EXIT_USAGE
    assert "--manifest" in capsys.readouterr().err


def test_main_apply_reports_manifest_invalid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(backup_retention, "s3_remote_evidence_provider", all_verified_provider)
    code = backup_retention.main(
        [
            "--mode",
            "apply",
            "--backups-dir",
            str(tmp_path),
            "--state-dir",
            str(tmp_path),
            "--manifest",
            str(tmp_path / "missing.json"),
            "--remote-verify",
            "--now",
            NOW.isoformat(),
        ]
    )

    assert code == backup_retention.EXIT_MANIFEST_INVALID
    assert "manifiesto" in capsys.readouterr().err


def test_main_apply_success(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    monkeypatch.setattr(backup_retention, "s3_remote_evidence_provider", all_verified_provider)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)

    code = backup_retention.main(
        [
            "--mode",
            "apply",
            "--backups-dir",
            str(backups),
            "--state-dir",
            str(state),
            "--manifest",
            str(manifest),
            "--lock-path",
            str(tmp_path / "retention.lock"),
            "--remote-verify",
            "--now",
            NOW.isoformat(),
            "--pg-restore-runner",
            "ok",
        ]
    )

    assert code == backup_retention.EXIT_OK
    assert f"APPLY_OK deleted={candidate}" in capsys.readouterr().out
    assert not (backups / candidate).exists()


def test_main_remote_verify_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    name = write_orphan_marker(state, "20261118-061126")
    monkeypatch.setattr(
        backup_retention, "s3_remote_evidence_provider", lambda: verified_provider({name})
    )

    code = backup_retention.main(
        [
            "--backups-dir",
            str(backups),
            "--state-dir",
            str(state),
            "--now",
            NOW.isoformat(),
            "--pg-restore-runner",
            "ok",
            "--remote-verify",
        ]
    )

    assert code == backup_retention.EXIT_OK
    assert f"REMOTE_MARKERS_WITHOUT_LOCAL_COPY={name}" in capsys.readouterr().out


class FakeBody:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.closed = False

    def read(self, size: int = -1) -> bytes:
        if size < 0 or len(self.data) <= size:
            result, self.data = self.data, b""
            return result
        result, self.data = self.data[:size], self.data[size:]
        return result

    def close(self) -> None:
        self.closed = True


class FakeS3Client:
    def __init__(
        self, content: bytes, checksum: str, *, sidecar_name: str | None = None, fail: bool = False
    ) -> None:
        self.content = content
        self.checksum = checksum
        self.sidecar_name = sidecar_name
        self.fail = fail
        self.bodies: list[FakeBody] = []

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        assert Bucket == backup_retention.BUCKET
        if self.fail:
            raise RuntimeError("head_object falló")
        if Key.endswith(".sha256"):
            return {"ContentLength": backup_retention.SIDECAR_BYTES}
        return {"ContentLength": len(self.content), "Metadata": {"sha256": self.checksum}}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        assert Bucket == backup_retention.BUCKET
        if Key.endswith(".sha256"):
            name = self.sidecar_name or ""
            body = FakeBody(f"{self.checksum}  {name}\n".encode())
        else:
            body = FakeBody(self.content)
        self.bodies.append(body)
        return {"Body": body}


def install_fake_boto3(monkeypatch: pytest.MonkeyPatch, client: FakeS3Client) -> None:
    def import_module(name: str) -> Any:
        if name == "botocore.config":
            return SimpleNamespace(Config=lambda **kwargs: dict(kwargs))

        def factory(service: str, region_name: str, config: dict[str, Any]) -> FakeS3Client:
            assert name == "boto3"
            assert service == "s3"
            assert region_name == backup_retention.REGION
            assert config["connect_timeout"] == 10
            assert config["read_timeout"] == 60
            assert config["retries"] == {"max_attempts": 3, "mode": "standard"}
            return client

        return SimpleNamespace(client=factory)

    monkeypatch.setattr(backup_retention.importlib, "import_module", import_module)


def test_s3_remote_evidence_provider_verifies_dump_and_sidecar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = dump_name("20261118-061126")
    content = CUSTOM_MAGIC + b"x" * 2048
    checksum = hashlib.sha256(content).hexdigest()
    client = FakeS3Client(content, checksum, sidecar_name=name)
    install_fake_boto3(monkeypatch, client)

    evidence = backup_retention.s3_remote_evidence_provider()(
        name, {"uri": marker_for(name, sha=checksum), "sha256": checksum}
    )

    assert all(body.closed for body in client.bodies)
    assert evidence["verified"] is True
    assert evidence["remote_sha256"] == checksum
    assert evidence["metadata_sha_matches_marker"] is True
    assert evidence["remote_sha_matches_marker"] is True
    assert evidence["sidecar_sha_matches_marker"] is True
    assert evidence["sidecar_name_matches"] is True
    assert evidence["sidecar_size_ok"] is True


def test_s3_remote_evidence_provider_rejects_sidecar_name_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = dump_name("20261118-061126")
    content = CUSTOM_MAGIC + b"x" * 2048
    checksum = hashlib.sha256(content).hexdigest()
    install_fake_boto3(
        monkeypatch, FakeS3Client(content, checksum, sidecar_name=dump_name("19990101-000000"))
    )

    evidence = backup_retention.s3_remote_evidence_provider()(
        name, {"uri": marker_for(name, sha=checksum), "sha256": checksum}
    )

    assert evidence["verified"] is False
    assert evidence["sidecar_name_matches"] is False


@pytest.mark.parametrize(
    "uri",
    [
        "s3://wrong-bucket/postgres/2026/11/turnobot-pg-20261118-061126.dump",
        f"s3://{backup_retention.BUCKET}/postgres/1999/01/turnobot-pg-20261118-061126.dump",
    ],
)
def test_s3_remote_evidence_provider_rejects_uri_mismatch(
    monkeypatch: pytest.MonkeyPatch, uri: str
) -> None:
    name = dump_name("20261118-061126")
    install_fake_boto3(monkeypatch, FakeS3Client(b"", "a" * 64, sidecar_name=name))

    evidence = backup_retention.s3_remote_evidence_provider()(
        name, {"uri": uri, "sha256": "a" * 64}
    )

    assert evidence["verified"] is False
    assert "error" not in evidence


def test_s3_remote_evidence_provider_reports_client_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    name = dump_name("20261118-061126")
    install_fake_boto3(monkeypatch, FakeS3Client(b"", "a" * 64, sidecar_name=name, fail=True))

    evidence = backup_retention.s3_remote_evidence_provider()(
        name, {"uri": marker_for(name, sha="a" * 64), "sha256": "a" * 64}
    )

    assert evidence["verified"] is False
    assert evidence["error"] == "RuntimeError"


def test_parse_upload_marker_rejects_non_file_marker(tmp_path: Path) -> None:
    name = dump_name("20261118-061126")
    marker = tmp_path / f"{name}.uploaded"
    marker.mkdir()

    record = backup_retention.parse_upload_marker(marker, name)

    assert record["reasons"] == ["MARKER_INVALID"]
    assert record["investigation_category"] == backup_retention.INVESTIGATION_NO_REMOTE


def test_parse_upload_marker_rejects_unreadable_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = dump_name("20261118-061126")
    marker = tmp_path / f"{name}.uploaded"
    marker.write_text("a" * 64, encoding="utf-8")

    def fail_open(path: Path, *args: Any, **kwargs: Any) -> Any:
        raise OSError("lectura fallida")

    monkeypatch.setattr(Path, "open", fail_open)
    record = backup_retention.parse_upload_marker(marker, name)

    assert record["reasons"] == ["MARKER_UNREADABLE"]


def test_parse_upload_marker_rejects_bad_format(tmp_path: Path) -> None:
    name = dump_name("20261118-061126")
    marker = tmp_path / f"{name}.uploaded"
    marker.write_text("only-one-token\n", encoding="utf-8")

    record = backup_retention.parse_upload_marker(marker, name)

    assert record["reasons"] == ["MARKER_FORMAT_INVALID"]


def test_load_manifest_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no se pudo leer"):
        backup_retention.load_manifest(tmp_path / "missing.json")


def test_load_manifest_rejects_non_object_document(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text("[]", encoding="utf-8")

    with pytest.raises(ValueError, match="estructura incorrecta"):
        backup_retention.load_manifest(manifest)


def test_load_manifest_rejects_missing_payload(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"checksum": "x", "signature": {"algorithm": "hmac-sha256", "value": "x"}}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="payload"):
        backup_retention.load_manifest(manifest)


def test_load_manifest_rejects_unsupported_version(tmp_path: Path) -> None:
    payload = {
        "version": 2,
        "generated_at": NOW.isoformat(),
        "expires_at": (NOW + timedelta(minutes=15)).isoformat(),
        "backups_dir": str(tmp_path),
        "state_dir": str(tmp_path),
        "protected": [],
        "keep": [],
        "delete": [],
        "investigate": [],
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(sign_payload(payload)), encoding="utf-8")

    with pytest.raises(ValueError, match="versión"):
        backup_retention.load_manifest(manifest, now=NOW)


def test_load_manifest_rejects_malformed_expiry(tmp_path: Path) -> None:
    payload = {
        "version": 1,
        "generated_at": NOW.isoformat(),
        "expires_at": "not-a-date",
        "backups_dir": str(tmp_path),
        "state_dir": str(tmp_path),
        "protected": [],
        "keep": [],
        "delete": [],
        "investigate": [],
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(sign_payload(payload)), encoding="utf-8")

    with pytest.raises(ValueError, match="vigencia mal formada"):
        backup_retention.load_manifest(manifest, now=NOW)


def test_apply_rejects_non_list_delete(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    payload = {
        "version": 1,
        "generated_at": NOW.isoformat(),
        "expires_at": (NOW + timedelta(minutes=15)).isoformat(),
        "backups_dir": str(backups),
        "state_dir": str(state),
        "protected": [],
        "keep": [],
        "delete": "bad",
        "investigate": [],
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(sign_payload(payload)), encoding="utf-8")
    provider = all_verified_provider()

    with pytest.raises(ValueError, match="delete debe ser una lista"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )


def test_apply_rejects_manifest_entry_not_in_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = write_dump(backups, "20261101-033055").name
    manifest = write_delete_manifest(tmp_path / "manifest.json", backups, state, [name])
    original_plan = backup_retention.plan

    def plan_without_candidate(*args: Any, **kwargs: Any) -> dict[str, Any]:
        report = original_plan(*args, **kwargs)
        report["records"].pop(name, None)
        return report

    monkeypatch.setattr(backup_retention, "plan", plan_without_candidate)
    provider = all_verified_provider()

    with pytest.raises(ValueError, match="no existe en preflight"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )


@pytest.mark.parametrize(
    "value", ["2026-11-30T12:00:00Z", "2026-11-30T12:00:00+00:00", "2026-11-30T12:00:00"]
)
def test_parse_now_normalizes_offsets(value: str) -> None:
    assert backup_retention.parse_now(value) == NOW


def test_plan_accepts_timezone_aware_now(tmp_path: Path) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)

    report = report_for(backups, state, now=NOW.replace(tzinfo=UTC))

    assert candidate in report["delete_candidates"]


def test_parse_dump_timestamp_rejects_ambiguous_padding() -> None:
    assert backup_retention.parse_dump_timestamp("turnobot-pg-2026111-033055.dump") is None
    assert backup_retention.parse_dump_timestamp("turnobot-pg-20261101-033055.dump") is not None


def test_load_manifest_accepts_timezone_aware_dates(tmp_path: Path) -> None:
    payload = {
        "version": 1,
        "generated_at": "2026-11-30T12:00:00+00:00",
        "expires_at": "2026-11-30T12:15:00+00:00",
        "backups_dir": str(tmp_path),
        "state_dir": str(tmp_path),
        "protected": [],
        "keep": [],
        "delete": [],
        "investigate": [],
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(sign_payload(payload)), encoding="utf-8")

    document = backup_retention.load_manifest(manifest, now=NOW)

    assert document["payload"]["version"] == 1


def test_load_manifest_rejects_ttl_over_limit(tmp_path: Path) -> None:
    payload = {
        "version": 1,
        "generated_at": NOW.isoformat(),
        "expires_at": (NOW + timedelta(seconds=901)).isoformat(),
        "backups_dir": str(tmp_path),
        "state_dir": str(tmp_path),
        "protected": [],
        "keep": [],
        "delete": [],
        "investigate": [],
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(sign_payload(payload)), encoding="utf-8")

    with pytest.raises(ValueError, match="TTL"):
        backup_retention.load_manifest(manifest, now=NOW)


def test_plan_remote_evidence_blocks_unverified_local_dump(tmp_path: Path) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)

    report = report_for(backups, state, remote_evidence=verified_provider(set(), verified=False))

    assert report["delete_candidates"] == []
    assert report["records"][candidate]["investigation_category"] == (
        backup_retention.INVESTIGATION_NO_REMOTE
    )


def test_main_emit_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    manifest = tmp_path / "emitted.json"
    monkeypatch.setattr(backup_retention, "s3_remote_evidence_provider", all_verified_provider)

    code = backup_retention.main(
        [
            "--backups-dir",
            str(backups),
            "--state-dir",
            str(state),
            "--remote-verify",
            "--now",
            NOW.isoformat(),
            "--pg-restore-runner",
            "ok",
            "--emit-manifest",
            str(manifest),
        ]
    )

    assert code == backup_retention.EXIT_OK
    assert f"MANIFEST={manifest}" in capsys.readouterr().out
    document = backup_retention.load_manifest(manifest, now=NOW)
    assert candidate in [item["name"] for item in document["payload"]["delete"]]


def test_main_apply_with_remote_verify(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    monkeypatch.setattr(backup_retention, "s3_remote_evidence_provider", all_verified_provider)

    code = backup_retention.main(
        [
            "--mode",
            "apply",
            "--backups-dir",
            str(backups),
            "--state-dir",
            str(state),
            "--manifest",
            str(manifest),
            "--lock-path",
            str(tmp_path / "retention.lock"),
            "--now",
            NOW.isoformat(),
            "--pg-restore-runner",
            "ok",
            "--remote-verify",
        ]
    )

    assert code == backup_retention.EXIT_OK
    assert f"APPLY_OK deleted={candidate}" in capsys.readouterr().out
    assert not (backups / candidate).exists()


def test_main_remote_verify_reports_import_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> Any:
        raise ImportError("boto3 no disponible")

    monkeypatch.setattr(backup_retention, "s3_remote_evidence_provider", fail)

    code = backup_retention.main(
        ["--backups-dir", str(tmp_path), "--state-dir", str(tmp_path), "--remote-verify"]
    )

    assert code == backup_retention.EXIT_PLAN_FAILED
    assert "boto3" in capsys.readouterr().err


def test_load_manifest_accepts_manifest_older_than_grace_period(tmp_path: Path) -> None:
    payload = {
        "version": 1,
        "generated_at": (NOW - timedelta(seconds=120)).isoformat(),
        "expires_at": (NOW + timedelta(seconds=780)).isoformat(),
        "backups_dir": str(tmp_path),
        "state_dir": str(tmp_path),
        "protected": [],
        "keep": [],
        "delete": [],
        "investigate": [],
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(sign_payload(payload)), encoding="utf-8")

    document = backup_retention.load_manifest(manifest, now=NOW)

    assert document["payload"]["version"] == 1


def test_load_manifest_rejects_future_generated_at(tmp_path: Path) -> None:
    payload = {
        "version": 1,
        "generated_at": (NOW + timedelta(hours=1)).isoformat(),
        "expires_at": (NOW + timedelta(hours=1, seconds=900)).isoformat(),
        "backups_dir": str(tmp_path),
        "state_dir": str(tmp_path),
        "protected": [],
        "keep": [],
        "delete": [],
        "investigate": [],
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(sign_payload(payload)), encoding="utf-8")

    with pytest.raises(ValueError, match="futuro"):
        backup_retention.load_manifest(manifest, now=NOW)


def test_main_apply_requires_remote_verify(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = backup_retention.main(
        [
            "--mode",
            "apply",
            "--backups-dir",
            str(tmp_path),
            "--state-dir",
            str(tmp_path),
            "--manifest",
            str(tmp_path / "manifest.json"),
        ]
    )

    assert code == backup_retention.EXIT_USAGE
    assert "--remote-verify" in capsys.readouterr().err


def test_main_apply_unverified_remote_blocks_deletion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    monkeypatch.setattr(
        backup_retention,
        "s3_remote_evidence_provider",
        lambda: verified_provider(set(), verified=False),
    )

    code = backup_retention.main(
        [
            "--mode",
            "apply",
            "--backups-dir",
            str(backups),
            "--state-dir",
            str(state),
            "--manifest",
            str(manifest),
            "--lock-path",
            str(tmp_path / "retention.lock"),
            "--remote-verify",
            "--now",
            NOW.isoformat(),
            "--pg-restore-runner",
            "ok",
        ]
    )

    assert code == backup_retention.EXIT_REMOTE_VERIFICATION_FAILED
    assert "verificación remota" in capsys.readouterr().err
    assert (backups / candidate).exists()


def test_apply_honors_manifest_protected(tmp_path: Path) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    dump = backups / candidate
    manifest = write_delete_manifest(
        tmp_path / "manifest.json",
        backups,
        state,
        [candidate],
        sha=sha256_of(dump),
        size=dump.stat().st_size,
        mtime=dump.stat().st_mtime,
        protected=[candidate],
    )
    provider = all_verified_provider()

    with pytest.raises(ValueError, match="candidato protegido"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )
    assert dump.exists()


def test_main_emit_manifest_json_keeps_stdout_valid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, _ = prepare_apply_case(tmp_path)
    manifest = tmp_path / "emitted.json"
    monkeypatch.setattr(backup_retention, "s3_remote_evidence_provider", all_verified_provider)

    code = backup_retention.main(
        [
            "--backups-dir",
            str(backups),
            "--state-dir",
            str(state),
            "--remote-verify",
            "--now",
            NOW.isoformat(),
            "--pg-restore-runner",
            "ok",
            "--emit-manifest",
            str(manifest),
            "--json",
        ]
    )

    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert code == backup_retention.EXIT_OK
    assert report["remote_verification_enabled"] is True
    assert f"MANIFEST={manifest}" in captured.err


def test_s3_remote_evidence_provider_rejects_oversized_sidecar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = dump_name("20261118-061126")
    content = CUSTOM_MAGIC + b"x" * 2048
    checksum = hashlib.sha256(content).hexdigest()
    client = FakeS3Client(content, checksum, sidecar_name=name)
    original_head = client.head_object

    def head_object(*, Bucket: str, Key: str) -> dict[str, Any]:
        result = original_head(Bucket=Bucket, Key=Key)
        if Key.endswith(".sha256"):
            result["ContentLength"] = backup_retention.SIDECAR_BYTES + 1
        return result

    monkeypatch.setattr(client, "head_object", head_object)
    install_fake_boto3(monkeypatch, client)

    evidence = backup_retention.s3_remote_evidence_provider()(
        name, {"uri": marker_for(name, sha=checksum), "sha256": checksum}
    )

    assert evidence["verified"] is False
    assert evidence["sidecar_size_ok"] is False
    assert client.bodies == []


def test_apply_rejects_duplicate_delete_entries(tmp_path: Path) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    dump = backups / candidate
    manifest = write_delete_manifest(
        tmp_path / "manifest.json",
        backups,
        state,
        [candidate, candidate],
        sha=sha256_of(dump),
        size=dump.stat().st_size,
        mtime=dump.stat().st_mtime,
    )
    provider = all_verified_provider()

    with pytest.raises(ValueError, match="duplicadas"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )
    assert dump.exists()


def test_main_apply_json_emits_only_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    monkeypatch.setattr(backup_retention, "s3_remote_evidence_provider", all_verified_provider)

    code = backup_retention.main(
        [
            "--mode",
            "apply",
            "--backups-dir",
            str(backups),
            "--state-dir",
            str(state),
            "--manifest",
            str(manifest),
            "--lock-path",
            str(tmp_path / "retention.lock"),
            "--remote-verify",
            "--now",
            NOW.isoformat(),
            "--pg-restore-runner",
            "ok",
            "--json",
        ]
    )

    result = json.loads(capsys.readouterr().out)
    assert code == backup_retention.EXIT_OK
    assert result["deleted"] == [candidate]
    assert result["manifest"] == str(manifest)


def test_apply_forwards_signed_protected_to_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    extra_protected = dump_name("20261120-033055")
    dump = backups / candidate
    manifest = write_delete_manifest(
        tmp_path / "manifest.json",
        backups,
        state,
        [candidate],
        sha=sha256_of(dump),
        size=dump.stat().st_size,
        mtime=dump.stat().st_mtime,
        protected=[extra_protected],
    )
    original_plan = backup_retention.plan
    captured: dict[str, Any] = {}

    def capture_plan(*args: Any, **kwargs: Any) -> dict[str, Any]:
        captured["protected"] = kwargs.get("protected")
        return original_plan(*args, **kwargs)

    monkeypatch.setattr(backup_retention, "plan", capture_plan)

    backup_retention.apply_manifest(
        manifest,
        backups_dir=backups,
        state_dir=state,
        pg_restore_runner=ok_runner,
        remote_evidence=all_verified_provider(),
        now=NOW,
    )

    assert captured["protected"] == frozenset({extra_protected})


def test_main_remote_verify_reports_provider_runtime_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> Any:
        raise RuntimeError("credenciales inválidas")

    monkeypatch.setattr(backup_retention, "s3_remote_evidence_provider", fail)

    code = backup_retention.main(
        ["--backups-dir", str(tmp_path), "--state-dir", str(tmp_path), "--remote-verify"]
    )

    assert code == backup_retention.EXIT_PLAN_FAILED
    assert "no disponible" in capsys.readouterr().err


def test_oversized_upload_marker_is_not_trusted(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = dump_name("20261001-033055")
    uri = marker_for(name, sha="a" * 64)
    marker = state / f"{name}.uploaded"
    marker.write_text(f"{'a' * 64}  {uri}\n" + "x" * 600, encoding="utf-8")

    report = report_for(backups, state, remote_evidence=None)

    assert name in report["orphan_markers"]
    assert "MARKER_TOO_LARGE" in report["records"][name]["reasons"]


def test_inspect_dump_skips_oversized_marker_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = dump_name("20261001-033055")
    path = backups / name
    path.write_bytes(b"PGDMP marker-size-test")
    digest = sha256_of(path)
    (state / f"{name}.dump.sidecar").write_text(f"{path.stat().st_size} {digest}\n")
    marker = state / f"{name}.dump.uploaded"
    marker.write_text(f"{digest} {marker_for(name, sha=digest)}\n" + "x" * 600)
    calls: list[Path] = []

    def fake_validator(marker_path: Path, dump_path: Path) -> bool:
        calls.append(marker_path)
        return True

    monkeypatch.setattr(backup_retention, "validate_marker_file", fake_validator)

    record = backup_retention._inspect_dump(path, state, NOW, frozenset(), ok_runner, False)

    assert record["marker_valid"] is False
    assert calls == []


def test_valid_local_backup_without_remote_provider_is_not_delete_candidate(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = make_valid(backups, state, "20261001-033055")
    set_old_mtime(backups)
    before = snapshot(backups)

    report = report_for(backups, state, remote_evidence=None)
    record = report["records"][name]

    assert record["marker_valid"] is True
    assert record["sidecar_valid"] is True
    assert record["remote_evidence"] is False
    assert record["classification"] == "INVESTIGATE"
    assert record["investigation_category"] == backup_retention.INVESTIGATION_NO_REMOTE
    assert "REMOTE_EVIDENCE_NOT_VERIFIED" in record["reasons"]
    assert report["delete_candidates"] == []
    assert snapshot(backups) == before


def test_apply_manifest_requires_remote_evidence_provider(tmp_path: Path) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)

    with pytest.raises(ValueError, match="verificación remota activa"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=None,
            now=NOW,
        )

    assert (backups / candidate).exists()


@pytest.mark.parametrize(
    "details",
    [{"verified": False}, {"verified": False, "error": "Timeout"}, {}, {"verified": None}],
)
def test_apply_revalidates_remote_evidence_before_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, details: dict[str, Any]
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    original_plan = backup_retention.plan
    calls: dict[str, int] = {"count": 0}

    def plan_with_remote_change(*args: Any, **kwargs: Any) -> dict[str, Any]:
        calls["count"] += 1
        if calls["count"] > 1:
            kwargs["remote_evidence"] = lambda name, marker: dict(details)
        return original_plan(*args, **kwargs)

    monkeypatch.setattr(backup_retention, "plan", plan_with_remote_change)

    remote_evidence = all_verified_provider()
    with pytest.raises(backup_retention.RemoteVerificationError, match="verificación remota"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=remote_evidence,
            now=NOW,
        )

    assert (backups / candidate).exists()
    assert calls["count"] >= 2


def test_apply_revalidates_remote_provider_exception_before_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    original_plan = backup_retention.plan

    def plan_with_safe_provider(*args: Any, **kwargs: Any) -> dict[str, Any]:
        kwargs["remote_evidence"] = all_verified_provider()
        return original_plan(*args, **kwargs)

    def failing_provider(name: str, marker: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("remote down")

    monkeypatch.setattr(backup_retention, "plan", plan_with_safe_provider)

    with pytest.raises(backup_retention.RemoteVerificationError, match="RuntimeError"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=failing_provider,
            now=NOW,
        )

    assert (backups / candidate).exists()


def test_apply_rejects_invalid_remote_evidence_shape_before_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    original_plan = backup_retention.plan

    def plan_with_safe_provider(*args: Any, **kwargs: Any) -> dict[str, Any]:
        kwargs["remote_evidence"] = all_verified_provider()
        return original_plan(*args, **kwargs)

    def invalid_provider(name: str, marker: dict[str, Any]) -> Any:
        return "error"

    monkeypatch.setattr(backup_retention, "plan", plan_with_safe_provider)

    with pytest.raises(backup_retention.RemoteVerificationError, match="evidencia remota inválida"):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=invalid_provider,
            now=NOW,
        )

    assert (backups / candidate).exists()


@pytest.mark.parametrize(
    "response", [None, "invalid", [], {}, {"verified": None}, {"verified": False}]
)
def test_plan_invalid_first_remote_response_blocks_deletion(tmp_path: Path, response: Any) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)

    def invalid_provider(name: str, record: dict[str, Any]) -> Any:
        return response

    report = backup_retention.plan(
        backups, state, now=NOW, pg_restore_runner=ok_runner, remote_evidence=invalid_provider
    )
    record = report["records"][candidate]

    assert record["classification"] == "INVESTIGATE"
    assert record["investigation_category"] == backup_retention.INVESTIGATION_NO_REMOTE
    assert record["remote_evidence"] is False
    assert candidate not in report["delete_candidates"]


def test_plan_first_remote_exception_is_controlled_and_safe(tmp_path: Path) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)

    def failing_provider(name: str, record: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("credentials=do-not-log")

    report = backup_retention.plan(
        backups, state, now=NOW, pg_restore_runner=ok_runner, remote_evidence=failing_provider
    )
    record = report["records"][candidate]

    assert record["classification"] == "INVESTIGATE"
    assert record["investigation_category"] == backup_retention.INVESTIGATION_NO_REMOTE
    assert record["remote_evidence"] is False
    assert "RuntimeError" in record["remote_evidence_details"]["error"]
    assert "do-not-log" not in json.dumps(report)
    assert candidate not in report["delete_candidates"]


@pytest.mark.parametrize("failure", ["exception", "invalid"])
def test_orphan_marker_remote_failure_is_investigated(tmp_path: Path, failure: str) -> None:
    backups = tmp_path / "backups"
    state = tmp_path / "state"
    backups.mkdir()
    state.mkdir()
    name = write_orphan_marker(state, "20261118-061126")

    def provider(dump_name: str, record: dict[str, Any]) -> Any:
        if failure == "exception":
            raise RuntimeError("remote unavailable")
        return None

    report = backup_retention.plan(
        backups, state, now=NOW, pg_restore_runner=ok_runner, remote_evidence=provider
    )
    record = report["records"][name]
    assert record["classification"] == "INVESTIGATE"
    assert record["investigation_category"] == backup_retention.INVESTIGATION_NO_REMOTE
    assert record["remote_evidence"] is False
    assert name in report["orphan_markers"]
    assert name not in report["remote_markers_without_local_copy"]


@pytest.mark.parametrize("bad_response", ["exception", None, "invalid", []])
def test_apply_rejects_remote_provider_failure_from_first_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_response: Any
) -> None:
    backups, state, candidate = prepare_apply_case(tmp_path)
    report = report_for(backups, state)
    manifest = backup_retention.build_manifest(report, tmp_path / "manifest.json", now=NOW)
    unlink_calls: list[Path] = []
    original_unlink = Path.unlink

    def tracked_unlink(path: Path, *args: Any, **kwargs: Any) -> None:
        unlink_calls.append(path)
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", tracked_unlink)
    calls = 0

    def provider(name: str, record: dict[str, Any]) -> Any:
        nonlocal calls
        calls += 1
        if bad_response == "exception":
            raise RuntimeError("remote down")
        return bad_response

    with pytest.raises(backup_retention.RemoteVerificationError):
        backup_retention.apply_manifest(
            manifest,
            backups_dir=backups,
            state_dir=state,
            pg_restore_runner=ok_runner,
            remote_evidence=provider,
            now=NOW,
        )

    assert calls > 0
    assert unlink_calls == []
    assert (backups / candidate).exists()
    assert Path(f"{backups / candidate}.sha256").exists()
