# A-11.79 — Diagnóstico de discrepancia URL map en CI

**Referencia:** `docs/audits/A1176_FINAL_COMMIT_REVIEW.md`, `docs/audits/A1175_CONTROLLED_PUBLICATION_READINESS.md`
**Rama:** `feature/customer-identity-schema`
**Commit remoto actual:** `ddcb6d7` (A-11.77 fix mypy)
**Commit base:** `b5b70ff` (origen de la rama)
**Estado:** Sin cambios staged. Última ejecución CI #337 falló en `tests/test_application_factory.py` y `tests/test_standalone_create_app.py` con `178 != 182`.

---

## 1. Tabla de rutas y métodos HTTP comprobados

Inspección de `routes/register_public_api.py` (versión local, no publicada), líneas 142-165:

| # | Ruta | Endpoint | Métodos declarados | HEAD/OPTIONS automáticos |
|---|---|---|---|---|
| 1 | `/api/verify/request` | `public_verify_request` | POST | No (solo POST declarado) |
| 2 | `/b/<slug>/api/verify/request` | `business_public_verify_request` | POST | No |
| 3 | `/api/verify/confirm` | `public_verify_confirm` | POST | No |
| 4 | `/b/<slug>/api/verify/confirm` | `business_public_verify_confirm` | POST | No |

- Cada `app.add_url_rule()` declara explícitamente `methods=["POST"]`.
- Flask/Werkzeug no añade HEAD automáticamente a rutas con `methods` restringido a POST (HEAD solo se añade por defecto cuando `methods=["GET"]` o no se especifica).
- OPTIONS no se añade automáticamente salvo vistas basadas en clase con `provide_automatic_options`.
- No existen registros duplicados ni conflictos de endpoint: los 4 endpoints son únicos y las rutas son distintas.

### Conteo de reglas

- Base `b5b70ff`: 178 reglas / 139 endpoints
- Con las 4 rutas OTP: 178 + 4 = 182 reglas / 139 + 4 = 143 endpoints
- Los tests en commit `a1ce19f` esperan 182 / 143
- CI en commit `ddcb6d7` produce 178 / 139 → **faltan exactamente las 4 rutas OTP**

---

## 2. Inventario de importaciones y dependencias

### `routes/register_public_api.py` (modificado local, NO publicado)

| Símbolo importado | Módulo origen | ¿Existe en working tree? | ¿Publicado en rama? | ¿Depende de modificación local no publicada? |
|---|---|---|---|---|
| `public_verify_confirm`, `public_verify_request` | `routes.public` | Sí | No (versión base en git) | Sí — versión local tiene las funciones OTP |
| `api_cancelar`, `api_disponibilidad`, … | `routes.public_api` | Sí | Sí | No |

### `routes/public.py` (modificado local, NO publicado)

| Símbolo importado | Módulo origen | ¿Existe en working tree? | ¿Publicado en rama? | ¿Depende de modificación local no publicada? |
|---|---|---|---|---|
| `abort, g, jsonify, render_template, request, session` | `flask` | Sí | Sí | No |
| `contact_limit_response, register_form_render` | `application.requests` | Sí | Sí | No |
| `enforce_public_booking_abuse_checks` | `routes.booking_abuse` | Sí | Sí | No |
| `app` (como `application`) | `app` | Sí | Sí | No |
| `visual_identity` | `services` | Sí | Sí | No |
| `is_identity_enabled` | `database.customer_identity` | Sí | Sí | No |
| `get_connection` | `database.database` | Sí | Sí | No |
| `valid_csrf_token` | `extensions` | Sí | Sí | No |
| `IdentityNotEnabledError` | `services.identity.business_customers` | Sí | No | Sí — modificado localmente |
| `DeliveryError, deliver_otp` | `services.identity.delivery` | Sí | **No** (untracked, nuevo) | Sí — nuevo archivo no publicado |
| `VerificationError, create_verification_challenge` | `services.identity.verification` | Sí | **No** (untracked, nuevo) | Sí — nuevo archivo no publicado |
| `add_channel, verify_channel` | `services.identity.channels` | Sí | No | Sí — modificado localmente |
| `grant_consent, has_consent` | `services.identity.consent` | Sí | No | Sí — modificado localmente |
| `create_customer, find_customer_by_verified_channel` | `services.identity.registry` | Sí | No | Sí — modificado localmente |

### `services/identity/delivery.py` (nuevo, untracked, NO publicado)

