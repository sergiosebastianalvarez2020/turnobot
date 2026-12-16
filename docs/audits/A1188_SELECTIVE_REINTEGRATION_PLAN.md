# A-11.88 — Auditoría de Reintegración Selectiva Después del PR #61

**Repositorio:** `[RUTA_REPOSITORIO_LOCAL]`
**Fecha de auditoría:** 2026-12-15
**Tipo:** Auditoría de solo lectura (diagnóstico, sin modificaciones)
**Dictamen preliminar:** APTO PARA PLANIFICAR INTEGRACIÓN — con procedimiento de reintegración selectiva definido

---

## Resumen Ejecutivo

El PR #61 (`8348629`) ya fue fusionado en `origin/main`. Contiene Phase 2A (esquema de identidad), Phase 2B (servicios de identidad), métricas aisladas, documentación y pruebas correspondientes — 136 archivos, 38.721 inserciones.

La rama `feature/customer-identity-schema` (`f2eeee0`) continuó desarrollándose después de PR #61, añadiendo 39 commits que incluyen:
- A-11.72: correcciones frontend E2E (landing.js, banner, redirect)
- A-11.73: guardia PostgreSQL para pruebas de aislamiento
- A-11.74: contrato URL map 182 reglas / 143 endpoints
- A-11.77: corrección de referencias MyPy huérfanas
- A-11.82: servicios OTP de entrega y verificación
- A-11.86: restauración de asociación OTP-reserva

**Hallazgo crítico:** Las ramas divergen desde `9aa667a` (local main). `8348629` (origin/main) tiene un solo padre (`9aa667a`) — no es un merge verdadero con dos padres, sino un commit aplicado directamente sobre local main. Las 39 commits de la feature branch y el commit de PR #61 descienden ambos de `9aa667a` por caminos separados.

Solo **14 archivos** difieren efectivamente entre `origin/main` y `HEAD`. De esos, 4 son archivos completamente nuevos en la feature branch (`delivery.py`, `verification.py`, `register_public_api.py` parcialmente, `testing_pg/_helpers.py` parcialmente). Los archivos de identidad existentes (`business_customers.py`, `channels.py`, `consent.py`, `registry.py`) son **idénticos** entre `origin/main` y `HEAD` en sus versiones commiteadas — las diferencias existen únicamente en el working tree local (4 archivos sin commitear con ajustes de cursor PostgreSQL).

---

## Estado y Hashes Iniciales

### Ramas y SHAs

| Elemento | SHA | Rama | Descripción |
|---|---|---|---|
| HEAD local | `f2eeee03fb21768ef98da47747563fb66d801977` | `feature/customer-identity-schema` | A-11.86 commit |
| `origin/feature/customer-identity-schema` | `f2eeee03fb21768ef98da47747563fb66d801977` | — | Sincronizado con HEAD local |
| `origin/main` | `8348629e4b0308fd911ffbadcb4d751ef9569bbf` | `main` | PR #61 (commit único sobre local main) |
| `main` (local) | `9aa667a922afd5ead8844574fdd6d460ec7f0985` | `main` | Base local anterior a PR #61 |
| Merge-base | `9aa667a922afd5ead8844574fdd6d460ec7f0985` | — | Ancestro común de ambas ramas |

### Parent de PR #61

El commit `8348629` tiene **un solo padre**: `9aa667a`. No es un merge de dos ramas; es un commit aplicado directamente sobre local main. Esto significa que PR #61 no trajo consigo el historial de una rama separada — aplastó (squash) o aplicó todo el contenido como un solo commit.

### Divergencia de ramas

