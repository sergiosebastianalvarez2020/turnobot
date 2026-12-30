# A-15.6 — Motor de suscripciones de TurnoBot

**Rama:** `feat/a156-subscriptions`
**Base:** `origin/main` (`20dce53`, A-15.5).
**Alcance:** Asignación de planes por comercio con prueba gratuita, períodos mensual/trimestral/semestral/anual, cambio explícito de plan, renovación manual, vencimiento, reactivación, cancelación y estado operativo independiente. Interfaz exclusiva de superadmin. Contrato para A-15.7 sin implementar cobros, facturación ni Mercado Pago.

Trabajo local previo retomado en el mismo worktree (`.worktrees/a15-6`): servicio y migraciones sin rutas, UI ni pruebas. No se repitió el diseño técnico; se completó lo faltante y se corrigieron detalles de idempotencia/unicidad.

---

## 1. Arquitectura y modelo de datos

- **Migración SQLite:** `migrations/049_business_subscriptions.sql`
- **Migración PostgreSQL:** `migrations_pg/027_business_subscriptions.sql`
- **Servicio:** `services/subscriptions.py` (reutiliza el catálogo y `calculate_effective_offer()` de A-15.5)
- **Rutas superadmin:** `routes/superadmin_subscriptions.py`
- **Vistas:** `templates/superadmin_subscriptions.html`, `templates/superadmin_subscription_detail.html` (layout y CSS de planes A-15.5)

### Tablas creadas

1. `business_subscriptions`: una fila por contratación con snapshots congelados e inmutables (`plan_code_snapshot`, `plan_name_snapshot`, `version_number_snapshot`, precios base/efectivos en centavos ARS, `trial_days_snapshot`, `features_snapshot_json`, `applied_rules_json`, `billing_period`, `service_mode`, `promotion_id`, `business_condition_id`). Cambios posteriores del catálogo (A-15.5) nunca mutan estos snapshots; un cambio de plan explícito crea un snapshot nuevo y registra el evento.
2. `subscription_events`: historial append-only por suscripción (`created`, `plan_changed`, `renewed`, `expired`, `reactivated`, `canceled`, `operational_status_changed`) con transición comercial/operativa, snapshot de precio y alcance, período, motivo, actor e `idempotency_key`.

### Coordinación de numeración (sin huecos)

A-15.4 reserva `048`/`026` (editor visual, trabajo local en su worktree, aún no publicado). Esta rama usa la numeración siguiente, `049`/`027`, y `database/migration_window.py` excluye `027_business_subscriptions.sql` de la ventana 001-010 (A-15.4 registra su `026_visual_editor_templates.sql` al integrarse). Orden de integración requerido: primero A-15.4 (`048`/`026`), después A-15.6 (`049`/`027`); así la secuencia PostgreSQL queda contigua 001…027 y el runner no detecta huecos. No se modificaron migraciones ajenas.

---

## 2. Reglas comerciales

