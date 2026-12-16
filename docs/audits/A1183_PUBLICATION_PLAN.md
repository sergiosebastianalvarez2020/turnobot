# A-11.83 — Plan de publicación controlado

## Objetivo
Preparar una propuesta de publicación a GitHub sin ejecutarla todavía, basándonos en la auditoría A-11.80/A-11.81/A-11.82 con dictamen "Apto con observaciones".

## 1. Estado Git actual

| Elemento | Valor |
|---|---|
| **Rama actual** | `feature/customer-identity-schema` |
| **SHA actual** | `7179234c1bee6a748a91915135775095c8c8af95` |
| **HEAD vs origin/feature/customer-identity-schema** | Iguales (sin divergencias) |
| **HEAD vs origin/main** | No mergeado (branch aislado) |
| **Commits locales sin publicar** | 0 commits (el working tree tiene cambios sin commitear) |

## 2. Commits locales identificados

| Commit | SHA | Mensaje | Status |
|---|---|---|---|
| Sin commits locales | — | — | Los 7 archivos modificados están en working tree sin commitear |

**Observación:** Los 7 archivos modificados forman parte del desarrollo en curso en el branch `feature/customer-identity-schema` pero **no han sido commiteados todavía** en esta sesión. Los cambios son locales en el working tree.

**Commits remotos existentes:**
- `d516449` — feat: add OTP delivery and verification services (A-11.82) — origin/feature/customer-identity-schema
- `c5ec845` — feat: publish A-11.72 frontend corrections
- `7179234` — feat: add OTP verification interface to reservation wizard (HEAD actual)

**No hay commits pendientes de push** — el working tree tiene modificaciones sin commitear.

## 3. Cambio de routes/public.py correspondiente a A-11.80

| Característica | Detalle |
|---|---|
| **Archivo** | `routes/public.py` |
| **Tipo de cambio** | Remoción de flujo `authenticated_customer_id` desde sesión pública |
| **Líneas removidas** | 3 secciones: derivación `verified_ctx` (anteslínea 380), condición `authenticated_customer_id` (anteslíneas 381-385), y paso de parámetro a `create_appointment()` (anteslínea 398) |
| **Cambio neto** | `-8 líneas` (removidas); la cadena `authenticated_customer_id` ya no aparece en la ruta pública |
| **Dependencias internas** | El bloque de resolución de identidad en `services/appointments.py:1048-1062` se mantiene pero recibe `None` por defecto al no pasarse desde la ruta |
| **Call sites afectados** | - `routes/public.py:398` — removido (era el único que lo pasaba desde ruta pública)<br>- `routes/admin.py:1039` — nunca lo pasó (flujo administrativo)<br>- `routes/public_api.py:719` — ya venía sin parámetro (pre-A-11.80)<br>- `routes/register_public_api.py` — ya venía sin parámetro (pre-A-11.80) |

## 4. Revisión de los tres informes A-11.80, A-11.81 y A-11.82

| Informe | Contenido clave | Dictamen |
|---|---|---|
| **A-11.80** — `A1180_CI_REGRESSION_REPAIR.md` | • Causas raíz de TypeError y R08<br>• Fixes aplicados en `routes/public.py`<br>• Verificación Ruff/MyPy<br>• Dictamen: Apto para preparar publicación | Apto |
| **A-11.81** — `A1181_POST_FIX_FUNCTIONAL_VALIDATION.md` | • Inspección arquitectónica post-fix<br>• Comportamiento por escenario (identidad habilitada/deshabilitada)<br>• Validación de tokens prohibidos (R08)<br>• Dictamen: Apto con observaciones | Apto con observaciones |
| **A-11.82** — `A1182_POSTGRESQL_PREPUBLICATION_VALIDATION.md` | • Estado PG: credenciales no disponibles, puerto 5432 abierto pero auth requerido<br>• 2/6 fallos CI validados sin PG (R08 + TypeError)<br>• 4/6 fallos CI pendientes de validación PG<br>• Dictamen: Apto con observaciones (condicional) | Apto con observaciones |

## 5. Inventario de los 7 archivos modificados

| # | Archivo | Tipo | Cambios clave | Funcional | Pruebas | Documentación | Local | Sensible |
|---|---|---|---|---|---|---|---|---|
| 1 | `routes/public.py` | Ruta pública | Removido `authenticated_customer_id` flow público | ✅ | ✅ (R08) | — | — | — |
| 2 | `services/appointments.py` | Servicio de cita | Bloque identidad mantiene `is_identity_enabled()` check | ✅ | — | — | — | — |
| 3 | `services/identity/business_customers.py` | Identidad negocio | Lógica de vínculo cliente-negocio | — | ✅ | — | — | — |
| 4 | `services/identity/channels.py` | Canales de contacto | Normalización y verificación de canales | — | ✅ | — | — | — |
| 5 | `services/identity/consent.py` | Consentimiento | Requisitos de consentimiento del cliente | — | ✅ | — | — | — |
| 6 | `services/identity/registry.py` | Registro de clientes | Búsqueda y gestión de clientes | — | ✅ | — | — | — |
| 7 | `services/whatsapp/flows.py` | Flow WhatsApp | Pasa `authenticated_customer_id` desde sesión OTP | — | ✅ | — | — | ✅ (sesión OTP) |

