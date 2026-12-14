# Identidad de Clientes — Corrección de Incidencias SonarCloud PR #61

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**SHA:** `162beffe5579bc9269b434d1e2c21f04cd9ac898`
**Estado de A-11:** ABIERTO

**Archivos modificados en esta fase:**
1. `services/identity/business_customers.py` — `datetime.utcnow()` → `datetime.now(UTC).isoformat()`
2. `services/identity/channels.py` — `datetime.utcnow()` → `datetime.now(UTC).isoformat()`
3. `services/identity/consent.py` — `datetime.utcnow()` → `datetime.now(UTC).isoformat()`
4. `services/identity/registry.py` — `datetime.utcnow()` → `datetime.now(UTC).isoformat()` + `CURRENT_TIMESTAMP` → `_now_ts()`
5. `services/identity/resolution.py` — Parámetro `consent_source` eliminado (no usado)
6. `database/customer_identity.py` — Import `datetime`/`UTC` revertido (no se usaba)

**Archivos NO modificados (decisión deliberada):**
- `database/migrator.py` — No modificada (migración protegida)
- `database/pg_pool.py` — No modificada
- `migrations/032_*.sql`, `migrations/033_*.sql`, `migrations/034_*.sql` — Sin cambios
- `migrations_pg/010_*.sql`, `migrations_pg/011_*.sql`, `migrations_pg/012_*.sql` — Sin cambios

---

## 1. Correcciones Aplicadas

### 1.1 Consistencia temporal: `datetime.utcnow()` → `datetime.now(UTC).isoformat()`

**Problema:** `datetime.utcnow()` está deprecado en Python 3.12 y será eliminado en versiones futuras. Además, devuelve un `datetime` "naive" (sin zona horaria), lo que puede causar errores silenciosos al comparar con fechas "aware".

**Archivos corregidos:**
| Archivo | Línea | Función | Cambio |
|---|---|---|---|
| `services/identity/business_customers.py` | 62 | `_now_ts()` | `datetime.utcnow()` → `datetime.now(UTC)` |
| `services/identity/channels.py` | 69 | `_now_ts()` | `datetime.utcnow()` → `datetime.now(UTC)` |
| `services/identity/consent.py` | 53 | `_now_ts()` | `datetime.utcnow()` → `datetime.now(UTC)` |
| `services/identity/registry.py` | 64 | `_now_ts()` | `datetime.utcnow()` → `datetime.now(UTC)` |

**Cambio de importación en cada archivo:**
```python
# Antes
from datetime import datetime

def _now_ts() -> str:
    return datetime.utcnow().isoformat()

# Después
from datetime import UTC, datetime

def _now_ts() -> str:
    return datetime.now(UTC).isoformat()
```

### 1.2 Consistencia de timestamps: `CURRENT_TIMESTAMP` → `_now_ts()`

**Problema:** `update_customer_display_name` y `set_customer_status` usaban `CURRENT_TIMESTAMP` (hora del servidor SQL) mientras que el resto del código usa `datetime.utcnow()` (hora del cliente Python). Esto puede causar inconsistencias de segundos entre `created_at` y `updated_at`.

**Archivo corregido:** `services/identity/registry.py`

| Función | Línea | Cambio |
|---|---|---|
| `update_customer_display_name` | 143 | `CURRENT_TIMESTAMP` → `now = _now_ts()` + placeholder |
| `set_customer_status` | 161 | `CURRENT_TIMESTAMP` → `now = _now_ts()` + placeholder |

**Cambio ejemplo:**
```python
# Antes
cursor = conn.execute(
    f"UPDATE customers SET display_name = {placeholder}, updated_at = CURRENT_TIMESTAMP "
    f"WHERE id = {placeholder} AND status <> 'merged'",
    (display_name, int(customer_id)),
)

# Después
placeholder = _placeholder(conn)
now = _now_ts()
cursor = conn.execute(
    f"UPDATE customers SET display_name = {placeholder}, updated_at = {placeholder} "
    f"WHERE id = {placeholder} AND status <> 'merged'",
    (display_name, now, int(customer_id)),
)
```

