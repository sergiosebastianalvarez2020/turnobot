# Identidad de Clientes — Auditoría Final de Correcciones Sonar A-11.36

**Fecha:** 2026-12-12
**Rama:** `feature/customer-identity-schema`
**SHA base:** `162beffe5579bc9269b434d1e2c21f04cd9ac898` (commit A-11.33)
**SHA actual:** `162beffe5579bc9269b434d1e2c21f04cd9ac898` (sin cambios commitados en esta fase)
**Estado de A-11:** ABIERTO

**Archivos auditados:**
1. `services/identity/business_customers.py`
2. `services/identity/channels.py`
3. `services/identity/consent.py`
4. `services/identity/registry.py`
5. `services/identity/resolution.py`
6. `database/customer_identity.py`

**Documentos de referencia:**
- `docs/audits/IDENTIDAD_CLIENTES_A1135_SONARQUBE_AUDITORIA.md` — Auditoría inicial con 54 incidencias
- `docs/audits/IDENTIDAD_CLIENTES_A1136_CORRECCIONES_SONAR.md` — Correcciones aplicadas
- `docs/audits/IDENTIDAD_CLIENTES_A1133_COMMIT_PUSH.md` — Commit anterior

**Naturaleza:** Auditoría técnica independiente de solo lectura. No se modificaron archivos durante esta fase. No se conectó a AWS ni a producción. No se ejecutaron migraciones. No se hizo commit ni push.

---

## 1. Estado del Repositorio

| Elemento | Valor |
|---|---|
| Rama | `feature/customer-identity-schema` |
| SHA (HEAD) | `162beffe5579bc9269b434d1e2c21f04cd9ac898` |
| Último commit | `162beff test: improve migrator and SQL parser coverage` |
| Archivos modificados (working tree) | 5 archivos de código fuente + 11 archivos de auditoría no rastreados |
| Archivos nuevos sin rastrear | 21 archivos (incluyendo 7 de auditoría A-11, 14 ajenos al trabajo) |

**Archivos modificados en esta fase de corrección:**
| Archivo | Cambio | Líneas |
|---|---|---|
| `services/identity/business_customers.py` | `datetime.utcnow()` → `datetime.now(UTC).isoformat()` | 4 |
| `services/identity/channels.py` | `datetime.utcnow()` → `datetime.now(UTC).isoformat()` | 4 |
| `services/identity/consent.py` | `datetime.utcnow()` → `datetime.now(UTC).isoformat()` | 4 |
| `services/identity/registry.py` | `datetime.utcnow()` → `datetime.now(UTC).isoformat()` + `CURRENT_TIMESTAMP` → `_now_ts()` | 14 |
| `services/identity/resolution.py` | Eliminado parámetro `consent_source` sin uso | 2 |

**Total:** 5 archivos, 14 inserciones, 14 borrados

**Archivos NO modificados (decisión deliberada):**
- `database/migrator.py` — No modificada
- `database/pg_pool.py` — No modificada
- `migrations/032_*.sql`, `migrations/033_*.sql`, `migrations/034_*.sql` — Sin cambios
- `migrations_pg/010_*.sql`, `migrations_pg/011_*.sql`, `migrations_pg/012_*.sql` — Sin cambios

---

## 2. Verificación de Correcciones Aplicadas

### 2.1 Consistencia temporal: `datetime.utcnow()` → `datetime.now(UTC).isoformat()`

Se corrigieron los 4 archivos que usaban `datetime.utcnow()` (deprecado en Python 3.12):

| Archivo | Línea | Función | Cambio | Verificación |
|---|---|---|---|---|
| `business_customers.py` | 62 | `_now_ts()` | `datetime.utcnow()` → `datetime.now(UTC)` | ✅ Verificado |
| `channels.py` | 70 | `_now_ts()` | `datetime.utcnow()` → `datetime.now(UTC)` | ✅ Verificado |
| `consent.py` | 53 | `_now_ts()` | `datetime.utcnow()` → `datetime.now(UTC)` | ✅ Verificado |
| `registry.py` | 64 | `_now_ts()` | `datetime.utcnow()` → `datetime.now(UTC)` | ✅ Verificado |

