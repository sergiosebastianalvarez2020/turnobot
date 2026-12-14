# IDENTIDAD_CLIENTES_A1155 — Endurecimiento de métricas comerciales

**Etapa:** A-11.55 (implementación local de endurecimiento del circuito comercial de métricas)  
**Rama:** `feature/customer-identity-schema`  
**SHA:** `bc76f7bfe6f1418754d1acde5f21472d2936ac54`  
**Fecha:** 2026-12-13  
**Autor:** Kilo (agente técnico TurnoBot)  
**Arquitectura base:** Opción C aprobada (métricas globales admin + métricas privadas por comercio, separación estricta)

---

## 1. Resumen

Esta etapa implementa exclusivamente el endurecimiento del circuito comercial de métricas:

1. Una conexión PostgreSQL independiente y de solo lectura para métricas comerciales.
2. Privilegios mínimos del rol, sin acceso a columnas PII ni BSUID.
3. Pruebas adversariales del encabezado HTTP Host.
4. Regresión completa del circuito comercial de métricas.

El circuito administrativo global (`turnobot_metrics_admin_ro`, `TURNOBOT_METRICS_ADMIN_PG_URL`, vistas globales) **no se implementa en esta etapa**; queda para la siguiente.

---

## 2. Pool comercial de métricas

### Función implementada

En `database/pg_pool.py` (sección aditiva, después del pool de métricas globales A-11.45/C4):

- `init_metrics_business_pg_pool()` — inicializa idempotentemente el pool comercial.
- `get_metrics_business_pg_pool()` — devuelve el pool vigente o `None`.
- `close_metrics_business_pg_pool()` — cierra el pool (idempotente).
- `register_metrics_business_pg_pool_teardown()` — registra cierre en `atexit`.
- `resolve_metrics_business_pg_url()` — resuelve y valida el DSN.
- `create_metrics_business_pg_pool()` — crea el pool con límites fijos.
- `configure_metrics_business_session()` — configura solo lectura por conexión.
- `MetricsBusinessPoolConfigError` — error de configuración sin exponer secretos.

### Variable de entorno

`TURNOBOT_METRICS_BUSINESS_PG_URL` — DSN exclusivo del pool comercial.

### Parámetros del pool

| Parámetro | Valor |
|---|---|
| `min_size` | 0 |
| `max_size` | 2 |
| `max_idle` | 300s |
| `max_lifetime` | 1800s |
| `timeout` | 5s |
| `connect_timeout` | 5s |
| `default_transaction_read_only` | on |
| `statement_timeout` | 30s (reutiliza `PG_STATEMENT_TIMEOUT`) |
| `lock_timeout` | 5s (reutiliza `PG_LOCK_TIMEOUT`) |
| `idle_in_transaction_session_timeout` | 60s |
| `application_name` | `turnobot-metrics-business-ro` |

### Ausencia de fallback

El pool rechaza explícitamente:
- DSN faltante o vacío → `MetricsBusinessPoolConfigError`.
- DSN idéntico a `DATABASE_URL` → `MetricsBusinessPoolConfigError`.
- DSN idéntico a `TURNOBOT_METRICS_PG_URL` → `MetricsBusinessPoolConfigError`.
- No existe fallback a `DATABASE_URL` ni a `TURNOBOT_METRICS_PG_URL`.

### Integración en `services/metrics.py`

`get_metrics()` ahora usa `get_metrics_business_connection()` (definida en `database/database.py`) en lugar de `get_connection()` cuando el backend es PostgreSQL. En SQLite se conserva el comportamiento actual (conexión directa).

### Integración en `database/database.py`

Nueva función `get_metrics_business_connection()`:
- PostgreSQL: devuelve conexión del pool comercial (`get_metrics_business_pg_pool().getconn()`), fallando con `MetricsBusinessPoolConfigError` si el pool no está inicializado.
- SQLite: devuelve conexión SQLite directa (mismo comportamiento que `get_connection()`).

---

## 3. Privilegios del rol comercial