| Símbolo importado | Módulo origen | ¿Existe en working tree? | ¿Publicado en rama? | ¿Depende de modificación local no publicada? |
|---|---|---|---|---|
| `os`, `Callable`, `Any` | stdlib | Sí | Sí | No |
| (ningún import de proyecto) | — | — | — | — |

### `services/identity/verification.py` (nuevo, untracked, NO publicado)

| Símbolo importado | Módulo origen | ¿Existe en working tree? | ¿Publicado en rama? | ¿Depende de modificación local no publicada? |
|---|---|---|---|---|
| `is_identity_enabled` | `database.customer_identity` | Sí | Sí | No |
| `IdentityNotEnabledError` | `services.identity.business_customers` | Sí | No | Sí — modificado localmente |
| `normalize_phone_e164` | `services.identity.channels` | Sí | No | Sí — modificado localmente |

### `services/identity/channels.py` (modificado local, NO publicado)

| Símbolo importado | Módulo origen | ¿Existe en working tree? | ¿Publicado en rama? | ¿Depende de modificación local no publicada? |
|---|---|---|---|---|
| `IdentityError` | `services.identity.registry` | Sí | No | Sí — modificado localmente |
| `phonenumbers`, `psycopg` | third-party | Sí | Sí | No |
| `get_customer_channels` (dentro de función) | `services.identity.registry` | Sí | No | Sí |

### `services/identity/consent.py` (modificado local, NO publicado)

| Símbolo importado | Módulo origen | ¿Existe en working tree? | ¿Publicado en rama? | ¿Depende de modificación local no publicada? |
|---|---|---|---|---|
| `IdentityError` | `services.identity.registry` | Sí | No | Sí |
| `get_customer_by_id` (dentro de función) | `services.identity.registry` | Sí | No | Sí |

### `services/identity/registry.py` (modificado local, NO publicado)

| Símbolo importado | Módulo origen | ¿Existe en working tree? | ¿Publicado en rama? | ¿Depende de modificación local no publicada? |
|---|---|---|---|---|
| `CustomerNotFoundError, get_active_personal_customer_id, resolve_customer_root` | `database.customer_identity` | Sí | Sí | No |
| `PgConnectionProxy` | `database.pg_pool` | Sí | Sí | No |

### `services/identity/business_customers.py` (modificado local, NO publicado)

| Símbolo importado | Módulo origen | ¿Existe en working tree? | ¿Publicado en rama? | ¿Depende de modificación local no publicada? |
|---|---|---|---|---|
| `get_business_customer as db_get_business_customer` | `database.customer_identity` | Sí | Sí | No |
| `IdentityError` | `services.identity.registry` | Sí | No | Sí |
| `is_identity_enabled` (dentro de función) | `database.customer_identity` | Sí | Sí | No |
| `get_customer_by_id` (dentro de función) | `services.identity.registry` | Sí | No | Sí |
| `get_verified_channels` (dentro de función) | `services.identity.registry` | Sí | No | Sí |

### `database/customer_identity.py` (publicado en rama)

| Símbolo importado | Módulo origen | ¿Publicado? |
|---|---|---|
| `PgConnectionProxy` | `database.pg_pool` | Sí |

### `application/tenant.py` (publicado en rama)

| Símbolo importado | Módulo origen | ¿Publicado? |
|---|---|---|
| `logger` | `application.logging_config` | Sí |
| `resolve_business_domain` | `database.business_domains` | Sí |
| `get_active_services_scoped, get_business_settings, get_business_settings_scoped, get_connection` | `database.database` | Sí |
| `PgConnectionProxy, get_pg_pool` | `database.pg_pool` | Sí |

### Análisis de importaciones circulares

Grafo de dependencias (sin ciclos detectados):

```
database.pg_pool (hoja)
  ↑
database.customer_identity → database.pg_pool
  ↑
services.identity.registry → database.customer_identity, database.pg_pool
  ↑
services.identity.channels → services.identity.registry
services.identity.business_customers → database.customer_identity, services.identity.registry
services.identity.consent → services.identity.registry
  ↑
services.identity.verification → database.customer_identity, services.identity.business_customers, services.identity.channels
services.identity.delivery → (solo stdlib, sin imports de proyecto)
  ↑
routes.public → services.identity.{delivery,verification,channels,consent,registry,business_customers}, database.customer_identity, database.database, extensions, application.requests, routes.booking_abuse, app
  ↑
routes.register_public_api → routes.public, routes.public_api
```

**No hay importaciones circulares.** El grafo es aciclico. ✓

