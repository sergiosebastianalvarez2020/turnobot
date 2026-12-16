# A-11.75 — Preparación de publicación controlada

> **⚠️ Advertencia de contexto histórico**
>
> Este informe refleja el estado del repositorio a fecha **15 de diciembre de 2026**. Los estados, ramas y SHA descritos corresponden a ese momento y pueden no reflejar el estado actual del repositorio. Posteriormente, los cambios de **PR #61** y **PR #62** se integraron en `main`. El SHA actual de `main` es **`a5e1fca34304930311322a25eb0bf399d224b959`**. Este documento se conserva como evidencia histórica; no debe usarse para validar el estado actual del código.

**Objetivo:** Preparar la validación CI Linux de los cambios de A-11.72, A-11.73 y A-11.74, sin commit, push, merge ni modificación de producción. Entregable: este informe. Queda pendiente autorización expresa para publicar.

**Fecha:** 2026-12-15
**Rama:** `feature/customer-identity-schema`
**HEAD:** `b5b70ff37f3e0dbb0d13f8985c9b9d7182aa9963`
**Local `main`:** `9aa667a922afd5ead8844574fdd6d460ec7f0985`
**`origin/main`:** `8348629` (no es ancestro de HEAD ni viceversa; merge-base = `9aa667a` = local `main`)
**Remote:** `origin https://github.com/[USUARIO]/[REPO].git`
**Estado de árbol:** worktree con cambios locales sin commit (tracked modificados + untracked). Ningún cambio staged.

---

## 1. Auditoría Git

### 1.1 Rama y HEAD

- Rama actual: `feature/customer-identity-schema`
- HEAD de trabajo: `b5b70ff` (`ci: allow A-11.46 live integration module skip when disposable PG env is absent`)
- `git status --porcelain=v1`: 16 tracked modificados (no staged), 32 untracked (incluidos 3 informes de auditoría de esta serie).

### 1.2 Cambios tracked (working tree vs HEAD `b5b70ff`)

| Archivo | Estado | Asociación |
|---|---|---|
| `pyproject.toml` | modificado | A-11.74 (`[tool.mypy].files`) |
| `routes/public.py` | modificado | A-11.72 (`reservation_success`) + identidad preexistente |
| `routes/register_public_api.py` | modificado | Identidad preexistente (4 rutas OTP) |
| `services/appointments.py` | modificado | Identidad preexistente (`create_appointment` resolución) |
| `services/identity/business_customers.py` | modificado | Identidad preexistente |
| `services/identity/channels.py` | modificado | Identidad preexistente |
| `services/identity/consent.py` | modificado | Identidad preexistente |
| `services/identity/registry.py` | modificado | Identidad preexistente |
| `services/whatsapp/flows.py` | modificado | Identidad preexistente (`authenticated_customer_id`) |
| `static/landing.js` | modificado | A-11.72 (bloqueo confirmButton + redirect) |
| `templates/landing.html` | modificado | A-11.72 (banner éxito) |
| `templates/reservar_wizard.html` | modificado | Identidad preexistente (caja OTP) |
| `tests/test_application_factory.py` | modificado | A-11.74 (contrato 182/143) |
| `tests/test_standalone_create_app.py` | modificado | A-11.74 (contrato 182/143) |
| `tests_pg/_helpers.py` | modificado | A-11.73 (guardia `_validate_test_pg_url`) |
| `tests_pg/test_helpers_security.py` | modificado | A-11.73 (pruebas de guardia) |

Ningún archivo staged (`git diff --cached --stat` vacío).

### 1.3 Cambios untracked (no versionados, no ignorados por `.gitignore`)

**Auditorías de esta serie:**
- `docs/audits/A1172_INTERFACE_E2E_CLOSURE.md`
- `docs/audits/A1173_ENVIRONMENT_AUTONOMY_CLOSURE.md`
- `docs/audits/A1174_CI_READINESS_AND_ROUTE_DIAGNOSTIC.md`

