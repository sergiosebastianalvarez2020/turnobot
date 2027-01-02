# DOM-08.1 — Estimación avanzada de rutas

La función se configura por comercio y queda desactivada por defecto. Al activarla, la validación transaccional de una reserva compara visitas domiciliarias consecutivas del mismo recurso. Usa el mayor valor entre el margen fijo configurado y la estimación, de modo que nunca acorta el margen existente. Las consultas de disponibilidad anteriores a la reserva continúan usando el margen fijo; la reserva y reprogramación deben revalidarse en el servidor.

El proveedor disponible es `SimulatedRouteProvider`: calcula una aproximación geodésica local, no usa red y no representa tráfico ni rutas viales reales. Solo estima cuando ambos domicilios tienen coordenadas válidas. Si faltan coordenadas, hay error o el proveedor falla, se conserva el margen fijo. No se reduce el margen y no se mueve ningún turno confirmado automáticamente.

Las coordenadas se leen del snapshot AES-GCM dentro del servidor y solo se pasan al proveedor en memoria. No se guardan nuevas ubicaciones ni se registran en logs. La caché es de proceso, expira entre 60 y 3600 segundos, tiene un máximo de 512 entradas y usa HMAC con una clave aleatoria solo en memoria; las claves no revelan coordenadas y el comercio integra el ámbito. La caché no persiste al reinicio.

No hay proveedor externo configurado ni ruta de transmisión habilitada. Un proveedor externo requeriría, como mínimo, coordenadas de origen/destino (o domicilios convertidos a coordenadas), además de autorización explícita del comercio y tratamiento informado al cliente. No se transmitirían nombres, teléfonos, notas ni presupuestos. Esas condiciones todavía no están implementadas; por eso la configuración solo acepta el proveedor simulado.

Timeout objetivo para una futura implementación de transporte externo: 2 segundos; ante timeout/error, usar margen fijo. El proveedor local simulado no realiza I/O. La configuración HTTP exige membresía owner/admin y CSRF, y el servicio verifica que Domicilio esté autorizado y activo al habilitar.

## Persistencia

- SQLite: `migrations/063_domicilio_route_estimation.sql`
- PostgreSQL: `migrations_pg/042_domicilio_route_estimation.sql`

Ambas migraciones son aditivas. Cada comercio tiene una fila opcional; su ausencia significa desactivado.

## Validación local

- SQLite: `python -m pytest -p no:cacheprovider --basetemp <TEMP> tests/test_domicilio_route_estimator.py tests/test_domicilio.py -q -rA --tb=short` — **22 passed, 0 failed**, código 0 (aprox. 25 s). Incluye activación/dependencias, margen fijo, reserva domiciliaria, privacidad/caché y regresión de agenda.
- PostgreSQL descartable: migraciones desde esquema limpio, reaplicación idempotente DOM-03/DOM-07.4 y regresión DOM-07.2/07.3/07.4 + reserva. Resultado final: **10 passed, 0 failed**, código 0 (aprox. 50 s). Se verificó por psycopg que `data_directory` coincidía con el clúster temporal y puerto 56985; `pg_ctl stop -m fast -w` terminó con código 0 y el puerto cerró. `TURNOBOT_PG_URL`, `DATABASE_URL` y `DB_BACKEND` se limitaron al proceso y restauraron al salir.
- Ruff check: código 0. Ruff format check: código 0, 10 archivos pertinentes.
- MyPy: código 0, 201 archivos según `[tool.mypy].files`.
- `git diff --check`: código 0. No se modificó JavaScript, por lo que `node --check` no correspondía.

No se ejecutó la suite integral ni CI; estos resultados locales no certifican la validación integral del repositorio.
