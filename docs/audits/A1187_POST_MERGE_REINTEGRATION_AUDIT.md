# A-11.87 — Preparación Segura de Reintegración Post-Merge PR #61

> **⚠️ Advertencia de contexto histórico**
>
> Este informe refleja el estado del repositorio a fecha **15 de diciembre de 2026**. Los estados, ramas y SHA descritos corresponden a ese momento y pueden no reflejar el estado actual del repositorio. Posteriormente, los cambios de **PR #61** y **PR #62** se integraron en `main`. El SHA actual de `main` es **`a5e1fca34304930311322a25eb0bf399d224b959`**. Este documento se conserva como evidencia histórica; no debe usarse para validar el estado actual del código.

**Repositorio:** `[RUTA_REPOSITORIO_LOCAL]`
**Fecha de auditoría:** 2026-12-15
**Tipo:** Auditoría de solo lectura (diagnóstico, sin modificaciones)
**Dictamen preliminar:** NO APTO PARA INTEGRACIÓN INMEDIATA — requiere resolución de divergencia de ramas y validación de superposición con PR #61

---

## FASE 1 — Protección: Estado Real del Repositorio

### 1.1 SHAs y ramas

| Elemento | SHA | Rama | Descripción |
|---|---|---|---|
| HEAD local | `f2eeee03fb21768ef98da47747563fb66d801977` | `feature/customer-identity-schema` | A-11.86 commit |
| `origin/feature/customer-identity-schema` | `f2eeee03fb21768ef98da47747563fb66d801977` | — | Sincronizado con HEAD local |
| `origin/main` | `8348629e4b0308fd911ffbadcb4d751ef9569bbf` | `main` | PR #61 merge commit |
| `main` (local) | `9aa667a922afd5ead8844574fdd6d460ec7f0985` | `main` | Base anterior a PR #61 |
| Merge-base (origin/main, HEAD) | `9aa667a922afd5ead8844574fdd6d460ec7f0985` | — | Local `main` es ancestro común |

### 1.2 Divergencia de ramas