**Riesgo de ImportError:** `services.identity.delivery` y `services.identity.verification` son archivos **untracked** (nunca commiteados). En CI, al hacer checkout de `ddcb6d7`, estos archivos no existen → `ImportError` si se intenta importar. Actualmente `routes/register_public_api.py` (que importa de `routes.public`) tampoco está publicado, por lo que el ImportError aún no se manifiesta en CI — el fallo actual es solo de conteo de reglas (178 vs 182).

---

## 3. Funciones y contratos verificados

### `deliver_otp(business_id, channel, destination, code, *, sender=None) -> dict[str, Any]`

**Definición:** `services/identity/delivery.py:18` (archivo nuevo, untracked)

**Llamada:** `routes/public.py:559` — `deliver_otp(business_id, channel, destination, code)`

**Compatibilidad:**
- 4 argumentos posicionales + `sender` opcional keyword-only → llamada sin `sender` usa default `None` ✓
- Retorna `dict[str, Any]` → no usado en `public_verify_request` (línea 559 sin asignación) ✓
- Excepciones: `DeliveryError`, `DeliveryNotConfiguredError` → capturadas en `public_verify_request` línea 561 ✓
- Dependencias externas: solo `os.environ.get("TURNOBOT_WA_OTP_TEMPLATE")` (nombre de variable, no valor) ✓

### `create_verification_challenge(conn, business_id, channel, destination, *, purpose="booking", customer_id=None, region="AR", ttl_minutes=10, max_attempts=5) -> tuple[int, str]`

**Definición:** `services/identity/verification.py:47` (archivo nuevo, untracked)

**Llamada:** `routes/public.py:556` — `create_verification_challenge(conn, business_id, channel, destination, purpose=purpose)`

**Compatibilidad:**
- Firma coincide exactamente ✓
- Retorna `(vid, code)` → desempaquetado como `vid, code = ...` en línea 556 ✓
- Excepciones: `IdentityNotEnabledError`, `VerificationError` → capturadas en línea 561 ✓
- Dependencias: `is_identity_enabled` (publicada), `normalize_phone_e164` (modificada localmente), `IdentityNotEnabledError` (modificado localmente) ⚠️

### `verify_challenge_code(conn, verification_id, code, *, business_id, purpose="booking") -> dict[str, Any]`

**Definición:** `services/identity/verification.py:107` (archivo nuevo, untracked)

**Llamada:** `routes/public.py:599` — `verify_challenge_code(conn, verification_id, code, business_id=business_id, purpose=purpose)`

**Compatibilidad:**
- Firma coincide exactamente ✓
- Retorna dict row → usado como `row["channel"]`, `row["destination_normalized"]` en líneas 602-603 ✓
- Excepciones: `IdentityNotEnabledError`, `VerificationError` → capturadas en línea 618 ✓

### `public_verify_request(application)`

**Definición:** `routes/public.py:528` (versión local, no publicada)

**Llamada:** `routes/register_public_api.py:145` — `lambda: public_verify_request(app)`

**Compatibilidad:**
- Recibe `application` (instancia Flask) ✓
- Usa `request`, `jsonify`, `session` de Flask en contexto de request ✓
- Depende de `services.identity.delivery.deliver_otp` y `services.identity.verification.create_verification_challenge` (ambos untracked) ⚠️

### `public_verify_confirm(application)`

**Definición:** `routes/public.py:570` (versión local, no publicada)

**Llamada:** `routes/register_public_api.py:157` — `lambda: public_verify_confirm(app)`

**Compatibilidad:**
- Depende de `services.identity.channels.add_channel`, `verify_channel`; `services.identity.consent.grant_consent`, `has_consent`; `services.identity.registry.create_customer`, `find_customer_by_verified_channel`; `services.identity.verification.verify_challenge_code` (todos modificados localmente o untracked) ⚠️

### `_current_business_id(application)`

**Definición:** `routes/public.py:519`

**Llamada:** líneas 97, 122, 150, 194, 266 dentro de `routes/public.py`

**Compatibilidad:**
- Usa `application.get_current_business_id` si es callable, fallback a `application.tenant.get_current_business_id` ✓
- `application.tenant.get_current_business_id` lee de `g.current_business` — requiere contexto de request ✓

### `_identity_verification_enabled(business_id)`

**Definición:** `routes/public.py:43`

**Llamada:** líneas 131, 165, 213, 242, 515 dentro de `routes/public.py`

**Compatibilidad:**
- Depende de `database.customer_identity.is_identity_enabled` (publicada) ✓

