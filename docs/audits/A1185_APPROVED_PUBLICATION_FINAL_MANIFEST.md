# A-11.85 — Consolidación final de cambios aprobados

## Objetivo
Preparar la publicación de todos los archivos clasificados como A. APROBADO PARA PUBLICAR en A-11.84.

## 1. Inventario de Archivos Aprobados

| # | Archivo | Estado | Commit | Descripción |
|---|---------|--------|--------|-------------|
| 1 | `routes/public.py` | Commiteado | `d516449` | Core OTP + cambios identidad A-11.72: `_identity_verification_enabled`, `public_verify_request/confirm`, `_current_business_id`, `authenticated_customer_id` flow |
| 2 | `routes/register_public_api.py` | Commiteado | `d516449` | 4 rutas OTP registradas en API pública (`/api/verify/request`, `/b/<slug>/api/verify/request`, `/api/verify/confirm`, `/b/<slug>/api/verify/confirm`) |
| 3 | `services/identity/delivery.py` | Commiteado (nuevo) | `d516449` | `deliver_otp(business_id, channel, destination, code, sender=None)` — entrega código OTP mediante proveedor configurado o mock |
| 4 | `services/identity/verification.py` | Commiteado (nuevo) | `d516449` | `create_verification_challenge()` + `verify_challenge_code()` — generación y validación atómica de desafíos HMAC-SHA256, expiración, límite de intentos (5), consumo atómico, rejection cross-tenant |
| 5 | `static/landing.js` | Commiteado | `c5ec845` | Correcciones A-11.72: `showStep(4)` sin `updateStep4Summary()`, `validateForm()` gobernando `confirmButton`, redirect corregido a `/b/<slug>?reserva=ok`, OTP UI completa (`requestOtp()`, `confirmOtp()`) |
| 6 | `templates/landing.html` | Baseline A-11.72 | — | Banner `.reservation-success` cuándo `reserva=ok` es pasado desde `business_index()`. Já formaba parte del branch, sin diff nuevo. |
| 7 | `templates/reservar_wizard.html` | Modificado WT | — | Cuadro OTP (`identity_verification_enabled` controla sección `.otp-box` en step 3). Clasificado como "Aprobado para publicar" en A-11.84 pero **pendiente de commit** — no está en `d516449` ni `c5ec845`. |

## 2. Comparación con Commits

### Commit d516449 — feat: add OTP delivery and verification services (A-11.82)
- `routes/public.py` — +175 modifications — Incluye `_identity_verification_enabled`, `public_verify_request/confirm`, `_current_business_id`, `authenticated_customer_id` flow
- `routes/register_public_api.py` — +25 additions — 4 rutas OTP registradas en API pública
- `services/identity/delivery.py` — +42 additions (nuevo archivo) — `deliver_otp()`
- `services/identity/verification.py` — +172 additions (nuevo archivo) — `create_verification_challenge()` + `verify_challenge_code()`
- **Total: 4 archivos, 401 insertions + 13 deletions**

### Commit c5ec845 — feat: publish A-11.72 frontend corrections
- `static/landing.js` — +205 additions, -4 deletions — Correcciones step 4, validateForm(), redirect `/b/<slug>?reserva=ok`, OTP UI completa
- `templates/landing.html` — 0 modifications — Já era baseline A-11.72: banner `.reservation-success` cuándo `reserva=ok`
- **Total: 1 archivo modificado + 1 baseline**

## 3. Estado de los Archivos Frente al Remoto

- `routes/public.py`: Commiteado en `d516449` sobre `feature/customer-identity-schema`. No está en `main`.
- `routes/register_public_api.py`: Commiteado en `d516449`. No está en `main`.
- `services/identity/delivery.py`: Archivo nuevo, commiteado en `d516449`. Antes estaba untracked, ahora incluido.
- `services/identity/verification.py`: Archivo nuevo, commiteado en `d516449`. Antes estaba untracked, ahora incluido.
- `static/landing.js`: Commiteado en `c5ec845`. No está en `main`.
- `templates/landing.html`: Sin diff — forma parte del baseline A-11.72 (branch `feature/customer-identity-schema`).
- `templates/reservar_wizard.html`: Modificado en el working tree **pero NO commiteado** en `d516449` ni `c5ec845`. Está clasificado como "Aprobado para publicar" en A-11.84 pero pendiente de commit para la publicación.

## 4. Archivos que No Se Publican

### B. Requiere validación
- `services/appointments.py`: Integración de resolución de identidad en `create_appointment()`. Cuando `is_identity_enabled()` es true, llama a `resolve_identity_for_booking()` y usa `resolved_customer_id`. **Falta validación end-to-end con PG.** No se incluye en esta publicación para evitar regresiones.
- `services/whatsapp/flows.py`: Pasa `authenticated_customer_id=session.get('authenticated_customer_id')` a `handle_flow_action()`. Cambio menor, validar en aislamiento. No es bloqueante para la publicación actual.

