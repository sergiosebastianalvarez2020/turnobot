# Identidad de Clientes — A-11.47: Matriz de Decisiones del Propietario, Resolución Canónica de A2 y Autorizaciones Separadas

**Fecha:** 2026-12-12
**Rama:** `feature/customer-identity-schema`
**HEAD:** `bc76f7bfe6f1418754d1acde5f21472d2936ac54`
**Estado de A-11:** ABIERTO

**Naturaleza:** documento exclusivamente documental. No se conectó a producción, no se ejecutó AWS/SSM, no se aplicaron migraciones, no se ejecutó A2, no se modificaron roles, permisos, `pg_hba.conf`, servicios ni datos. No se ejecutaron pruebas, lint, mypy ni CI en esta fase. No se hizo commit, push ni merge.

**Regla de cierre:** este documento no acepta ninguna decisión en nombre del propietario. Transcribe el estado, ordena las alternativas, separa los tipos de autorización y deja constancia de que D1–D5 y A2 siguen pendientes. Ninguna fila marcada como recomendación constituye una autorización.

---

## 1. Identificación y propósito

Este informe consolida, para decisión del propietario:

- el texto y las consecuencias de D1–D5;
- el estado real de A1, B y A2;
- la contradicción documental sobre A2 y su redacción canónica;
- la evidencia local de A-11.46 y sus límites;
- los riesgos residuales y hallazgos de código;
- una matriz de decisiones y otra de autorizaciones separadas.

El resultado no cierra A-11. Su finalidad es que el propietario pueda aceptar, rechazar o condicionar cada elemento sin confundir una recomendación técnica con una autorización operativa.

---

## 2. Alcance, exclusiones y regla de no autorización

### 2.1 Incluido

- Lectura y conciliación de las auditorías A-11.14, A-11.15, A-11.17 a A-11.27, A-11.33, A-11.37, A-11.38, A-11.40, A-11.46 y documentos conexos.
- Verificación de código en `database/metrics_ro.py` y `database/pg_pool.py`.
- Matriz de decisión para D1, D2, D3, D4, D5 y A2.
- Matriz de autorización separando aceptación técnica, implementación y producción.
- Corrección documental de la lectura de B, sin modificar A-11.46 ni auditorías históricas.

### 2.2 Excluido

- Aceptar D1–D5 o la redacción canónica de A2.
- Ejecutar A2, habilitar `LOGIN`, establecer contraseñas o crear `.pgpass`.
- Revalidar B en producción o ejecutar pruebas de conexión reales.
- Aplicar 010, 011, 012, 032, 033 o 034.
- Modificar `PUBLIC`, roles, grants, `pg_hba.conf`, PostgreSQL o servicios.
- Modificar código, migraciones, pruebas, configuración o documentos previos.
- Operar AWS, EC2, SSM, IAM, S3, backups o CloudWatch.
- Hacer commit, push, merge o despliegue.

### 2.3 Regla de lectura

En este documento:

- **Recomendación técnica** significa que A-11.15 ya fijó una alternativa preferida; no significa aceptación del propietario.
- **Aceptación técnica** significa que el propietario acepta la decisión y el riesgo residual.
- **Autorización de implementación** significa permiso para cambiar código o configuración en el repositorio o en un entorno local aislado.
- **Autorización productiva** significa permiso para ejecutar el cambio en producción.

Estas tres categorías son acumulativas y no equivalentes. Una aceptación técnica no autoriza implementación ni producción. Una autorización de implementación no autoriza producción.

---

## 3. Estado del repositorio y del entorno

### 3.1 Repositorio

| Elemento | Valor |
|---|---|
| Rama | `feature/customer-identity-schema` |
| HEAD | `bc76f7bfe6f1418754d1acde5f21472d2936ac54` |
| Staged | vacío |
| Archivos rastreados modificados | 9 |
| Archivos no rastreados antes de este informe | 50 reales: 41 preexistentes y 9 de A-11.45/A-11.46 |
| Conteo visual de `git status` | 42, porque `docs/manuales/` se colapsa como un solo elemento |
| Informe A-11.47 | Nuevo, no rastreado, creado por esta fase |

Los 9 archivos rastreados modificados son:

- `database/pg_migrator.py`
- `database/pg_pool.py`
- `scripts/migrate_pg.py`
- `docs/ARCHITECTURE.md`
- `docs/audits/A11_CIERRE_TECNICO.md`
- `docs/audits/A11_METRICAS_PRODUCCION.md`
- `docs/audits/A11_METRICAS_PRODUCCION_RESULTADOS.md`
- `docs/audits/A11_RUNBOOK_PRODUCCION.md`
- `docs/audits/A11_VALIDACION_FINAL.md`

Los archivos de A-11.45/A-11.46 son:

- `database/metrics_ro.py`
- `database/migration_window.py`
- `scripts/prepare_pg_migration_window.py`
- `scripts/run_metrics_ro.py`
- `tests/test_a1146_integration_live.py`
- `tests/test_metrics_pool.py`
- `tests/test_metrics_ro.py`
- `tests/test_migration_window.py`
- `docs/audits/IDENTIDAD_CLIENTES_A1146_DECISIONES_D1_D5_Y_A2.md`

