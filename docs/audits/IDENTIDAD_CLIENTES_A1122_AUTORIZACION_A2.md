# Identidad de Clientes — A-11.22: Revisión Posterior a B y Preparación de Autorización A2

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1`
**Estado de A-11:** ABIERTO (A1 ejecutada y auditada; B ejecutada; A2 pendiente)

**Documentos de referencia:**
- `docs/audits/IDENTIDAD_CLIENTES_A11_DICTAMEN_FINAL.md` — Dictamen final de A-11
- `docs/audits/IDENTIDAD_CLIENTES_A11_INDICE_EVIDENCIAS_FINAL.md` — Índice de evidencias
- `docs/audits/IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md` — Decisiones cerradas D1–D5
- `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_A_RO_METRICAS.md` — Autorización A (etapa A2)
- `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_B_PG_HBA.md` — Autorización B
- `docs/audits/IDENTIDAD_CLIENTES_A112_PROCEDIMIENTO_RO_CORREGIDO.md` — Procedimiento corregido del rol
- `docs/audits/IDENTIDAD_CLIENTES_A113_PREFLIGHT_METRICAS.md` — Preflight de métricas en producción
- `docs/audits/IDENTIDAD_CLIENTES_A114_DECISIONES_SEGURIDAD_METRICAS.md` — Decisiones de seguridad
- `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md` — Resultado de ejecución de fase B

**Naturaleza:** auditoría documental y técnica posterior a A-11.21, y preparación de paquete de autorización A2. No se ejecutó A2, no se habilitó LOGIN, no se establecieron contraseñas, no se ejecutó ALTER ROLE, CREATE ROLE, DROP ROLE, GRANT, REVOKE, no se modificó pg_hba.conf, no se aplicaron migraciones, no se modificaron datos, no se creó ni modificaron recursos AWS, no se modificó S3, no se desplegó, no se suspendieron servicios ni timers, no se realizó commit ni push.

---

## 1. Resultado de auditoría posterior a B

### 1.1 Verificación de las siete reglas aplicadas

Según `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md`, las siete reglas HBA se aplicaron exactamente según el diseño aprobado en A-11.20:

| Línea | Tipo | Base | Usuario | Dirección | Método |
|---|---|---|---|---|---|
| 121 | local | all | turnobot_metrics_ro | — | reject |
| 124 | hostssl | turnobot | turnobot_metrics_ro | 127.0.0.1/32 | scram-sha-256 |
| 125 | hostssl | turnobot | turnobot_metrics_ro | ::1/128 | scram-sha-256 |
| 128 | hostssl | all | turnobot_metrics_ro | 127.0.0.1/32 | reject |
| 129 | hostssl | all | turnobot_metrics_ro | ::1/128 | reject |
| 132 | hostnossl | all | turnobot_metrics_ro | 127.0.0.1/32 | reject |
| 133 | hostnossl | all | turnobot_metrics_ro | ::1/128 | reject |

### 1.2 Evidencia actual vs histórica

| Verificación | Evidencia fuente | Estado | Tipo de evidencia |
|---|---|---|---|
| Reglas HBA aplicadas | `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md` §3 | Aplicadas | Actual (post-B) |
| Errores HBA = 0 | `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md` §4.1 | Cero errores | Actual (post-B) |
| `pg_reload_conf() = t` | `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md` §4.2 | Exitoso | Actual (post-B) |
| Rol `turnobot_metrics_ro` NOLOGIN | `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md` §5.1 | `rolcanlogin = FALSE` | Actual (post-B) |
| Sesiones activas del rol = 0 | `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md` §5.1 | Cero sesiones | Actual (post-B) |
| Conectividad administrativa preservada | `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md` §5.2 | 2 sesiones postgres | Actual (post-B) |
| SHA-256 del backup original | `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md` §2 | `5a362999da209cb6cb6f121a7c900dd0286c1431d39dc911c54cece773a9c9d2` | Actual (post-B) |
| Rol `turnobot_metrics_ro` existe | `docs/audits/IDENTIDAD_CLIENTES_A117_RESULTADO_A1.md` | Creado en A1 | Histórica (post-A1) |
| Grants por columna aplicados | `docs/audits/IDENTIDAD_CLIENTES_A117_RESULTADO_A1.md` | 10 grants | Histórica (post-A1) |
| Auditoría A1 aprobada | `docs/audits/IDENTIDAD_CLIENTES_A118_AUDITORIA_A1.md` | APROBADO | Histórica (post-A1) |
| Preflight B aprobado | `docs/audits/IDENTIDAD_CLIENTES_A119_PREFLIGHT_B.md` | APTO PARA AUTORIZACIÓN | Histórica (pre-B) |
| Revisión final HBA aprobada | `docs/audits/IDENTIDAD_CLIENTES_A1120_REVISION_HBA.md` | APROBADO | Histórica (pre-B) |

### 1.3 Condiciones de la auditoría post-B

| # | Verificación | Resultado | Estado |
|---|---|---|---|
| 1 | Las siete reglas aplicadas coinciden con el diseño aprobado | Sí | VERIFICADO |
| 2 | Las reglas permiten exclusivamente la conectividad prevista | Sí (solo turnobot, solo loopback, solo TLS) | VERIFICADO |
| 3 | Existe rechazo de sockets Unix para el rol | Sí (regla 1: `local ... reject`) | VERIFICADO |
| 4 | Las conexiones sin TLS están rechazadas | Sí (reglas 6 y 7: `hostnossl ... reject`) | VERIFICADO |
| 5 | Las conexiones a otras bases están rechazadas | Sí (reglas 4 y 5: `hostssl all ... reject`) | VERIFICADO |
| 6 | Se conserva la restricción de loopback IPv4 e IPv6 | Sí (127.0.0.1/32 y ::1/128) | VERIFICADO |
| 7 | El rol continúa NOLOGIN según la última evidencia | Sí (`rolcanlogin = FALSE`) | VERIFICADO |
| 8 | No se modificaron permisos SQL durante B | Sí | VERIFICADO |
| 9 | El informe de ejecución contiene todas las evidencias necesarias | Sí | VERIFICADO |

Todas las condiciones de la auditoría post-B están verificadas con evidencia actual (post-B).

---

## 2. Estado actual documentado

| Elemento | Valor |
|---|---|
| Instancia EC2 | `i-008fce10e17156007` |
| Región AWS | `us-east-2` |
| Base de datos | `turnobot` |
| Versión PostgreSQL | `18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)` |
| `server_version_num` | `180007` |
| SSL | `on` |
| `listen_addresses` | `localhost` |
| Puerto | `5432` |
| `password_encryption` | `scram-sha-256` |
| Archivo HBA | `/etc/postgresql/18/main/pg_hba.conf` |
| SHA-256 del backup original de B | `5a362999da209cb6cb6f121a7c900dd0286c1431d39dc911c54cece773a9c9d2` |
| Rol `turnobot_metrics_ro` | Existe, `NOLOGIN`, `CONNECTION LIMIT 5` |
| Grants por columna del rol | 10 columnas (6 en `appointments`, 4 en `schema_migrations`) |
| HBA configurado | 7 reglas aplicadas y validadas |
| A2 (LOGIN y contraseña) | **NO ejecutada, SIN autorización** |
| Migración 010 | **NO aplicada, SIN autorización** |

---

## 3. Objetivo de A2

Habilitar `LOGIN` en `turnobot_metrics_ro` con una contraseña SCRAM generada aleatoriamente, gestionada únicamente en `.pgpass`/`PGPASSFILE` con permisos `0600` fuera del repositorio, y verificar que la conexión positiva a `turnobot` con TLS funciona.

A2 solo puede ejecutarse si B está aplicado y verificado (condición cumplida).

---

## 4. Alcance exacto de A2

Incluye:

- Verificación de `password_encryption = scram-sha-256`.
- Ajuste de sesión `SET password_encryption = 'scram-sha-256'` (no cambia el valor global).
- Asignación de contraseña mediante el prompt de `\password` (no se escribe en SQL, historial, informe, Git, DSN ni variable de entorno).
- `ALTER ROLE turnobot_metrics_ro LOGIN`.
- Creación de `.pgpass`/`PGPASSFILE` con permisos `0600`, fuera del repositorio.
- DSN sin contraseña embebida: `postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require&connect_timeout=5&application_name=turnobot-metrics-ro`.
- Verificación de conexión positiva con TLS.

No incluye:

- Creación del rol, grants ni settings (corresponde a A1, ya ejecutada).
- Edición de `pg_hba.conf` ni recarga de PostgreSQL (corresponde a B, ya ejecutada).
- Configuración del pool, `TURNOBOT_METRICS_PG_URL` ni servicio de métricas (paso operativo separado).
- Migraciones 010/011/012.
- Commit/push.

**El éxito de B no autoriza automáticamente A2.** Se requiere una autorización independiente y específica del propietario.

---

## 5. Precondiciones

1. A1 ejecutado y verificado: rol `turnobot_metrics_ro` existe con `NOLOGIN`, grants y settings correctos (verificado en A-11.17 y A-11.18).
2. B aplicado y verificado: bloque HBA específico activo, `pg_hba_file_rules` sin errores, pruebas positiva y negativas aprobadas (verificado en A-11.21).
3. Base `turnobot`, PostgreSQL 18.7 / `180007`, `ssl = on`, `listen_addresses = localhost`, `password_encryption = scram-sha-256` (verificado en A-11.21 preflight).
4. Evidencia de A-11.13 revalidada antes de ejecutar. Consultas y valores esperados:
   - Base `turnobot`, PostgreSQL 18.7 / `180007`.
   - `ssl = on`, `listen_addresses = localhost`, `password_encryption = scram-sha-256`.
   - `pg_hba_file_rules` con 0 errores de sintaxis.
   - Rol `turnobot_metrics_ro` existe con `rolcanlogin = FALSE`, `rolconnlimit = 5`.
   - Cero sesiones activas del rol.
   - Grants por columna de A1 activos (10 columnas: 6 en `appointments`, 4 en `schema_migrations`).
5. Autorización A2 otorgada por el propietario (pendiente).

Detenerse si falta cualquiera. No corregir automáticamente ninguna condición inesperada.

---

## 6. Identidad operativa requerida

Usuario administrador `postgres` conectado vía socket local en la instancia de producción, con perfil AWS `turnobot-operator` y SSM. La contraseña se genera aleatoriamente y se guarda solo en `.pgpass` del usuario operativo (`0600`), fuera del repositorio. No se imprime ni se incluye en el DSN.

No se deben leer ni imprimir secretos, `.pgpass`, `.env` ni claves.

---

## 7. SQL exacto previsto

```sql
-- A-11.22 / Autorización A2
-- Requiere A1 y B verificado.
-- No ejecutar sin autorización independiente del propietario.