**Nuevos módulos de identidad (A-11.74 formateó dos):**
- `services/identity/delivery.py`
- `services/identity/verification.py`

**Herramientas de laboratorio (A-11.73):**
- `scripts/lab/postgresql_lab_common.ps1`
- `scripts/lab/postgresql_lab_start.ps1`
- `scripts/lab/postgresql_lab_status.ps1`
- `scripts/lab/postgresql_lab_stop.ps1`

**Artefactos locales / manuales / scripts de prueba (D - no publicar por defecto):**
- `MANUAL_COMERCIOS.md`, `manual_contenido.txt`, `manual_preliminar.md`, `plan_preparacion_visual.md`
- `build_manual.bat`, `build_manual.py`, `create_manual.py`, `init_test.py`, `iniciar_test.bat`, `run_test.py`
- `write_capturas.py`, `write_faq.py`, `write_manual.py`
- `config_test.py`, `filelist.txt`, `dashboard_check.txt`
- `docs/escribir_guia.py`, `docs/analyze_guia.py`, `docs/recrear_guia.py`, `docs/manuales/`

**Sensibles / laboratorio / SSM (E - excluir):**
- `.a1158_lab/` (datos de laboratorio descartable)
- `ssm_git_commands.json`, `ssm_git_config.json`, `ssm_git_config2.json`, `ssm_git_simple.json`, `ssm_logs.json`
- `logs/` (ignorado por `.gitignore`)
- `.env` (ignorado por `.gitignore`, no se modifica ni publica)

Ninguno de estos 32 untracked está tracked ni ignorado: `git add .` los incluiría todos, lo cual está prohibido sin selección explícita.

### 1.4 Archivos modificados por cada auditoría

**A-11.72 (Cierre interfaz E2E):**
- `static/landing.js`: elimina llamada a `updateStep4Summary()` inexistente en `showStep(4)`; `confirmButton` gobernado por `validateForm()`; calendario en `nextStep(2)` con guarda; redirect corregido a `/b/<slug>?reserva=ok`.
- `routes/public.py`: añade `reservation_success=request.args.get("reserva") == "ok"` en `business_index`. (El resto del archivo es identidad preexistente, ver 1.5.)
- `templates/landing.html`: banner de reserva confirmada cuando `reserva=ok`.
- `docs/audits/A1172_INTERFACE_E2E_CLOSURE.md`: informe.

**A-11.73 (Autonomía del entorno / guardia PG):**
- `tests_pg/_helpers.py`: guardia `_validate_test_pg_url` (hosts loopback, base `postgres`, bases descartables `turnobot_test_<hex>` / `turnobot_bootstrap_<hex>`, rechaza `production`, rechaza puerto `5432` en Windows, rechaza colisión con `DATABASE_URL` de `.env`, mensajes sin credenciales).
- `tests_pg/test_helpers_security.py`: 34 pruebas de la guardia.
- `scripts/lab/` (4 ps1): arranque/estado/detención idempotente del laboratorio PostgreSQL descartable.
- `docs/audits/A1173_ENVIRONMENT_AUTONOMY_CLOSURE.md`: informe.

**A-11.74 (Diagnóstico rutas y preparación CI):**
- `tests/test_application_factory.py`: contrato actualizado a 182 reglas / 143 endpoints; 4 endpoints OTP añadidos al conjunto canónico.
- `tests/test_standalone_create_app.py`: contrato actualizado a 182 / 143; docstring alineada.
- `pyproject.toml`: `[tool.mypy].files` ampliado con módulos y tests de identidad/OTP y los 2 tests de fábrica.
- `services/identity/delivery.py`, `services/identity/verification.py`: formateados con Ruff (nuevos, untracked).
- `docs/audits/A1174_CI_READINESS_AND_ROUTE_DIAGNOSTIC.md`: informe.

### 1.5 Cambios preexistentes (NO parte de A-11.72/73/74)