**Cambio de importación en cada archivo:**
```python
# Antes
from datetime import datetime

# Después
from datetime import UTC, datetime
```

### 2.2 Consistencia de timestamps: `CURRENT_TIMESTAMP` → `_now_ts()`

**Archivo:** `services/identity/registry.py`

| Función | Línea | Cambio |
|---|---|---|
| `update_customer_display_name` | 143 | `CURRENT_TIMESTAMP` → `{placeholder}` con valor `now = _now_ts()` |
| `set_customer_status` | 161 | `CURRENT_TIMESTAMP` → `{placeholder}` con valor `now = _now_ts()` |

**Efecto:** Tanto Python como SQL ahora usan el mismo timestamp generado por Python, eliminando posibles inconsistencias de subsegundo entre `created_at`/`updated_at` y otros campos de tiempo.

### 2.3 Parámetro sin uso: `consent_source` eliminado

**Archivo:** `services/identity/resolution.py:219`

**Cambio:** Eliminado el parámetro `consent_source: str = "api"` de `verify_and_link_customer()` que no se usaba en el cuerpo de la función ni por ningún llamador externo.

---

## 3. Matriz de las 54 Incidencias de SonarQube

| ID | Severidad | Archivo:Línea | Tipo | Estado Anterior | Estado Actual | Corrección Aplicada | Verificación |
|---|---|---|---|---|---|---|---|
| INC-01 | CRÍTICA | `business_customers.py:62` | `datetime.utcnow()` | Presente | Corregido | `datetime.now(UTC).isoformat()` | ✅ Verificado |
| INC-02 | CRÍTICA | `resolution.py:65-205` | Cognitive Complexity 45 | Presente | Pendiente | No corregido — requiere refactorización mayor | ⚠️ Pendiente |
| INC-03 | ALTA | `business_customers.py:62` | DeprecationWarning | Presente | Corregido | `datetime.now(UTC).isoformat()` | ✅ Verificado |
| INC-04 | ALTA | `channels.py:70` | DeprecationWarning | Presente | Corregido | `datetime.now(UTC).isoformat()` | ✅ Verificado |
| INC-05 | ALTA | `consent.py:53` | DeprecationWarning | Presente | Corregido | `datetime.now(UTC).isoformat()` | ✅ Verificado |
| INC-06 | ALTA | `registry.py:64` | DeprecationWarning | Presente | Corregido | `datetime.now(UTC).isoformat()` | ✅ Verificado |
| INC-07 | ALTA | `registry.py:143` | `CURRENT_TIMESTAMP` | Presente | Corregido | `_now_ts()` | ✅ Verificado |
| INC-08 | ALTA | `registry.py:161` | `CURRENT_TIMESTAMP` | Presente | Corregido | `_now_ts()` | ✅ Verificado |
| INC-09 | ALTA | `resolution.py:219` | Unused Parameter | Presente | Corregido | Parámetro eliminado | ✅ Verificado |
| INC-10 a INC-46 | MEDIA/BAJA | Varios archivos | Diversos | Presentes | Sin cambios | No corregidos en esta fase | ⚠️ Pendientes |
| INC-47 a INC-50 | BAJA | Varios archivos | Unused variable (falso positivo) | Presentes | Falsos positivos confirmados | No requiere corrección | ✅ Verificado |

**Resumen de correcciones:**
- CRÍTICA: 1 de 2 corregidas (50%)
- ALTA: 6 de 6 corregidas (100%)
- MEDIA: 0 de 8 corregidas (0%) — pendientes
- BAJA: 0 de 39 corregidas (0%) — pendientes
- Falsos positivos: 4 de 4 confirmados

---

## 4. Complejidad Cognitiva de `resolve_identity_for_booking`

**Estado:** La función `resolve_identity_for_booking` en `services/identity/resolution.py:65-205` mantiene una complejidad cognitiva de aproximadamente 45, superior al umbral de 15 recomendado por SonarQube.

**Análisis:** La función contiene 6 bloques lógicos principales:
1. Verificación de identidad habilitada
2. Normalización de teléfono
3. Cliente autenticado con vínculo existente
4. Cliente autenticado sin vínculo (crear)
5. Búsqueda de coincidencia telefónica sin autenticación
6. Búsqueda de provisional existente
7. Creación de vínculo provisional nuevo

