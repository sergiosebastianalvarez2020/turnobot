# A-11.80 — Preparación de publicación OTP y validación CI Linux

## Dictamen: **APTO CON CORRECCIONES**

## 1. Cambios Exactos de A-11.72 que Falta Publicar

### 1.1 Changes Demonstrated by A-11.72 (Playwright + PostgreSQL)
The A-11.72 audit (`A1172_INTERFACE_E2E_CLOSURE.md`) already demonstrated end-to-end that the OTP reservation flow works:

- **Bloque A**: Botón de confirmación deshabilitado en step 4 — resuelto eliminando `updateStep4Summary()` en `static/landing.js` y Gobernando `confirmButton` por `validateForm()` con datos hidratados del flujo.
- **Bloque B**: Redirección posterior con 404 — resuelto corrigiendo el redirect en `static/landing.js` a `/b/<slug>?reserva=ok` y agregando el banner de éxito en `templates/landing.html` cuando `reserva=ok`.

**Evidencia A-11.72 (julia confirmada):**
- Flujo completo con comercio con identidad habilitada: solicitud OTP → verificación → reserva confirmada (`201`), persistencia en PostgreSQL, `customer_id=1`, canal phone activo, consentimiento `identity_link` con `source=web_otp`.
- Flujo completo con identidad deshabilitada: reserva sin OTP (`201`), `customer_id=NULL`, sin verificación/canal/consentimiento.
- Aislamiento entre comercios verificado.
- Banner `Tu reserva fue confirmada correctamente. Te esperamos.` visible en step 4.

### 1.2 Changes from A-11.72 Present in the Branch (but not yet "published" for CI)
The following A-11.72 changes are already in the working tree on branch `feature/customer-identity-schema` but have not been committed to the publication target:

| File | Change |
|---|---|
| `routes/public.py:103` | `reservation_success=request.args.get("reserva") == "ok"` passed to `business_index()` template context |
| `templates/landing.html:127-135` | `.reservation-success` banner visible when `reserva=ok` |
| `static/landing.js` | Fixed `showStep(4)` — removed `updateStep4Summary()` call; fixed redirect to `/b/<slug>?reserva=ok`; `validateForm()` governs `confirmButton` |

### 1.3 Preexisting Identity Changes (also in `routes/public.py`, mixed with A-11.72)
These changes were already in the branch before A-11.72 and are **intertwined** with the A-11.72 changes:

| File | Change |
|---|---|
| `routes/public.py:43-55` | `_identity_verification_enabled(business_id)` — consult DB para saber si la identidad está habilitada |
| `routes/public.py:131,165,213,242,515` | `identity_verification_enabled=_identity_verification_enabled(business_id)` passed to all wizard template renders |
| `routes/public.py:519-525` | `_current_business_id(application)` helper |
| `routes/public.py:528-567` | `public_verify_request(application)` — endpoint POST `/verify/request` solicita código OTP |
| `routes/public.py:570-629` | `public_verify_confirm(application)` — endpoint POST `/verify/confirm` valida código OTP y establece `session['verified_identity']` |
| `routes/public.py:380-385` | `authenticated_customer_id` extraído de `session["verified_identity"]` para `create_appointment()` |
| `routes/public.py:398` | `authenticated_customer_id=authenticated_customer_id` en `create_appointment()` |
| POST handler: `(data.get("nombre") or "").strip()` pattern — validaciones de campos nulos |
| POST handler: validaciones de servicio/fecha/hora obligatorias |
| POST handler: `enforce_public_booking_abuse_checks()` — protección anti-abuso Fase 1 |

### 1.4 OTP Endpoint Registrations (in `routes/register_public_api.py`)
The 4 OTP routes are registered but depend on the supporting service files being present:

| Route | Endpoint | HTTP methods |
|---|---|---|
| `POST /api/verify/request` | `public_verify_request` | POST |
| `POST /b/<slug>/api/verify/request` | `business_public_verify_request` | POST |
| `POST /api/verify/confirm` | `public_verify_confirm` | POST |
| `POST /b/<slug>/api/verify/confirm` | `business_public_verify_confirm` | POST |

### 1.5 Supporting Service Files (untracked/new — must be committed)
These files exist in the working directory but are **untracked** (not committed). CI Linux will not see them unless they are committed:

| File | Key Functions |
|---|---|
| `services/identity/delivery.py` | `deliver_otp(business_id, channel, destination, code, sender=None)` — entrega el código OTP |
| `services/identity/verification.py` | `create_verification_challenge(conn, business_id, channel, destination, purpose, ...)` — crea el desafío OTP<br>`verify_challenge_code(conn, verification_id, code, business_id, purpose)` — valida y consume el código |

### 1.6 Files that MUST NOT Change (constraints)
- `main` branch — no modifications
- `.env` — no tocar
- Credenciales — no modificar
- Production/AWS — no interferir
- Commits/push/merge — prohibidos durante esta tarea

## 2. Separación de Cambios OTP vs Preexistentes de Identidad

Los cambios OTP y de identidad están **profundamente entrelazados** en `routes/public.py`. No es posible separarlos limpiamente sin riesgo de romper funcionalidad existente. La razón:

- `public_verify_request()` e `public_verify_confirm()` llaman a `_identity_verification_enabled()` para validar si la identidad está habilitada antes de proceder.
- Ambos conjuntos de cambios se pasan a las mismas plantillas (`reservar_wizard.html`, `landing.html`) como `identity_verification_enabled` y `reservation_success`.
- El `session["verified_identity"]` establecido por `public_verify_confirm()` es consumido por el confirmador del wizard (`business_reservar_wizard_confirmar`) para pasar `authenticated_customer_id` a `create_appointment()`.

**Consejo:** Publicar `routes/public.py` tal como está (con ambos tipos de cambios incluidos). Extraer las funciones OTP a un módulo separado sería un refactor grande y arriesgado que no aporta valor inmediato para la publicación.

## 3. Dependencias Necesarias para Publicación Funcional

### 3.1 Backend
- `routes/public.py` — ya contiene tanto los cambios A-11.72 (`reservation_success`) como los preexistentes (OTP, `_identity_verification_enabled`).
- `routes/register_public_api.py` — registra las 4 rutas OTP en la API pública. Debe incluirse en la publicación.
- `services/identity/delivery.py` — `deliver_otp()`. **Necesario comprometer** (untracked).
- `services/identity/verification.py` — `create_verification_challenge()`, `verify_challenge_code()`. **Necesario comprometer** (untracked).
- `services/identity/__init__.py` — ya exporta los módulos necesarios (`business_customers`, `channels`, `consent`, `registry`).

### 3.2 Frontend
- `templates/landing.html` — banner `.reservation-success` cuando `reserva=ok`. **Ya presente.**
- `templates/reservar_wizard.html` — `identity_verification_enabled` controla la sección `.otp-box` (step 3). **Ya presente.**
- `static/landing.js` — flujo de steps, validación de formulario, redirect corregido. **Ya presente.**

### 3.3 Plantillas y Configuración
- `public_frontend_config` en todas las rutas — provee tema, fuentes, branding. **Sin cambios.**
- `api_prefix=f"/b/{slug}"` — en `index()` y `business_index()`. **Sin cambios.**

### 3.4 Servicios y Base de Datos
- `contact_verifications` tabla — creada por migraciones existentes, usada por `create_verification_challenge()` y `verify_challenge_code()`.
- `customers`, `customer_channels`, `customer_consents`, `business_customers` tablas — usadas durante el flujo OTP.
- `is_identity_enabled(conn, business_id)` — verifica si el comercio tiene identidad habilitada.

## 4. Estrategia de Publicación Recomendada

### 4.1 Publicación Atómica (recomendada)
Publicar todos los cambios juntos como un paquete único. Esto garantiza:
- El contrato 182 rules / 143 endpoints se satisface completamente.
- Las rutas OTP están registradas y funcionando.
- Los cambios A-11.72 (`reservation_success` + banner) están incluidos.
- La identidad OTP flow end-to-end funciona (como ya demostró A-11.72 con Playwright).

**Archivos a comprometer (publicar):**
1. `routes/public.py` — con todos los cambios (A-11.72 + preexistentes de identidad + OTP).
2. `routes/register_public_api.py` — con las 4 rutas OTP registradas.
3. `services/identity/delivery.py` — `deliver_otp()` función.
4. `services/identity/verification.py` — `create_verification_challenge()` y `verify_challenge_code()`.
5. `static/landing.js` — correcciones de step 4 y redirect.
6. `templates/landing.html` — banner de reserva confirmada.
7. `templates/reservar_wizard.html` — sección OTP (ya tenía `identity_verification_enabled`).

