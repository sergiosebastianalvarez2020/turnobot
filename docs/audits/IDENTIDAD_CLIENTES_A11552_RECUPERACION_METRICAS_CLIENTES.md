# IDENTIDAD_CLIENTES_A11552 — Recuperación de métricas de clientes con agregación protegida

**Etapa:** A-11.55.2 (recuperación de funcionalidad de métricas de clientes)  
**Rama:** `feature/customer-identity-schema`  
**SHA:** `bc76f7bfe6f1418754d1acde5f21472d2936ac54`  
**Fecha:** 2026-12-13  
**Autor:** Kilo (agente técnico TurnoBot)  
**Arquitectura base:** Opción C aprobada (métricas globales admin + métricas privadas por comercio)

---

## 1. Resumen ejecutivo

En A-11.55.1 se eliminó el acceso directo del rol `turnobot_metrics_business_ro` a columnas PII (customer_name, phone) y BSUID (customer_id, external_customer_id), lo que hizo que la métrica de clientes (`_clients`) devolviera ceros (pérdida de funcionalidad).

Esta etapa recupera la funcionalidad mediante una **función PostgreSQL SECURITY DEFINER** (`calcular_metricas_clientes_negocio`) cuyo propietario dedicado tiene SELECT sobre `phone` y ejecuta el agregado internamente, devolviendo únicamente estadísticas numéricas (sin filas personales). El rol comercial sigue sin tener SELECT directo sobre ninguna columna PII ni BSUID.

---

## 2. Semántica original y recuperada

### Semántica original (antes de A-11.55.1)

El cálculo de clientes se basaba en agrupar turnos `completed` por número de teléfono normalizado:

| Métrica | Definición |
|---|---|
| `unique_completed` | Teléfonos distintos con ≥1 turno completed dentro del período |
| `new` | Teléfonos cuyo primer completed está dentro del período |
| `recurrent` | Teléfonos cuyo primer completed está antes del período (pero tienen ≥1 en el período) |
| `inactive_count` | Teléfonos con ≥2 completados en el historial y última fecha anterior a `today - 60 días` |
| `inactive_sample` | Hasta 20 teléfonos inactivos con sus datos (PII) |

### Semántica recuperada (A-11.55.2)

| Métrica | Definición (idéntica) | Implementación |
|---|---|---|
| `unique_completed` | Teléfonos distintos con ≥1 completed en el período | Función SECURITY DEFINER, agregado SQL |
| `new` | Primer completed dentro del período | Función SECURITY DEFINER |
| `recurrent` | Primer completed antes del período | Función SECURITY DEFINER |
| `inactive_count` | ≥2 completados, última fecha < today - 60d | Función SECURITY DEFINER |
| `inactive_sample` | **Eliminado** | Nunca se devuelven datos personales (protección D5) |

La semántica de conteo se preserva exactamente. Solo se elimina `inactive_sample` para no devolver teléfonos ni nombres individuales.

---

## 3. Función implementada

### Archivo: `scripts/func_metricas_clientes_negocio.sql`

### Rol propietario: `turnobot_metricas_clientes_agregados`

| Atributo | Valor |
|---|---|
| `LOGIN` | No (NOLOGIN) |
| `SUPERUSER` | No (NOSUPERUSER) |
| `CREATEDB` | No (NOCREATEDB) |
| `CREATEROLE` | No (NOCREATEROLE) |
| `INHERIT` | No (NOINHERIT) |
| `BYPASSRLS` | No (NOBYPASSRLS) |
| Privilegios | `USAGE` en `public`, `SELECT (business_id, phone, appointment_date, status)` en `appointments` |

El propietario no es usado por la aplicación directamente; solo existe para que la función ejecute con sus privilegios.

### Función: `calcular_metricas_clientes_negocio(integer, date, date, date)`

| Atributo | Valor |
|---|---|
| `LANGUAGE` | `plpgsql` |
| `SECURITY` | `DEFINER` |
| `search_path` | `public` (explícito) |
| Parámetros | `p_business_id`, `p_start_date`, `p_end_date`, `p_today` |
| Retorna | `unique_completed`, `new_clients`, `recurrent_clients`, `inactive_count` (todos `integer`) |
| `EXECUTE` | Revocado de `PUBLIC`, concedido solo a `turnobot_metrics_business_ro` |
| SQL dinámico | No |
| Datos personales devueltos | No (solo agregados numéricos) |

### Validación de parámetros

- `business_id` debe ser entero positivo
- `start_date`, `end_date`, `today` no pueden ser nulos
- `end_date` no puede ser anterior a `start_date`

---

## 4. Cambios de código

### `services/metrics.py`

- `_clients()`: en PostgreSQL, llama a `calcular_metricas_clientes_negocio()` mediante la conexión del pool comercial; en SQLite, usa la lógica Python original (sin control de privilegios a nivel de columna en SQLite).
- `_clients_via_function()`: nueva función que ejecuta la función SECURITY DEFINER y mapea el resultado al contrato JSON existente.
- `_completed_by_phone()`: restaurado para devolver filas por teléfono (solo usado en el path de SQLite).
- `_merge_phones()`: eliminado (código muerto, ya no se usa).
- Importación de `normalize_phone` restaurada (usada en el path de SQLite).
- Importación de `get_backend` añadida.

