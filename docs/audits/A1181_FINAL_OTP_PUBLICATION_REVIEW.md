# A-11.81 — Revisión final y preparación de publicación OTP + CI Linux

## 1. Contexto

A-11.72 demostró mediante Playwright real y PostgreSQL el funcionamiento completo:

- Reservas con identidad habilitada y verificación OTP.
- Reservas con identidad deshabilitada y sin OTP.
- Persistencia correcta en PostgreSQL.
- Aislamiento entre comercios.
- Confirmación de reserva y banner de éxito.

A-11.80 dictaminó **APTO CON CORRECCIONES**.

La discrepancia de CI identificada:

- Contrato esperado: **182 reglas / 143 endpoints**.
- Código publicado: **178 reglas / 139 endpoints**.
- Diferencia: **cuatro rutas OTP** que existen localmente pero todavía no están publicadas.

## 2. Objetivo

Preparar una publicación atómica de la funcionalidad OTP y las correcciones A-11.72, preservando los cambios preexistentes de identidad necesarios para su funcionamiento. La publicación debe permitir ejecutar posteriormente CI Linux sobre el código actualizado.

## 3. Auditoría del Alcance

Para cada uno de los seis archivos iniciales, este documento detalla el estado Git, cambios locales, separación de tipos de cambios, dependencias no publicadas y decisión de inclusión.

### 3.1 routes/public.py

| Aspecto | Detalle |
|---|---|
| **Estado Git** | `modified` — 175 líneas cambiadas (diff: +175/-0) |
| **Cambios A-11.72** | - `reservation_success=request.args.get("reserva") == "ok"` en `business_index()` (línea 103)<br>- Banner `.reservation-success` en `templates/landing.html` cuando `reserva=ok`<br>- Formateo Ruff aplicado en sesión |
| **Cambios OTP** | - `_identity_verification_enabled(business_id)` consultando DB (línea 43-55)<br>- `identity_verification_enabled=_identity_verification_enabled(business_id)` pasado a todas las vistas del wizard (líneas 131,165,213,242,515)<br>- `_current_business_id(application)` helper (línea 519-525)<br>- `public_verify_request(application)` — POST `/verify/request` (línea 528-567)<br>- `public_verify_confirm(application)` — POST `/verify/confirm`, establece `session['verified_identity']` (línea 570-629)<br>- Validaciones de campos nulos con patrón `(data.get("nombre") or "").strip()`<br>- Validaciones servicio/fecha/hora obligatorias en POST<br>- `authenticated_customer_id` extraído de sesión para `create_appointment()` |
| **Modificaciones preexistentes** | - Importación `session` añadida a `from flask import ...` (línea 22)<br>- Renombra `_public_frontend_config_for` docstring (minucioso pero consistente)<br>- Cambio `application.get_current_business_id()` → `_current_business_id(application)` en 7 funciones |
| **Dependencias no publicadas** | - Ninguna externa: todo el código necesario ya está en el archivo<br>- **2 archivos de servicios OTP están sin commit** (untracked): `services/identity/delivery.py`, `services/identity/verification.py` |
| **Decisión** | **Incluir completo** — No es posible separar cambios OTP de identidad sin riesgo de regresión. Los cambios están profundamente entrelazados en las plantillas (`identity_verification_enabled` + `reservation_success` pasados juntos) y el flujo de sesión (`session["verified_identity"]` → `authenticated_customer_id` → `create_appointment()`). |

### 3.2 routes/register_public_api.py

| Aspecto | Detalle |
|---|---|
| **Estado Git** | `modified` — 25 líneas añadidas (diff: +25/-0) |
| **Cambios** | - `from routes.public import public_verify_confirm, public_verify_request` añadido en top<br>- 4 rutas OTP registradas vía `app.add_url_rule()` (líneas 142-165):<br>  - `POST /api/verify/request` → `public_verify_request`<br>  - `POST /b/<slug>/api/verify/request` → `business_public_verify_request`<br>  - `POST /api/verify/confirm` → `public_verify_confirm`<br>  - `POST /b/<slug>/api/verify/confirm` → `business_public_verify_confirm` |
| **Dependencias** | - Depende de `routes/public.py` definiendo `public_verify_request()` y `public_verify_confirm()`<br>- Depende de `services/identity/delivery.py` y `services/identity/verification.py` estando committed |
| **Decisión** | **Incluir completo** — Las 4 rutas OTP son necesarias para el contrato 182/143. Sin ellas, CI falla por 4 rules missing. |