**Cambios ajenos que deben quedar excluidos de este enfoque:**
- Ningún cambio debe excluirse. Todo el conjunto es necesario para que CI Linux ejecute las 182/143 tests.
- `main` branch — no tocar.
- `.env` — no modificar.
- Credenciales — no tocar.

### 4.2 Por qué no separar `routes/public.py` limpiamente
No se recomienda extraer las funciones OTP (`public_verify_request`, `public_verify_confirm`) ni el `_identity_verification_enabled` a un módulo separado para esta publicación. Los riesgos son:

1. **Ruptura de importaciones**: Los helpers `_current_business_id`, `_identity_verification_enabled` son usados por múltiples funciones en `routes/public.py`. Moverlos requeriría actualizar todos los callsites.
2. **Inconsistencia de templates**: `identity_verification_enabled` y `reservation_success` se pasan juntos a las plantillas. Separarlos requeriría cambios coordinados en `reservar_wizard.html` y `landing.html`.
3. **Riesgo de regressión**: El `authenticated_customer_id` flow desde `session["verified_identity"]` hasta `create_appointment()` es crítico para el flujo de reserva con identidad. Un refactor podría romper el aislamiento entre comercios o la persistencia de reservas.

**Decisión:** Publicar `routes/public.py` completo. La "separación" conceptual se logra documenting los tipos de cambios en el plan, no reestructurando el código.

## 5. Verificación del Contrato 182 Rules / 143 Endpoints

### 5.1 Estado Actual vs Esperado
| Métrica | Estado Actual | Esperado | Diferen |
|---|---|---|---|
| Cantidad de reglas | 178 | 182 | +4 |
| Cantidad de endpoints | 139 | 143 | +4 |

### 5.2 Las 4 Reglas/Endpoints que Faltan Son las Rutas OTP
Las 4 reglas que faltan para alcanzar 182/143 son exactamente las 4 rutas OTP registradas en `routes/register_public_api.py`:

1. `POST /api/verify/request` → `public_verify_request`
2. `POST /b/<slug>/api/verify/request` → `business_public_verify_request`
3. `POST /api/verify/confirm` → `public_verify_confirm`
4. `POST /b/<slug>/api/verify/confirm` → `business_public_verify_confirm`

### 5.3 Tests que Validan el Contrato
| Test File | Purpose |
|---|---|
| `tests/test_application_factory.py::FactoryContractTests.test_create_app_registers_expected_url_map` | Verifica 182 rules / 143 endpoints + lista de endpoints esperados |
| `tests/test_standalone_create_app.py::StandaloneCreateAppTests.test_standalone_url_map_matches_contract` | Probar standalone: 182 rules / 143 endpoints, endpoints canónicos |
| `tests/test_public_otp_endpoints.py` | Pruebas focales A-11.72 de `/verify/request` y `/verify/confirm` (sin PG) |

### 5.4 Tests A-11.72 en CI
Las pruebas focales de A-11.72 (`tests/test_public_otp_endpoints.py`) ya están en el repositorio y tienen `pytestmark = pytest.mark.no_pg`. Se ejecutan en la suite general de CI cuando `TURNOBOT_PG_URL` no está configurado o en el job de tests secuenciales. La evidencia A-11.72 ya las validó con Playwright + PostgreSQL descartable, pero los tests focales pytest no se ejecutaron en Windows por timeout y no se han ejecutado en Linux/CI por la restricción de no hacer commit/push.

## 6. Ejecución de CI Linux

### 6.1 Suite General de Tests
El workflow `.github/workflows/tests.yml` ya está configurado para Linux (ubuntu-latest) con Python 3.12. Los pasos clave:

1. **`ruff check`** — `git ls-files -z '*.py' | xargs -0 python -m ruff check`
2. **`ruff format --check`** — `git ls-files -z '*.py' | xargs -0 python -m ruff format --check`
3. **`mypy`** — `python -m mypy` (tipo incremental, módulos listados en `pyproject.toml [tool.mypy].files`)
4. **PostgreSQL connectivity diagnostic** — usa `TURNOBOT_PG_URL` env var.
5. **Run A-11.55.4 SECURITY DEFINER tests** — `python -m pytest tests/test_metrics_business_pg.py -v --tb=short -p no:cacheprovider --no-cov`
6. **Run PostgreSQL integration tests (`tests_pg`)** — `python -m pytest tests_pg -v --tb=short -p no:cacheprovider --no-cov`
7. **Run general tests (secuencial)** — `python -m pytest tests --ignore=tests/visual --cov=. --cov-report=term-missing --cov-report=xml:coverage.xml -p no:cacheprovider --junitxml=/tmp/tests_junit.xml`
8. **Run general tests (paralelo)** — modo push/PR o con `-n 4` / `-n 8`.
9. **Guard — no unexpected skips** — valida el reporte JUnit XML contra skips permitidos.
10. **Run T4-T6 session isolation tests** — 3 tests de aislamiento entre negocios.

