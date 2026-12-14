# A-11.55.4 — Instalador SECURITY DEFINER y validación

## Alcance y estado inicial

- Rama: `feature/customer-identity-schema`
- HEAD: `bc76f7bfe6f1418754d1acde5f21472d2936ac54`
- No había archivos staged. Se conservaron los cambios tracked y untracked previos.
- Al iniciar, `tests/test_metrics_business_pg.py` estaba en cero bytes. Se creó nuevamente con cobertura de instalación/seguridad porque el encargo solicitó completar esas pruebas.
- No se ejecutó el instalador SQL contra ninguna base durante esta intervención.

## Cambios

- `scripts/func_metricas_clientes_negocio.sql`: ahora exige `TARGET_DB` explícito, verifica base y superusuario, crea primero roles propietarios separados, crea el esquema después, exige roles sin membresías, asigna privilegios mínimos, revoca CREATE/EXECUTE donde corresponde y valida ACL efectivos. La función no usa `CREATE OR REPLACE`: si ya existe, valida owner, lenguaje, resultado, `SECURITY DEFINER`, `search_path` y huella del cuerpo; ante drift aborta sin reemplazarla. El script corre dentro de una transacción.
- `services/metrics.py`: la llamada Flask ahora califica `metrica_agregada.calcular_metricas_clientes_negocio`, independiente del `search_path` de la conexión.
- `tests/test_metrics_business_pg.py`: prueba instalación repetible, separación/atributos de propietarios, privilegios de columnas, agregados, parámetros inválidos, roles no autorizados y suplantación con objetos temporales. El fixture exige un contenedor `postgres:16` local etiquetado `com.turnobot.stage=A-11.55.4`, para evitar usar el laboratorio anterior.

## Revisión estática del SQL

La secuencia inspeccionada es: roles → esquema → grants mínimos → función → cambio de propietario → revocaciones → comprobaciones finales. El propietario de esquema y el de función son distintos. Se comprueba que el rol de función no pueda crear en `metrica_agregada` ni `public`; también se comprueban roles con CREATE en esos esquemas, membresías, columnas adicionales, PII/BSUID, EXECUTE de PUBLIC y `search_path` con `pg_temp` al final.

La repetición del instalador es segura para una función creada por esta misma versión. Una definición heredada distinta se rechaza para revisión/manual DBA; no se reemplaza automáticamente.

## Validación ejecutada

- Ruff check: aprobado para `tests/test_metrics_business_pg.py` y `services/metrics.py`.
- Ruff format check: ambos archivos formateados.
- MyPy: aprobado al ejecutar explícitamente ambos archivos (2 fuentes). La configuración por defecto no incluye estos archivos.
- Regresión focal de seis archivos (métricas, host/tenant, sesiones, métricas RO/pool y nuevas pruebas): **75 aprobadas, 6 omitidas**. Las omitidas son los seis casos PostgreSQL del laboratorio A-11.55.4, que no se pudo crear/verificar.
- Suite local amplia segura: excluidos `tests/integration/test_gemini.py` (integración de servicio externo) y `tests/test_a1146_integration_live.py` (DSN PostgreSQL suministrados). Resultado: **2.697 recogidas; 1.136 aprobadas, 37 fallidas, 1.524 omitidas, 3 warnings**. Las omisiones incluyen los casos que necesitan PostgreSQL. Los fallos se concentran en `tests/test_backup_media.py` y `tests/visual/test_public_landing.py`; la salida capturada mostró restricciones de rutas de media temporales y un caso Windows de symlink. No se clasifican como regresiones de A-11, pero el agregado no es verde.
- Las dos pruebas focales que antes fallaban al escribir en `C:\Users\Seba\.turnobot` pasaron al aislar la ruta de media y su lock en `%TEMP%`.
- No hubo ejecución integral de GitHub Actions en Linux para este SHA local.

## PostgreSQL y estado del contenedor

Docker volvió a quedar colgado en la inspección de solo lectura, por lo que no se creó otro contenedor ni se intentó borrar el anterior. La última evidencia disponible de A-11.55.3 identificaba `turnobot-a11553-test` como ID `466989cdc0a34e88ddc5bdcb66f9ffb9cb4a6ce1e058d9bf0e3ebb50d75d2799`, imagen `postgres:16`, PostgreSQL 16.15, puerto 5436 y estado `running`; la observación actual no pudo confirmarse. No afirmar que siga activo ni que haya sido eliminado.

