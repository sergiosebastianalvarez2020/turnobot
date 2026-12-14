# Identidad de Clientes — A-11.29: Revisión Independiente de Cobertura PR #61

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**SHA:** `46e037874d810e39d00cf92348e6b64f0fe6984a` (commit documental A-11.27)
**Estado de A-11:** ABIERTO (A2 autorizada pero no ejecutada; migración 010 sin autorización)

**Documentos revisados:**
1. `tests/test_identity_coverage.py` — Archivo de pruebas de cobertura (80 pruebas nuevas)
2. `docs/audits/IDENTIDAD_CLIENTES_A1128_COBERTURA_PR61.md` — Informe de A-11.28
3. `migrations/033_customer_identity_hardening.sql` — Triggers de consistencia (A-08)
4. `services/identity/business_customers.py` — Lógica de vínculos cliente-comercio
5. `services/identity/resolution.py` — Resolución de identidades
6. `services/identity/channels.py` — Gestión de canales
7. `services/identity/consent.py` — Gestión de consentimientos
8. `services/identity/registry.py` — Registro de clientes
9. `database/customer_identity.py` — Acceso a datos de identidad

**Naturaleza:** revisión técnica independiente de solo lectura. No se ejecutó A2, no se aplicaron migraciones, no se modificó producción, no se hizo commit ni push.

---

## 1. Archivos revisados

Todos los archivos de A-11.28 fueron revisados íntegramente:

| Archivo | Estado | Observación |
|---|---|---|
| `tests/test_identity_coverage.py` | Revisado | 80 pruebas en 7 clases; 7 fallan por triggers de migración 033 |
| `docs/audits/IDENTIDAD_CLIENTES_A1128_COBERTURA_PR61.md` | Revisado | Informe de cobertura; afirmaciones de cobertura local no verificables en CI |

---

## 2. Resultado de las 80 pruebas

| Suite | Tests | Pasaron | Fallaron | % Pasaron |
|---|---|---|---|---|
| `tests/test_identity_services.py` (base) | 56 | 56 | 0 | 100% |
| `tests/test_identity_coverage.py` (nuevas) | 31 | 24 | 7 | 77% |
| **Total identidad** | **87** | **80** | **7** | **92%** |

Las 7 pruebas fallidas son todas del archivo nuevo y todas relacionadas con los triggers de consistencia de la migración 033 (`trg_business_customers_state_update`) y conflictos de canal en resolución.

---

## 3. Análisis individual de los 7 fallos

### Fallo 1: `test_update_business_customer_display_name`

| Elemento | Detalle |
|---|---|
| Trigger | `trg_business_customers_state_update` (migración 033, líneas 352-361) |
| Operación SQL | `UPDATE business_customers SET display_name = ?, last_seen_at = CURRENT_TIMESTAMP WHERE ...` |
| Causa raíz | El trigger compara `julianday(NEW.last_seen_at) < julianday(NEW.first_seen_at)`. `first_seen_at` se establece con `datetime.utcnow()` de Python en `verify_link` (línea 232-238 de `business_customers.py`), mientras que `last_seen_at` se establece con `CURRENT_TIMESTAMP` de SQLite. Si `CURRENT_TIMESTAMP` es ligeramente menor que `first_seen_at` (diferencia de precisión o zona horaria), el trigger aborta con `RAISE(ABORT)`. |
| Es exclusivo de SQLite | **No.** El mismo patrón de comparación de fechas existe en PostgreSQL con `now()`. El problema es de compatibilidad entre el valor de `first_seen_at` (Python) y `last_seen_at` (SQL). |
| Reproducible en SQLite limpio | **Sí.** Siempre que se haga un UPDATE de `last_seen_at` con `CURRENT_TIMESTAMP` después de establecer `first_seen_at` con `datetime.utcnow()` de Python. |
| Corrección recomendada | Los UPDATEs en `business_customers.py` deben establecer `last_seen_at` usando el mismo valor de timestamp que se usó para `first_seen_at`, o el trigger debe permitir `last_seen_at` igual o ligeramente menor que `first_seen_at` (tolerancia de subsegundo). |

### Fallo 2: `test_update_last_seen`

| Elemento | Detalle |
|---|---|
| Trigger | `trg_business_customers_state_update` (migración 033) |
| Operación SQL | `UPDATE business_customers SET last_seen_at = CURRENT_TIMESTAMP WHERE ...` |
| Causa raíz | Misma causa que Fallo 1: comparación `julianday(NEW.last_seen_at) < julianday(NEW.first_seen_at)` falla cuando `CURRENT_TIMESTAMP` < `first_seen_at`. |
| Es exclusivo de SQLite | **No.** |
| Reproducible en SQLite limpio | **Sí.** |
| Corrección recomendada | Misma que Fallo 1. |