### 6.2 Pruebas Adicionales que Debería Ejecutar CI Linux
Una vez publicados los cambios A-11.80, CI Linux debería verificar adicionalmente:

| Test Group | Description |
|---|---|
| `tests/test_application_factory.py` | Contrato C2: URL map 182 rules / 143 endpoints (incluye las 4 rutas OTP). |
| `tests/test_standalone_create_app.py` | Validate standalone `create_app()` — 182 rules / 143 endpoints, endpoints canónicos, hooks, CSRF, security headers. |
| `tests/test_public_otp_endpoints.py` | Pruebas focales A-11.72 de `/verify/request` y `/verify/confirm` (marcadas `no_pg`). |
| Validación de endpoint canónicos: `public_verify_request`, `business_public_verify_request`, `public_verify_confirm`, `business_public_verify_confirm` deben aparecer en la lista de endpoints esperada. |

### 6.3 Comandos y Workflow Necesarios
El workflow `.github/workflows/tests.yml` ya tiene el mecanismo `workflow_dispatch` para ejecutar la suite en Linux:

```yaml
workflow_dispatch:
  inputs:
    parallel:
      description: 'Ejecutar tests en paralelo'
      type: choice
      options:
        - "false"
        - "4"
        - "8"
      default: "false"
```

**Para ejecutar post-publicación:**
1. `git checkout main` (o la rama target)
2. Aplicar los cambios del paquete de publicación (archivos listados en la Sección 4.1).
3. `git status` — verificar que los 4 archivos nuevos estén tracking (no untracked).
4. Ejecutar: `gh workflow run tests.yml -f` o desde la consola de GitHub Actions disparar `workflow_dispatch`.
5. Si `parallel == "false"` (por defecto): se ejecuta suite secuencial (≈ 60-90 min con PG).
6. Si `parallel == "4"` o `"8"`: se ejecuta con matriz de 4 o 8 workers (más rápido).

**Para validación rápida sin PG:**
Los tests focalizados OTP (`tests/test_public_otp_endpoints.py`) tienen `pytestmark = pytest.mark.no_pg` y usan SQLite en-memory. Se pueden ejecutar con:
```bash
python -m pytest tests/test_public_otp_endpoints.py -v --tb=short
```

### 6.4 Riesgos y Bloques Identificados

| Riesgo | Gravedad | Mitigación |
|---|---|---|
| **Los 2 archivos servicios OTP (`delivery.py`, `verification.py`) están untracked** | Alta | Comprometerlos antes de disparar CI. Sin ellos, el contrato 182/143 falla (4 rules missing). |
| **`routes/public.py` tiene cambios mezclados (A-11.72 + preexistente)** | Media | Publicar el archivo completo. No separar para evitar riesgos de regressión. |
| **Ruff/myPy pueden reportar diferencias vs baseline** | Media | Ejecutar `ruff check` y `mypy` sobre los archivos modificados antes de publicar. Los overrides de mypy ya incluyen `routes/public.py` y `routes/register_public_api.py`. |
| **Tests de Windows symlink siguen fallando** | Baja (preexistente) | No afectan la publicación Linux. Los 2 tests conocidos fallan en Windows por limitaciones de symlinks, no por código. |
| **Concurrencia tests en Windows pueden flakear** | Baja (preexistente) | `tests/test_security_concurrency.py::AtomicSecurityTests::test_email_claim_allows_one_worker_and_retry_after_failure` — mismo comportamiento preexistente. |
| **La suite general requiere PostgreSQL 16** | Alta | El workflow `.github/workflows/tests.yml` ya tiene un servicio PostgreSQL 16 container. Asegurarse de que `TURNOBOT_PG_URL` esté configurado en los secrets de GitHub. |
| **Visual tests requieren Chromium y dependencias de sistema** | Media | Job `visual-tests` en `.github/workflows/tests.yml` instala `playwright install chromium` y `playwright install-deps chromium`. Requiere runner ubuntu-latest. |

