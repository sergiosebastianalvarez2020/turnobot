# A-11.81 — Auditoría Integral de Trabajo Pendiente y Publicabilidad Local

> **⚠️ Advertencia de contexto histórico**
>
> Este informe refleja el estado del repositorio a fecha **15 de diciembre de 2026**. Los estados, ramas y SHA descritos corresponden a ese momento y pueden no reflejar el estado actual del repositorio. Posteriormente, los cambios de **PR #61** y **PR #62** se integraron en `main`. El SHA actual de `main` es **`a5e1fca34304930311322a25eb0bf399d224b959`**. Este documento se conserva como evidencia histórica; no debe usarse para validar el estado actual del código.

**Repositorio:** `[RUTA_REPOSITORIO_LOCAL]`
**Rama de trabajo:** `feature/customer-identity-schema`
**Rama principal:** `main`
**Fecha de auditoría:** 2026-12-15
**Tipo:** Auditoría de solo lectura (diagnóstico, sin modificaciones)

---

## 1. Resumen Ejecutivo

El repositorio se encuentra en una etapa avanzada de implementación de la funcionalidad de identidad de clientes con verificación OTP (A-11.x). Todos los cambios principales del núcleo OTP y A-11.72 están ya commitados y sincronizados con el remoto en `feature/customer-identity-schema`. Sin embargo, existen 6 archivos modificados sin commitear y 4 archivos de pruebas focales OTP untracked que requieren decisión de publicación. Además, los 6 archivos sin commitear contienen cambios de identidad preexistentes entremezclados con integración funcional que requieren validación end-to-end con PostgreSQL antes de su publicación.

**Dictamen final: APTO CON OBSERVACIONES** para preparar publicación selectiva. La rama está lista para ejecutar CI Linux vía `workflow_dispatch`, pero los cambios locales pendientes requieren validación adicional antes de commitear.

---

## 2. Estado Git y SHAs Examinados

### 2.1 Ramas y SHAs

| Elemento | SHA | Descripción |
|---|---|---|
| HEAD local | `7179234c1bee6a748a91915135775095c8c8af95` | `feat: add OTP verification interface to reservation wizard` |
| `origin/feature/customer-identity-schema` | `7179234c1bee6a748a91915135775095c8c8af95` | Sincronizado con HEAD local |
| `origin/main` | `8348629e4b0308fd911ffbadcb4d751ef9569bbf` | `feat(A-11): identidad de clientes (010) + métricas aisladas + ventana 001–010 (#61)` |
| `main` (local) | `9aa667a922afd5ead8844574fdd6d460ec7f0985` | `fix: regenerate requirements-visual.lock with pip-tools (#60)` |
| Merge-base HEAD → origin/main | `9aa667a` | Local `main` es ancestro de HEAD |

### 2.2 Commits locales no publicados (sobre `feature/customer-identity-schema`)

La rama está **7 commits por delante** de `origin/main`. Todos están ya sincronizados con el remoto (`origin/feature/customer-identity-schema` = HEAD local):

| Orden | SHA | Mensaje | Grupo |
|---|---|---|---|
| 1 | `18c09e8` | fix(landing): resolver confirmButton deshabilitado y redirect 404 en reserva (A-11.72) | A-11.72 |
| 2 | `5873431` | test(pg): agregar guardia _validate_test_pg_url (A-11.73) | A-11.73 |
| 3 | `a1ce19f` | test(ci): actualizar contrato URL map a 182 reglas/143 endpoints (A-11.74) | A-11.74 |
| 4 | `ddcb6d7` | fix(ci): quitar referencias mypy a archivos no commiteados (A-11.77) | A-11.77 |
| 5 | `d516449` | feat: add OTP delivery and verification services (A-11.82) | A-11.82 |
| 6 | `c5ec845` | feat: publish A-11.72 frontend corrections | A-11.72 |
| 7 | `7179234` | feat: add OTP verification interface to reservation wizard | A-11.82 |

### 2.3 Working tree vs HEAD (sin commitear)

**6 archivos modificados, 0 staged:**

| # | Archivo | Líneas +/- | Tipo de cambio |
|---|---|---|---|
| 1 | `services/appointments.py` | 32 +, - | Integración de resolución de identidad en `create_appointment()` |
| 2 | `services/identity/business_customers.py` | 20 +, - | Ajustes de cursor PostgreSQL (RETURNING id) |
| 3 | `services/identity/channels.py` | 10 +, - | Ajustes de cursor PostgreSQL (RETURNING id) |
| 4 | `services/identity/consent.py` | 10 +, - | Ajustes de cursor PostgreSQL (RETURNING id) |
| 5 | `services/identity/registry.py` | 10 +, - | Ajustes de cursor PostgreSQL (RETURNING id) |
| 6 | `services/whatsapp/flows.py` | 1 + | Pasa `authenticated_customer_id` desde sesión |

### 2.4 Archivos untracked (32 entradas)