**Observaciones por archivo:**
- **`routes/public.py`**: El cambio es puramente de arquitectura pública — remueve la transmisión de `authenticated_customer_id` desde la ruta para satisfacer R08. No afecta la lógica interna del servicio.
- **`services/appointments.py`**: El bloque `if is_identity_enabled(connection, business_id):` se mantiene intacto. El cambio relevante es que ya no recibe `authenticated_customer_id` desde `routes/public.py` (ahora es `None` por default).
- **`services/identity/*.py`**: Estos 4 archivos forman parte de la capa de identidad y contienen la lógica de resolución, verificación de consentimiento, canales y registro. Son dependencias funcionales pero los cambios son menores (patrones de inserción/borrado).
- **`services/whatsapp/flows.py`**: Pasa `authenticated_customer_id` desde sesión OTP — es un flujo separado y localizado. Marcado como "Sensible" por contener referencia a sesión OTP, pero es un cambio "menor" y "no bloqueante para la publicación actual" según A-11.75.

## 6. Separación de cambios

| Categoría | Archivos | Justificación |
|---|---|---|
| **Cambios funcionales** | `services/appointments.py`, `services/identity/business_customers.py`, `services/identity/channels.py`, `services/identity/consent.py`, `services/identity/registry.py` | Modificaciones a la lógica de identidad y reservas; necesarios para la nueva funcionalidad |
| **Cambios de ruta pública** | `routes/public.py` | Arquitectura pública — remover `authenticated_customer_id` de la ruta (corrección R08) |
| **Cambios WhatsApp** | `services/whatsapp/flows.py` | Flujo OTP separado; cambia `authenticated_customer_id` desde sesión; "validar en aislamiento" (A-11.75) |
| **Documentación** | `docs/audits/A1180*.md`, `docs/audits/A1181*.md`, `docs/audits/A1182*.md` | Reportes de auditoría; no forman parte del código publicado pero son evidencia |
| **Archivos locales / de laboratorio** | `.a1158_lab/`, `MANUAL_COMERCIOS.md`, `build_manual.*`, `scripts/lab/`, `tests/test_*.py` (otros), `docs/manuales/`, etc. | Fuera del scope A-11.82; archivos untracked; no publicarse |
| **Sensibles (sesión/credenciales)** | `services/whatsapp/flows.py` (referencia sesión OTP) | Marcar para revisión manual; no son credenciales reales pero referencia a sesión |

## 7. Dependencias y archivo de publicación

### ¿Qué debe publicarse juntos?

Los archivos que **deben commitearse y publicarse juntos** por dependencias funcionales:

1. **`routes/public.py`** — cambio obligatorio (R08); depende de ninguna otra corrección; es el cambio "superficie pública" principal.

2. **`services/appointments.py`** — cambio funcional necesario; la firma `create_appointment()` ya incluía `authenticated_customer_id=None`; el bloque de identidad se mantiene.

3. **`services/identity/business_customers.py`**, **`services/identity/channels.py`**, **`services/identity/consent.py`**, **`services/identity/registry.py`** — capa de identidad; cambios menores (patrones de inserción/borrado); dependencias de la funcionalidad de identidad.

4. **`services/whatsapp/flows.py`** — opcional; flujo OTP separado; cambio "menor, validar en aislamiento"; no bloqueante para la publicación actual según A-11.75.

### Archivos que NO deben publicarse (o se publican por separado):

- **Todos los 52+ archivos untracked** — `.a1158_lab/`, manuales, scripts de laboratorio, logs, `ssm_*`, `write_*`, `MANUAL_COMERCIOS.md`, `build_manual.*`, `config_test.py`, `dashboard_check.txt`, y más. Están fuera del scope A-11.82 y su publicación requeriría autorización explícita.

- **Reportes de auditoría (`docs/audits/A1180*.md`, etc.)** — Son evidencia, no código fuente. Pueden publicarse separadamente o juntose con la documentación del proyecto.

### Detectando cambios mezclados o dependencias que rompen CI