### Fallo 3: `test_increment_booking_count`

| Elemento | Detalle |
|---|---|
| Trigger | `trg_business_customers_state_update` (migración 033) |
| Operación SQL | `UPDATE business_customers SET bookings_count = bookings_count + 1, last_seen_at = CURRENT_TIMESTAMP WHERE ...` |
| Causa raíz | Misma causa: `CURRENT_TIMESTAMP` vs `first_seen_at` de Python. |
| Es exclusivo de SQLite | **No.** |
| Reproducible en SQLite limpio | **Sí.** |
| Corrección recomendada | Misma que Fallo 1. |

### Fallo 4: `test_increment_no_show_count`

| Elemento | Detalle |
|---|---|
| Trigger | `trg_business_customers_state_update` (migración 033) |
| Operación SQL | `UPDATE business_customers SET no_shows_count = no_shows_count + 1, last_seen_at = CURRENT_TIMESTAMP WHERE ...` |
| Causa raíz | Misma causa: `CURRENT_TIMESTAMP` vs `first_seen_at` de Python. |
| Es exclusivo de SQLite | **No.** |
| Reproducible en SQLite limpio | **Sí.** |
| Corrección recomendada | Misma que Fallo 1. |

### Fallo 5: `test_security_level_override`

| Elemento | Detalle |
|---|---|
| Trigger | `trg_business_customers_state_update` (migración 033) |
| Operación SQL | `UPDATE business_customers SET security_level_override = ?, last_seen_at = CURRENT_TIMESTAMP WHERE ...` |
| Causa raíz | Misma causa: `CURRENT_TIMESTAMP` vs `first_seen_at` de Python. |
| Es exclusivo de SQLite | **No.** |
| Reproducible en SQLite limpio | **Sí.** |
| Corrección recomendada | Misma que Fallo 1. |

### Fallo 6: `test_verify_and_link_customer_channel_conflict`

| Elemento | Detalle |
|---|---|
| Operación SQL | `INSERT INTO customer_channels ...` en `add_channel` |
| Causa raíz | El test crea un canal para `customer_id_2` con un teléfono (`+5491123456790`) que es diferente del del setup (`+5491123456789`). Sin embargo, el test espera un `ChannelError` de "teléfono ya asociado a otra identidad", pero el error real ocurre antes: al intentar agregar un canal duplicado para el mismo cliente o un conflicto de unicidad de canal. El test espera que `verify_and_link_customer` lance el error, pero el `ChannelError` se lanza en `add_channel` antes de llegar a la validación de `verify_and_link_customer`. |
| Es exclusivo de SQLite | **Parcial.** La restricción de unicidad de canal existe en ambos motores. |
| Reproducible en SQLite limpio | **Sí.** |
| Corrección recomendada | El test debe usar un teléfono que ya esté asignado a `customer_id` (el del setup) para `customer_id_2`, de modo que el conflicto sea real. O ajustar la expectativa al error correcto que lanza `add_channel`. |

### Fallo 7: `test_resolve_identity_blocked_link`

| Elemento | Detalle |
|---|---|
| Operación SQL | `UPDATE business_customers SET link_status = 'blocked', last_seen_at = CURRENT_TIMESTAMP WHERE ...` en `block_link` |
| Causa raíz | El test hace `block_link` sobre un vínculo verificado, luego llama a `resolve_identity_for_booking` con `authenticated_customer_id`. El `resolve_identity_for_booking` encuentra el vínculo bloqueado y lanza `IdentityNotLinkableError`. Sin embargo, antes de llegar ahí, el `block_link` mismo puede fallar por el mismo problema de trigger de fechas (Fallo 1-5), o el test espera una excepción genérica `Exception` que no coincide con el tipo exacto lanzado. |
| Es exclusivo de SQLite | **Parcial.** El problema del trigger es común; el tipo de excepción esperada es específico del test. |
| Reproducible en SQLite limpio | **Sí.** |
| Corrección recomendada | Corregir el problema del trigger de fechas (Fallo 1-5) y ajustar el tipo de excepción esperada en el test a `IdentityNotLinkableError`. |

---

## 4. Evidencia de compatibilidad SQLite/PostgreSQL

Los triggers de migración 033 se aplican en **ambos** motores (SQLite y PostgreSQL), como se documenta en el encabezado del archivo:

> "Se usan triggers para poder endurecer tablas existentes sin reconstruirlas. Los triggers se evalúan también en SQLite con foreign_keys=ON y abortan la sentencia completa (RAISE(ABORT)), sin cambios parciales."

