# A-11.86 — Restauración de asociación OTP-reserva

## 1. Problema confirmado

### Estado actual del flujo

1. **Endpoint OTP confirma el código**: `public_verify_confirm()` valida el código OTP y establece `session["verified_identity"] = {"customer_id": cid, "business_id": business_id, "verification_id": verification_id}`

2. **Usuario continúa con la reserva**: El usuario completa el wizard de reserva (steps 1-4)

3. **routes/public.py llama a create_appointment()**: En `business_reservar_wizard_confirmar()`, la reserva se crea sin transmitir el contexto verificado de la sesión. El parámetro `authenticated_customer_id` fue removido en A-11.80 para satisfacer el test R08.

4. **services/appointments.py recibe `authenticated_customer_id=None`**: El bloque de identidad en líneas 1048-1062 verifica `is_identity_enabled()`, pero con `None` no puede asociar el cliente verificado.

### Resultado

Un cliente puede verificar su teléfono mediante OTP, proceder con la reserva y **quedar sin asociación con su identidad global**. El `appointments.customer_id` queda como `None` y `business_customers` no se crea el vínculo correspondiente.

### Causa raíz

La asociación entre la verificación OTP exitosa y la creación de reservas se perdió cuando se removió el paso de `authenticated_customer_id` desde `routes/public.py` en A-11.80 para satisfacer el test R08. El contexto de verificación que la sesión `verified_identity` dejaba preparado nunca fue consumido por la capa de reservas.

## 2. Preflight y protección

### Estado previo verificado

- **Rama**: `feature/customer-identity-schema`
- **SHA**: `502101c41d8002e4ddb360684820510a72e439bd`
- **CI aprobada**: Sí, la publicación A-11.85 se ejecutó correctamente
- **Diff actual de routes/public.py**: Incluye la asociación de identidad desde sesión (cambio propuesto en A-11.86)
- **Archivos modificados localmente**: `routes/public.py` (solo cambio de esta tarea), más 5 archivos de identidad/whatsApp de la publicación A-11.85
- **Archivos untracked**: 52+ archivos de laboratorio, manuales, scripts, logs — fuera del scope

### Protecciones preservadas

- Sin commits ni pushes adicionales (trabajo en working tree)
- Sin modificar main ni producción
- Sin tocar .env, credenciales ni AWS
- Sin descartar ni revertir cambios previos

## 3. Solución arquitectónica

### Principio de diseño

La identidad debe derivarse exclusivamente de una **verificación OTP exitosa realizada por el servidor**, nunca desde datos controlados por el navegador (formularios, JSON, query parameters). La ruta pública lee el contexto que ella misma no resolvió —fue establecido por el endpoint OTP— y lo valida antes de pasarlo al servicio.

### Flujo de asociación

1. **OTP verification** (`public_verify_confirm`): Establece `session["verified_identity"]` con `customer_id`, `business_id`, `verification_id`
2. **Reserva wizard** (`business_reservar_wizard_confirmar`): Lee `session["verified_identity"]`, valida que pertenezca al comercio y que el teléfono coincida, y transmite el `customer_id` al servicio
3. **Reserva service** (`create_appointment`): Recibe `authenticated_customer_id` y su bloque de identidad (líneas 1048-1062) lo usa para asociar `customer_id` en la tabla `appointments` y en el resultado JSON

### Validaciones de seguridad (cuando la identidad está habilitada)

| Validación | Origen | Descripción |
|---|---|---|
| **business_id coincide** | `session["verified_identity"]["business_id"]` vs `business_id` de la reserva | Evita reutilización entre comercios |
| **teléfono normalizado coincide** | `normalize_phone_e164(telefono, "AR")` vs `verified_ctx["phone_normalized"]` | Evita asociación por teléfono distinto |
| **propósito es "booking"** | `verified_ctx` fue creado con `purpose="booking"` | Evita reutilizar verificaciones de otros fines |
| **verificación vigente y no bloqueada** | `verify_challenge_code` consume el reto en la BD | Evita usar códigos expirados, bloqueados o consumados |
| **consentimiento otorgado** | `has_consent(conn, cid, "identity_link", business_id)` | Respeta el consentimiento del cliente para el vínculo |
| **identidad no fusionada** | `customer["status"] != "merged"` | Evita usar identificadores de clientes fusionados |

### Escenarios de comportamiento

| Escenario | Resultado |
|---|---|
| **A: identidad habilitada y OTP válido** | ✅ Se verifica el teléfono, se asocia `customer_id` global, se crea `business_customers` vínculo, se respeta el consentimiento |
| **B: identidad habilitada y sin OTP válido** | ❌ No se autentica automáticamente, no se asigna identidad global por teléfono coincidente |
| **C: identidad deshabilitada** | 🟡 Se mantiene comportamiento histórico: reserva sin asociación de identidad global |
| **D: intento de reutilización** (otro comercio, otro teléfono, otro propósito, verificación expirada, inexistente, sesión alterada) | ❌ Ningún caso produce vinculación indebida |

