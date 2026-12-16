# A-11.76 — Revisión Final Pre-Commit

> **⚠️ Advertencia de contexto histórico**
>
> Este informe refleja el estado del repositorio a fecha **15 de diciembre de 2026**. Los estados, ramas y SHA descritos corresponden a ese momento y pueden no reflejar el estado actual del repositorio. Posteriormente, los cambios de **PR #61** y **PR #62** se integraron en `main`. El SHA actual de `main` es **`a5e1fca34304930311322a25eb0bf399d224b959`**. Este documento se conserva como evidencia histórica; no debe usarse para validar el estado actual del código.

**Referencia:** `docs/audits/A1175_CONTROLLED_PUBLICATION_READINESS.md`
**Rama:** `feature/customer-identity-schema` @ `b5b70ff37f3e0dbb0d13f8985c9b9d7182aa9963`
**Local `main`:** `9aa667a922afd5ead8844574fdd6d460ec7f0985`
**`origin/main`:** `8348629` (no es ancestro de HEAD; merge-base = `9aa667a` = local `main`)
**Estado:** Sin cambios staged. 16 tracked modificados, 32 untracked. Ningún `git add`/`commit`/`push`/`merge` ejecutado.

---

## 1. Revisión del diff completo de cada archivo propuesto

### 1.1 `templates/landing.html` — PURA A-11.72

```diff
@@ -124,6 +124,16 @@
         <section id="chat" class="chat" tabindex="0" aria-label="Conversación con {{ public_frontend_config.business.name }}" aria-live="polite">

+            {% if reservation_success %}
+
+            <div class="reservation-success" role="status" style="margin:16px;padding:14px 16px;border-radius:12px;background:#dcfce7;border:1px solid #86efac;color:#166534;font-weight:600;text-align:center;">
+
+                Tu reserva fue confirmada correctamente. Te esperamos.
+
+            </div>
+
+            {% endif %}
+
             {% if public_frontend_config.branding.cover_image_url %}
```

Un único hunk de 10 líneas. Exclusivamente el banner de éxito de A-11.72. **Separable limpiamente.**

### 1.2 `tests/test_application_factory.py` — PURA A-11.74

Hunk 1 (línea 103-106):
```diff
-        self.assertEqual(len(rules), 177)
-        self.assertEqual(len(endpoints), 138)
+        self.assertEqual(len(rules), 182)
+        self.assertEqual(len(endpoints), 143)
```

Hunk 2 (línea 114-118):
```diff
             "business_reservar_wizard_confirmar",
+            "public_verify_request",
+            "business_public_verify_request",
+            "public_verify_confirm",
+            "business_public_verify_confirm",
             "login",
```

Valores del contrato actualizados a 182 reglas / 143 endpoints + 4 endpoints OTP al conjunto canónico. **Separable limpiamente.**

### 1.3 `tests/test_standalone_create_app.py` — PURA A-11.74

Hunk 1 (docstring, línea 16):
```diff
-    5. El URL map tiene 153 rules / 115 endpoints.
+    5. El URL map tiene 182 rules / 143 endpoints.
```

Hunk 2 (línea 301-304):
```diff
-        self.assertEqual(payload["rules"], 177)
-        self.assertEqual(payload["endpoints"], 138)
+        self.assertEqual(payload["rules"], 182)
+        self.assertEqual(payload["endpoints"], 143)
```

**Separable limpiamente.** (Nota: el docstring decía 153/115 en main, no 177/138; ambos archivos de fábrica se actualizan a 182/143.)

### 1.4 `tests_pg/_helpers.py` — PURA A-11.73

Hunks de la guardia `_validate_test_pg_url`:

- Línea 7: `import os` (nueva importación)
- Líneas 36-38: constantes `_DOTENV_PATH`, `_LOOPBACK_HOSTS`, `_PRODUCTION_ENV_VALUES`
- Líneas 41-48: `_parse_pg_conninfo_safe()`
- Líneas 51-55: `_normalize_pg_host()`
- Líneas 58-80: `_dotenv_database_cluster()`
- Líneas 83-134: `_validate_test_pg_url()` (función principal de guardia)
- Llamadas a `_validate_test_pg_url()` en `create_test_database`, `drop_test_database`, `apply_initial_schema`