### Servicios de OTP: dependencias no satisfechas en rama publicada

| Función | Depende de | Estado en rama publicada (`ddcb6d7`) |
|---|---|---|
| `deliver_otp` | `services.identity.delivery` | **No existe** (untracked) |
| `create_verification_challenge` | `services.identity.verification` | **No existe** (untracked) |
| `create_verification_challenge` | `services.identity.channels.normalize_phone_e164` | Existe pero modificado localmente |
| `verify_challenge_code` | `services.identity.channels.normalize_phone_e164` | Existe pero modificado localmente |
| `public_verify_request` | `services.identity.delivery.deliver_otp` | **No existe** |
| `public_verify_request` | `services.identity.verification.create_verification_challenge` | **No existe** |
| `public_verify_confirm` | `services.identity.channels.add_channel, verify_channel` | Existe pero modificado localmente |
| `public_verify_confirm` | `services.identity.consent.grant_consent, has_consent` | Existe pero modificado localmente |
| `public_verify_confirm` | `services.identity.registry.create_customer, find_customer_by_verified_channel` | Existe pero modificado localmente |

**Conclusión:** Las funciones de OTP no pueden funcionar en la rama publicada sin los 4 archivos pendientes (`delivery.py`, `verification.py`, `routes/public.py`, `routes/register_public_api.py`).

---

## 4. Verificación de seguridad (estática, sin envíos reales)

### Códigos OTP no registrados en logs

- `delivery.py`: no hay llamadas a `logging`, `print`, ni registros de `code`. ✓
- `verification.py`: almacena `code_hash` (HMAC-SHA256 con `TURNOBOT_OTP_SECRET`), nunca el código en texto plano. ✓
- `routes/public.py`: `public_verify_request` y `public_verify_confirm` no loguean `code` ni `verification_id`. ✓
- Los mensajes de error no incluyen credenciales ni códigos. ✓

### Expiración de desafíos

- `verify_challenge_code` líneas 129-140: comprueba `expires_dt <= now`, marca como `'expired'` y rechaza. ✓
- `create_verification_challenge` línea 83-84: `ttl_minutes=10` por defecto. ✓

### Intentos máximos

- `verify_challenge_code` líneas 142-146: si `attempts >= max_attempts`, marca como `'locked'` y rechaza. Default `max_attempts=5`. ✓
- Cada intento fallido incrementa `attempts` (línea 156). ✓

### Consumo de desafíos

- `verify_challenge_code` líneas 164-170: `UPDATE … SET status = 'consumed' WHERE id = ? AND status = 'pending'`, verifica `rowcount == 0` para detectar doble consumo. ✓

### Vinculación con comercio, canal y destinatario

- `create_verification_challenge` línea 69-73: revoca desafíos previos filtrando por `business_id`, `channel`, `destination_normalized`, `purpose`. ✓
- `verify_challenge_code` líneas 123-124: rechaza si `row["business_id"] != business_id` o `row["purpose"] != purpose`. ✓

### No confirmar desafío de otro comercio

- `verify_challenge_code` línea 123: `row["business_id"] != business_id` → `VerificationError("Contexto de verificación inválido")`. ✓

### Rechazo de métodos no permitidos

- Las 4 rutas declaran `methods=["POST"]` explícitamente. Werkberg/Flask rechaza cualquier otro método con 405 Method Not Allowed. ✓
- HEAD no se añade automáticamente a rutas con `methods` restringido. ✓

### No reutilizar verificación consumida

- `verify_challenge_code` línea 126: si `row["status"] != "pending"` (incluye `'consumed'`), rechaza. �
- `public_verify_confirm` línea 617: `conn.commit()` solo tras éxito, `conn.rollback()` en error. ✓

### Variables de entorno (nombres solo, sin valores)

- `verification.py:22`: `os.environ.get("TURNOBOT_OTP_SECRET", "")` — solo nombre de variable. Si no está definida, lanza `VerificationError`. En CI debe estar configurada o los tests deben mockearla.
- `delivery.py:34`: `os.environ.get("TURNOBOT_WA_OTP_TEMPLATE", "")` — solo nombre de variable. Si no está definida, lanza `DeliveryNotConfiguredError`. ✓ (no se exponen valores)

---

## 5. Errores o riesgos encontrados