SHOW password_encryption;              -- debe ser scram-sha-256
SET password_encryption = 'scram-sha-256';
SHOW password_encryption;              -- confirma scram-sha-256 aplicado
\password turnobot_metrics_ro
ALTER ROLE turnobot_metrics_ro LOGIN;
```

La contraseña se ingresa por el prompt de `\password`; no se escribe en SQL, historial, informe, Git, DSN ni variable de entorno. No usar `PGPASSWORD`.

### `.pgpass` y DSN

Después de A2, el operador del proceso de métricas debe usar un `.pgpass`/`PGPASSFILE` con permisos `0600`, fuera del repositorio:

```
127.0.0.1:5432:turnobot:turnobot_metrics_ro:<CONTRASEÑA>
```

DSN sin contraseña:

```
postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require&connect_timeout=5&application_name=turnobot-metrics-ro
```

- `sslmode=require` es el mínimo; `verify-full` es preferido si el certificado lo permite.
- `sslmode=prefer` no es aceptable: puede degradar a no-TLS.
- `require` cifra, pero no verifica la identidad del servidor. Si no se usa `verify-full`, el riesgo residual debe aceptarse por escrito.
- No configurar `TURNOBOT_METRICS_PG_URL`, el pool ni el servicio en A-11.22. Es un paso operativo separado.

---

## 8. Configuración de autenticación

| Parámetro | Valor | Justificación |
|---|---|---|
| `password_encryption` | `scram-sha-256` | Método seguro de hash de contraseñas |
| Método de asignación | Prompt de `\password` | La contraseña no se escribe en texto plano |
| Almacenamiento | `.pgpass`/`PGPASSFILE` con `0600` | Fuera del repositorio, permisos restrictivos |
| DSN | Sin contraseña embebida | Evita exposición de credenciales |
| `sslmode` | `require` mínimo; `verify-full` preferido | TLS obligatorio por HBA |
| `application_name` | `turnobot-metrics-ro` | Observabilidad en `pg_stat_activity` |
| `connect_timeout` | `5 s` | Acota la conexión TCP/TLS |

---

## 9. Permisos mínimos

El rol `turnobot_metrics_ro` mantiene exactamente los permisos concedidos en A1:

- `CONNECT` en base `turnobot`
- `USAGE` en esquema `public`
- `SELECT` por columna sobre 6 columnas de `public.appointments` (`status`, `business_id`, `appointment_date`, `appointment_time`, `resource_id`, `created_at`)
- `SELECT` por columna sobre 4 columnas de `public.schema_migrations` (`version`, `name`, `checksum`, `applied_at`)

No se conceden nuevos permisos en A2. No se concede `SELECT` de tabla completa. No se conceden privilegios de escritura, `CREATE`, `TEMP`, `TRUNCATE`, `REFERENCES`, `TRIGGER`.

**Contingencia D3 / `business_id`:**

- **Condición que activa la contingencia:** El propietario rechaza D3 (aceptar `business_id` como identificador interno para consultas D/G) o retira D/G del alcance del rol.
- **Riesgo de aislamiento entre comercios:** Si `business_id` permanece concedido, el rol puede leer identificadores individuales de comercio. Si D3 se rechaza, `business_id` no debe estar en los grants.
- **Evidencia necesaria:** Verificación de `has_column_privilege('turnobot_metrics_ro', 'public.appointments', 'business_id', 'SELECT')` = `TRUE` si D3 se acepta, `FALSE` si se rechaza.
- **Comportamiento seguro esperado:** Si D3 se rechaza, `business_id` se revoca mediante autorización D. Las consultas D y G salen del alcance del rol.
- **Condiciones para detener A2:** Si D3 se rechaza y `business_id` sigue presente en los grants de `appointments`, detener A2 y no habilitar `LOGIN` hasta resolverlo.
- **Tratamiento de la contingencia:** No se amplían privilegios ni se exponen datos de otros comercios. Cualquier cambio en el grant de `business_id` requiere autorización D separada.

---

## 10. Validaciones previas

Ejecutar como administrador autorizado, en la instancia correcta, antes de A2:

1. Confirmar `password_encryption = scram-sha-256`.
2. Confirmar `ssl = on`.
3. Confirmar `listen_addresses = localhost`.
4. Confirmar que las 7 reglas HBA están activas y sin errores en `pg_hba_file_rules`.
5. Confirmar que `turnobot_metrics_ro` existe con `NOLOGIN` y `rolconnlimit = 5`.
6. Confirmar que las grants por columna de A1 están activas.
7. Confirmar que no hay sesiones activas del rol.
8. Confirmar que la evidencia de A-11.13 está revalidada.

Detenerse si falta cualquiera.

---

## 11. Pruebas posteriores

### 11.1 Verificación de conexión positiva

Solo con A2 y B:

```bash
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require" \
     -c "SELECT current_user, current_database(),
                (SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()) AS ssl,
                current_setting('transaction_read_only') AS solo_lectura;"
