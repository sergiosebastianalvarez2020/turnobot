# DOM-07.6 — Validación integral local de DOM-07

Fecha: 2027-01-01
Rama/SHA local: `main` / `9270128eaaa0ca1e362be540cf2ae7eec8ec4539`

## Alcance

Validación focal conjunta de domicilios frecuentes, confirmación previa, listas de preparación, reservas grupales, visitas técnicas y presupuestos. Incluye rutas autenticadas, concurrencia, reservas individuales y grupales, reprogramación/cancelación, avisos simulados, privacidad IA, SQLite, PostgreSQL descartable y Playwright. No ejecuta la suite general del repositorio.

## SQLite, HTTP y Playwright

Comando:

```powershell
python -m pytest -vv -p no:cacheprovider --no-cov --basetemp <temporal-propio> --tb=short `
  tests/test_dom05.py tests/test_dom05_boundary.py `
  tests/test_dom07_saved_addresses.py tests/test_dom07_saved_addresses_http.py `
  tests/test_dom072_http.py tests/test_dom072_invalidation.py tests/test_dom072_notices.py `
  tests/test_domicilio.py tests/test_domicilio_visits.py tests/test_domicilio_preparation.py `
  tests/test_domicilio_group_bookings.py tests/test_domicilio_technical_visits.py `
  tests/test_dom075_customer_http.py tests/test_dom076_integration.py `
  tests/visual/test_domicilio_browser.py tests/visual/test_dom072_customer.py `
  tests/visual/test_dom072_panel.py tests/visual/test_dom073_preparation_browser.py `
  tests/visual/test_dom074_group_browser.py tests/visual/test_dom075_technical_browser.py
```

Resultado: **103 passed, 9 skipped, 0 failed**, código `0`, duración `192.05s`. Los nueve omitidos fueron parametrizaciones PostgreSQL de dos módulos porque `TURNOBOT_PG_URL` no estaba definida en esta ejecución SQLite; sus grupos PostgreSQL relacionados se ejecutaron separadamente abajo. Playwright pasó en móvil y escritorio, incluida selección de domicilio frecuente, OTP simulado, confirmación, preparación opcional, grupo y visita técnica.

La primera ejecución del grupo focal detectó una regresión real en `preparation_instructions_for_appointment`: un resumen de aviso histórico no tenía `id`. El helper ahora omite solo la búsqueda de grupo cuando ese identificador no existe; se repitió el grupo completo y pasó.

## PostgreSQL descartable

Se creó un clúster nuevo bajo `%TEMP%`, con binarios locales de PostgreSQL. Psycopg comprobó conexión, puerto y que `current_setting('data_directory')` coincidiera con el directorio temporal propio. `TURNOBOT_PG_URL` se configuró solo en el proceso de pruebas.

Pruebas ejecutadas: `tests_pg/test_dom05_live.py`, `test_domicilio_booking_live.py`, `test_dom072_live.py`, `test_dom073_live.py`, `test_dom074_live.py`, `test_dom075_live.py`, `test_dom07_saved_addresses_live.py`, `test_domicilio_live.py` y `test_domicilio_visits_live.py`.

Resultado: **15 passed, 0 failed**, código `0`, duración `108.75s`. Incluyó migraciones limpias y reejecución idempotente hasta la versión `041`, reserva con ubicación cifrada, confirmaciones y avisos obsoletos, listas, conflicto entre turnos individuales/grupales, presupuesto versionado, concurrencia e identidad de clientes.

Clúster: `data_directory=%TEMP%\turnobot-dom076-pg-96cd5fdcb42d4bfeba3443c4efb73be4\data`, puerto `54939`, PID `22312`. `pg_ctl -D <data_directory> stop -m fast -w` terminó con código `0`; el puerto dejó de responder. Se restauraron las variables de entorno de proceso. No se usaron otros servidores.

## Migraciones

- SQLite: DOM-07 termina en `062_domicilio_technical_visits.sql`; las pruebas SQLite inicializaron el esquema descartable desde migraciones.
- PostgreSQL: DOM-07 termina en `041_domicilio_technical_visits.sql`; las pruebas desde bases descartables verificaron la migración desde limpio y la segunda ejecución sin cambios.
- Se corrigieron expectativas históricas de versión `34`, `38`, `39` y `40` para que la prueba de reejecución refleje la versión actual `41`, sin quitar sus aserciones de idempotencia ni de presencia de migraciones específicas.

## Calidad

- Ruff check: código `0` en archivos Python pertinentes.
- Ruff format check: código `0` en archivos Python pertinentes.
- MyPy: código `0`, **198 source files** incluidos por `[tool.mypy].files`; no reportó errores.
- `node --check static/landing.js`: código `0`.
- `node --check static/customer_identity.js`: código `0`.
- `git diff --check`: código `0`.

## Separación del resultado

- **Validación DOM-07:** aprobada localmente con las pruebas y resultados anteriores.
- **Regresión relacionada:** los grupos DOM-05 a DOM-07.5 seleccionados pasaron; no se ejecutó la suite completa de miles de pruebas.
- **Suite integral CI:** pendiente. No se creó commit y no se inició GitHub Actions, por lo que no se presenta esta evidencia local como validación integral de CI.

Dictamen: **GO LOCAL para DOM-08**, sujeto a la validación integral requerida en CI antes de considerar DOM-07 globalmente aprobado.