El worktree contiene cambios no commitados previos a esta serie, parte de la funcionalidad de identidad de clientes (A-11.x) ya desarrollada en rama:

- `routes/public.py`: `_identity_verification_enabled`, `public_verify_request`, `public_verify_confirm`, `_current_business_id`, `session["verified_identity"]`, `authenticated_customer_id`, parámetros `identity_verification_enabled` en plantillas. Solo la línea `reservation_success` es de A-11.72.
- `routes/register_public_api.py`: 4 reglas OTP (`/api/verify/request`, `/b/<slug>/api/verify/request`, `/api/verify/confirm`, `/b/<slug>/api/verify/confirm`).
- `services/appointments.py`: resolución de identidad en `create_appointment` y columna `customer_id`.
- `services/whatsapp/flows.py`: `authenticated_customer_id`.
- `templates/reservar_wizard.html`: caja OTP condicional.
- `services/identity/business_customers.py`, `channels.py`, `consent.py`, `registry.py` (modificados, cientos de líneas cada uno).

Riesgo: estos archivos están mezclados con los cambios de A-11.72/73/74 en el mismo worktree. `git add .` los arrastraría todos. Deben seleccionarse explícitamente por archivo.

### 1.6 Diferencias contra `main`

`git diff main --name-only` (working tree vs local `main` 9aa667a) incluye el conjunto completo de la rama `feature/customer-identity-schema` (commits entre `main` y HEAD, incluidos database, migrations, metricas, etc.) más los 16 archivos modificados en working tree. Los commits entre `main` (9aa667a) y HEAD (b5b70ff) ya están en rama y no son objeto de esta publicación controlada; solo los 16 working-tree cambios son candidatos.

### 1.7 Dependencias y riesgos

- `routes/public.py` depende de `services.identity.*` (delivery, verification, channels, consent, registry, business_customers) y `database.customer_identity`, ya presentes en rama.
- Los 4 tests nuevos de identidad/OTP (`test_public_otp_endpoints.py`, etc.) usan SQLite/mocks (`no_pg`) y no dependen de PostgreSQL.
- `tests_pg` requiere `TURNOBOT_PG_URL` apuntando a PostgreSQL 16 en CI (`localhost:5432/postgres`); en local se usó laboratorio 18.7 puerto 55439 (no se publica).
- `pyproject.toml` `[tool.mypy].files` es incremental: solo los módulos listados exigen anotaciones. Los nuevos módulos deben incluirse o mypy fallará en CI si se agregan sin listar.
- CI lints sobre `git ls-files -z '*.py'`: los archivos untracked no se validan hasta hacer `git add`. Riesgo de commit sin `git add` dejando archivos nuevos sin validar.
- `git diff main` muestra 17 errores Ruff preexistentes en archivos locales ajenos (no parte de esta tarea); no se modificaron.

---

## 2. Clasificación

### A. Correcciones funcionales de TurnoBot (publicar)

- `static/landing.js` — A-11.72 (confirmButton, calendario, redirect).
- `templates/landing.html` — A-11.72 (banner éxito).
- `services/identity/delivery.py` — A-11.74 (nuevo módulo, formateado).
- `services/identity/verification.py` — A-11.74 (nuevo módulo, formateado).

Nota sobre `routes/public.py`: solo la línea `reservation_success` es de A-11.72. El resto es identidad preexistente. Se propone publicar el archivo completo SOLO si se acepta llevar la parte preexistente; de lo contrario, separar la línea A-11.72 y dejar el archivo para una publicación separada de identidad.

### B. Tests y configuraciones compartidas del proyecto (publicar)

- `tests/test_application_factory.py` — A-11.74 (contrato 182/143).
- `tests/test_standalone_create_app.py` — A-11.74 (contrato 182/143).
- `tests_pg/_helpers.py` — A-11.73 (guardia PG).
- `tests_pg/test_helpers_security.py` — A-11.73 (pruebas de guardia).
- `pyproject.toml` — A-11.74 (`[tool.mypy].files`).