```

Esperado:

- Conexión exitosa.
- `current_user = turnobot_metrics_ro`.
- `current_database = turnobot`.
- `ssl = t`.
- `solo_lectura = on`.

### 11.2 Verificación de atributos

```sql
SELECT rolname, rolsuper, rolcreatedb, rolcreaterole,
       rolreplication, rolbypassrls, rolconnlimit,
       rolcanlogin, rolinherit
FROM pg_roles
WHERE rolname = 'turnobot_metrics_ro';

SELECT r.rolname AS rol_otorgado, m.admin_option
FROM pg_auth_members m
JOIN pg_roles r ON r.oid = m.roleid
WHERE m.member = (SELECT oid FROM pg_roles WHERE rolname = 'turnobot_metrics_ro');
```

Esperado:

- `rolsuper = FALSE`.
- `rolcreatedb = FALSE`.
- `rolcreaterole = FALSE`.
- `rolreplication = FALSE`.
- `rolbypassrls = FALSE`.
- `rolconnlimit = 5`.
- `rolcanlogin = TRUE` después de A2.
- `rolinherit = FALSE`.
- Cero filas en `pg_auth_members` (cero membresías).

Cualquier valor diferente de los esperados es motivo de aborto inmediato.

### 11.3 Sesiones activas

```sql
SELECT count(*) AS sesiones_metricas
FROM pg_stat_activity
WHERE usename = 'turnobot_metrics_ro';
```

Después de A2, el proceso de métricas debe mantenerse dentro de `CONNECTION LIMIT 5` y del pool `max_size<=2`.

### 11.4 Pruebas negativas (solo en entorno aislado)

- `SELECT customer_name, phone, customer_email FROM public.appointments;` → debe fallar.
- `SELECT external_customer_id FROM public.appointments;` → debe fallar.
- `SELECT * FROM public.appointments;` → debe fallar.
- `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE` sobre `appointments` → deben fallar.
- `CREATE TABLE ...` → debe fallar.
- `SELECT` sobre tablas no autorizadas → debe fallar.

No usar `PGPASSWORD`; usar `.pgpass` o el prompt de libpq.

---

## 12. Protección de PII

| Columna | `has_column_privilege(..., 'SELECT')` esperado | Estado en A1 |
|---|---|---|
| `customer_name` | FALSE | Concedido en A1 |
| `phone` | FALSE | Concedido en A1 |
| `customer_email` | FALSE | Concedido en A1 |
| `management_token_hash` | FALSE | Concedido en A1 |
| `idempotency_key` | FALSE | Concedido en A1 |
| `external_customer_id` | FALSE | Concedido en A1 |
| `id` | FALSE | Concedido en A1 |
| `service` | FALSE | Concedido en A1 |
| `appointment_end` | FALSE | Concedido en A1 |
| `duration` | FALSE | Concedido en A1 |

A2 no modifica ningún permiso. Todas las columnas PII y no concedidas permanecen en `FALSE`.

---

## 13. Criterios de aborto

Detener A2 si:

- B no está aplicado y verificado.
- `password_encryption` no es SCRAM y no se autoriza el ajuste de sesión.
- `ssl` no está activo y no hay una decisión explícita de aceptar no-TLS.
- La conexión positiva a `turnobot` con TLS falla por HBA.
- Aparecen membresías, ownership o privilegios no previstos.
- Se intenta aplicar 010/011/012 o desplegar como parte de A2.
- No hay autorización independiente del propietario para A2.

---

## 14. Rollback completo

La reversión de A es D, no A/B:

1. `ALTER ROLE turnobot_metrics_ro NOLOGIN`.
2. Identificar y, solo con autorización D, terminar sesiones del rol.
3. Revocar primero `SELECT` por columna; después privilegios de tabla.
4. Revocar `USAGE` y `CONNECT` explícitos.
5. `ALTER ROLE ... IN DATABASE turnobot RESET ALL`.
6. Retirar `.pgpass` y DSN. **La retirada de HBA (B) solo aplica en el rollback completo D (A+B), no en un rollback aislado de A2.** Si se revierte solo A2, las reglas HBA de B se mantienen activas.
7. Verificar cero sesiones, cero grants y cero dependencias; recién entonces `DROP ROLE` (solo con autorización D).
8. No usar `DROP OWNED BY` como atajo.

---

## 15. Evidencias que deben conservarse

- SHA y rama del repositorio; estado de Git; hash del presente documento.
- Identidad del operador, fecha/hora y autorización A2.
- Salida de precondiciones: A1 verificado, B verificado, base, versión, instancia.
- `SHOW password_encryption` antes y después del ajuste de sesión.
- Resultado de la verificación de conexión positiva (sin contraseña).
- Ruta y permisos `0600` de `.pgpass`/`PGPASSFILE` (sin contenido del archivo).
- Atributos del rol, membresías, grants por tabla/columna y privilegios efectivos.
- Confirmación de que no se expusieron contraseñas ni secretos.

---

## 16. Riesgos residuales

| # | Riesgo | Severidad | Mitigación |
|---|---|---|---|
| 1 | Si B no está verificado antes de A2, el rol puede conectarse sin el aislamiento HBA previsto | Alta | Verificar B antes de ejecutar A2 |
| 2 | `sslmode=require` cifra pero no verifica la identidad del servidor | Baja/Media | Usar `verify-full` o aceptar el riesgo por escrito |
| 3 | La contraseña en `.pgpass` con permisos laxos expone el secreto | Media | Permisos `0600`, fuera del repositorio |
| 4 | `default_transaction_read_only` es reversible por la sesión | Media | No usarlo como frontera de seguridad |
| 5 | `PUBLIC TEMP` permite objetos temporales y consumo de recursos | Media | Pool <=2, un proceso, timeouts, supervisión de disco |
| 6 | `PUBLIC CONNECT` permite conexión a otras bases si el orden HBA es incorrecto | Media/Alta | Pruebas negativas obligatorias |

---

## 17. Declaración explícita de autorización

**Este documento es exclusivamente una preparación de autorización. A2 NO está autorizada.**

El éxito de B no autoriza automáticamente A2. Se requiere una **autorización independiente y específica del propietario** para ejecutar A2 (habilitar `LOGIN` y establecer contraseña en `turnobot_metrics_ro`).

No ejecutar A2 hasta recibir autorización expresa del propietario.

---

## 18. Dictamen final

**LISTO PARA SOLICITAR AUTORIZACIÓN A2.**

El paquete de autorización A2 está completo, reproducible y verificable. Todas las precondiciones (A1 ejecutado y verificado, B aplicado y verificado) están cumplidas con evidencia actual. El diseño es coherente con A115 y no introduce contradicciones con A-11.21.

**A-11 permanece ABIERTO.** A2 permanece SIN AUTORIZACIÓN hasta aprobación expresa del propietario. La migración 010 permanece SIN AUTORIZACIÓN.

**DETENIDO.** No se realizaron cambios productivos durante esta fase. No se realizó commit ni push.

---

## 19. Estado de Git y archivos

- Archivos rastreados modificados: ninguno
- Archivos nuevos no rastreados:
  - `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md` (este documento)
- Commit/push: no realizados
- Producción/AWS: sin cambios (esta fase es exclusivamente de auditoría y preparación documental)