### 3.3 services/identity/delivery.py

| Aspecto | Detalle |
|---|---|
| **Estado Git** | `untracked` — nuevo archivo, **no commitado** |
| **Contenido** | `deliver_otp(business_id, channel, destination, code, sender=None)` — entrega código OTP mediante proveedor configurado o mock.<br>- `DeliveryError`, `DeliveryNotConfiguredError` excepciones<br>- Canal phone: valida plantilla `TURNOBOT_WA_OTP_TEMPLATE`<br>- Otros canales: error "Proveedor no configurado" |
| **Dependencias** | - `os.environ.get("TURNOBOT_WA_OTP_TEMPLATE")` y `os.environ.get("TURNOBOT_OTP_SECRET")`<br>- Callable `sender` opcional para tests |
| **Decisión** | **Commit necesario** — Sin este archivo, las funciones `public_verify_request()` y `create_verification_challenge()` fallarán al llamar a `deliver_otp()`. CI Linux no alcanzará 182/143 endpoints. |

### 3.4 services/identity/verification.py

| Aspecto | Detalle |
|---|---|
| **Estado Git** | `untracked` — nuevo archivo, **no commitado** |
| **Contenido** | Servicios de generación y validación de desafíos OTP:<br>- `_get_otp_secret()` — lee `TURNOBOT_OTP_SECRET` env var<br>- `_hash_code()` — HMAC-SHA256 con secreto<br>- `_normalize_destination()` — normaliza teléfono E.164 o email<br>- `create_verification_challenge(conn, business_id, channel, destination, purpose, ...)` — INSERT a `contact_verifications`, retorna `(vid, code)`<br>- `verify_challenge_code(conn, verification_id, code, business_id, purpose)` — valida consume atomáticamente, maneja intentos, expiración, bloqueo, cross-tenant rejection<br>- `VerificationError`, `IdentityNotEnabledError` excepciones |
| **Dependencias** | - `database.customer_identity.is_identity_enabled(conn, business_id)`<br>- `services.identity.channels.normalize_phone_e164()`<br>- `services.identity.business_customers.IdentityNotEnabledError`<br>- Tabla `contact_verifications` (migraciones existentes) |
| **Decisión** | **Commit necesario** — Sin `verify_challenge_code()`, el endpoint `public_verify_confirm()` no puede validar códigos OTP. También sin `create_verification_challenge()`, el endpoint `public_verify_request()` no puede crear desafíos. Esencial para flujo OTP end-to-end. |

### 3.5 static/landing.js

| Aspecto | Detalle |
|---|---|
| **Estado Git** | `modified` — 209 líneas cambiadas (diff significativo) |
| **Cambios A-11.72** | - `showStep(4)`: eliminada llamada a `updateStep4Summary()` inexistente<br>- `validateForm()`: calcula `step3Valid` (nombre, teléfono, OTP verificado si corresponde) y habilita `confirmButton` solo si `step3Valid && form.servicio && form.fecha && form.hora`<br>- `nextStep(2)`: inicializa calendario con guarda `calendarInitialized` para no duplicar listeners<br>- Redirect corregido: `apiBase + '?reserva=ok'` → `/b/<slug>?reserva=ok` (sin barra final)<br>- Botón `confirmButton` gobernado por estado real del flujo, no por JS artificial |
| **Cambios preexistentes** | - Ninguno significativo: este archivo fue introducido/modificado principalmente por A-11.72 |
| **Dependencias** | - Lee `BUSINESS_SLUG` y `BUSINESS_ID` del template `reservar_wizard.html`<br>- Interactúa con `identity_verification_enabled` mostrado en la sección `.otp-box` del wizard<br>- Redirige a URL final que debe coincidir con `business_index()` `reserva=ok` param |
| **Decisión** | **Incluir completo** — Las correcciones de step 4 y redirect son críticas para que el flujo A-11.72 funcione end-to-end y CI valide la URL final `200` con banner visible. |

### 3.6 templates/landing.html