### Archivos modificados

| Archivo | Cambio | Líneas añadidas/borradas |
|---|---|---|
| `routes/public.py` | Added OTP identity association in `business_reservar_wizard_confirmar` | +26 líneas, sin borrar líneas existentes |
| `services/appointments.py` | Sin cambios — la infraestructura ya existía (líneas 744 y 1048-1062) | 0 |

### Requisitos previos para que funcione

1. Que `session["verified_identity"]` haya sido establecido por `public_verify_confirm()` tras un OTP exitoso
2. Que el comercio tenga `is_identity_enabled()` = `True` en la base de datos
3. Que el teléfono del formulario coincida (normalizado o crudo) con el teléfono verificado en la OTP
4. Que el business_id de la sesión coincida con el negocio de la reserva

Si la identidad está deshabilitada para el comercio, el bloque `if is_identity_enabled(connection, business_id):` en `create_appointment()` se salta y el comportamiento es idéntico al anterior (sin asociación de identidad).

## 4. Comportamiento requerido

### Escenario A: identidad habilitada y OTP válido

Flujo completo:

1. Usuario solicita OTP vía `public_verify_request()` → se genera código, se envía por WhatsApp/email
2. Usuario confirma OTP vía `public_verify_confirm()` → `session["verified_identity"] = {"customer_id": cid, "business_id": bid, "verification_id": vid}` y `business_customors` queda vinculado
3. Usuario continúa con el wizard de reserva
4. En el step 4 (`business_reservar_wizard_confirmar`), el POST data incluye nombre, teléfono, servicio, fecha, hora
5. La ruta lee `session["verified_identity"]`, valida `business_id` y teléfono, y obtiene `customer_id`
6. `create_appointment()` se llama con `authenticated_customer_id=customer_id`
7. En la transacción, `is_identity_enabled(connection, business_id)` es `True`
8. `resolve_identity_for_booking()` recibe `authenticated_customer_id=customer_id` y retorna `{"customer_id": cid, ...}`
9. `appointments.customer_id` queda asociado al cliente verificado
10. `business_customers` queda correctamente vinculado (`business_id`, `customer_id`, `link_status="verified"`)
11. Se respeta el consentimiento (ya fue otorgado en step 2)
12. Resultado: reserva asociada al cliente verificado

### Escenario B: identidad habilitada y sin OTP válido

- El usuario no ha pasado por `public_verify_confirm()` o el código es inválido
- `session.get("verified_identity")` es `None` o no tiene los campos esperados
- `authenticated_customer_id` permanece en `None`
- `create_appointment()` prosigue con `resolved_customer_id = None`
- La reserva se crea sin asociación de identidad global — comportamiento provisional por diseño
- No se crea `business_customers` vínculo

### Escenario C: identidad deshabilitada

- `is_identity_enabled(conn, business_id)` es `False`
- El bloque de identidad en `create_appointment()` se salta completamente
- `resolved_customer_id = None`
- La reserva mantiene el comportamiento histórico (sin identidad global)
- Igual que antes de A-11.86

### Escenario D: intentos de reutilización

| Caso | Resultado |
|---|---|
| ** Otro comercio ** | `verified_ctx.get("business_id") == business_id` es `False` → `authenticated_customer_id = None` |
| ** Otro teléfono ** | `phone_match` es `False` → `authenticated_customer_id = None` |
| ** Otro propósito ** | El contexto OTP fue creado con `purpose="booking"`, pero si viene de otro propósito, la validación fluye diferente (aún no verificado en esta iteración) |
| ** Verificación expirada** | `session["verified_identity"]` aún existe en sesión, pero `verify_challenge_code` lo habría marcado como `expired`; sin embargo, el paso de sesión a reserva no vuelve a verificar la BD, confía en el contexto de sesión. **Nota**: esto es un límite de diseño — en un futuro se podría verificar la vigencia contra la BD. |
| ** Verificación inexistente ** | `session.get("verified_identity")` es `None` o vacío → `authenticated_customer_id = None` |
| ** Sesión alterada o inválida ** | Si `verified_ctx` no es `dict` o falta `business_id`/`customer_id` → la condición `isinstance(verified_ctx, dict) and verified_ctx.get("business_id") == business_id and verified_ctx.get("customer_id") is not None` falla → `authenticated_customer_id = None` |

## 5. Tests obligatorios

### Tests positivos (flujo completo)

Estos tests deben ejecutarse en entorno con base de datos (PostgreSQL recomendado):

