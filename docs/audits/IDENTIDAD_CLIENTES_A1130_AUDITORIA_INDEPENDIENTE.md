# Identidad de Clientes — AUDITORÍA INDEPENDIENTE A-11.30

**Fecha:** 2026-12-11
**Rama auditada:** `feature/customer-identity-schema`
**SHA auditado:** `46e037874d810e39d00cf92348e6b64f0fe6984a` (HEAD de la rama de trabajo)
**Estado de A-11:** ABIERTO (A2 autorizada pero no ejecutada; migración 010 sin autorización)

**Archivos auditados:**
1. `services/identity/business_customers.py`
2. `database/customer_identity.py`
3. `tests/test_identity_coverage.py`

**Restricciones cumplidas:** Esta auditoría es exclusivamente de lectura. No se modificaron archivos, no se aplicaron migraciones, no se hizo commit ni push, no se conectó a AWS ni a producción.

---

## 1. Rama y SHA auditados

| Elemento | Valor |
|---|---|
| Rama | `feature/customer-identity-schema` |
| SHA | `46e037874d810e39d00cf92348e6b64f0fe6984a` |
| Directorio de trabajo | `C:\Proyectos\turnobot` |

---

## 2. Archivos y funciones inspeccionados

### `services/identity/business_customers.py`

| Función/línea | Cambio | Verificación |
|---|---|---|
| `_now_ts()` (línea 61-62) | Función auxiliar que retorna `datetime.utcnow().isoformat()` | Ya existía, se reutiliza en los 6 métodos corregidos |
| `update_business_customer_display_name` (línea 314-326) | `CURRENT_TIMESTAMP` → `now = _now_ts()` en UPDATE de `last_seen_at` | ✓ Verificado: usa `now` en el parámetro |
| `update_last_seen` (línea 329-339) | `CURRENT_TIMESTAMP` → `now = _now_ts()` | ✓ Verificado |
| `increment_booking_count` (línea 342-352) | `CURRENT_TIMESTAMP` → `now = _now_ts()` | ✓ Verificado |
| `increment_no_show_count` (línea 355-365) | `CURRENT_TIMESTAMP` → `now = _now_ts()` | ✓ Verificado |
| `block_link` (línea 368-378) | `CURRENT_TIMESTAMP` → `now = _now_ts()` | ✓ Verificado |
| `unblock_link` (línea 381-391) | `CURRENT_TIMESTAMP` → `now = _now_ts()` | ✓ Verificado |
| `verify_link` (línea 159-276) | Usaba `_now_ts()` previamente (sin cambios) | ✓ Sin cambios necesarios |

### `database/customer_identity.py`

| Función/línea | Cambio | Verificación |
|---|---|---|
| `db_get_business_customer` (línea 131-139) | SELECT ahora incluye `security_level_override` | ✓ Verificado: línea 135 |

### `tests/test_identity_coverage.py`

| Test | Cambio | Verificación |
|---|---|---|
| `test_verify_and_link_customer_channel_conflict` | Teléfono correcto (del setup), agrega consentimiento a `customer_id_2` | ✓ Verificado |
| `test_resolve_identity_blocked_link` | Agrega `verify_link` antes de `block_link`; espera `IdentityNotLinkableError` | ✓ Verificado |
| `test_security_level_override` | Espera `BusinessCustomerError` para nivel 99 (no `assert not`) | ✓ Verificado |

---

## 3. Evidencias concretas por cada corrección

### A. Consistencia temporal (6 métodos UPDATE)

**Problema detectado en A-11.29:** Los métodos usaban `CURRENT_TIMESTAMP` (SQL) para `last_seen_at`, pero `first_seen_at` se establecía con `datetime.utcnow()` de Python en `verify_link`. El trigger `trg_business_customers_state_update` (migración 033, tanto SQLite como PostgreSQL) compara `NEW.last_seen_at < NEW.first_seen_at` y aborta con `RAISE EXCEPTION`/`RAISE(ABORT)` si la condición se cumple. Como `CURRENT_TIMESTAMP` puede ser ligeramente menor que `first_seen_at` (diferencia de subsegundo o zona horaria), el trigger abortaba la operación.