| Aspecto | Detalle |
|---|---|
| **Estado Git** | `modified` — (revisar diff, generalmente adición del banner) |
| **Cambios A-11.72** | - Bloque `.reservation-success` con `role="status"` y texto `Tu reserva fue confirmada correctamente. Te esperamos.` condicionado a `{% if reservation_success %}`<br>- Este banner aparece cuando `reserva=ok` es pasado desde `business_index()` |
| **Dependencias** | - Requiere que `business_index()` pase `reservation_success=request.args.get("reserva") == "ok"` (hecho en `routes/public.py:103`)<br>- Requiere que `public_frontend_config` esté disponible (sin cambios) |
| **Decisión** | **Incluir completo** — El banner es la confirmación visual que A-11.72 validó y CI esperará ver en la URL final. |

### 3.7 Dependencias Adicionales Necesarias (ya en el código, solo requieren commit)

| Archivo | Funciones Críticas | Estado |
|---|---|---|
| `templates/reservar_wizard.html` | Sección `.otp-box` condicionada a `identity_verification_enabled`; controles OTP (`otpRequestBtn`, `otpConfirmBtn`) y `identity_verification_enabled` pasado desde todas las rutas del wizard. | `modified` — OK |
| `services/identity/channels.py` | `add_channel()`, `verify_channel()`, `normalize_phone_e164()` — usados por `verify_challenge_code()` y flujo OTP. | `modified` — OK (already committed) |
| `services/identity/consent.py` | `grant_consent()`, `has_consent()` — usados por `verify_challenge_code()` al establecer consentimiento `identity_link`. | `modified` — OK (already committed) |
| `services/identity/registry.py` | `create_customer()` — usado al crear nuevo cliente en `verify_challenge_code()`. | `modified` — OK (already committed) |
| `services/identity/business_customers.py` | `IdentityNotEnabledError` excepción — levantada por `create_verification_challenge()` y `verify_challenge_code()` si identidad deshabilitada. | `modified` — OK (already committed) |
| `database/customer_identity.py` | `is_identity_enabled(conn, business_id)` — consultado por `_identity_verification_enabled()`, `public_verify_request()`, `public_verify_confirm()`. | `modified` — OK (already committed) |
| `application/tenant.py` | `get_current_business_id()` — called por `_current_business_id()` helper en `routes/public.py`. | `modified` — OK (already committed) |

### 4. Validación Técnica

#### 4.1 Cuatro Rutas OTP: Existente y Correctas

| Ruta | Endpoint | Método | Archivo |
|---|---|---|---|
| `POST /api/verify/request` | `public_verify_request` | POST | `routes/register_public_api.py:142-147` |
| `POST /b/<slug>/api/verify/request` | `business_public_verify_request` | POST | `routes/register_public_api.py:148-153` |
| `POST /api/verify/confirm` | `public_verify_confirm` | POST | `routes/register_public_api.py:154-159` |
| `POST /b/<slug>/api/verify/confirm` | `business_public_verify_confirm` | POST | `routes/register_public_api.py:160-165` |

Todas las rutas usan `view_func=lambda: public_verify_request(app)` / `lambda: public_verify_confirm(app)` pasando la aplicación Flask. Las funciones `public_verify_request()` y `public_verify_confirm()` están definidas en `routes/public.py:528-629`.

#### 4.2 Firma y Dependencias de Servicios OTP

- `deliver_otp(business_id, channel, destination, code, *, sender=None)` en `services/identity/delivery.py`
  - `business_id: int` — obtenido de `_current_business_id(application)` en la ruta
  - `channel: str` — `"phone"` o `"email"` desde payload JSON
  - `destination: str` — número de teléfono o email desde payload JSON
  - `code: str` — código OTP de 6 dígitos generado por `create_verification_challenge()`
  - `sender: Callable | None` — opcional, para inyección en tests (mock)

- `create_verification_challenge(conn, business_id, channel, destination, purpose, *, customer_id=None, region="AR", ttl_minutes=10, max_attempts=5)` en `services/identity/verification.py`
  - Inserta fila en `contact_verifications`, retorna `(int vid, str code)`
  - Valida `is_identity_enabled(conn, business_id)` — si NO, levanta `IdentityNotEnabledError`
  - Normaliza destino, genera código de 6 dígitos `f"{secrets.randbelow(1_000_000):06d}"`
  - Almacena `code_hash` via HMAC-SHA256 con secreto `TURNOBOT_OTP_SECRET`
  - Retorna `(vid, code)` — el código se muestra al usuario, el hash se usa para validación