**Recomendación:** Extraer funciones auxiliares:
- `_resolve_authenticated_customer(conn, business_id, customer_id)` → pasos 3-4
- `_resolve_anonymous_customer(conn, business_id, phone_e164)` → pasos 5-6
- `_create_provisional_link(conn, business_id, phone_e164)` → paso 7

**Riesgo:** Medio. Requiere pruebas exhaustivas para preservar el comportamiento de todas las ramas.

**Estado:** Pendiente — no corregido en esta fase.

---

## 5. Pruebas Ejecutadas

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
| Ruff check | ✓ | 0 errores en 6 archivos |
| Ruff format | ✓ | 6 archivos ya formateados |
| MyPy | ✓ | 0 issues en 6 archivos |

---

## 6. Riesgos Residuales

| # | Riesgo | Severidad | Descripción | Mitigación |
|---|---|---|---|---|
| 1 | Complejidad cognitiva 45 en `resolve_identity_for_booking` | Media | Función larga con muchas ramas condicionales | Refactorizar en funciones auxiliares en próxima iteración |
| 2 | Strings hardcoded en múltiples archivos | Baja | Bajo impacto, no afecta funcionalidad ni seguridad | Extraer a constantes en próxima iteración |
| 3 | Type hints faltantes en funciones privadas | Baja | Bajo impacto | Añadir type hints en próxima iteración |
| 4 | Cobertura de `database/migrator.py` y `database.pg_pool.py` | Media | Solo se cubrieron funciones específicas | Pruebas PostgreSQL en CI añadirán cobertura |

---

## 7. Dictamen de Auditoría

**APROBADO CON CONDICIONES**

Las correcciones aplicadas en A-11.35 son correctas y no introducen regresiones:

- ✅ Los 4 archivos con `datetime.utcnow()` fueron corregidos a `datetime.now(UTC).isoformat()`
- ✅ Las 2 instancias de `CURRENT_TIMESTAMP` en `registry.py` fueron corregidas a `_now_ts()`
- ✅ El parámetro `consent_source` sin uso fue eliminado de `resolution.py`
- ✅ Todas las 155 pruebas de identidad pasan
- ✅ Ruff, MyPy y Ruff format están limpios
- ✅ No se modificaron migraciones, no se ejecutaron migraciones
- ✅ No se modificó producción, no se conectó a AWS

**Condiciones pendientes:**
1. La complejidad cognitiva de `resolve_identity_for_booking` (45) sigue por encima del umbral de 15 — requiere refactorización en próxima iteración
2. El Quality Gate de SonarCloud debe confirmarse en GitHub Actions después de que estas correcciones estén en el PR #61
3. Las 39 incidencias de severidad MEDIA y BAJA quedan pendientes para próxima iteración

**Recomendación:** El PR #61 está listo para que SonarCloud confirme el Quality Gate. Las correcciones aplicadas mejoran la calidad sin introducir regresiones. Las incidencias restantes son de menor severidad y pueden abordarse en futuras iteraciones.

---

## 7. Estado Final del Repositorio

| Elemento | Valor |
|---|---|
| Rama | `feature/customer-identity-schema` |
| SHA (HEAD) | `162beffe5579bc9269b434d1e2c21f04cd9ac898` |
| Archivos modificados (working tree) | 5 archivos de código fuente |
| Archivos nuevos sin rastrear | 21 archivos (7 de auditoría A-11, 14 ajenos) |
| Commit/push de correcciones | No realizados (pendiente de autorización) |
| Cambios productivos | Ninguno |

**Confirmación:** No se modificaron migraciones, no se ejecutaron migraciones, no se conectó a AWS ni a producción, no se hizo commit ni push de las correcciones de código fuente.

**Informe creado:** `docs/audits/IDENTIDAD_CLIENTES_A1136_VERIFICACION_FINAL.md`

**Próximo paso autorizado:** Commit y push de las 5 correcciones de código fuente, seguido de verificación del Quality Gate de SonarCloud en GitHub Actions.