### 3.2 Entorno

- No hay PostgreSQL descartable activo para A-11.47.
- El contenedor de A-11.46 `turnobot-a1146-pg18-20261212135745` fue destruido.
- `turnobot-pg-isolated` está intacto y no debe usarse para esta fase.
- No se abrió conexión a producción ni a AWS.
- No se ejecutaron pruebas, lint, mypy ni CI en A-11.47.

El árbol de trabajo contiene cambios y archivos ajenos a A-11.47. Este informe no los modifica ni los declara parte de la fase.

---

## 4. Fuentes, método y niveles de evidencia

### 4.1 Fuentes principales

- `docs/audits/IDENTIDAD_CLIENTES_A114_DECISIONES_SEGURIDAD_METRICAS.md`
- `docs/audits/IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md`
- `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_A_RO_METRICAS.md`
- `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_B_PG_HBA.md`
- `docs/audits/IDENTIDAD_CLIENTES_A117_RESULTADO_A1.md`
- `docs/audits/IDENTIDAD_CLIENTES_A118_AUDITORIA_A1.md`
- `docs/audits/IDENTIDAD_CLIENTES_A119_PREFLIGHT_B.md`
- `docs/audits/IDENTIDAD_CLIENTES_A1120_REVISION_HBA.md`
- `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md`
- `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`
- `docs/audits/IDENTIDAD_CLIENTES_A1127_PRESENTACION_AUTORIZACION_A2.md`
- `docs/audits/IDENTIDAD_CLIENTES_A1133_COMMIT_PUSH.md`
- `docs/audits/IDENTIDAD_CLIENTES_A1137_CIERRE_PREPUBLICACION.md`
- `docs/audits/IDENTIDAD_CLIENTES_A1138_AUDITORIA_FINAL.md`
- `docs/audits/IDENTIDAD_CLIENTES_A1140_DECISION_API_PUBLICACION.md`
- `docs/audits/IDENTIDAD_CLIENTES_A1146_DECISIONES_D1_D5_Y_A2.md`
- `database/metrics_ro.py`
- `database/pg_pool.py`

### 4.2 Niveles de evidencia

| Nivel | Significado | Uso en este informe |
|---|---|---|
| E1 | Evidencia productiva histórica con resultado documentado | A1 y B |
| E2 | Evidencia local ejecutable en PostgreSQL descartable | A-11.46 |
| E3 | Evidencia de código o documento del repositorio | D3, D4, D5, contradicciones A2 |
| E4 | Afirmación documental sin salida reproducible adjunta | Pruebas de conexión de B y referencias de A2 |
| E5 | Decisión expresa del propietario | No existe para D1–D5 ni A2 |

No se suman resultados parciales. A-11.47 no produce evidencia E1, E2 ni nueva evidencia CI. Las conclusiones sobre B y A2 se limitan a lo que los documentos permiten sostener.

### 4.3 Tratamiento de A-11.46

A-11.46 se usa como antecedente y no se modifica. Su contenido sigue siendo válido para D1–D5 y para la evidencia local. Su tratamiento de B como condición futura es históricamente incompleto y se corrige únicamente en este informe.

---

## 5. Línea base productiva y estado de las fases

### 5.1 A1 — ejecutada y auditada

Según `A117_RESULTADO_A1.md` y `A118_AUDITORIA_A1.md`:

- Rol `turnobot_metrics_ro` creado con `NOLOGIN`.
- `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS`, `NOINHERIT`.
- `CONNECTION LIMIT 5`.
- 10 grants por columna: 6 en `appointments` y 4 en `schema_migrations`.
- Settings por rol/base: `default_transaction_read_only=on`, `statement_timeout=30s`, `lock_timeout=5s`, `idle_in_transaction_session_timeout=60s`, `temp_file_limit=128MB`, `search_path=public`.
- `external_customer_id`, PII y demás columnas no concedidas en `FALSE`.
- Sin membresías, sin funciones `SECURITY DEFINER` en `public`, sin cambios en `pg_default_acl`.
- Auditoría independiente A-11.18: **APROBADO**.
- El rol permanece `NOLOGIN`; no puede conectarse.

A1 ejecutada no implica aceptación de D1–D5 ni autorización de reejecución.

### 5.2 B — ejecutada según A-11.21, con evidencia de eficacia incompleta

Según `A1121_RESULTADO_B.md`:

- Fecha de ejecución: 2026-12-11.
- Archivo: `/etc/postgresql/18/main/pg_hba.conf`.
- Respaldo: `/root/pg_hba.conf.a1121.20261211T135901Z.bak`.
- SHA-256 original y del respaldo: `5a362999da209cb6cb6f121a7c900dd0286c1431d39dc911c54cece773a9c9d2`.
- 7 reglas insertadas después de `local all postgres peer` y antes de `local all all peer`.
- `pg_hba_file_rules`: 14 reglas totales, 7 del rol, 0 errores de sintaxis.
- `pg_reload_conf()`: `t`.
- Rol `turnobot_metrics_ro`: `rolcanlogin=FALSE`, `rolconnlimit=5`, 0 sesiones.
- Conectividad administrativa preservada.

Las 7 reglas son:

1. `local all turnobot_metrics_ro reject`
2. `hostssl turnobot turnobot_metrics_ro 127.0.0.1/32 scram-sha-256`
3. `hostssl turnobot turnobot_metrics_ro ::1/128 scram-sha-256`
4. `hostssl all turnobot_metrics_ro 127.0.0.1/32 reject`
5. `hostssl all turnobot_metrics_ro ::1/128 reject`
6. `hostnossl all turnobot_metrics_ro 127.0.0.1/32 reject`
7. `hostnossl all turnobot_metrics_ro ::1/128 reject`

**Brechas de evidencia:**

- `pg_conf_load_time()` antes y después figura igual: `2026-12-10 06:21:36.542368+00`. No hay evidencia de que el timestamp haya cambiado tras la recarga del 2026-12-11.
- `A1121` no incluye salida reproducible de una prueba positiva de conexión TLS a `turnobot` ni de pruebas negativas a otra base, sin TLS o por socket Unix.
- `A1122` y `A1127` afirman que las pruebas positiva y negativas fueron aprobadas, pero no adjuntan la salida. Es evidencia E4, no E1 reproducible.
- Con el rol en `NOLOGIN`, la prueba positiva de la regla `hostssl` no puede completarse sin un `LOGIN` controlado o A2, que no están autorizados.
- Por tanto, B está **aplicada históricamente**, pero su **eficacia efectiva no está demostrada de forma independiente** en las fuentes revisadas.

**Brecha de trazabilidad de la autorización B:**

- `A1121` afirma que el propietario autorizó B según `A1120`.
- `A1120` se define como revisión final de solo lectura, concluye `B no se ha ejecutado` y exige autorización B explícita del propietario.
- En las fuentes revisadas no aparece un bloque firmado o acto de autorización B autocontenido.
- No se afirma que B haya sido no autorizada; se deja constancia de que la cadena de autorización no es completamente trazable con los documentos disponibles.

**Corrección respecto de A-11.46:** A-11.46 conserva fórmulas como “si B no se aplica o se aplica mal” y “aprobar B” sin incorporar el resultado de A-11.21. Esa lectura es incompleta. B ya fue ejecutada. El escenario “B no se aplica” es ahora hipotético, de reversión o de fallo, no el estado actual. A-11.46 no se modifica; la corrección se registra aquí.

### 5.3 A2 — no ejecutada y sin autorización operativa vigente

- `A1122` y `A1127` son preparación y solicitud, no autorización firmada.
- `A1122` declara: “A2 NO está autorizada” y “A-11 permanece ABIERTO”.
- `A1127` contiene un bloque de firma vacío y declara: “A2 continúa SIN AUTORIZACIÓN hasta recibir aprobación expresa del responsable”.
- `A1133`, `A1138` y `A1140` afirman “A2 AUTORIZADA, NO EJECUTADA”.
- `A1137` afirma que no autoriza A2 para ejecución productiva y que permanece “SIN AUTORIZACIÓN operativa”.
- No consta ejecución de A2, `ALTER ROLE ... LOGIN`, contraseña SCRAM ni `.pgpass`.

### 5.4 Migraciones

- 010: no aplicada y sin autorización.
- 011/012: no aplicadas y sin autorización.
- 032/033/034: no aplicadas y sin autorización.
- La evidencia local de A-11.46 aplicó 001–010 solo en bases descartables; no es producción.

### 5.5 Lectura de “aceptado” en documentos operativos

`A117` y `A118` usan expresiones como “D2 (aceptado)” y “D3 aceptado” al describir riesgos. Esas expresiones son descriptivas del diseño operativo, no un acto formal de aceptación del propietario. `A1146` §9 y la sección 14 de este informe mantienen D1–D5 como **pendientes**. La contradicción se resuelve así: no existe aceptación formal registrada; las referencias operativas no sustituyen la decisión del propietario.

---

## 6. D1 — `PUBLIC CONNECT`

### 6.1 Texto exacto

> mantener `CONNECT` para `PUBLIC` y restringir el acceso del rol a `turnobot` mediante reglas `pg_hba.conf` específicas (autorización B).

Fuente: A-11.14 §3.1; A-11.15 §4.1.

### 6.2 Recomendación técnica

Aceptar D1. No revocar `PUBLIC CONNECT`. El aislamiento por base se logra con B: allow para `turnobot` y reject explícito para las demás bases y para conexiones sin TLS, antes de las reglas generales `all/all`.

### 6.3 Consecuencias

- **Aceptar:** el rol conserva `CONNECT` heredado a otras bases; el aislamiento depende de que B esté correctamente aplicada y sea efectiva.
- **Rechazar:** habría que revocar `CONNECT` a `PUBLIC` mediante C, con impacto global, o aceptar que no existe aislamiento por base.
- B ejecutada reduce el riesgo si funciona, pero no demuestra por sí sola el aislamiento ni sustituye la aceptación de D1.

### 6.4 Evidencia

- A1 confirmó `has_database_privilege(turnobot, CONNECT)=TRUE` heredado de `PUBLIC`.
- A-11.46 demostró en una base descartable que el objetivo es configurable, pero no validó producción.
- B está aplicada históricamente; su prueba efectiva sigue incompleta.

### 6.5 Decisión requerida