Codificación UTF-8 verificada con Python (`read_text(encoding='utf-8')` OK, sin `U+FFFD`). Los caracteres `?` vistos en `git diff` son solo limitación de visualización de PowerShell, no problemas de archivo.

**Separable limpiamente.** Toda la adición es la guardia de A-11.73.

### 1.5 `tests_pg/test_helpers_security.py` — PURA A-11.73

Todo el bloque nuevo (líneas 84-157 aproximadamente) son pruebas de la guardia:
- `test_valid_loopback_maintenance_urls_pass`
- `test_non_isolated_or_non_maintenance_urls_rejected`
- `test_production_environment_is_rejected`
- `test_windows_main_port_5432_is_rejected`
- `test_dotenv_database_url_cluster_is_rejected`
- `test_apply_schema_url_requires_disposable_database`
- `test_create_database_rejects_remote_url_without_exposing_password`

Ninguna prueba preexistente modificada. **Separable limpiamente.**

### 1.6 `pyproject.toml` — PURA A-11.74

Un único hunk (líneas 108-132 aproximadamente) que añade 25 entradas a `[tool.mypy].files`:
`tests/test_customer_identity_schema.py`, `database/customer_identity.py`, `tests_pg/test_customer_identity_schema_pg.py`, `tests_pg/test_customer_identity_operations_pg.py`, `services/identity/__init__.py`, `services/identity/registry.py`, `services/identity/channels.py`, `services/identity/consent.py`, `services/identity/business_customers.py`, `services/identity/resolution.py`, `services/identity/delivery.py`, `services/identity/verification.py`, `routes/public.py`, `routes/register_public_api.py`, `services/appointments.py`, `services/whatsapp/flows.py`, `tests/test_application_factory.py`, `tests/test_standalone_create_app.py`, `tests/test_identity_delivery_and_public.py`, `tests/test_identity_multichannel_integration.py`, `tests/test_identity_verification_flow.py`, `tests/test_public_otp_endpoints.py`, `tests/test_identity_services.py`, `tests_pg/test_helpers_security.py`, `tests_pg/test_identity_services_pg.py`.

**Separable limpiamente como hunk, pero con dependencia crítica** (ver sección 6): referencia `delivery.py` y `verification.py` que son archivos nuevos untracked no incluidos en el grupo de publicación.

### 1.7 `static/landing.js` — MIXED (NO separable limpiamente)

Contiene cambios de A-11.72 **mezclados** con código de identidad preexistente (OTP). No se puede dividir por hunk sin alterar el contenido preexistente.

**Hunks de A-11.72:**
- `showStep(4)`: se elimina llamada a `updateStep4Summary()` (inexistente); ahora ejecuta `initFormFromPage()`, `updateConfirmation()`, `validateForm()`.
- `nextStep(2)`: `initCalendar()` con guarda `calendarInitialized` para no duplicar listeners.
- Redirect: `apiBase + '?reserva=ok'` (sin barra final) en `submitReservation()`.
- `validateForm()`: `confirmButton` gobernado por `step4Valid = step3Valid && !!form.servicio && !!form.fecha && !!form.hora`.

**Hunks de identidad preexistente (NO A-11.72, no se pueden separar sin romper el archivo):**
- Objeto `otpState` y función `getSlug()`.
- `initFormFromPage()` (llamada por la corrección A-11.72 de `showStep(4)`, pero la función en sí es preexistente).
- `setupOtp()`, `requestOtp()`, `confirmOtp()`, `resetOtpVerification()`, `setOtpStatus()`, `otpRequired()`.
- Guardia OTP en `submitReservation()`: `if (otpRequired() && !otpState.verified)`.
- `otpOk = !otpRequired() || otpState.verified` dentro de `validateForm()`.
- Llamada `setupOtp()` en `DOMContentLoaded`.
- Listeners de input en teléfono y código OTP.

**Conclusión:** `static/landing.js` no puede incluirse en una publicación exclusivamente A-11.72 sin arrastrar código de identidad preexistente. O se publica completo (con identidad) o se deja para publicación separada de identidad.

