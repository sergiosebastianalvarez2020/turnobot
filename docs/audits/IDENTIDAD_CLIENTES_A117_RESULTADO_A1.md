# Identidad de Clientes — A-11.17: Resultado de Ejecución A1

**Fecha:** 2026-12-11
**Hora de ejecución:** 2026-12-11T13:06:00Z (aproximada)
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Estado de A-11:** ABIERTO (A1 ejecutada; B y A2 pendientes)

**Autorización:** Propietario autorizó exclusivamente la fase A1 según `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A1.md`.

**Naturaleza:** resultado de ejecución controlada en producción. No se ejecutó B, no se ejecutó A2, no se modificó `pg_hba.conf`, no se aplicaron migraciones, no se modificó AWS.

---

## 1. Servidor y base verificados

| Elemento | Valor |
|---|---|
| Instancia EC2 | `i-008fce10e17156007` |
| Perfil AWS | `turnobot-operator` |
| Región | `us-east-2` |
| Base | `turnobot` |
| Usuario de inspección | `postgres` (vía socket local, SSM) |
| Versión PostgreSQL | `18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)` |
| `server_version_num` | `180007` |
| SSL | `on` |
| `listen_addresses` | `localhost` |
| Puerto | `5432` |
| `password_encryption` | `scram-sha-256` |

---

## 2. Procedimiento utilizado

`docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A1.md` — Autorización A1: creación del rol `NOLOGIN`, grants por columna, settings por rol/base y verificación de privilegios.

SQL ejecutado exactamente como documentado:

1. `CREATE ROLE turnobot_metrics_ro NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT CONNECTION LIMIT 5`
2. `GRANT CONNECT ON DATABASE turnobot TO turnobot_metrics_ro`
3. `GRANT USAGE ON SCHEMA public TO turnobot_metrics_ro`
4. `GRANT SELECT (status, business_id, appointment_date, appointment_time, resource_id, created_at) ON TABLE public.appointments TO turnobot_metrics_ro`
5. `GRANT SELECT (version, name, checksum, applied_at) ON TABLE public.schema_migrations TO turnobot_metrics_ro`
6. `ALTER ROLE ... IN DATABASE turnobot SET default_transaction_read_only = on`
7. `ALTER ROLE ... IN DATABASE turnobot SET statement_timeout = '30s'`
8. `ALTER ROLE ... IN DATABASE turnobot SET lock_timeout = '5s'`
9. `ALTER ROLE ... IN DATABASE turnobot SET idle_in_transaction_session_timeout = '60s'`
10. `ALTER ROLE ... IN DATABASE turnobot SET temp_file_limit = '128MB'`
11. `ALTER ROLE ... IN DATABASE turnobot SET search_path = public`

---

## 3. Operaciones ejecutadas

Todas las 11 sentencias SQL de A1 se ejecutaron con `exit status 0` y sin errores en stderr.

---

## 4. Resultado de cada verificación

### 4.1 Atributos del rol

| Atributo | Valor esperado | Valor observado | Estado |
|---|---|---|---|
| `rolname` | `turnobot_metrics_ro` | `turnobot_metrics_ro` | OK |
| `rolsuper` | FALSE | FALSE | OK |
| `rolinherit` | FALSE | FALSE | OK |
| `rolcreaterole` | FALSE | FALSE | OK |
| `rolcreatedb` | FALSE | FALSE | OK |
| `rolcanlogin` | FALSE (NOLOGIN) | FALSE | OK |
| `rolreplication` | FALSE | FALSE | OK |
| `rolbypassrls` | FALSE | FALSE | OK |
| `rolconnlimit` | 5 | 5 | OK |

### 4.2 Membresías

| Verificación | Esperado | Observado | Estado |
|---|---|---|---|
| Filas en `pg_auth_members` | 0 | 0 | OK |

### 4.3 Settings por rol/base

| Setting | Valor esperado | Observado | Estado |
|---|---|---|---|
| `default_transaction_read_only` | on | on | OK |
| `statement_timeout` | 30s | 30s | OK |
| `lock_timeout` | 5s | 5s | OK |
| `idle_in_transaction_session_timeout` | 60s | 60s | OK |
| `temp_file_limit` | 128MB | 128MB | OK |
| `search_path` | public | public | OK |

### 4.4 Privilegios de tabla

| Verificación | Esperado | Observado | Estado |
|---|---|---|---|
| `has_table_privilege(appointments, SELECT)` | FALSE | FALSE | OK |
| `has_table_privilege(schema_migrations, SELECT)` | FALSE | FALSE | OK |
| `has_any_column_privilege(appointments, SELECT)` | TRUE | TRUE | OK |
| `has_any_column_privilege(schema_migrations, SELECT)` | TRUE | TRUE | OK |

### 4.5 Privilegios por columna — `appointments`

| Columna | Esperado | Observado | Estado |
|---|---|---|---|
| `status` | TRUE | TRUE | OK |
| `business_id` | TRUE | TRUE | OK |
| `appointment_date` | TRUE | TRUE | OK |
| `appointment_time` | TRUE | TRUE | OK |
| `resource_id` | TRUE | TRUE | OK |
| `created_at` | TRUE | TRUE | OK |

### 4.6 Privilegios por columna — `schema_migrations`

| Columna | Esperado | Observado | Estado |
|---|---|---|---|
| `version` | TRUE | TRUE | OK |
| `name` | TRUE | TRUE | OK |
| `checksum` | TRUE | TRUE | OK |
| `applied_at` | TRUE | TRUE | OK |