| # | Riesgo | Severidad | Descripción |
|---|---|---|---|
| 1 | **Faltan 4 archivos en rama publicada** | Crítica | `delivery.py`, `verification.py` (untracked), `routes/public.py`, `routes/register_public_api.py` (modificados sin commitear) |
| 2 | **`routes/public.py` mezcla cambios** | Alta | Además de las funciones OTP, contiene cambios preexistentes de identidad (`_identity_verification_enabled`, `_current_business_id`, `session["verified_identity"]`, `authenticated_customer_id`, validaciones servicio/fecha/hora, `identity_verification_enabled` en templates). Commitearlo completo arrastraría cambios no autorizados para A-11.78. |
| 3 | **`TURNOBOT_OTP_SECRET` y `TURNOBOT_WA_OTP_TEMPLATE`** | Media | Referenciadas por nombre. Si no están definidas en CI, `verification.py` y `delivery.py` lanzarán excepción. Los tests deben mockearlas o definirlas. |
| 4 | **HEAD/OPTIONS en rutas POST** | Baja | Las 4 rutas rechazan HEAD y OPTIONS con 405. Correcto para API, pero los clientes que envíen HEAD recibirán error. |

---

## 6. Dependencias locales que deben publicarse juntas

El conjunto mínimo para que las 4 rutas OTP funcionen y el URL map tenga 182 reglas:

1. **`services/identity/delivery.py`** — `deliver_otp()`, requerido por `public_verify_request`
2. **`services/identity/verification.py`** — `create_verification_challenge()`, `verify_challenge_code()`, requerido por ambas rutas OTP
3. **`routes/register_public_api.py`** — las 4 `add_url_rule()` que registran las rutas (sin esto, no hay 182 reglas)
4. **`routes/public.py`** — `public_verify_request()`, `public_verify_confirm()`, `_current_business_id()`, import de `session`

**Dependencias transitivas ya publicadas en la rama:** `database.customer_identity`, `services.identity.registry`, `services.identity.channels`, `services.identity.consent`, `services.identity.business_customers` (estas existen en `b5b70ff` aunque estén modificadas localmente; su versión publicada es suficiente para que las rutas OTP se registren y funcionen, salvo que se requiera la funcionalidad preexistente adicional).

---

## 7. Propuesta de conjunto mínimo de archivos para corregir CI

**Archivos obligatorios (4):**

| Archivo | Motivo |
|---|---|
| `services/identity/delivery.py` | Nuevo. `deliver_otp()` sin el cual `public_verify_request` falla con `ImportError` |
| `services/identity/verification.py` | Nuevo. `create_verification_challenge()` y `verify_challenge_code()` sin los cuales ambas rutas OTP fallan |
| `routes/register_public_api.py` | Las 4 `add_url_rule()` que añaden las 4 reglas faltantes al URL map (178 → 182) |
| `routes/public.py` | `public_verify_request()`, `public_verify_confirm()`, `_current_business_id()` importados por `register_public_api.py` |

**Problema con `routes/public.py`:** Contiene cambios preexistentes de identidad no autorizados para A-11.78. Opciones:

- **Opción A (recomendada si se acepta):** Commitear los 4 archivos tal como están. `routes/public.py` traería cambios preexistentes de identidad junto con las funciones OTP.
- **Opción B:** Extraer las funciones OTP (`public_verify_request`, `public_verify_confirm`, `_current_business_id`) de `routes/public.py` a un nuevo módulo (ej. `routes/public_verify.py`), commitear solo ese módulo + `delivery.py` + `verification.py` + `register_public_api.py` (modificado para importar del nuevo módulo). Evita arrastrar cambios preexistentes de `routes/public.py`.
- **Opción C (prohibida):** Revertir expectativas de tests a 178/139 — viola restricción "No modificar el número esperado de rutas".

---

## 8. Dictamen

**NO APTO para publicar sin resolver la discrepancia de archivos.**

La rama `ddcb6d7` tiene tests que esperan 182 reglas/143 endpoints pero el código publicado solo tiene 178/139. Las 4 reglas faltantes corresponden a rutas OTP de identidad de clientes que requieren 4 archivos no publicados (2 nuevos, 2 modificados localmente).

**Condición para APTO:** Publicar el conjunto mínimo de 4 archivos identificados arriba, validar que el URL map alcance 182 reglas / 143 endpoints, y ejecutar pruebas focalizadas (`tests/test_application_factory.py`, `tests/test_standalone_create_app.py`) en verde.

**No se ha modificado ningún archivo durante esta auditoría.** No se ha hecho commit, push ni merge. No se ha tocado producción, credenciales, `.env`, AWS ni migraciones.

Esperando autorización para proceder con el commit y push de los archivos necesarios.
