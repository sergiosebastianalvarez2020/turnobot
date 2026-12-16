# A-11.73 — Cierre de autonomía del entorno TurnoBot

> **⚠️ Advertencia de contexto histórico**
>
> Este informe refleja el estado del repositorio a fecha **15 de diciembre de 2026**. Los estados, ramas y SHA descritos corresponden a ese momento y pueden no reflejar el estado actual del repositorio. Posteriormente, los cambios de **PR #61** y **PR #62** se integraron en `main`. El SHA actual de `main` es **`a5e1fca34304930311322a25eb0bf399d224b959`**. Este documento se conserva como evidencia histórica; no debe usarse para validar el estado actual del código.

- Fecha: 2026-12-15
- Rama: `feature/customer-identity-schema`
- HEAD de referencia: `b5b70ff37f3e0dbb0d13f8985c9b9d7182aa9963` (árbol de trabajo con cambios locales preexistentes y de esta tarea, sin commit)
- Alcance: entorno Windows de `[RUTA_REPOSITORIO_LOCAL]`, PostgreSQL de laboratorio descartable, separación dev/testing/producción, revisión de CI y ejecución local de validaciones.
- Restricciones respetadas: sin AWS, sin producción, sin migraciones de producción, sin cambios globales de seguridad de Windows, sin commits/push/merge, sin exponer secretos.

## Dictamen

**APTO CON OBSERVACIONES**

La autonomía operativa del laboratorio PostgreSQL y las protecciones de testing quedaron demostradas y reproducibles. **No se declara autonomía integral completa** porque la suite general completa en Windows no terminó dentro del tiempo de validación local y GitHub Actions no pudo ejecutarse sin commit/push autorizados.

## Estado encontrado y configuración

- PostgreSQL principal de Windows: servicio `postgresql-x64-18`, estado `Running/Automatic`, puerto `5432`; no fue detenido ni modificado.
- Laboratorio: `[RUTA_POSTGRES_LAB]\data_a1163`, PostgreSQL `18.7`, host `127.0.0.1`, puerto `55439`, usuario administrador `[USUARIO_LAB]`, base de mantenimiento `postgres`, `pg_hba.conf` loopback trust.
- Variable de usuario `TURNOBOT_PG_URL`: `127.0.0.1:55439/postgres` (credenciales no reproducidas en este informe).
- `Path` de usuario: incluye `[RUTA_POSTGRES_LAB]\pgsql\bin`.
- `.env` del proyecto contiene únicamente `TURNOBOT_PG_URL` apuntando al puerto `5432`/base `turnobot`; no fue modificado. El flujo activo de la app usa `DATABASE_URL` tras `load_dotenv()`, y `tests/conftest.py` captura `TURNOBOT_PG_URL` al importar sin cargar `.env`; no se sobrescribió el archivo.
- El proceso padre de esta sesión conservó variables heredadas previas; la validación final se hizo tomando `TURNOBOT_PG_URL` desde el entorno de usuario persistido, sin imprimir su valor.

## Scripts de laboratorio creados

Ubicación: `scripts/lab/` (PowerShell 5.1, ASCII).

- `postgresql_lab_common.ps1`: configuración fija, validaciones de prerrequisitos, comprobación de identidad del proceso, estado, listener, `pg_isready`, puerto SQL y servicio principal. Lanza `pg_ctl` mediante Python con `close_fds=True`, `DEVNULL` para stdin y logs redirigidos, evitando la herencia de pipes de consola de Windows.
- `postgresql_lab_start.ps1`: inicio idempotente, rechazo de puerto ocupado/instancia ajena, timeout de arranque, verificación de PID, identidad, puerto de `postmaster.pid`, listener y `SHOW port`.
- `postgresql_lab_status.ps1`: estado detallado; devuelve `0` solo si el laboratorio está sano y `1` si está detenido/anómalo.
- `postgresql_lab_stop.ps1`: detención segura exclusiva del laboratorio, sin `Stop-Service`; se niega a detener procesos ajenos, puertos ocupados sin postmaster de laboratorio o PID no verificados.

Logs de ejecución: `logs/postgresql_lab/` (ignorados por Git).

