# A-11.74 — Diagnóstico de contrato de rutas, lentitud local y preparación CI

- Fecha: 2026-12-15
- Rama: `feature/customer-identity-schema`
- HEAD: `b5b70ff37f3e0dbb0d13f8985c9b9d7182aa9963`
- Estado Git: worktree con cambios locales preexistentes, de A-11.72/A-11.73 y de esta tarea; sin commit/push/merge.
- Alcance: diagnóstico del fallo 182 vs 178 reglas, análisis de lentitud de la suite en Windows, revisión de preparación para CI Linux y ajustes mínimos relacionados.

## Dictamen

**APTO CON OBSERVACIONES**

- El fallo del contrato de rutas quedó explicado y corregido: las cuatro rutas OTP nuevas de A-11.72 están efectivamente registradas y el contrato estaba desactualizado en 4 reglas y 4 endpoints.
- Las validaciones focales locales posteriores quedaron en verde: 26 tests + 4 subtests, 34 tests de guardia PostgreSQL y controles Ruff/MyPy dirigidos.
- Observación 1: no se ejecutó GitHub Actions ni la suite integral Linux porque la tarea prohíbe commit/push sin autorización; no existe URL de ejecución CI para este worktree.
- Observación 2: la suite general completa en Windows no completó dentro de los tiempos de corte. La evidencia muestra lentitud distribuida con costosos `setUp` por test, no un único fallo funcional aislado.
- Observación 3: Ruff global conserva 17 errores preexistentes en archivos locales ajenos; los archivos relacionados con esta tarea pasan Ruff check, Ruff format y MyPy.

## 1. Diagnóstico del contrato de rutas (178 → 182)

### Fallo reproducido

`tests/test_application_factory.py::FactoryContractTests::test_create_app_registers_expected_url_map` fallaba en `tests/test_application_factory.py:106`:

```text
AssertionError: 182 != 178
```

`tests/test_standalone_create_app.py::StandaloneCreateAppTests::test_standalone_url_map_matches_contract` fallaba en la misma condición:

```text
AssertionError: 182 != 178
```

### Causa

El árbol de trabajo contiene los cambios de interfaz/identidad de A-11.72. En `routes/register_public_api.py` se registran cuatro reglas POST nuevas:

| Ruta | Endpoint | Métodos efectivos |
|---|---|---|
| `/api/verify/request` | `public_verify_request` | `OPTIONS`, `POST` |
| `/b/<slug>/api/verify/request` | `business_public_verify_request` | `OPTIONS`, `POST` |
| `/api/verify/confirm` | `public_verify_confirm` | `OPTIONS`, `POST` |
| `/b/<slug>/api/verify/confirm` | `business_public_verify_confirm` | `OPTIONS`, `POST` |

Comprobación directa de `create_app().url_map`:

```text
RULES 182 ENDPOINTS 143
```

- Reglas previas del contrato: 178; reglas actuales: 182 (+4).
- Endpoints previos del contrato: 139; endpoints actuales: 143 (+4).
- Las cuatro rutas nuevas tienen caminos y endpoints únicos; no explican los duplicados históricos de otras rutas (p. ej. pares admin `/admin/...` y `/b/<slug>/admin/...`).
- Los endpoints OTP están implementados en `routes/public.py` y cubiertos por `tests/test_public_otp_endpoints.py`; el cambio de contrato es consistente con la funcionalidad ya presente en el worktree, no con un registro accidental.

### Cambio aplicado

- `tests/test_application_factory.py`: valores esperados actualizados a `182` reglas / `143` endpoints; se agregaron los cuatro endpoints OTP al conjunto de endpoints canónicos verificados.
- `tests/test_standalone_create_app.py`: valores esperados actualizados a `182` / `143`; docstring alineada.
- Justificación: corresponde exactamente a las cuatro reglas nuevas de A-11.72 y fue verificado contra el URL map real.

## 2. Preparación de tests y CI

### Marcado `no_pg`

Los cuatro archivos nuevos de identidad/OTP usan SQLite, mocks o lógica pura y no necesitan PostgreSQL:

- `tests/test_identity_delivery_and_public.py`
- `tests/test_identity_multichannel_integration.py`
- `tests/test_identity_verification_flow.py`
- `tests/test_public_otp_endpoints.py`

Se agregó `pytestmark = pytest.mark.no_pg` en los cuatro. Sin esta marca, `tests/conftest.py` intentaba preparar PostgreSQL por test (o los omitía en Windows sin `TURNOBOT_PG_URL`), agregando costo innecesario y ocultando su ejecución local.

### Formato y alcance MyPy

- Se formatearon con Ruff `services/identity/delivery.py` y `services/identity/verification.py`, que estaban sin formatear y son parte del worktree de identidad.
- Se incorporaron a `[tool.mypy].files` los módulos y tests modificados/nuevos relevantes que faltaban en la lista incremental: `services/identity/delivery.py`, `services/identity/verification.py`, `routes/public.py`, `routes/register_public_api.py`, `services/appointments.py`, `services/whatsapp/flows.py`, los cuatro tests nuevos de identidad/OTP, `tests/test_application_factory.py`, `tests/test_standalone_create_app.py` y `tests_pg/test_helpers_security.py`.
- Ruff check y Ruff format sobre los 18 archivos Python relacionados: **OK**.

### Workflows revisados

`.github/workflows/tests.yml` define:

- Job `test` en `ubuntu-latest`, Python 3.12, servicio PostgreSQL 16 `localhost:5432`.
- Lint y formato sobre `git ls-files -z '*.py'`.
- `python -m mypy` y tests de `tests_pg` con guarda contra skip/deselect.
- Tests generales con `-n 8` para `push`/`pull_request`, y variante secuencial para `workflow_dispatch`.

Consecuencia operativa: los archivos nuevos sin trackear no son alcanzados por `git ls-files` hasta que se agreguen al índice; si se commitean sin `git add`, CI no los validaría. La validación local dirigida sí los incluyó explícitamente.

## 3. Lentitud de la suite general en Windows

### Evidencia local

| Ejecución | Resultado |
|---|---|
| `pytest tests/test_application_factory.py tests/test_standalone_create_app.py tests/test_public_otp_endpoints.py tests/test_identity_delivery_and_public.py tests/test_identity_multichannel_integration.py tests/test_identity_verification_flow.py` sin `TURNOBOT_PG_URL` | `26 passed, 4 subtests passed` en `30.20s` |
| `pytest tests_pg/test_helpers_security.py` | `34 passed` en `0.26s` |
| `pytest tests/test_accessibility_ui.py tests/test_admin_actions_coverage.py tests/test_admin_business_settings.py tests/test_admin_contact_limit_exception.py` | `46 passed` en `75.20s` (≈1,63 s/test) |
| `pytest tests/test_admin_contact_limit_exception.py --durations=10` | `5 passed` en `12.01s`; tests individuales de `1,67s` a `2,26s` |
| `pytest tests --ignore=tests/visual -m no_pg` | Corte por tiempo de herramienta a los `240s`; progreso aproximado `62%` de `1186` tests `no_pg` (total recolectado general: `2529`; `1343` deseleccionados) |
| Corrida general previa `pytest tests --ignore=tests/visual --no-cov` | Corte previo de herramienta a los `600s`; alrededor de `25%` |

### Interpretación

- En la muestra medida no se observó un único test bloqueado: el archivo `test_admin_contact_limit_exception.py` pasó completo, y el subconjunto de 46 tests pasó completo.
- El costo dominante observado es por test: los `setUp` repiten creación de app, inicialización de SQLite/migraciones, hashing de contraseña, login y clientes Flask; el promedio de la muestra fue ≈1,6 s/test en Windows.
- La corrida `-m no_pg` no completó en 240 s y la corrida general no completó en 600 s. Por eso no se declara la suite integral Windows aprobada.
- CI Linux usa ejecución paralela `-n 8`; no se ejecutó en esta sesión por falta de commit/push. No se presenta como sustituto ningún resultado parcial local.

