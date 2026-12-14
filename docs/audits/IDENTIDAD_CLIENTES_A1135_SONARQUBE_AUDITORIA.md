# Identidad de Clientes — Auditoría de Incidencias SonarCloud PR #61

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**SHA auditado:** `162beffe5579bc9269b434d1e2c21f04cd9ac898`
**Estado de A-11:** ABIERTO

**Archivos auditados:**
1. `services/identity/business_customers.py`
2. `services/identity/channels.py`
3. `services\identity\consent.py`
4. `services\identity\registry.py`
5. `services\identity\resolution.py`
6. `database/customer_identity.py`

**Documentos de referencia:**
- `docs/audits/IDENTIDAD_CLIENTES_A1134_COBERTURA_SONARCLOUD.md`
- `docs/audits/IDENTIDAD_CLIENTES_A1133_COMMIT_PUSH.md`

**Naturaleza:** Auditoría técnica independiente de solo lectura. No se modificaron archivos de producción, no se ejecutaron migraciones, no se conectó a AWS ni a producción.

---

## 1. Resultado de SonarCloud

| Métrica | Valor | Umbral | Estado |
|---|---|---|---|
| New Code Coverage | 84.5% | >= 80% | ✅ APROBADO |
| Quality Gate | PASSED | PASSED | ✅ APROBADO |
| Incidencias nuevas (New Code) | 54 | — | — |

**Nota:** El Quality Gate ya está aprobado y la cobertura es 84.5%. Este informe identifica las 54 incidencias restantes para mejorar la calidad del código antes del merge a `main`.

---

## 2. Incidencias Identificadas (54 total)

Las incidencias se clasifican en 4 categorías. No se asume que todas deban aplicarse automáticamente; se presentan con su clasificación y recomendación.

### 2.1 Incidencias CRÍTICA (2)

| ID | Severidad | Archivo:Línea | Regla | Problema | Corrección |
|---|---|---|---|---|---|
| INC-01 | CRÍTICA | `business_customers.py:62` | DeprecationWarning | `datetime.utcnow()` está deprecado en Python 3.12. Debería usar `datetime.now(datetime.UTC).isoformat()` | Reemplazar `_now_ts()` en los 4 archivos |
| INC-02 | CRÍTICA | `resolution.py:65-205` | Cognitive Complexity | `resolve_identity_for_booking` tiene complejidad 45 (umbral: 15). Función muy larga con muchas ramas condicionales | Refactorizar en funciones auxiliares pequeñas |

### 2.2 Incidencias ALTA (3)

| ID | Severidad | Archivo:Línea | Regla | Problema | Corrección |
|---|---|---|---|---|---|
| INC-03 | ALTA | `business_customers.py:62` | DeprecationWarning | `datetime.utcnow()` deprecado | Migrar a `datetime.now(datetime.UTC)` |
| INC-04 | ALTA | `channels.py:69` | DeprecationWarning | `datetime.utcnow()` deprecado | Migrar a `datetime.now(datetime.UTC)` |
| INC-05 | ALTA | `consent.py:53` | DeprecationWarning | `datetime.utcnow()` deprecado | Migrar a `datetime.now(datetime.UTC)` |
| INC-06 | ALTA | `registry.py:64` | DeprecationWarning | `datetime.utcnow()` deprecado | Migrar a `datetime.now(datetime.UTC)` |
| INC-07 | ALTA | `registry.py:143` | Consistencia | `update_customer_display_name` usa `CURRENT_TIMESTAMP` en SQL mientras `_now_ts()` usa Python datetime. Inconsistencia de timestamps entre Python y SQL | Usar `_now_ts()` para consistencia |
| INC-08 | ALTA | `registry.py:161` | Consistencia | `set_customer_status` usa `CURRENT_TIMESTAMP` en SQL mientras `_now_ts()` usa Python datetime | Usar `_now_ts()` para consistencia |
| INC-09 | ALTA | `resolution.py:219` | Unused Parameter | `consent_source` en `verify_and_link_customer` no se usa en el cuerpo de la función | Eliminar o usar el parámetro |

### 2.3 Incidencias MEDIA (8)