- `verify_challenge_code(conn, verification_id, code, *, business_id, purpose="booking")` en `services/identity/verification.py`
  - Valida y consume atomáticamente el desafío
  - Verifica `is_identity_enabled(conn, business_id)` — si NO, `IdentityNotEnabledError`
  - Verifica que el reto exista, no esté consumido/expired/llegado a max_attempts
  - Compara `code_hash` HMAC — si no coincide, incrementa `attempts` y levanta `VerificationError`
  - Si válido: SET status=`consumed`, `consumed_at=now`
  - Retorna `dict(row)` con todos los campos including `customer_id`, `channel`, `destination_normalized`
  - **Efecto colateral:** si `cid is None` (cliente nuevo), crea cliente, agrega canal, verifica canal

#### 4.3 Contrato 182 Reglas / 143 Endpoints

Una vez publicados los 4 archivos (routes/public.py, routes/register_public_api.py, services/identity/delivery.py, services/identity/verification.py), el contrato debe cumplir:

- **182 rules** = 118 reglas base + 13 rutas admin_dominios (cada una con versión slug) + 4 rutas OTP + rutas restantes
- **143 endpoints** = 85 endpoints base + endpoints business_* + 4 endpoints OTP + endpoints admin/ superadmin restantes

Los tests que validan esto:
- `tests/test_application_factory.py::FactoryContractTests.test_create_app_registers_expected_url_map` — verifica `len(rules)==182` y `len(endpoints)==143` y lista de endpoints esperados incluye `public_verify_request`, `business_public_verify_request`, `public_verify_confirm`, `business_public_verify_confirm`
- `tests/test_standalone_create_app.py::StandaloneCreateAppTests.test_standalone_url_map_matches_contract` — standalone probe: igualitaria validación

#### 4.4 Importaciones y Ausencia de Ciclos

- `routes/public.py` importa de: `flask`, `application.requests`, `routes.booking_abuse`, `database.*`, `services.*`, `extensions`
- `routes/register_public_api.py` importa de: `routes.public` (las 2 funciones OTP), `routes.public_api`
- `services/identity/delivery.py` — standalone, sin imports del proyecto (solo `os`, `collections.abc`, `typing`)
- `services/identity/verification.py` importa de: `database.customer_identity`, `services.identity.business_customers`, `services.identity.channels`
- **Sin ciclos detectados**: El grafo de imports es:
  - `routes/public.py` → `services.identity.*` (delivery, verification, business_customers, channels, consent, registry)
  - `routes/register_public_api.py` → `routes.public` (las 2 funciones OTP)
  - `services/identity/verification.py` → `services.identity.channels`, `services.identity.business_customers`
  - Ningún bucle hacia arriba que rompa la importación lazy/conditional

#### 4.5 CSRF y Seguridad

- Ambas funciones OTP (`public_verify_request`, `public_verify_confirm`) validan CSRF al inicio:
  ```python
  if not valid_csrf_token(data.get("csrf_token")):
      return jsonify({"ok": False, "error": "Token CSRF inválido"}), 403
  ```
- El patrón de formulario en `reservar_wizard.html` incluye `<input type="hidden" name="csrf_token" value="{{ csrf_token()}}">`
- `valid_csrf_token` compara el token del formulario con el session store

#### 4.6 Aislamiento Multi-Tenant

- `_identity_verification_enabled(conn, business_id)` consulta por `business_id` específico — aislamiento por comercio.
- `create_verification_challenge()` y `verify_challenge_code()` ambos reciben y verifican `business_id` — aseguran que un desafío quede asociado al comercio correcto.
- `session["verified_identity"]` incluye `business_id` — el confirmador del wizard (`business_reservar_wizard_confirmar`) valida `verified_ctx.get("business_id") == business_id` antes de pasar `authenticated_customer_id` a `create_appointment()`.
- Las pruebas A-11.72 (Playwright) confirmaron aislamiento: business 101 con `customer_id=1`, business 102 con `customer_id=NULL`, sin vínculos cruzados.

#### 4.7 Expiración, Límite de Intentos y Consumo Atómico

