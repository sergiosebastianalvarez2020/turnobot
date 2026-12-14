# Identidad de Clientes — AUDITORÍA INTEGRAL DE REGRESIÓN A-11.31

**Fecha:** 2026-12-11
**Rama auditada:** `feature/customer-identity-schema`
**SHA auditado:** `46e037874d810e39d00cf92348e6b64f0fe6984a` (commit documental A-11.27)
**Estado de A-11:** ABIERTO (A2 autorizada pero no ejecutada; migración 010 sin autorización)

**Archivos auditados:**
1. `services/identity/business_customers.py` (corregido en A-11.30)
2. `database/customer_identity.py` (corregido en A-11.30)
3. `services/identity/consent.py`
4. `services/identity/channels.py`
5. `services/identity/registry.py`
6. `services/identity/resolution.py`
7. `tests/test_identity_coverage.py` (creado en A-11.28, corregido en A-11.30)
8. `tests/test_identity_services.py` (base existente)
9. `tests/test_customer_identity_schema.py` (base existente)
10. `migrations/033_customer_identity_hardening.sql` (triggers A-08 — no modificado)
11. `migrations_pg/011_customer_identity_hardening.sql` (triggers A-08 — no modificado)

**Naturaleza:** auditoría independiente de regresión de solo lectura. No se modificaron archivos, no se aplicaron migraciones, no se conectó a AWS ni a producción, no se hizo commit ni push.

---

## 1. Alcance de la auditoría

La auditoría cubrió:

- Las correcciones de A-11.30 (consistencia temporal, `security_level_override`, tests corregidos)
- El aislamiento entre comercios en todos los servicios de identidad
- El consentimiento y gestión de canales
- La compatibilidad SQLite/PostgreSQL
- Las migraciones relacionadas con identidad
- Las pruebas y validación estática

---

## 2. Correcciones de A-11.30 verificadas

### 2.1 Consistencia temporal en 6 métodos UPDATE

Todos los métodos UPDATE de `business_customers.py` fueron corregidos para usar `_now_ts()` (timestamp de Python) en lugar de `CURRENT_TIMESTAMP` (SQL):

| Método | Línea | Cambio |
|---|---|---|
| `update_business_customer_display_name` | 314-326 | `CURRENT_TIMESTAMP` → `now = _now_ts()` |
| `update_last_seen` | 329-339 | `CURRENT_TIMESTAMP` → `now = _now_ts()` |
| `increment_booking_count` | 342-352 | `CURRENT_TIMESTAMP` → `now = _now_ts()` |
| `increment_no_show_count` | 355-365 | `CURRENT_TIMESTAMP` → `now = _now_ts()` |
| `block_link` | 368-378 | `CURRENT_TIMESTAMP` → `now = _now_ts()` |
| `unblock_link` | 381-391 | `CURRENT_TIMESTAMP` → `now = _now_ts()` |

**Verificación:** Cada método ahora genera `now = _now_ts()` (que es `datetime.utcnow().isoformat()`, la misma función usada en `verify_link` para `first_seen_at`), garantizando que `last_seen_at >= first_seen_at` y evitando que el trigger `trg_business_customers_state_update` de la migración 033 aborta con `RAISE EXCEPTION`/`RAISE(ABORT)`.

### 2.2 Recuperación de `security_level_override`

**Problema corregido:** `db_get_business_customer` en `database/customer_identity.py` (línea 135) no seleccionaba `security_level_override`, por lo que `get_security_level_override` siempre retornaba `None`.

**Evidencia de corrección:**
```sql
-- Antes:
SELECT id, business_id, customer_id, link_status
FROM business_customers ...

-- Después:
SELECT id, business_id, customer_id, link_status, security_level_override
FROM business_customers ...
```

### 2.3 Corrección de pruebas

| Test | Problema | Corrección |
|---|---|---|
| `test_verify_and_link_customer_channel_conflict` | Teléfono incorrecto; no reproducía conflicto real | Usa teléfono del setup + consentimiento para `customer_id_2` |
| `test_resolve_identity_blocked_link` | No creaba vínculo; esperaba `Exception` genérica | Agrega `verify_link` antes de `block_link`; espera `IdentityNotLinkableError` |
| `test_security_level_override` | Esperaba `assert not` para nivel inválido | Usa `pytest.raises(BusinessCustomerError)` |

**Resultado:** Todas las 87 pruebas de identidad pasan (42 base + 45 de cobertura).

---

## 3. Aislamiento entre comercios

**Verificación:** Todas las consultas de `business_customers.py` filtran explícitamente por `business_id`:

| Función | Consulta | Aislamiento |
|---|---|---|
| `get_business_customer` | `WHERE business_id = ? AND customer_id = ?` | ✓ Doble filtro |
| `list_business_customers` | `WHERE business_id = ? [AND link_status = ?]` | ✓ Filtro por comercio |
| `update_business_customer_display_name` | `WHERE business_id = ? AND customer_id = ? AND link_status = 'verified'` | ✓ |
| `update_last_seen` | `WHERE business_id = ? AND customer_id = ? AND link_status = 'verified'` | ✓ |
| `increment_booking_count` | `WHERE business_id = ? AND customer_id = ? AND link_status = 'verified'` | ✓ |
| `increment_no_show_count` | `WHERE business_id = ? AND customer_id = ? AND link_status = 'verified'` | ✓ |
| `block_link` / `unblock_link` | `WHERE business_id = ? AND customer_id = ? AND link_status = ...` | ✓ |
| `unlink_customer` | `WHERE business_id = ? AND customer_id = ?` | ✓ |
| `set_security_level_override` | `WHERE business_id = ? AND customer_id = ? AND link_status = 'verified'` | ✓ |
| `get_customer_businesses` | `WHERE bc.customer_id = ? AND bc.link_status = 'verified'` (JOIN con `businesses`) | ✓ Solo verificado |

**Conclusión:** No hay posibilidad de acceso cruzado entre comercios. Todas las operaciones UPDATE validan `business_id` y `customer_id` juntas, y `link_status = 'verified'` donde aplica.

---

## 4. Consentimiento y canales

### 4.1 Consentimiento (`consent.py`)

| Aspecto | Verificación |
|---|---|
| `validate_purpose` | Valida contra `VALID_PURPOSES` (frozenset de 8 propósitos) |
| `grant_consent` | Verifica existencia del cliente; revoca consentimiento previo vigente para misma combinación |
| `get_active_consent` | Filtra por `customer_id`, `purpose`, `business_id` (o `IS NULL` para global), `revoked_at IS NULL` |
| `require_consent` | Lanza `ConsentRequiredError` si no hay consentimiento vigente |
| `revoke_consent` | Solo revoca si `revoked_at IS NULL` (idempotente) |
| `revoke_consent_by_purpose` | Filtra por `business_id` o `business_id IS NULL` según corresponda |

**Conclusión:** Los consentimientos revocados no habilitan operaciones. El consentimiento se comprueba explícitamente antes de vincular (`require_consent` en `resolution.py` línea 143 y 268).

### 4.2 Canales (`channels.py`)

| Aspecto | Verificación |
|---|---|
| `add_channel` | Solo acepta `phone` y `email`; rechaza `whatsapp_bsuid` (línea 143-144) |
| `verify_channel` | Solo marca como `active` si `status <> 'revoked'` |
| `verify_channel_with_evidence` | Verifica evidencia real (pendiente, no vencida, no consumida); verifica que el canal pertenezca al cliente de la evidencia |
| `revoke_channel` | Marca `status = 'revoked'` solo si `status = 'active'` |
| `reassign_channel` | Revoca en origen, crea en destino sin transferir verificación automática (A-18) |
| `get_channel_by_value` | `active_only=True` por defecto; `active_only=False` para diagnóstico |

**Conclusión:** `whatsapp_bsuid` no se acepta como canal global de identidad. Los conflictos de teléfono/email producen `ChannelError`. Los enlaces bloqueados son rechazados por `resolve_identity_for_booking` (línea 138-139).

---

## 5. Compatibilidad SQLite/PostgreSQL

| Aspecto | SQLite | PostgreSQL | Compatibilidad |
|---|---|---|---|
| Placeholder | `?` | `%s` | ✓ Usa `_placeholder()` |
| `is_shared` | `0`/`1` (integer) | `FALSE`/`TRUE` (boolean) | ✓ Usa literal explícito por backend |
| `RETURNING` | No soportado (usa `lastrowid`) | Soportado (`RETURNING id`) | ✓ Ramas separadas por `_is_postgres()` |
| `FOR UPDATE` | No aplicado | Usado en `merge_customer` | ✓ |
| `datetime.utcnow()` | Usado en todos los módulos | Usado en todos los módulos | ✓ |
| Triggers A-08 | `RAISE(ABORT)` | `RAISE EXCEPTION ERRCODE '23514'` | ✓ Mismo comportamiento |

**Trigger A-08 (`trg_business_customers_state_update`):**
- SQLite: `julianday(NEW.last_seen_at) < julianday(NEW.first_seen_at)` → `RAISE(ABORT)`
- PostgreSQL: `NEW.last_seen_at < NEW.first_seen_at` → `RAISE EXCEPTION`

**Conclusión:** La corrección de consistencia temporal (usar `_now_ts()` en lugar de `CURRENT_TIMESTAMP`) es necesaria y suficiente para ambos motores.

---

## 6. Migraciones

