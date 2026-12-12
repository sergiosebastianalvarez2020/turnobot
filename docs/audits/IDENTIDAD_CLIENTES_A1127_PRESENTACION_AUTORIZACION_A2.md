# Identidad de Clientes — A-11.27: Presentación Formal de Autorización A2

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1`
**Estado de A-11:** ABIERTO (A1 ejecutada y verificada; B ejecutada y verificada; A2 pendiente)

**Documentos de referencia:**
- `docs/audits/IDENTIDAD_CLIENTES_A1125_REVISION_INDEPENDIENTE_A2.md` — Revisión independiente final APTO
- `docs/audits/IDENTIDAD_CLIENTES_A1126_REVISION_INTEGRAL_A116.md` — Revisión integral A-11.16
- `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md` — Paquete de autorización A2 (actualizado)
- `docs/audits/IDENTIDAD_CLIENTES_A1123_REVISION_INDEPENDIENTE_A2.md` — Revisión independiente anterior
- `docs/audits/IDENTIDAD_CLIENTES_A1124_CIERRE_HALLAZGOS_A2.md` — Cierre de hallazgos
- `docs/audits/IDENTIDAD_CLIENTES_A11_DICTAMEN_FINAL.md` — Dictamen final de A-11
- `docs/audits/IDENTIDAD_CLIENTES_A11_INDICE_EVIDENCIAS_FINAL.md` — Índice de evidencias
- `docs/audits/IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md` — Decisiones D1–D5
- `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_A_RO_METRICAS.md` — Autorización A (etapa A2)

**Naturaleza:** presentación formal de autorización A2 al responsable. Documento de solo lectura y de solicitud de decisión. No se ejecutó A2, no se habilitó LOGIN, no se establecieron contraseñas, no se modificaron roles ni permisos, no se ejecutaron migraciones, no se modificó producción, no se realizó commit ni push.

---

## A. Estado ejecutivo

### A.1 Situación actual de A-11

| Fase | Estado | Evidencia clave |
|---|---|---|
| A1 | Ejecutada y verificada en producción | Rol `turnobot_metrics_ro` creado con `NOLOGIN`; 10 grants por columna; settings por rol/base; auditoría independiente APROBADA |
| B | Ejecutada y verificada en producción | 7 reglas HBA aplicadas; 0 errores de sintaxis; recarga controlada exitosa; pruebas positiva y negativas aprobadas; conectividad administrativa preservada |
| A2 | Preparada, técnicamente APTO | Paquete completo, revisión independiente APTO (A-11.25), 7 hallazgos de A-11.23 cerrados |
| Migración 010 | SIN AUTORIZACIÓN | No ejecutada; requiere autorización separada del propietario |
| A-11 | ABIERTO | Condiciones C1–C12 pendientes de cierre del propietario |

### A.2 Qué se solicita en esta presentación

Se solicita al responsable la **autorización expresa e independiente de la fase A2** para:

- Habilitar `LOGIN` en el rol `turnobot_metrics_ro`.
- Establecer una contraseña SCRAM-SHA-256 generada aleatoriamente.
- Almacenar la contraseña únicamente en `.pgpass`/`PGPASSFILE` con permisos `0600`, fuera del repositorio.
- Verificar la conexión positiva a la base `turnobot` con TLS.

A2 **no** incluye crear el rol (ya existe, fase A1), no incluye modificar `pg_hba.conf` (ya aplicado, fase B), no incluye otorgar nuevos permisos SQL (los grants por columna ya están aplicados en A1), y no incluye la migración 010/011/012.

### A.3 Condición de cierre de A-11

A-11 permanece **ABIERTO**. La autorización de A2 es un paso intermedio dentro del orden operativo **A1 → B → A2**. Ninguna etapa se habilita automáticamente por la aprobación de la anterior. La migración 010 requiere una autorización separada e informada del propietario y permanece sin autorización.

---

## B. Qué se solicita autorizar

### B.1 Alcance exacto de A2 (reproducido del procedimiento aprobado)

El alcance de A2 es **exclusivamente** el siguiente:

1. **Verificación de autenticación:** `SHOW password_encryption;` debe devolver `scram-sha-256`.
2. **Ajuste de sesión:** `SET password_encryption = 'scram-sha-256';` (solo afecta la sesión actual; no cambia el valor global).
3. **Asignación de contraseña:** `SE` ingresa por el prompt de `\password turnobot_metrics_ro`; la contraseña no se escribe en SQL, historial, informe, Git, DSN ni variable de entorno.
4. **Habilitación de acceso:** `ALTER ROLE turnobot_metrics_ro LOGIN;`.
5. **Almacenamiento de credencial:** `.pgpass`/`PGPASSFILE` con permisos `0600`, fuera del repositorio:
   ```
   127.0.0.1:5432:turnobot:turnobot_metrics_ro:<CONTRASEÑA>
   ```
6. **DSN sin contraseña embebida:**
   ```
   postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require&connect_timeout=5&application_name=turnobot-metrics-ro
   ```
7. **Verificación de conexión positiva:** conexión TLS a `turnobot` con el rol `turnobot_metrics_ro`.

### B.2 Qué NO se autoriza en A2

- Crear el rol `turnobot_metrics_ro` (ya existe, fase A1).
- Modificar `pg_hba.conf` ni recargar PostgreScript (ya aplicado, fase B).
- Conceder o revocar permisos SQL (los grants por columna de A1 permanecen inalterados).
- Cambiar `PUBLIC`, `CONNECT`, `TEMP`, `USAGE` ni configuración global (corresponde a C, no propuesta).
- Crear el pool de métricas, `TURNOBOT_METRICS_PG_URL` ni el servicio de métricas (paso operativo separado).
- Aplicar las migraciones 010, 011 o 012.
- Modificar infraestructura AWS, IAM, SSM, EC2, S3 o red.
- Commit o push de cambios operativos.

---

## C. Impacto

### C.1 Permisos que se habilitarían

Tras A2, el rol `turnobot_metrics_ro` pasaría de `NOLOGIN` a `LOGIN = TRUE`, manteniendo `CONNECTION LIMIT 5`. Esto permite que el proceso de métricas dedicado se autentique y se conecte a la base de datos.

### C.2 Datos que podrían consultarse

El rol conserva exclusivamente los grants por columna concedidos en A1:

**Columnas de `public.appointments` (concedidas):**
- `status`, `business_id`, `appointment_date`, `appointment_time`, `resource_id`, `created_at`

**Columnas de `public.schema_migrations` (concedidas):**
- `version`, `name`, `checksum`, `applied_at`

No se concede `SELECT` de tabla completa en ninguna tabla.

### C.3 Información expresamente excluida

Todas las columnas PII y no concedidas permanecen en `FALSE` (no accesibles):

| Clase | Columnas excluidas |
|---|---|
| PII directa | `customer_name`, `phone`, `customer_email` |
| Identificador sensible | `external_customer_id` (BSUID de WhatsApp) |
| Secretos / identificadores | `management_token_hash`, `idempotency_key` |
| Otros datos no necesarios | `id`, `service`, `appointment_end`, `duration` |
| Columnas de 010 (no existen sin 010) | `customer_id`, `hold_expires_at` (no verificables hasta 010) |

### C.4 Riesgos residuales

| # | Riesgo | Severidad | Mitigación |
|---|---|---|---|
| 1 | Si B no está verificado antes de A2, el rol puede conectarse sin el aislamiento HBA previsto | Alta | Verificar B antes de ejecutar A2 (ya cumplido) |
| 2 | `sslmode=require` cifra pero no verifica la identidad del servidor | Baja/Media | Usar `verify-full` o aceptar el riesgo por escrito |
| 3 | La contraseña en `.pgpass` con permisos laxos expone el secreto | Media | Permisos `0600`, fuera del repositorio |
| 4 | `default_transaction_read_only` es reversible por la sesión | Media | No usarlo como frontera de seguridad |
| 5 | `PUBLIC TEMP` permite objetos temporales y consumo de recursos | Media | Pool <=2, un proceso, timeouts, supervisión de disco |
| 6 | `PUBLIC CONNECT` permite conexión a otras bases si el orden HBA es incorrecto | Media/Alta | Pruebas negativas obligatorias |

### C.5 Controles que protegen la información de clientes

- Los grants son **por columna**, no de tabla completa.
- Todas las columnas PII y sensibles permanecen sin concesión.
- Las consultas de métricas A–G devuelven solo agregados (sin identificadores de comercios individuales cuando D/G se ejecutan con agregación).
- `sslmode=require` impone cifrado en el transporte.
- El rol no tiene `LOGIN` hasta A2, y `CONNECTION LIMIT 5` acota las sesiones simultáneas.
- El aislamiento por base y TLS impuesto por B (reglas HBA) está activo.

---

## D. Procedimiento

### D.1 Precondiciones

Ejecutar como administrador autorizado, en la instancia de producción, antes de A2:

1. A1 ejecutado y verificado: rol `turnobot_metrics_ro` existe con `NOLOGIN`, grants y settings correctos (verificado en A-11.17 y A-11.18).
2. B aplicado y verificado: bloque HBA específico activo, `pg_hba_file_rules` sin errores, pruebas positiva y negativas aprobadas (verificado en A-11.21).
3. Base `turnobot`, PostgreSQL 18.7 / `180007`, `ssl = on`, `listen_addresses = localhost`, `password_encryption = scram-sha-256` (verificado en preflight de A-11.21).
4. Evidencia de A-11.13 revalidada antes de ejecutar:
   - Base `turnobot`, PostgreSQL 18.7 / `180007`.
   - `ssl = on`, `listen_addresses = localhost`, `password_encryption = scram-sha-256`.
   - `pg_hba_file_rules` con 0 errores de sintaxis.
   - Rol `turnobot_metrics_ro` existe con `rolcanlogin = FALSE`, `rolconnlimit = 5`.
   - Cero sesiones activas del rol.
   - Grants por columna de A1 activos (10 columnas: 6 en `appointments`, 4 en `schema_migrations`).
5. Autorización A2 otorgada por el propietario (pendiente de esta presentación).

Detenerse si falta cualquiera. No corregir automáticamente ninguna condición inesperada.

### D.2 Identidad operativa requerida

Usuario administrador `postgres` conectado vía socket local en la instancia de producción, con perfil AWS `turnobot-operator` y SSM. La contraseña se genera aleatoriamente y se guarda solo en `.pgpass` del usuario operativo (`0600`), fuera del repositorio. No se imprime ni se incluye en el DSN.

No se deben leer ni imprimir secretos, `.pgpass`, `.env` ni claves.

### D.3 Operaciones exactas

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

### D.4 Validaciones posteriores

#### D.4.1 Verificación de conexión positiva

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

#### D.4.2 Verificación de atributos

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

#### D.4.3 Sesiones activas

```sql
SELECT count(*) AS sesiones_metricas
FROM pg_stat_activity
WHERE usename = 'turnobot_metrics_ro';
```

Después de A2, el proceso de métricas debe mantenerse dentro de `CONNECTION LIMIT 5` y del pool `max_size<=2`.

### D.5 Criterios de aborto

Detener A2 si:

- B no está aplicado y verificado.
- `password_encryption` no es SCRAM y no se autoriza el ajuste de sesión.
- `ssl` no está activo y no hay una decisión explícita de aceptar no-TLS.
- La conexión positiva a `turnobot` con TLS falla por HBA.
- Aparecen membresías, ownership o privilegios no previstos.
- Se intenta aplicar 010/011/012 o desplegar como parte de A2.
- No hay autorización independiente del propietario para A2.

### D.6 Rollback completo

La reversión de A es D, no A/B:

1. `ALTER ROLE turnobot_metrics_ro NOLOGIN`.
2. Identificar y, solo con autorización D, terminar sesiones del rol.
3. Revocar primero `SELECT` por columna; después privilegios de tabla.
4. Revocar `USAGE` y `CONNECT` explícitos.
5. `ALTER ROLE ... IN DATABASE turnobot RESET ALL`.
6. Retirar `.pgpass` y DSN. **La retirada de HBA (B) solo aplica en el rollback completo D (A+B), no en un rollback aislado de A2.** Si se revierte solo A2, las reglas HBA de B se mantienen activas.
7. Verificar cero sesiones, cero grants y cero dependencias; recién entonces `DROP ROLE` (solo con autorización D).
8. No usar `DROP OWNED BY` como atajo.

### D.6 Evidencia que debe conservarse

- SHA y rama del repositorio; estado de Git; hash del presente documento.
- Identidad del operador, fecha/hora y autorización A2.
- Salida de precondiciones: A1 verificado, B verificado, base, versión, instancia.
- `SHOW password_encryption` antes y después del ajuste de sesión.
- Resultado de la verificación de conexión positiva (sin contraseña).
- Ruta y permisos `0600` de `.pgpass`/`PGPASSFILE` (sin contenido del archivo).
- Atributos del rol, membresías, grants por tabla/columna y privilegios efectivos.
- Confirmación de que no se expusieron contraseñas ni secretos.

---

## E. Autorización

**Este documento es exclusivamente una solicitud de autorización. A2 NO está autorizada hasta que el responsable complete y firme el bloque siguiente.**

| Elemento | Valor |
|---|---|
| Responsable | ____________________ |
| Fecha | ____________________ |
| Rama / SHA | `feature/customer-identity-schema` / `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1` |

### E.1 Opciones de decisión

Marque **una** de las siguientes:

| Opción | Descripción | Firma |
|---|---|---|
| **AUTORIZAR A2** | Habilitar `LOGIN` y establecer contraseña SCRAM en `turnobot_metrics_ro`, exactamente según el alcance de §B.1 | ____________________ |
| **RECHAZAR A2** | No ejecutar A2; el rol permanece `NOLOGIN` | ____________________ |
| **SOLICITAR MODIFICACIONES** | Revisar y ajustar el alcance antes de decidir | ____________________ |

### E.2 Condiciones de la autorización (si se selecciona AUTORIZAR)

- A2 se ejecuta exactamente según el alcance de §B.1, sin ampliar ni modificar el alcance técnico.
- Se requiere autorización independiente para C (cambios globales sobre `PUBLIC`) y D (reversión/`DROP ROLE`) si fueran necesarios.
- No se autoriza la migración 010/011/012 como parte de A2.
- La autoridad de aborto es una persona identificada, no el agente.
- Cualquier condición imprevista obliga a detener y aplicar el rollback de §D.6.

### E.3 Declaración del responsable

El responsable declara que ha revisado el paquete de autorización A2, entiende el alcance y los riesgos residuales, y otorga (o deniega) la autorización según la opción seleccionada.

**Firma:** ____________________ **Fecha:** ____________________

---

## Estado Git y confirmación de no intervención

- No se conectó a AWS ni a producción.
- No se ejecutó SQL ni modificaron roles, permisos o contraseñas.
- No se modificó `pg_hba.conf` ni se recargó PostgreSQL.
- No se ejecutaron migraciones.
- No se realizó commit ni push.
- Archivo nuevo no rastreado: `docs/audits/IDENTIDAD_CLIENTES_A1127_PRESENTACION_AUTORIZACION_A2.md`.

**A2 continúa SIN AUTORIZACIÓN hasta recibir aprobación expresa del responsable.**