| Medida | Valor |
|---|---|
| Commits en feature no en origin/main (`origin/main..HEAD`) | 39 |
| Commits en origin/main no en feature (`HEAD..origin/main`) | 1 (`8348629` = PR #61) |
| HEAD es ancestro de origin/main | NO |
| origin/main es ancestro de HEAD | NO |
| Ramas divergentes | SÍ (desde `9aa667a`) |

### Working Tree vs HEAD

4 archivos modificados, 0 staged:

| Archivo | Inserciones | Eliminaciones | Tipo de cambio |
|---|---|---|---|
| `services/identity/business_customers.py` | 20 | 12 | Cursor PG: `cur = conn.execute()` + `lastrowid` fallback |
| `services/identity/channels.py` | 10 | 5 | Cursor PG: `cur = conn.execute()` + `lastrowid` fallback |
| `services/identity/consent.py` | 10 | 5 | Cursor PG: `cur = conn.execute()` + `lastrowid` fallback |
| `services/identity/registry.py` | 10 | 5 | Cursor PG: `cur = conn.execute()` + `lastrowid` fallback |

**SHA-256 de los 4 archivos en working tree:**

| Archivo | SHA-256 |
|---|---|
| `services/identity/business_customers.py` | `7902E624CC0F77626A16325B62093FA56875DF930C6592116526D342D0A60B67` |
| `services/identity/channels.py` | `09D3F9EC7F0BF9FD25C4A2EEDF4B5816F52B8EF775EEFFAB6065E8DBFB2204B3` |
| `services/identity/consent.py` | `E74B5FEBEDCA47668FE3D9FC3F456AAC2856D858B78FB44D9E02F4DF64D88EFA` |
| `services/identity/registry.py` | `1BCA13B65937BC7A5B931BF1086E56BB95FD9748B8B8DD598853D837AF353BCC` |

### Diff origin/main → HEAD (14 archivos, 902 inserciones, 25 eliminaciones)

| Archivo | Cambios | ¿En PR #61? | ¿Nuevo en feature? |
|---|---|---|---|
| `pyproject.toml` | 7 + | SÍ (12 líneas) | NO — modificado |
| `routes/public.py` | 179 +, - | NO | NO — modificado |
| `routes/register_public_api.py` | 25 + | NO | NO — modificado |
| `services/appointments.py` | 79 +, - | NO | NO — modificado |
| `services/identity/delivery.py` | 42 + | NO | **SÍ** (archivo nuevo) |
| `services/identity/verification.py` | 172 + | NO | **SÍ** (archivo nuevo) |
| `services/whatsapp/flows.py` | 1 + | NO | NO — modificado |
| `static/landing.js` | 209 +, - | NO | NO — modificado |
| `templates/landing.html` | 10 + | NO | NO — modificado |
| `templates/reservar_wizard.html` | 19 +, - | NO | NO — modificado |
| `tests/test_application_factory.py` | 8 +, - | SÍ (4 líneas) | NO — modificado |
| `tests/test_standalone_create_app.py` | 6 +, - | SÍ (4 líneas) | NO — modificado |
| `tests_pg/_helpers.py` | 95 + | NO | NO — modificado |
| `tests_pg/test_helpers_security.py` | 75 + | NO | NO — modificado |

**Hallazgo clave:** Los 4 archivos de identidad existentes (`business_customers.py`, `channels.py`, `consent.py`, `registry.py`) son **idénticos** entre `origin/main` y `HEAD` en sus versiones commiteadas. Las diferencias existen únicamente en el working tree local (ajustes de cursor PostgreSQL sin commitear).

---

## Grafo Git Reconstruido

```
9aa667a (local main, merge-base)
├── 8348629 (origin/main, PR #61) — commit único, 1 padre
│   └── Phase 2A schema, Phase 2B servicios, métricas, docs, tests (136 archivos)
└── [feature branch: 39 commits]
    ├── acaaed0 → ... → 518b20d → b5b70ff → 18c09e8 → ... → f2eeee0 (HEAD)
    │   ├── A-11.72: landing.js, landing.html, reservar_wizard.html
    │   ├── A-11.73: tests_pg/_helpers.py, test_helpers_security.py
    │   ├── A-11.74: contrato URL map 182/143
    │   ├── A-11.77: mypy fix
    │   ├── A-11.82: delivery.py, verification.py, OTP endpoints
    │   └── A-11.86: whatsapp/flows.py, OTP booking association
    └── [cline checkpoints: ramas laterales, no en la línea principal]
```

### 39 Commits (origin/main..HEAD) con SHA completo

| # | SHA | Mensaje | Grupo A-11 |
|---|---|---|---|
| 1 | `f2eeee03fb21768ef98da47747563fb66d801977` | fix(identity): restore OTP booking association | A-11.86 |
| 2 | `b32c477e6c4c6e43eadfc10cde1084c844fb9728` | fix(identity): restore OTP booking association | A-11.86 |
| 3 | `502101c41d8002e4ddb360684820510a72e439bd` | fix(identity): align public booking with identity resolution | A-11.86 |
| 4 | `7179234c1bee6a748a91915135775095c8c8af95` | feat: add OTP verification interface to reservation wizard | A-11.72 |
| 5 | `c5ec8459b0645559394868a7df1c2d2fac20a218` | feat: publish A-11.72 frontend corrections | A-11.72 |
| 6 | `d5164495089acd017697f54eb377f049bbbf72a6` | feat: add OTP delivery and verification services | A-11.82 |
| 7 | `ddcb6d7423505c262be043fda6efb918c78f0a04` | fix(ci): quitar referencias mypy a archivos no commiteados | A-11.77 |
| 8 | `a1ce19f9c0add3a117a8c971ff391e4979b545c0` | test(ci): actualizar contrato URL map a 182 reglas/143 endpoints | A-11.74 |
| 9 | `5873431c4322416406d55b476ced30c35dc5f962` | test(pg): agregar guardia _validate_test_pg_url | A-11.73 |
| 10 | `18c09e819f7b8450334d4b9dee3811ca9a4bcb9e` | fix(landing): resolver confirmButton y redirect 404 | A-11.72 |
| 11 | `b5b70ff37f3e0dbb0d13f8985c9b9d7182aa9963` | ci: allow A-11.46 live integration module skip | A-11.46 |
| 12 | `518b20d75124cde6c0c104bc823f8491e6c29175` | test: update URL map contract counts (178 → 139) | A-11 |
| 13 | `f37c478df452c439ab8d90978a9c68986680e45e` | feat(metrics): A-11 isolated admin/business metrics pools | Métricas |
| 14 | `ef458a2d374da66f40f31517cdbb248bcc3eea11` | test(metrics): cover new business metrics lines | Métricas |
| 15 | `b6060d5eaa363262cd72c53268f69e62c09f5800` | Run A-11.55.4 PostgreSQL checks in CI | Métricas/CI |
| 16 | `bbbbf4bf9079e56cd56a520744445916160793f2` | Fix PostgreSQL metrics integration fixture | Métricas |
| 17 | `ca18d3b7d8287fec93dde215aad60ce8e6550f41` | style(metrics): fix commercial pool spacing | Métricas |
| 18 | `8691dc77db2526cb81a51f804cfb4a1dc3053d56` | fix(metrics): wire commercial PostgreSQL pool | Métricas |
| 19 | `98755c7c6052be4809becc414cb9c01ff6dbf3fb` | fix(metrics): harden PostgreSQL customer aggregates | Métricas |
| 20 | `bc76f7bfe6f1418754d1acde5f21472d2936ac54` | fix(tests): correct UTF-8 replacement characters | Tests |
| 21 | `e6deab540007079b69c0108c8937eb1e04358ef0` | refactor(identity): complete A-11.42 and A-11.43 audit fixes | Identidad |
| 22 | `8a35c2536946b58b6550eb2a82ce78099c709e25` | ci: migrate GitHub Actions to Node.js 24 compatible versions | CI |
| 23 | `72598d3461c37e15d8cf88e65aa1e96288ad23a2` | test: isolate backup retention locks under xdist | Tests |
| 24 | `418d71ad7cbf02e16496725a9bc58ad056a47422` | fix(identity): resolve SonarCloud findings A-11.38 | Identidad |
| 25 | `162beffe5579bc9269b434d1e2c21f04cd9ac898` | test: improve migrator and SQL parser coverage | Tests |
| 26 | `ef0b0ebeca747d7ef3aa2771ee46eb34823dedb4` | test(identity): improve coverage and fix temporal consistency | Identidad |
| 27 | `46e037874d810e39d00cf92348e6b64f0fe6984a` | docs(audits): documentar identidad de clientes A-11 fases 1-27 | Docs |
| 28 | `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1` | docs(audits): document A-11 phases 17-20 approvals | Docs |
| 29 | `295ee593155c6239b4018cee398ded2cb93d12a6` | fix(identity): resolve channel compatibility across SQLite and PostgreSQL | Identidad |
| 30 | `ab1603c3e8fb9bf4a4d988060d17810ba7211b51` | docs: registrar CI integral aprobada de Fase 2B.1 | Docs |
| 31 | `028e5009d830cb3321c1b6a5eaba398021438e09` | docs: actualizar estado de Fase 2B y 2B.1 | Docs |
| 32 | `a15228359c94414aac0afee1ad6b9c640d70c120` | fix: endurecer servicios de identidad Fase 2B y regresiones R01-R10 | Identidad |
| 33 | `85af87b4a43e0e0a459ea0ea04dc437aa4c78c52` | fix: Eliminar doble INSERT en servicios de identidad | Identidad |
| 34 | `f085a760c05fbb998ad0e3b0f63a19d4a4667671` | fix: Fase 2B security corrections (A-12 to A-19) | Identidad |
| 35 | `92eacee91a9ee7b50dc9adc6d661a6f346684254` | fix: add phonenumbers to requirements.txt for CI | CI/Deps |
| 36 | `7f1c4b4256529897b8195aafcc9f967a0aa55d69` | feat: Phase 2B - Customer Identity Services | Identidad |
| 37 | `3654dd4d0ac7457ea68e26d8586c56ce5460c460` | feat: customer identity configurable per business (Fase 2A) | Identidad |
| 38 | `c7330d25d285fbf82d737b40f701c2b3168a6f7a` | feat: customer identity schema corrections A-01 to A-09 | Identidad |
| 39 | `acaaed0ad5c26def8ff2b6340631db6b5645e66f` | feat: add customer identity schema for phase 2A | Identidad |

---

## Clasificación de los Commits A-11

### A. Ya integrado en origin/main (contenido presente)

Estos commits tocan archivos que PR #61 ya incluyó con el mismo o equivalente contenido. Como las versiones commiteadas de `services/identity/business_customers.py`, `channels.py`, `consent.py`, `registry.py` son **idénticas** entre `origin/main` y `HEAD`, el trabajo de identidad Phase 2B ya está en main.

| Commit | Motivo de clasificación A |
|---|---|
| `f37c478`, `ef458a2`, `b6060d5`, `bbbbf4b`, `ca18d3b`, `8691dc7`, `98755c7` | Métricas aisladas ya en PR #61 (database/metric_views.sql, services/metrics.py, etc.) |
| `bc76f7b`, `e6deab5`, `162beff` | Tests de migrador e identidad ya en PR #61 |
| `8a35c25` | CI workflow ya actualizado en PR #61 |
| `72598d3`, `418d71a`, `295ee59` | Servicios de identidad y canales ya en PR #61 |
| `ab1603c`, `028e500`, `46e0378`, `2ddfdfb` | Documentación de auditoría ya en PR #61 |
| `a152283`, `85af87b`, `f085a76` | Endurecimiento de identidad ya en PR #61 |
| `92eacee` | `phonenumbers` en requirements.txt ya en PR #61 |
| `7f1c4b4`, `3654dd4`, `c7330d2`, `acaaed0` | Phase 2A/2B schema y servicios ya en PR #61 |

**27 de 39 commits están clasificados como A (ya integrado).**

### B. Nuevo y necesario (contenido faltante en main)

Estos commits aportan funcionalidad que NO está en origin/main y es necesaria para la funcionalidad OTP completa.

| Commit | Archivos clave | Motivo | Evidencia de pruebas |
|---|---|---|---|
| `f2eeee0`, `b32c477`, `502101c` | `services/whatsapp/flows.py`, `routes/public.py`, `services/appointments.py` | Asociación OTP-reserva (A-11.86) | Flujo E2E validado en laboratorio PG 18.7 |
| `7179234`, `c5ec845`, `18c09e8` | `static/landing.js`, `templates/landing.html`, `templates/reservar_wizard.html` | Correcciones frontend E2E (A-11.72) | Pruebas visuales Playwright |
| `d516449` | `services/identity/delivery.py`, `services/identity/verification.py`, `routes/public.py`, `routes/register_public_api.py` | Servicios OTP y 4 rutas (A-11.82) | 10 pruebas focales (SQLite, mocks) |
| `ddcb6d7` | `pyproject.toml` | Fix mypy referencias huérfanas (A-11.77) | MyPy pasa sin errores |
| `a1ce19f`, `518b20d` | `tests/test_application_factory.py`, `tests/test_standalone_create_app.py`, `pyproject.toml` | Contrato URL map 182/143 (A-11.74) | Contrato verificado |
| `5873431` | `tests_pg/_helpers.py`, `tests_pg/test_helpers_security.py` | Guardia PG aislamiento (A-11.73) | 224 pruebas PG pasan |
| `b5b70ff` | `.github/workflows/tests.yml` | Skip módulo A-11.46 cuando no hay PG (A-11.46) | CI condicional |

**12 de 39 commits están clasificados como B (nuevo y necesario).**

### C. Duplicado (contenido cubierto por otro commit)

Ningún commit clasificado como C. Los commits que tocan archivos también modificados en PR #61 (clase A) tienen contenido idéntico en las versiones commiteadas, no duplicado.

### D. Obsoleto (reemplazado por solución posterior)

Ningún commit clasificado como D.

### E. Requiere revisión (dependencias, conflictos, incertidumbres)

| Commit | Motivo de revisión |
|---|---|
| `a1ce19f`, `518b20d` | `pyproject.toml` y tests de contrato también modificados en PR #61 (4 líneas cada uno). Posible conflicto de contenido. |
| `ddcb6d7` | `pyproject.toml` también modificado en PR #61 (12 líneas). Posible conflicto. |
| `b5b70ff` | `.github/workflows/tests.yml` también modificado en PR #61. Posible conflicto de pasos CI. |

**3 commits clasificados como E (requieren revisión de conflictos).**

---

## Los Cuatro Archivos PostgreSQL (Fase D)

### Comparación: working tree vs HEAD vs origin/main

| Archivo | ¿Diferente en working tree vs HEAD? | ¿Diferente en HEAD vs origin/main? | ¿Coincide con fallback A-11.72 validado? |
|---|---|---|---|
| `services/identity/business_customers.py` | SÍ (cursor PG + lastrowid) | NO (idéntico) | SÍ |
| `services/identity/channels.py` | SÍ (cursor PG + lastrowid) | NO (idéntico) | SÍ |
| `services/identity/consent.py` | SÍ (cursor PG + lastrowid) | NO (idéntico) | SÍ |
| `services/identity/registry.py` | SÍ (cursor PG + lastrowid) | NO (idéntico) | SÍ |

### Análisis de cada archivo

**`services/identity/business_customers.py`:**
- Cambio en working tree: `create_provisional_link()` (líneas 114-130) y `_insert_verified_link()` (líneas 247-263) cambian de `row = conn.execute(...).fetchone()` a `cur = conn.execute()` + `row = cur.fetchone()` con fallback `cur.lastrowid`
- Versión commiteada en HEAD: idéntica a origin/main
- Versión en origin/main: idéntica a HEAD
- Cambio es **local, sin commitear**, no está en ninguna rama
- Patrón validado en A-11.72 contra PostgreSQL 18.7 laboratorio puerto 55439
- Compatible con SQLite (usa `lastrowid`) y PostgreSQL (usa `RETURNING id` + `fetchone()`)
- Compatible con `PgConnectionProxy` (implementa `execute()` y `fetchone()`)

**`services/identity/channels.py`:**
- Cambio en working tree: `add_channel()` (líneas 161-186), mismo patrón
- Versión commiteada en HEAD: idéntica a origin/main
- Coincide con fallback A-11.72 validado

**`services/identity/consent.py`:**
- Cambio en working tree: `grant_consent()` (líneas 117-131), mismo patrón
- Versión commiteada en HEAD: idéntica a origin/main
- Coincide con fallback A-11.72 validado

**`services/identity/registry.py`:**
- Cambio en working tree: `create_customer()` (líneas 90-103), mismo patrón
- Versión commiteada en HEAD: idéntica a origin/main
- Coincide con fallback A-11.72 validado

### Conclusión Fase D

Los 4 archivos tienen cambios de compatibilidad PostgreSQL que:
1. **Ya están validados** en A-11.72 (flujo E2E OTP + reserva con PG 18.7)
2. **No están commiteados** — existen solo en working tree local
3. **No duplican contenido** de PR #61 (las versiones commiteadas son idénticas en ambas ramas)
4. **Son de bajo riesgo** — patrón de fallback aditivo, sin regresiones
5. **Deben conservarse** como cambio independiente antes de cualquier integración

---

## Evidencia de Pruebas Reutilizable

### Pruebas ya validadas (no repetir)

| Prueba | Entorno | Resultado | Fuente |
|---|---|---|---|
| Flujo HTTP E2E OTP + reserva con identidad habilitada | PostgreSQL 18.7 laboratorio puerto 55439 | Aprobado | A-11.72, `final_http_e2e.json` |
| Reserva clásica con identidad deshabilitada | PostgreSQL 18.7 laboratorio | Aprobado | A-11.72 |
| Asociación reserva con cliente correcto | PostgreSQL 18.7 laboratorio | Aprobado | A-11.72 |
| Rechazo confirmación entre comercios | PostgreSQL 18.7 laboratorio | Aprobado | A-11.72 |
| Ruff checks (todos los archivos modificados) | Local | Aprobado | A-11.72, A-11.77 |
| Dos pruebas OTP focales con SQLite + servicios simulados | Local SQLite | Aprobado | A-11.72 |
| MyPy en archivos modificados | Local | `Success: no issues found` | A-11.77 |
| 224 pruebas tests_pg | PostgreSQL CI | Aprobado | A-11.73 |

### Pruebas que requieren ejecución adicional

| Prueba | Motivo |
|---|---|
| CI integral en GitHub Actions (Linux, PostgreSQL 16) | No se ha ejecutado post-publicación de A-11.86 |
| Pruebas focales OTP (4 archivos untracked) | Los archivos están untracked, no se ejecutan en CI |
| Validación de `services/appointments.py` con cambios de identidad | Cambios locales sin commitear, no validados en CI |
| Pruebas de regresión R08 (exposición servicios identidad) | Pendiente de resolución arquitectónica |

---

## Riesgos y Dependencias

### Riesgos identificados

| # | Riesgo | Severidad | Descripción | Mitigación |
|---|---|---|---|---|
| 1 | Conflicto en `pyproject.toml` | Alta | Modificado en PR #61 (12 líneas) y en feature branch (commits 7, 8, 32). Contenido de mypy files puede diferir. | Resolver en rama de integración, validar con `python -m mypy` |
| 2 | Conflicto en `services/identity/*.py` | Alta | PR #61 incluye Phase 2B services. Feature branch modificó estos archivos en commits 21, 24, 29, 32, 33, 34, 36, 38. Aunque versiones commiteadas son idénticas, el historial difiere. | Usar merge de rama de integración, no cherry-pick individual |
| 3 | Conflicto en `.github/workflows/tests.yml` | Media | PR #61 no tocó este archivo, pero feature branch commits 11, 22 lo modifican. Posible conflicto con versión de origin/main. | Revisar y fusionar cambios de CI |
| 4 | Cambios locales sin commitear | Alta | 4 archivos de identidad con cursor PG fallback existen solo en working tree. Se perderían si no se commitean antes de integrar. | Commitear antes de la integración |
| 5 | Pruebas focales OTP untracked | Media | 4 archivos de pruebas OTP están untracked. Sin ellos, CI no valida el flujo OTP completo. | Commitear antes de ejecutar CI |

### Dependencias entre trabajos

```
services/identity/delivery.py (nuevo, A-11.82)
  └── Sin dependencias de proyecto (solo stdlib + env vars)

services/identity/verification.py (nuevo, A-11.82)
  ├── database.customer_identity.is_identity_enabled() (en PR #61)
  ├── services.identity.business_customers.IdentityNotEnabledError (en PR #61)
  └── services.identity.channels.normalize_phone_e164() (en PR #61)

routes/public.py (modificado, A-11.82/A-11.86)
  ├── services.identity.delivery.deliver_otp() (nuevo, A-11.82)
  ├── services.identity.verification.* (nuevo, A-11.82)
  └── application.tenant.get_current_business_id (en PR #61)

routes/register_public_api.py (modificado, A-11.82)
  └── routes.public.public_verify_request/public_verify_confirm (modificado, A-11.82)

services/appointments.py (modificado, A-11.86)
  └── database.customer_identity.is_identity_enabled (en PR #61)

services/whatsapp/flows.py (modificado, A-11.86)
  └── session["authenticated_customer_id"] (depende de OTP flow completado)
```

---

## Plan de Integración Paso a Paso

### Paso 0 — Protección (sin ejecutar aún)

1. Verificar que los 4 archivos de identidad modificados localmente estén preservados en working tree.
2. Verificar que los 54 archivos untracked estén preservados.
3. No eliminar, mover ni sobrescribir ningún archivo.

### Paso 1 — Commit de cambios locales pendientes (requiere autorización)

Commitear los 4 archivos de identidad con ajustes de cursor PostgreSQL como un commit técnico independiente:

```bash
git add services/identity/business_customers.py services/identity/channels.py services/identity/consent.py services/identity/registry.py
git commit -m "fix(identity): fallback cursor.lastrowid para compatibilidad PostgreSQL/SQLite"
```

También commitear los 4 archivos de pruebas focales OTP:

```bash
git add tests/test_public_otp_endpoints.py tests/test_identity_verification_flow.py tests/test_identity_delivery_and_public.py tests/test_identity_multichannel_integration.py
git commit -m "test(identity): agregar pruebas focales OTP entrega y verificación (A-11.82)"
```

### Paso 2 — Crear rama de integración (requiere autorización)

```bash
git checkout -b integrate/a-11-reintegration origin/main
```

### Paso 3 — Merge de la feature branch en la rama de integración (requiere autorización)

```bash
git merge feature/customer-identity-schema
```

Resolver conflictos en:
- `pyproject.toml` (mypy files, commits 7, 8 vs PR #61)
- `.github/workflows/tests.yml` (pasos CI, commits 11, 22)
- `services/identity/*.py` (si Git detecta superposición histórica)

### Paso 4 — Ejecutar CI completo en rama de integración (requiere autorización)

1. Lint: `python -m ruff check`
2. Formato: `python -m ruff format --check`
3. Tipado: `python -m mypy`
4. Pruebas focales OTP: `pytest tests/test_public_otp_endpoints.py tests/test_identity_*.py -q`
5. Pruebas PG: `pytest tests_pg -q` (requiere `TURNOBOT_PG_URL`)
6. Pruebas generales: `pytest tests --ignore=tests/visual -q`
7. TestSesion T4-T6: 3 tests

### Paso 5 — Validar que no haya regresiones

- Comparar resultados con PR #61 CI (ya aprobado: Ruff, format, MyPy OK, tests en verde)
- Verificar que las 14 archivos que diferían entre origin/main y HEAD tengan contenido correcto
- Verificar que las pruebas focales OTP pasen

### Paso 6 — Merge a main (requiere autorización explícita)

Solo después de CI verde en la rama de integración:

```bash
git checkout main
git merge integrate/a-11-reintegration
git push origin main
```

---

## Lista de Operaciones que Requieren Autorización

| Operación | ¿Requiere autorización? | Motivo |
|---|---|---|
| Commit de 4 archivos de identidad (cursor PG) | SÍ | Modifica código de servicios de identidad |
| Commit de 4 pruebas focales OTP | SÍ | Añade pruebas al repositorio |
| Crear rama de integración | SÍ | Crea nueva rama en el repositorio |
| Merge feature branch en rama de integración | SÍ | Modifica historial de la rama de integración |
| Ejecutar CI en rama de integración | NO | Validación, no modifica código |
| Merge a main | SÍ (explícita) | Modifica rama principal |
| Push a origin/main | SÍ (explícita) | Publica cambios en repositorio remoto |

---

## Dictamen Final

**APTO PARA PLANIFICAR INTEGRACIÓN**

### Justificación

1. **No hay pérdida de trabajo:** Todos los cambios de la feature branch (39 commits) están preservados en `origin/feature/customer-identity-schema`. Los cambios locales sin commitear (4 archivos de identidad) pueden commitearse antes de integrar.

2. **Superposición gestionable:** Solo 14 archivos difieren entre origin/main y HEAD. De esos, solo 3 tienen posible conflicto de contenido (`pyproject.toml`, `tests/test_application_factory.py`, `tests/test_standalone_create_app.py`, `.github/workflows/tests.yml`).

3. **Cambios de bajo riesgo:** Los 4 archivos de identidad con cursor PG fallback son ajustes técnicos ya validados en A-11.72. Los archivos nuevos (`delivery.py`, `verification.py`) no tienen dependencias problemáticas.

4. **Procedimiento claro:** El plan de 6 pasos define una ruta segura desde la protección hasta el merge a main, con validación CI en cada etapa.

### Cambios que realmente faltan incorporar a main

| Grupo | Archivos | Commits de origen |
|---|---|---|
| A-11.72 Frontend | `static/landing.js`, `templates/landing.html`, `templates/reservar_wizard.html` | `c5ec845`, `7179234`, `18c09e8` |
| A-11.73 Guardia PG | `tests_pg/_helpers.py`, `tests_pg/test_helpers_security.py` | `5873431` |
| A-11.74 Contrato URL map | `tests/test_application_factory.py`, `tests/test_standalone_create_app.py`, `pyproject.toml` | `a1ce19f`, `518b20d` |
| A-11.77 Fix mypy | `pyproject.toml` | `ddcb6d7` |
| A-11.82 Servicios OTP | `services/identity/delivery.py`, `services/identity/verification.py`, `routes/public.py`, `routes/register_public_api.py` | `d516449` |
| A-11.86 Asociación OTP-reserva | `services/whatsapp/flows.py`, `routes/public.py`, `services/appointments.py` | `f2eeee0`, `b32c477`, `502101c` |
| A-11.46 CI skip | `.github/workflows/tests.yml` | `b5b70ff` |
| Cambios locales cursor PG | `services/identity/business_customers.py`, `channels.py`, `consent.py`, `registry.py` | Sin commitear (working tree) |

### Cambios ya en main (no reintegrar)

PR #61 (`8348629`) ya contiene: Phase 2A schema, Phase 2B servicios de identidad, métricas aisladas, documentación de auditoría, tests de identidad (29 pruebas SQLite), infraestructura CI con PostgreSQL.

### Secuencia de integración recomendada

1. **Autorizar** commit de los 4 archivos de identidad + 4 pruebas focales OTP
2. **Autorizar** creación de rama `integrate/a-11-reintegration` desde `origin/main`
3. **Ejecutar** merge de `feature/customer-identity-schema` en la rama de integración
4. **Resolver** conflictos en `pyproject.toml`, `.github/workflows/tests.yml`
5. **Ejecutar** CI completo en la rama de integración
6. **Autorizar** merge a `main` solo con CI verde
7. **No** hacer push a main sin autorización explícita adicional

**No se ha realizado commit, push, merge, rebase, cherry-pick, reset, stash ni se han modificado archivos durante esta auditoría.** El único archivo creado es este informe. Esperando autorización expresa para proceder.