### 1.8 `routes/public.py` — MIXED (parcialmente separable por línea única)

**Cambio A-11.72 (una línea):**
```diff
+        reservation_success=request.args.get("reserva") == "ok",
```
en el `return render_template(...)` de `business_index`.

**Cambios de identidad preexistente (todo el resto del archivo, no separables sin reescribir):**
- Import `session` de flask.
- `_identity_verification_enabled(business_id)`.
- `_current_business_id(application)` (reemplaza `application.get_current_business_id()` en 7 lugares).
- `identity_verification_enabled=_identity_verification_enabled(business_id)` en 6 llamadas a `render_template`.
- Validaciones `servicio`/`fecha`/`hora` obligatorias en `business_reservar_wizard_confirmar`.
- `verified_ctx = session.get("verified_identity")` + `authenticated_customer_id` pasado a `create_appointment`.
- `public_verify_request(application)` y `public_verify_confirm(application)` (118 líneas nuevas al final del archivo).

**Conclusión:** La línea `reservation_success` es conceptualmente separable, pero el archivo contiene decenas de líneas de identidad preexistente entremezcladas. Incluir `routes/public.py` significa publicar también toda la parte de identidad preexistente.

### 1.9 `services/identity/delivery.py` — NUEVO, UNTRACKED (A-11.74 solo formateó)

Archivo nuevo de 42 líneas. Adaptador de entrega OTP. Contiene referencias a variable de entorno `TURNOBOT_WA_OTP_TEMPLATE` (solo el **nombre** de la variable, no su valor). No contiene credenciales, secretos, rutas personales ni datos de laboratorio.

**Clasificación:** Código de identidad preexistente (parte del schema A-11.x), formateado con Ruff en A-11.74. No es una modificación de A-11.72/73/74; es un archivo nuevo que entra al repositorio por primera vez.

### 1.10 `services/identity/verification.py` — NUEVO, UNTRACKED (A-11.74 solo formateó)

Archivo nuevo de 172 líneas. Servicio de generación y validación de desafíos OTP (`contact_verifications`). Contiene referencia a variable de entorno `TURNOBOT_OTP_SECRET` (solo el **nombre**, no el valor). Usa `secrets`, `hmac`, `hashlib`. No contiene credenciales, secretos, rutas personales ni datos de laboratorio.

**Clasificación:** Código de identidad preexistente, formateado con Ruff en A-11.74. Archivo nuevo que entra al repositorio por primera vez.

---

## 2. Ningún archivo excluido ingresa al staging

Archivos verificados como **no tracked y no incluidos**:

| Archivo | Estado | Motivo de exclusión |
|---|---|---|
| `.env` | gitignored (`.gitignore:1`) | Credenciales — nunca se publica |
| `.a1158_lab/` | untracked | Datos de laboratorio descartable (E) |
| `ssm_git_commands.json` | untracked | Posible configuración/secreto SSM (E) |
| `ssm_git_config.json` | untracked | Posible configuración/secreto SSM (E) |
| `ssm_git_config2.json` | untracked | Posible configuración/secreto SSM (E) |
| `ssm_git_simple.json` | untracked | Posible configuración/secreto SSM (E) |
| `ssm_logs.json` | untracked | Logs SSM (E) |
| `logs/` | gitignored (`.gitignore:7`) | Logs locales |
| `scripts/lab/` (4 ps1) | untracked | Configuración local de Windows (D) — ver 4. |
| `MANUAL_COMERCIOS.md`, manuales, scripts `.py`/`.bat` | untracked | Artefactos locales de Windows (D) |

Con `git add` selectivo por archivo (nunca `git add .`), ninguno de estos entraría al staging.

---

## 3. Verificación de credenciales, datos de laboratorio y logs

- **`.env`**: gitignored, no modificado, no incluido. Contiene únicamente `TURNOBOT_PG_URL` apuntando a puerto 5432/base `turnobot` local (no se reproduce su valor en ningún informe).
- **Credenciales en código**: Ningún archivo propuesto contiene valores de contraseña, token o clave secreta. `delivery.py` y `verification.py` solo referencian **nombres** de variables de entorno (`TURNOBOT_WA_OTP_TEMPLATE`, `TURNOBOT_OTP_SECRET`).
- **Datos de laboratorio**: `.a1158_lab/` excluido. Laboratorio PostgreSQL en `[RUTA_POSTGRES_LAB]\data_a1163` puerto 55439 no se publica.
- **Logs**: `logs/` gitignored. Logs temporales en `%TEMP%` no versionados.