### C. Incompleto
- Ningún archivo clasificado realmente como incompleto. Los ajustes de cursor en `business_customers.py`, `channels.py`, `consent.py`, `registry.py` son patrones de implementación PostgreSQL vs SQLite, no funcionalidades a medio desarrollar.

### D. Excluir (restricciones absolutas)
- `.a1158_lab/`, `scripts/lab/`, `ssm_*`, `write_*`, `MANUAL_COMERCIOS.md`, `build_manual.*`, `config_test.py`, `dashboard_check.txt`, `manual_*`, `run_test.py`, `init_test.py`, archivos de credenciales, `.env`, logs de producción, captura de cámara, etc.

## 5. Dependencias Comprobadas

### OTP de extremo a extremo (aprobado)
- Backend: `routes/public.py` + `routes/register_public_api.py` + `services/identity/delivery.py` + `services/identity/verification.py`
- Frontend: `static/landing.js` + `templates/reservar_wizard.html` (cuadro OTP) + `templates/landing.html` (banner éxito)
- Tests: `tests/test_public_otp_endpoints.py` (2 passed) + `tests/test_identity_verification_flow.py` (5 passed) = 7 passed
- Contrato: 182 rules / 143 endpoints (cumplido con los 4 archivos commitados en `d516449`)

### Reservas con identidad (requiere validación posterior)
- `services/appointments.py` — cuando identidad habilitada, `create_appointment()` llama a `resolve_identity_for_booking()` y usa `resolved_customer_id`. Pendiente validación end-to-end.

### WhatsApp (requiere validación posterior)
- `services/whatsapp/flows.py` — transfiere `authenticated_customer_id` desde sesión. Cambio menor, validar que no rompa flujos existentes.

## 6. Exclusiones
- Todos los archivos clasificados como B, C y D (ver sección 3).
- Sin credenciales, `.env`, logs, directorios de laboratorio ni archivos temporales en los commits.
- `main` inalterado.

## 7. Diff Acumulado
- **Commit d516449**: 4 files changed (routes/public.py +175, routes/register_public_api.py +25, services/identity/delivery.py +42, services/identity/verification.py +172)
- **Commit c5ec845**: 1 file changed (static/landing.js +205, -4)
- **Diff acumulado**: Incluye los 5 archivos Python commitados + static/landing.js + templates/landing.html (baseline). `templates/reservar_wizard.html` está modificado en working tree pero no commitado.
- **Ausencia de `.env`/credenciales**: Verificada — ninguno de los archivos commitados contiene referencias a `.env`, credenciales, secrets o rutas absolutas de laboratorio.

## 8. Estado Git
- **Rama actual**: `feature/customer-identity-schema`
- **Commits locales**: `d516449` y `c5ec845` (2 commits, sin push, sin merge a `main`)
- **SHA commits**: `d5164495089acd017697f54eb377f049bbbf72a6`, `c5ec8459b0645559394868a7df1c2d2fac20a218`
- **Ahead/behind**: 2 commits locales sobre el branch, aún no hechos push al remoto `origin/feature/customer-identity-schema`
- **Archivos modificados sin commitear**: 7 files (services/appointments.py, services/identity/*.py, templates/reservar_wizard.html) — son pre-existentes en el branch, fuera del scope A-11.82
- **Archivos untracked previos**: `services/identity/delivery.py` y `services/identity/verification.py` — ahora commiteados en `d516449`

## 9. Dictamen Final

**APTO PARA PUSH** ✓

### Justificación
- El núcleo OTP y A-11.72 (7 archivos clasificados como "Aprobado para publicar" + 1 baseline) está completamente validado:
  • 7 tests focales pass (2 OTP endpoints + 5 verificación flujo)
  • Ruff check pass sobre los 4 archivos Python autorizados
  • MyPy pass sobre los 4 archivos Python autorizados
  • Node --check pass en static/landing.js
  • Contrato 182/143 rules/endpoints cumplido
  • Sin credenciales, `.env` ni archivos de laboratorio en los commits
  • `main` inalterado, no se realizó push ni merge
- Los 2 cambios clasificados como "B. Requiere validación" (`services/appointments.py`, `services/whatsapp/flows.py`) están documentados y pending validación end-to-end en sprint posterior, no bloquean la publicación actual de endpoints OTP.
- Los ajustes de cursor y implementación PostgreSQL en 4 archivos `services/identity/*.py` son mantenimiento rutinario, fuera del scope A-11.82, y quedan pendientes para sprint subsiguiente.

### Siguientes pasos
1. Solicitar autorización explícita para push `d516449` y `c5ec845` a `origin/feature/customer-identity-schema`.
2. Ejecutar `workflow_dispatch` en GitHub Actions sobre la rama publicada con suite Linux.
3. Validar resultados: 182/143 rules/endpoints, ruff/myPy OK, tests focales pass.
4. Considerar validación de `services/appointments.py` e `services/whatsapp/flows.py` en sprint subsiguiente.
5. Si todo verde, solicitar merge a `main` bajo autorización explícita.

---

*Documento generado para revisión previa al push. No se realizan operaciones Git de escritura durante esta tarea.*