Aceptar o rechazar D1. Si se acepta, el propietario debe aceptar el riesgo residual de `PUBLIC CONNECT` y decidir si exige una revalidación de B antes de continuar.

**Estado formal:** PENDIENTE.

---

## 7. D2 — `PUBLIC TEMP`

### 7.1 Texto exacto

> aceptar el privilegio `TEMP` heredado de `PUBLIC`, documentarlo como riesgo residual y controlarlo con límites operativos. No revocar `PUBLIC TEMP` en esta fase.

Condición original:

> si el propietario exige que el rol no pueda crear ni usar objetos temporales, se debe abrir una autorización C para revocar `TEMP` a `PUBLIC` y evaluar el impacto en la aplicación y en otros roles.

Fuente: A-11.14 §3.2; A-11.15 §5.1.

### 7.2 Recomendación técnica

Aceptar `TEMP` como riesgo residual controlado con:

- `CONNECTION LIMIT 5`;
- un solo proceso de métricas;
- pool dedicado `max_size<=2`;
- timeouts;
- `temp_file_limit=128MB`;
- supervisión de disco y memoria.

No revocar `PUBLIC TEMP` en esta fase.

### 7.3 Consecuencias

- **Aceptar:** el rol conserva capacidad de crear objetos temporales; el riesgo es operativo, no acceso directo a PII por sí mismo.
- **Rechazar:** se requiere C sobre `PUBLIC`, con impacto en todos los roles y bases. No se propone en esta fase.

### 7.4 Evidencia

- A1 confirmó `has_database_privilege(turnobot, TEMP)=TRUE` heredado de `PUBLIC`.
- A-11.46 aplicó `CONNECTION LIMIT 5` y `temp_file_limit=128MB` al rol descartable y los verificó; además revocó `TEMP` a `PUBLIC` en la base de prueba, configuración más estricta que D2.
- Esa prueba no demuestra el riesgo residual de producción ni decide D2.

### 7.5 Decisión requerida

Aceptar D2 con sus controles o abrir C si el propietario exige eliminar `TEMP` a `PUBLIC`.

**Estado formal:** PENDIENTE.

---

## 8. D3 — `business_id`

### 8.1 Texto exacto

> aceptar `business_id` como identificador interno de comercio, no PII de cliente, y concederlo solo por columna. Las consultas D y G deben devolver únicamente agregados.

Fuente: A-11.14 §3.3; A-11.15 §6.1.

### 8.2 Recomendación técnica

Aceptar D3 con `SELECT (business_id)` solo por columna. D y G no deben devolver `business_id`; lo usan para agrupar y devuelven agregados.

Si el propietario no acepta el acceso a identificadores individuales, retirar D y G del alcance del rol o crear una vista o función agregada en una fase DDL separada.

### 8.3 Consecuencias

- **Aceptar:** D y G pueden ejecutarse; el rol puede consultar identificadores individuales de comercio, información sensible de negocio aunque no sea PII de cliente.
- **Rechazar:** D y G salen del alcance del rol. La verificación de duplicados previa a 010 queda a cargo de un rol autorizado de migraciones.

### 8.4 Evidencia

- A1 otorgó `SELECT (business_id)` y confirmó `has_column_privilege` en `TRUE`.
- El código de `database/metrics_ro.py` muestra D y G como consultas agregadas.
- A-11.46 ejecutó D y G con el rol descartable y resultados agregados correctos.
- Esto demuestra viabilidad técnica; no acepta D3 ni autoriza grants productivos.

### 8.5 Decisión requerida

Aceptar D3 con el riesgo de identificadores individuales, o rechazarlo y retirar D/G.

**Estado formal:** PENDIENTE.

---

## 9. D4 — Pool dedicado y parámetros

### 9.1 Texto exacto

> el rol se usa desde un proceso de métricas dedicado, con un pool propio. No se reutiliza el pool de la aplicación ni el DSN de la aplicación.

Fuente: A-11.14 §3.4; A-11.15 §7.1.

### 9.2 Recomendación técnica A-11.15

- Un solo proceso.
- Pool dedicado.
- `min_size=1`.
- `max_size<=2`.
- `timeout=5.0s`.
- `max_idle=60.0s`.
- `max_lifetime=300.0s`.
- `connect_timeout=5`.
- `CONNECTION LIMIT 5`.
- Reintentos acotados con backoff solo para errores transitorios.
- Cierre del pool al terminar.
- DSN sin contraseña embebida.
- TLS obligatorio.

### 9.3 Implementación actual en `database/pg_pool.py`

| Parámetro | Recomendación A-11.15 | Implementación A-11.45 | Diferencia |
|---|---:|---:|---|
| `min_size` | 1 | 0 | Sí |
| `max_size` | <=2 | 2 | No |
| `timeout` | 5.0 | 5.0 | No |
| `max_idle` | 60.0 | 300.0 | Sí |
| `max_lifetime` | 300.0 | 1800.0 | Sí |
| `connect_timeout` | 5 | 5 | No |

La implementación cumple pool dedicado, límite de dos conexiones, timeout y ausencia de fallback. La diferencia de `min_size`, `max_idle` y `max_lifetime` requiere decisión expresa.

### 9.4 Consecuencias