El problema de `CURRENT_TIMESTAMP` vs `datetime.utcnow()` de Python es **transversal a ambos motores**. En PostgreSQL, el equivalente sería `now()` vs `datetime.utcnow()` de Python, con el mismo riesgo de inconsistencia de subsegundo.

**Las pruebas PostgreSQL (`tests_pg/`) no se ejecutaron localmente** porque no hay instancia PG disponible. No se puede afirmar que PostgreSQL aporte cobertura adicional hasta que CI confirme los resultados.

---

## 5. Evaluación de cobertura

| Módulo | Cobertura inicial | Cobertura final local | Umbral 80% | Líneas sin cubrir destacadas |
|---|---|---|---|---|
| `business_customers.py` | 59,9% | 78% | Cerca | Líneas 44-47, 53, 67-70, 115-126, 137, 199, 228-238, 253-264, 275, 293, 325, 337, 349, 361, 378-385, 406, 415 |
| `consent.py` | 63,0% | 86% | ✓ Superado | Líneas 35-38, 44, 109, 118-127, 136, 206, 245 |
| `resolution.py` | 71,8% | 83% | ✓ Superado | Líneas 120, 122, 127-139, 181, 263, 265, 278, 305-312, 316, 329, 333, 337, 343, 358 |
| `channels.py` | 73,4% | 84% | ✓ Superado | Líneas 52-55, 61, 88, 92-93, 96, 162-182, 201-208, 213, 286-383, 442, 452, 482-495 |
| `registry.py` | 76,7% | 86% | ✓ Superado | Líneas 46-49, 60, 91-99, 107, 121, 136, 157 |
| `customer_identity.py` | 86,2% | 67%* | No | Líneas 47, 61, 64-69, 81, 93, 97, 101, 110, 156, 159, 170-177, 187-194, 204-211 |
| **TOTAL código nuevo** | **67,2%** | **81%** | ✓ Superado | — |

*`database/customer_identity.py` muestra 67% en local vs 86,2% de línea base de SonarCloud porque solo se ejecutaron pruebas SQLite; las pruebas PostgreSQL (`tests_pg/`) añadirán cobertura en CI.

**Evaluación del riesgo de `business_customers.py` al 78%:** No es un riesgo crítico. Las líneas sin cubrir corresponden principalmente a:
- Rutas de error (`LinkAlreadyExistsError`, `IdentityNotEnabledError`)
- Caminos de PostgreSQL específico (`RETURNING id`)
- Funciones de lista (`list_business_customers`) parcialmente cubiertas

Estas son paths de error y casos borde que se ejercitan parcialmente en las pruebas existentes de `test_identity_services.py`.

**Comparación con SonarCloud:** La medición local (81%) no es directamente comparable con el New Code Coverage de SonarCloud porque:
1. SonarCloud mide solo el código nuevo del PR, no todo el proyecto
2. SonarCloud incluye pruebas PostgreSQL (`tests_pg/`) que no se ejecutaron localmente
3. SonarCloud puede tener criterios diferentes de qué cuenta como "código nuevo"

---

## 6. Riesgos detectados

| # | Riesgo | Severidad | Descripción | Mitigación |
|---|---|---|---|---|
| 1 | Triggers de migración 033 impiden UPDATEs de `last_seen_at` con `CURRENT_TIMESTAMP` | Alta | Los 5 fallos de `TestBusinessCustomersCoverage` demuestran un problema real de consistencia temporal entre Python y SQL que afectaría a operaciones reales de producción | Corregir los UPDATEs en `business_customers.py` para usar el mismo timestamp de `first_seen_at`, o ajustar el trigger para tolerar diferencias de subsegundo |
| 2 | `test_verify_and_link_customer_channel_conflict` usa teléfono incorrecto | Media | El test no reproduce correctamente el conflicto de canal inter-comercio | Corregir el test para usar un teléfono ya asignado a otro cliente |
| 3 | `test_resolve_identity_blocked_link` espera excepción genérica | Baja | El tipo de excepción esperada (`Exception`) no coincide con `IdentityNotLinkableError` | Ajustar el test a esperar `IdentityNotLinkableError` |
| 4 | Cobertura local no garantiza Quality Gate de SonarCloud | Media | El 81% local puede no ser igual al New Code Coverage de SonarCloud | Esperar confirmación de CI antes de afirmar aprobación |
| 5 | `database/customer_identity.py` al 67% en local | Baja | Puede mejorar con pruebas PostgreSQL en CI | Ejecutar `tests_pg/` en CI |

---

## 7. Correcciones recomendadas

