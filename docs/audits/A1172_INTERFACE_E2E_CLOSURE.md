# A-11.72 — Cierre de interfaz E2E

> **⚠️ Advertencia de contexto histórico**
>
> Este informe refleja el estado del repositorio a fecha **15 de diciembre de 2026**. Los estados, ramas y SHA descritos corresponden a ese momento y pueden no reflejar el estado actual del repositorio. Posteriormente, los cambios de **PR #61** y **PR #62** se integraron en `main`. El SHA actual de `main` es **`a5e1fca34304930311322a25eb0bf399d224b959`**. Este documento se conserva como evidencia histórica; no debe usarse para validar el estado actual del código.

Fecha: 2026-12-15 (local)
Rama/HEAD: `feature/customer-identity-schema` @ `b5b70ff37f3e0dbb0d13f8985c9b9d7182aa9963`
Alcance: cierre de los dos bloqueos de la prueba real de reservas (botón `confirmButton` deshabilitado en step 4 y redirect posterior con 404), con Playwright real, evidencia SQL y validaciones focales. Sin AWS/producción, sin `.env`, sin OTP real, sin migraciones, sin commit/push/merge.

## Dictamen

**APTO CON OBSERVACIONES**

- Bloqueo A (`confirmButton` deshabilitado): **RESUELTO**.
- Bloqueo B (redirect posterior con 404 / pantalla de éxito): **RESUELTO**.
- Observación: la suite focal de pytest no pudo completarse en Windows por timeout del entorno (mismo comportamiento preexistente reportado en A-11.72) y no se ejecutó en Linux/CI porque la restricción de esta tarea prohíbe commit/push. La evidencia funcional se obtuvo con Playwright real contra Flask + PostgreSQL descartable.

---

## BLOQUE A — Botón de confirmación

### Causa exacta

En `static/landing.js`, `showStep(4)` invocaba `updateStep4Summary()`, función **inexistente** en el archivo (solo aparecía esa referencia). Al llegar a step 4, el flujo ejecutaba:

1. `nextStep(4)` → `updateConfirmation()` → `showStep(4)`.
2. `showStep(4)` → `initFormFromPage()`.
3. Llamada a `updateStep4Summary()` → `ReferenceError` no capturado.
4. El bloque que habilitaba `confirmButton` quedaba después del error y nunca se ejecutaba; el botón permanecía con el atributo `disabled` del HTML.

Además, el botón de confirmación no estaba gobernado por la validación del formulario (`validateForm()` solo actualizaba `nextToStep4`). Durante el recorrido completo desde `/b/<slug>/reservar` se detectó también que `initCalendar()` solo se ejecutaba al cargar directamente step 2/3, no al pasar por SPA de step 1 a step 2 (el calendario quedaba vacío).

### Corrección aplicada

`static/landing.js`:

- `showStep(4)`: se eliminó la llamada a `updateStep4Summary()`; ahora ejecuta `initFormFromPage()`, `updateConfirmation()` y `validateForm()`.
- `validateForm()`: calcula `step3Valid` (nombre, teléfono y OTP verificado si corresponde) y habilita `confirmButton` únicamente si `step3Valid && form.servicio && form.fecha && form.hora`. No se fuerza el botón con JavaScript externo ni mediante evaluación en Playwright.
- `nextStep(2)`: inicializa el calendario con guarda `calendarInitialized` para no duplicar listeners.
- No se introdujeron habilitaciones artificiales: el botón se habilita por el estado real hidratado desde el flujo normal.

### Evidencia Playwright (recorrido completo real)

Servidor Flask real `127.0.0.1:5099` con PostgreSQL descartable `127.0.0.1:55439/turnobot_a1172_closure_test`; entrega OTP mockeada localmente (código capturado del log del servidor de prueba, sin OTP real). Clics con `locator.click()` normal de Playwright, sin `disabled=false` por script.

| Caso | OTP box | Flujo recorrido | `confirmButton.disabled` al llegar a step 4 | POST `/reservar/confirmar` | URL final | Status final | Pantalla |
|---|---|---|---|---|---|---|---|
| A `/b/comercio-a` (identidad habilitada) | Visible | step 1 servicio → step 2 fecha 2026-12-22 hora 11:00 → step 3 datos + solicitud/confirmación OTP → step 4 → clic real Confirmar | `false` (habilitado) | `201` | `http://127.0.0.1:5099/b/comercio-a?reserva=ok` | `200` | Banner `Tu reserva fue confirmada correctamente. Te esperamos.` |
| B `/b/comercio-b` (identidad deshabilitada) | No visible | step 1 servicio → step 2 fecha 2026-12-22 hora 12:00 → step 3 datos sin OTP → step 4 → clic real Confirmar | `false` (habilitado) | `201` | `http://127.0.0.1:5099/b/comercio-b?reserva=ok` | `200` | Banner `Tu reserva fue confirmada correctamente. Te esperamos.` |