### `tests/test_metrics.py`

- `test_servicios_demanda_y_clientes`: aserciones restauradas a los valores originales (`unique_completed=4`, `new=3`, `recurrent=1`, `inactive_count=3`).

### `tests/test_metrics_business_pg.py`

- Fixture `pg_seed`: crea el rol propietario, la función SECURITY DEFINER, revoca EXECUTE de PUBLIC, concede EXECUTE al rol comercial.
- Nuevas pruebas:
  - `test_business_ro_can_ejecutar_funcion_clientes`: el rol comercial puede ejecutar la función y obtiene resultados correctos.
  - `test_funcion_clientes_no_devuelve_datos_personales`: la función no expone columnas personales en sus nombres de columna ni en los datos.
  - `test_public_no_puede_ejecutar_funcion_clientes`: un rol sin EXECUTE no puede ejecutar la función.

### `scripts/func_metricas_clientes_negocio.sql` (nuevo)

SQL idempotente de provisioning: crea el rol propietario, concede privilegios mínimos, crea la función SECURITY DEFINER, revoca EXECUTE de PUBLIC, concede EXECUTE al rol comercial.

---

## 5. Resultados de pruebas

| Suite | Resultado |
|---|---|
| `tests/test_metrics.py` (SQLite) | 27 passed |
| `tests/test_metrics_business_pg.py` (PostgreSQL 16 descartable) | 16 passed |
| `tests/test_host_header_tenant.py` | 12 passed |
| `tests/test_admin_session_isolation.py` | 6 passed |
| `tests/test_metrics_ro.py` | 16 passed |
| `tests/test_metrics_pool.py` | 18 passed |
| **Total** | **90 passed / 0 failed / 0 skipped** |
| `ruff check` | All checks passed |
| `ruff format --check` | All files formatted |
| `mypy services/metrics.py` | Success: no issues found |

### Verificaciones PostgreSQL reales (contenedor descartable, ya eliminado)

| Prueba | Resultado |
|---|---|
| Rol comercial no puede leer `customer_name` | Rechazado (InsufficientPrivilege) ✓ |
| Rol comercial no puede leer `phone` | Rechazado ✓ |
| Rol comercial no puede leer `customer_email` | Rechazado ✓ |
| Rol comercial no puede leer `customer_id` | Rechazado ✓ |
| Rol comercial no puede leer `external_customer_id` (BSUID) | Rechazado ✓ |
| Rol comercial no puede leer `management_token_hash` | Rechazado ✓ |
| Rol comercial no puede INSERT | Rechazado ✓ |
| Rol comercial no puede CREATE TABLE | Rechazado ✓ |
| Rol comercial no puede SET ROLE | Rechazado ✓ |
| Rol comercial puede ejecutar la función | OK, devuelve agregados correctos ✓ |
| La función no devuelve columnas personales | OK (solo 4 columnas numéricas) ✓ |
| PUBLIC no puede ejecutar la función | Rechazado ✓ |
| Función con datos de 3 comercios | OK ✓ |

---

## 6. Limitaciones y riesgos residuales

1. **Aislamiento de aplicación:** el rol `turnobot_metrics_business_ro` es compartido entre comercios. Si sus credenciales se usan directamente (sin pasar por Flask), se podrían solicitar agregados de cualquier comercio. El control de tenant continúa en Flask (sesión autenticada + slug de URL resuelto por servidor).

2. **`inactive_sample` eliminado:** ya no se devuelven muestras individuales de clientes inactivos (teléfonos, nombres). Esto protege contra exposición de PII pero reduce el detalle disponible en el panel.

3. **Despliegue pendiente:** el SQL de provisioning (`scripts/func_metricas_clientes_negocio.sql`) debe ser ejecutado por un DBA en la base objetivo. No se ejecutó en ninguna base real durante esta etapa.

4. **Circuito administrativo global:** aún no implementado (quedan `turnobot_metrics_admin_ro`, `TURNOBOT_METRICS_ADMIN_PG_URL`, vistas globales).

---

## 7. Estado de Git

| Ítem | Valor |
|---|---|
| Rama | `feature/customer-identity-schema` |
| SHA | `bc76f7bfe6f1418754d1acde5f21472d2936ac54` |
| Staged | 0 |
| Tracked modified por A-11.55.2 | `services/metrics.py` |
| Tracked modified preexistentes (preservados) | 10 intactos |
| Untracked nuevos por A-11.55.2 | `scripts/func_metricas_clientes_negocio.sql`, `tests/test_metrics_business_pg.py` (modificado), `tests/test_metrics.py` (modificado) |
| Untracked preexistentes (preservados) | 46 intactos |
| Commit/push/merge/deploy | Ninguno |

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
- El contenedor PostgreSQL descartable (`turnobot-a11552-test`) fue creado por esta intervención y eliminado.

**La protección PII está demostrada: el rol `turnobot_metrics_business_ro` no puede leer directamente ninguna columna personal, y las métricas de clientes se recuperan mediante una función SECURITY DEFINER que devuelve solo agregados.**

**A-11 permanece ABIERTO.** El circuito administrativo global y la configuración de privilegios en entorno real requieren autorización del propietario.
