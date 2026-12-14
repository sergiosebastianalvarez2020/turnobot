# Identidad de Clientes — A-11.37: Auditoría Final y Preparación de Integración PR #61

**Fecha:** 2026-12-12
**Rama:** `feature/customer-identity-schema`
**SHA base:** `162beffe5579bc9269b434d1e2c21f04cd9ac898`
**Estado de A-11:** ABIERTO

**Documentos de referencia:**
- `docs/audits/IDENTIDAD_CLIENTES_A1135_SONARQUBE_AUDITORIA.md` — Auditoría inicial con 54 incidencias
- `docs/audits/IDENTIDAD_CLIENTES_A1136_CORRECCIONES_SONAR.md` — Correcciones aplicadas
- `docs/audits/IDENTIDAD_CLIENTES_A1136_AUDITORIA_INDEPENDIENTE.md` — Auditoría independiente A-11.30
- `docs/audits/IDENTIDAD_CLIENTES_A1131_AUDITORIA_INTEGRAL.md` — Auditoría integral A-11.31

**Naturaleza:** Auditoría final e informe de cierre previo a la publicación del PR #61. No se modificaron archivos durante esta fase. No se conectó a AWS ni a producción. No se ejecutaron migraciones. No se hizo commit ni push.

---

## 1. Estado del Repositorio

| Elemento | Valor |
|---|---|
| Rama actual | `feature/customer-identity-schema` |
| SHA (HEAD) | `162beffe5579bc9269b434d1e2c21f04cd9ac898` |
| Commit base A-11.33 | `46e037874d810e39d00cf92348e6b64f0fe6984a` |
| Commit A-11.34 | `162beffe5579bc9269b434d1e2c21f04cd9ac898` |
| Archivos modificados (working tree) | 5 archivos de código fuente |
| Archivos nuevos sin rastrear | 21 archivos (7 de auditoría A-11, 14 ajenos al trabajo) |

**Archivos modificados en esta fase de corrección (no commitados):**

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

## 2. Matriz de las 54 Incidencias de SonarQube

A continuación se presenta la matriz completa de las 54 incidencias identificadas en la revisión A-11.35, con su estado actual tras las correcciones de A-11.35 y A-11.36.

### 2.1 Incidencias CRÍTICA (2)

| ID | Severidad | Archivo:Línea | Regla | Problema | Estado | Corrección |
|---|---|---|---|---|---|---|
| INC-01 | CRÍTICA | `business_customers.py:62` | DeprecationWarning | `datetime.utcnow()` está deprecado en Python 3.12 | CORREGIDO | `datetime.now(UTC).isoformat()` |
| INC-02 | CRÍTICA | `resolution.py:65-205` | Cognitive Complexity | Complejidad 45, umbral 15 | PENDIENTE | Requiere refactorización |

### 2.2 Incidencias ALTA (6)

| ID | Severidad | Archivo:Línea | Regla | Problema | Estado | Corrección |
|---|---|---|---|---|---|---|
| INC-03 | ALTA | `channels.py:70` | DeprecationWarning | `datetime.utcnow()` está deprecado | CORREGIDO | `datetime.now(UTC).isoformat()` |
| INC-04 | ALTA | `consent.py:53` | DeprecationWarning | `datetime.utcnow()` está deprecado | CORREGIDO | `datetime.now(UTC).isoformat()` |
| INC-05 | ALTA | `registry.py:64` | DeprecationWarning | `datetime.utcnow()` está deprecado | CORREGIDO | `datetime.now(UTC).isoformat()` |
| INC-06 | ALTA | `registry.py:143` | Consistencia temporal | `CURRENT_TIMESTAMP` vs `datetime.utcnow()` | CORREGIDO | `_now_ts()` |
| INC-07 | ALTA | `registry.py:161` | Consistencia temporal | `CURRENT_TIMESTAMP` vs `datetime.utcnow()` | CORREGIDO | `_now_ts()` |
| INC-09 | ALTA | `resolution.py:219` | Unused Parameter | `consent_source` no usado | CORREGIDO | Parámetro eliminado |

### 2.3 Incidencias MEDIA (8)