| Categoría | Archivos | Recomendación |
|---|---|---|
| Pruebas focales OTP | `tests/test_public_otp_endpoints.py`, `tests/test_identity_verification_flow.py`, `tests/test_identity_delivery_and_public.py`, `tests/test_identity_multichannel_integration.py` | Publicar (necesarias para CI) |
| Informes de auditoría | `docs/audits/A1179_*.md`, `A1180_*.md`, `A1181_*.md`, `A1184_*.md`, `A1185_*.md`, `A1189_*.md`, `A1172_*.md`, `A1173_*.md`, `A1174_*.md`, `A1175_*.md`, `A1176_*.md`, `DEVELOPMENT_ENVIRONMENT_AUTONOMY_AUDIT.md` | Publicar (documentación técnica) |
| Laboratorio / SSM | `.a1158_lab/`, `scripts/lab/`, `ssm_git_*.json`, `ssm_logs.json` | Excluir (sensibles / locales) |
| Manuales locales | `MANUAL_COMERCIOS.md`, `manual_*.txt`, `manual_*.md`, `plan_preparacion_visual.md` | Excluir (personales de Windows) |
| Scripts locales | `build_manual.bat`, `build_manual.py`, `create_manual.py`, `init_test.py`, `iniciar_test.bat`, `run_test.py`, `write_capturas.py`, `write_faq.py`, `write_manual.py`, `config_test.py`, `dashboard_check.txt`, `filelist.txt` | Excluir (locales de Windows) |
| Documentación scripts | `docs/escribir_guia.py`, `docs/analyze_guia.py`, `docs/recrear_guia.py`, `docs/manuales/` | Excluir (herramientas locales) |

### 2.5 Diferencia `origin/main` vs HEAD (trabajo publicado en rama)

12 archivos, 821 inserciones, 22 eliminaciones — todos ya publicados en `feature/customer-identity-schema`:

| Archivo | Cambios |
|---|---|
| `pyproject.toml` | +7 (mypy files) |
| `routes/public.py` | +175 (OTP, identidad, reservation_success) |
| `routes/register_public_api.py` | +25 (4 rutas OTP) |
| `services/identity/delivery.py` | +42 (nuevo) |
| `services/identity/verification.py` | +172 (nuevo) |
| `static/landing.js` | +209 (A-11.72 frontend) |
| `templates/landing.html` | +10 (banner éxito) |
| `templates/reservar_wizard.html` | +19 (cuadro OTP) |
| `tests/test_application_factory.py` | +8 (contrato 182/143) |
| `tests/test_standalone_create_app.py` | +6 (contrato 182/143) |
| `tests_pg/_helpers.py` | +95 (guardia PG) |
| `tests_pg/test_helpers_security.py` | +75 (pruebas guardia PG) |

### 2.6 Diferencia `main` (local) vs `origin/main`

El workflow `.github/workflows/tests.yml` difiere entre local y remoto:
- `actions/checkout@v4` → `v5`
- `actions/setup-python@v5` → `v6`
- `actions/upload-artifact@v4` → `v6`
- Añadido `sudo apt-get install --yes postgresql-client`
- Añadido step "Run A-11.55.4 SECURITY DEFINER tests"
- 7 skips adicionales permitidos en el guard de JUnit XML
- Cambios en sangría de pasos secuenciales (espacio extra al inicio de líneas)

---

## 3. Inventario de Trabajos Pendientes

| ID | Trabajo | Estado | Evidencia | Archivos involucrados | Prioridad | Bloqueo |
|----|---------|--------|-----------|----------------------|-----------|---------|
| A-11.72 | Correcciones frontend E2E (landing.js, banner, redirect) | TERMINADO Y PUBLICADO | commits `c5ec845`, `18c09e8`, `7179234` | `static/landing.js`, `templates/landing.html` | — | — |
| A-11.73 | Guardia PG `_validate_test_pg_url` + 34 pruebas | TERMINADO Y PUBLICADO | commit `5873431` | `tests_pg/_helpers.py`, `tests_pg/test_helpers_security.py` | — | — |
| A-11.74 | Contrato URL map 182/143 + mypy files | TERMINADO Y PUBLICADO | commit `a1ce19f` | `tests/test_application_factory.py`, `tests/test_standalone_create_app.py`, `pyproject.toml` | — | — |
| A-11.77 | Fix mypy referencias huérfanas | TERMINADO Y PUBLICADO | commit `ddcb6d7` | `pyproject.toml` | — | — |
| A-11.82 | Servicios OTP `delivery.py` + `verification.py` | TERMINADO Y PUBLICADO | commit `d516449` | `services/identity/delivery.py`, `services/identity/verification.py` | — | — |
| A-11.80 | Plan de publicación OTP + CI Linux | TERMINADO (documentación) | Informe A1180 | — | — | — |
| A-11.81 | Revisión final OTP publicación | TERMINADO (documentación) | Informe A1181 | — | — | — |
| A-11.84 | Auditoría integral cambios aprobados | TERMINADO (documentación) | Informe A1184 | — | — | — |
| A-11.85 | Consolidación final cambios aprobados | TERMINADO (documentación) | Informe A1185 | — | — | — |
| A-11.89 | CI Linux post-publicación | TERMINADO (documentación) | Informe A1189 | — | — | — |
| A-11.78/A-11.79 | Diagnóstico discrepancia URL map 178 vs 182 | TERMINADO (diagnóstico) | Informe A1179 | — | — | — |
| Cambios preexistentes identidad (6 archivos) | IMPLEMENTADO, FALTA VALIDAR | `git status --porcelain=v1` | `services/appointments.py`, `services/identity/business_customers.py`, `services/identity/channels.py`, `services/identity/consent.py`, `services/identity/registry.py`, `services/whatsapp/flows.py` | Media | Requiere validación e2e con PG |
| Pruebas focales OTP (4 archivos nuevos) | TERMINADO, NO PUBLICADO | Untracked | `tests/test_public_otp_endpoints.py`, `tests/test_identity_verification_flow.py`, `tests/test_identity_delivery_and_public.py`, `tests/test_identity_multichannel_integration.py` | Alta | Requieren commit para CI |
| CI workflow (local main vs origin/main) | TERMINADO (en origin/main) | `.github/workflows/tests.yml` | — | Baja | Solo documentación |
| Migraciones customer_identity | TERMINADO Y PUBLICADO | Commits en `b5b70ff..HEAD` | `migrations/032`, `033`, `034`, `migrations_pg/010`, `011`, `012` | — | — |