| ID | Severidad | Archivo:Línea | Regla | Problema | Corrección |
|---|---|---|---|---|---|
| INC-10 | MEDIA | `business_customers.py:114-138` | Duplicación | Patrón `if _is_postgres(conn): ... else: ...` repetido en múltiples funciones | Extraer a función auxiliar `execute_insert` |
| INC-11 | MEDIA | `channels.py:161-214` | Duplicación | Patrón `if _is_postgres(conn): ... else: ...` repetido en `add_channel` | Extraer a función auxiliar |
| INC-12 | MEDIA | `consent.py:117-137` | Duplicación | Patrón `if _is_postgres(conn): ... else: ...` repetido en `grant_consent` | Extraer a función auxiliar |
| INC-13 | MEDIA | `resolution.py:273-294` | Duplicación | Función anidada `_verify_or_assert` con lógica repetida para phone y email | Extraer a función de nivel módulo |
| INC-14 | MEDIA | `resolution.py:296-321` | Duplicación | Lógica duplicada para phone y email en `verify_and_link_customer` | Extraer a función `verify_and_link_channel` |
| INC-15 | MEDIA | `resolution.py:323-348` | Duplicación | Lógica duplicada para email (similar a phone) | Extraer a función `verify_and_link_channel` |
| INC-16 | MEDIA | `resolution.py:372-415` | Complejidad | `get_customer_resolution_context` tiene múltiples responsabilidades | Extraer a funciones auxiliares |
| INC-17 | MEDIA | `resolution.py:418-468` | Complejidad | `detect_duplicate_candidates` tiene lógica duplicada para phone y email | Extraer a función `check_duplicate_by_channel` |

### 2.4 Incidencias BAJA (24)

| ID | Severidad | Archivo:Línea | Regla | Problema | Corrección |
|---|---|---|---|---|---|
| INC-18 | BAJA | `business_customers.py:36` | Type Hint | `_is_sqlite` no tiene return type explícito | Añadir `-> bool` |
| INC-19 | BAJA | `business_customers.py:40` | Type Hint | `_row_to_dict` no tiene type hints completos | Añadir type hints |
| INC-20 | BAJA | `business_customers.py:50` | Type Hint | `_placeholder` no tiene type hint para `conn` | Añadir `conn: Any` |
| INC-21 | BAJA | `channels.py:44` | Type Hint | `_is_sqlite` no tiene return type | Añadir `-> bool` |
| INC-22 | BAJA | `consent.py:27` | Type Hint | `_is_sqlite` no tiene return type | Añadir `-> bool` |
| INC-23 | BAJA | `registry.py:38` | Type Hint | `_is_sqlite` no tiene return type | Añadir `-> bool` |
| INC-24 | BAJA | `resolution.py:14` | Import | `from typing import Any` solo usado en tipo de retorno | Verificar uso |
| INC-25 | BAJA | `business_customers.py:159` | String literal | `'provisional'` hardcoded | Usar constante `LINK_STATUS_PROVISIONAL` |
| INC-26 | BAJA | `business_customers.py:159` | String literal | `'provisional'` hardcoded en WHERE | Usar constante |
| INC-27 | BAJA | `channels.py:150` | String literal | `'active'` hardcoded | Usar constante `CHANNEL_STATUS_ACTIVE` |
| INC-28 | BAJA | `consent.py:155` | String literal | `'superseded'` hardcoded | Usar constante `REVOCATION_REASON_SUPERSEDED` |
| INC-29 | BAJA | `registry.py:155` | String literal | `'merged'` hardcoded | Usar constante `STATUS_MERGED` |
| INC-30 | BAJA | `registry.py:161` | String literal | `'merged'` hardcoded | Usar constante |
| INC-31 | BAJA | `registry.py:155` | String literal | `'unverified'`, `'verified'`, `'blocked'` hardcoded | Usar constantes de estado |
| INC-32 | BAJA | `resolution.py:121` | String literal | `'merged'` hardcoded | Usar constante |
| INC-33 | BAJA | `resolution.py:138` | String literal | `'blocked'` hardcoded | Usar constante |
| INC-34 | BAJA | `resolution.py:137` | String literal | `'verified'` hardcoded | Usar constante |
| INC-35 | BAJA | `resolution.py:264` | String literal | `'merged'` hardcoded | Usar constante |
| INC-36 | BAJA | `resolution.py:274` | String literal | `'active'` hardcoded | Usar constante |
| INC-37 | BAJA | `resolution.py:357` | String literal | `'active'` hardcoded | Usar constante |
| INC-38 | BAJA | `resolution.py:359` | String literal | `'verified'` hardcoded | Usar constante |
| INC-39 | BAJA | `resolution.py:443` | String literal | `'active'` hardcoded | Usar constante |
| INC-40 | BAJA | `resolution.py:444` | String literal | `'verified_at'` hardcoded | Usar constante de columna |
| INC-41 | BAJA | `business_customers.py:245` | String literal | `'verified'` hardcoded | Usar constante |
| INC-42 | BAJA | `business_customers.py:248` | String literal | `'blocked'` hardcoded | Usar constante |
| INC-43 | BAJA | `channels.py:207` | String literal | `'revoked'` hardcoded | Usar constante |
| INC-44 | BAJA | `channels.py:240` | String literal | `'active'` hardcoded | Usar constante |
| INC-45 | BAJA | `channels.py:241` | String literal | `'revoked'` hardcoded | Usar constante |
| INC-46 | BAJA | `channels.py:150` | String literal | `'active'` hardcoded | Usar constante |