Por esa limitación, los tests de instalación limpia, repetición, grants, suplantación y resultados funcionales quedaron preparados pero no ejecutados contra PostgreSQL 16. Los 6 tests correspondientes aparecen omitidos en la corrida focal. La creación de roles, el ownership y el SQL requieren confirmación en el laboratorio nuevo antes de DBA.

## Riesgos y pendientes

- El rol `turnobot_metrics_business_ro` continúa siendo compartido. Una llamada directa con el `business_id` de otro comercio puede devolver sus agregados. El límite entre comercios depende de Flask (sesión, membresía, host/slug); no hay aislamiento PostgreSQL/RLS por comercio.
- Ejecutar el instalador dos veces y adversarialmente en una base nueva del contenedor A-11.55.4, cuando Docker responda.
- Confirmar la corrección del instalador en PostgreSQL 16 limpio y contra la definición heredada; la definición incompatible se rechaza intencionalmente y requiere migración manual revisada.
- Repetir la suite segura en Linux/CI sobre un SHA commit cuando se autorice publicación; A-11 sigue abierto.
- No se inició el circuito administrativo global.

## Confirmaciones

No hubo acceso a AWS ni producción, cambios reales de permisos, aplicación de migraciones, ejecución de A2, modificación del laboratorio compartido, notificaciones reales, commit, push, merge ni deploy. La guía de ayuda de comercios no se modificó.
## Revalidacion solicitada - 2026-12-13

### Ajuste adicional del instalador

La transferencia `ALTER FUNCTION ... OWNER TO` puede exigir CREATE al nuevo propietario. El script ahora concede CREATE al propietario de funcion de forma transitoria dentro de la transaccion de provisioning y lo revoca inmediatamente despues de transferir ownership; la transaccion no confirma ningun grant intermedio. La comprobacion final falla si ese rol conserva CREATE. No se modificaron permisos reales: el instalador no fue ejecutado.

### Resultado focal actualizado

- Ruff check: aprobado en `tests/test_metrics_business_pg.py` y `services/metrics.py`.
- Ruff format check: aprobado; ambos archivos ya formateados.
- MyPy directo: aprobado en los dos archivos.
- Regresion focal: 75 aprobadas y 6 omitidas. Las seis omitidas dependen de `TURNOBOT_A11554_PG_URL` y del laboratorio PostgreSQL 16.
- `tests/test_backup_media.py`, ejecutado sin `TURNOBOT_MEDIA_DIR` global y con pytest temp fuera del repositorio: exit code 0, sin fallos; se omitieron dos casos por limites de Windows/POSIX (`mkfifo` y backend `flock`). En la suite amplia previa, el `TURNOBOT_MEDIA_DIR` global interferia con tests que establecen sus propias rutas; esta corrida aislada confirma que ese grupo no manifiesta esos fallos con el entorno correcto.
- `tests/visual/test_public_landing.py`: reproduce un fallo independiente; la landing de comercio respondio 500 y el test fallo al buscar el nombre del comercio. El proceso de servidor de la fixture no expuso el log de esa respuesta. No se atribuye al cambio del instalador.
- La suite amplia previa sigue registrada como 2.697 recogidas, 1.136 aprobadas, 37 fallidas, 1.524 omitidas y 3 warnings. No se repitio: la mayoria de fallos del modulo de medios se explica por la variable global incompatible; queda un 500 visual sin diagnostico interno. No declarar esa suite aprobada.

### Bloqueo del laboratorio PostgreSQL 16

- No se encontraron `postgres`, `initdb`, `pg_ctl` ni `psql` en PATH o ubicaciones locales revisadas; no habia listeners en 5432, 5436 o 5437.
- `wsl.exe --list --quiet` devolvio `Wsl/EnumerateDistros/Service/E_ACCESSDENIED`.
- WinGet no pudo ejecutarse por `Access is denied`; no se instalo software ni se registro un servicio local.
- Docker en sandbox denego acceso a `npipe:////./pipe/docker_engine`. La inspeccion elevada del contenedor anterior se quedo sin respuesta y se interrumpio. No se reinicio Docker, no se creo ningun contenedor y no se elimino recurso alguno.
- Ultima identidad conocida del contenedor anterior sigue siendo evidencia historica de A-11.55.3, no confirmacion de estado actual: ID `466989cdc0a34e88ddc5bdcb66f9ffb9cb4a6ce1e058d9bf0e3ebb50d75d2799`, imagen `postgres:16`, puerto 5436. Su estado actual no se pudo verificar.