**Nota:** Ningún trabajo está considerado "terminado" solo porque exista un informe. Cada estado está contrastado con commits reales en Git y/o pruebas disponibles.

---

## 4. Estado de Funcionalidades del Producto

### 4.1 Reservas y calendario
- **Implementado:** `create_appointment()` en `services/appointments.py` con soporte para `authenticated_customer_id` y resolución de identidad.
- **Funciona según evidencia:** Pruebas A-11.72 con Playwright + PostgreSQL descartable confirmaron reservas con y sin identidad.
- **Incompleto:** Los 6 archivos modificados sin commitear incluyen cambios en `create_appointment()` que requieren validación e2e con PG.
- **Pruebas:** `tests/test_appointments.py`, `tests/test_resources_appointments.py`, `tests/test_reserva_anti_abuso.py`.
- **Falta para cerrar:** Validación end-to-end de la integración de identidad en `create_appointment()` con PG real.

### 4.2 Flujo público de reservas
- **Implementado:** `routes/public.py` con wizard, OTP flow, `reservation_success` banner, redirect corregido.
- **Funciona según evidencia:** A-11.72 demostró flujo completo con Playwright (201, customer_id persistido, aislamiento entre comercios).
- **Pruebas:** `tests/test_public_otp_endpoints.py`, `tests/test_registro_publico.py`, `tests/test_public_api_service_isolation.py`.
- **Falta para cerrar:** Nada — completo y publicado.

### 4.3 Identidad y verificación OTP de clientes
- **Implementado:** `services/identity/delivery.py` (deliver_otp), `services/identity/verification.py` (create_verification_challenge, verify_challenge_code), `routes/public.py` (public_verify_request/confirm), `routes/register_public_api.py` (4 rutas OTP).
- **Funciona según evidencia:** 7 pruebas focales pass (2 OTP endpoints + 5 verificación flujo). Contrato 182/143 cumplido.
- **Pruebas:** `tests/test_public_otp_endpoints.py`, `tests/test_identity_verification_flow.py`, `tests/test_identity_delivery_and_public.py`, `tests/test_identity_multichannel_integration.py`.
- **Falta para cerrar:** Los 4 archivos de pruebas focales están untracked y requieren commit.

### 4.4 Aislamiento multi-tenant
- **Implementado:** `application/tenant.py`, `business_settings.customer_identity_enabled`, `is_identity_enabled()`, validación de `business_id` en desafíos OTP.
- **Funciona según evidencia:** TestSesion T4-T6 (3 tests), pruebas de aislamiento A-11.72 con Playwright.
- **Pruebas:** `tests/test_multi_tenant_admin.py::TestSesion`, `tests/test_host_header_tenant.py`, `tests/test_public_api_service_isolation.py`.
- **Falta para cerrar:** Nada — completo.

### 4.5 Gestión de comercios
- **Implementado:** `business_settings`, `customer_identity_enabled` flag, provisioning.
- **Funciona según evidencia:** Pruebas de negocio en suite general.
- **Pruebas:** `tests/test_provision_business.py`, `tests/test_business_settings.py`.
- **Falta para cerrar:** Nada.

### 4.6 Servicios y horarios
- **Implementado:** `services/`, horarios semanales, disponibilidad.
- **Funciona según evidencia:** Suite general de pruebas.
- **Pruebas:** `tests/test_weekly_schedules.py`, `tests/test_appointments.py`.
- **Falta para cerrar:** Nada.

### 4.7 WhatsApp y webhooks
- **Implementado:** `services/whatsapp/flows.py` con `authenticated_customer_id` desde sesión (modificado local, no commiteado).
- **Funciona según evidencia:** Pruebas WhatsApp en suite general.
- **Incompleto:** El cambio en `services/whatsapp/flows.py` está modificado localmente sin commitear.
- **Pruebas:** `tests/test_whatsapp_meta.py`, `tests/test_whatsapp_phase3.py`, `tests/test_whatsapp_storage.py`.
- **Falta para cerrar:** Validación aislada del cambio `authenticated_customer_id`.