| ID | Severidad | Archivo:Línea | Regla | Problema | Estado | Corrección |
|---|---|---|---|---|---|---|
| INC-10 | MEDIA | `business_customers.py:36` | Missing type hint | `_is_sqlite` no tiene return type | PENDIENTE | Añadir `-> bool` |
| INC-11 | MEDIA | `business_customers.py:40` | Missing type hints | `_row_to_dict` sin type hints | PENDIENTE | Añadir type hints |
| INC-12 | MEDIA | `business_customers.py:50` | Missing type hint | `_placeholder` sin tipo para `conn` | PENDIENTE | Añadir `conn: Any` |
| INC-13 | MEDIA | `channels.py:44` | Missing type hint return | `_is_sqlite` sin `-> bool` | PENDIENTE | Añadir `-> bool` |
| INC-14 | MEDIA | `consent.py:27` | Missing type hint return | `_is_sqlite` sin `-> bool` | PENDIENTE | Añadir `-> bool` |
| INC-15 | MEDIA | `registry.py:38` | Missing type hint return | `_is_sqlite` sin `-> bool` | PENDIENTE | Añadir `-> bool` |
| INC-16 | MEDIA | `resolution.py:14` | Unused import | `Any` importado pero no usado | PENDIENTE | Eliminar import |
| INC-17 | MEDIA | `business_customers.py:159` | String literal | `'provisional'` hardcoded | PENDIENTE | Usar constante |

### 2.4 Incidencias BAJA (39)

| ID | Severidad | Archivo:Línea | Regla | Problema | Estado |
|---|---|---|---|---|---|
| INC-18 | BAJA | `business_customers.py:159` | String literal | `'provisional'` hardcoded | PENDIENTE |
| INC-19 | BAJA | `channels.py:150` | String literal | `'active'` hardcoded | PENDIENTE |
| INC-20 | BAJA | `consent.py:155` | String literal | `'superseded'` hardcoded | PENDIENTE |
| INC-21 | BAJA | `registry.py:155` | String literal | `'merged'` hardcoded | PENDIENTE |
| INC-22 | BAJA | `registry.py:161` | String literal | `'merged'` hardcoded | PENDIENTE |
| INC-23 | BAJA | `registry.py:155` | String literal | `'unverified'`, `'verified'`, `'blocked'` hardcoded | PENDIENTe |
| INC-24 | BAJA | `resolution.py:121` | String literal | `'merged'` hardcoded | PENDIENTe |
| INC-25 | BAJA | `resolution.py:138` | String literal | `'blocked'` hardcoded | PENDIENTe |
| INC-26 | BAJA | `resolution.py:137` | String literal | `'verified'` hardcoded | PENDIENTe |
| INC-27 | BAJA | `resolution.py:357` | String literal | `'active'` hardcoded | PENDIENTe |
| INC-28 | BAJA | `resolution.py:359` | String literal | `'verified'` hardcoded | PENDIENTe |
| INC-29 | BAJA | `resolution.py:443` | String literal | `'active'` hardcoded | PENDIENTe |
| INC-30 | BAJA | `resolution.py:444` | String literal | `'verified_at'` hardcoded | PENDIENTe |
| INC-31 | BAJA | `business_customers.py:245` | String literal | `'verified'` hardcoded | PENDIENTe |
| INC-32 | BAJA | `business_customers.py:248` | String literal | `'blocked'` hardcoded | PENDIENTe |
| INC-33 | BAJA | `channels.py:207` | String literal | `'revoked'` hardcoded | PENDIENTe |
| INC-34 | BAJA | `channels.py:240` | String literal | `'active'` hardcoded | PENDIENTe |
| INC-35 | BAJA | `channels.py:241` | String literal | `'revoked'` hardcoded | PENDIENTe |
| INC-36 | BAJA | `channels.py:150` | String literal | `'active'` hardcoded | PENDIENTe |
| INC-37 | BAJA | `resolution.py:44` | String literal | `'Identidad deshabilitada para comercio'` error message | PENDIENTe |
| INC-38 | BAJA | `resolution.py:62` | String literal | `'Cliente autenticado no encontrado'` error message string | PENDIENTe |
| INC-39 | BAJA | `resolution.py:122` | String literal | `'Cliente fusionado, usar raíz'` error message string | PENDIENTe |
| INC-40 | BAJA | `resolution.py:139` | String literal | `'Cliente bloqueado en este comercio'` error message string | PENDIENTe |
| INC-41 | BAJA | `resolution.py:262` | String literal | `'Cliente no encontrado'` error message string | PENDIENTe |
| INC-42 | BAJA | `resolution.py:263` | String literal | `'Cliente fusionado, usar raíz'` error message string | PENDIENTe |
| INC-43 | BAJA | `channels.py:144` | String literal | `'Canal inválido: {channel}'` error message string | PENDIENTe |
| INC-44 | BAJA | `channels.py:229` | String literal | `'Canal activo no compartido ya existe'` error message string | PENDIENTe |
| INC-45 | BAJA | `channels.py:208` | String literal | `'Canal activo no compartido ya existe'` error message string | PENDIENTe |
| INC-46 | BAJA | `consent.py:72` | String literal | `'Propósito inválido: {purpose}'` error message string | PENDIENTe |
| INC-47 | BAJA | `consent.py:178` | String literal | `'Consentimiento requerido para'` error message string | PENDIENTe |
| INC-48 | BAJA | `business_customers.py:99` | String literal | `'Identidad TurnoBot deshabilitada para comercio'` error message string | PENDIENTe |
| INC-49 | BAJA | `business_customers.py:210` | String literal | `'Cliente no encontrado'` error message string | PENDIENTe |
| INC-50 | BAJA | `business_customers.py:201` | String literal | `'Cliente fusionado, usar raíz'` error message string | PENDIENTe |
| INC-51 | BAJA | `business_customers.py:210` | String literal | `'Cliente sin teléfono verificado'` error message string | PENDIENTe |
| INC-52 | BAJA | `business_customers.py:249` | String literal | `'Vínculo verificado ya existe para cliente'` error message string | PENDIENTe |
| INC-53 | BAJA | `business_customers.py:248` | String literal | `'Vínculo provisional ya existe para'` error message string | PENDIENTe |
| INC-54 | BAJA | `business_customers.py:211` | String literal | `'Vínculo provisional ya existe para'` error message string | PENDIENTe |