Por tanto, las pruebas de instalacion limpia, segunda ejecucion, ownership/ACL efectivos, PII/BSUID, `search_path`, spoofing temporal y resultados de agregados no se ejecutaron. El criterio de finalizacion PostgreSQL queda pendiente por falta de un servidor local seguro y el bloqueo del daemon Docker; no hay afirmacion de aprobacion.


## Validacion posterior - PostgreSQL descartable y preparacion PR (2026-12-13)

### Laboratorio e instalador

- Rama local: `feature/customer-identity-schema`; HEAD previo al commit: `bc76f7bfe6f1418754d1acde5f21472d2936ac54`.
- Se verifico que el laboratorio compartido `turnobot-pg-isolated` estaba activo en PostgreSQL 16, loopback `127.0.0.1:55432`; no se modifico.
- Se creo y verifico exclusivamente `turnobot-a11554-validation-20261213` (ID `c3f4fe1c06d90c26d3e82fd2af1ec56da7559355c98ec0eda561c402fe0aa489`, imagen `postgres:16`, version `16.15`) con volumen exclusivo `turnobot-a11554-validation-20261213-data` y puerto loopback `55433`.
- Los 6 casos PostgreSQL pasaron, junto con el test estatico del instalador: base limpia, segunda ejecucion, propietarios, grants de columnas, EXECUTE, PII/BSUID, search_path, objetos temporales hostiles, entradas invalidas y resultados de agregados.
- La prueba encontro y motivo las correcciones incluidas: ACL nulo de columnas sin privilegios, verificacion de EXECUTE para miembros del rol comercial, grant CREATE transitorio duplicado, parametrizacion de CREATE ROLE, uso de psql dentro del contenedor y preservacion UTF-8/LF al instalar en Windows.
- La regresion focal de seis archivos termino exitosa: 81 pruebas aprobadas, sin fallos ni skips.
- Ruff check aprobado; Ruff format check aprobado; MyPy aprobado explicitamente para `services/metrics.py` y `tests/test_metrics_business_pg.py`.

### Suite local y CI

- La suite amplia segura (`tests/` y `tests_pg/`), excluyendo solo la integracion externa Gemini y el test live A-11.46, se detuvo manualmente al 47% debido a su duracion en Windows. Hasta la interrupcion no habia mostrado fallos. No se informa como aprobada ni como corrida completa.
- `git diff --check` no reporto errores antes de preparar el commit.
- PR #61 esta abierto, base `main`, head `feature/customer-identity-schema`; el head remoto coincidia con el HEAD local antes del commit (sin divergencia).
- Los resultados de GitHub Actions se agregaran despues del push. No se declara la suite general aprobada antes de que finalice esa ejecucion.

### Limpieza pendiente

El contenedor y volumen anteriores son los unicos recursos creados por esta validacion. Se eliminaran solo despues de confirmar de nuevo sus identidades. El laboratorio compartido y todos los otros contenedores/volumenes quedan fuera del alcance.


## Resultado CI posterior al primer push - run 326

- Commit probado: `98755c7c6052be4809becc414cb9c01ff6dbf3fb`; PR #61, rama `feature/customer-identity-schema`.
- GitHub Actions Tests #326 (`49152891393`): **failure**. Ruff check y Ruff format pasaron. MyPy fall? porque `services/metrics.py` importaba `get_metrics_business_connection`, cuya definici?n local en `database/database.py` no estaba incluida en el primer commit. General tests y `tests_pg` se omitieron por el fallo previo de MyPy; T4-T6 y las pruebas visuales fallaron durante import/arranque por la misma dependencia faltante (3 fallos visuales y 1 error de colecci?n). Son fallos reales de integraci?n del commit, no fallos ambientales ni regresiones independientes.
- Se agreg? el cableado directo en `database/database.py` y el bloque del pool comercial A-11.55 en `database/pg_pool.py`; se excluy? el bloque de pool A-11.45. MyPy expl?cito en cuatro archivos, Ruff check, format y la regresi?n local focal del follow-up pasaron.
- Commit de seguimiento `8691dc77db2526cb81a51f804cfb4a1dc3053d56` fue enviado a la misma rama mediante push normal. PR #61 ahora apunta a ese SHA. GitHub Actions Tests #327 (`49153801735`) est? en curso; agregar resultado final cuando todos los jobs concluyan.