- **Aceptar la variante implementada:** menos conexiones en reposo y reciclaje más lento; el límite de dos conexiones sigue vigente.
- **Alinear con A-11.15:** una conexión en reposo y reciclaje más agresivo; requiere cambio de código y pruebas.
- **Rechazar D4:** no hay diseño alternativo aprobado; usar el pool de la aplicación (`max_size=10`) es incompatible con `CONNECTION LIMIT 5`.

### 9.5 Evidencia A-11.46

En PostgreSQL 18.7 descartable se verificó:

- pool independiente;
- `max_size=2`;
- tercera adquisición con `PoolTimeout`;
- `application_name=turnobot-metrics-ro`;
- usuario distinto del rol de aplicación;
- transacción read-only;
- `idle_in_transaction_session_timeout=1min`;
- `statement_timeout` no nulo;
- cierre limpio;
- rechazo de DSN idéntico al de la aplicación;
- errores sin secreto.

### 9.6 Decisión requerida

Aceptar D4 y decidir explícitamente entre:

1. aceptar la variante implementada; o
2. alinear el código con la recomendación A-11.15.

**Estado formal:** PENDIENTE.

---

## 10. D5 — Verificación PII

### 10.1 Texto exacto

> reemplazar la verificación literal de A-11.12 por dos fases:
>
> 1. **Fase actual (sin 010):** verificar solo columnas existentes y añadir `external_customer_id` como columna no concedida.
> 2. **Fase posterior a 010:** añadir `customer_id` y `hold_expires_at` a las columnas que deben dar `FALSE`.

Fuente: A-11.14 §3.5; A-11.15 §8.1.

### 10.2 Recomendación técnica

Aceptar D5. Verificación en dos fases:

- Fase actual: todas las columnas no concedidas deben dar `FALSE`, incluida `external_customer_id`.
- Fase posterior a 010: verificar además `customer_id` y `hold_expires_at`.
- Reauditar grants y funciones `SECURITY DEFINER` después de 010/011.

### 10.3 Consecuencias

- **Aceptar:** la verificación es correcta antes y después de 010; no falla por columnas inexistentes.
- **Rechazar:** se mantiene una verificación incompleta o una consulta que falla antes de 010.

### 10.4 Evidencia A-11.46

Se verificaron grants por columna:

- concedidas solo las necesarias para A–G;
- denegadas `id`, `customer_name`, `phone`, `customer_email`, `external_customer_id`, `customer_id`, `hold_expires_at`, `service`, `appointment_end` y `duration`;
- la salida A–G no contiene valores PII;
- la cadena `phone` aparece solo como metadato del índice `idx_appointments_phone` en la métrica E, no como valor de dato;
- los valores marcadores de PII sembrados no aparecen en el JSON.

### 10.5 Hallazgo de defensa en profundidad

En `database/metrics_ro.py`, `_PII_COLUMNS` bloquea únicamente:

- `customer_name`
- `customer_email`
- `phone`
- `management_token_hash`

No incluye `external_customer_id`. La protección de esa columna descansa en los grants por columna y en que las consultas son constantes. Es un gap de defensa en profundidad que debe registrarse y decidirse en la implementación de D5; no se modificó en A-11.47.

### 10.6 Decisión requerida

Aceptar D5 y confirmar que el metadato de nombre de índice no se considera exposición de PII. Decidir además si se exige cerrar el gap de `_PII_COLUMNS` antes de operar métricas.

**Estado formal:** PENDIENTE.

---

## 11. A2 — Contradicción documental y redacción canónica

### 11.1 Documentos en conflicto

| Documento | Afirmación |
|---|---|
| `A1133_COMMIT_PUSH.md` | “A2 authorized but not executed”; tabla: “A2 AUTORIZADA, pero NO ejecutada” |
| `A1138_AUDITORIA_FINAL.md` | “A2: AUTORIZADA, NO EJECUTADA” |
| `A1140_DECISION_API_PUBLICACION.md` | “A2: AUTORIZADA, NO EJECUTADA” |
| `A1137_CIERRE_PREPUBLICACION.md` | “no autoriza A2 para ejecución productiva (permanece SIN AUTORIZACIÓN operativa)” |
| `A1122_AUTORIZACION_A2.md` | “A2 NO está autorizada”; documento de preparación |
| `A1127_PRESENTACION_AUTORIZACION_A2.md` | Solicitud con firma vacía; “A2 continúa SIN AUTORIZACIÓN” |
| `A1146_DECISIONES_D1_D5_Y_A2.md` | Redacción canónica: no ejecutada y sin autorización operativa vigente |

### 11.2 Lectura coherente

No se puede afirmar a la vez que A2 está autorizada para ejecutar y que no tiene autorización operativa. La única lectura consistente es distinguir:

1. una referencia documental o preparatoria registrada en A-11.33, y
2. una autorización operativa vigente para ejecutar sobre producción.

A-11.37 niega expresamente la segunda. A-11.22 y A-11.27 confirman que la solicitud no fue firmada. A-11.46 fijó la redacción canónica.

### 11.3 Redacción canónica

> **A2 no fue ejecutada. No existe autorización operativa vigente para ejecutarla. La referencia de A-11.33 a una autorización previa no habilita su ejecución. Cualquier ejecución requiere una autorización expresa, nueva y separada del propietario.**