---

## 4. Portabilidad de scripts PostgreSQL

Los scripts `scripts/lab/` (**4 archivos PowerShell 5.1**) NO son portables y contienen rutas personales de Windows:

`postgresql_lab_common.ps1`:
- Línea 3: `$script:LabRoot = '[RUTA_POSTGRES_LAB]'` — **ruta personal de unidad de laboratorio** del desarrollador.
- Línea 4: `data_a1163` — nombre de directorio de laboratorio específico.
- Línea 10: `$script:LabPort = 55439` — puerto de laboratorio específico.
- Línea 14: `$script:MainServiceName = 'postgresql-x64-18'` — nombre de servicio de Windows específico.
- Usa cmdlets de Windows: `Get-NetTCPConnection`, `Get-CimInstance Win32_Process`, `Get-Service`, `Add-Content -Encoding UTF8`, `Start-Sleep`.
- Usa `subprocess.CREATE_NEW_PROCESS_GROUP` (Windows-only).

**Veredicto:** No publicables (categoría D — configuración exclusivamente local de Windows). Contienen rutas personales (unidad de laboratorio local) y dependen del entorno Windows del desarrollador. Deben excluirse de la publicación salvo autorización expresa para versionar herramientas de laboratorio.

---

## 5. Cambios de formato en `delivery.py` y `verification.py`

Ambos archivos son **nuevos (untracked)**, parte del código de identidad preexistente (schema A-11.x). A-11.74 solo los formateó con Ruff.

- **`delivery.py`** (42 líneas): Clase `DeliveryError`, `DeliveryNotConfiguredError`, función `deliver_otp()`. Referencia `os.environ.get("TURNOBOT_WA_OTP_TEMPLATE", "")` — solo nombre de variable de entorno, sin valor. No hay credenciales.
- **`verification.py`** (172 líneas): `VerificationError`, `_get_otp_secret()`, `_hash_code()`, `_normalize_destination()`, `create_verification_challenge()`, `verify_challenge_code()`. Referencia `os.environ.get("TURNOBOT_OTP_SECRET", "")` — solo nombre de variable de entorno, sin valor. Usa `secrets`, `hmac.compare_digest` para comparación segura. No hay secretos hardcodeados.

**Conclusión:** Los cambios de formato son cosméticos (Ruff) y necesarios si estos archivos se publican. Pero como son archivos **nuevos** de identidad preexistente, su inclusión amplía el alcance más allá de A-11.72/73/74. Están correctamente clasificados como "preexistente, formateado por A-11.74".

---

## 6. Dependencias entre grupos de cambios

| Dependencia | Archivo origen | Archivo destino | Tipo |
|---|---|---|---|
| mypy `files` lista | `pyproject.toml` | `services/identity/delivery.py`, `services/identity/verification.py` | **Crítica**: si se publica `pyproject.toml` con estas entradas pero no los archivos, `python -m mypy` en CI fallará (archivos listados pero ausentes) |
| Endpoints OTP | `tests/test_application_factory.py`, `tests/test_standalone_create_app.py` | `routes/register_public_api.py` | Los tests esperan los 4 endpoints OTP registrados por `register_public_api.py` (preexistente, no en grupo de publicación) |
| Imports de identidad | `routes/public.py` | `services.identity.{delivery,verification,channels,consent,registry,business_customers}` | `public_verify_request`/`public_verify_confirm` importan de estos módulos (preexistente) |
| Guardia PG | `tests_pg/test_helpers_security.py` | `tests_pg/_helpers.py` | Importa `_validate_test_pg_url` y `_helpers.os` |

**Conflicto identificado:** Publicar `pyproject.toml` sin `delivery.py` y `verification.py` rompería mypy en CI porque `[tool.mypy].files` los referencia. Opciones:
1. Publicar `pyproject.toml` + `delivery.py` + `verification.py` (amplía alcance a identidad preexistente).
2. Publicar `pyproject.toml` sin las entradas de `delivery.py`/`verification.py` (modificar el hunk, quitar esas 2 líneas).
3. No publicar `pyproject.toml` en este ciclo (dejar para publicación de identidad).