### Limpieza del laboratorio local

Se verific? el ID `c3f4fe1c06d90c26d3e82fd2af1ec56da7559355c98ec0eda561c402fe0aa489`, imagen PostgreSQL 16, etiqueta A-11.55.4, volumen `turnobot-a11554-validation-20261213-data` y puerto loopback 55433. Se eliminaron solamente ese contenedor y ese volumen. Despu?s se confirm? que `turnobot-pg-isolated` conserva el ID `5ddc3e1e9201af289fa4e00729df978c4d31f7ed2eb7e2e81f5b50f2ef355ad5`, estado `running` y puerto 55432.


## Resultado CI posterior al segundo push - run 327

- Commit probado: `8691dc77db2526cb81a51f804cfb4a1dc3053d56`.
- `visual-tests`: success; T4-T6: success; `sonarqube_analysis`: skipped.
- El job `test (3.12)` pas? Ruff check, pero Ruff format fall?. La inspecci?n del blob committed localiz? dos l?neas en blanco faltantes antes de `register_pg_pool_teardown` en el hunk parcial de `database/pg_pool.py`. MyPy, tests_pg y tests generales se omitieron por el fallo de formato previo.
- Se agregaron ?nicamente esas dos l?neas; el blob exacto del ?ndice pas? `ruff format --check`. Ruff check y MyPy expl?cito para los cuatro archivos de integraci?n tambi?n pasaron; la regresi?n local de m?tricas/tenant/sesiones termin? con exit code 0.
- Commit `ca18d3b7d8287fec93dde215aad60ce8e6550f41` se envi? con push normal a la misma rama; PR #61 apunta a ese SHA. El nuevo workflow a?n no aparec?a al momento de esta anotaci?n y se comprobar?.

## Reanudacion y publicacion autorizada - 2026-12-13

- HEAD inicial confirmado `ca18d3b7d8287fec93dde215aad60ce8e6550f41`, rama `feature/customer-identity-schema`; `origin` coincidia. Se mantuvieron sin stage todos los cambios locales preexistentes fuera de la correccion del fixture.
- Run #328 (`49154238636`) para `ca18d3b`: Ruff check, Ruff format, MyPy, T4-T6 y `visual-tests` pasaron. `tests_pg`: 208 aprobadas y 3 fallidas; eran los tres tests de `tests_pg/test_metrics_live.py`, que no preparaban la conexion separada ni la funcion SECURITY DEFINER manuales. `sonarqube_analysis` fue skipped; tests generales no se iniciaron tras fallar `tests_pg`.
- Se actualizo solo `tests_pg/test_metrics_live.py` para aislar ese agregado manual de las pruebas legacy que validan el resto del panel. Ruff check, Ruff format, MyPy explicito de ese archivo y `git diff --check` pasaron. Contra PostgreSQL 16 descartable propio, los 3 tests `tests_pg/test_metrics_live.py` pasaron; la suite `tests/test_metrics_business_pg.py` paso **7/7**, incluidos instalador/idempotencia, privilegios y agregados.
- Se creo el contenedor propio `turnobot-a11554-validation-20261213b` (ID `71a4d1caacd3da8fa463ca241ff05051c1abb5d0653fcfd348abe5bfff7c3ec7`), imagen PostgreSQL 16, puerto loopback 55434 y volumen `turnobot-a11554-validation-20261213b-data`; se verifico su identidad antes de eliminar solo ese contenedor y volumen. El laboratorio compartido `turnobot-pg-isolated` mantuvo ID `5ddc3e1e9201af289fa4e00729df978c4d31f7ed2eb7e2e81f5b50f2ef355ad5` y estado `running` tras la limpieza.
- Commit `bbbbf4bf9079e56cd56a520744445916160793f2` contiene exclusivamente el fixture `tests_pg/test_metrics_live.py`; push normal completado a `origin/feature/customer-identity-schema`, sin divergencia previa (0 behind / 1 ahead). PR #61 disparo run #329 (`49155084861`) para ese SHA.
- Suite local general: se conserva el resultado historico interrumpido al 47%, sin fallos observados hasta entonces; no se declara completa. Un intento posterior focal usando la variable PG heredada alcanzo los tres tests antes de aplicar el fixture final; no se repetira contra el laboratorio compartido. La validacion final de esos tres tests se hizo en el contenedor descartable propio.
- La lectura final de run #329 queda pendiente: `gh run watch` encontro rate limit anonimo HTTP 403 antes de informar conclusiones. Al ultimo muestreo, Ruff check/format y MyPy ya estaban en verde; `tests_pg` y los demas jobs continuaban ejecutandose. La suite integral no se declara aprobada hasta confirmar el cierre de todos los jobs.