Esta redacción no ejecuta A2, no crea roles, no modifica permisos y no autoriza migraciones.

### 11.4 Decisión requerida

Aprobar esta redacción canónica y corregir las referencias documentales que presenten A2 como autorizada para ejecutar. No se propone ninguna acción operativa de A2 en A-11.47.

**Estado formal:** A2 no ejecutada; redacción canónica pendiente de aprobación; autorización operativa inexistente.

---

## 12. Evidencia local de A-11.46

### 12.1 Entorno

- PostgreSQL descartable `postgres:18`, versión real 18.7 (`180007`), puerto local efímero.
- Contenedor `turnobot-a1146-pg18-20261212135745`.
- Bases `a1146_admin` y `a1146_empty`.
- Migraciones 001–010 aplicadas; versión 10.
- Manifiesto exacto de 10 archivos; SHA 010 `4df164a74da221478092080249ee4d848233eac446dace35cfe6d5939fd5b556`.
- 011/012 excluidas y no aplicadas.

### 12.2 Pruebas y verificaciones registradas

- 33 pruebas de integración aprobadas en `tests/test_a1146_integration_live.py`, incluyendo C4, C5, C8, C12, permisos por columna, fallo parcial real y base vacía.
- 153 pruebas focalizadas aprobadas en el registro de ejecución de A-11.46.
- MyPy: 11 archivos explícitos y 43 por configuración, sin errores.
- Ruff y formato: 11 archivos limpios.
- `git diff --check`: exit 0, con warnings CRLF de Windows.

### 12.3 Límites

- Todo ocurrió en bases descartables locales.
- No se probó B en producción.
- No se ejecutó A2.
- No se aplicaron 010/011/012 en producción.
- El contenedor fue destruido.
- A-11.47 no repitió ninguna de estas pruebas.

---

## 13. Riesgos residuales y hallazgos de código

| # | Riesgo o hallazgo | Severidad | Evidencia | Mitigación o decisión | Estado |
|---|---|---|---|---|---|
| 1 | B aplicada, pero eficacia no probada de forma independiente | Alta | `A1121` sin pruebas de conexión; `pg_conf_load_time` sin cambio; `A1122`/`A1127` sin salida | Revalidar B con evidencia reproducible cuando exista autorización | Abierto |
| 2 | Trazabilidad de autorización B incompleta | Media | `A1121` afirma autorización; `A1120` dice que B no se ejecutó y exige autorización | Aclarar el acto de autorización en el registro documental | Abierto |
| 3 | A2 sin autorización operativa vigente | Alta | `A1137`, `A1122`, `A1127`, `A1146` | No ejecutar A2; exigir autorización nueva y separada | Abierto |
| 4 | Contradicción documental A2 | Media | `A1133`/`A1138`/`A1140` vs `A1137`/`A1146` | Aprobar redacción canónica y corregir referencias | Abierto |
| 5 | `PUBLIC CONNECT` heredado | Media/Alta | A1: `db_connect=TRUE`; D1 pendiente | Aceptar D1 con B efectiva o abrir C | Abierto |
| 6 | `PUBLIC TEMP` heredado | Media | A1: `db_temp=TRUE`; D2 pendiente | Aceptar D2 con controles o abrir C | Abierto |
| 7 | `business_id` visible individualmente | Baja/Media | A1 y código D/G | Aceptar D3 o retirar D/G | Abierto |
| 8 | Divergencia D4 entre recomendación e implementación | Media | `database/pg_pool.py` líneas 451–455 y 548–554 | Aceptar variante o alinear código | Abierto |
| 9 | Guarda PII no bloquea `external_customer_id` | Media | `database/metrics_ro.py`, `_PII_COLUMNS` | Cerrar gap o aceptar defensa basada en grants | Abierto |
| 10 | A-11.46 trata B como condición futura | Baja documental | `A1146` §2.3, §2.5 | Corrección registrada en A-11.47 | Corregido documentalmente |
| 11 | Documentos operativos usan “aceptado” sin acto formal | Baja documental | `A117`/`A118` | No interpretar como aceptación del propietario | Aclarado |
| 12 | Árbol de trabajo con archivos ajenos a A-11.47 | Baja operativa | `git status` | No incluir ni declarar parte de la fase | Informativo |

### 13.1 Detalle de D4 en código

`database/pg_pool.py` fija:

- `METRICS_POOL_MAX_SIZE = 2`
- `METRICS_POOL_TIMEOUT = 5.0`
- `METRICS_CONNECT_TIMEOUT = 5`
- `METRICS_MAX_IDLE = 300.0`
- `METRICS_MAX_LIFETIME = 1800.0`

La construcción del pool de métricas en `database/pg_pool.py:548` usa explícitamente `min_size=0`, `max_size=2`, `max_idle=300.0`, `max_lifetime=1800.0`, `timeout=5.0` y `connect_timeout=5`. La variante implementada coincide con lo registrado en A-11.46 y difiere de la recomendación A-11.15 en `min_size`, `max_idle` y `max_lifetime`.

### 13.2 Detalle de D5 en código