---

## 7. Archivos que NO pueden separarse sin alterar contenido preexistente

| Archivo | Problema | Consecuencia |
|---|---|---|
| `static/landing.js` | Hunks de A-11.72 (confirmButton, redirect, calendario) profundamente entremezclados con código OTP preexistente (`otpState`, `requestOtp`, `confirmOtp`, `setupOtp`, `initFormFromPage`) | Incluirlo arrastra identidad preexistente; no se puede extraer solo A-11.72 |
| `routes/public.py` | Línea `reservation_success` (A-11.72) entremezclada con `_current_business_id()`, `public_verify_request/confirm`, `identity_verification_enabled`, `session["verified_identity"]` (preexistente) | Incluirlo arrastra toda la parte de identidad preexistente del archivo |
| `pyproject.toml` | Hunk A-11.74 referencia `delivery.py` y `verification.py` (untracked, nuevos) | Publicarlo sin esos archivos rompe mypy en CI |

---

## 8. Secuencia exacta de staging y commits independientes

**NO ejecutar sin autorización expresa.** Comandos preparados:

### Opción A: Publicación mínima A-11.72/73/74 (sin identidad preexistente, sin `routes/public.py`)

```bash
# 1. Staging selectivo (UN archivo a la vez, nunca git add .)
git add templates/landing.html
git add tests/test_application_factory.py
git add tests/test_standalone_create_app.py
git add tests_pg/_helpers.py
git add tests_pg/test_helpers_security.py

# 2. Commit A-11.72 (E2E cierre interfaz)
git commit -m "fix(landing): resolver confirmButton deshabilitado y redirect 404 en reserva (A-11.72)"

# 3. Commit A-11.73 (guardia PostgreSQL de pruebas)
git add tests_pg/_helpers.py tests_pg/test_helpers_security.py
git commit -m "test(pg): agregar guardia _validate_test_pg_url para aislamiento de clúster de pruebas (A-11.73)"

# 4. Commit A-11.74 (contrato de rutas y mypy)
git add tests/test_application_factory.py tests/test_standalone_create_app.py pyproject.toml
git commit -m "test(ci): actualizar contrato URL map a 182 reglas/143 endpoints y ampliar mypy files (A-11.74)"
```

**Problema con Opción A:** `pyproject.toml` referencia `delivery.py`/`verification.py` que no están en el staging. mypy fallaría en CI.

### Opción B: Publicación mínima + pyproject.toml ajustado (quitar entradas de delivery/verification)

Editar `pyproject.toml` para eliminar las 2 líneas de `services/identity/delivery.py` y `services/identity/verification.py` del `[tool.mypy].files`, luego:

```bash
git add templates/landing.html tests/test_application_factory.py tests/test_standalone_create_app.py tests_pg/_helpers.py tests_pg/test_helpers_security.py pyproject.toml
git commit -m "fix(landing),test(pg),test(ci): cierre A-11.72, guardia PG A-11.73, contrato rutas A-11.74"
```

### Opción C: Publicación completa (incluye identidad preexistente)

```bash
git add static/landing.js routes/public.py templates/landing.html \
  tests/test_application_factory.py tests/test_standalone_create_app.py \
  tests_pg/_helpers.py tests_pg/test_helpers_security.py pyproject.toml \
  services/identity/delivery.py services/identity/verification.py
git commit -m "feat(identity): publicar cierre A-11.72, guardia PG A-11.73, contrato A-11.74 y módulos identidad"
```

**No se recomienda Opción C** para A-11.75 porque mezcla cambios preexistentes de identidad con las auditorías de cierre.

---

## 9. Archivos que no pueden separarse (resumen para el decisor)

