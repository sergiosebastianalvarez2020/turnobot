"""Run the reusable A-16 identity acceptance checks against disposable PostgreSQL."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
TESTS = [
    "tests/test_persistent_identity.py::test_first_otp_then_second_booking_without_otp",
    "tests/test_persistent_identity.py::test_management_ownership_confirmation_and_tenant",
    "tests/test_persistent_identity.py::test_shared_device_session_cookies_and_forget",
    "tests/test_persistent_identity.py::test_authenticated_chat_is_local_and_requires_confirmation",
    "tests/test_persistent_identity.py::test_cross_site_post_and_revoked_cookie_replay",
    "tests/test_persistent_identity.py::test_email_identity_reschedules_twenty_minute_service",
    "tests/test_persistent_identity.py::test_reschedule_rejection_has_safe_reason_and_unchanged_booking",
    "tests/test_persistent_identity.py::test_parallel_booking_is_idempotent_and_keeps_one_legal_record",
    "tests/test_persistent_identity.py::test_email_identity_and_foreign_authenticated_customer_are_isolated",
    "tests/test_persistent_identity.py::test_identity_disabled_preserves_classic_booking",
    "tests/visual/test_customer_identity_browser.py::test_public_chat_and_inline_booking_send_bound_customer_csrf",
    "tests/visual/test_customer_identity_browser.py::test_private_appointments_enable_management_for_real_status",
    "tests/visual/test_customer_identity_browser.py::test_identity_survives_browser_and_server_restart",
    "tests/visual/test_customer_identity_browser.py::test_identity_message_clears_after_auth_and_ignores_late_anonymous_refresh",
]

CATEGORIES: dict[str, tuple[str, ...]] = {
    "OTP e identidad": ("otp", "identity", "verification", "verify", "message_clears"),
    "Reservas e idempotencia": ("booking", "reservation", "idempotency", "legal"),
    "Reprogramación y cancelación": (
        "reschedule",
        "management_ownership",
        "appointments_enable",
        "browser_and_server_restart",
    ),
    "Chat autenticado": ("chat",),
    "Dispositivos y persistencia": (
        "device",
        "session",
        "rotation",
        "revocation",
        "expiry",
        "browser_and_server_restart",
    ),
    "Seguridad y aislamiento": (
        "csrf",
        "cross_site",
        "foreign",
        "tenant",
        "ownership",
        "bypass",
        "fixation",
        "stolen",
        "blocked",
        "scope",
    ),
    "Responsive escritorio/móvil": (
        "[mobile",
        "[desktop",
        "[375",
        "[1440",
        "appointments_enable",
        "message_clears",
    ),
}


def _category_cases(cases: list[ET.Element], tokens: tuple[str, ...]) -> list[ET.Element]:
    return [
        case
        for case in cases
        if any(token in case.attrib.get("name", "").lower() for token in tokens)
    ]


def _outcome(case: ET.Element) -> str:
    if case.find("failure") is not None or case.find("error") is not None:
        return "FAIL"
    if case.find("skipped") is not None:
        return "SKIP"
    return "PASS"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--artifacts-dir", type=Path, help="Directorio local para informe, logs y capturas"
    )
    args = parser.parse_args()

    pg_url = os.environ.get("TURNOBOT_PG_URL", "").strip()
    if not pg_url:
        print("FAIL — falta TURNOBOT_PG_URL (debe apuntar a PostgreSQL de pruebas descartable).")
        return 2

    run_stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    artifact_dir = args.artifacts_dir or ROOT / "out" / "acceptance-a16" / run_stamp
    artifact_dir = artifact_dir.resolve()
    artifact_dir.mkdir(parents=True, exist_ok=True)
    temp_dir = artifact_dir / "tmp"
    temp_dir.mkdir(exist_ok=True)
    junit = artifact_dir / "junit.xml"
    log_path = artifact_dir / "pytest.log"
    report_path = artifact_dir / "report.txt"

    try:
        with psycopg.connect(pg_url, connect_timeout=5) as connection:
            connection.execute("SELECT 1")
    except psycopg.Error as error:
        report = [
            "A-16 acceptance — FAIL",
            "FAIL — PostgreSQL aislado no está disponible; no se iniciaron las pruebas.",
            f"Detalle: {type(error).__name__} (el DSN se omitió)",
        ]
        report.extend(f"FAIL — {label}" for label in CATEGORIES)
        report.append(f"Artefactos: {artifact_dir}")
        report_path.write_text("\n".join(report) + "\n", encoding="utf-8")
        log_path.write_text("\n".join(report) + "\n", encoding="utf-8")
        print("\n".join(report))
        return 2

    env = os.environ.copy()
    env["TURNOBOT_A16_ARTIFACT_DIR"] = str(artifact_dir)
    env["PYTHON_DOTENV_DISABLED"] = "1"
    env["PYTHONUTF8"] = "1"
    env["TEMP"] = str(temp_dir)
    env["TMP"] = str(temp_dir)
    command = [
        sys.executable,
        "-m",
        "pytest",
        *TESTS,
        "--no-cov",
        "--junitxml",
        str(junit),
        "--basetemp",
        str(temp_dir / "pytest"),
        "--tb=short",
        "-q",
    ]
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    log_path.write_text(completed.stdout + completed.stderr, encoding="utf-8")

    cases: list[ET.Element] = []
    if junit.exists():
        root = ET.parse(junit).getroot()
        cases = list(root.iter("testcase"))
    pg_cases = [case for case in cases if "postgresql" in case.attrib.get("name", "").lower()]
    pg_passed = [case for case in pg_cases if _outcome(case) == "PASS"]
    failed = completed.returncode != 0 or not pg_passed

    report = ["A-16 acceptance — " + ("FAIL" if failed else "PASS")]
    for label, tokens in CATEGORIES.items():
        selected = _category_cases(cases, tokens)
        category_failed = not selected or any(_outcome(case) != "PASS" for case in selected)
        report.append(f"{'FAIL' if category_failed else 'PASS'} — {label}")
        if not selected:
            report.append("  no se ejecutaron casos asignados a esta funcionalidad")
        if category_failed:
            for case in selected:
                for node in (case.find("failure"), case.find("error")):
                    if node is not None:
                        report.append(
                            f"  {case.attrib.get('name', 'caso')}: {(node.attrib.get('message') or node.text or '').strip()}"
                        )
                if _outcome(case) == "SKIP":
                    report.append(
                        f"  {case.attrib.get('name', 'caso')}: se omitió; no hay evidencia"
                    )

    if not pg_passed:
        report.append(
            "FAIL — no se confirmó ningún caso PostgreSQL aprobado; revisá la conexión y el log local."
        )
    report.append(
        f"Casos: {len(cases)}; PostgreSQL aprobados: {len(pg_passed)}; artefactos: {artifact_dir}"
    )
    if failed:
        report.append(f"Log completo de fallos: {log_path}")
    report_path.write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