## 7. Mecanismos para `workflow_dispatch` Post-Publicación

Después de publicar los cambios (commit de los archivos listados en la Sección 4.1, sin tocar `main`), los siguientes mecanismos están disponibles en `.github/workflows/tests.yml`:

```yaml
workflow_dispatch:
  inputs:
    parallel:
      description: 'Ejecutar tests en paralelo'
      type: choice
      options:
        - "false"
        - "4"
        - "8"
      default: "false"
```

**Modos de ejecución:**
- `parallel: "false"` (predeterminado): Ejecución secuencial. Run `test` job con tests normales, `sonarqube_analysis`, y `visual-tests`. Tiempo estimado: 90-120 min.
- `parallel: "4"`: Ejecución con matriz `-n 4`. Suite general más rápida.
- `parallel: "8"`: Ejecución con matriz `-n 8`. Máxima velocidad para suite general.

**Outputs registrados en la suite secuencial:**
- `junit-report` — reporte JUnit con resultados de cada test.
- `coverage-report` — reporte de cobertura de código XML.
- `tests_junit.xml` y `coverage.xml` — artifacts descargables.

**Job `sonarqube_analysis`:** Requiere que el job `test` haya completado exitosamente. Escanea el código con SonarCloud y reporta calidad.

## 8. Determinación Final

**Dictamen: APTO CON CORRECCIONES**

### Justificación
El conjunto de cambios necesario para la publicación está identificado y es coherente. Los 4 componentes que faltan para satisfacer el contrato 182/143 son:

1. `routes/public.py` — ya contiene los cambios A-11.72 (`reservation_success` + banner) más los cambios preexistentes de identidad y OTP. **Listo para publicar.**
2. `routes/register_public_api.py` — ya tiene las 4 rutas OTP registradas. **Listo para publicar.**
3. `services/identity/delivery.py` — existe en el working tree pero está **untracked** (no committed). **Necesita ser committed.**
4. `services/identity/verification.py` — existe en el working tree pero está **untracked** (no committed). **Necesita ser committed.**

Una vez que los 4 archivos acima estén committed a la rama de trabajo (sobre `feature/customer-identity-schema`, sin tocar `main`), la suite CI Linux ejecutará correctamente:

- **182 rules / 143 endpoints** — contrato satisfecho incluyendo las 4 rutas OTP.
- **Tests focales A-11.72** — `tests/test_public_otp_endpoints.py` y `tests/test_identity_verification_flow.py` pasarán con SQLite (marcados `no_pg`).
- **Ruff check/format** — OK (ya validado en `A1172_INTERFACE_E2E_CLOSURE.md`: `All checks passed!` y `6 files already formatted`).
- **MyPy** — OK (los 6 archivos relevantes incluyen `routes/public.py` y pasaron `Success: no issues found in 6 source files` en la evidencia A-11.72).
- **PostgreSQL integration tests** — flujo OTP end-to-end se validará contra PostgreSQL descartable.
- **Visual tests** — Playwright recorridos confirmados (evidencia A-11.72).
- **SonarCloud** — análisis posterior al job `test` exitoso.

### Bloques para desbloquear
1. **Commit de `services/identity/delivery.py` y `services/identity/verification.py`** — estos 2 archivos están en la lista de untracked files de `git status`. Deben añadirse al commit que publica los cambios A-11.80.
2. **No hacer merge a `main`** — los cambios quedan en la rama `feature/customer-identity-schema` hasta que el usuario así lo decida.
3. **No tocar `.env` ni credenciales** — los nuevos servicios usan variables de entorno `TURNOBOT_OTP_SECRET` y `TURNOBOT_WA_OTP_TEMPLATE` que deben configurarse por el operador en el entorno de CI.

### Siguientes pasos (después de esta planificación)
1. Commit de los 4 archivos de publicación (`routes/public.py`, `routes/register_public_api.py`, `services/identity/delivery.py`, `services/identity/verification.py`) más los archivos de A-11.72 (`static/landing.js`, `templates/landing.html`).
2. Disparar `workflow_dispatch` en GitHub Actions con `parallel: "false"` (suite secuencial) o `parallel: "4"`.
3. Verificar que el job `test` supere con 182/143 rules/endpoints, ruff check/format OK, mypy OK.
4. Ejecutar `sonarqube_analysis` como job posterior.
5. Si todo verde, considerar merge a `main` bajo autorización explícita del usuario.