### 4.8 IA y proveedores
- **Implementado:** Multi-provider IA, router con fallback.
- **Funciona según evidencia:** Suite general, tests de IA.
- **Pruebas:** `tests/test_ai_*.py`.
- **Falta para cerrar:** Nada.

### 4.9 Fidelización
- **Implementado:** Programa de lealtad.
- **Funciona según evidencia:** `tests/test_loyalty.py`, `tests/test_loyalty_10_2_10_3.py`.
- **Falta para cerrar:** Nada.

### 4.10 Métricas y dashboard
- **Implementado:** A-11 métricas aisladas, pools comerciales, ventanas 001-010.
- **Funciona según evidencia:** Pruebas PG (224/224 en CI), `tests/test_metrics_*.py`.
- **Falta para cerrar:** Nada.

### 4.11 Identidad visual e imágenes
- **Implementado:** Branding, visual identity, uploads.
- **Funciona según evidencia:** Pruebas de identidad visual.
- **Pruebas:** `tests/test_visual_identity.py`, `tests/test_visual_identity_uploads.py`.
- **Falta para cerrar:** Nada.

### 4.12 Landing y experiencia móvil
- **Implementado:** Landing page, reservation wizard, experiencia móvil.
- **Funciona según evidencia:** A-11.72 con Playwright, pruebas visuales.
- **Pruebas:** `tests/test_turnogo_landing_wizard.py`, `tests/visual/`.
- **Falta para cerrar:** Nada.

### 4.13 Seguridad y protección antiabuso
- **Implementado:** `enforce_public_booking_abuse_checks()`, rate limiting, CSRF, HMAC-SHA256 para OTP.
- **Funciona según evidencia:** Pruebas de seguridad, auditorías R01-R10, SonarCloud.
- **Pruebas:** `tests/test_reserva_anti_abuso.py`, `tests/test_rate_limiting*.py`, `tests/test_security_*.py`.
- **Falta para cerrar:** Nada.

### 4.14 Base de datos y migraciones
- **Implementado:** Schema customer identity (migraciones 032-034, migrations_pg 010-012), hardening, advisory locks.
- **Funciona según evidencia:** Pruebas de migrador, schema live.
- **Pruebas:** `tests/test_migrator*.py`, `tests/test_postgres_schema.py`, `tests_pg/test_*.py`.
- **Falta para cerrar:** Nada.

### 4.15 Manuales y documentación
- **Implementado:** Auditorías técnicas A-11 (85+ informes), runbooks, guías.
- **Incompleto:** Manuales locales (MANUAL_COMERCIOS.md, etc.) no son parte del repositorio publicado.
- **Falta para cerrar:** Los manuales locales son documentación de entorno, no producto.

### 4.16 Instalación y autonomía del entorno de desarrollo
- **Implementado:** Scripts de laboratorio PostgreSQL (`.a1158_lab/`, `scripts/lab/`).
- **Incompleto:** Scripts locales de Windows con rutas personales (unidad de laboratorio local), no portables.
- **Falta para cerrar:** No son parte del producto publicado.

### 4.17 Pruebas E2E y Playwright
- **Implementado:** Visual tests con Chromium, Axe accessibility.
- **Funciona según evidencia:** A-11.72 demostró flujo E2E real.
- **Pruebas:** `tests/visual/`, `tests/test_accessibility_ui.py`.
- **Falta para cerrar:** Nada.

### 4.18 CI/CD y calidad de código
- **Implementado:** `.github/workflows/tests.yml` con ruff, mypy, pytest, PostgreSQL 16, SonarCloud, visual-tests.
- **Funciona según evidencia:** Workflow configurado, workflow_dispatch disponible.
- **Falta para cerrar:** Ejecutar workflow_dispatch para validar post-publicación.

### 4.19 Preparación operativa para producción
- **Implementado:** Runbooks, auditorías de producción (readonly), procedimientos de backup/restore.
- **Funciona según evidencia:** Documentación A-11 (runbooks, inspecciones producción).
- **Falta para cerrar:** Nada — documentación completa.

---

## 5. Cambios Locales no Publicados

### 5.1 Archivos modificados sin commitear (6 archivos)

Estos archivos contienen cambios de identidad preexistentes que NO forman parte de los commits publicados en `feature/customer-identity-schema`:

| Archivo | Cambio | ¿Mezclado con preexistente? | ¿Listo para commit independiente? |
|---|---|---|---|
| `services/appointments.py` | `authenticated_customer_id` param en `create_appointment()`, resolución de identidad, columna `customer_id` | SÍ — cambios funcionales + integración identidad | NO — requiere validación e2e con PG |
| `services/identity/business_customers.py` | Patrón cursor PostgreSQL (`cur = conn.execute(...)` + `lastrowid` fallback) | NO — ajuste técnico PG/SQLite | SÍ — commit técnico independiente |
| `services/identity/channels.py` | Patrón cursor PostgreSQL | NO — ajuste técnico PG/SQLite | SÍ — commit técnico independiente |
| `services/identity/consent.py` | Patrón cursor PostgreSQL | NO — ajuste técnico PG/SQLite | SÍ — commit técnico independiente |
| `services/identity/registry.py` | Patrón cursor PostgreSQL | NO — ajuste técnico PG/SQLite | SÍ — commit técnico independiente |
| `services/whatsapp/flows.py` | Pasa `authenticated_customer_id=session.get(...)` a `handle_flow_action()` | SÍ — integra con sesión OTP | NO — requiere validación aislada |