## 4. Validaciones ejecutadas

| Control | Resultado |
|---|---|
| Contrato rutas (`test_application_factory.py`, `test_standalone_create_app.py`) | Corregido; incluido en los 26 tests verdes |
| Tests focales nuevos de identidad/OTP (sin PG) | Incluidos en los 26 tests verdes; 4 subtests |
| Guardia de URLs PostgreSQL (`tests_pg/test_helpers_security.py`) | 34 passed |
| `tests_pg` completo con `PGTZ=UTC` (evidencia A-11.73) | 224 passed; laboratorio detenido al cierre |
| Ruff check sobre 18 archivos relacionados | `All checks passed!` |
| Ruff format check sobre 18 archivos relacionados | `18 files already formatted` |
| `python -m mypy` (configuración actualizada) | `Success: no issues found in 56 source files` (solo notas `annotation-unchecked` preexistentes) |
| `git diff --check` | Sin errores |
| GitHub Actions / suite integral Linux | **No ejecutada**: requiere commit/push autorizados |

### Limitaciones y deuda preexistente

- `python -m ruff check .` falla con 17 errores en archivos locales ajenos a esta tarea (`docs/recrear_guia.py`, `init_test.py`, `run_test.py`, `write_faq.py` y otros artefactos locales); no se modificaron.
- `ruff format --check .` global falla por archivos locales con codificación/estilo no UTF-8; los 18 archivos relacionados pasan.
- No se ejecutó la suite visual Playwright ni la suite completa `tests/` en esta tarea.
- El laboratorio PostgreSQL descartable se detuvo al finalizar: puerto `55439` cerrado; servicio principal `postgresql-x64-18` `Running/Automatic` intacto.

## 5. Propuesta mínima de commit/CI (no ejecutada)

Antes de commitear, seleccionar explícitamente solo los archivos del cambio funcional y sus pruebas; **no** hacer `git add .` porque el worktree tiene artefactos locales y posibles datos operativos (`ssm_*.json`, `.a1158_lab/`, manuales, scripts de prueba) que no deben entrar al repositorio.

Archivos propuestos a incluir:

- Funcionalidad/cambios A-11.72 y ajustes A-11.74:
  - `routes/public.py`
  - `routes/register_public_api.py`
  - `services/appointments.py`
  - `services/identity/business_customers.py`
  - `services/identity/channels.py`
  - `services/identity/consent.py`
  - `services/identity/registry.py`
  - `services/identity/delivery.py`
  - `services/identity/verification.py`
  - `services/whatsapp/flows.py`
  - `static/landing.js`
  - `templates/landing.html`
  - `templates/reservar_wizard.html`
- Guardia A-11.73 y pruebas:
  - `tests_pg/_helpers.py`
  - `tests_pg/test_helpers_security.py`
  - `tests/test_identity_delivery_and_public.py`
  - `tests/test_identity_multichannel_integration.py`
  - `tests/test_identity_verification_flow.py`
  - `tests/test_public_otp_endpoints.py`
  - `tests/test_application_factory.py`
  - `tests/test_standalone_create_app.py`
  - `pyproject.toml`
- Documentación de auditoría (si se decide versionarla):
  - `docs/audits/A1172_INTERFACE_E2E_CLOSURE.md`
  - `docs/audits/A1173_ENVIRONMENT_AUTONOMY_CLOSURE.md`
  - `docs/audits/A1174_CI_READINESS_AND_ROUTE_DIAGNOSTIC.md`

No incluir `.env`, `.a1158_lab/`, `ssm_*`, logs, manuales generados, scripts locales de prueba ni `scripts/lab/` salvo que se autorice versionar las herramientas de laboratorio. No se hizo commit, push ni merge.

## Restricciones respetadas

- Sin acceso a AWS ni producción.
- Sin migraciones de producción, sin cambios de credenciales, sin modificar `.env`, sin exponer secretos.
- Sin OTP real ni notificaciones reales.
- Sin commit, push ni merge.
- Sin borrar archivos locales ajenos.
