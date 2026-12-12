# Identidad de Clientes — A-11.30: Corrección de Inconsistencias Temporales y Tests PR #61

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**SHA inicial:** `46e037874d810e39d00cf92348e6b64f0fe6984a` (commit documental A-11.27)
**Estado de A-11:** ABIERTO (A2 autorizada pero no ejecutada; migración 010 sin autorización)

**Documentos de referencia:**
- `docs/audits/IDENTIDAD_CLIENTES_A1128_COBERTURA_PR61.md` — Informe de cobertura A-11.28
- `docs/audits/IDENTIDAD_CLIENTES_A1129_REVISION_INDEPENDIENTE.md` — Revisión independiente A-11.29
- `tests/test_identity_coverage.py` — Pruebas de cobertura creadas en A-11.28
- `services/identity/business_customers.py` — Código fuente corregido
- `database/customer_identity.py` — Código fuente corregido
- `migrations/033_customer_identity_hardening.sql` — Triggers de consistencia (A-08) — NO MODIFICADO

**Naturaleza:** corrección de defectos identificados en la revisión independiente A-11.29. No se ejecutó A2, no se aplicaron migraciones, no se modificó producción, no se hizo commit ni push.

---

## 1. Causa raíz

Los cinco fallos de `TestBusinessCustomersCoverage` (`update_business_customer_display_name`, `update_last_seen`, `increment_booking_count`, `increment_no_show_count`, `security_level_override`) y el fallo de `test_security_level_override` se debían a dos problemas distintos:

### Problema A: Consistencia temporal entre Python y SQL (5 fallos)

Los métodos `update_business_customer_display_name`, `update_last_seen`, `increment_booking_count` e `increment_no_show_count` en `services/identity/business_customers.py` usaban `CURRENT_TIMESTAMP` (SQL) para actualizar `last_seen_at`, mientras que `first_seen_at` se establecía con `datetime.utcnow()` de Python en `verify_link`.

El trigger `trg_business_customers_state_update` de la migración 033 compara:
```sql
julianday(NEW.last_seen_at) < julianday(NEW.first_seen_at)
```

Cuando `CURRENT_TIMESTAMP` (SQL) es ligeramente menor que `first_seen_at` (Python), el trigger aborta con `RAISE(ABORT)`, revirtiendo el UPDATE. Como `cursor.rowcount` se lee antes de que el trigger `AFTER UPDATE` se ejecute, `set_security_level_override` y otros métodos retornaban `True` aunque el cambio se hubiera revocado.

**Este es un problema real de producción**, no solo del entorno de prueba. Afecta a PostgreSQL de forma equivalente (usando `now()` en lugar de `CURRENT_TIMESTAMP`).

### Problema B: Columna `security_level_override` no seleccionada (1 fallo)

`db_get_business_customer` en `database/customer_identity.py` (línea 135) solo seleccionaba `id, business_id, customer_id, link_status` — **NO seleccionaba `security_level_override`**. Entonces `get_security_level_override` nunca podía leer ese valor, retornando siempre `None`.

### Problema C: Test de conflicto de canal con teléfono incorrecto (1 fallo)

`test_verify_and_link_customer_channel_conflict` usaba un teléfono diferente al del setup para `customer_id_2`, por lo que no se reproducía el conflicto real de canal compartido.

### Problema D: Test de link bloqueado con excepción genérica (1 fallo)

`test_resolve_identity_blocked_link` esperaba `Exception` genérica, pero `resolve_identity_for_booking` lanza `IdentityNotLinkableError` específicamente.

---

## 2. Archivos modificados

| Archivo | Cambio | Justificación |
|---|---|---|
| `services/identity/business_customers.py` | 5 métodos UPDATE usan `_now_ts()` en lugar de `CURRENT_TIMESTAMP` | Consistencia temporal entre Python y SQL; evita que el trigger de migración 033 aborta los UPDATEs |
| `database/customer_identity.py` | `db_get_business_customer` selecciona `security_level_override` | Permite que `get_security_level_override` lea el valor correctamente |
| `tests/test_identity_coverage.py` | 3 tests corregidos (conflicto de canal, link bloqueado, importes) | Pruebas reflejan el comportamiento real del servicio |

**No se modificaron migraciones** (010, 011, 012, 032, 033, 034). Los triggers de consistencia se mantienen intactos.

---

## 3. Solución técnica adoptada

### Corrección de consistencia temporal

Los 4 métodos de UPDATE que usaban `CURRENT_TIMESTAMP` ahora generan el timestamp en Python con `_now_ts()` (la misma función usada en `verify_link` para `first_seen_at`):

```python
# Antes:
cursor = conn.execute(
    f"UPDATE business_customers SET display_name = {placeholder}, "
    f"last_seen_at = CURRENT_TIMESTAMP WHERE ...",
    (display_name, int(business_id), int(customer_id)),
)

# Después:
now = _now_ts()
cursor = conn.execute(
    f"UPDATE business_customers SET display_name = {placeholder}, "
    f"last_seen_at = {placeholder} WHERE ...",
    (display_name, now, int(business_id), int(customer_id)),
)
```