### C. Documentación técnica (publicar, opcional)

- `docs/audits/A1172_INTERFACE_E2E_CLOSURE.md`
- `docs/audits/A1173_ENVIRONMENT_AUTONOMY_CLOSURE.md`
- `docs/audits/A1174_CI_READINESS_AND_ROUTE_DIAGNOSTIC.md`
- `docs/audits/A1175_CONTROLLED_PUBLICATION_READINESS.md` (este informe)

### D. Configuraciones exclusivamente locales que NO deben publicarse (por defecto)

- `scripts/lab/` (4 ps1) — solo si se autoriza versionar herramientas de laboratorio.
- `MANUAL_COMERCIOS.md`, `manual_contenido.txt`, `manual_preliminar.md`, `plan_preparacion_visual.md`
- `build_manual.bat`, `build_manual.py`, `create_manual.py`, `init_test.py`, `iniciar_test.bat`, `run_test.py`, `write_capturas.py`, `write_faq.py`, `write_manual.py`
- `config_test.py`, `filelist.txt`, `dashboard_check.txt`
- `docs/escribir_guia.py`, `docs/analyze_guia.py`, `docs/recrear_guia.py`, `docs/manuales/`
- `.env` (ignorado, no se modifica ni publica).

### E. Archivos sensibles, secretos y datos de laboratorio que deben excluirse

- `.a1158_lab/` — laboratorio PostgreSQL descartable (datos de laboratorio).
- `ssm_git_commands.json`, `ssm_git_config.json`, `ssm_git_config2.json`, `ssm_git_simple.json`, `ssm_logs.json` — posible configuración/secreto SSM.
- `logs/` — ignorado por `.gitignore`.
- Ningún `.env` ni credencial se incluye.

---

## 3. Preparación CI

### 3.1 Workflow relevante

`.github/workflows/tests.yml`, job `test`:
- `runs-on: ubuntu-latest`, Python 3.12.
- Servicio `postgres:16-alpine`, `localhost:5432`, base `postgres`, usuario `postgres`, contraseña efímera (`POSTGRES_PASSWORD` en env del workflow).
- Pasos: checkout, setup Python, `pip install -r requirements.txt` + `requirements-dev.txt`, `postgresql-client`.
- `git ls-files -z '*.py' | xargs -0 python -m ruff check` (lint).
- `git ls-files -z '*.py' | xargs -0 python -m ruff format --check` (formato).
- `python -m mypy` (incremental, respeta `[tool.mypy].files`).
- Diagnóstico de conectividad PostgreSQL (`TURNOBOT_PG_URL=postgresql://postgres:...@localhost:5432/postgres`).
- `tests/test_metrics_business_pg.py` (A-11.55.4, `TURNOBOT_A11554_PG_URL`).
- `pytest tests_pg -v --tb=short --no-cov` con `TURNOBOT_PG_URL`; guardia contra `no tests ran`, `skipped`, `deselected`.
- Tests generales `pytest tests --ignore=tests/visual` (`-n 8` en push/PR; secuencial en `workflow_dispatch` con `parallel=false`).
- Guardía de skips vía JUnit XML (lista de skips permitidos).
- TestSesion T4-T6 (`if: always()`).
- Jobs `sonarqube_analysis` y `visual-tests` dependen de `test`.

### 3.2 Pruebas afectadas por A-11.72/73/74

- `tests/test_application_factory.py::FactoryContractTests::test_create_app_registers_expected_url_map` (182 reglas / 143 endpoints).
- `tests/test_standalone_create_app.py::StandaloneCreateAppTests::test_standalone_url_map_matches_contract` (182 / 143).
- `tests/test_public_otp_endpoints.py` (`no_pg`).
- `tests/test_identity_delivery_and_public.py` (`no_pg`).
- `tests/test_identity_multichannel_integration.py` (`no_pg`).
- `tests/test_identity_verification_flow.py` (`no_pg`).
- `tests_pg/test_helpers_security.py` (34, guardia PG).
- `tests_pg/` completo (224 con `PGTZ=UTC`, evidencia A-11.73).