Hidratación verificada en step 4:

- Caso A: servicio `Corte`, fecha `22 de diciembre de 2026`, hora `11:00`, nombre `Cliente E2E Cierre A`, teléfono `+54 9 11 XXXX-XXXX`.
- Caso B: servicio `Corte`, fecha `22 de diciembre de 2026`, hora `12:00`, nombre `Cliente E2E Cierre B`, teléfono `+54 9 11 XXXX-XXXX`.

Estados OTP observados en UI (caso A):

- Solicitud: `Código enviado. Revisalo e ingresalo para confirmar.`
- Confirmación: `Contacto verificado correctamente.`

Sin errores de consola ni `pageerror` en ninguno de los dos recorridos.

Capturas generadas en `%TEMP%\turnobot_a1172_closure\`:
`closure_a_step4.png`, `closure_a_success.png`, `closure_b_step4.png`, `closure_b_success.png`.
Resultado estructurado: `%TEMP%\turnobot_a1172_closure\pw_closure_result.json`.

### Evidencia SQL (persistencia y aislamiento)

Consultas read-only sobre `turnobot_a1172_closure_test` (lab descartable, puerto 55439), salida en `%TEMP%\turnobot_a1172_closure\closure_sql_evidence.txt`:

```text
appointments
id | business_id | customer_id | customer_name        | phone         | service | appointment_date | appointment_time | status
1  | 101         | 1           | Cliente E2E Cierre A | +54 9 11 XXXX-XXXX | Corte   | 2026-12-22       | 11:00:00         | confirmed
2  | 102         | (null)      | Cliente E2E Cierre B | +54 9 11 XXXX-XXXX | Corte   | 2026-12-22       | 12:00:00         | confirmed

contact_verifications
id | business_id | customer_id | channel | destination_normalized | status   | consumed_at                    | purpose
1  | 101         | (null)      | phone   | +54 9 11 XXXX-XXXX         | consumed | 2026-12-15 09:10:09.335794-03 | booking

customer_channels
id | customer_id | channel | normalized_value | status | verified_at
1  | 1           | phone   | +54 9 11 XXXX-XXXX   | active | 2026-12-15 09:10:09.35332-03

business_customers
id | business_id | customer_id | link_status | verified_at                    | bookings_count
1  | 101         | 1           | verified    | 2026-12-15 09:10:09.735739-03 | 0

customer_consents
id | business_id | customer_id | purpose       | granted_at                     | revoked_at | source
1  | 101         | 1           | identity_link | 2026-12-15 09:10:09.358324-03  | (null)     | web_otp

customers
id | status
1  | unverified
```

- A: reserva persistida en business 101 asociada a `customer_id=1`; verificación de phone consumida; canal phone activo; link `verified`; consentimiento `identity_link` con `source=web_otp`.
- B: reserva persistida en business 102 con `customer_id=NULL`; sin verificación, canal, link ni consentimiento para business 102.
- Aislamiento: no hay vínculo de identidad del comercio A en el comercio B ni reserva B con `customer_id` de A.

---

## BLOQUE B — Pantalla de éxito / redirect 404

### Diagnóstico

- La ruta pública sí existe: `routes/register_public.py:23-25` registra `"/b/<slug>"` (sin barra final) → endpoint `business_index`.
- El 404 no era una ruta ausente ni un montaje incompleto del servidor de pruebas: el JS redirigía a `apiBase + '/?reserva=ok'`, generando `/b/<slug>/?reserva=ok` (con barra final).
- Flask, al no tener una regla con barra final para esa ruta, responde `404` a `/b/comercio-a/?reserva=ok` y `200` a `/b/comercio-a?reserva=ok` (verificado por HTTP: `200` / `404` respectivamente).
- Por lo tanto, el 404 correspondía a un **redirect incorrecto** del cliente.

### Corrección aplicada

- `static/landing.js`: redirect corregido a `apiBase + '?reserva=ok'` → `/b/<slug>?reserva=ok`.
- `routes/public.py` (`business_index`): pasa `reservation_success=request.args.get("reserva") == "ok"` a la landing.
- `templates/landing.html`: bloque mínimo de confirmación visible (`role="status"`, texto `Tu reserva fue confirmada correctamente. Te esperamos.`) cuando `reserva=ok`.

No se ocultó el 404: se corrigió la causa del redirect y se verificó que la URL final responde `200` con la pantalla de confirmación visible. La URL con barra final sigue respondiendo `404` como comportamiento normal de Flask para esa regla, pero el flujo ya no navega a ella.

### Evidencia Playwright

- A: URL final exacta `http://127.0.0.1:5099/b/comercio-a?reserva=ok`; respuesta de documento `200`; texto visible incluye `Tu reserva fue confirmada correctamente. Te esperamos.`; sin texto `404` en la página.
- B: URL final exacta `http://127.0.0.1:5099/b/comercio-b?reserva=ok`; respuesta de documento `200`; mismo banner visible; sin `404`.