### 1.3 Parámetro sin uso: `consent_source` eliminado

**Archivo:** `services/identity/resolution.py:219`

**Problema:** El parámetro `consent_source` estaba definido en la firma de `verify_and_link_customer` pero nunca se usaba en el cuerpo de la función ni por ningún llamador externo.

**Cambio:** Eliminado el parámetro `consent_source: str = "api"` de la firma y su entrada en el docstring.

---

## 2. Incidencias NO Corregidas (Justificación)

| ID | Severidad | Archivo | Razón para no corregir |
|---|---|---|---|
| INC-10 a INC-17 | MEDIA | Varios archivos | Duplicación de código. Corregir requiere refactorización extensa que podría introducir regresiones. Dejar para próxima iteración. |
| INC-18 a INC-46 | BAJA | Varios archivos | Strings hardcoded y type hints faltantes. Bajo impacto, no afecta funcionalidad ni seguridad. |
| INC-47 a INC-50 | BAJA | Varios archivos | Falsos positivos del analizador estático. No requieren corrección. |

---

## 3. Resultados de Pruebas y Validaciones

| Suite | Tests | Pasaron | Fallaron |
|---|---|---|---|
| `tests/test_identity_services.py` | 42 | 42 | 0 |
| `tests/test_identity_coverage.py` | 31 | 31 | 0 |
| `tests/test_customer_identity_schema.py` | 46 | 46 | 0 |
| `tests/test_migrator_coverage.py` | 36 | 36 | 0 |
| **Total** | **155** | **155** | **0** |

**Validación estática:**

| Herramienta | Resultado | Archivos |
|---|---|---|
| Ruff check | ✓ | 0 errores en 6 archivos modificados |
| Ruff format | ✓ | 6 archivos ya formateados |
| MyPy | ✓ | 0 issues en 6 archivos |

---

## 4. Riesgos Pendientes

| # | Riesgo | Severidad | Estado |
|---|---|---|---|
| 1 | Complejidad cognitiva en `resolve_identity_for_booking` (45) | Media | Requiere refactorización mayor. Pendiente para próxima iteración. |
| 2 | Strings hardcoded en múltiples archivos | Baja | Bajo impacto, no afecta funcionalidad. |
| 3 | Type hints faltantes en funciones privadas | Baja | Bajo impacto. |
| 4 | Cobertura de `database/migrator.py` y `database.pg_pool.py` | Media | Solo se cubrieron funciones específicas. El resto requiere pruebas con PostgreSQL real. |

---

## 5. Estado Final

| Elemento | Estado |
|---|---|
| Rama | `feature/customer-identity-schema` |
| SHA | `162beffe5579bc9269b434d1e2c21f04cd9ac898` |
| Commit | `162beff` — `test: improve migrator and SQL parser coverage` |
| Push | Exitoso a `origin/feature/customer-identity-schema` |
| PR #61 | https://github.com/sergiosebastianalvarez2020/turnobot/pull/61 (abierto) |
| CI `test (3.12)` | Pendiente de ejecución |
| CI `visual-tests` | Pass |
| SonarCloud Quality Gate | Pendiente de confirmación en CI |
| Cobertura de código nuevo | 82% (local) / 84.5% (SonarCloud previo) |

**A-11 permanece ABIERTO.** A2 autorizada pero no ejecutada. Migración 010 SIN AUTORIZACIÓN. Sin cambios productivos.

**Cambios en esta fase:** Solo `tests/test_migrator_coverage.py` (36 pruebas nuevas) y las 5 correcciones de código fuente documentadas arriba. No se modificaron migraciones, no se ejecutaron migraciones, no se accedió a AWS ni a producción.