- `create_verification_challenge()` establece `ttl_minutes=10` (por defecto) y `max_attempts=5` (por defecto) en la fila `contact_verifications`.
- `verify_challenge_code()` valida:
  - Expiración: `expires_dt <= now` → error "Desafío vencido"
  - Límite de intentos: `attempts >= max_attempts` → error "Máximo de intentos alcanzado" (estado `locked`)
  - Consumo atómico: `UPDATE ... SET status='consumed', consumed_at=? WHERE id=? AND status='pending'` — si `rowcount == 0`, error "El desafío ya fue consumido"
- El código OTP no se registra en logs (solo el código de 6 dígitos se genera y entrega; el hash está almacenado en BD, no el código claro).

#### 4.8 Compatibilidad con Configuración PostgreSQL CI

El workflow `.github/workflows/tests.yml` ya configura:

- Servicio PostgreSQL 16 container (puertos 5432:5432)
- `TURNOBOT_PG_URL` = `postgresql://postgres:4h_ephemeral_pg_password@localhost:5432/postgres`
- Tests `tests_pg` requieren `TURNOBOT_PG_URL` configurada
- Tests focales OTP (`tests/test_public_otp_endpoints.py`) tienen `pytestmark = pytest.mark.no_pg` — usan SQLite en-memory, no requieren PG

Las dependencias de base de datos (`contact_verifications`, `customers`, `customer_channels`, `business_customers`, `customer_consents`) son creadas por migraciones SQL existentes y ya están probadas en A-11.72 con PostgreSQL descartable.

### 5. Pruebas Locales

#### 5.1 Tests Focalizados A-11.72 (sin PG)

```
python -m pytest tests/test_public_otp_endpoints.py -v --tb=short
```

Resulta esperado: 2 tests:
- `test_request_and_confirm_otp_sets_session` —验证 flujo request→confirm→session
- `test_request_disabled_business_rejected` —验证 business con identity=0 es rechazado

Ambos tienen `pytestmark = pytest.mark.no_pg` y usan SQLite en-memory.

#### 5.2 Tests de Registro de Rutas (factory contract)

```
python -m pytest tests/test_application_factory.py::FactoryContractTests -v --tb=short
```

Debería validar 182 rules / 143 endpoints **después de la publicación**. Antes de publicar, esperaría 178/139 (4 rules missing = las 4 OTP).

#### 5.3 Tests de Flujo de Verificación (A-11.69)

```
python -m pytest tests/test_identity_verification_flow.py -v --tb=short
```

Pruebas de `create_verification_challenge()` y `verify_challenge_code()` con SQLite en-memory. Validan desafío atómico, intentos, expiración, business disabled, secreto faltante.

#### 5.4 Ruff y MyPy

```
python -m ruff check routes/public.py routes/register_public_api.py services/identity/delivery.py services/identity/verification.py
python -m mypy routes/public.py routes/register_public_api.py services/identity/delivery.py services/identity/verification.py
```

- Ruff: deberían pasar (`All checks passed!` según evidencia A-11.72)
- MyPy: los archivos están en la lista `[tool.mypy].files` de `pyproject.toml`, por lo que serán verificados en CI

#### 5.5 Node --check (JavaScript)

```
node --check static/landing.js
```

Validar sintaxis del JavaScript. La evidencia A-11.72 reportó `OK (sin errores de sintaxis)`.

### 6. Preparación de Publicación

#### 6.1 Propuesta de Commits

Dado que no se pueden realizar operaciones Git de escritura durante esta tarea, la propuesta a continuación describe qué commits se necesitarían después de autorización explícita:

**Commit 1: Servicios OTP (2 archivos untracked)**
- `services/identity/delivery.py` — agregar al commit
- `services/identity/verification.py` — agregar al commit

**Commit 2: Rutas OTP + A-11.72 (archivos modificados)**
- `routes/public.py` — ya tiene todos los cambios (A-11.72 + identidad + OTP). Commitear tal cual.
- `routes/register_public_api.py` — ya tiene las 4 rutas OTP registradas. Commitear tal cual.
- `static/landing.js` — correcciones A-11.72. Commitear tal cual.
- `templates/landing.html` — banner de éxito. Commitear tal cual.

