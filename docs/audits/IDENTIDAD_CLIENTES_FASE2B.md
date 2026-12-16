# Auditoría Identidad de Clientes — Fase 2B (Servicios)

> **⚠️ Advertencia de contexto histórico**
>
> Este informe refleja el estado del repositorio a fecha **10 de diciembre de 2026**. Los estados, ramas y SHA descritos corresponden a ese momento y pueden no reflejar el estado actual del repositorio. Posteriormente, los cambios de **PR #61** y **PR #62** se integraron en `main`. El SHA actual de `main` es **`a5e1fca34304930311322a25eb0bf399d224b959`**. Este documento se conserva como evidencia histórica; no debe usarse para validar el estado actual del código.

**Fecha:** 2026-12-10
**Rama:** `feature/customer-identity-schema`
**Commit base de la revisión:** `85af87b4a43e0e0a459ea0ea04dc437aa4c78c52`
**Commit evaluado por CI:** `028e5009d830cb3321c1b6a5eaba398021438e09`
**Alcance:** servicios `services/identity/*`, regresiones SQLite y PostgreSQL 16, endurecimiento del
contrato de verificación/vinculación y auditoría de puntos de entrada.
**Fase 3:** NO iniciada.

---

## 1. Resumen ejecutivo

La capa de servicios de identidad de Fase 2B (`registry`, `channels`, `consent`,
`business_customers`, `resolution`) queda consolidada con:

1. Verificación de canal **solo con evidencia real** de `contact_verifications`
   (pendiente, no vencida, no consumida, del mismo cliente y mismo destino).
2. Método de verificación persistido **derivado del canal real** (`email`→`email`,
   `phone`→`whatsapp`), eliminando `import` como sustituto de prueba de control.
3. Vinculación que exige **consentimiento vigente por comercio** y un **canal
   personal verificado** (un canal compartido no basta).
4. Contrato transaccional explícito: los servicios **no** confirman ni revierten la
   transacción; el llamador es responsable del `commit`/`rollback`.
5. 10 regresiones obligatorias (R01–R10) implementadas y verdes en **SQLite** y
   **PostgreSQL 16**, más una regresión estática que impide exponer los servicios
   por rutas públicas.

No se modificó el esquema ni se ejecutaron migraciones. No se tocaron datos reales.

---

## 2. Hallazgos A-12 a A-19

Estos hallazgos cubren la lógica de servicios de Fase 2B (la Fase 2A cubrió A-01 a A-11
a nivel de esquema/ETL).

| ID | Severidad | Hallazgo | Estado | Evidencia |
|---|---|---|---|---|
| A-12 | Alta | Una coincidencia telefónica no debe autenticar ni auto-vincular sin sesión válida | **Verificado** | `resolve_identity_for_booking` devuelve solo candidato; R08 (SQLite/PG) |
| A-13 | Alta | Verificar un canal debe exigir evidencia real de control, no `import` | **Corregido** | `verify_channel_with_evidence` deriva el método real; R01–R06 |
| A-14 | Alta | La evidencia vencida, consumida, de otro cliente o de otro destino debe rechazarse sin consumirla | **Verificado** | R02, R03, R04, R05 (SQLite/PG) |
| A-15 | Media | Un canal compartido no identifica automáticamente a un cliente | **Verificado** | `find_customer_by_verified_channel` filtra `is_shared=0`; R06 paso 6 exige canal personal |
| A-16 | Alta | La vinculación exige consentimiento vigente y específico del comercio | **Verificado** | `require_consent` antes de mutaciones; R06, R09 |
| A-17 | Alta | Un formulario público no debe crear identidad global | **Verificado** | `resolve_identity_for_booking` solo crea vínculo provisional; R08 |
| A-18 | Media | La reasignación de canal debe devolver IDs reales y no transferir verificación | **Verificado** | `reassign_channel`; pruebas existentes PG |
| A-19 | Media | La lógica de servicios debe probarse sobre PostgreSQL 16 real, no solo SQLite | **Verificado** | `tests_pg/test_identity_services_pg.py` |

---

## 3. Correcciones aplicadas en esta revisión

| Archivo | Cambio |
|---|---|
| `services/identity/channels.py` | `verify_channel_with_evidence` deriva `verification_method` (`email`/`whatsapp`), rechaza valores fuera de `{whatsapp, sms, email}` y usa `rowcount` robusto para la consumición atómica de evidencia. |
| `services/identity/registry.py` | `get_verified_channels` expone `is_shared` para que los llamadores distingan canales personales de compartidos. |
| `services/identity/resolution.py` | Paso 6 de `verify_and_link_customer` exige al menos un canal **personal** verificado antes de marcar `customers.status='verified'`. |
| `tests_pg/test_identity_services_pg.py` | `_unique_phone()` valida el número con libphonenumber en bucle, eliminando el fallo intermitente histórico por números aleatorios inválidos. |
| `pyproject.toml` | Se incorporan los módulos `services/identity/*` y los tests de identidad al conjunto verificado por MyPy. |