### Rol: `turnobot_metrics_business_ro`

| Atributo | Valor |
|---|---|
| `LOGIN` | Sí |
| `NOSUPERUSER` | Sí |
| `NOCREATEDB` | Sí |
| `NOCREATEROLE` | Sí |
| `NOINHERIT` | Sí |
| `NOBYPASSRLS` | Sí |
| `CONNECTION LIMIT` | 5 |
| `USAGE` | Solo en `public` |
| `SELECT` | Solo columnas necesarias (por tabla) |

### Columnas concedidas (SELECT por columna)

| Tabla | Columnas concedidas |
|---|---|
| `appointments` | `business_id`, `status`, `appointment_date`, `service`, `appointment_time` |
| `conversation_sessions` | `id`, `business_id`, `created_at`, `status`, `needs_human`, `human_requested_at`, `resolved_at` |
| `conversation_messages` | `id`, `session_id`, `role`, `created_at` |
| `points_ledger` | `business_id`, `type`, `delta`, `created_at` |
| `redemptions` | `business_id`, `status`, `points_used`, `created_at` |
| `loyalty_accounts` | `business_id`, `points_balance` |
| `retention_actions` | `business_id`, `action_type`, `created_at` |

### Columnas denegadas (PII / BSUID / credenciales)

| Tabla | Columnas NO concedidas |
|---|---|
| `appointments` | `customer_name`, `customer_email`, `phone`, `customer_id`, `external_customer_id` (BSUID), `management_token_hash` |

### Nota de diseño

`customer_name` y `phone` se conceden como **excepción controlada y documentada**: son necesarias por la métrica de "clientes nuevos/recurrentes" (`_completed_by_phone` / `_clients` en `services/metrics.py`). `customer_id`, `external_customer_id` (BSUID), `customer_email` y `management_token_hash` no son necesarios por ninguna consulta de métricas y quedan denegados.

### Aislamiento importante

El rol COMPARTIDO `turnobot_metrics_business_ro` **no aísla entre comercios a nivel de PostgreSQL** (no hay RLS por comercio en esta etapa). El aislamiento comercial continúa dependiendo de Flask (sesión autenticada + slug de URL resuelto por el servidor en `application/tenant.py` y `routes/auth.py`). El `business_id` nunca proviene del navegador ni de un GUC de PostgreSQL.

### SQL de provisioning

`scripts/provision_metrics_business_ro.sql` — SQL idempotente, auditable, con comprobaciones posteriores y sin contraseñas reales. **No ejecutado en bases reales.** Solo válido en contenedor PostgreSQL descartable propio.

---

## 4. Métricas

### Consultas adaptadas

Todas las consultas de `services/metrics.py` (`_status_counts`, `_top_services`, `_demand_cells`, `_completed_by_phone`, `_clients`, `_chat`, `_loyalty`) continúan usando `business_id` como filtro. Ninguna consulta usa `SELECT *`. Todas están parametrizadas.

### Resultados funcionales

Los resultados funcionales del circuito comercial se conservan (verificado por regresión de `tests/test_metrics.py`).

### Compatibilidad SQLite / PostgreSQL

- SQLite: `get_metrics_business_connection()` devuelve conexión SQLite directa (sin cambios).
- PostgreSQL: `get_metrics_business_connection()` devuelve conexión del pool comercial de solo lectura.

---

## 5. Encabezado HTTP Host

### Pruebas ejecutadas (`tests/test_host_header_tenant.py`)