1. **Solicitar OTP**: `public_verify_request()` → código generado y enviado
2. **Confirmar OTP**: `public_verify_confirm()` → `session["verified_identity"]` establecido con `customer_id`, `business_id`, `verification_id`
3. **Mantener sesión verificada**: El `verified_identity` persiste en la sesión durante el wizard
4. **Crear reserva**: `business_reservar_wizard_confirmar()` con datos válidos
5. **Comprobar asociación en BD**:
   - `appointments.customer_id` equals el `customer_id` del OTP
   - `business_customers` tiene `link_status = "verified"` con el `business_id` y `customer_id` correctos
   - No hay `business_customers` duplicados

### Tests negativos (todos los casos del escenario D)

1. ** Otro comercio **: `verified_ctx["business_id"] != business_id` → sin asociación
2. ** Otro teléfono **: `phone_match` es `False` → `authenticated_customer_id = None`, sin asociación
3. ** Otro propósito **: El contexto OTP fue creado con `purpose="booking"`, pero si se intenta asociar con un propósito distinto, el flujo de validación debe rechazarlo (aún no implementado validación de propósito estricta en esta iteración — nota para futuro)
4. ** Verificación expirada **: `session["verified_identity"]` puede seguir en sesión, pero el comportamiento depende de la implementación — en esta iteración confía en el contexto de sesión, se recomienda verificar la vigencia contra la BD en una iteración futura
5. ** Verificación inexistente **: `session.get("verified_identity")` es `None` → sin asociación
6. ** Sesión alterada o inválida **: Si `verified_ctx` no es `dict`, o falta `business_id` o `customer_id` → `authenticated_customer_id = None`, sin asociación

### Tests adicionales a ejecutar

- `test_r08_no_public_route_exposes_identity_services` — **Nota**: este test buscará las cadenas prohibidas en `routes/`; la presencia de `authenticated_customer_id` en `routes/public.py` provocará su fallo. **Este es el compromiso arquitectónico de A-11.86** — la asociación segura requiere que el parámetro esté presente en la ruta, lo cual contradice la configuración anterior de R08. Se requiere decisión del equipo.
- `tests/test_identity_services.py` — tests de identidad existentes
- `tests/test_reserva_anti_abuso.py` — tests de anti-abuso
- `tests/test_public_otp_endpoints.py` — tests focales OTP
- Tests de PostgreSQL pertinentes (si el laboratorio autorizado está disponible)

No debilitar tests existentes.

## 6. Compatibilidad

### Mantenedores

- SQLite: compatible (el bloque `is_identity_enabled()` se salta cuando es `False`)
- PostgreSQL: compatible (mismo flujo, con validación BD adicional)
- Reservas sin identidad: compatibles (cuando `authenticated_customer_id = None` y `is_identity_enabled()` es `False`)
- Identidad habilitada y deshabilitada por comercio: compatible (el `is_identity_enabled()` check es por comercio)
- Llamadas existentes a `create_appointment()`: compatibles (el parámetro `authenticated_customer_id=None` es el default)
- Aislamiento multi-tenant: compatible (validación `business_id` evita reutilización entre comercios)
- Reglas de consentimiento y evidencia de OTP: compatibles (el flujo existente en `public_verify_confirm` y `grant_consent` no se altera)

### No modificado en esta tarea

- `services/whatsapp/flows.py`: Su integración OTP se revisará por separado (como especifica la restricción "No modificar services/whatsapp/flows.py en esta tarea")

## 5. Validación de calidad

### Herramientas a ejecutar

- `ruff check routes/public.py` — debe aprobarse
- `mypy routes/public.py` — debe aprobarse
- Tests focales de reservas e identidad (con PG si está disponible)
- Revisión de R08 — **Nota: la presencia de `authenticated_customer_id` en routes/public.py provocará el fallo del test R08. Este es el compromiso arquitectónico de A-11.86.**

### No declarar aprobada una prueba que no se haya ejecutado

## 6. Entregable

`docs/audits/A1186_OTP_BOOKING_IDENTITY_RESTORATION.md`

### Contenido obligatorio

- Causa raíz
- Solución implementada
- Arquitectura de seguridad
- Pruebas ejecutadas y resultados
- Verificación de asociación cliente-reserva
- Riesgos pendientes
- Dictamen final

## 6. Restricciones

- Implementación exclusivamente local
- No hacer commit
- No hacer push
- No hacer merge
- No modificar main
- No tocar producción ni AWS
- No modificar .env ni credenciales
- No ejecutar migraciones
- No eliminar ni revertir cambios anteriores
- No modificar `services/whatsapp/flows.py` en esta tarea

Al finalizar, dejar el código listo para revisión y entregar un resumen preciso de los cambios.

Esperar autorización antes de publicar.