## Resultado CI final para A-11.55.4 - run #330

- Rama `feature/customer-identity-schema`; SHA probado `b6060d5eaa363262cd72c53268f69e62c09f5800`. PR #61 continua abierto, base `main`, head actualizado a este SHA: https://github.com/sergiosebastianalvarez2020/turnobot/pull/61
- GitHub Actions Tests #330 (`49156300913`): todos los jobs concluyeron en `success`: `test (3.12)`, `visual-tests` y `sonarqube_analysis`. Ejecucion: https://github.com/sergiosebastianalvarez2020/turnobot/actions/runs/49156300913
- En `test (3.12)`: Ruff check y format, MyPy incremental y diagnostico PostgreSQL pasaron. La suite dedicada A-11.55.4 ejecuto **7 passed** contra el servicio PostgreSQL 16 efimero de Actions mediante `psql`; `tests_pg` ejecuto **211 passed**, cero fallos/errores/skips y su guarda paso. Suite general `tests/`: **2.419 passed, 8 skipped, 35 subtests passed**, cero fallos/errores. Los ocho skips fueron Gemini opcional, seis casos A-11.55.4 repetidos en el paso dedicado y un contrato SQLite conocido cuya cobertura de escritura se valida en tests_pg. La guarda de skips paso; T4-T6 paso (**3 passed**). Visual tests y analisis SonarCloud concluyeron en success.
- SonarCloud publico un Quality Gate **failed** para PR #61: cobertura en codigo nuevo **78,5%**, umbral requerido **80%**. El job `sonarqube_analysis` termino success, pero la condicion externa del Quality Gate sigue siendo un hallazgo abierto y no se oculta como aprobacion global.
- Validacion local posterior: `tests_pg/test_metrics_live.py` **3 passed** y `tests/test_metrics_business_pg.py` **7 passed** en PostgreSQL 16 descartable propio. Ruff, format y MyPy explicito pasaron. La suite local general de Windows permanece incompleta (se detuvo al 47%); no se presenta como aprobada.
- El contenedor y volumen propios de la validacion local fueron eliminados tras verificar nombre, ID, imagen, etiqueta, puerto y volumen. Se confirmo que `turnobot-pg-isolated` preexistente sigue activo con su identidad original.
- A-11 permanece **ABIERTO** hasta revisar el Quality Gate (78,5%) y el resultado tecnico. No se realizo merge ni deploy.

### Nota de integridad sobre el intento local previo

El intento focal realizado antes de advertir la variable heredada `TURNOBOT_PG_URL` apunto accidentalmente al laboratorio compartido `turnobot-pg-isolated`: corrio los tres tests `tests_pg/test_metrics_live.py`, que generaron bases efimeras `turnobot_test_<uuid>` y sus fixtures ejecutaron limpieza al fallar. Una consulta de solo lectura posterior confirmo que las tres bases cuyos nombres aparecieron en la salida ya no existen; el contenedor conserva ID `5ddc3e1e9201af289fa4e00729df978c4d31f7ed2eb7e2e81f5b50f2ef355ad5` y estado `running`. No se repetio ninguna prueba contra ese laboratorio; la ejecucion aprobada posterior uso el contenedor propio y CI.

### Aclaracion sobre run #329

La anotacion preliminar que dejo #329 pendiente se actualiza con el resultado final: job `test (3.12)` fallo solo en la guarda de skips porque esos seis tests A-11.55.4 estaban omitidos; el paso de tests generales termino success con 2.419 aprobadas, 8 skips y 35 subtests, y `tests_pg` tuvo 211 aprobadas. `visual-tests` paso. El paso dedicado agregado en b6060d5 ejecuto los seis casos antes del test general y #330 completo todos los jobs en success.