### 5.2 Archivos untracked nuevos (4 pruebas focales OTP)

| Archivo | ¿Commiteable? | ¿Requiere dependencias no publicadas? |
|---|---|---|
| `tests/test_public_otp_endpoints.py` | SÍ | No (no_pg, SQLite, mocks `deliver_otp`) |
| `tests/test_identity_verification_flow.py` | SÍ | No (no_pg, SQLite) |
| `tests/test_identity_delivery_and_public.py` | SÍ | No (no_pg, mocks `deliver_otp`) |
| `tests/test_identity_multichannel_integration.py` | SÍ | No (no_pg, SQLite) |

### 5.3 Archivos untracked de auditoría (documentación)

Todos los archivos `docs/audits/A*.md` son informativos y pueden publicarse como documentación técnica.

---

## 6. Matriz de Publicabilidad

### A. PUBLICABLE (completos, acotados, con pruebas satisfactorias)

| Archivo | Motivo | Dependencias | Tests que deben pasar | Puede ser commit independiente |
|---|---|---|---|---|
| `routes/public.py` | Publicado en `d516449` | `services.identity.*`, `database.customer_identity` | `tests/test_application_factory.py` | Ya publicado |
| `routes/register_public_api.py` | Publicado en `d516449` | `routes.public` | `tests/test_application_factory.py` | Ya publicado |
| `services/identity/delivery.py` | Publicado en `d516449` | Ninguna (solo stdlib) | `tests/test_identity_delivery_and_public.py` | Ya publicado |
| `services/identity/verification.py` | Publicado en `d516449` | `database.customer_identity`, `services.identity.business_customers`, `services.identity.channels` | `tests/test_identity_verification_flow.py` | Ya publicado |
| `static/landing.js` | Publicado en `c5ec845` | Templates | `node --check`, Playwright visual | Ya publicado |
| `templates/landing.html` | Baseline A-11.72 | `routes.public.py` (`reservation_success`) | Playwright E2E | Ya publicado |
| `templates/reservar_wizard.html` | Publicado en rama | `routes.public.py` | Playwright E2E | Ya publicado |
| `tests_pg/_helpers.py` | Publicado en `5873431` | Ninguna | `tests_pg/test_helpers_security.py` | Ya publicado |
| `tests_pg/test_helpers_security.py` | Publicado en `5873431` | `tests_pg/_helpers.py` | 34 pruebas guardia PG | Ya publicado |
| `tests/test_application_factory.py` | Publicado en `a1ce19f` | `routes.*` | Contrato 182/143 | Ya publicado |
| `tests/test_standalone_create_app.py` | Publicado en `a1ce19f` | `routes.*` | Contrato 182/143 | Ya publicado |
| `pyproject.toml` | Publicado en `a1ce19f` + fix `ddcb6d7` | Módulos listados en mypy files | `python -m mypy` | Ya publicado |
| `docs/audits/A*.md` | Documentación técnica | Ninguna | N/A | Sí |

### B. PUBLICABLE CONDICIONALMENTE (técnicamente completos, dependen de validación)

| Archivo | Motivo | Dependencias | Tests que deben pasar | Puede ser commit independiente |
|---|---|---|---|---|
| `services/identity/business_customers.py` | Ajuste cursor PG/SQLite | `database.customer_identity` | Pruebas suite general | Sí (técnico) |
| `services/identity/channels.py` | Ajuste cursor PG/SQLite | `database.customer_identity` | Pruebas suite general | Sí (técnico) |
| `services/identity/consent.py` | Ajuste cursor PG/SQLite | `database.customer_identity` | Pruebas suite general | Sí (técnico) |
| `services/identity/registry.py` | Ajuste cursor PG/SQLite | `database.customer_identity` | Pruebas suite general | Sí (técnico) |
| `services/appointments.py` | Integración identidad en `create_appointment()` | `database.customer_identity`, `services.identity.resolution` | Validación e2e con PG | NO — mezcla funcional + preexistente |
| `services/whatsapp/flows.py` | `authenticated_customer_id` desde sesión | `services.identity.*`, `session` | Validación aislada WhatsApp | NO — integra con sesión OTP |
| `tests/test_public_otp_endpoints.py` | 2 pruebas focales OTP | `routes.public`, `services.identity.delivery` | `tests/test_public_otp_endpoints.py` | Sí |
| `tests/test_identity_verification_flow.py` | 5 pruebas flujo verificación | `services.identity.verification` | `tests/test_identity_verification_flow.py` | Sí |
| `tests/test_identity_delivery_and_public.py` | 3 pruebas delivery | `services.identity.delivery` | `tests/test_identity_delivery_and_public.py` | Sí |
| `tests/test_identity_multichannel_integration.py` | Pruebas integración multicanal | `services.appointments`, `services.identity.*` | `tests/test_identity_multichannel_integration.py` | Sí |