`ensure_no_pii_columns()` usa `_PII_COLUMNS` para rechazar referencias directas a cuatro columnas. Las consultas constantes de D y G no referencian `external_customer_id`, pero la guarda no lo bloquea si en el futuro se agrega una consulta. Los grants de A1 sí lo deniegan, por lo que la protección efectiva actual depende de los grants y de la revisión de consultas.

---

## 14. Matriz de decisiones D1–D5 y A2

| ID | Decisión | Recomendación técnica | Estado formal | Evidencia principal | Pendiente |
|---|---|---|---|---|---|
| D1 | Mantener `PUBLIC CONNECT` y aislar por HBA | Aceptar D1; B es obligatoria para el aislamiento | PENDIENTE | A1, A1121, A-11.46 | Aceptar o rechazar D1; aceptar riesgo residual; decidir revalidación de B |
| D2 | Aceptar `PUBLIC TEMP` con controles | Aceptar D2 con límites; C solo si se exige “sin TEMP” | PENDIENTE | A1, A-11.46 | Aceptar o rechazar D2; abrir C si corresponde |
| D3 | `business_id` como identificador interno | Aceptar con `SELECT (business_id)` y D/G solo agregados | PENDIENTE | A1, código, A-11.46 | Aceptar o rechazar D3; retirar D/G si se rechaza |
| D4 | Pool dedicado y acotado | Aceptar D4; elegir variante implementada o recomendación A-11.15 | PENDIENTE | `pg_pool.py`, A-11.46 | Aceptar D4 y decidir parámetros |
| D5 | Verificación PII en dos fases | Aceptar D5; incluir `external_customer_id`; confirmar metadato de índice | PENDIENTE | A1, código, A-11.46 | Aceptar D5; decidir cierre del gap de guarda |
| A2 | Habilitar `LOGIN` y contraseña SCRAM | No ejecutar sin autorización operativa nueva | NO EJECUTADA / SIN AUTORIZACIÓN | A1122, A1127, A1137, A1146 | Aprobar redacción canónica; decidir si se autoriza A2 en el futuro |

**Total de decisiones aceptadas en este informe: 0.**

---

## 15. Matriz de autorizaciones separadas

### 15.1 Definiciones operativas

| Tipo | Qué permite | Qué no permite |
|---|---|---|
| Aceptación técnica | Aceptar la decisión y el riesgo residual | Cambiar código, configuración o producción |
| Autorización de implementación | Modificar código o configuración en repositorio o entorno local aislado | Ejecutar en producción |
| Autorización productiva | Ejecutar el cambio en producción | Aceptar decisiones ni ampliar alcance |

### 15.2 Matriz

| Elemento | Aceptación técnica | Autorización de implementación | Autorización productiva | Estado actual | Notas |
|---|---|---|---|---|---|
| D1 | PENDIENTE | PENDIENTE | PENDIENTE | Sin aceptación formal | B ya aplicada; eficacia a revalidar |
| D2 | PENDIENTE | PENDIENTE | PENDIENTE | Sin aceptación formal | C no autorizada |
| D3 | PENDIENTE | PENDIENTE | PENDIENTE | Sin aceptación formal | D/G condicionadas |
| D4 | PENDIENTE | PENDIENTE | PENDIENTE | Implementación A-11.45 sin aprobación formal | Elegir variante |
| D5 | PENDIENTE | PENDIENTE | PENDIENTE | Verificación A-11.46 sin aprobación formal | Gap de guarda |
| A1 | N/A | N/A | EJECUTADA HISTÓRICAMENTE | Rol y grants aplicados | No autoriza reejecución |
| B | N/A | N/A | EJECUTADA HISTÓRICAMENTE | 7 reglas HBA aplicadas | Eficacia y autorización a aclarar |
| A2 | N/A | PENDIENTE | NO AUTORIZADA | No ejecutada | Requiere autorización nueva y separada |
| 010 | N/A | PENDIENTE | NO AUTORIZADA | No aplicada | Requiere autorización separada |
| 011/012 | N/A | PENDIENTE | NO AUTORIZADA | No aplicadas | Requiere autorización separada |
| 032/033/034 | N/A | PENDIENTE | NO AUTORIZADA | No aplicadas | Requiere autorización separada |
| C | N/A | NO PROPUESTA | NO AUTORIZADA | No ejecutada | Solo si se rechaza D1/D2 |
| D | N/A | NO PROPUESTA | NO AUTORIZADA | No ejecutada | Reversión o `DROP ROLE`; no aplica aún |

### 15.3 Lectura de la matriz

- A1 y B no son autorizaciones vigentes para repetir operaciones; son hechos históricos.
- La autorización de A2 no se deduce de A1, de B ni de la referencia de A-11.33.
- La autorización de 010 no se deduce de la aceptación de D1–D5.
- La aceptación de D4 no autoriza desplegar el pool ni operar métricas.
- La aceptación de D5 no autoriza aplicar 010/011/012.

---

## 16. Recomendaciones, orden, criterios de aborto, limitaciones y dictamen

### 16.1 Recomendaciones al propietario