## Cobertura adicional para SonarCloud - desde b6060d5 (2026-12-13)

- SonarCloud PR #61 reportaba 979 lineas nuevas y 210 sin cobertura (78,5495%). El criterio de 80% requiere que queden cubiertas al menos 15 de esas lineas.
- Se agregaron pruebas unitarias relevantes solo a `tests/test_metrics_business_pg.py`; no hubo cambios productivos. Cubren validacion/resolucion del DSN, configuracion read-only y restauracion de autocommit, limites/fabrica del pool, inicializacion idempotente, cierre/teardown, acceso fail-closed, ruta SQLite y consumo del agregado SECURITY DEFINER.
- Cruce de cobertura local del grupo focalizado contra las lineas nuevas sin cobertura identificadas por SonarCloud: `services/metrics.py` 10/14, `database/database.py` 6/6 y `database/pg_pool.py` 73/82. Para `pg_pool.py` se compensaron 207 lineas preexistentes del worktree A-11.45; el cruce es sobre las posiciones del SHA b6060d5. Total: **89 lineas antes descubiertas pasan a estar cubiertas**. Proyeccion aritmetica: 121/979 lineas nuevas sin cobertura restantes, equivalente a 87,64%; esto no sustituye el nuevo analisis Quality Gate de SonarCloud.
- Pruebas focalizadas A-11.55.4: **15 passed**. Archivo relacionado (`tests/test_metrics_pool.py`, `tests/test_metrics_ro.py`, `tests/test_metrics_business_pg.py`): **48 passed, 6 skipped**, cero fallos. Los skips son los seis casos PostgreSQL que requieren `TURNOBOT_A11554_PG_URL`; esta corrida Windows no uso laboratorio PostgreSQL. La validacion PostgreSQL real previa permanece documentada arriba y en CI #330.
- Intento de sumar `tests/test_metrics.py` a la suite relacionada se bloqueo durante recoleccion porque `app.py` intenta leer `.env` y Windows devolvio `PermissionError: [Errno 13] Access is denied` para `C:\Proyectos\turnobot\.env`. No se inspecciono ni modifico el archivo.
- Ruff check: aprobado en el archivo de pruebas; Ruff format check: aprobado (ya formateado); MyPy directo: aprobado, 1 archivo y sin errores.
- Commit `ef458a2d374da66f40f31517cdbb248bcc3eea11` contiene exclusivamente `tests/test_metrics_business_pg.py` (293 lineas añadidas) y fue enviado mediante push normal a `origin/feature/customer-identity-schema`; no hubo cambios en otros archivos del commit. PR #61 quedó actualizado a este SHA.
- GitHub Actions Tests #331 (`49160360766`) concluyó con **success** en los tres jobs: `test (3.12)`, `visual-tests` y `sonarqube_analysis`. En el job `test (3.12)`: Ruff check/format y MyPy pasaron; el diagnóstico de PostgreSQL y la suite dedicada A-11.55.4 pasaron (**22 passed**); `tests_pg`: **211 passed**; suite general Linux/Python 3.12: **2.434 passed, 8 skipped, 35 subtests passed**, cero fallos/errores; T4-T6: **3 passed**. Los ocho skips están reportados por la propia suite y no hubo fallos.
- SonarCloud PR #61 confirmó cobertura de código nuevo **87,6%** (121 sin cubrir de 979), por encima del mínimo de 80%; Quality Gate **OK**. Consulta de análisis: https://sonarcloud.io/dashboard?id=sergiosebastianalvarez2020_turnobot&pullRequest=61. Run CI: https://github.com/sergiosebastianalvarez2020/turnobot/actions/runs/49160360766. PR: https://github.com/sergiosebastianalvarez2020/turnobot/pull/61
- La regresión de recolección de `tests/test_metrics.py` por permiso denegado al `.env` local permanece como limitación únicamente de la ejecución local Windows; en GitHub Actions Linux la suite general completa pasó. No se accedió ni modificó `.env`.
- El informe de auditoría permanece como archivo local preexistente untracked y no se incluyó en el commit; se conservaron igualmente los otros cambios locales preexistentes. No se ejecutó merge ni deploy. A-11 permanece abierto hasta la revisión del resultado por el propietario.