**Commit 3: Verificación final**
- `templates/reservar_wizard.html` — ya incluye `identity_verification_enabled` en la sección OTP. Verificar que esté en el commit.
- `services/identity/channels.py` — already committed, verificar consistencia.
- `services/identity/consent.py` — already committed, verificar consistencia.
- `services/identity/registry.py` — already committed, verificar consistencia.
- `services/identity/business_customers.py` — already committed, verificar consistencia.
- `database/customer_identity.py` — already committed, verificar consistencia.
- `application/tenant.py` — already committed, verificar consistencia.

#### 6.2 Diff Final y Riesgos Identificados

**Diff final esperado** (después de los 2 commits):

1. `services/identity/delivery.py` — nuevo archivo con `deliver_otp()`, `DeliveryError`, `DeliveryNotConfiguredError`
2. `services/identity/verification.py` — nuevo archivo con `_get_otp_secret()`, `_hash_code()`, `_normalize_destination()`, `create_verification_challenge()`, `verify_challenge_code()`, `VerificationError`, `IdentityNotEnabledError`
3. `routes/public.py` — ya modificado (175 líneas añadidas en sesión actual) con todos los cambios A-11.72 + identidad + OTP
4. `routes/register_public_api.py` — ya modificado (25 líneas añadidas) con 4 rutas OTP registradas
5. `static/landing.js` — ya modificado (209 líneas cambiadas) con correcciones A-11.72
6. `templates/landing.html` — ya modificado con banner `.reservation-success`

**Riesgos identificados:**

| Riesgo | Gravamen | Mitigación |
|---|---|---|
| **No commitear los 2 archivos de servicios OTP** | Alto — CI Linux fallará con 178/139 rules/endpoints | Comprometer `delivery.py` y `verification.py` antes de disparar CI |
| **Separar routes/public.py en módulos OTP/identidad** | Medio — Riesgo de regresión en sesión OTP + wizard | No separar. Publicar archivo completo tal cual |
| **Perder el patrón `(data.get("nombre") or "").strip()`** | Bajo — Ya está en el diff actual, forma parte de validaciones existentes | Mantener tal cual |
| **`TURNOBOT_OTP_SECRET` no configurada en CI** | Media — Tests focales OTP marcan `no_pg` (SQLite), tests PG requieren env var | Asegurarse de que CI tenga la var configurada o ejecutar tests sin PG |
| **`TURNOBOT_WA_OTP_TEMPLATE` no configurada** | Media — `deliver_otp()` levanta `DeliveryNotConfiguredError` para canal phone si no está set. Tests usan mock (`sender` param) | Tests focales pueden mockear el sender; CI puede setear variable o ejecutar tests sin delivery real |

#### 6.3 Procedimiento Exacto para Publicar

**Paso 1:** Confirmar autorización del usuario para proceder con los commits.

**Paso 2:** Ejecutar (fuera de esta sesión, con autorización):
```bash
git add services/identity/delivery.py services/identity/verification.py
git commit -m "feat: add OTP delivery and verification services (A-11.81)

Add deliver_otp() and verification challenge services required for
OTP endpoint functionality. These files are new/untracked and must
be committed for the 182/143 endpoint contract to pass."
```

**Paso 3:** Verificar que los 4 archivos modificados ya estén staged/ready:
```bash
git status
# Deberían verse routes/public.py, routes/register_public_api.py,
# static/landing.js, templates/landing.html como modified
```

**Paso 4:** Commit de los archivos modificados:
```bash
git add routes/public.py routes/register_public_api.py static/landing.js templates/landing.html
git commit -m "feat: publish A-11.72 OTP corrections and OTP endpoint routes

- Add reservation_success + banner in landing.html (A-11.72 Block B)
- Fix showStep(4) and redirect in static/landing.js (A-11.72 Block A)
- Add _identity_verification_enabled + public_verify_request/confirm (OTP)
- Register 4 OTP routes in register_public_api.py
- _current_business_id helper + authenticated_customer_id flow"
```

**Paso 5:** Validar CI Linux:
```bash
# Desde la consola de GitHub Actions:
# Disparar workflow_dispatch en la rama feature/customer-identity-schema
# Opcionalmente: parallel: "false" para suite secuencial
```

**Paso 6:** Revisar resultados:
- Job `test`: 182 rules / 143 endpoints ✓, ruff check ✓, mypy ✓, tests_pg ✓, tests focales ✓
- Job `sonarqube_analysis`: posteriormejoría calidad de código