### Evidencia de operación de scripts

- `status` con laboratorio detenido: `LAB_STATUS=STOPPED`, `EXIT=1`.
- `start`: `LAB_STATUS=STARTED`, `LAB_PID=22680`, `LAB_PORT=55439`, `LAB_PORT_FROM_PIDFILE=55439`, `LAB_SQL_PORT=55439`, `LAB_READY=True`, `MAIN_SERVICE=Running/Automatic`, `EXIT=0`.
- Segundo `start`: `LAB_STATUS=ALREADY_RUNNING`, no inicia segunda instancia, `EXIT=0`.
- `status`: `RUNNING`, identidad verificada, puerto y SQL en `55439`, `EXIT=0`.
- `stop`: `LAB_STATUS=STOPPED`, `LAB_PORT_LISTENING=False`, `MAIN_SERVICE=Running/Automatic`, `EXIT=0`.
- `status` posterior: `LAB_STATUS=STOPPED`, `EXIT=1`; puerto `55439` sin listener.
- `netstat` final: sin `:55439`; servicio principal `5432` intacto.
- Conexión final usando la variable de usuario persistida: `LAB_CONNECT_OK port=55439 db=postgres user=[USUARIO_LAB] version=18.7`.

## Separación dev/testing/producción y protecciones

Se agregó la guardia `_validate_test_pg_url` en `tests_pg/_helpers.py`, invocada antes de `CREATE DATABASE`, `DROP DATABASE` y aplicación de esquemas en el harness:

- Solo permite hosts loopback: `localhost`, `127.0.0.1`, `::1`.
- La URL base de mantenimiento debe usar exactamente la base `postgres`.
- Al aplicar esquemas, exige base descartable `turnobot_test_<hex>` o `turnobot_bootstrap_<hex>`.
- Rechaza entornos `FLASK_ENV`, `APP_ENV` o `ENVIRONMENT` con valor `production`/`prod`.
- En Windows rechaza el puerto `5432` para pruebas, protegiendo el servicio principal local; en Linux/CI permite `localhost:5432` (compatible con el job de GitHub Actions).
- Rechaza URLs cuyo clúster coincida en host/puerto con `DATABASE_URL` leído de `.env`.
- Los mensajes de error nunca incluyen credenciales.
- Se mantiene la validación previa de nombres de base temporales.

Pruebas agregadas en `tests_pg/test_helpers_security.py`: URLs loopback válidas, rechazo de hosts remotos/base no mantenimiento, entorno de producción, puerto 5432 en Windows simulado, colisión con `.env`, bases descartables para esquemas y no exposición de contraseña en errores.

## Validaciones ejecutadas

Todas las pruebas PostgreSQL se ejecutaron contra el laboratorio `127.0.0.1:55439` con `DATABASE_URL`/backend administrados por la suite; no se usó producción.