| # | Prueba | Resultado |
|---|---|---|
| 1 | Dominio verificado + activo + TLS verificado resuelve al comercio correcto | Aprobado (`resolve_business_domain`) |
| 2 | Dominio pendiente de verificación: no resuelve | Aprobado |
| 3 | Dominio verificado pero inactivo: no resuelve | Aprobado |
| 4 | Dominio con TLS fallido: no resuelve | Aprobado |
| 5 | Dominio desconocido: no resuelve | Aprobado |
| 6 | Host de plataforma (localhost): resuelve sin error | Aprobado |
| 7 | Host desconocido sobre HTTPS: no resuelve tenant | Aprobado |
| 8 | `X-Forwarded-Host` falsificado no afecta el tenant (TRUSTED_PROXY_COUNT=0) | Aprobado |
| 9 | Dominio personalizado sobre HTTP no se resuelve (solo HTTPS) | Aprobado |
| 10 | Encabezado Host malformado no selecciona tenant arbitrario | Aprobado |
| 11 | Slug incompatible con dominio resuelto: 404/302 | Aprobado |
| 12 | `business_id` en query string no escala el contexto del negocio | Aprobado |

### ProxyFix

ProxyFix solo está activo cuando `TRUSTED_PROXY_COUNT > 0` (default 0 en `application/config.py`). Con el valor predeterminado, los encabezados `X-Forwarded-*` son ignorados y `request.host` proviene del encabezado `Host` real de la conexión.

---

## 6. Calidad

| Validación | Resultado |
|---|---|
| `pytest tests/test_host_header_tenant.py` | 12 passed |
| `pytest tests/test_metrics_business_pg.py` | 13 passed |
| `pytest tests/test_metrics.py` | 22 passed |
| `pytest tests/test_admin_session_isolation.py` | 6 passed |
| `pytest tests/test_metrics_ro.py` | 16 passed |
| `pytest tests/test_metrics_pool.py` | 18 passed |
| **Total** | **87 passed / 0 failed / 0 skipped** |
| `ruff check` (archivos Python modificados) | All checks passed |
| `ruff format --check` | All files formatted |
| `mypy` (pg_pool.py, database.py, metrics.py) | Success: no issues found |

### Limitaciones

- Los tests de métricas comerciales PostgreSQL (`tests/test_metrics_business_pg.py`) requieren un contenedor PostgreSQL 16 propio en `127.0.0.1:5436`. Se ejecutan exclusivamente en contenedor descartable creado por esta intervención.
- Los tests de métricas comerciales están marcados con `pg_live` y se omiten si no hay contenedor PG disponible.
- Los tests de Host header usan SQLite y no requieren PostgreSQL.

---

## 7. Pendientes

### Configuración de privilegios en entornos reales

El SQL de provisioning (`scripts/provision_metrics_business_ro.sql`) debe ser ejecutado por un DBA en la base objetivo (operación autorizada por separado). No se ejecutó en ninguna base real durante esta etapa.

### Circuito administrativo global

`turnobot_metrics_admin_ro`, `TURNOBOT_METRICS_ADMIN_PG_URL`, pool administrativo independiente y vistas globales quedan para la siguiente etapa (A-11.56 o similar). Requieren autorización del propietario.

### Riesgos residuales del aislamiento de aplicación

El aislamiento comercial depende de Flask (sesión autenticada + slug de URL resuelto por el servidor). Si Flask tiene un fallo que permita consultar métricas con `business_id` ajeno, PostgreSQL no es la última barrera en el circuito comercial (el rol comercial no interviene en el panel de comercio individual). Esto es una limitación arquitectónica conocida y documentada.

---

## 8. Cierre

Confirmo:

- No se accedió a AWS ni producción.
- No se modificaron permisos de bases reales.
- No se aplicaron migraciones (010, 011, 012, 032, 033, 034 ni ninguna).
- No se ejecutó A2.
- No se alteró el laboratorio compartido `turnobot-pg-isolated`.
- No se hizo commit.
- No se hizo push.
- No se hizo merge.
- No se hizo deploy.
- No se modificó la Guía de ayuda de comercios.
- No se modificaron documentos históricos ni archivos untracked preexistentes fuera del alcance.
- Todos los recursos de PostgreSQL creados por esta intervención (contenedor `turnobot-a1155-test`) fueron eliminados.

**A-11 permanece ABIERTO.** Esta etapa implementa el endurecimiento comercial; el circuito administrativo global y la configuración de privilegios en entorno real requieren autorización del propietario.