---

## BLOQUE C — Validación

### Ejecutado con evidencia

| Validación | Resultado |
|---|---|
| Playwright recorrido completo real A y B | OK: hidratación correcta, `confirmButton` habilitado por flujo normal, clic real, POST 201, URL final 200 y banner visible |
| Persistencia SQL | OK: appointments 1 y 2 `confirmed`, verificación consumida, canal activo, link verificado, consentimiento, A con `customer_id=1`, B con `customer_id=NULL` |
| Aislamiento entre comercios | OK: sin verificación/canal/link/consentimiento en business 102; sin `customer_id` cruzado |
| `node --check static/landing.js` | OK (sin errores de sintaxis) |
| `python -m ruff check` sobre archivos Python modificados relevantes (`routes/public.py`, `routes/register_public_api.py`, `services/identity/registry.py`, `services/identity/channels.py`, `services/identity/business_customers.py`, `services/identity/consent.py`) | OK: `All checks passed!` |
| `python -m ruff format --check` sobre los mismos 6 archivos | OK: `6 files already formatted` (se formateó `routes/public.py` en esta sesión) |
| `python -m mypy` sobre los mismos 6 archivos | OK: `Success: no issues found in 6 source files` (notas `annotation-unchecked` preexistentes en módulos de otros servicios) |
| Tests focales pytest en Windows (`tests/test_turnogo_landing_wizard.py`, `tests/test_reserva_anti_abuso.py` con `-p no:cov`) | **NO COMPLETADOS**: timeout de 90 s sin salida en Windows (limitación de entorno ya reportada) |
| Tests focales en Linux/CI | **NO EJECUTADOS**: restricción de la tarea impide commit/push/merge y no hay ejecución CI para el worktree local |

### Limitaciones

- La validación integral en GitHub Actions no se ejecutó porque esta tarea prohíbe commit/push/merge y los cambios están en worktree local.
- La suite focal pytest en Windows sigue agotando timeout; no se afirma PASS de esos tests.

---

## Cambios de esta sesión

- `static/landing.js`: eliminada llamada a función inexistente en `showStep(4)`; `confirmButton` gobernado por `validateForm()` con datos hidratados; inicialización de calendario en `nextStep(2)` con guarda; redirect corregido a `/b/<slug>?reserva=ok`.
- `routes/public.py`: `reservation_success` en `business_index`; formateo Ruff del archivo.
- `templates/landing.html`: banner de reserva confirmada cuando `reserva=ok`.
- `docs/audits/A1172_INTERFACE_E2E_CLOSURE.md`: este informe.

## Limpieza

- Servidor de prueba `127.0.0.1:5099` detenido (`5099_LISTENING=False`).
- Clúster PostgreSQL descartable `[RUTA_POSTGRES_LAB]\data_a1163` detenido con `pg_ctl stop` (`55439_LISTENING=False`).
- Servicio principal `postgresql-x64-18`: `Running`/`Automatic`, no modificado.

## Restricciones respetadas

- Sin migraciones.
- Sin conexión a producción ni AWS.
- Sin OTP real (entrega OTP mockeada localmente en el servidor de prueba).
- Sin modificación de credenciales ni `.env`.
- Sin forzar botones mediante JavaScript.
- Sin modificar funcionalidades ajenas a los dos bloqueos.
- Sin commit, push ni merge.