- **Períodos:** mensual (1), trimestral (3), semestral (6) y anual (12) con aritmética de calendario y día ancla `billing_anchor_day` (clamp a fin de mes, bisiestos: 31-ene → 28/29-feb; la renovación conserva el ancla 31).
- **Prueba gratuita:** si la oferta efectiva (`calculate_effective_offer()`) tiene días de prueba, la contratación nace `trialing` con fin de período = fin de prueba; `use_trial=False` contrata pago directo (`active`) y `use_trial=True` sin días de prueba es error. Renovarla/reactivarla nunca reinicia la prueba.
- **Precios:** congelados desde la oferta efectiva (promoción/condición validadas y vigentes en `at_time`, con aislamiento por comercio: una condición de otro comercio se rechaza). Sin centavos negativos ni `float`.
- **Renovación manual:** desde `active` extiende desde el fin del período vigente (no acumula huecos ni cobra dos veces el mismo lapso); desde `trialing`/`past_due` inicia un período pago nuevo. Incrementa `renewal_count` y limpia `expired_at`.
- **Cambio explícito de plan:** exige motivo, valida plan activo/disponible y congela un snapshot nuevo; en `trialing` conserva el fin de prueba.
- **Vencimiento:** `trialing|active → past_due|expired` y `past_due → expired`, sin tocar el estado operativo ni suspender el comercio.
- **Reactivación:** solo desde `past_due|expired`; conserva el precio congelado y abre un período nuevo.
- **Cancelación:** exige motivo, deja `canceled_at`/`cancel_reason` y conserva todo el historial; libera la contratación de otra (o la misma) suscripción sin modificar filas históricas.
- **Una sola vigente:** índice único parcial en SQLite y PostgreSQL (`WHERE commercial_status != 'canceled'`) + chequeo transaccional; cancelar A → contratar B → repetir A conflictúa y deja B intacta (probado en SQLite y PostgreSQL).
- **Idempotencia:** `UNIQUE(business_id, idempotency_key)` en la suscripción y `UNIQUE(subscription_id, event_type, idempotency_key)` en eventos; los replays devuelven la suscripción actual con `idempotent_replay=true` sin duplicar filas ni eventos. La UI genera una clave por formulario.
- **Estados separados:** comercial (`trialing|active|past_due|expired|canceled`) y operativo (`enabled|grace|restricted|suspended`) evolucionan en columnas independientes; el vencimiento no suspende y la suspensión operativa no altera lo comercial.

### Contrato para A-15.7 (sin cobros)

`get_billing_contract(business_id)` / `get_subscription_billing_contract(id)` exponen el snapshot vigente: ids de plan/versión, `currency='ARS'`, precios efectivos, `setup_fee_applicable` (solo contratación pago inicial), `next_charge_cents`, `billable_now` (`false` en prueba y cancelada), `next_billing_at = current_period_end`, `renewal_count`, features y reglas aplicadas. A-15.7 decidirá cobros sobre este contrato; esta rama no cobra, no factura ni integra pasarelas.

---

## 3. Seguridad, concurrencia y auditoría

- **Superadmin exclusivo:** todas las rutas `/superadmin/suscripciones*` exigen `_superadmin_gate()`; sesiones de comercio, delegadas y anónimas son redirigidas al login.
- **CSRF/Origin:** todo `POST` valida `Origin` contra el host y `valid_csrf_token()` (400 sin token, 403 con Origin ajeno), probado por HTTP.
- **Concurrencia:** `BEGIN IMMEDIATE` en SQLite y `pg_advisory_xact_lock` por comercio en PostgreSQL, dentro de transacciones atómicas con rollback; ocho contrataciones concurrentes producen exactamente una suscripción vigente (SQLite y PG real).
- **Aislamiento por comercio:** condiciones/promociones validadas contra el `business_id` y el plan; listados y contrato acotados por comercio.
- **Auditoría:** cada mutación registra evento de suscripción y acción de plataforma (`subscription_created`, `subscription_renewed`, `subscription_plan_changed`, `subscription_expired`, `subscription_reactivated`, `subscription_canceled`, `subscription_operational_status_changed`) en la misma transacción.

---

## 4. Contratos actualizados

- Rutas: 255 → **264 reglas / 216 → 225 endpoints** (`tests/test_application_factory.py`, `tests/test_standalone_create_app.py`).
- Esquema PG: `business_subscriptions` y `subscription_events` en `tests_pg/test_schema_live.py`.
- MyPy: servicio, rutas y pruebas incorporados a `[tool.mypy] files` en `pyproject.toml`.

## 5. Verificación focal

- SQLite: `tests/test_subscriptions.py` (períodos/fin de mes, prueba, pago, promoción/condición, snapshot congelado, cancelar A→B→repetir A intacto, renovación/cambio/vencimiento/reactivación/operativo, idempotencia, validaciones, concurrencia, seguridad HTTP/CSRF/Origin/auditoría).
- PostgreSQL real: `tests_pg/test_subscriptions_live.py` + `test_schema_live.py` contra clúster aislado desechable (contenedor efímero, retirado al terminar).
- Cobertura de código nuevo (servicio + rutas): ≥90%.
- Ruff, formato, MyPy y `git diff --check` sobre los archivos tocados.