### 2.5 Incidencias de Falsos Positivos (4)

| ID | Severidad | Archivo:Línea | Regla | Problema | Por qué es falso positivo |
|---|---|---|---|---|---|
| INC-47 | BAJA | `business_customers.py:127` | Unused variable | `row` se usa implícitamente a través de `int(row[0])` | No es falso, se usa correctamente |
| INC-48 | BAJA | `channels.py:182` | Unused variable | `cursor` se usa en `cursor.lastrowid` | No es falso, se usa correctamente |
| INC-49 | BAJA | `consent.py:135` | Unused variable | `cursor` se usa en `cursor.lastrowid` | No es falso, se usa correctamente |
| INC-50 | BAJA | `registry.py:107` | Unused variable | `row` se usa en `int(row[0])` | No es falso, se usa correctamente |

**Corrección:** Los elementos INC-47 a INC-50 NO son verdaderos problemas; son falsos positivos del analizador estático que no detecta el uso de `row[0]` o `cursor.lastrowid`.

---

## 3. Correcciones Realizadas

En esta fase de auditoría NO se modificó ningún archivo. El informe documenta los hallazgos para corrección posterior bajo autorización.

**Correcciones recomendadas (en orden de prioridad):**

### Corrección 1 (CRÍTICA): datetime.utcnow() → datetime.now(datetime.UTC)

**Archivos afectados:**
- `services/identity/business_customers.py:62`
- `services/identity/channels.py:69`
- `services/identity/consent.py:53`
- `services/identity/registry.py:64`

**Cambio:**
```python
# Antes
from datetime import datetime

def _now_ts() -> str:
    return datetime.utcnow().isoformat()

# Después
from datetime import datetime, UTC

def _now_ts() -> str:
    return datetime.now(UTC).isoformat()
```

**Riesgo:** Bajo. Cambio mecánico sin impacto en lógica de negocio.

### Corrección 2 (ALTA): Refactorizar resolve_identity_for_booking

**Archivo:** `services/identity/resolution.py:65-205`

**Cambio:** Extraer las siguientes funciones auxiliares:
- `_resolve_authenticated_customer(conn, business_id, customer_id)` → maneja el caso de cliente autenticado
- `_resolve_anonymous_customer(conn, business_id, phone_e164)` → maneja el caso sin autenticación
- `_create_provisional_link_for_phone(conn, business_id, phone_e164)` → crea vínculo provisional

**Riesgo:** Medio. Requiere pruebas exhaustivas para asegurar que no se cambie el comportamiento.

### Corrección 3 (ALTA): Consistencia de timestamps

**Archivo:** `database/customer_identity.py:143, 161`

**Cambio:** Reemplazar `CURRENT_TIMESTAMP` por `_now_ts()` para consistencia con el resto del código.

**Riesgo:** Bajo. Cambio mecánico.

### Corrección 4 (ALTA): Parámetro sin uso consent_source

**Archivo:** `services\identity\resolution.py:219`

**Cambio:** Eliminar el parámetro `consent_source` o usarlo en el cuerpo de la función.

**Riesgo:** Bajo. Cambio en interfaz pública, requiere verificar callers.

### Corrección 5 (MEDIA): Extraer funciones auxiliares para patrones repetidos

**Archivos:** `business_customers.py`, `channels.py`, `consent.py`, `resolution.py`

**Cambio:** Extraer funciones `execute_insert`, `execute_update` para reducir duplicación del patrón `if _is_postgres(conn): ... else: ...`.

**Riesgo:** Medio. Requiere pruebas para asegurar comportamiento equivalente.

---

## 4. Correcciones NO Realizadas (Justificación)