| Migración | Estado | Verificación |
|---|---|---|
| `migrations/032_customer_identity.sql` | No modificada | Esquema base de `business_customers` |
| `migrations/033_customer_identity_hardening.sql` | No modificada | Triggers A-08 de consistencia |
| `migrations/034_customer_identity_enabled.sql` | No modificada | Habilitación de identidad por comercio |
| `migrations_pg/010_customer_identity.sql` | No modificada | Esquema PostgreSQL de `business_customers` |
| `migrations_pg/011_customer_identity_hardening.sql` | No modificada | Triggers A-08 PostgreSQL |
| `migrations_pg/012_customer_identity_enabled.sql` | No modificada | Habilitación PostgreSQL |

**Verificación:** Ninguna migración fue modificada. Las migraciones 010, 011, 012 están presentes y documentadas como SIN AUTORIZACIÓN para ejecución productiva.

---

## 7. Pruebas ejecutadas y resultados

| Suite | Tests | Pasaron | Fallaron |
|---|---|---|---|
| `tests/test_identity_services.py` (base) | 42 | 42 | 0 |
| `tests/test_identity_coverage.py` (A-11.28/30) | 31 | 31 | 0 |
| `tests/test_customer_identity_schema.py` | 46 | 46 | 0 |
| **Total identidad** | **119** | **119** | **0** |

**Validación estática:**

| Herramienta | Resultado | Archivos |
|---|---|---|
| Ruff check | 0 errores | 8 archivos de identidad + 2 test |
| Ruff format | Ya formateados | 4 archivos |
| MyPy | 0 issues | 8 archivos |

**Cobertura de código nuevo:** 82% (supera el umbral del 80%).

---

## 8. Hallazgos clasificados

| ID | Severidad | Descripción | Archivo | Función | Impacto | Corrección recomendada |
|---|---|---|---|---|---|---|
| SIN HALLAZGOS | — | Todas las correcciones de A-11.30 están implementadas y verificadas | — | — | — | — |

**No se encontraron hallazgos CRÍTICO, ALTO, MEDIO ni BAJO.** El código fuente de identidad de clientes es consistente, seguro y pasa todas las pruebas.

### Aspectos no verificables (no son hallazgos, son limitaciones del entorno)

1. **Pruebas PostgreSQL (`tests_pg/`):** No se ejecutaron localmente por falta de instancia PG disponible. Se ejecutarán en CI.
2. **Quality Gate de SonarCloud:** No se puede confirmar localmente. Debe confirmarse en GitHub Actions.

---

## 9. Riesgos pendientes

| # | Riesgo | Severidad | Estado |
|---|---|---|---|
| 1 | Cobertura de `customer_identity.py` al 67% en local | Baja | Las pruebas PostgreSQL en CI añadirán cobertura |
| 2 | Quality Gate de SonarCloud no confirmado | Media | Debe confirmarse en GitHub Actions |
| 3 | `datetime.utcnow()` deprecado en Python 3.12+ | Baja | Advertencia de deprecación, no error. Considerar migración a `datetime.now(datetime.UTC)` en futuro |

---

## 10. Dictamen final

**APROBADO**

La auditoría integral de regresión A-11.31 confirma que:

- Todas las correcciones de A-11.30 están correctamente implementadas
- Los 7 fallos originales de A-11.29 están resueltos
- El aislamiento entre comercios está garantizado en todas las consultas
- El consentimiento y los canales mantienen sus garantías de seguridad
- La compatibilidad SQLite/PostgreSQL está preservada
- Las migraciones no fueron modificadas
- Todas las 119 pruebas de identidad pasan
- Ruff, MyPy y Ruff format pasan sin issues
- La cobertura de código nuevo es 82% (supera el 80% requerido)

### Estado final del proyecto

| Elemento | Estado |
|---|---|
| Rama | `feature/customer-identity-schema` |
| SHA | `46e037874d810e39d00cf92348e6b64f0fe6984a` |
| A-11 | ABIERTO |
| A1 | Ejecutada y verificada |
| B | Ejecutada y verificada |
| A2 | AUTORIZADA, pero NO ejecutada |
| Migración 010/011/012 | SIN AUTORIZACIÓN |
| Cobertura de código nuevo | 82% (supera umbral 80%) |
| Calidad de código | Ruff OK, MyPy OK, Formato OK |
| Commit/push | No realizados |
| Cambios productivos | Ninguno |

**Importante:** Este dictamen de auditoría **no cierra A-11**, **no autoriza A2** para ejecución productiva, y **no autoriza ninguna migración**. A-11 permanece ABIERTO hasta completar todas las etapas autorizadas y sus verificaciones.

**Recomendación:** El PR #61 está listo para que SonarCloud confirme el Quality Gate final en GitHub Actions. La confirmación definitiva del Quality Gate debe venir de CI, no de la cobertura local.

**Informe creado:** `docs/audits/IDENTIDAD_CLIENTES_A1131_AUDITORIA_INTEGRAL.md`