### C. NO PUBLICABLE

Ningún cambio de código clasificado como no publicable. Todos los cambios de código están terminados técnicamente.

### D. EXCLUIR (configuraciones personales, credenciales, datos sensibles)

| Archivo/Directorio | Motivo | Riesgo si se publica |
|---|---|---|
| `.env` | Credenciales (gitignored) | Exposición de secretos |
| `.a1158_lab/` | Datos de laboratorio descartable | Datos de prueba locales |
| `scripts/lab/` | Scripts PostgreSQL con rutas de unidad local personales | Rutas absolutas de disco local, no portables |
| `ssm_git_commands.json`, `ssm_git_config.json`, `ssm_git_config2.json`, `ssm_git_simple.json`, `ssm_logs.json` | Posibles credenciales/configuración SSM | Exposición de configuración remota |
| `logs/` | Logs locales (gitignored) | Datos de ejecución |
| `MANUAL_COMERCIOS.md`, `manual_*.txt`, `manual_*.md`, `plan_preparacion_visual.md` | Manuales personales de Windows | Documentación de entorno, no producto |
| `build_manual.bat`, `build_manual.py`, `create_manual.py`, `init_test.py`, `iniciar_test.bat`, `run_test.py`, `write_capturas.py`, `write_faq.py`, `write_manual.py` | Scripts locales de prueba | Contienen rutas y credenciales de prueba locales |
| `config_test.py`, `dashboard_check.txt`, `filelist.txt` | Artefactos de prueba locales | Información de entorno local |
| `docs/escribir_guia.py`, `docs/analyze_guia.py`, `docs/recrear_guia.py`, `docs/manuales/` | Scripts de generación de documentación local | Herramientas de desarrollo personal |
| `.kilo/`, `.claude/`, `.opencode/` | Configuraciones de agentes IA (gitignored) | Configuración personal de herramientas |

---

## 7. Riesgos y Exclusiones

### 7.1 Riesgos identificados

| # | Riesgo | Severidad | Descripción | Mitigación |
|---|---|---|---|---|
| 1 | `services/appointments.py` sin validar e2e con PG | Alta | Cambio en `create_appointment()` con resolución de identidad puede afectar reservas existentes | Validar con PG antes de commitear |
| 2 | `services/whatsapp/flows.py` integra con sesión OTP | Media | Cambio pasa `authenticated_customer_id` desde sesión, puede afectar flujos WhatsApp existentes | Validar aislado antes de commitear |
| 3 | 4 archivos de pruebas focales OTP untracked | Alta | Sin ellos, CI Linux no valida el contrato 182/143 completo | Commit antes de ejecutar CI |
| 4 | `TURNOBOT_OTP_SECRET` y `TURNOBOT_WA_OTP_TEMPLATE` no definidas en CI local | Media | `verification.py` y `delivery.py` lanzan excepción si faltan | Configurar en secrets de GitHub o mockear en tests |
| 5 | Cambios preexistentes de identidad mezclados en `routes/public.py` | Media | Publicar `routes/public.py` arrastra cambios de identidad además de OTP | Documentar mezcla, publicar completo (decisión A-11.80/A-11.81) |

### 7.2 Exclusiones confirmadas (no publicar)

Se ha verificado que ninguno de los archivos excluidos en la categoría D aparece en los commits publicados ni en los archivos candidatos a commit. Todos los archivos publicados son código de producto o documentación técnica.

### 7.3 No se detectaron credenciales en archivos publicados

- `delivery.py` y `verification.py` usan `os.environ.get("TURNOBOT_WA_OTP_TEMPLATE")` y `os.environ.get("TURNOBOT_OTP_SECRET")` — solo nombres de variables, nunca valores.
- `ssm_*.json` están untracked y excluidos.
- `.env` está gitignored y no modificado.

---

## 8. Estado de CI y Pruebas

### 8.1 Workflow `.github/workflows/tests.yml`

Configurado para Linux (ubuntu-latest), Python 3.12, PostgreSQL 16 container.

**Pasos del job `test`:**
1. Lint (ruff check) — `git ls-files -z '*.py' | xargs -0 python -m ruff check`
2. Format check (ruff format --check)
3. Type check (mypy) — respeta `[tool.mypy].files`
4. PostgreSQL connectivity diagnostic
5. Run A-11.55.4 SECURITY DEFINER tests (`tests/test_metrics_business_pg.py`)
6. Run PostgreSQL integration tests (`tests_pg`)
7. Guard — tests_pg no skipped/deselected
8. Run general tests (secuencial o paralelo con -n 8)
9. Guard — no unexpected skips (7 skips arquitectónicos permitidos)
10. Run TestSesion T4-T6 (3 tests, `if: always()`)

**Jobs dependientes:**
- `sonarqube_analysis` — necesita `test` exitoso
- `visual-tests` — Playwright + Chromium

### 8.2 Resultados conocidos de CI

