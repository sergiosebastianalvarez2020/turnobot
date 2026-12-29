# A-16 acceptance local

The repeatable acceptance command is:

```powershell
$env:TURNOBOT_PG_URL = "postgresql://…"
python scripts/run_a16_acceptance.py
```

`TURNOBOT_PG_URL` must refer to a dedicated PostgreSQL test/maintenance database
where the test role can create and drop disposable databases. The tests clone a
fresh database per case and remove it afterward. Never point this variable at a
production database. The command refuses to run without the variable and fails
unless PostgreSQL-backed cases actually pass.

The current acceptance matrix contains 39 required test cases, including 17
required PostgreSQL cases. A failed or skipped case, a missing test/parameter,
an incomplete PostgreSQL subset, or any category without passing evidence makes
the overall report fail and returns a nonzero exit code.

It reuses the persistent identity API tests and existing browser tests for OTP,
reservations, rescheduling, cancellation, chat, devices, session persistence,
CSRF, isolation, and responsive layouts. The added browser regression covers a
stale pre-authentication error and a delayed anonymous identity response arriving
after successful OTP authentication. OTP delivery is simulated in process.

The compact PASS/FAIL summary is printed to the terminal and saved as `report.txt`.
Detailed pytest output, JUnit XML, screenshots, and Playwright traces are stored under an ignored local
`out/acceptance-a16/<timestamp>/` directory. A custom location can be supplied
with `--artifacts-dir PATH`.

The isolated acceptance does not prove real SMTP delivery, live Google Calendar
synchronization, or behavior on a physical mobile device. Those require their
respective external services and an explicitly authorized synthetic account.