| Comando / alcance | Resultado |
|---|---|
| `pytest tests_pg -v --tb=short --no-cov` (primer intento, `PGTZ` sin definir) | 224 tests: **223 passed, 1 failed** en `TestRegressionsPG::test_r05_consumed_evidence_cannot_be_reused_pg`; el fallo fue de zona horaria local (`2019-12-31T21:05:00-03:00` vs expectativa UTC), no de la guardia ni del laboratorio. |
| `pytest tests_pg -q --tb=short --no-cov` con `PGTZ=UTC` | **224 passed, 0 failed**, `EXIT=0` (log `%TEMP%\turnobot_a1173_tests_pg_utc.log`). |
| `pytest tests_pg/test_helpers_security.py tests/test_test_bootstrap_isolation.py -q --tb=short --no-cov` con entorno de usuario | **36 passed**, `EXIT=0`. |
| Suite nativa relevante: `tests/test_postgres_config.py`, `test_restore_postgresql_safety.py`, `test_restore_postgresql_hardening.py`, `test_postgresql_backup_scripts.py`, `test_security_operations.py`, `test_pg_credential_sanitization.py`, `test_test_bootstrap_isolation.py`, `test_pg_pool_lifecycle_regression.py` | **91 passed**, `EXIT=0`. |
| `pytest tests/test_metrics_business_pg.py -q --tb=short --no-cov` sin `TURNOBOT_A11554_PG_URL` | **16 passed, 6 skipped** por falta de laboratorio dedicado A-11.55.4; `EXIT=0`. |
| Suite general `pytest tests --ignore=tests/visual -q --tb=short --no-cov` en Windows | **Incompleta**: interrumpida por timeout de herramienta a los 600 s al ~25 %. Se observó 1 fallo en `tests/test_application_factory.py::FactoryContractTests::test_create_app_registers_expected_url_map` (`178` esperado vs `182` real en `rules`), archivo ajeno a esta tarea y asociado al árbol local con cambios previos de rutas. No se suma como validación aprobada. |
| Ruff check/format sobre `tests_pg/_helpers.py` y `tests_pg/test_helpers_security.py` | `All checks passed!` y `2 files already formatted`. |
| MyPy explícito sobre `tests_pg/_helpers.py` y `tests_pg/test_helpers_security.py` | `Success: no issues found in 2 source files`. |
| Revisión de `.github/workflows/tests.yml` | Job Linux `ubuntu-latest`, Python 3.12, servicio `postgres:16-alpine` en `localhost:5432/base postgres`, `TURNOBOT_PG_URL` compatible con la guardia; pasos Ruff, format, MyPy, diagnóstico PG, A-11.55.4 y tests generales. No ejecutado en GitHub Actions por restricción de commit/push. |

Logs temporales de evidencia: `%TEMP%\turnobot_a1173_tests_pg.log`, `%TEMP%\turnobot_a1173_tests_pg_full.log`, `%TEMP%\turnobot_a1173_tests_pg_utc.log`, `%TEMP%\turnobot_a1173_tests_general.log`, `%TEMP%\turnobot_a1173_relevant_tests.log`.

## Cambios realizados en esta tarea

- Nuevos: `scripts/lab/postgresql_lab_common.ps1`, `postgresql_lab_start.ps1`, `postgresql_lab_status.ps1`, `postgresql_lab_stop.ps1`, este informe.
- Modificados: `tests_pg/_helpers.py`, `tests_pg/test_helpers_security.py`.
- No modificados: `.env`, configuración de servicios de Windows, funcionalidades de la aplicación, workflows de CI, archivos de producción.

## Observaciones y pendientes

1. La validación integral autoritativa sigue siendo GitHub Actions en Linux; requiere commit/push autorizados y ejecución del workflow `tests.yml`. Hasta entonces no se declara aprobada la suite integral completa.
2. La suite general local en Windows no terminó dentro del presupuesto de 600 s y mostró un fallo preexistente de conteo de rutas en `test_application_factory.py`; debe reconciliarse en CI/rama antes de declarar verde integral.
3. La suite dedicada A-11.55.4 requiere PostgreSQL 16 dedicado/Docker o variables `TURNOBOT_A11554_*`; en local quedó correctamente omitida sin tocar el laboratorio PG 18.7.
4. El primer intento de `tests_pg` sin `PGTZ=UTC` falló solo por zona horaria local de Windows (`America/Buenos_Aires`); con `PGTZ=UTC` reprodujo el conjunto completo en verde. Conviene fijar `PGTZ=UTC` en ejecuciones locales o documentar la dependencia.
5. El proceso actual de herramientas conserva variables de entorno heredadas de sesiones previas; los scripts de laboratorio y las pruebas finales usaron la configuración persistida/usuario y valores explícitos sin imprimir secretos.
6. `python -m ruff check .` global devolvió 17 errores preexistentes en archivos ajenos a esta tarea (incluidos scripts no rastreados con UTF-8 inválido); los dos archivos Python modificados por A-11.73 pasaron Ruff check, Ruff format y MyPy explícitos.

## Criterio de cierre

- Laboratorio PostgreSQL reproducible y seguro: **Cumplido**.
- Separación y protecciones de testing: **Cumplido** (con prueba unitaria y de integración local).
- Validación integral CI/Linux: **Pendiente de autorización de commit/push y ejecución de workflow**.
- Dictamen final: **APTO CON OBSERVACIONES**.