Cambios de seguridad previos de Fase 2B (ya presentes en el árbol de trabajo y ahora
consolidados): filtros explícitos de `business_id`/`purpose`/`destination` en la búsqueda
de evidencia, consumo atómico con `UPDATE ... WHERE status='pending' AND consumed_at IS NULL`,
y conversión de filas compatible SQLite/PostgreSQL.

---

## 4. Matriz de regresiones R01–R10

| Regresión | Comportamiento esperado | SQLite | PostgreSQL |
|---|---|---|---|
| R01 | Canal nuevo sin evidencia → rechazo, sin canal ni vínculo | `test_r01_new_channel_without_evidence` | `test_r01_new_channel_without_evidence_pg` |
| R02 | Evidencia de otro cliente → rechazo, sin consumir | `test_r02_evidence_of_another_customer_is_rejected` | `test_r02_evidence_of_another_customer_is_rejected_pg` |
| R03 | Evidencia con destino diferente → rechazo, sin consumir | `test_r03_evidence_with_other_destination_is_rejected` | `test_r03_evidence_with_other_destination_is_rejected_pg` |
| R04 | Evidencia vencida → rechazo, sin consumir | `test_r04_expired_evidence_is_rejected` | `test_r04_expired_evidence_is_rejected_pg` |
| R05 | Evidencia consumida → rechazo, sin reutilizar | `test_r05_consumed_evidence_cannot_be_reused` | `test_r05_consumed_evidence_cannot_be_reused_pg` |
| R06 | Sin consentimiento → rechazo, sin mutaciones | `test_r06_without_consent_nothing_changes` | `test_r06_without_consent_nothing_changes_pg` |
| R07 | Error tras consumir evidencia → rollback total | `test_r07_rollback_after_consuming_evidence` | `test_r07_rollback_after_consuming_evidence_pg` |
| R07b | Error al crear el vínculo (ya existe) → rollback total | `test_r07b_rollback_when_link_conflicts` | `test_r07b_rollback_when_link_conflicts_pg` |
| R08 | Sin autenticación → solo candidato, sin vínculo | `test_r08_resolution_requires_authentication` | `test_r08_resolution_requires_authentication_pg` |
| R08-guard | Ninguna ruta pública expone los servicios de identidad | `test_r08_no_public_route_exposes_identity_services` | — (estática, común) |
| R09 | Consentimiento aislado por comercio | `test_r09_cross_business_consent_isolation` | `test_r09_cross_business_consent_isolation_pg` |
| R10 | Comercio deshabilitado → rechazo sin mutaciones | `test_r10_disabled_business_rejects_everything` | `test_r10_disabled_business_rejects_everything_pg` |

**R07** fuerza el error posterior al consumo usando un cliente con evidencia de **email**
pero sin teléfono verificado: la evidencia de email se consume y el canal se verifica, y
luego `verify_link` falla por no existir teléfono verificado. El rollback revierte canal,
consumición de evidencia, vínculo y estado del cliente. **R07b** fuerza el error dentro de
la creación del vínculo (vínculo verificado ya existente) tras consumir evidencia.

En SQLite, R07/R07b confirman el setup y verifican `db.rollback()`. En PostgreSQL, la
operación se ejecuta sobre una conexión **no autocommit** (`psycopg.connect(url)`), se
hace `rollback()` y se comprueba el estado con una conexión autocommit independiente.

---

## 5. Auditoría de puntos de entrada

Búsqueda sobre `routes/` y `application/` de los símbolos
`resolve_identity_for_booking`, `verify_and_link_customer`, `authenticated_customer_id`
y `verification_evidence_id`: **sin coincidencias**.

Conclusión:

- Hoy **no existe** endpoint HTTP, blueprint, formulario, API pública ni worker que
  invoque la lógica de identidad de Fase 2B. Los servicios son una capa de librería.
- Por lo tanto no hay superficie pública que acepte `customer_id` o evidencia arbitrarios.
- La regresión `test_r08_no_public_route_exposes_identity_services` actúa como candado:
  si en el futuro se importa o menciona cualquiera de esos símbolos en `routes/` o
  `application/`, el test falla y obliga a revisar la autorización y el control de acceso.

**Decisión:** la exigencia de `authenticated_customer_id` se mantiene como parámetro
server-side; ninguna ruta debe poblarlo desde datos de request.

---

## 6. Contrato transaccional

- Los servicios de `services/identity/*` **no** llaman a `commit()` ni `rollback()`.
- El llamador abre la transacción, invoca una o más operaciones y decide confirmar o
  revertir.
- R07 y R07b demuestran que un fallo posterior al consumo de evidencia no deja estados
  parciales cuando el llamador hace rollback.
- En PostgreSQL de producción la conexión es `PgConnectionProxy` (filas tipo dict); en
  las pruebas PG se usa `psycopg.Connection` crudo, por lo que las aserciones de vínculos
  consultan SQL directo en lugar de depender de claves dict.

---

## 7. Validación ejecutada

### 7.1 Local (Windows)

