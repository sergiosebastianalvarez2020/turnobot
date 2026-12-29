# A-15.5 — Catálogo de planes y precios de TurnoBot

**Rama:** `feat/a155-commercial-plans-pricing`
**Base:** `origin/main` (`a5e2ad7`) + integración `origin/main` (`28ea47e`, incluye A-15.3) en remediación A-15.5.1
**Alcance:** Módulo comercial de planes, precios en ARS, características controladas, promociones, condiciones especiales por comercio e historial inmutable de versiones, administrado exclusivamente por el superadministrador.

---

## 1. Arquitectura y modelo de datos

El módulo vive en una capa comercial dedicada e independiente de las tablas de fidelización (`loyalty_*`) y de reservas (`appointments`):

- **Migración SQLite:** [047_commercial_plans_pricing.sql](file:///C:/Proyectos/turnobot/.worktrees/a15-5/migrations/047_commercial_plans_pricing.sql)
- **Migración PostgreSQL:** [025_commercial_plans_pricing.sql](file:///C:/Proyectos/turnobot/.worktrees/a15-5/migrations_pg/025_commercial_plans_pricing.sql)
- **Servicio:** [commercial_plans.py](file:///C:/Proyectos/turnobot/.worktrees/a15-5/services/commercial_plans.py)
- **Rutas superadmin:** [superadmin_plans.py](file:///C:/Proyectos/turnobot/.worktrees/a15-5/routes/superadmin_plans.py)
- **Vistas y estilos:** [superadmin_plans.html](file:///C:/Proyectos/turnobot/.worktrees/a15-5/templates/superadmin_plans.html), [superadmin_plan_detail.html](file:///C:/Proyectos/turnobot/.worktrees/a15-5/templates/superadmin_plan_detail.html), [superadmin_plans_promotions.html](file:///C:/Proyectos/turnobot/.worktrees/a15-5/templates/superadmin_plans_promotions.html), [superadmin_plans_conditions.html](file:///C:/Proyectos/turnobot/.worktrees/a15-5/templates/superadmin_plans_conditions.html), [superadmin_plans.css](file:///C:/Proyectos/turnobot/.worktrees/a15-5/static/superadmin_plans.css)

### Tablas creadas

1. `commercial_plans`: identidad comercial del plan (`code` único, `name`, `description`, `status` `draft|active|archived`, `available_for_new`, `display_order`, `currency='ARS'`, `current_version_id`, `archived_at`).
2. `commercial_plan_versions`: instantáneas inmutables por versión (`version_number`, `billing_period` `monthly|quarterly|semiannual|annual`, `price_cents`, `setup_fee_cents`, `trial_days`, `service_mode` `self_service|assisted|hybrid`, `features_json`, `effective_from`, `effective_until`, `change_reason`, `changed_by_platform_user_id`, `changed_by_email`).
3. `commercial_promotions`: promociones y descuentos temporales (`code` único, `plan_id` opcional, `discount_type` `percentage|fixed_amount|setup_fee_waiver|custom_trial`, `discount_bps`, `discount_cents`, `bonus_trial_days`, `waive_setup_fee`, `stackable`, `priority`, `starts_at`, `ends_at`, `status`).
4. `commercial_business_conditions`: acuerdos comerciales especiales por `business_id` (`condition_type` `special_price|percentage_discount|fixed_discount|setup_fee_waiver|custom_trial`, `special_price_cents`, `discount_bps`, `discount_cents`, `waive_setup_fee`, `custom_trial_days`, `starts_at`, `ends_at`, `status`).

---

## 2. Decisiones comerciales y exactitud financiera

- **Aritmética exacta sin `float`:** Todos los importes en ARS se parsean con `decimal.Decimal` (`ROUND_HALF_UP`) y se almacenan como enteros en centavos (`price_cents`, `setup_fee_cents`, `discount_cents`, `special_price_cents`). Los porcentajes se almacenan en puntos básicos enteros (`discount_bps`, `1..10000`).
- **Versionado inmutable:** Editar metadatos (`name`, `description`, `display_order`, `available_for_new`) actualiza `commercial_plans` sin crear versión. Modificar precio, costo inicial, periodicidad, días de prueba, modalidad o características cierra `effective_until` de la versión anterior y crea `version_number + 1` exigiendo `change_reason`. Ninguna versión histórica se modifica retroactivamente.
- **Catálogo controlado de características:** `FEATURE_CATALOG` valida en servidor `max_resources`, `max_admins`, `visual_customization`, `metrics_reports`, `google_calendar`, `whatsapp`, `ai_assistant`, `support_level`, `assisted_setup`, `loyalty_program`, `customer_portal` y `custom_domain`.
- **Reglas explícitas de prioridad en `calculate_effective_offer()`:**
  1. Una condición especial vigente del comercio tiene precedencia sobre promociones generales.
  2. Si la condición especial es `special_price`, nunca se acumula con promociones.
  3. Una promoción solo se acumula sobre otra condición cuando `stackable = True` (prohibido para descuentos por importe fijo).
  4. Todo importe resultante tiene piso en `0` centavos.
- **Sin datos ficticios ni precios definitivos en producción:** La migración crea únicamente el esquema, sin insertar planes ni precios comerciales.

---

## 3. Seguridad, concurrencia y aislamiento

- **Acceso exclusivo de plataforma:** Todas las rutas `/superadmin/planes*` exigen `_superadmin_gate()` (`_is_platform_authenticated()`), bloqueando cuentas de comercios, sesiones delegadas y usuarios anónimos.
- **CSRF y Origin:** Todas las rutas `POST` validan cabecera `Origin` y `valid_csrf_token()`.
- **Concurrencia y atomicidad:** `_commercial_write_tx()` serializa escrituras con `BEGIN IMMEDIATE` en SQLite y `pg_advisory_xact_lock` en PostgreSQL dentro de transacciones atómicas con rollback ante error.
- **Aislamiento multi-tenant:** `commercial_business_conditions` está acotada por `business_id` y nunca se expone en rutas de comercios.
- **Auditoría:** Altas, nuevas versiones, cambios de estado/archivado, promociones y condiciones especiales se registran en `audit_log` mediante `_insert_platform_action()` dentro de la misma transacción.

---

## 4. Dependencias y coordinación con A-15.3 / A-15.6 / A-15.7

- **Conflicto de numeración con A-15.3 (resuelto en A-15.5.1):** A-15.3 integró en `origin/main` `migrations/046_platform_delegations.sql` y `migrations_pg/024_platform_delegations.sql`. Esta rama renumeró sus migraciones a `migrations/047_commercial_plans_pricing.sql` y `migrations_pg/025_commercial_plans_pricing.sql` y actualizó `database/migration_window.py` para excluir también `025_commercial_plans_pricing.sql` (A-15.3 ya excluía `024`). Las pruebas y docs de la rama se actualizaron a la numeración definitiva.
- **Preparación para A-15.6 y A-15.7:** Las futuras suscripciones deberán referenciar `commercial_plan_versions.id` (no solo `commercial_plans.id`) para preservar el precio y alcance contratados ante cambios posteriores del catálogo.
- **Fuera de alcance (respetado):** No se implementaron motor de suscripciones, cobros, facturación, Mercado Pago, renovaciones automáticas, suspensión financiera ni bloqueo efectivo de funcionalidades por plan.

---

## 5. Criterios de aceptación

- CRUD completo de planes en ARS con filtros, comparación de características, activación y archivado con confirmación explícita.
- Versionado histórico inmutable con fecha de vigencia, responsable y motivo.
- Promociones temporales y condiciones especiales por comercio con validación de fechas y reglas deterministas de prioridad.
- Pruebas SQLite, PostgreSQL real y Playwright + axe-core en `320`, `375`, `390`, `768` y `1440` px en verde.