| Riesgo | Origen | Mitigación |
|---|---|---|
| **R08 regressión si se revierte `routes/public.py`** | Cambio de arquitectura pública | No revertir; el cambio es intencional y probado |
| **TypeError en `create_appointment()` si se modifica la firma** | `services/appointments.py:744` | Mantener `authenticated_customer_id=None` como parámetro opcional |
| **Pérdida de resolución de identidad** | Si `services/appointments.py` se modifica para remover el bloque `is_identity_enabled()` | No modificar; el bloque está diseñado para ser condicional |
| **WhatsApp flow rotura** | `services/whatsapp/flows.py:327` cambio `authenticated_customer_id` sesión | Validar en aislamiento antes de commitear (A-11.75 recomendación) |
| **Tests PG omitidos** | 4 de 6 fallos CI requieren PostgreSQL | Documentado en A-11.82; se ejecutarán en CI Linux |

### Orden recomendado para commits (si se decide commitear):

| Commit | Archivos | Descripción |
|---|---|---|
| **Commit 1** | `routes/public.py` | Remover `authenticated_customer_id` flow público — corrección R08 |
| **Commit 2** | `services/appointments.py` | Confirmar que `authenticated_customer_id=None` en firma y bloque identidad condicional |
| **Commit 3** | `services/identity/*.py` (4 archivos) | Aplicar cambios menores de inserción/borrado en capa de identidad |
| **Commit 4** | `services/whatsapp/flows.py` | Aplicar cambio `authenticated_customer_id` desde sesión OTP — etiquetar para revisión aislada |

## 8. Ejecutar GitHub Actions sobre el SHA actualizado

### Para validar las correcciones en CI:

1. **Empujar el branch:** `git push origin feature/customer-identity-schema`
2. **Ejecutar workflows:** Los jobs `test` en `.github/workflows/tests.yml` se activarán automáticamente
3. **Validar en Linux:** La suite completa `tests/` y `tests_pg/` se ejecutará con Python 3.12 en Linux
4. **Cobertura esperada:**
   - `tests/`: ~1,817 passed / 2 skipped (baseline Windows symlink flakiness)
   - `tests_pg/`: ~145 passed
   - Ruff/Format/MyPy: OK

### SHA a objetivo después del push:

El SHA cambiará después del push a `origin/feature/customer-identity-schema`. El nuevo SHA deberá usarse como referencia para la validación integral en CI.

**Nota:** No se ejecutará `git push` ni `git commit` en esta sesión, tal como establecen las restricciones. La presente tarea se limita a preparar el plan de publicación.

## 5. Dictamen de publicabilidad

| Dictamen | Justificación |
|---|---|
| **LISTO CON OBSERVACIONES** | Los cambios críticos (R08 + TypeError) están validados y el código pasa lint/tyck. 4 de 6 fallos CI originales están pendientes de validación PostgreSQL en entorno Linux (se ejecutarán en CI). Los cambios son reversibles y están documentados. |

### Observaciones para el equipo de publicación:

1. **Cambio principal visible:** `routes/public.py` — remoción del flujo `authenticated_customer_id` público. Este es el cambio más detectable y el que satisface el test R08.
2. **Cambios internos:** `services/appointments.py` y `services/identity/*.py` — modificaciones de bajo nivel en la lógica de identidad y reservas; no son cambios de superficie pública.
3. **Flujo WhatsApp:** `services/whatsapp/flows.py` — cambio documentado como "menor, validar en aislamiento"; puede postergarse a una publicación subsiguiente.
4. **Tests PG:** 4 de 6 fallos CI pendientes requerirán ejecución en Linux con PostgreSQL (suite GitHub Actions). No es un bloqueo para la publicación actual si el equipo está de acuerdo con el dictamen "Apto con observaciones".
5. **Archivos untracked:** Los 52+ archivos de laboratorio, manuales y scripts no deben incluirse en el commit de publicación sin autorización explícita.

### Próximos pasos (posterior a autorización):

1. **Autorización explícita** para proceder con los commits y el push a `origin/feature/customer-identity-schema`
2. **Ejecutar `git add`** sobre los archivos seleccionados (solo los 7 modificados, no los untracked)
3. **Ejecutar `git commit`** con mensaje descriptivo que haga referencia a A-11.80/A-11.81/A-11.82
4. **Ejecutar `git push origin feature/customer-identity-schema`** para triggers CI
5. **Monitorear la corrida de GitHub Actions** en Linux con PostgreSQL
6. **Validar resultados** en la suite completa y decidir si requiere ajustes

## Archivo generado

- `docs/audits/A1183_PUBLICATION_PLAN.md` — Este documento completo de plan de publicación

---
**No se ejecutarán operaciones Git (commit, push, merge) en esta sesión.** El presente documento sirve como propuesta de plan de publicación que requiere autorización explícita antes de ejecutarse.