### 4.7 Columnas PII y no concedidas (todas deben ser FALSE)

| Columna | Observado | Estado |
|---|---|---|
| `customer_name` | FALSE | OK |
| `phone` | FALSE | OK |
| `customer_email` | FALSE | OK |
| `management_token_hash` | FALSE | OK |
| `idempotency_key` | FALSE | OK |
| `external_customer_id` | FALSE | OK |
| `id` | FALSE | OK |
| `service` | FALSE | OK |
| `appointment_end` | FALSE | OK |
| `duration` | FALSE | OK |

### 4.8 Privilegios de base y esquema

| Verificación | Esperado | Observado | Estado |
|---|---|---|---|
| `has_database_privilege(turnobot, CONNECT)` | TRUE | TRUE | OK |
| `has_database_privilege(turnobot, TEMP)` | TRUE (heredado de PUBLIC) | TRUE | OK |
| `has_database_privilege(turnobot, CREATE)` | FALSE | FALSE | OK |
| `has_schema_privilege(public, USAGE)` | TRUE | TRUE | OK |
| `has_schema_privilege(public, CREATE)` | FALSE | FALSE | OK |

### 4.9 Grants efectivos

| Vista | Filas esperadas | Filas observadas | Estado |
|---|---|---|---|
| `information_schema.role_table_grants` | 0 | 0 | OK |
| `information_schema.role_column_grants` | 10 | 10 | OK |
| `information_schema.role_usage_grants` | 0 | 0 | OK |

### 4.10 Funciones SECURITY DEFINER y default ACL

| Verificación | Esperado | Observado | Estado |
|---|---|---|---|
| Funciones SECURITY DEFINER en `public` | 0 | 0 | OK |
| `pg_default_acl` cambios | Sin cambios | Sin cambios | OK |

### 4.11 Sesiones activas y HBA

| Verificación | Esperado | Observado | Estado |
|---|---|---|---|
| `pg_stat_activity` sesiones `turnobot_metrics_ro` | 0 | 0 | OK |
| `pg_hba_file_rules` errores | 0 | 0 | OK |

---

## 5. Permisos efectivos

El rol `turnobot_metrics_ro` tiene:

- **Concedidos explícitamente:** `CONNECT` en base `turnobot`, `USAGE` en esquema `public`, `SELECT` por columna sobre 6 columnas de `appointments` y 4 columnas de `schema_migrations`.
- **NO concedidos:** `SELECT` de tabla completa, `CREATE`, `TEMP` explícito, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, `TRIGGER`, privilegios sobre columnas PII, membresías, ownership.
- **Heredados de PUBLIC:** `CONNECT` y `TEMP` en base `turnobot`, `USAGE` en esquema `public` (riesgos D1/D2 aceptados documentalmente).

---

## 6. Diferencias encontradas

Ninguna diferencia respecto al documento A1 aprobado. El SQL se ejecutó exactamente como se documentó y todas las verificaciones devuelven los valores esperados.

---

## 7. Riesgos residuales

| Riesgo | Severidad | Estado |
|---|---|---|
| `PUBLIC CONNECT` permite conexión a otras bases si B no se aplica | Media/Alta | Pendiente de autorización B |
| `PUBLIC TEMP` permite objetos temporales y consumo de recursos | Media | Aceptado con controles operativos (D2) |
| `default_transaction_read_only` es reversible por la sesión | Media | No usado como frontera de seguridad |
| `business_id` visible individualmente (D3 aceptado) | Baja/Media | Control obligatorio; D/G solo agregados |
| TLS `sslmode=require` sin `verify-full` | Baja/Media | Riesgo de identidad del servidor |

---

## 8. Confirmación de cierre obligatorio

| Ítem | Estado |
|---|---|
| A1 ejecutada | SÍ — completada exitosamente |
| Rol `turnobot_metrics_ro` creado | SÍ — con NOLOGIN |
| Rol sigue NOLOGIN | SÍ — `rolcanlogin = FALSE` |
| Permisos concedidos | Solo grants por columna previstos en A1 |
| Sin cambios en PUBLIC | CONFIRMADO — no se modificaron privilegios de PUBLIC |
| Sin modificaciones de pg_hba.conf | CONFIRMADO — 0 errores, sin cambios |
| Sin LOGIN ni contraseña | CONFIRMADO — rol NOLOGIN, sin contraseña asignada |
| Sin migraciones | CONFIRMADO — 010, 011, 012 no aplicadas |
| Sin cambios AWS | CONFIRMADO — solo SSM de ejecución SQL |
| Sin despliegues | CONFIRMADO |
| Sin modificaciones de archivos rastreados | CONFIRMADO — solo archivo de resultado nuevo (no rastreado) |

---

## 9. Detención

Tras verificar A1, el trabajo se detiene.

- **NO se ejecutará B** (pg_hba.conf y recarga).
- **NO se ejecutará A2** (contraseña y LOGIN).
- Se presenta este informe al propietario y se espera una autorización nueva y específica para la siguiente fase.
- La migración 010 continúa sin autorización.

---

## 10. Estado de Git y archivos nuevos

- Archivos rastreados modificados: ninguno
- Archivos nuevos no rastreados:
  - `docs/audits/IDENTIDAD_CLIENTES_A117_RESULTADO_A1.md` (este documento)
- Commit/push: no realizados
- Producción/AWS: solo creación de rol `turnobot_metrics_ro` NOLOGIN y grants por columna en base `turnobot` (autorizado por A1)

**A-11 permanece ABIERTO.** A1 completada; B y A2 pendientes de autorización del propietario.