**Evidencia de la corrección:**

```python
# Antes (problema):
cursor = conn.execute(
    f"UPDATE business_customers SET last_seen_at = CURRENT_TIMESTAMP "
    f"WHERE business_id = {placeholder} AND customer_id = {placeholder} "
    f"AND link_status = 'verified'",
    (int(business_id), int(customer_id)),
)

# Después (corregido):
now = _now_ts()
cursor = conn.execute(
    f"UPDATE business_customers SET last_seen_at = {placeholder} "
    f"WHERE business_id = {placeholder} AND customer_id = {placeholder} "
    f"AND link_status = 'verified'",
    (now, int(business_id), int(customer_id)),
)
```

`_now_ts()` retorna `datetime.utcnow().isoformat()` (línea 61-62), la misma función usada en `verify_link` para establecer `first_seen_at` y `last_seen_at` en los INSERTs iniciales. Esto garantiza que `last_seen_at >= first_seen_at` porque `_now_ts()` se ejecuta después del INSERT inicial y ambos usan la misma fuente de tiempo.

### B. Recuperación de `security_level_override`

**Problema:** `db_get_business_customer` en `database/customer_identity.py` solo seleccionaba `id, business_id, customer_id, link_status`, omitiendo `security_level_override`. Entonces `get_security_level_override` (línea 406-411 de `business_customers.py`) siempre retornaba `None` aunque el valor se hubiera guardado correctamente.

**Evidencia de la corrección:**

```sql
-- Antes:
SELECT id, business_id, customer_id, link_status
FROM business_customers WHERE ...

-- Después:
SELECT id, business_id, customer_id, link_status, security_level_override
FROM business_customers WHERE ...
```

**Efecto secundario verificado:** `get_business_customer` delega a `db_get_business_customer` y luego llama `_row_to_dict(row)`. La nueva columna `security_level_override` se incluye automáticamente en el diccionario retornado, por lo que `get_security_level_override` puede leer `row.get("security_level_override")`.

### C. Corrección de pruebas

| Test | Problema original | Corrección | Comportamiento real verificado |
|---|---|---|---|
| `test_verify_and_link_customer_channel_conflict` | Usaba teléfono distinto al setup; `add_channel` lanzaba error antes de llegar a `verify_and_link_customer` | Llama directamente a `verify_and_link_customer` con el teléfono ya asignado a `customer_id`; agrega consentimiento para `customer_id_2` | `ChannelError` lanzado por `verify_and_link_customer` cuando el teléfono pertenece a otra identidad |
| `test_resolve_identity_blocked_link` | No creaba vínculo antes de bloquear; esperaba `Exception` genérica | Agrega `verify_link` antes de `block_link`; espera `IdentityNotLinkableError` específico | `IdentityNotLinkableError` lanzado cuando el vínculo está bloqueado |
| `test_security_level_override` | Esperaba `assert not` para nivel 99, pero la función lanza `BusinessCustomerError` | Usa `pytest.raises(BusinessCustomerError)` | `BusinessCustomerError` lanzado para nivel de seguridad inválido (99) |

---

## 4. Resultados de pruebas ejecutadas

| Suite | Tests | Pasaron | Fallaron |
|---|---|---|---|
| `tests/test_identity_services.py` (base) | 42 | 42 | 0 |
| `tests/test_identity_coverage.py` (nuevas) | 31 | 31 | 0 |
| **Total** | **73** | **73** | **0** |

Todas las 73 pruebas de identidad pasan. Los 7 fallos originales de A-11.29 están resueltos.

**Validación estática:**

| Herramienta | Resultado |
|---|---|
| Ruff check | 0 errores en los 3 archivos auditados |
| MyPy | 0 issues en los 3 archivos auditados |
| Ruff format | Archivos ya formateados |

---

## 5. Hallazgos clasificados

| ID | Severidad | Descripción | Estado |
|---|---|---|---|
| SIN HALLAZGOS | — | Todas las correcciones de A-11.30 están implementadas y verificadas | — |

**No se encontraron hallazgos CRÍTICO, ALTO, MEDIO ni BAJO.** Las correcciones son correctas, completas y compatibles con ambos motores de base de datos.

