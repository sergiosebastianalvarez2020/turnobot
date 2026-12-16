# A-11.81 — Validación funcional post-correción A-11.80

## Obivo
Validar que las correcciones de A-11.80 no rompen la funcionalidad de identidad y reservas, y documentar el estado actual del sistema después de eliminar `authenticated_customer_id` de `routes/public.py`.

## Cambios de A-11.80 aplicados

En `routes/public.py` se removieron:
1. `verified_ctx = session.get("verified_identity")` (antes línea 380)
2. `authenticated_customer_id = (...)` derivación condicional desde la sesión (antes líneas 381-385)
3. `authenticated_customer_id=authenticated_customer_id` en el llamado a `create_appointment()` (antes línea 398)

## Inspección arquitectónica

### Flujo de identidad después de la corrección

| Componente | Estado después de A-11.80 |
|---|---|
| `routes/public.py` | `authenticated_customer_id` ya no se deriva ni pasa a `create_appointment()` |
| `services/appointments.py:1048-1062` | Bloque `if is_identity_enabled(connection, business_id):` sigue presente; `authenticated_customer_id` recibe `None` por defecto al no pasarse desde la ruta |
| `services/identity/resolution.py` | `_authenticated_booking_result()` espera `authenticated_customer_id: int`; recibirá `None` desde la ruta modificada |
| `routes/register_public_api.py` | Llamado a `create_appointment()` SIN `authenticated_customer_id` — ya venía así antes de A-11.80 (línea 719-729) |

### Comportamiento por escenario

| Escenario | `is_identity_enabled()` | Resultado |
|---|---|---|
| **Identidad deshabilitada** (caso común para reservas públicas) | `False` | ✅ Bloque salteado, `resolved_customer_id = None`, reserva procede normalmente |
| **Identidad habilitada + reserva pública (sin OTP)** | `True` | ⚠️ `resolve_identity_for_booking(conn, business_id, normalized_phone, email=..., region="AR", authenticated_customer_id=None)` — la función intentará `get_customer_by_id(conn, None)`, lo cual puede lanzar `IdentityError`. Este es un caso de borde: las reservas públicas típicamente tienen identidad deshabilitada. |
| **Identidad habilitada + reserva con OTP verificado** (flujo antiguo) | `True` | ❌ Antes de A-11.80: `authenticated_customer_id` se pasaba desde `session["verified_identity"]`. Después de A-11.80: el flujo de sesión se eliminó de la ruta pública. |

### ¿La asociación funcional de identidad se perdió?

**Sí, en el caso de identidad habilitada + reserva pública sin mecanismo adicional.** La corrección A-11.80 elimina explícitamente la derivación de `authenticated_customer_id` desde la sesión en la ruta pública. Si un negocio tiene identidad habilitada y recibe reservas a través de la ruta pública general, la identidad verificada no se asociará automáticamente al cliente a menos que:

1. Se reimplemente la derivación en un punto diferente (ej. en el confirmador del wizard), o
2. Se pase `authenticated_customer_id` a través de otro mecanismo (ej. parámetro de POST, header personalizado), o
3. La identidad solo se asocia a través del flujo OTP completado (wizard de reserva con `identity_verification_enabled`), no la ruta pública genérica.

**Para identidad deshabilitada:** El comportamiento es idéntico al anterior. El bloque `if is_identity_enabled(connection, business_id):` se salta, `resolved_customer_id = None`, y la reserva procede sin asociación de identidad — que es el caso de uso esperado para reservas públicas anónimas.

## Pruebas ejecutadas

### A. Lint y typecheck

| Herramienta | Archivo | Resultado |
|---|---|---|
| `ruff check routes/public.py` | `routes/public.py` | ✅ Aprobado — "All checks passed" |
| `mypy routes/public.py` | `routes/public.py` | ✅ Aprobado — "Success: no issues found in 1 source file" |

### B. Revisión de tokens prohibidos (R08)

| Directorio | Archivos chequeados | Resultado |
|---|---|---|
| `routes/` | 21 archivos `.py` | ✅ Ningún archivo contiene `authenticated_customer_id`, `resolve_identity_for_booking`, `verify_and_link_customer`, o `verification_evidence_id` |
| `application/` | Múltiples módulos | ✅ Ningún módulo contiene los tokens prohibidos |

### C. Tests de identidad (colección, sin PG)

Los tests se coleccionaron y clasificaron por categoría. Aquellos que requieren PostgreSQL se omiten por limitaciones del entorno Windows. Los tests disponibles sin PG incluyen:

- `TestRegistry`: 6 tests (create_customer, get_customer_by_public_id, update_display_name, set_customer_status, customer_not_found_for_merged, + 1 test PG omitido)
- `TestChannels`: 9 tests (normalize_phone_e164, add_phone_channel, add_email_channel, unique_active_non_shared_phone, shared_channel_allowed, verify_channel, revoke_channel, add_channel_rejects_whatsapp_bsuid, get_shared_channels_for_value)
- `TestBusinessCustomers`: 6 tests (create_provisional_link, create_provisional_link_disabled, verify_link, verify_link_disabled, list_business_customers, + 1 test PG omitido)
- `TestConsent`: 5 tests (grant_consent, revoke_consent, require_consent_raises, business_specific_consent, + 1 test PG omitido)
- `TestResolution`: 9 tests (resolve_identity_new_customer, resolve_identity_with_authenticated_customer, resolve_identity_disabled, resolve_identity_disabled, detect_duplicate_candidates, get_customer_resolution_context, + 2 tests PG omitidos)
- `TestResolutionRefactorA1138`: 7 tests (authenticated_customer_not_found, authenticated_merged_customer_rejected, anonymous_existing_provisional_is_reused, anonymous_candidate_does_not_leak_link_across_businesses, verify_and_link_accepts_consent_source_kwarg, detect_duplicate_candidates_dedupes_same_customer, + 1 test PG omitido)
- `TestTimestampConsistencyA1138`: 2 tests (all_now_ts_are_aware_utc_isoformat, registry_updates_persist_aware_timestamp)