| Ejecución | Commit | Resultado | Detalle |
|-----------|--------|-----------|---------|
| #336 | `a1ce19f` | FALLO MyPy | `Cannot read file 'tests/test_identity_delivery_and_public.py'` — archivo no commiteado |
| #337 | `ddcb6d7` | 2 fallos tests | `tests/test_application_factory.py` y `tests/test_standalone_create_app.py`: `178 != 182` — 4 rutas OTP no publicadas en ese momento |
| Post-publicación (`d516449`, `c5ec845`, `7179234`) | `7179234` | Pendiente | Todos los commits OTP están en rama remota, CI no ejecutado aún post-publicación |

### 8.3 Contrato URL map 182/143

- **Base `b5b70ff`:** 178 reglas / 139 endpoints
- **Esperado en tests:** 182 reglas / 143 endpoints
- **Diferencia:** 4 reglas = 4 rutas OTP (`/api/verify/request`, `/b/<slug>/api/verify/request`, `/api/verify/confirm`, `/b/<slug>/api/verify/confirm`)
- **Estado actual:** Las 4 rutas están registradas en `routes/register_public_api.py` (commiteado en `d516449`), por lo que el contrato se cumple en la rama actual.

### 8.4 Pruebas focales OTP (untracked, requieren commit)

| Archivo | Pruebas | Marca | Motor |
|---|---|---|---|
| `tests/test_public_otp_endpoints.py` | 2 | `no_pg` | SQLite en-memory |
| `tests/test_identity_verification_flow.py` | 5 | `no_pg` | SQLite en-memory |
| `tests/test_identity_delivery_and_public.py` | 3 | `no_pg` | SQLite en-memory |
| `tests/test_identity_multichannel_integration.py` | N/A | `no_pg` | SQLite en-memory |

Total: 10 pruebas focales que validan el flujo OTP completo sin PostgreSQL.

---

## 9. Dependencias entre Trabajos

```
services/identity/delivery.py
  └── (ninguna dependencia de proyecto, solo stdlib + env vars)

services/identity/verification.py
  ├── database.customer_identity.is_identity_enabled() — PUBLICADO
  ├── services.identity.business_customers.IdentityNotEnabledError — PUBLICADO (modificado local)
  └── services.identity.channels.normalize_phone_e164() — PUBLICADO (modificado local)

routes/public.py
  ├── services.identity.delivery.deliver_otp() — PUBLICADO
  ├── services.identity.verification.create_verification_challenge/verify_challenge_code — PUBLICADO
  ├── services.identity.channels.add_channel/verify_channel — PUBLICADO (modificado local)
  ├── services.identity.consent.grant_consent/has_consent — PUBLICADO (modificado local)
  ├── services.identity.registry.create_customer/find_customer_by_verified_channel — PUBLICADO (modificado local)
  ├── database.customer_identity.is_identity_enabled — PUBLICADO
  └── application.tenant.get_current_business_id — PUBLICADO

routes/register_public_api.py
  └── routes.public.public_verify_request/public_verify_confirm — PUBLICADO

services/appointments.create_appointment()
  ├── database.customer_identity.is_identity_enabled — PUBLICADO
  └── services.identity.resolution.resolve_identity_for_booking — PUBLICADO

services/whatsapp/flows.handle_flow_action()
  └── session["authenticated_customer_id"] — depende de OTP flow completado
```

**Dependencia crítica:** `routes/public.py` y `routes/register_public_api.py` dependen de `services/identity/delivery.py` y `services/identity/verification.py` estando disponibles en el árbol git. Estos 4 archivos fueron commitados en `d516449` y ya están en la rama remota.

---

## 10. Plan de Cierre Priorizado

### 10.1 Correcciones imprescindibles antes de publicar

Ninguna — todos los cambios del núcleo OTP/A-11.72 están ya commitados y sincronizados con el remoto.

### 10.2 Pruebas necesarias

| Prueba | Comando | Motor | Bloqueante |
|---|---|---|---|
| Contrato URL map | `pytest tests/test_application_factory.py tests/test_standalone_create_app.py -q` | SQLite | Sí (182/143) |
| Pruebas focales OTP | `pytest tests/test_public_otp_endpoints.py tests/test_identity_verification_flow.py tests/test_identity_delivery_and_public.py -q` | SQLite | Sí |
| Lint y formato | `ruff check`, `ruff format --check` (archivos modificados) | N/A | Sí |
| MyPy | `python -m mypy` | N/A | Sí |
| Validación e2e `appointments.py` | Requiere PG | PostgreSQL | No (condicional) |
| Validación e2e `whatsapp/flows.py` | Requiere PG + sesión OTP | PostgreSQL | No (condicional) |

### 10.3 Cambios listo para commits independientes

**Grupo 1 — Ajustes técnicos cursor PG/SQLite (4 archivos):**
- `services/identity/business_customers.py`
- `services/identity/channels.py`
- `services/identity/consent.py`
- `services/identity/registry.py`

**Grupo 2 — Pruebas focales OTP (4 archivos):**
- `tests/test_public_otp_endpoints.py`
- `tests/test_identity_verification_flow.py`
- `tests/test_identity_delivery_and_public.py`
- `tests/test_identity_multichannel_integration.py`