### 3.3 Configuración PostgreSQL de CI

- Job CI usa `postgres:16-alpine` en `localhost:5432`, base `postgres`.
- `TURNOBOT_PG_URL=postgresql://postgres:${POSTGRES_PASSWORD}@localhost:5432/postgres`.
- La guardia `_validate_test_pg_url` acepta `localhost:5432` en Linux/CI (lo rechaza solo en Windows para proteger el servicio principal 5432 local).
- En local se validó contra laboratorio 18.7 puerto 55439 (no se publica; no es la URL de CI).
- Evitar `PGTZ` local no-UTC: en CI no se define, pero los tests de fecha usan UTC; documentar `PGTZ=UTC` para reproducción local.

### 3.4 Comandos propuestos para validación local (antes de publicar)

```powershell
# Lint y formato sobre los archivos modificados/nuevos de esta tarea
python -m ruff check routes/public.py routes/register_public_api.py services/appointments.py services/identity/delivery.py services/identity/verification.py services/whatsapp/flows.py static/landing.js templates/landing.html templates/reservar_wizard.html tests/test_application_factory.py tests/test_standalone_create_app.py tests_pg/_helpers.py tests_pg/test_helpers_security.py pyproject.toml
python -m ruff format --check <mismos archivos>
python -m mypy <mismos archivos .py>
# Pruebas focales sin PostgreSQL
pytest tests/test_application_factory.py tests/test_standalone_create_app.py tests/test_public_otp_endpoints.py tests/test_identity_delivery_and_public.py tests/test_identity_multichannel_integration.py tests/test_identity_verification_flow.py -q --tb=short --no-cov
# Guardia PostgreSQL (requiere TURNOBOT_PG_URL a laboratorio/CI)
pytest tests_pg/test_helpers_security.py -q --tb=short --no-cov
# Sin hacer git add . (arrastraría preexistentes y artefactos locales)
```

### 3.5 Commit propuesto (NO ejecutar sin autorización)

Seleccionar explícientemente por archivo, nunca `git add .`:

**Grupo A-11.72/73/74 (en alcance):**
`static/landing.js`, `templates/landing.html`, `tests/test_application_factory.py`, `tests/test_standalone_create_app.py`, `tests_pg/_helpers.py`, `tests_pg/test_helpers_security.py`, `pyproject.toml`, `services/identity/delivery.py`, `services/identity/verification.py`.

**`routes/public.py` (mezcla):** incluir solo si se acepta llevar también la parte de identidad preexistente (`_identity_verification_enabled`, `public_verify_request/confirm`, `authenticated_customer_id`); de lo contrario separar.

**Fuera de alcance de A-11.75 (preexistente, decisión separada):**
`routes/register_public_api.py`, `services/appointments.py`, `services/whatsapp/flows.py`, `templates/reservar_wizard.html`, `services/identity/business_customers.py`, `services/identity/channels.py`, `services/identity/consent.py`, `services/identity/registry.py`.

**Documentación (opcional):** los 4 `.md` de `docs/audits/`.

### 3.6 Cómo verificar el resultado de GitHub Actions

1. Hacer push autorizado de la rama seleccionada a `origin` (o PR contra `main`).
2. Ir a GitHub Actions → workflow `Tests`.
3. Verificar job `test`:
   - Lint (ruff check): OK.
   - Format check (ruff format --check): OK.
   - Type check (mypy): Success.
   - PostgreSQL connectivity diagnostic: OK.
   - Run PostgreSQL integration tests (tests_pg): 224 passed, 0 skipped, 0 deselected; guardia pasa.
   - Run general tests: sin `no tests ran`, sin `deselected`; skips solo de la lista permitida.
   - TestSesion T4-T6: 3 passed.