1. Aprobar o rechazar D1–D5 una por una, dejando registro del riesgo residual aceptado.
2. Aprobar la redacción canónica de A2 y corregir las referencias que la presentan como autorizada para ejecutar.
3. Exigir una revalidación reproducible de B antes de considerar que el aislamiento por base está demostrado.
4. Decidir si D4 se acepta como variante implementada o se alinea con A-11.15.
5. Decidir si el gap de `_PII_COLUMNS` se cierra antes de operar métricas.
6. No tratar la aceptación de decisiones como autorización de A2, migraciones o despliegues.

### 16.2 Orden condicional recomendado

El orden histórico fue A1 → B → A2. A1 y B ya fueron ejecutadas. Hacia adelante, el orden condicional es:

1. Aceptación formal de D1–D5 y de la redacción canónica de A2.
2. Revalidación de B con evidencia reproducible, si el propietario la exige.
3. Autorización nueva y separada de A2.
4. Ejecución de A2 solo si B está verificada y la autorización existe.
5. Operación de métricas con D4 y D5 implementados según la decisión.
6. 010/011/012 solo con autorización separada.

Este orden es una recomendación; A-11.47 no autoriza ninguno de sus pasos.

### 16.3 Criterios de aborto

Detener cualquier fase futura si:

- B no está verificada de forma reproducible y se pretende ejecutar A2.
- A2 no tiene autorización expresa, nueva y separada.
- D3 se rechaza pero `business_id` sigue concedido sin decisión.
- D4 usa el pool de la aplicación o supera `CONNECTION LIMIT 5`.
- D5 detecta PII o `external_customer_id` accesible.
- Se intenta aplicar 010/011/012 o desplegar como parte de A2.
- Se intenta modificar `PUBLIC`, roles, HBA o producción sin autorización.
- La evidencia de una prueba no es reproducible o no incluye la salida real.

### 16.4 Limitaciones

- A-11.47 no verificó producción.
- No revalidó B ni ejecutó pruebas de conexión.
- No ejecutó A2 ni migraciones.
- No repitió pruebas, lint, mypy ni CI.
- No hay firma ni aceptación del propietario.
- No se modificó A-11.46 ni las auditorías históricas.
- La contradicción A2 se resuelve documentalmente, no operativamente.

### 16.5 Dictamen

**A-11.47 COMPLETADO COMO DOCUMENTO DE DECISIÓN.**

- D1–D5: recomendaciones técnicas cerradas, aceptación formal pendiente.
- A1: ejecutada y auditada; no autoriza reejecución.
- B: ejecutada históricamente; eficacia efectiva y trazabilidad de autorización incompletas.
- A2: no ejecutada; sin autorización operativa vigente; redacción canónica pendiente de aprobación.
- Migraciones 010/011/012 y 032/033/034: no autorizadas.
- A-11 permanece **ABIERTO**.

---

## Decisiones pendientes de aceptación expresa del propietario

Ninguna de las siguientes decisiones está aceptada. El propietario debe pronunciarse por escrito sobre cada una. La firma o acto de aceptación no autoriza por sí mismo la ejecución productiva; para eso se requiere la autorización separada indicada en la sección 15.

| ID | Decisión pendiente | Pronunciamiento requerido | Efecto si se acepta | Efecto si se rechaza |
|---|---|---|---|---|
| D1 | Mantener `PUBLIC CONNECT` y aislar por HBA | Aceptar D1 y el riesgo residual; indicar si exige revalidar B | Se mantiene el diseño; B debe ser efectiva y verificable | Abrir C o aceptar que no hay aislamiento por base |
| D2 | Aceptar `PUBLIC TEMP` con controles | Aceptar D2 con límites o abrir C | Se mantienen controles operativos | Abrir C con impacto global |
| D3 | `business_id` como identificador interno | Aceptar D3 o retirar D/G | D y G pueden operar con agregados | Retirar D/G y no conceder `business_id` |
| D4 | Pool dedicado y parámetros | Aceptar D4 y elegir variante implementada o A-11.15 | Se fija el diseño del pool | No hay diseño alternativo aprobado |
| D5 | Verificación PII en dos fases | Aceptar D5; confirmar metadato de índice; decidir gap de guarda | Se adopta la verificación por fases | Verificación incompleta o bloqueada |
| A2 | Redacción canónica y eventual ejecución | Aprobar la redacción canónica; no autoriza ejecución | Se corrige el estado documental | Persiste la contradicción documental |
| B | Revalidación de eficacia | Decidir si exige prueba reproducible antes de A2 | Se cierra la brecha de evidencia | El aislamiento sigue sin demostración independiente |
| 010/011/012 | Migraciones de identidad | Autorización separada, si corresponde | No se autoriza en A-11.47 | Permanecen no aplicadas |
| 032/033/034 | Migraciones adicionales | Autorización separada, si corresponde | No se autoriza en A-11.47 | Permanecen no aplicadas |
| C/D | Cambios globales sobre `PUBLIC` o reversión | No propuestos; solo si se rechaza D1/D2 o se requiere reversión | No se autoriza en A-11.47 | No se ejecutan |

**Aceptación del propietario:** ____________________________________

**Fecha:** ____________________

**Aclaración:** este bloque está vacío. Su presencia no constituye aceptación ni autorización. A-11 permanece ABIERTO hasta que exista un pronunciamiento expreso y verificable.