| Comprobación | Comando | Resultado |
|---|---|---|
| Ruff lint | `python -m ruff check services/identity/ tests/test_identity_services.py tests_pg/test_identity_services_pg.py` | All checks passed |
| Ruff format | `python -m ruff format --check ...` | 8 files already formatted |
| MyPy | `python -m mypy` | Success: no issues found in 43 source files |
| Identidad SQLite | `pytest tests/test_identity_services.py` | 40 passed |
| Identidad SQLite + esquema | `pytest tests/test_identity_services.py tests/test_customer_identity_schema.py` | 72 passed |
| Identidad PostgreSQL | `pytest tests_pg/test_identity_services_pg.py` | 35 passed |
| Identidad PG + esquema/ops | `pytest tests_pg/test_identity_services_pg.py tests_pg/test_customer_identity_schema_pg.py tests_pg/test_customer_identity_operations_pg.py` | 47 passed |

### 7.2 Integral en CI (GitHub Actions) — APROBADA

- **Run:** [#48469840073](https://github.com/[USUARIO]/[REPO]/actions/runs/48469840073)
- **SHA evaluado:** `028e5009d830cb3321c1b6a5eaba398021438e09`
- **Evento:** `workflow_dispatch`
- **Resultado global:** **SUCCESS**

| Job | Estado |
|---|---|
| `test (3.12)` | success |
| `visual-tests` | success |
| `sonarqube_analysis` | success |

| Comprobación | Resultado |
|---|---|
| Ruff check | All checks passed |
| Ruff format | 267 files already formatted |
| MyPy incremental | 43 source files, no issues |
| PostgreSQL connectivity | SUCCESS |
| PostgreSQL 16 `tests_pg` | 209 passed, 82 warnings |
| Suite general secuencial (`tests/`, SQLite por defecto) | 2321 passed, 2 skipped, 108 warnings, 35 subtests |
| Guard `tests_pg` | SUCCESS |
| Guard tests general | SUCCESS |
| T4–T6 multi-tenant | 3 passed |
| Visual tests | 4 passed |
| SonarCloud | ANALYSIS SUCCESSFUL / EXECUTION SUCCESS |

Los 2 skips corresponden a la integración opcional de Gemini y a la cobertura pendiente del contrato SQLite de turnos seguros. La variante paralela y sus uploads se omitieron intencionalmente; se ejecutó la variante secuencial. Los warnings registrados no provocaron fallos.

No se reporta un conteo separado de SQLite en CI: la suite general incluye `tests/` sobre SQLite por defecto. La suite focalizada local reportó 40 pruebas de identidad aprobadas y 72 al incluir esquema.

---

## 8. Riesgos pendientes y notas

1. **A-06 (retención):** `ON DELETE CASCADE` sobre `business_id` sigue borrando evidencia
   y consentimientos al eliminar un comercio; política de retención sin decisión.
2. **A-10 (RLS):** el aislamiento multi-tenant se apoya en FKs y filtros de aplicación.
   RLS permanece fuera del alcance de Fase 2B.
3. **A-11 (índices):** migraciones PG usan `CREATE INDEX` no `CONCURRENTLY`; requiere
   ventana de mantenimiento en producción.
4. **Vinculación solo con teléfono verificado:** `verify_link` exige un canal `phone`
   verificado. Un cliente que solo verifica email no completa un vínculo verificado
   (comportamiento usado deliberadamente por R07). Si el producto requiere vinculación
   por email, debe definirse y probarse explícitamente.
5. **Helper `get_business_customer` + conexión PG cruda:** con conexión `psycopg` directa
   la fila es tupla y el helper devuelve claves numéricas. En producción (proxy) devuelve
   claves por nombre. No es un defecto de producción, pero conviene normalizar el helper
   para pruebas y evitar futuras dependencias frágiles.
6. **Unicidad de evidencia pendiente:** el índice único parcial
   `uq_contact_verifications_active` no incluye `customer_id`; dos clientes no pueden
   tener evidencia pendiente simultánea para el mismo canal/destino/comercio. Es una
   decisión de diseño vigente, no un defecto detectado en las regresiones.

---

## 9. Archivos tocados en esta revisión

- `services/identity/channels.py`
- `services/identity/registry.py`
- `services/identity/resolution.py`
- `tests/test_identity_services.py`
- `tests_pg/test_identity_services_pg.py`
- `pyproject.toml`
- `docs/audits/IDENTIDAD_CLIENTES_FASE2B.md` (este informe)

No se modificaron migraciones ni datos. No se tocaron archivos temporales del árbol de
trabajo (manuales, `ssm_*.json`, scripts sueltos).

---

## 10. Próximo paso

1. **Publicación:** completada. Los cambios están en `origin/feature/customer-identity-schema`.
2. **Validación integral:** completada y aprobada en el Run #48469840073 sobre el SHA `028e5009d830cb3321c1b6a5eaba398021438e09`.
3. Mantener A-06 (retención), A-10 (RLS), A-11 (índices), la vinculación solo con teléfono verificado y la unicidad de evidencia como asuntos pendientes antes de cualquier operación de producción.
4. No iniciar Fase 3 sin aprobación explícita.

---

**Estado Fase 2B.1: IMPLEMENTACIÓN Y CI INTEGRAL APROBADAS. NO AUTORIZADA PARA PRODUCCIÓN. FASE 3 NO INICIADA.**