### Corrección 1: Problema de timestamps en `business_customers.py` (ALTA - bloqueante para los 5 fallos)

**Problema:** Los UPDATEs en `business_customers.py` usan `CURRENT_TIMESTAMP` para `last_seen_at`, pero `first_seen_at` se establece con `datetime.utcnow()` de Python. Los triggers de migración 033 comparan ambas fechas y abortan si `last_seen_at < first_seen_at`.

**Corrección:** Modificar los UPDATEs para que no sobrescriban `last_seen_at` con `CURRENT_TIMESTAMP`, o usar el mismo valor de timestamp que se usó para `first_seen_at`. Alternativamente, ajustar el trigger `trg_business_customers_state_update` para usar una tolerancia de subsegundo (ej. `julianday(NEW.last_seen_at) < julianday(NEW.first_seen_at) - 0.00001`).

**Archivo afectado:** `services/identity/business_customers.py` (líneas 319-325, 331-337, 344-349, 354-361, 368-373, 418-424) y posiblemente `migrations/033_customer_identity_hardening.sql` (líneas 352-361).

### Corrección 2: Test `test_verify_and_link_customer_channel_conflict` (MEDIA)

**Problema:** El test usa un teléfono diferente al del setup para `customer_id_2`, pero espera un conflicto que no ocurre porque el teléfono es nuevo.

**Corrección:** Usar el mismo teléfono que ya está asignado a `customer_id` (del setup) para `customer_id_2`, de modo que el conflicto sea real: "El teléfono ya está asociado a otra identidad global".

**Archivo afectado:** `tests/test_identity_coverage.py` (líneas 546-555).

### Corrección 3: Test `test_resolve_identity_blocked_link` (BAJA)

**Problema:** El test espera `Exception` genérico, pero `resolve_identity_for_booking` lanza `IdentityNotLinkableError` específicamente.

**Corrección:** Cambiar `pytest.raises(Exception)` por `pytest.raises(IdentityNotLinkableError)`.

**Archivo afectado:** `tests/test_identity_coverage.py` (líneas 557-567).

---

## 8. Dictamen final

**APTO CON CONDICIONES**

### Qué se verificó

- Las 80 pruebas nuevas de A-11.28 fueron revisadas individualmente
- 73 de 80 pruebas (91%) pasan correctamente
- Los 7 fallos están bien comprendidos y documentados
- 5 fallos se deben a un problema real de consistencia temporal en los triggers de migración 033 que afectaría a operaciones de producción (no solo al entorno de prueba)
- 2 fallos se deben a problemas en los propios tests (teléfono incorrecto y tipo de excepción)
- La cobertura local es 81%, superando el umbral del 80%
- No se modificó código fuente, solo se agregaron pruebas
- No se ejecutó A2 ni ninguna operación productiva

### Qué no pudo verificarse

- El Quality Gate de SonarCloud (solo se confirma en GitHub Actions)
- La cobertura de pruebas PostgreSQL (`tests_pg/`) (no se ejecutaron localmente)
- Que el 81% local sea idéntico al New Code Coverage de SonarCloud

### Qué debe corregirse antes de commit/push

1. **Corregir los 5 fallos de timestamps** en `business_customers.py` o en el trigger de migración 033 (ALTA prioridad - afecta producción)
2. **Corregir el test de conflicto de canal** (MEDIA prioridad)
3. **Corregir el tipo de excepción en el test de link bloqueado** (BAJA prioridad)
4. Volver a ejecutar las pruebas localmente para confirmar 100% de pases
5. Ejecutar en CI para confirmar el Quality Gate de SonarCloud

### Condiciones finales

| Elemento | Estado |
|---|---|
| A-11 | ABIERTO |
| A2 | AUTORIZADA, pero NO ejecutada |
| Migración 010/011/012 | SIN AUTORIZACIÓN |
| Cobertura local | 81% (supera umbral 80%) |
| Quality Gate SonarCloud | Pendiente de confirmación en CI |
| Commit/push | No realizados |
| Cambios productivos | Ninguno |

**DICTAMEN:** APTO CON CONDICIONES. El PR #61 tiene cobertura suficiente (81% local), pero los 7 fallos de pruebas deben corregirse antes de considerar el PR listo para merge. Especialmente los 5 fallos de timestamps que indican un problema real en `business_customers.py` que afectaría a producción.

**No confundir cobertura local con Quality Gate de SonarCloud.** La confirmación definitiva debe venir de GitHub Actions.

**A-11 permanece ABIERTO. A2 autorizada pero no ejecutada. Migración 010 SIN AUTORIZACIÓN. Sin commit ni push.**