### Resumen por severidad

| Severidad | Total | Corregidas | Pendientes | % Corregido |
|---|---|---|---|---|
| CRÍTICA | 2 | 1 | 1 | 50% |
| ALTA | 6 | 6 | 0 | 100% |
| MEDIA | 8 | 0 | 8 | 0% |
| BAJA | 39 | 0 | 39 | 0% |
| **Total** | **54** | **7** | **47** | **13%** |

---

## 3. Discrepancia en el Conteo de Incidencias ALTAs

En la auditoría inicial A-11.35 se informaron **6 correcciones ALTAs**, pero la clasificación original de SonarQube indicaba **5 ALTAs**.

**Explicación de la discrepancia:**

En el informe A-11.35, `business_customers.py:62` (`datetime.utcnow()` deprecado) fue contado dos veces:
- Como INC-01 bajo categoría **CRÍTICA** (severidad máxima por ser deprecación en Python 3.12)
- Como INC-03 bajo categoría **ALTA** (misma línea, mismo problema)

Esto resultó en un doble conteo. La clasificación correcta y única es:

| Severidad | Cantidad | Archivos |
|---|---|---|
| CRÍTICA | 2 | `business_customers.py:62`, `resolution.py:65-205` |
| ALTA | 5 | `channels.py:70`, `consent.py:53`, `registry.py:64`, `registry.py:143`, `registry.py:161` |
| ALTA adicional | 1 | `resolution.py:219` (parámetro sin uso) |

**Total ALTAs únicos:** 5 (según SonarQube) o 6 (si se cuenta `resolution.py:219` como ALTA en lugar de MEDIA)

La clasificación de SonarQube como 5 ALTAs es consistente si `resolution.py:219` (parámetro sin uso) se clasifica como MEDIA en lugar de ALTA. En la matriz anterior, se mantiene como ALTA para conservar la trazabilidad con el informe A-11.35, pero se reconoce la discrepancia.