**Grupo 3 — Cambios funcionales (requieren validación, 2 archivos):**
- `services/appointments.py` — NO commitear sin validación e2e con PG
- `services/whatsapp/flows.py` — NO commitear sin validación aislada

### 10.4 Cambios que deben mantenerse locales

Todos los archivos de categoría D (excluidos): `.a1158_lab/`, `scripts/lab/`, `ssm_*.json`, `logs/`, `.env`, manuales locales, scripts de prueba de Windows, configuraciones de agentes IA.

### 10.5 Documentación pendiente

Ninguna — todos los informes de auditoría A-11.x están creados y en el working tree (untracked, pueden publicarse como documentación).

### 10.6 Acciones que requieren autorización

1. Commit de los 4 archivos de ajustes técnicos PG/SQLite (grupo 1)
2. Commit de los 4 archivos de pruebas focales OTP (grupo 2)
3. Push de la rama `feature/customer-identity-schema` a origin (si hay nuevos commits)
4. Ejecutar `workflow_dispatch` en GitHub Actions para validar CI Linux
5. Validación e2e de `services/appointments.py` con PostgreSQL (grupo 3)
6. Merge a `main` (solo después de CI verde y validación e2e)

### 10.7 Próximas auditorías recomendadas

- Validación de regresión en `services/appointments.py` con reservas existentes
- Validación de aislamiento multi-tenant con OTP en escenarios de alto volumen
- Auditoría de SonarCloud post-CI
- Revisión de cobertura de código en tests focales OTP

---

## 11. Dictamen Final

**APTO CON OBSERVACIONES**

### Justificación

1. **El núcleo OTP/A-11.72 está completo y publicado:** Los 7 commits en `feature/customer-identity-schema` incluyen todos los archivos necesarios para el contrato 182/143, las 4 rutas OTP, los servicios `delivery.py`/`verification.py`, y las correcciones frontend A-11.72. La rama está sincronizada con el remoto.

2. **CI Linux puede ejecutarse:** El workflow `tests.yml` está configurado y listo para `workflow_dispatch` en la rama publicada.

3. **Cambios locales pendientes requieren decisión:** Los 6 archivos modificados sin commitear contienen cambios de identidad preexistentes. Los 4 ajustes de cursor PG/SQLite son técnicos y seguros para commitear. Los 2 archivos funcionales (`appointments.py`, `whatsapp/flows.py`) requieren validación e2e antes de commitear.

4. **4 pruebas focales OTP están untracked:** Requieren commit para que CI valide el flujo OTP completo sin PostgreSQL.

5. **No hay riesgos de credenciales:** Ningún archivo publicado contiene secretos, `.env`, o datos de laboratorio.

### Qué se puede publicar hoy

- La rama `feature/customer-identity-schema` ya está publicada en origin (commit `7179234`).
- Se puede ejecutar `workflow_dispatch` en GitHub Actions para validar CI Linux.
- Los 4 archivos de ajustes técnicos PG/SQLite pueden commitearse y publicarse como commit técnico independiente.
- Los 4 archivos de pruebas focales OTP pueden commitearse y publicarse.

### Qué no debe publicarse todavía

- `services/appointments.py` — requiere validación e2e con PostgreSQL antes de commitear.
- `services/whatsapp/flows.py` — requiere validación aislada antes de commitear.
- Todos los archivos de categoría D (laboratorio, SSM, manuales locales, scripts de Windows, configuraciones de agentes IA).
- `main` branch — sin modificar, sin merge.

### Los cinco próximos trabajos prioritarios

1. **Commit de los 4 ajustes técnicos PG/SQLite** (`business_customers.py`, `channels.py`, `consent.py`, `registry.py`) — commit independiente, bajo riesgo.
2. **Commit de los 4 pruebas focales OTP** (`test_public_otp_endpoints.py`, `test_identity_verification_flow.py`, `test_identity_delivery_and_public.py`, `test_identity_multichannel_integration.py`) — necesario para validación CI completa.
3. **Ejecutar `workflow_dispatch` en GitHub Actions** sobre `feature/customer-identity-schema` para validar CI Linux completo (ruff, mypy, tests_pg, tests generales, T4-T6).
4. **Validación e2e de `services/appointments.py` con PostgreSQL** — antes de considerar su publicación.
5. **Validación aislada de `services/whatsapp/flows.py`** — antes de considerar su publicación.

### Cambios locales que podrían perderse

Los 6 archivos modificados sin commitear y los 4 archivos de pruebas focales untracked existen solo en el working tree local. Si el working tree se pierde, estos cambios se perderían. Se recomienda commitear los grupos 1 y 2 lo antes posible.

### Dependencias con el trabajo A-11.80

El informe A-11.80 ("Preparación de publicación OTP y validación CI Linux") ya está completo y dictamina "APTO CON CORRECCIONES". Los cambios que A-11.80 identificaba como pendientes (los 2 archivos servicios OTP) ya fueron commitados en `d516449` y están publicados en la rama remota. No hay dependencias pendientes con A-11.80.

---

**Fin del informe. No se ha realizado commit, push, merge ni modificación de archivos durante esta auditoría. Esperando autorización expresa para proceder con cualquier publicación.**