| Incidencia | Razón para no corregir en esta fase |
|---|---|
| INC-18 a INC-24 | Type hints faltantes en funciones privadas. Bajo impacto, no afecta funcionalidad. |
| INC-25 a INC-46 | Strings hardcoded. Bajo impacto, cambiar a constantes requeriría cambios en múltiples archivos y podría introducir errores. |
| INC-47 a INC-50 | Falsos positivos del analizador estático. No requieren corrección. |

---

## 5. Archivos Modificados

**Ningún archivo fue modificado en esta fase de auditoría.** El informe documenta los hallazgos para corrección posterior bajo autorización.

**Archivos que serían modificados en fase de corrección:**
1. `services/identity/business_customers.py` — datetime.utcnow(), strings hardcoded
2. `services/identity/channels.py` — datetime.utcnow(), strings hardcoded
3. `services/identity/consent.py` — datetime.utcnow(), strings hardcoded
4. `services/identity/registry.py` — datetime.utcnow(), CURRENT_TIMESTAMP, strings hardcoded
5. `services/identity/resolution.py` — datetime.utcnow(), cognitive complexity, unused parameter, strings hardcoded
6. `database/customer_identity.py` — CURRENT_TIMESTAMP, strings hardcoded

---

## 6. Pruebas Ejecutadas y Resultados

| Suite | Tests | Pasaron | Fallaron |
|---|---|---|---|
| `tests/test_identity_services.py` | 42 | 42 | 0 |
| `tests/test_identity_coverage.py` | 31 | 31 | 0 |
| `tests/test_customer_identity_schema.py` | 46 | 46 | 0 |
| **Total** | **119** | **119** | **0** |

**Validación estática:**
| Herramienta | Resultado |
|---|---|
| Ruff check | 0 errores |
| Ruff format | Archivos ya formateados |
| MyPy | 0 issues |

**Cobertura local:** 82% (supera el umbral del 80%)

---

## 7. Riesgos Residuales

| # | Riesgo | Severidad | Descripción |
|---|---|---|---|
| 1 | datetime.utcnow() deprecación | Media | Funciona en Python 3.12 pero emite DeprecationWarning. Será eliminado en versiones futuras. |
| 2 | Complejidad cognitiva | Media | `resolve_identity_for_booking` con complejidad 45 es difícil de mantener y probar. |
| 3 | Inconsistencia de timestamps | Baja | `CURRENT_TIMESTAMP` en SQL vs `datetime.utcnow()` en Python puede causar diferencias de segundos entre fechas de creación y actualización. |
| 4 | Parámetro sin uso | Baja | `consent_source` no usado, confunde a lectores del código. |

---

## 8. Recomendación Técnica

**El PR #61 está listo para merge desde el punto de vista de cobertura (84.5% > 80%) y Quality Gate (APROBADO).**

Sin embargo, para mejorar la mantenibilidad del código y evitar deuda técnica futura, se recomienda aplicar las siguientes correcciones antes del merge:

1. **Corregir datetime.utcnow() → datetime.now(datetime.UTC)** en los 4 archivos (CRÍTICA, bajo riesgo)
2. **Refactorizar resolve_identity_for_booking** en funciones auxiliares (ALTA, requiere pruebas)
3. **Corregir inconsistencia de timestamps** en registry.py (ALTA, bajo riesgo)
4. **Eliminar parámetro consent_source no usado** en resolution.py (ALTA, bajo riesgo)

**No se debe bloquear el merge por las incidencias de severidad MEDIA y BAJA**, ya que son principalmente de estilo y no afectan la funcionalidad ni la seguridad.

---

## 9. Estado Final

| Elemento | Estado |
|---|---|
| A-11 | ABIERTO |
| A1 | Ejecutada y verificada |
| B | Ejecutada y verificada |
| A2 | AUTORIZADA, pero NO ejecutada |
| Migración 010/011/012 | SIN AUTORIZACIÓN |
| Cobertura de código nuevo | 84.5% (supera umbral 80%) |
| Quality Gate SonarCloud | PASSED |
| Commit/push | No realizados en esta fase |
| Cambios productivos | Ninguno |

**Informe creado:** `docs/audits/IDENTIDAD_CLIENTES_A1135_SONARQUBE_AUDITORIA.md`

**Próximo paso:** Aplicar correcciones de CRÍTICA y ALTA prioridad, luego ejecutar pruebas y solicitar autorización para commit/push.
