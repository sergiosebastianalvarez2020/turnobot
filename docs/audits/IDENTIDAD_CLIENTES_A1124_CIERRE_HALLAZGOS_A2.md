# Identidad de Clientes — A-11.24: Cierre de Hallazgos de la Revisión Independiente de A2

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1`
**Estado de A-11:** ABIERTO (A1 ejecutada y auditada; B ejecutada; A2 pendiente)

**Documentos de referencia:**
- `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md` — Paquete de autorización A2 (modificado en esta fase)
- `docs/audits/IDENTIDAD_CLIENTES_A1123_REVISION_INDEPENDIENTE_A2.md` — Revisión independiente de A2 (no modificado)

**Naturaleza:** cierre documentado de los siete hallazgos de la revisión independiente A-11.23. Esta fase es exclusivamente documental y de revisión local. No se conectó a AWS, no se utilizó SSM, no se conectó a PostgreSQL de producción, no se ejecutó SQL, no se habilitó LOGIN, no se crearon ni modificaron contraseñas, roles ni permisos, no se ejecutaron migraciones, no se modificaron configuraciones del servidor ni archivos de la aplicación, no se realizaron commits, push, merges ni cambios de ramas. No se modificó el informe original A-11.23.

---

## 1. Rama y SHA inicial

| Elemento | Valor |
|---|---|
| Rama | `feature/customer-identity-schema` |
| SHA inicial | `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1` |

---

## 2. Documentos revisados

| Documento | Uso en esta fase |
|---|---|
| `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md` | Documento modificado para corregir los 7 hallazgos |
| `docs/audits/IDENTIDAD_CLIENTES_A1123_REVISION_INDEPENDIENTE_A2.md` | Revisión independiente con los 7 hallazgos (no modificado) |
| `docs/audits/IDENTIDAD_CLIENTES_A11_DICTAMEN_FINAL.md` | Dictamen final A-11 (condiciones C1–C12) |
| `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_A_RO_METRICAS.md` | Fuente de autoridad para A1/A2 |
| `docs/audits/IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md` | Decisiones D1–D5 |
| `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A1.md` | Antecedente A1 |
| `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A2.md` | Antecedente de diseño A2 |
| `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_B.md` | Antecedente B |
| `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md` | Evidencia de ejecución B en producción |
| `docs/audits/IDENTIDAD_CLIENTES_A117_RESULTADO_A1.md` | Evidencia de ejecución A1 en producción |
| `docs/audits/IDENTIDAD_CLIENTES_A118_AUDITORIA_A1.md` | Auditoría independiente A1 |

---

## 3. Los siete hallazgos originales

| ID | Severidad | Descripción breve | Archivo y sección |
|---|---|---|---|
| MEDIO-1 | Medio | Verificación de atributos incompleta (solo rolcanlogin, rolconnlimit; faltan atributos peligrosos y membresías) | A-11.22, sección 11.2 |
| MEDIO-2 | Medio | Rollback HBA insuficientemente especificado (retirada de HBA no diferenciada entre rollback aislado de A2 y rollback completo D) | A-11.22, sección 14, paso 6 |
| MEDIO-3 | Medio | Revalidación de A-11.13 sin especificar consultas ni valores esperados | A-11.22, sección 5, punto 4 |
| BAJO-1 | Bajo | Falta de comprobación de `transaction_read_only` en prueba de conexión positiva | A-11.22, sección 11.1 |
| BAJO-2 | Bajo | Falta de `SHOW password_encryption` después del `SET` en el SQL | A-11.22, sección 7 |
| BAJO-3 | Bajo | Falta de verificación de membresías (cero filas en `pg_auth_members`) | A-11.22, sección 11.2 |
| BAJO-4 | Bajo | Contingencia D3 / `business_id` no documentada | A-11.22, sección 9 |

---

## 4. Tratamiento aplicado a cada hallazgo

### MEDIO-1 — Verificación de atributos incompleta

**Tratamiento:** CERRADO.

**Ubicación en A-11.22:** Sección 11.2 "Verificación de atributos".

**Cambio realizado:** Se reemplazó la consulta simplificada (`rolname, rolcanlogin, rolconnlimit`) por una consulta ampliada que incluye todos los atributos peligrosos del rol:

- `rolsuper`, `rolcreatedb`, `rolcreaterole`, `rolreplication`, `rolbypassrls`, `rolconnlimit`, `rolcanlogin`, `rolinherit`.

Además se añadió una consulta de membresías (`pg_auth_members`) para verificar cero filas.

**Valores esperados documentados:**

- `rolsuper = FALSE`
- `rolcreatedb = FALSE`
- `rolcreaterole = FALSE`
- `rolreplication = FALSE`
- `rolbypassrls = FALSE`
- `rolconnlimit = 5`
- `rolcanlogin = TRUE` después de A2
- `rolinherit = FALSE`
- Cero filas en `pg_auth_members`

**Condición de aborto:** Cualquier valor diferente de los esperados es motivo de aborto inmediato.

---

### MEDIO-2 — Rollback HBA insuficientemente especificado

**Tratamiento:** CERRADO.

**Ubicación en A-11.22:** Sección 14 "Rollback completo", paso 6.

**Cambio realizado:** Se aclaró que la retirada de HBA (B) solo aplica en el rollback completo D (A+B), no en un rollback aislado de A2. El paso 6 ahora dice:

> "Retirar `.pgpass` y DSN. **La retirada de HBA (B) solo aplica en el rollback completo D (A+B), no en un rollback aislado de A2.** Si se revierte solo A2, las reglas HBA de B se mantienen activas."

**Riesgo mitigado:** Evita retirar prematuramente las reglas HBA en un rollback aislado de A2, lo cual rompería el aislamiento de base y TLS que B estableció.

---

### MEDIO-3 — Revalidación de A-11.13 sin especificar

**Tratamiento:** CERRADO.

**Ubicación en A-11.22:** Sección 5 "Precondiciones", punto 4.

**Cambio realizado:** Se sustituyó la genérica "Evidencia de A-11.13 revalidada antes de ejecutar" por una lista explícita de consultas y valores esperados:

- Base `turnobot`, PostgreSQL 18.7 / `180007`.
- `ssl = on`, `listen_addresses = localhost`, `password_encryption = scram-sha-256`.
- `pg_hba_file_rules` con 0 errores de sintaxis.
- Rol `turnobot_metrics_ro` existe con `rolcanlogin = FALSE`, `rolconnlimit = 5`.
- Cero sesiones activas del rol.
- Grants por columna de A1 activos (10 columnas: 6 en `appointments`, 4 en `schema_migrations`).

**Riesgo mitigado:** Elimina la ambigüedad sobre qué debe revalidarse y qué valores son aceptables.

---

### BAJO-1 — Falta de comprobación de `transaction_read_only`

**Tratamiento:** CERRADO.

**Ubicación en A-11.22:** Sección 11.1 "Verificación de conexión positiva".

**Cambio realizado:** Se añadió `current_setting('transaction_read_only') AS solo_lectura` a la consulta de conexión positiva, con valor esperado `solo_lectura = on`.

**Riesgo mitigado:** Permite verificar que el modo read-only por rol/base configurado en A1 está activo después de A2.

---

### BAJO-2 — Falta de verificación de `password_encryption`

**Tratamiento:** CERRADO.

**Ubicación en A-11.22:** Sección 7 "SQL exacto previsto".

**Cambio realizado:** Se añadió `SHOW password_encryption;` después del `SET password_encryption = 'scram-sha-256';` para confirmar el valor aplicado en la sesión.

**Riesgo mitigado:** Confirma explícitamente que el ajuste de sesión a SCRAM-SHA-256 surtió efecto antes de asignar la contraseña.

---

### BAJO-3 — Falta de verificación de membresías

**Tratamiento:** CERRADO.

**Ubicación en A-11.22:** Sección 11.2 "Verificación de atributos".

**Cambio realizado:** Se añadió una consulta a `pg_auth_members` para verificar que el rol no tiene membresías en otros roles, con valor esperado de cero filas. Esto se incluye junto con la ampliación de MEDIO-1.

**Riesgo mitigado:** Detecta membresías inesperadas que podrían ampliar privilegios del rol indirectamente.

---

### BAJO-4 — Contingencia D3 / `business_id`

**Tratamiento:** CERRADO.

**Ubicación en A-11.22:** Sección 9 "Permisos mínimos".

**Cambio realizado:** Se añadió un bloque "Contingencia D3 / `business_id`" que documenta:

- Condición que activa la contingencia: el propietario rechaza D3 o retira D/G del alcance del rol.
- Riesgo de aislamiento entre comercios: si `business_id` permanece concedido, el rol puede leer identificadores individuales de comercio.
- Evidencia necesaria: verificación de `has_column_privilege` para `business_id` (`TRUE` si D3 aceptado, `FALSE` si rechazado).
- Comportamiento seguro esperado: si D3 se rechaza, `business_id` se revoca mediante autorización D; las consultas D y G salen del alcance.
- Condiciones para detener A2: si D3 se rechaza y `business_id` sigue presente en los grants, detener A2 y no habilitar `LOGIN`.
- Tratamiento: no se amplían privilegios ni se exponen datos de otros comercios.

**Riesgo mitigado:** Documenta explícitamente qué ocurre si D3 se rechaza y cómo manejarlo sin ampliar privilegios.

---

## 5. Ubicación exacta de cada modificación en A-11.22

| Hallazgo | Sección | Línea aproximada | Cambio |
|---|---|---|---|
| MEDIO-1 | 11.2 | ~257-280 | Consulta ampliada con todos los atributos + membresías |
| MEDIO-2 | 14 (paso 6) | ~320 | Aclaración de que retirada de HBA solo aplica a rollback completo D |
| MEDIO-3 | 5 (punto 4) | ~134 | Lista explícita de consultas y valores esperados de A-11.13 |
| BAJO-1 | 11.1 | ~243 | Añadido `current_setting('transaction_read_only')` |
| BAJO-2 | 7 | ~158 | Añadido `SHOW password_encryption` después del `SET` |
| BAJO-3 | 11.2 | ~257-280 | Añadida consulta de `pg_auth_members` |
| BAJO-4 | 9 | ~215 | Añadido bloque "Contingencia D3 / `business_id`" |

---

## 6. Hallazgos cerrados

Todos los 7 hallazgos quedan cerrados:

| ID | Severidad | Estado |
|---|---|---|
| MEDIO-1 | Medio | CERRADO |
| MEDIO-2 | Medio | CERRADO |
| MEDIO-3 | Medio | CERRADO |
| BAJO-1 | Bajo | CERRADO |
| BAJO-2 | Bajo | CERRADO |
| BAJO-3 | Bajo | CERRADO |
| BAJO-4 | Bajo | CERRADO |

---

## 7. Hallazgos parcialmente resueltos

Ninguno. Todos los hallazgos tienen tratamiento explícito y completo.

---

## 8. Hallazgos pendientes y justificación

Ninguno. No quedan hallazgos pendientes de la revisión A-11.23.

---

## 9. Validación de coherencia del procedimiento A2

Se verificó que:

- El alcance de A2 no se amplió: sigue siendo exclusivamente `ALTER ROLE ... LOGIN`, contraseña SCRAM por prompt, `.pgpass` `0600`, DSN sin contraseña, verificación de conexión positiva.
- Las migraciones 010/011/012 siguen excluidas explícitamente.
- La separación entre autorización técnica y autorización del responsable se mantiene.
- El SQL mínimo previamente aprobado se conserva sin ampliación.
- No hay contradicciones entre A-11.22 y A-11.23.
- No se introdujeron instrucciones que impliquen ejecutar operaciones no autorizadas.
- A2 sigue declarada como NO AUTORIZADA hasta aprobación expresa del propietario.

---

## 10. Archivos modificados y creados

| Archivo | Acción | Descripción |
|---|---|---|
| `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md` | Modificado | Corrección de los 7 hallazgos de A-11.23 |
| `docs/audits/IDENTIDAD_CLIENTES_A1124_CIERRE_HALLAZGOS_A2.md` | Creado | Este informe |

---

## 11. Estado de Git

| Elemento | Valor |
|---|---|
| Rama | `feature/customer-identity-schema` |
| SHA inicial | `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1` |
| Archivos rastreados modificados | Ninguno |
| Archivos nuevos no rastreados | `docs/audits/IDENTIDAD_CLIENTES_A1124_CIERRE_HALLAZGOS_A2.md` |
| Archivos rastreados modificados en esta fase | `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md` (modificación de contenido, no rastreados previamente en Git) |
| Commit/push | No realizados |
| Producción/AWS | Sin cambios |

---

## 12. Confirmación expresa de que no hubo conexión ni cambios en producción

- No se conectó a AWS.
- No se utilizó SSM ni AWS CLI.
- No se conectó a PostgreSQL de producción.
- No se ejecutó SQL contra producción.
- No se habilitó `LOGIN`.
- No se crearon ni modificaron contraseñas.
- No se modificaron roles ni permisos.
- No se ejecutaron migraciones (010, 011, 012).
- No se modificó `pg_hba.conf`.
- No se modificaron archivos de la aplicación.
- No se realizaron commits, push, merges ni cambios de ramas.
- No se modificó el informe original A-11.23.

---

## 13. Dictamen final sobre la preparación documental de A2

**A-11.24 se considera completado.**

Todos los 7 hallazgos de la revisión independiente A-11.23 tienen tratamiento explícito:

- 3 hallazgos MEDIO: CERRADOS.
- 4 hallazgos BAJO: CERRADOS.

El documento A-11.22 (`IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`) quedó listo para una nueva revisión independiente (A-11.25).

**Riesgos que siguen abiertos** (riesgos residuales documentados, no hallazgos del procedimiento):

- `sslmode=require` cifra pero no verifica la identidad del servidor (riesgo residual aceptado o `verify-full`).
- `default_transaction_read_only` es reversible por la sesión (no es frontera de seguridad).
- `PUBLIC TEMP` permite objetos temporales (controlado con pool, timeouts, supervisión).
- `PUBLIC CONNECT` permite conexión a otras bases si el orden HBA es incorrecto (mitigado por B y pruebas negativas).
- La contraseña en `.pgpass` con permisos laxos expone el secreto (controlado con `0600` fuera del repo).

**Recomendación:** Se sugiere una nueva revisión independiente A-11.25 antes de presentar el paquete al propietario para su autorización expresa.

**A-11 permanece ABIERTO.** A2 permanece SIN AUTORIZACIÓN hasta que el responsable del proyecto revise el paquete definitivo y otorgue autorización explícita, independiente y limitada al alcance aprobado. La migración 010 permanece SIN AUTORIZACIÓN.

**DETENIDO al finalizar A-11.24.** No continuar automáticamente con A2. No interpretar este trabajo documental como permiso para ejecutar A2.