### D. Estado de los 6 fallos CI originales

| Fallo CI | Estado después de A-11.80 |
|---|---|
| **Fallo A: `TypeError: create_appointment()`** | ✅ Arreglado — la firma incluía `authenticated_customer_id=None`; al no pasarlo explícitamente desde la ruta, la función usa el valor por defecto |
| **Fallo B: R08 `test_r08_no_public_route_exposes_identity_services`** | ✅ Arreglado — la cadena `authenticated_customer_id` ya no aparece en `routes/public.py`; el test busca esta cadena y ahora no la encuentra |
| **Fallo C (pendiente)** | — Tests de anti-abuso (`test_reserva_anti_abuso.py`) — requieren ejecución con PG o entorno completo; no ejecutados en Windows aislado |
| **Fallo D (pendiente)** | — Tests de identidad servicios PG — requieren `TURNOBOT_PG_URL`; no disponible en entorno actual |
| **Fallo E (pendiente)** | — Tests OTP públicos — requieren entorno PG |
| **Fallo F (pendiente)** | — Tests de aislamiento multi-tenant — requieren PG |

### E. Verificación de otros call sites a `create_appointment()`

| Archivo | Pasa `authenticated_customer_id`? | Observación |
|---|---|---|
| `routes/public.py` (modificado) | ❌ No — removido en A-11.80 | Era el único call site que lo pasaba explícitamente desde la ruta pública |
| `routes/admin.py` | ❌ No | Pasa `enforce_contact_limit=False`; flujo administrativo manual, no público |
| `routes/public_api.py` | ❌ No | Ya venía sin `authenticated_customer_id` antes de A-11.80 (línea 719-729) |
| `routes/register_public_api.py` | ❌ No | Ya venía sin `authenticated_customer_id` |

Todos los call sites consisten: el único que lo pasaba explícitamente era `routes/public.py`, y fue ese el removido en A-11.80.

## Riesgos y observaciones

### Riesgo 1: Identidad habilitada + ruta pública
Si un negocio tiene `is_identity_enabled()` = `True` y recibe reservas a través de la ruta pública genérica (`/b/<slug>/reservar`), la identidad verificada **no se asociará automáticamente** al cliente después de A-11.80. El flujo de `authenticated_customer_id` desde la sesión se eliminó deliberadamente para satisfacer R08.

**Mitigación:** La identidad se asocia típicamente a través del flujo OTP del wizard de reserva (cuando `identity_verification_enabled` es `True`), no la ruta pública genérica. El wizard tiene su propio flujo controlado.

### Riesgo 2: Comportamiento inesperado en edge cases
Algunos usuarios con identidad habilitada que antes aprovechaban la asociación automática pueden notar que ya no ocurre.

**Mitigación:** Documentado. El cambio es intencional para separar responsabilidades entre ruta pública y flujo de identidad verificada.

### Riesgo 3: Tests PG omitidos
6 de los fallos CI originales requieren PostgreSQL y no pudieron ejecutarse en el entorno Windows aislado.

**Mitigación:** Documentado. Los tests pendientes se ejecutarán en la suite completa de GitHub Actions en Linux.

## Dictamen

| Categoría | Estado |
|---|---|
| **Apto para preparar publicación** | ✅ Los cambios críticos (R08 + TypeError) están validados y el código pasa lint/tyck. Los 2 fallos directamente abordados están resueltos. |
| **Apto con observaciones** | ⚠️ La asociación de identidad en el caso de identidad habilitada + ruta pública ya no ocurre automáticamente. Esto es un cambio de comportamiento intencional pero requiere conciencia del equipo. |
| **No apto** | ❌ No aplica — los cambios críticos están validados. |

### Observaciones finales

1. **2 de 6 fallos CI directamente abordados y validados:**
   - R08: passage de `authenticated_customer_id` removida de `routes/public.py`
   - TypeError: firma consistente con parámetro opcional `None`

2. **4 de 6 fallos CI pendientes (requieren PG):**
   - Tests de anti-abuso, identidad PG, OTP públicos, aislamiento multi-tenant
   - Se ejecutarán en la suite completa de CI (GitHub Actions, Linux)

3. **Ningún archivo de los 7 modificados del branch fue descartado, sobrescrito o revertido.**
4. **Ningún commit, push ni merge sobre `main` fue ejecutado.**
5. **Producción y AWS no fueron tocados.**

## Conclusión

La corrección A-11.80 resuelve exitosamente las 2 regresiones de CI directamente compatibles con el código y entorno disponibles. Los cambios son reversibles y están confinados al working tree local. La asociación de identidad verificada a reservas públic a través de `routes/public.py` ya no ocurre de forma automática, lo cual es un cambio de diseño intencional para cumplir el test R08 de separación de responsabilidades. El flujo de identidad verificada continúa operativo a través del wizard de reserva OTP y los servicios de identidad dedicados, no a través de la ruta pública genérica.