4. Descargar artifacts `junit-report` y `coverage-report` si se subieron.
5. Declarar suite integral aprobada SOLO con ejecución completa exitosa en GitHub Actions (Linux), no con resultados parciales locales.

---

## 4. Restricciones (respetadas)

- No incluir credenciales ni `.env` (`.env` ignorado, no modificado).
- No incluir datos de laboratorio (`.a1158_lab/`, laboratorio 18.7 puerto 55439 excluidos).
- No publicar configuraciones personales de Windows (scripts de usuario, `Path`, `%TEMP%` excluidos).
- No modificar producción (no AWS, no EC2, no `turnobot.service`, no base de producción).
- No hacer merge.
- No hacer commit ni push sin autorización expresa.

---

## 5. Listas exactas

### Archivos PROPUESTOS para publicar (alcance A-11.72/73/74)

1. `static/landing.js` (A)
2. `templates/landing.html` (A)
3. `services/identity/delivery.py` (A)
4. `services/identity/verification.py` (A)
5. `tests/test_application_factory.py` (B)
6. `tests/test_standalone_create_app.py` (B)
7. `tests_pg/_helpers.py` (B)
8. `tests_pg/test_helpers_security.py` (B)
9. `pyproject.toml` (B)
10. `docs/audits/A1172_INTERFACE_E2E_CLOSURE.md` (C, opcional)
11. `docs/audits/A1173_ENVIRONMENT_AUTONOMY_CLOSURE.md` (C, opcional)
12. `docs/audits/A1174_CI_READINESS_AND_ROUTE_DIAGNOSTIC.md` (C, opcional)
13. `docs/audits/A1175_CONTROLLED_PUBLICATION_READINESS.md` (C, este informe)

### `routes/public.py` — condicional (mezcla A-11.72 + identidad preexistente)

Incluir solo si se aprueba llevar también la parte de identidad preexistente. De lo contrario, excluir de A-11.75 y gestionar en publicación separada de identidad.

### Archivos EXCLUIDOS (no publicar en A-11.75)

**Preexistentes de identidad (fuera de alcance, decisión separada):**
- `routes/register_public_api.py`
- `services/appointments.py`
- `services/whatsapp/flows.py`
- `templates/reservar_wizard.html`
- `services/identity/business_customers.py`
- `services/identity/channels.py`
- `services/identity/consent.py`
- `services/identity/registry.py`

**Locales (D):**
- `scripts/lab/` (4 ps1) — salvo autorización expresa de versionar herramientas de laboratorio.
- `MANUAL_COMERCIOS.md`, `manual_contenido.txt`, `manual_preliminar.md`, `plan_preparacion_visual.md`
- `build_manual.bat`, `build_manual.py`, `create_manual.py`, `init_test.py`, `iniciar_test.bat`, `run_test.py`, `write_capturas.py`, `write_faq.py`, `write_manual.py`
- `config_test.py`, `filelist.txt`, `dashboard_check.txt`
- `docs/escribir_guia.py`, `docs/analyze_guia.py`, `docs/recrear_guia.py`, `docs/manuales/`
- `.env`

**Sensibles / laboratorio (E):**
- `.a1158_lab/`
- `ssm_git_commands.json`, `ssm_git_config.json`, `ssm_git_config2.json`, `ssm_git_simple.json`, `ssm_logs.json`
- `logs/`

---

## Estado

**Dictamen:** APTO CON OBSERVACIONES para preparar validación CI. La validación integral autoritativa es GitHub Actions en Linux; requiere commit/push autorizados y ejecución del workflow `tests.yml`.

**Siguiente paso:** esperar autorización expresa para seleccionar los archivos del grupo "PROPUESTOS para publicar", hacer commit y push, y ejecutar GitHub Actions. No se efectuará commit, push ni merge hasta recibir autorización.