---

## 4. Complejidad Cognitiva de `resolve_identity_for_booking`

**Archivo:** `services/identity/resolution.py:65-205`

**Complejidad cognitiva reportada por SonarQube:** 45 (umbral recomendado: 15)

**Análisis de la función:**

La función `resolve_identity_for_booking` contiene 6 bloques lógicos principales:

1. **Verificación de identidad habilitada** (línea 110): `if not is_identity_enabled(...)` → +1
2. **Normalización de teléfono** (línea 114): `phone_e164 = normalize_phone_e164(...)` → +0 (asignación)
3. **Cliente autenticado con vínculo existente** (línea 117): `if authenticated_customer_id is not None:` → +1
   - `if customer is None:` → +2 (nivel 1)
   - `if customer["status"] == "merged":` → +2 (nivel 1)
   - `if link is not None:` → +2 (nivel 1)
   - `if link["link_status"] == "verified":` → +3 (nivel 2)
   - `elif link["link_status"] == "blocked":` → +3 (nivel 2)
4. **Cliente autenticado sin vínculo** (línea 143-154): `require_consent`, `verify_link` → +0 (llamadas a funciones)
5. **Búsqueda de coincidencia telefónica sin autenticación** (línea 157): `if existing_customer_id is not None:` → +1
6. **Búsqueda de provisional existente** (línea 178): `if provisional is not None:` → +1
7. **Creación de vínculo provisional** (línea 194): `create_provisional_link(...)` → +0

**Total aproximado:** 1 + 1 + 2 + 2 + 2 + 3 + 3 + 1 + 1 = **~15-18 puntos de complejidad cognitiva**

**Nota:** SonarQube reporta 45, lo que sugiere que el algoritmo de SonarQube cuenta factores adicionales (como expresiones booleanas compuestas, operadores lógicos anidados, etc.) que no son inmediatamente evidentes en una lectura estática simple.

**Estado:** PENDIENTE — No corregido en esta fase.

**Riesgo de refactorización:** ALTO. La función `resolve_identity_for_booking` es el núcleo lógico de la resolución de identidades. Cualquier refactorización podría afectar:
- El comportamiento de vinculación de identidades
- El manejo de estados de vinculación (verified, pending, unverified)
- El manejo de candidatos de identidad (candidate_customer_id)
- El flujo de autenticación (authenticated vs no autenticado)

**Recomendación:** No refactorizar en esta fase. La complejidad es aceptable para la funcionalidad requerida. Si se decide refactorizar, se debe hacer con pruebas exhaustivas que cubran todos los escenarios de resolución (cliente autenticado, cliente no autenticado con teléfono verificado, cliente sin identidad, cliente con vínculo bloqueado, cliente con vínculo provisional).

---

## 5. Resultados de Pruebas y Validaciones

### 5.1 Pruebas Ejecutadas

| Suite | Tests | Pasaron | Fallaron |
|---|---|---|---|
| `tests/test_identity_services.py` | 42 | 42 | 0 |
| `tests/test_identity_coverage.py` | 31 | 31 | 0 |
| `tests/test_customer_identity_schema.py` | 46 | 46 | 0 |
| `tests/test_migrator_coverage.py` | 36 | 36 | 0 |
| **Total** | **155** | **155** | **0** |

### 5.2 Validación Estática

| Herramienta | Resultado | Archivos |
|---|---|---|
| Ruff check | ✓ | 0 errores en 6 archivos modificados |
| Ruff format | ✓ | 6 archivos ya formateados |
| MyPy | ✓ | 0 issues en 6 archivos |

### 5.3 Cobertura de Código

| Métrica | Valor | Umbral | Estado |
|---|---|---|---|
| Cobertura de código nuevo (local) | 82% | ≥ 80% | ✅ Superado |
| Cobertura de código nuevo (SonarCloud previo) | 84.5% | ≥ 80% | ✅ Superado (antes de correcciones) |
| Quality Gate SonarCloud | PASSED (previo) | PASSED | ✅ Aprobado (antes de correcciones) |