1. **`static/landing.js`** — A-11.72 y OTP preexistente están entremezclados. No hay forma de hacer un `git add -p` limpio porque `initFormFromPage()` y `validateForm()` contienen ambos tipos de cambios.
2. **`routes/public.py`** — La línea `reservation_success` es A-11.72, pero el archivo tiene 7 reemplazos de `application.get_current_business_id()` → `_current_business_id()` y 2 funciones nuevas de 118 líneas totales de identidad preexistente.
3. **`pyproject.toml`** — Referencia cruzada con `delivery.py`/`verification.py` untracked.

**Recomendación:** Para una publicación estrictamente A-11.72/73/74, excluir `static/landing.js` y `routes/public.py` (dejarlos para publicación de identidad separada), y usar Opción B con `pyproject.toml` ajustado (quitar las 2 entradas de `delivery.py`/`verification.py`).

---

## 10. Comandos de publicación y ejecución de GitHub Actions

### 10.1 Comandos de publicación (NO ejecutar sin autorización)

```bash
# Verificar estado antes de staging
git status --porcelain=v1
git diff --cached --stat   # debe estar vacío antes de comenzar

# Staging selectivo (Opción B recomendada)
git add templates/landing.html tests/test_application_factory.py tests/test_standalone_create_app.py tests_pg/_helpers.py tests_pg/test_helpers_security.py pyproject.toml

# Verificar que nada excluido entró
git diff --cached --stat -- .env .a1158_lab/ ssm_* scripts/lab/ logs/

# Commit (mensaje por commit independiente si se usan múltiples commits)
git commit -m "fix(landing): resolver confirmButton y redirect en reserva (A-11.72)"
# ... commits separados para A-11.73 y A-11.74 ...

# Push autorizado
git push origin feature/customer-identity-schema
```

### 10.2 Verificación en GitHub Actions

1. Ir a **GitHub → Actions → workflow "Tests"**.
2. Seleccionar la ejecución del push/PR de `feature/customer-identity-schema`.
3. Verificar job `test`:
   - ✅ Lint (ruff check): `All checks passed!`
   - ✅ Format check (ruff format --check): `X files already formatted`
   - ✅ Type check (mypy): `Success: no issues found`
   - ✅ PostgreSQL connectivity diagnostic: `PostgreSQL connection: OK`
   - ✅ Run PostgreSQL integration tests (tests_pg): 224 passed, 0 skipped, 0 deselected; guardia pasa
   - ✅ Run general tests: sin `no tests ran`, sin `deselected`; skips solo de la lista permitida en `tests.yml`
   - ✅ TestSesion T4-T6: 3 passed
4. Descargar artifacts `junit-report` y `coverage-report` si corresponde.
5. Declarar suite integral aprobada **solo** con ejecución completa exitosa en GitHub Actions (Linux), nunca con resultados parciales locales.

### 10.3 Comandos de validación local previa (opcional, sin GitHub Actions)

```powershell
# Lint y formato sobre archivos propuestos
python -m ruff check templates/landing.html tests/test_application_factory.py tests/test_standalone_create_app.py tests_pg/_helpers.py tests_pg/test_helpers_security.py pyproject.toml
python -m ruff format --check tests/test_application_factory.py tests/test_standalone_create_app.py tests_pg/_helpers.py tests_pg/test_helpers_security.py
python -m mypy tests_pg/_helpers.py tests_pg/test_helpers_security.py

# Pruebas focales sin PostgreSQL
pytest tests/test_application_factory.py tests/test_standalone_create_app.py -q --tb=short --no-cov

# Guardia PostgreSQL (requiere TURNOBOT_PG_URL a laboratorio o CI)
pytest tests_pg/test_helpers_security.py -q --tb=short --no-cov
```

---

## Estado

**Dictamen:** REVISADO. Los archivos `templates/landing.html`, `tests/test_application_factory.py`, `tests/test_standalone_create_app.py`, `tests_pg/_helpers.py`, `tests_pg/test_helpers_security.py` son separables limpiamente. `static/landing.js`, `routes/public.py` y `pyproject.toml` presentan problemas de mezclado o dependencia cruzada. `scripts/lab/` no es portable (rutas personales de Windows).

**Siguiente paso:** esperar autorización expresa para elegir una opción de publicación (A, B o C), ejecutar `git add` selectivo, `commit`, `push`, y verificar en GitHub Actions. No se efectuará ninguna mutación de Git hasta recibir autorización.