| Medida | Valor | Interpretación |
|---|---|---|
| `origin/main..HEAD` | 39 commits | Commits en feature branch no en origin/main |
| `HEAD..origin/main` | 1 commit | Commit en origin/main no en feature branch (`8348629` = PR #61 merge) |
| `f2eeee0` ancestro de `origin/main` | NO | A-11.86 NO está en main |
| `origin/main` ancestro de `f2eeee0` | NO | PR #61 NO está en feature branch |
| Ramas divergentes | SÍ | Se separaron en `9aa667a` (local main) |

### 1.3 Archivos modificados (working tree vs HEAD)

4 archivos, 35 inserciones, 15 eliminaciones — todos son ajustes de cursor PostgreSQL:

| Archivo | Cambios | Tipo |
|---|---|---|
| `services/identity/business_customers.py` | 20 +, - | Cursor PG: `cur = conn.execute()` + `lastrowid` fallback |
| `services/identity/channels.py` | 10 +, - | Cursor PG: `cur = conn.execute()` + `lastrowid` fallback |
| `services/identity/consent.py` | 10 +, - | Cursor PG: `cur = conn.execute()` + `lastrowid` fallback |
| `services/identity/registry.py` | 10 +, - | Cursor PG: `cur = conn.execute()` + `lastrowid` fallback |

**Ningún archivo staged.** Los cambios están en working tree, sin commitear.

### 1.4 Archivos untracked (54 entradas)

| Categoría | Cantidad | Ejemplos | Recomendación |
|---|---|---|---|
| Informes de auditoría A-11 | 21 | `docs/audits/A11*.md` | Preservar (documentación técnica) |
| Pruebas focales OTP | 4 | `tests/test_identity_*.py`, `tests/test_public_otp_endpoints.py` | Preservar (necesarias para CI) |
| Documentación de usuario | 5 | `MANUAL_COMERCIOS.md`, `manual_*.txt/.md` | Preservar (locales, no publicar) |
| Scripts de prueba locales | 8 | `build_manual.bat`, `init_test.py`, `run_test.py`, etc. | Preservar (locales de Windows) |
| Laboratorio PostgreSQL | 1 | `.a1158_lab/` | Preservar (datos de laboratorio) |
| Scripts de laboratorio | 4 | `scripts/lab/postgresql_lab_*.ps1` | Preservar (rutas personales de Windows) |
| Configuración SSM | 5 | `ssm_git_*.json`, `ssm_logs.json` | **Excluir** (posibles credenciales) |
| Scripts de documentación | 3 | `docs/escribir_guia.py`, `docs/analyze_guide.py`, `docs/recrear_guia.py` | Preservar (herramientas locales) |
| Otros | 6 | `filelist.txt`, `dashboard_check.txt`, `temp.py`, `test_pg_connect*.py`, `write_*.py` | Preservar (locales) |
| Directorio manuales | 1 | `docs/manuales/` | Preservar |

**Ningún archivo debe eliminarse, moverse ni sobrescribirse.** Todos los untracked deben preservarse.

### 1.5 Diff origin/main → HEAD (publicado en rama, no en main)

14 archivos, 902 inserciones, 25 eliminaciones:

| Archivo | Líneas | Grupo |
|---|---|---|
| `pyproject.toml` | 7 + | Config mypy |
| `routes/public.py` | 179 +, - | OTP endpoints + reserva con identidad |
| `routes/register_public_api.py` | 25 + | 4 rutas OTP |
| `services/appointments.py` | 79 +, - | `authenticated_customer_id` en `create_appointment()` |
| `services/identity/delivery.py` | 42 + | Nuevo: `deliver_otp()` |
| `services/identity/verification.py` | 172 + | Nuevo: desafíos OTP |
| `services/whatsapp/flows.py` | 1 + | `authenticated_customer_id` de sesión |
| `static/landing.js` | 209 +, - | A-11.72 frontend |
| `templates/landing.html` | 10 + | Banner éxito |
| `templates/reservar_wizard.html` | 19 +, - | Cuadro OTP |
| `tests/test_application_factory.py` | 8 +, - | Contrato 182/143 |
| `tests/test_standalone_create_app.py` | 6 +, - | Contrato 182/143 |
| `tests_pg/_helpers.py` | 95 + | Guardia PG |
| `tests_pg/test_helpers_security.py` | 75 + | Pruebas guardia PG |

---

## FASE 2 — Auditoría de Historial: Los 39 Commits

### 2.1 Lista completa de commits (origin/main..HEAD)

| # | SHA | Mensaje | Archivos clave |
|---|---|---|---|
| 1 | `f2eeee0` | fix(identity): restore OTP booking association (A-11.86) | `services/whatsapp/flows.py` |
| 2 | `b32c477` | fix(identity): restore OTP booking association (A-11.86) | `routes/public.py`, `services/appointments.py` |
| 3 | `502101c` | fix(identity): align public booking with identity resolution | `routes/public.py`, `services/appointments.py` |
| 4 | `7179234` | feat: add OTP verification interface to reservation wizard | `templates/reservar_wizard.html` |
| 5 | `c5ec845` | feat: publish A-11.72 frontend corrections | `static/landing.js` |
| 6 | `d516449` | feat: add OTP delivery and verification services (A-11.82) | `routes/public.py`, `routes/register_public_api.py`, `services/identity/delivery.py`, `services/identity/verification.py` |
| 7 | `ddcb6d7` | fix(ci): quitar referencias mypy a archivos no commiteados (A-11.77) | `pyproject.toml` |
| 8 | `a1ce19f` | test(ci): actualizar contrato URL map a 182 reglas/143 endpoints (A-11.74) | `pyproject.toml`, `tests/test_application_factory.py`, `tests/test_standalone_create_app.py` |
| 9 | `5873431` | test(pg): agregar guardia _validate_test_pg_url (A-11.73) | `tests_pg/_helpers.py`, `tests_pg/test_helpers_security.py` |
| 10 | `18c09e8` | fix(landing): resolver confirmButton y redirect 404 (A-11.72) | `templates/landing.html` |
| 11 | `b5b70ff` | ci: allow A-11.46 live integration module skip | `.github/workflows/tests.yml` |
| 12 | `518b20d` | test: update URL map contract counts (178 → 139) | `tests/test_application_factory.py`, `tests/test_standalone_create_app.py` |
| 13 | `f37c478` | feat(metrics): A-11 isolated admin/business metrics pools | `database/metric_views.sql`, `database/metrics_admin.py`, `database/metrics_ro.py`, `database/migration_window.py`, `database/pg_migrator.py`, `database/pg_pool.py`, `routes/register_superadmin.py`, `routes/superadmin.py`, `scripts/migrate_pg.py`, `scripts/prepare_pg_migration_window.py`, `scripts/provision_metrics_admin_ro.sql`, `scripts/provision_metrics_business_ro.sql`, `scripts/revoke_temp_public.sql`, `scripts/run_metrics_ro.py`, `tests/test_a1146_integration_live.py`, `tests/test_host_header_tenant.py`, `tests/test_metrics_admin.py`, `tests/test_metrics_pool.py`, `tests/test_metrics_ro.py`, `tests/test_migration_window.py` |
| 14 | `ef458a2` | test(metrics): cover new business metrics lines | `tests/test_metrics_business_pg.py` |
| 15 | `b6060d5` | Run A-11.55.4 PostgreSQL checks in CI | `.github/workflows/tests.yml`, `tests/test_metrics_business_pg.py` |
| 16 | `bbbbf4b` | Fix PostgreSQL metrics integration fixture | `tests_pg/test_metrics_live.py` |
| 17 | `ca18d3b` | style(metrics): fix commercial pool spacing | `database/pg_pool.py` |
| 18 | `8691dc7` | fix(metrics): wire commercial PostgreSQL pool | `database/database.py`, `database/pg_pool.py` |
| 19 | `98755c7` | fix(metrics): harden PostgreSQL customer aggregates | `scripts/func_metricas_clientes_negocio.sql`, `services/metrics.py`, `tests/test_metrics_business_pg.py` |
| 20 | `bc76f7b` | fix(tests): correct UTF-8 replacement characters | `tests/test_appointment_idempotency_migration.py` |
| 21 | `e6deab5` | refactor(identity): complete A-11.42 and A-11.43 audit fixes | `database/migrator.py`, `database/pg_pool.py`, `services/identity/business_customers.py`, `services/identity/channels.py` |
| 22 | `8a35c25` | ci: migrate GitHub Actions to Node.js 24 compatible versions | `.github/workflows/tests.yml` |
| 23 | `72598d3` | test: isolate backup retention locks under xdist | `docs/audits/IDENTIDAD_CLIENTES_A1141_CI_LOCK_ISOLATION.md`, `tests/test_backup_retention.py` |
| 24 | `418d71a` | fix(identity): resolve SonarCloud findings A-11.38 | `services/identity/business_customers.py`, `services/identity/channels.py`, `services/identity/consent.py`, `services/identity/registry.py`, `services/identity/resolution.py` |
| 25 | `162beff` | test: improve migrator and SQL parser coverage | `tests/test_migrator_coverage.py` |
| 26 | `ef0b0eb` | test(identity): improve coverage and fix temporal consistency | `database/customer_identity.py` |
| 27 | `46e0378` | docs(audits): documentar identidad de clientes A-11 fases 1-27 | 30+ archivos de documentación |
| 28 | `2ddfdfb` | docs(audits): document A-11 phases 17-20 approvals | 3 archivos de documentación |
| 29 | `295ee59` | fix(identity): resolve channel compatibility across SQLite and PostgreSQL | `services/identity/channels.py` |
| 30 | `ab1603c` | docs: registrar CI integral aprobada de Fase 2B.1 | 2 archivos de documentación |
| 31 | `028e500` | docs: actualizar estado de Fase 2B y 2B.1 | 1 archivo de documentación |
| 32 | `a152283` | fix: endurecer servicios de identidad Fase 2B y regresiones R01-R10 | `services/identity/channels.py`, `services/identity/registry.py`, `services/identity/resolution.py`, `pyproject.toml` |
| 33 | `85af87b` | fix: Eliminar doble INSERT en servicios de identidad | `services/identity/business_customers.py`, `services/identity/consent.py` |
| 34 | `f085a76` | fix: Fase 2B security corrections (A-12 to A-19) | `services/identity/__init__.py`, `services/identity/business_customers.py`, `services/identity/channels.py`, `services/identity/consent.py`, `services/identity/registry.py`, `services/identity/resolution.py` |
| 35 | `92eacee` | fix: add phonenumbers to requirements.txt for CI | `requirements.txt` |
| 36 | `7f1c4b4` | feat: Phase 2B - Customer Identity Services | `services/identity/__init__.py`, `services/identity/business_customers.py`, `services/identity/channels.py`, `services/identity/consent.py`, `services/identity/registry.py`, `services/identity/resolution.py` |
| 37 | `3654dd4` | feat: customer identity configurable per business (Fase 2A) | `database/customer_identity.py`, `migrations/034_*.sql`, `migrations_pg/012_*.sql`, `tests/test_customer_identity_schema.py`, `tests_pg/test_customer_identity_enabled_pg.py` |
| 38 | `c7330d2` | feat: customer identity schema corrections A-01 to A-09 | `database/customer_identity.py`, `database/migrator.py`, `database/pg_pool.py`, `migrations/033_*.sql`, `migrations_pg/011_*.sql`, `pyproject.toml`, `tests/test_customer_identity_schema.py`, `tests_pg/test_*.py` |
| 39 | `acaaed0` | feat: add customer identity schema for phase 2A | `migrations/032_customer_identity.sql`, `migrations_pg/010_customer_identity.sql`, `pyproject.toml`, `tests/test_customer_identity_schema.py`, `tests_pg/test_*.py` |

### 2.2 ¿Qué está en PR #61 (origin/main @ 8348629)?

El commit de merge de PR #61 (`8348629`) contiene, según su mensaje:

- **Phase 2A Schema:** `migrations/032_customer_identity.sql`, `migrations_pg/010_customer_identity.sql`, `database/customer_identity.py`
- **Phase 2A Corrections (A-01 to A-09):** `migrations/033_*.sql`, `migrations_pg/011_*.sql`, `database/customer_identity.py`, `database/migrator.py`, `database/pg_pool.py`
- **Phase 2A Configurable per business:** `database/customer_identity.py`, `migrations/034_*.sql`, `migrations_pg/012_*.sql`, `business_settings.customer_identity_enabled`
- **Phase 2B Customer Identity Services:** `services/identity/__init__.py`, `services/identity/business_customers.py`, `services/identity/channels.py`, `services/identity/consent.py`, `services/identity/registry.py`, `services/identity/resolution.py`
- **Tests:** `tests/test_identity_services.py` (29 tests SQLite), `tests/test_customer_identity_schema.py`, `tests_pg/test_*.py`
- **Ruff, format, MyPy OK**

### 2.3 Superposición entre PR #61 y la feature branch

| Archivo | ¿En PR #61? | ¿En feature branch? | ¿Superposición? |
|---|---|---|---|
| `services/identity/business_customers.py` | SÍ (Phase 2B) | SÍ (commits 21, 24, 32, 33, 34, 36, 38, 39) | SÍ — mismo archivo, cambios en ambos |
| `services/identity/channels.py` | SÍ (Phase 2B) | SÍ (commits 21, 24, 29, 32, 34, 36, 38) | SÍ — mismo archivo, cambios en ambos |
| `services/identity/consent.py` | SÍ (Phase 2B) | SÍ (commits 24, 32, 33, 34, 36, 38) | SÍ — mismo archivo, cambios en ambos |
| `services/identity/registry.py` | SÍ (Phase 2B) | SÍ (commits 24, 32, 34, 36, 38) | SÍ — mismo archivo, cambios en ambos |
| `services/identity/resolution.py` | SÍ (Phase 2B) | SÍ (commits 24, 32, 34, 36) | SÍ — mismo archivo, cambios en ambos |
| `database/customer_identity.py` | SÍ (Phase 2A) | SÍ (commits 26, 37, 38, 39) | SÍ — mismo archivo, cambios en ambos |
| `database/pg_pool.py` | SÍ (Phase 2A/2B) | SÍ (commits 17, 21, 38) | SÍ — mismo archivo, cambios en ambos |
| `database/migrator.py` | SÍ (Phase 2A) | SÍ (commits 21, 38) | SÍ — mismo archivo, cambios en ambos |
| `routes/public.py` | NO | SÍ (commits 1, 2, 3, 6) | NO — exclusivo de feature branch |
| `routes/register_public_api.py` | NO | SÍ (commit 6) | NO — exclusivo de feature branch |
| `services/identity/delivery.py` | NO | SÍ (commit 6) | NO — exclusivo de feature branch |
| `services/identity/verification.py` | NO | SÍ (commit 6) | NO — exclusivo de feature branch |
| `services/appointments.py` | NO | SÍ (commits 1, 2, 3) | NO — exclusivo de feature branch |
| `services/whatsapp/flows.py` | NO | SÍ (commits 1, 2) | NO — exclusivo de feature branch |
| `static/landing.js` | NO | SÍ (commits 4, 5) | NO — exclusivo de feature branch |
| `templates/landing.html` | NO | SÍ (commit 10) | NO — exclusivo de feature branch |
| `templates/reservar_wizard.html` | NO | SÍ (commit 4) | NO — exclusivo de feature branch |
| `pyproject.toml` | SÍ (commits 37, 38, 39) | SÍ (commits 7, 8, 32) | SÍ — mismo archivo, cambios en ambos |
| `.github/workflows/tests.yml` | NO | SÍ (commits 11, 22) | NO — exclusivo de feature branch |
| `tests/test_application_factory.py` | NO | SÍ (commits 8, 12) | NO — exclusivo de feature branch |
| `tests/test_standalone_create_app.py` | NO | SÍ (commits 8, 12) | NO — exclusivo de feature branch |
| `tests_pg/_helpers.py` | NO | SÍ (commit 9) | NO — exclusivo de feature branch |
| `tests_pg/test_helpers_security.py` | NO | SÍ (commit 9) | NO — exclusivo de feature branch |

### 2.4 Commits realmente exclusivos de A-11.72 a A-11.86

Los commits que NO están representados en PR #61 (trabajo nuevo de la feature branch):

| SHA | Mensaje | Naturaleza |
|---|---|---|
| `f2eeee0` | fix(identity): restore OTP booking association (A-11.86) | Exclusivo |
| `b32c477` | fix(identity): restore OTP booking association (A-11.86) | Exclusivo |
| `502101c` | fix(identity): align public booking with identity resolution | Exclusivo |
| `7179234` | feat: add OTP verification interface to reservation wizard | Exclusivo |
| `c5ec845` | feat: publish A-11.72 frontend corrections | Exclusivo |
| `d516449` | feat: add OTP delivery and verification services (A-11.82) | Exclusivo |
| `ddcb6d7` | fix(ci): quitar referencias mypy a archivos no commiteados (A-11.77) | Exclusivo |
| `a1ce19f` | test(ci): actualizar contrato URL map a 182 reglas/143 endpoints (A-11.74) | Exclusivo |
| `5873431` | test(pg): agregar guardia _validate_test_pg_url (A-11.73) | Exclusivo |
| `18c09e8` | fix(landing): resolver confirmButton y redirect 404 (A-11.72) | Exclusivo |
| `b5b70ff` | ci: allow A-11.46 live integration module skip | Exclusivo |
| `518b20d` | test: update URL map contract counts (178 → 139) | Exclusivo |

Los commits 13-39 (métricas, servicios de identidad Phase 2B, documentación) tienen superposición significativa con PR #61.

### 2.5 Modificaciones posteriores al merge de PR #61

El commit `8348629` (PR #61) es el único commit en `HEAD..origin/main`. Todos los 39 commits de `origin/main..HEAD` son posteriores al punto de divergencia (`9aa667a`) y no están en `origin/main`. PR #61 se mergeó en paralelo al desarrollo de la feature branch.

---

## FASE 3 — Cuatro Archivos PostgreSQL: Análisis de Compatibilidad

### 3.1 Cambios locales (working tree, sin commitear)

Todos los 4 archivos tienen el mismo patrón de cambio: reemplazo de `row = conn.execute(...).fetchone()` por `cur = conn.execute(...)` seguido de `row = cur.fetchone()` con fallback a `cur.lastrowid` cuando `row is None`.

#### `services/identity/business_customers.py`

**Líneas 114-130** (`create_provisional_link`, INSERT con RETURNING id):
```python
# Antes:
row = conn.execute(
    f"INSERT ... RETURNING id",
    (...),
).fetchone()
if row is None:
    raise BusinessCustomerError("No se pudo crear el vínculo provisional")
return int(row[0])

# Después:
cur = conn.execute(
    f"INSERT ... RETURNING id",
    (...),
)
row = cur.fetchone()
if row is None:
    last_id = getattr(cur, "lastrowid", None)
    if last_id is None:
        raise BusinessCustomerError("No se pudo crear el vínculo provisional")
    return int(last_id)
return int(row[0])
```

**Líneas 247-263** (`_insert_verified_link`, mismo patrón): idéntico cambio.

#### `services/identity/channels.py`

**Líneas 161-186** (`add_channel`, INSERT con RETURNING id): mismo patrón.

#### `services/identity/consent.py`

**Líneas 117-131** (`grant_consent`, INSERT con RETURNING id): mismo patrón.

#### `services/identity/registry.py`

**Líneas 90-103** (`create_customer`, INSERT con RETURNING id): mismo patrón.

### 3.2 Análisis de compatibilidad

| Aspecto | Evaluación |
|---|---|
| **SQLite** | `conn.execute()` devuelve un cursor SQLite. `cursor.lastrowid` funciona correctamente para INSERT. El fallback a `lastrowid` es válido y necesario porque `RETURNING id` no es soportado en versiones antiguas de SQLite. |
| **PostgreSQL** | `conn.execute()` con `RETURNING id` devuelve filas. `cur.fetchone()` obtiene la fila. `cur.lastrowid` no es estándar en psycopg pero `getattr(cur, "lastrowid", None)` devuelve `None` de forma segura, por lo que el código toma `int(row[0])`. Correcto. |
| **PgConnectionProxy** | El proxy implementa `execute()` y `fetchone()` de forma compatible con psycopg. El patrón `cur.fetchone()` con fallback a `lastrowid` es seguro. |
| **Uso de `RETURNING id`** | Soportado en PostgreSQL 9.5+. En SQLite, `RETURNING` es soportado desde versión 3.35.0 (2021). Si se usa SQLite más antiguo, `RETURNING` fallaría, pero el código ya tiene el fallback a `lastrowid`. |
| **Ausencia de regresiones** | El cambio es estrictamente aditivo: se añade un fallback cuando `fetchone()` devuelve `None`. No se elimina funcionalidad existente. |

### 3.3 Tests específicos y cobertura

Tests que cubren estos archivos:
- `tests/test_identity_services.py` — 29 tests SQLite para servicios de identidad
- `tests/test_customer_identity_schema.py` — tests de schema
- `tests_pg/test_identity_services_pg.py` — tests PostgreSQL para servicios de identidad
- `tests_pg/test_customer_identity_operations_pg.py` — operaciones PG
- `tests_pg/test_customer_identity_schema_pg.py` — schema PG
- `tests/test_pg_pool_hardening.py` — hardening del pool PG

Todos estos tests están **commiteados** en la rama y en PR #61. Los cambios locales no están cubiertos por tests adicionales específicos.

### 3.4 Conclusión FASE 3

Los 4 archivos tienen cambios técnicos de compatibilidad PostgreSQL que son:
- **Seguros:** Patrón de fallback `lastrowid` cuando `fetchone()` devuelve `None`
- **Correctos:** Manejan tanto SQLite como PostgreSQL correctamente
- **No regresivos:** No eliminan funcionalidad existente
- **Ya parcialmente en PR #61:** Los archivos base ya están en main vía PR #61; los cambios locales son refinamientos adicionales

---

## FASE 4 — Estrategia de Integración

### 4.1 Qué cambios deben integrarse

**Cambios exclusivos de la feature branch (NO en PR #61):**

| Grupo | Archivos | Commits | Prioridad |
|---|---|---|---|
| A-11.72 Frontend | `static/landing.js`, `templates/landing.html`, `templates/reservar_wizard.html` | `c5ec845`, `7179234`, `18c09e8` | Alta |
| A-11.73 Guardia PG | `tests_pg/_helpers.py`, `tests_pg/test_helpers_security.py` | `5873431` | Alta |
| A-11.74 Contrato URL map | `tests/test_application_factory.py`, `tests/test_standalone_create_app.py`, `pyproject.toml` | `a1ce19f`, `518b20d` | Alta |
| A-11.77 Fix mypy | `pyproject.toml` | `ddcb6d7` | Alta |
| A-11.82 Servicios OTP | `routes/public.py`, `routes/register_public_api.py`, `services/identity/delivery.py`, `services/identity/verification.py` | `d516449` | Crítica |
| A-11.86 Asociación OTP-reserva | `services/whatsapp/flows.py`, `routes/public.py`, `services/appointments.py` | `f2eeee0`, `b32c477`, `502101c` | Crítica |
| CI workflow | `.github/workflows/tests.yml` | `b5b70ff`, `8a35c25` | Media |

**Cambios ya en PR #61 (superposición, pueden descartarse para cherry-pick):**

| Grupo | Archivos | Commits feature branch | Estado en PR #61 |
|---|---|---|---|
| Phase 2A Schema | `database/customer_identity.py`, migraciones | `acaaed0`, `c7330d2`, `3654dd4` | Ya en main |
| Phase 2B Servicios | `services/identity/*.py` | `7f1c4b4`, `f085a76`, `85af87b`, `a152283`, `295ee59`, `418d71a`, `e6deab5` | Ya en main |
| Métricas A-11 | `database/metric_views.sql`, `services/metrics.py`, etc. | `f37c478`, `ef458a2`, `b6060d5`, etc. | Ya en main |
| Documentación | `docs/audits/IDENTIDAD_CLIENTES_*.md` | `46e0378`, `2ddfdfb`, `ab1603c`, `028e500` | Ya en main |

### 4.2 Qué cambios ya están en main

PR #61 (`8348629`) ya contiene:
- Schema de identidad de clientes (migraciones 032, 033, 034)
- Servicios de identidad Phase 2B (registry, channels, business_customers, consent, resolution)
- `business_settings.customer_identity_enabled` flag
- `database/customer_identity.py` con helpers (`is_identity_enabled`, etc.)
- Tests de identidad (29 tests SQLite + tests PG)
- Infraestructura de métricas aisladas
- Workflow CI con PostgreSQL checks

### 4.3 Commits que pueden descartarse para cherry-pick

Los commits 13-39 (métricas, servicios de identidad Phase 2B, documentación) tienen superposición con PR #61. Al hacer cherry-pick o merge de la feature branch en main, estos archivos ya existen en main con versiones potencialmente diferentes. Se debe usar una estrategia de merge (no cherry-pick individual) para preservar el historial completo y permitir que Git resuelva conflictos.

### 4.4 Cambios que necesitan cherry-pick o rama de integración

**Opción A: Merge completo de la feature branch en main**
- Ventaja: Preserva todo el historial de 39 commits
- Desventaja: Puede traer cambios duplicados con PR #61 para archivos de identidad y métricas
- Riesgo: Conflictos en `services/identity/*.py`, `database/customer_identity.py`, `database/pg_pool.py`, `pyproject.toml`

**Opción B: Cherry-pick selectivo de commits exclusivos**
- Commits a cherry-pick: `f2eeee0`, `b32c477`, `502101c`, `7179234`, `c5ec845`, `d516449`, `ddcb6d7`, `a1ce19f`, `5873431`, `18c09e8`, `b5b70ff`, `518b20d`
- Ventaja: Evita duplicación con PR #61
- Desventaja: Los commits dependen unos de otros (historial lineal roto); `routes/public.py` y `services/appointments.py` se modifican en múltiples commits
- Riesgo: Conflictos en archivos que ya tienen cambios en PR #61

**Opción C: Rama de integración temporal**
- Crear rama desde `origin/main`
- Hacer merge de `feature/customer-identity-schema` en la rama de integración
- Resolver conflictos en la rama de integración
- Validar CI en la rama de integración
- Luego mergear a `main`

### 4.5 Conflictos potenciales

| Archivo | Cambios en PR #61 | Cambios en feature branch | Tipo de conflicto |
|---|---|---|---|
| `services/identity/business_customers.py` | Phase 2B base | Commits 21, 24, 32, 33, 34, 33, 34, 36, 38 + cambios locales cursor PG | **Alto** — mismo archivo, modificaciones en ambas ramas |
| `services/identity/channels.py` | Phase 2B base | Commits 21, 24, 29, 32, 34, 36, 38 + cambios locales cursor PG | **Alto** |
| `services/identity/consent.py` | Phase 2B base | Commits 24, 32, 33, 34, 36, 38 + cambios locales cursor PG | **Alto** |
| `services/identity/registry.py` | Phase 2B base | Commits 24, 32, 34, 36, 38 + cambios locales cursor PG | **Alto** |
| `database/customer_identity.py` | Phase 2A base | Commits 26, 37, 38, 39 | **Medio** — posible superposición en helpers |
| `database/pg_pool.py` | Phase 2A/2B base | Commits 17, 21, 38 | **Medio** |
| `pyproject.toml` | Commits 37, 38, 39 | Commits 7, 8, 32 | **Medio** — mypy files y configuración |
| `routes/public.py` | No existe en PR #61 | Commits 1, 2, 3, 6 | **Ninguno** — archivo nuevo en feature branch |
| `services/identity/delivery.py` | No existe en PR #61 | Commit 6 | **Ninguno** — archivo nuevo |
| `services/identity/verification.py` | No existe en PR #61 | Commit 6 | **Ninguno** — archivo nuevo |

### 4.6 Los 4 archivos de identidad pendientes (working tree)

Los cambios locales no commiteados en los 4 archivos de identidad son **refinamientos de compatibilidad PostgreSQL** (patrón cursor PG con `lastrowid` fallback). Estos cambios:

1. **No están en PR #61** (PR #61 tiene la versión base sin el fallback `lastrowid`)
2. **No están en HEAD de la feature branch** (son cambios locales sin commitear)
3. **Deben commitearse antes de cualquier integración** para no perderlos
4. **Son de bajo riesgo** — patrón de fallback aditivo, sin regresiones

---

## Entregable: Dictamen Final

**NO APTO PARA INTEGRACIÓN INMEDIATA**

### Justificación

1. **Ramas divergentes:** `origin/main` (PR #61) y `feature/customer-identity-schema` tienen ancestros comunes diferentes. Las ramas se separaron en `9aa667a` (local main). No es un simple fast-forward.

2. **Superposición significativa:** 13 de los 39 commits de la feature branch tocan archivos que ya fueron modificados en PR #61 (`services/identity/*.py`, `database/customer_identity.py`, `database/pg_pool.py`, `pyproject.toml`). Un merge directo generaría conflictos que requieren resolución manual.

3. **Cambios locales no commiteados:** Los 4 archivos de identidad tienen cambios de cursor PostgreSQL en el working tree que no están en ningún commit. Estos cambios deben preservarse antes de cualquier operación de integración.

4. **Archivos untracked:** 54 archivos untracked incluyen pruebas focales OTP, informes de auditoría, scripts locales y posibles credenciales SSM. Ninguno debe perderse ni incluirse sin revisión.

### Procedimiento Recomendado (requiere autorización)

1. **Commitear los 4 archivos de identidad pendientes** como un commit técnico separado (ajustes cursor PG/SQLite) — bajo riesgo, patrón de fallback aditivo.

2. **Crear una rama de integración temporal** desde `origin/main`:
   ```bash
   git checkout -b integrate/a-11-reintegration origin/main
   ```

3. **Hacer merge de la feature branch** en la rama de integración:
   ```bash
   git merge feature/customer-identity-schema
   ```
   Resolver conflictos en `services/identity/*.py`, `database/customer_identity.py`, `database/pg_pool.py`, `pyproject.toml`.

4. **Ejecutar CI completo** en la rama de integración (ruff, mypy, pytest, tests_pg, visual-tests).

5. **Validar que no haya regresiones** en los servicios de identidad ya presentes en PR #61.

6. **Mergear la rama de integración a main** solo después de CI verde y autorización expresa.

### Archivos que NO deben perderse

- Los 4 archivos de identidad modificados localmente (cursor PG)
- Los 4 archivos de pruebas focales OTP untracked
- Los 21 informes de auditoría A-11 untracked
- Los archivos de laboratorio `.a1158_lab/` y `scripts/lab/` (para referencia futura)

### Próximos pasos pendientes de autorización

1. Commit de los 4 archivos de identidad pendientes
2. Creación de rama de integración
3. Merge y resolución de conflictos
4. Ejecución de CI en rama de integración
5. Merge a `main` (no se ha hecho ni se hará sin autorización expresa)

**No se ha realizado commit, push, merge, rebase, cherry-pick, reset, stash ni se han modificado archivos durante esta auditoría.**