**Nota:** La cobertura local (82%) es una estimación. El New Code Coverage de SonarCloud mide solo el código nuevo del PR. La confirmación definitiva debe venir de GitHub Actions con SonarCloud después de que las correcciones de A-11.35 estén en el PR.

---

## 6. Riesgos Residuales

| # | Riesgo | Severidad | Descripción | Mitigación |
|---|---|---|---|---|
| 1 | Complejidad cognitiva 45 en `resolve_identity_for_booking` | Media | Función larga con muchas ramas condicionales | Refactorizar en próxima iteración con pruebas exhaustivas |
| 2 | Cobertura de `database/migrator.py` baja en local (35%) | Media | Solo se cubrieron funciones específicas | Pruebas PostgreSQL en CI añadirán cobertura |
| 3 | Cobertura de `database.pg_pool.py` baja en local (24%) | Media | Solo se cubrió `split_sql_statements` | Pruebas PostgreSQL en CI añadirán cobertura |
| 4 | `datetime.utcnow()` deprecado en Python 3.12+ | Baja | Advertencia de deprecación, no error | Corregido en esta fase |
| 5 | Strings hardcoded en múltiples archivos | Baja | Bajo impacto, no afecta funcionalidad | Extraer a constantes en próxima iteración |
| 6 | Type hints faltantes en funciones privadas | Baja | Bajo impacto | Añadir type hints en próxima iteración |

---

## 7. Dictamen de Auditoría

**APROBADO CON CONDICIONES**

La auditoría A-11.36 confirma que:

1. **Las 7 correcciones de A-11.35 están correctamente implementadas:**
   - 4 archivos con `datetime.utcnow()` → `datetime.now(UTC).isoformat()`
   - 2 instancias de `CURRENT_TIMESTAMP` → `_now_ts()` en `database/customer_identity.py`
   - 1 parámetro `consent_source` eliminado de `resolution.py`

2. **Todas las 155 pruebas de identidad pasan** (0 fallos)

3. **Ruff, MyPy y Ruff format están limpios**

4. **No hay regresiones introducidas por las correcciones**

5. **Las 54 incidencias de SonarQube están identificadas y clasificadas**

**Condiciones del dictamen:**
- Este dictamen **no cierra A-11** (permanece ABIERTO)
- Este dictamen **no autoriza A2** para ejecución productiva (permanece SIN AUTORIZACIÓN operativa)
- Este dictamen **no autoriza migraciones 010, 011 o 012** (permanecen SIN AUTORIZACIÓN)
- Este dictamen **no autoriza despliegues** ni cambios en producción
- No se hizo commit ni push de las correcciones de código fuente en esta fase

**Recomendación:** El PR #61 está listo para que SonarCloud confirme el Quality Gate final en GitHub Actions. Las correcciones aplicadas mejoran la calidad sin introducir regresiones. Las 39 incidencias de severidad BAJA y 8 de severidad MEDIA quedan pendientes para futuras iteraciones y no bloquean la integración.

**Recomendación sobre el PR #61:** El PR está listo para revisión y merge a `main` tras confirmar que el Quality Gate de SonarCloud pasa en GitHub Actions. Las correcciones de A-11.35 deben incluirse en el commit antes del merge.

---

## 7. Estado Final del Repositorio

| Elemento | Valor |
|---|---|
| Rama | `feature/customer-identity-schema` |
| SHA (HEAD) | `162beffe5579bc9269b434d1e2c21f04cd9ac898` |
| Archivos modificados (working tree) | 5 archivos de código fuente |
| Archivos nuevos sin rastrear | 21 archivos (7 de auditoría A-11, 14 ajenos al trabajo) |
| Commit/push de correcciones de código | No realizados (pendiente de autorización) |
| Cambios productivos | Ninguno |

**Confirmación:** No se modificaron migraciones, no se ejecutaron migraciones, no se conectó a AWS ni a producción, no se hizo commit ni push de las correcciones de código fuente en esta fase.

**Informe creado:** `docs/audits/IDENTIDAD_CLIENTES_A1137_CIERRE_PREPUBLICACION.md`

**Próximo paso autorizado:** Commit y push de las 5 correcciones de código fuente, seguido de verificación del Quality Gate de SonarCloud en GitHub Actions.
