# A-11.55.3 — Auditoría de la función SECURITY DEFINER

## Alcance y estado Git

- Rama: `feature/customer-identity-schema`
- HEAD probado: `bc76f7bfe6f1418754d1acde5f21472d2936ac54` (el trabajo local no está committed).
- `scripts/func_metricas_clientes_negocio.sql` y `tests/test_metrics_business_pg.py` aparecen como archivos untracked; no hay una versión tracked contra la cual comparar la etapa previa. No había archivos staged; el estado contiene cambios tracked y numerosos untracked previos. No se ejecutó reset, clean, restore, commit, push, merge ni deploy.
- No se modificó el SQL ni se editó el archivo de pruebas en esta revisión; Ruff indicó que el archivo estaba formateado.

## Problema y diseño

La función calcula métricas de clientes usando internamente teléfonos normalizados. Retorna cuatro enteros (`unique_completed`, `new_clients`, `recurrent_clients`, `inactive_count`) y no retorna identificadores o campos personales. `turnobot_metrics_business_ro` es un rol compartido: puede pedir agregados para cualquier `business_id` que conozca. PostgreSQL no implementa aislamiento independiente por comercio; el límite depende de que Flask derive el comercio de la sesión autenticada y no acepte el `business_id` enviado por el cliente.

## Definición SQL inspeccionada

- Esquema: `metrica_agregada`.
- Propietario declarado: `turnobot_metricas_clientes_agregados`.
- Función: `metrica_agregada.calcular_metricas_clientes_negocio(integer,date,date,date)`.
- `SECURITY DEFINER`; `search_path` declarado como `pg_catalog, metrica_agregada, pg_temp`, con `pg_temp` al final.
- Las tablas y el esquema se califican (`public.appointments`, `metrica_agregada`). Las funciones incorporadas `trim` y `regexp_replace` no se califican, pero `pg_catalog` ocupa el primer lugar del `search_path`. No se observó SQL dinámico.
- El propietario recibe `USAGE` en `public` y `metrica_agregada` y `SELECT` por columna sobre `business_id`, `phone`, `appointment_date` y `status` de `public.appointments`.
- `PUBLIC` pierde `EXECUTE`; el script concede `EXECUTE` a `turnobot_metrics_business_ro`.
- Se revoca `CREATE` del rol comercial y de `PUBLIC` en `metrica_agregada`; el rol comercial necesita `USAGE` para llamar la función.
- Se validan `business_id` positivo, fechas no nulas y `end_date >= start_date`.

## Hallazgos que requieren atención

1. El script intenta crear `metrica_agregada` con `AUTHORIZATION turnobot_metricas_clientes_agregados` antes del bloque que crea ese rol. En una base limpia donde el rol no exista, el script fallará en esa instrucción. La fixture crea el rol previamente, por lo que las pruebas no ejercitan el orden del instalador en una base limpia.
2. El rol propietario es también propietario del esquema. Revocar ACL `CREATE` al propietario no elimina sus facultades implícitas de propietario; el rol puede crear objetos en `metrica_agregada`. Es `NOLOGIN`, pero esa condición debe distinguirse de la afirmación “sin CREATE”. La membresía efectiva y los ACL efectivos no quedaron consultados de nuevo tras las pruebas porque Docker dejó de responder.
3. El SQL inspeccionado muestra la concesión de columnas al propietario, pero no revoca explícitamente todos los privilegios previos sobre tablas ni audita todos los esquemas que participan. Los privilegios efectivos deben verificarse en la base destino antes de usar el instalador.

## Laboratorio y pruebas

Se verificó antes de probar que `turnobot-a11553-test` tenía ID `466989cdc0a34e88ddc5bdcb66f9ffb9cb4a6ce1e058d9bf0e3ebb50d75d2799`, imagen `postgres:16`, PostgreSQL `16.15`, estado `running`, puerto local `127.0.0.1:5436` y conexión administrativa a `postgres` como usuario `postgres`. Los tests fueron configurados para usar únicamente ese puerto; `PYTHON_DOTENV_DISABLED=1`, `DATABASE_URL` vacío y `DB_BACKEND=sqlite` evitaron cargar `.env` o conectar la aplicación a una base externa.

- Regresión solicitada de seis archivos: 74 casos recogidos, 72 aprobados, 2 errores al crear `tmp_path` bajo `C:\Users\Seba\AppData\Local\Temp\pytest-of-Seba` (permisos Windows). Los otros casos completaron; no se dispone de desglose confiable por archivo en la salida capturada.
- Los dos casos con error se repitieron usando `--basetemp=.pytest-tmp`: 2 aprobados.
- Ruff check sobre los seis archivos: aprobado. Ruff format check sobre los seis archivos: los seis ya formateados. `ruff check --fix --no-cache` sobre `tests/test_metrics_business_pg.py`: aprobado, sin cambios.
- MyPy ejecutado explícitamente sobre `tests/test_metrics_business_pg.py`: sin errores en 1 archivo. La lista `[tool.mypy].files` del proyecto no incluye ese archivo, así que la ejecución configurada por defecto no lo cubriría.
- Suite general: inició con 2.691 casos recogidos y 1 omitido. Se interrumpió al comienzo, al aparecer `tests/integration/test_gemini.py`; no se completa ni se presenta como resultado integral. No se ejecutó GitHub Actions para el SHA local sin commit.
- No se pudo recuperar una consulta final de privilegios efectivos ni confirmar el estado posterior del contenedor: las llamadas posteriores a Docker quedaron colgadas y se interrumpieron. Por ello, tampoco se eliminó el contenedor: no se pudo completar la verificación de identidad exigida inmediatamente antes de borrarlo. El último estado observable fue el ya indicado (en ejecución).

## Cobertura de seguridad y limitaciones

La prueba existente contiene controles de ejecución autorizada, lectura de columnas sensibles, rechazo de ejecución por un rol sin permiso, `search_path`, resultado agregado y consulta directa de otros comercios. La consulta directa con otro `business_id` es un riesgo residual conocido del rol compartido, no una garantía de aislamiento.

No se obtuvo evidencia completa en esta ejecución para los casos solicitados de membresía/SET ROLE del propietario, creación en el esquema dedicado, suplantación mediante objetos temporales, validación exhaustiva de entradas, semántica de teléfonos/clientes nuevos-recurrentes-inactivos y verificación del flujo HTTP de `business_id` autenticado frente a parámetros manipulados. No se afirma que esos casos hayan pasado.

No hubo acceso a AWS o producción, cambios de permisos reales, migraciones, ejecución de A2, modificación del laboratorio compartido, notificaciones reales, commit, push, merge ni deploy.

## Estado

A-11 permanece **ABIERTO**. Esta revisión no certifica aislamiento PostgreSQL entre comercios ni una suite integral aprobada. Antes de cerrar A-11, corregir/validar el orden de creación de roles y esquema, aclarar la capacidad implícita de `CREATE` del propietario, completar los casos de seguridad pendientes, recuperar la verificación y limpieza del contenedor y obtener evidencia integral de GitHub Actions en Linux sobre un SHA committed.