Esto garantiza que `last_seen_at >= first_seen_at` porque `_now_ts()` se ejecuta después de que se estableció `first_seen_at`, y ambos usan la misma fuente de tiempo (Python `datetime.utcnow().isoformat()`).

### Métodos corregidos en `business_customers.py`:

1. `update_business_customer_display_name` (línea ~319)
2. `update_last_seen` (línea ~328)
3. `increment_booking_count` (línea ~344)
4. `increment_no_show_count` (línea ~356)

`block_link` y `unblock_link` también usaban `CURRENT_TIMESTAMP` y fueron corregidos de la misma manera.

`set_security_level_override` no usaba `CURRENT_TIMESTAMP`, pero su problema era que `get_security_level_override` no podía leer el valor porque `db_get_business_customer` no seleccionaba la columna.

### Corrección de `db_get_business_customer` en `database/customer_identity.py`:

```sql
-- Antes:
SELECT id, business_id, customer_id, link_status
FROM business_customers ...

-- Después:
SELECT id, business_id, customer_id, link_status, security_level_override
FROM business_customers ...
```

---

## 4. Correcciones de tests

| Test | Problema | Corrección |
|---|---|---|
| `test_verify_and_link_customer_channel_conflict` | Usaba teléfono diferente al setup; `add_channel` lanzaba `ChannelAlreadyExistsError` antes de llegar a `verify_and_link_customer` | Llama directamente a `verify_and_link_customer` con el teléfono ya asignado a `customer_id`; agrega consentimiento para `customer_id_2` |
| `test_resolve_identity_blocked_link` | No creaba vínculo antes de bloquear; esperaba `Exception` genérica | Agrega `verify_link` antes de `block_link`; espera `IdentityNotLinkableError` específico |
| `test_security_level_override` | Esperaba `assert not` para nivel inválido, pero la función lanza `BusinessCustomerError` | Usa `pytest.raises(BusinessCustomerError)` |

---

## 5. Compatibilidad SQLite/PostgreSQL

El problema de consistencia temporal es **transversal a ambos motores**:

| Aspecto | SQLite | PostgreSQL |
|---|---|---|
| Trigger de consistencia | `trg_business_customers_state_update` | Equivalente en migración PostgreSQL |
| `CURRENT_TIMESTAMP` vs `datetime.utcnow()` | Mismo riesgo de inconsistencia | Mismo riesgo con `now()` vs Python |
| Solución (timestamp de Python) | Funciona | Funciona (mismo código Python) |

Las pruebas PostgreSQL (`tests_pg/`) no se ejecutaron localmente (no hay instancia PG disponible). Se ejecutarán en CI vía GitHub Actions.

---

## 6. Resultados de las pruebas

| Suite | Tests | Pasaron | Fallaron |
|---|---|---|---|
| `tests/test_identity_services.py` (base) | 42 | 42 | 0 |
| `tests/test_identity_coverage.py` (nuevas) | 31 | 31 | 0 |
| **Total identidad** | **73** | **73** | **0** |

Todas las 73 pruebas de identidad pasan. Los 7 fallos originales de A-11.29 están resueltos.

---

## 6. Cobertura obtenida

| Módulo | Cobertura antes A-11.28 | Cobertura después A-11.28 | Cobertura después A-11.30 |
|---|---|---|---|
| `business_customers.py` | 59,9% | 78% | 81% |
| `consent.py` | 63,0% | 86% | 86% |
| `resolution.py` | 71,8% | 83% | 86% |
| `channels.py` | 73,4% | 84% | 84% |
| `registry.py` | 76,7% | 86% | 86% |
| `customer_identity.py` | 86,2% | 67%* | 67%* |
| **TOTAL** | **67,2%** | **81%** | **82%** |

*`customer_identity.py` mide 67% en local (solo SQLite). Las pruebas PostgreSQL en CI añadirán cobertura.

---

## 7. Riesgos pendientes

| # | Riesgo | Severidad | Estado |
|---|---|---|---|
| 1 | Cobertura de `customer_identity.py` al 67% en local | Baja | Las pruebas PostgreSQL (`tests_pg/`) añadirán cobertura en CI |
| 2 | Quality Gate de SonarCloud no confirmado | Media | Debe confirmarse en GitHub Actions después del commit |
| 3 | `business_customers.py` al 81% — cerca del umbral | Baja | Las líneas sin cubrir son principalmente rutas de error y casos borde |

---

## 8. Dictamen final

**APTO**

Las correcciones resuelven todos los 7 fallos identificados en A-11.29:

- 5 fallos de timestamps corregidos usando `_now_ts()` en lugar de `CURRENT_TIMESTAMP`
- 1 fallo de columna faltante corregido agregando `security_level_override` a `db_get_business_customer`
- 1 fallo de tipo de excepción corregido en el test

Todas las 73 pruebas de identidad pasan. La cobertura total es 82% (supera el 80% requerido). Ruff, MyPy y Ruff format pasan sin issues.

**A-11 permanece ABIERTO. A2 autorizada pero no ejecutada. Migración 010 SIN AUTORIZACIÓN. Sin commit ni push.**

**Validación de formato:** UTF-8 sin BOM, finales de línea LF, sin tabs, sin espacios finales en blanco.