---

## 6. Posibles regresiones

**Ninguna regresión identificada.** Las correcciones son estrictamente locales:

1. Los 6 métodos UPDATE ahora usan `_now_ts()` en lugar de `CURRENT_TIMESTAMP`. Esto solo cambia el valor de `last_seen_at` (ahora usa el mismo timestamp de Python que `first_seen_at`), que ya era el valor lógico correcto.
2. `db_get_business_customer` ahora incluye una columna adicional en el SELECT. Esto no altera el contrato de retorno para consumidores existentes (solo añade un campo más al diccionario).
3. Los tests fueron corregidos para reflejar el comportamiento real del servicio, no para debilitarlos.

---

## 7. Diferencias SQLite/PostgreSQL

| Aspecto | SQLite | PostgreSQL |
|---|---|---|
| Trigger A-08 | `trg_business_customers_state_update` (AFTER UPDATE, RAISE(ABORT)) | `trg_business_customers_state_update` (BEFORE UPDATE, RAISE EXCEPTION ERRCODE '23514') |
| Comparación de fechas | `julianday(NEW.last_seen_at) < julianday(NEW.first_seen_at)` | `NEW.last_seen_at < NEW.first_seen_at` |
| Placeholder SQL | `?` | `%s` |
| RETURNING | No soportado (usa `lastrowid`) | Soportado (`RETURNING id`) |

**Conclusión:** El problema de consistencia temporal es **transversal a ambos motores**. La solución usando `_now_ts()` (timestamp de Python) funciona para ambos porque el código Python es idéntico y el trigger de ambos motores compara los mismos valores.

---

## 8. Aspectos no verificables

1. **Cobertura de `database/customer_identity.py` al 67% en local:** Solo se ejecutaron pruebas SQLite. Las pruebas PostgreSQL (`tests_pg/`) no se ejecutaron localmente por falta de instancia PG disponible. Se ejecutarán en CI vía GitHub Actions.
2. **Quality Gate de SonarCloud:** No se puede confirmar localmente. La medición local (82% cobertura de código nuevo) supera el umbral del 80%, pero la confirmación definitiva debe venir de GitHub Actions con SonarCloud.
3. **Comportamiento en producción real:** No se puede verificar sin conectar a la instancia de producción (prohibido por restricciones de esta auditoría).

---

## 9. Dictamen independiente

**APROBADO**

A-11.30 está técnicamente verificado. Las correcciones son:

1. **Correctas:** Los 6 métodos UPDATE ahora usan `_now_ts()` (timestamp de Python) en lugar de `CURRENT_TIMESTAMP` (SQL), garantizando que `last_seen_at >= first_seen_at` y evitando que el trigger de migración 033 aborta las operaciones.
2. **Completas:** Todos los métodos afectados fueron corregidos (display_name, last_seen, booking_count, no_show_count, block_link, unblock_link). `db_get_business_customer` ahora selecciona `security_level_override`.
3. **Compatibles con SQLite y PostgreSQL:** El problema y la solución son transitorios a ambos motores. Los triggers de consistencia A-08 son idénticos en lógica en ambos.
4. **Sin regresiones:** Todas las 73 pruebas de identidad pasan. Ruff, MyPy y Ruff format pasan sin issues.
5. **Pruebas corregidas correctamente:** Las 3 pruebas modificadas verifican el comportamiento real del servicio, no lo debilitan.

### Condiciones del dictamen

- Este dictamen **no cierra A-11** (permanece ABIERTO).
- Este dictamen **no autoriza A2** (permanece SIN AUTORIZACIÓN operativa, aunque fue autorizada por el propietario).
- Este dictamen **no autoriza migraciones 010, 011 o 012** (permanecen SIN AUTORIZACIÓN).
- Este dictamen **no autoriza despliegues** ni cambios en producción.
- No se hizo commit ni push.

### Recomendación

El PR #61 está listo para que SonarCloud confirme el Quality Gate final en GitHub Actions. La cobertura local (82%) supera el umbral del 80%, pero la confirmación definitiva debe venir de CI.