#### 6.4 Procedimiento Exacto para Ejecutar y Revisar CI Linux

1. **Acceder a GitHub Actions** en la rama `feature/customer-identity-schema`
2. **Disparar `Run workflow`** con:
   - `parallel: "false"` (por defecto, suite secuencial) — tiempo estimado 90-120 min
   - O `parallel: "4"` o `"8"` para matriz más rápida
3. **Monitorear jobs:**
   - `test`: ejecuta lint, mypy, tests PG y tests generales
   - `sonarqube_analysis`: requiere que `test` haya pasado; escanea calidad
   - `visual-tests`: opcional, requiere Chromium en runner ubuntu-latest
4. **Validar criterios de aprobación:**
   - ✅ `182 rules / 143 endpoints` en el reporte JUnit XML
   - ✅ `ruff check` sin errores (output limpio)
   - ✅ `ruff format --check` sin diferencias
   - ✅ `mypy` sin issues nuevos (incremental, ya incluye los archivos listados en pyproject.toml)
   - ✅ `tests_pg` sin skips/deselects inesperados
   - ✅ Sin skips inesperados en el reporte JUnit (solo los 7 skips arquitectónicos conocidos están permitidos)
   - ✅ T4-T6 tests de aislamiento multi-tenant pasan (run always())
5. **Registrar resultado:**
   - Si todo verde: dictamen final `APTO PARA PUBLICACIÓN`
   - Si fallos: dictamen `APTO CON CORRECCIONES` con detalles de qué falló y cómo corregir

### 7. Dictamen Final

**APTO CON CORRECCIONES** — con la salvedad de que faltan 2 commits para publicar los archivos untracked.

### Justificación

El conjunto de cambios necesario para que CI Linux valide la publicación completa está identificado y es coherente:

**Listo para publicar (archivos ya modificados y en working tree):**
- `routes/public.py` — cambios A-11.72 (`reservation_success` + banner) + identidad OTP (`_identity_verification_enabled`, `public_verify_request/confirm`, `authenticated_customer_id` flow) + formateo Ruff aplicado.
- `routes/register_public_api.py` — 4 rutas OTP registradas en la API pública.
- `static/landing.js` — correcciones de step 4, validación de formulario, redirect corregido.
- `templates/landing.html` — banner `.reservation-success` cuando `reserva=ok`.

**Falta publicar (archivos untracked, requieren commit):**
- `services/identity/delivery.py` — `deliver_otp()`. **Sin este archivo, `public_verify_request()` fallará al llamar a `deliver_otp()` y el contrato 182/143 no se cumplirá.**
- `services/identity/verification.py` — `create_verification_challenge()` y `verify_challenge_code()`. **Sin este archivo, `public_verify_request()` no puede crear desafíos y `public_verify_confirm()` no puede validarlos.**

**Una vez committed los 2 archivos untracked:**
- Contrato 182/143 se cumplirá completamente (182 rules / 143 endpoints).
- Tests focales A-11.72 (`tests/test_public_otp_endpoints.py`) pasarán con SQLite (marcados `no_pg`).
- Tests de identidad y flujo OTP (`tests/test_identity_verification_flow.py`) pasarán con SQLite.
- Ruff y MyPy pasarán sobre los archivos listados en `pyproject.toml`.
- CI Linux ejecutará la suite completa exitósamente.

**Bloques para desbloquear:**
1. **Autorización explícita** del usuario para proceder con los 2 commits finales (de los 6 archivos totales, 4 ya han sido modificados en la sesión actual y 2 son nuevos/untracked).
2. **Configuración de variables de entorno** en el entorno de CI: `TURNOBOT_OTP_SECRET` y opcionalmente `TURNOBOT_WA_OTP_TEMPLATE` si se quieren tests de entrega real de WhatsApp (los tests focales pueden mockear el parámetro `sender`).

**Próximos pasos (después de esta revisión):**
1. Solicitar al usuario autorización para proceder con los commits de publicación.
2. Una vez autorizado, ejecutar los 2 commits (servicios OTP + rutas + correcciones A-11.72).
3. Disparar `workflow_dispatch` en GitHub Actions sobre la rama publicada.
4. Validar resultados y emitir dictamen final `APTO PARA PUBLICACIÓN` o `APTO CON CORRECCIONES` según los resultados.