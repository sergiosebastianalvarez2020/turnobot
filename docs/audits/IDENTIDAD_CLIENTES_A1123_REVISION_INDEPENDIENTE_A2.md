# Identidad de Clientes — A-11.23: Revisión Técnica Independiente de la Autorización A2

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1`
**Estado de A-11:** ABIERTO (A1 ejecutada y auditada; B ejecutada; A2 pendiente)

**Documento auditado:** `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`

**Naturaleza:** revisión técnica independiente y exhaustiva de solo lectura. No se conectó a AWS, no se utilizó SSM, no se conectó a PostgreSQL de producción, no se ejecutó SQL, no se habilitó LOGIN, no se crearon ni modificaron contraseñas, roles ni permisos, no se ejecutaron migraciones, no se modificaron configuraciones del servidor ni archivos de la aplicación, no se realizaron commits, push, merges ni cambios de ramas. No se modificó el documento A-11.22 original.

---

## 1. Resumen ejecutivo

El paquete de autorización A2 (`docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`) está **técnicamente completo y correctamente diseñado**. El alcance está bien delimitado, el SQL es mínimo y seguro, la autenticación protege las credenciales, la PII permanece sin concesión, y el rollback vía D está definido.

Sin embargo, se identificaron hallazgos de severidad **MEDIO** y **BAJO** que deben corregirse o aclararse antes de presentar el paquete al propietario para su autorización expresa. Ningún hallazgo es CRÍTICO ni ALTO.

**Dictamen final:** APTO CON CONDICIONES.

---

## 2. Archivos y documentos revisados

| Documento | Uso en la revisión |
|---|---|
| `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md` | Documento auditado (paquete A2) |
| `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A2.md` | Antecedente de diseño A2 (referencia) |
| `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A1.md` | Antecedente A1 (rol, grants, settings) |
| `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_B.md` | Antecedente B (HBA, recarga) |
| `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md` | Evidencia de ejecución B en producción |
| `docs/audits/IDENTIDAD_CLIENTES_A117_RESULTADO_A1.md` | Evidencia de ejecución A1 en producción |
| `docs/audits/IDENTIDAD_CLIENTES_A118_AUDITORIA_A1.md` | Auditoría independiente A1 (APROBADO) |
| `docs/audits/IDENTIDAD_CLIENTES_A11_DICTAMEN_FINAL.md` | Dictamen final A-11 (condiciones C1–C12) |
| `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_A_RO_METRICAS.md` | Fuente de autoridad para A1/A2 |
| `docs/audits/IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md` | Decisiones D1–D5 |
| `migrations_pg/010_customer_identity.sql` | Verificación de columnas `customer_id`/`hold_expires_at` |
| `database/pg_migrator.py` | Verificación del runner de migraciones (010/011/012) |
| `scripts/migrate_pg.py` | Verificación del CLI de migraciones |
| `database/pg_pool.py` | Verificación de `configure_pg_session` y parámetros de pool |

---

## 3. Evidencias de A1 y B encontradas

| Evidencia | Fuente | Estado | Tipo |
|---|---|---|---|
| Rol `turnobot_metrics_ro` creado, NOLOGIN, CONNECTION LIMIT 5 | `A117_RESULTADO_A1.md` §4.1 | Verificado | Actual (post-A1) |
| 10 grants por columna (6 appointments, 4 schema_migrations) | `A117_RESULTADO_A1.md` §4.4–4.5 | Verificado | Actual (post-A1) |
| Columnas PII en FALSE | `A117_RESULTADO_A1.md` §4.7 | Verificado | Actual (post-A1) |
| Configuración por rol/base (6 settings) | `A117_RESULTADO_A1.md` §4.3 | Verificado | Actual (post-A1) |
| Cero membresías, cero sesiones activas | `A117_RESULTADO_A1.md` §4.1, §4.11 | Verificado | Actual (post-A1) |
| Auditoría A1 independiente | `A118_AUDITORIA_A1.md` | APROBADO | Actual (post-A1) |
| 7 reglas HBA aplicadas, 0 errores | `A1121_RESULTADO_B.md` §3, §4.1 | Verificado | Actual (post-B) |
| `pg_reload_conf() = t` | `A1121_RESULTADO_B.md` §4.2 | Verificado | Actual (post-B) |
| Conectividad administrativa preservada | `A1121_RESULTADO_B.md` §5.2 | Verificado | Actual (post-B) |
| Backup SHA-256 de pg_hba.conf | `A1121_RESULTADO_B.md` §2 | Registrado | Actual (post-B) |

Todas las precondiciones de A2 (A1 ejecutado y verificado, B aplicado y verificado) están cumplidas con evidencia actual post-ejecución.

---

## 4. Matriz de revisión de A2

| Punto | Revisado | Resultado | Observación |
|---|---|---|---|
| A. Alcance y autorización | Sí | OK | Delimitado, excluye 010, requiere autorización independiente |
| B. SQL y permisos mínimos | Sí | OK | SQL mínimo, sin nuevos grants, sin escritura |
| C. Autenticación y credenciales | Sí | OK | SCRAM, \password prompt, .pgpass 0600, DSN sin password |
| D. Configuración operativa | Sí | OK | postgres vía socket, turnobot, TLS, loopback, HBA compatibles |
| E. Protección de datos y PII | Sí | OK | Todas las columnas PII en FALSE, customer_id/hold_expires_at no accesibles |
| F. Validaciones posteriores | Sí | OK con observaciones | Pruebas positiva y negativas definidas; verificación de atributos incompleta |
| G. Rollback y criterios de aborto | Sí | OK con observaciones | Rollback vía D definido; paso 6 de HBA requiere aclaración |

---

## 5. Revisión del SQL y permisos (análisis estático)

### 5.1 Sentencias SQL propuestas (sección 7 del documento A2)

```sql
SHOW password_encryption;              -- debe ser scram-sha-256
SET password_encryption = 'scram-sha-256';
\password turnobot_metrics_ro
ALTER ROLE turnobot_metrics_ro LOGIN;
```

**Análisis:**

| Sentencia | Efecto | Riesgo | Veredicto |
|---|---|---|---|
| `SHOW password_encryption` | Lectura de configuración | Ninguno | OK |
| `SET password_encryption = 'scram-sha-256'` | Ajuste de sesión (no global) | Ninguno, solo afecta la sesión actual | OK |
| `\password turnobot_metrics_ro` | Asignación de contraseña por prompt | La contraseña no se escribe en SQL, historial, Git, DSN ni variable de entorno | OK |
| `ALTER ROLE turnobot_metrics_ro LOGIN` | Habilita LOGIN en el rol existente | Efecto: el rol puede conectar. El aislamiento por base y TLS impuesto por B está activo. Requiere B verificado previamente. | OK (con precondición B) |

**No se conceden nuevos permisos.** A2 solo habilita LOGIN y establece contraseña. Los grants por columna de A1 permanecen inalterados.

**Permisos efectivos del rol (sin cambios en A2):**
- `CONNECT` en base `turnobot` (explícito de A1 + heredado de PUBLIC)
- `USAGE` en esquema `public` (explícito de A1 + heredado de PUBLIC)
- `SELECT` por columna: 6 columnas de `appointments`, 4 columnas de `schema_migrations`
- Sin `SELECT` de tabla completa, sin escritura, sin `CREATE`, `TEMP`, `TRUNCATE`, `REFERENCES`, `TRIGGER`

### 5.2 Coherencia con el repositorio

- `migrations_pg/010_customer_identity.sql` agrega columnas `customer_id` y `hold_expires_at` a `appointments` (líneas 226-229). Estas columnas **no existen** en producción (010 no aplicada). El documento A2 correctamente no presupone su existencia y las marca como no concedidas (sección 12).
- El runner `database/pg_migrator.py` aplica todas las migraciones pendientes del directorio especificado. Con el repo completo incluiría 010, 011 y 012. El documento A2 correctamente excluye 010/011/012 de su alcance.
- `database/pg_pool.py` `configure_pg_session()` fija `TimeZone`, `lock_timeout`, `statement_timeout` pero no `default_transaction_read_only` ni `idle_in_transaction_session_timeout`. Estos últimos se configuran por rol/base en A1 (no modificados por A2). Coherente.

---

## 6. Revisión de autenticación y PII

### 6.1 Autenticación

| Elemento | Valor en A2 | Veredicto |
|---|---|---|
| Método de autenticación | SCRAM-SHA-256 | OK (compatible con `password_encryption = scram-sha-256` verificado en producción) |
| Asignación de contraseña | Prompt de `\password` | OK (no escrita en texto plano) |
| Almacenamiento | `.pgpass`/`PGPASSFILE` con `0600`, fuera del repositorio | OK |
| DSN | Sin contraseña embebida | OK |
| `sslmode` | `require` mínimo, `verify-full` preferido | OK (riesgo residual documentado) |
| `sslmode=prefer` | Rechazado explícitamente | OK |
| Pool de la aplicación | No reutilizado | OK (paso operativo separado) |

### 6.2 Protección de PII

| Columna | `has_column_privilege` esperado | Estado en A1 | Modificado en A2 |
|---|---|---|---|
| `customer_name` | FALSE | FALSE | No |
| `phone` | FALSE | FALSE | No |
| `customer_email` | FALSE | FALSE | No |
| `management_token_hash` | FALSE | FALSE | No |
| `idempotency_key` | FALSE | FALSE | No |
| `external_customer_id` | FALSE | FALSE | No |
| `id` | FALSE | FALSE | No |
| `service` | FALSE | FALSE | No |
| `appointment_end` | FALSE | FALSE | No |
| `duration` | FALSE | FALSE | No |
| `customer_id` | N/A (no existe sin 010) | No existe | No |
| `hold_expires_at` | N/A (no existe sin 010) | No existe | No |

**Veredicto:** A2 no modifica ningún permiso. Todas las columnas PII y no concedidas permanecen en `FALSE`. `customer_id` y `hold_expires_at` no se presupongan disponibles (correcto, 010 no aplicada).

---

## 7. Evaluación del rollback

### 7.1 Procedimiento de rollback (sección 14 del documento A2)

1. `ALTER ROLE turnobot_metrics_ro NOLOGIN`.
2. Identificar y, solo con autorización D, terminar sesiones del rol.
3. Revocar primero `SELECT` por columna; después privilegios de tabla.
4. Revocar `USAGE` y `CONNECT` explícitos.
5. `ALTER ROLE ... IN DATABASE turnobot RESET ALL`.
6. Retirar HBA (B), `.pgpass` y DSN.
7. Verificar cero sesiones, cero grants y cero dependencias; recién entonces `DROP ROLE` (solo con autorización D).
8. No usar `DROP OWNED BY` como atajo.

**Análisis:**

| Criterio | Estado | Observación |
|---|---|---|
| Devuelve al estado previo | OK | NOLOGIN, revoca grants, RESET ALL |
| Revoca permisos y credenciales | OK | Revoca SELECT, USAGE, CONNECT; retira .pgpass y DSN |
| Vuelve el rol a NOLOGIN | OK | Paso 1 |
| No afecta a otros usuarios/servicios | OK | Específico a `turnobot_metrics_ro` |
| Orden de ejecución claro | OK | Secuencia numerada |
| Fallos parciales | MEDIO | No define qué hacer si falla un paso intermedio (ej. falla al revocar un grant) |
| Condiciones de aborto | OK | Definidas en sección 13 |
| Autoridad de aborto | MEDIO | No identifica quién puede ordenar el aborto (debe ser una persona identificada, no el agente) |

**Observación MEDIO-2 (rollover de HBA):** El paso 6 dice "Retirar HBA (B)". Si se hace rollback solo de A2 (sin rollback completo de B), retirar la regla HBA rompería el aislamiento que B estableció para otros propósitos futuros. Debe aclararse que la retirada de HBA es parte del rollback completo D (A+B), no del rollback de A2 aislado.

---

## 8. Hallazgos clasificados por severidad

### MEDIO-1 — Verificación de atributos incompleta (sección 11.2)

**Archivo y sección:** `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`, sección 11.2

**Problema:** La consulta de verificación de atributos solo revisa `rolname, rolcanlogin, rolconnlimit`. No verifica `rolsuper = FALSE`, `rolcreaterole = FALSE`, `rolcreatedb = FALSE`, `rolreplication = FALSE`, `rolbypassrls = FALSE`, `rolinherit = FALSE`, ni cero membresías. Aunque A1 ya verificó estos atributos, la verificación post-A2 debería ser autocontenida para detectar cualquier cambio inesperado.

**Riesgo:** Un cambio no intencionado en atributos peligrosos del rol podría pasar desapercibido después de A2.

**Corrección recomendada:** Ampliar la consulta de sección 11.2 para incluir todos los atributos peligrosos y cero membresías, como se hace en `IDENTIDAD_CLIENTES_A116_AUTORIZACION_A2.md` sección 8.2.

**Bloquea autorización:** No.

### MEDIO-2 — Retirada de HBA en rollback de A2 (sección 14, paso 6)

**Archivo y sección:** `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`, sección 14, paso 6

**Problema:** El paso 6 del rollback dice "Retirar HBA (B), .pgpass y DSN". Si el rollback es solo de A2 (no de B completo), retirar la regla HBA rompería el aislamiento por base y TLS que B estableció. La retirada de HBA debe ser parte del rollback completo D (A+B), no del rollback aislado de A2.

**Riesgo:** Retirar prematuramente las reglas HBA dejaría sin aislamiento de base a futuros consumidores del rol, o generaría confusión sobre qué está revertido.

**Corrección recomendada:** Aclarar que el paso 6 (retirar HBA) solo aplica en el contexto del rollback completo D (A+B), y que un rollback aislado de A2 solo debe hacer `ALTER ROLE ... NOLOGIN` y retirar `.pgpass`/DSN, sin tocar HBA.

**Bloquea autorización:** No.

### MEDIO-3 — Precondición de revalidación de A-11.13 sin especificar (sección 5, punto 4)

**Archivo y sección:** `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`, sección 5, punto 4

**Problema:** La precondición dice "Evidencia de A-11.13 revalidada antes de ejecutar" pero no especifica qué consultas de revalidar ni qué valores se esperan. Esto deja la revalidación a interpretación del operador.

**Riesgo:** Una revalidación incompleta o inconsistente podría pasar desapercibida.

**Corrección recomendada:** Listar explícitamente las consultas de revalidación de A-11.13 (base `turnobot`, PostgreSQL 18.7, SSL on, SCRAM, rol ausente/presente, 0 errores HBA) y los valores esperados.

**Bloquea autorización:** No.

### BAJO-1 — Verificación de transaction_read_only ausente (sección 11.1)

**Archivo y sección:** `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`, sección 11.1

**Problema:** La prueba de conexión positiva no incluye `current_setting('transaction_read_only')` para verificar que el modo read-only por rol/base está activo, a diferencia de lo que hace `IDENTIDAD_CLIENTES_A116_AUTORIZACION_A2.md` sección 9.5.

**Riesgo:** Bajo. El modo read-only se configura por rol/base en A1 y no se modifica en A2. La verificación es un complemento, no un control crítico.

**Corrección recomendada:** Añadir `current_setting('transaction_read_only')` a la consulta de conexión positiva, esperando `on`.

**Bloquea autorización:** No.

### BAJO-2 — SHOW password_encryption después del SET ausente (sección 7 vs sección 15)

**Archivo y sección:** `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`, sección 7 (SQL) vs sección 15 (evidencias)

**Problema:** La sección 15 menciona conservar `SHOW password_encryption` antes y después del ajuste de sesión, pero el SQL de la sección 7 solo incluye `SHOW` antes y `SET` durante, sin un `SHOW` posterior que confirme el valor aplicado.

**Riesgo:** Bajo. El `SET` es de sesión y se confirma implícitamente por el éxito de `\password` y `ALTER ROLE`. La evidencia de `SHOW` posterior es un complemento.

**Corrección recomendada:** Añadir `SHOW password_encryption;` después del `SET` en el SQL de la sección 7 para confirmar el valor aplicado.

**Bloquea autorización:** No.

### BAJO-3 — Verificación de cero membresías ausente (sección 11.2)

**Archivo y sección:** `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`, sección 11.2

**Problema:** La consulta de verificación de atributos no incluye una verificación de cero membresías (`pg_auth_members`), que sí está presente en `IDENTIDAD_CLIENTES_A116_AUTORIZACION_A2.md` sección 8.2.

**Riesgo:** Bajo. Las membresías fueron verificadas en A1 y no se modifican en A2. Es un complemento de verificación.

**Corrección recomendada:** Añadir consulta de `pg_auth_members` para el rol, esperando cero filas.

**Bloquea autorización:** No.

### BAJO-4 — Contingencia D3/business_id no documentada (sección 9)

**Archivo y sección:** `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`, sección 9

**Problema:** La sección 9 lista `business_id` como una de las columnas concedidas (basado en D3 aceptado en A1). Si el propietario rechaza D3 en el futuro, `business_id` no debería estar concedido. El documento A2 no documenta esta contingencia, aunque A2 no modifica permisos.

**Riesgo:** Bajo. A2 no otorga ni revoca permisos; esta es una preocupación de A1/D3. El documento A2 refleja el estado actual de A1.

**Corrección recomendada:** Añadir una nota en la sección 9 indicando que si D3 se rechaza posteriormente, `business_id` debe ser revocado mediante autorización D, y que A2 no modifica este estado.

**Bloquea autorización:** No.

---

## 9. Dictamen final

**APTO CON CONDICIONES**

### Qué se verificó

- El alcance de A2 está exactamente delimitado: solo `ALTER ROLE ... LOGIN`, contraseña SCRAM por prompt, `.pgpass` `0600`, DSN sin contraseña, verificación de conexión positiva.
- A2 está claramente distinguido de B (HBA) y de 010/011/012 (migraciones).
- Se exige autorización independiente y expresa del propietario; se declara explícitamente que el éxito de B no autoriza automáticamente A2.
- El SQL es mínimo y no otorga nuevos permisos.
- La autenticación protege las credenciales (no se escribe en texto plano, .pgpass con 0600 fuera del repo, DSN sin password).
- TLS es obligatorio (`sslmode=require` mínimo, `verify-full` preferido).
- Todas las columnas PII permanecen en `FALSE`; `customer_id`/`hold_expires_at` no se presupongan disponibles sin 010.
- El rollback vía D está definido y devuelve el rol a NOLOGIN.
- Los criterios de aborto están definidos.
- Todas las precondiciones (A1 ejecutado y verificado, B aplicado y verificado) están cumplidas con evidencia actual post-ejecución.

### Qué no pudo verificarse

- La ejecución real de A2 (no se ejecutó por restricción de esta fase).
- La conexión positiva real con TLS (requiere ejecutar A2).
- La existencia física del archivo `.pgpass` con permisos `0600` en el servidor (requiere ejecutar A2).

### Qué condiciones faltan

- Autorización independiente y expresa del propietario para A2.
- Revalidación de la evidencia de A-11.13 antes de ejecutar (con consultas específicas definidas).

### Qué debe corregirse antes de solicitar autorización

1. **MEDIO-1:** Ampliar la verificación de atributos en sección 11.2 para incluir todos los atributos peligrosos y cero membresías.
2. **MEDIO-2:** Aclarar que la retirada de HBA (paso 6 del rollback) solo aplica en el rollback completo D (A+B), no en un rollback aislado de A2.
3. **MEDIO-3:** Especificar las consultas y valores esperados de la revalidación de A-11.13 en la precondición 4.
4. **BAJO-1:** Añadir `current_setting('transaction_read_only')` a la prueba de conexión positiva.
5. **BAJO-2:** Añadir `SHOW password_encryption` después del `SET` en el SQL de sección 7.
6. **BAJO-3:** Añadir verificación de cero membresías en sección 11.2.
7. **BAJO-4:** Añadir nota sobre contingencia D3/business_id en sección 9.

### Riesgos que permanecen

- `sslmode=require` cifra pero no verifica la identidad del servidor (riesgo residual aceptado o `verify-full`).
- `default_transaction_read_only` es reversible por la sesión (no es frontera de seguridad).
- `PUBLIC TEMP` permite objetos temporales (controlado con pool, timeouts, supervisión).
- `PUBLIC CONNECT` permite conexión a otras bases si el orden HBA es incorrecto (mitigado por B y pruebas negativas).
- La contraseña en `.pgpass` con permisos laxos expone el secreto (controlado con `0600` fuera del repo).

---

## 10. Lista exacta de condiciones previas a la autorización de A2

1. El propietario debe otorgar autorización independiente y específica para A2 (habilitar `LOGIN` y establecer contraseña en `turnobot_metrics_ro`).
2. B debe estar aplicado y verificado (ya cumplido: 7 reglas HBA, 0 errores, reload exitoso).
3. A1 debe estar ejecutado y verificado (ya cumplido: rol NOLOGIN, 10 grants por columna, configuración por rol/base).
4. La evidencia de A-11.13 debe revalidarse antes de ejecutar (base `turnobot`, PostgreSQL 18.7, SSL on, SCRAM, 0 errores HBA).
5. Los hallazgos MEDIO-1, MEDIO-2 y MEDIO-3 deben corregirse en el documento A2.
6. Los hallazgos BAJO-1 a BAJO-4 deben corregirse en el documento A2 (recomendado, no bloqueante).

---

## 11. Estado Git y archivos

- **SHA inicial:** `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1`
- **Archivo revisado (no modificado):** `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`
- **Archivo nuevo creado:** `docs/audits/IDENTIDAD_CLIENTES_A1123_REVISION_INDEPENDIENTE_A2.md`
- **Archivos rastreados modificados:** ninguno
- **Commit/push:** no realizados
- **Producción/AWS:** sin cambios (esta fase es exclusivamente de revisión documental de solo lectura)
- **No se conectó a AWS, no se utilizó SSM, no se conectó a PostgreSQL de producción, no se ejecutó SQL.**

**A-11 permanece ABIERTO.** A2 permanece SIN AUTORIZACIÓN hasta que el propietario revise este informe y otorgue autorización expresa, independiente y limitada al alcance aprobado. La migración 010 permanece SIN AUTORIZACIÓN.

**DETENIDO al finalizar A-11.23.** No continuar automáticamente con A2.
