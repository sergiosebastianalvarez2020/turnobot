# Identidad de Clientes — A-11.42: Refactorización de complejidad cognitiva (S3776)

Fecha: 2026-12-12
Rama: `feature/customer-identity-schema`
SHA inicial: `72598d3461c37e15d8cf88e65aa1e96288ad23a2`. Los cambios de esta tarea quedaron solo locales, sin commit. Nota de estado final: durante la validación apareció en la rama un commit externo ajeno a esta tarea, `8a35c2536946b58b6550eb2a82ce78099c709e25` (`ci: migrate GitHub Actions to Node.js 24 compatible versions`, solo `.github/workflows/tests.yml`, ya presente en el remoto); no toca ninguno de los archivos de A-11.42/A-11.43 ni invalida las corridas locales (las suites no dependen de `tests.yml`).
PR: #61 (OPEN, sin merge)

Naturaleza: refactorización sin cambio de comportamiento ni de contratos públicos. Sin commit, sin push, sin merge, sin despliegue, sin AWS, sin producción, sin migraciones aplicadas ni modificadas, sin A2. La Guía de ayuda permanece intacta.

## 1. Estado inicial del repositorio

- HEAD local y remoto idénticos: `72598d3461c37e15d8cf88e65aa1e96288ad23a2` (verificado con `git rev-parse HEAD` y `git ls-remote`).
- Sin cambios staged; 41 archivos sin rastrear preexistentes de otras líneas (Guía de ayuda, SSM, utilidades e informes históricos), intactos.
- Referencia SonarCloud para ese commit (según prompt de fase): Quality Gate PASSED, 41 issues nuevos, 0 hotspots, 85.8% cobertura en código nuevo, 1.1% duplicación. Sin token SonarCloud en el entorno local: los hallazgos se reconciliaron contra el código local, línea por línea (ver informe A-11.43, matriz completa).

## 2. Hallazgos S3776 reconciliados

| Función | Archivo | SonarCloud | Herramienta local (antes) | Radon cc (antes) |
|---|---|---:|---:|---:|
| `_migrate_self_fks` | `database/migrator.py` | 17 | 17 | 11 |
| `verify_link` | `services/identity/business_customers.py` | 19 | 19 | 15 |
| `verify_channel_with_evidence` | `services/identity/channels.py` | 20 | 19 | 19 |

Medición local: paquete `cognitive-complexity` 1.3.0 (AST, algoritmo tipo Sonar) y Radon 6.0.1. La herramienta local reproduce los valores de SonarCloud en 2 de 3 casos y difiere en 1 punto en el tercero (19 vs 20), diferencia atribuible al algoritmo exacto de SonarCloud. Ningún hallazgo resultó obsoleto ni desplazado a otra función.

## 3. Análisis y llamadores

- `_migrate_self_fks(sqlite_conn, pg_conn, table_names)`: único llamador productivo `database/migrator.py:636` (antes de esta fase) y 8 llamadas en `tests/test_migrator_coverage.py`. Mezclaba recorrido de tablas, comprobación de columnas, lectura SQLite y construcción del UPDATE, con rama especial `customers` (merged/status).
- `verify_link(conn, business_id, customer_id, *, display_name=None, verified_at=None)`: llamadores `services/identity/resolution.py` (2) y suites de identidad SQLite/PG. Mezclaba: identidad habilitada, existencia/no-fusión, canal telefónico verificado, búsqueda de provisional, activación o creación (con rama PG/SQLite).
- `verify_channel_with_evidence(...)`: llamador `services/identity/resolution.py:230` y suites SQLite/PG. Mezclaba: carga y validación del canal (propietario, destino, revocado, ya verificado), construcción de filtros de evidencia, búsqueda, consumo atómico y persistencia de la verificación.

## 4. Diseño de la refactorización

Criterio aplicado: extraer solo fronteras con responsabilidad real (resolución de columnas, activación vs creación, validación vs búsqueda vs persistencia); ningún helper trivial de una línea sin nombre propio; orden de operaciones, mensajes de error, precedencia de excepciones y semántica transaccional preservados exactamente, incluidos los detalles finos (p. ej. en `verify_link`, `now` se sigue calculando después de buscar el provisional; en `verify_channel_with_evidence`, el consumo de la evidencia sigue ocurriendo antes de validar el método).

### 4.1. `database/migrator.py`

Nuevos helpers privados:

- `_self_fk_update(table_name, column, rows) -> (sql, params)`: construye el UPDATE autorreferencial, con la rama especial de `customers` (`merged_into_id` + `status='merged'`) separada de la genérica. Complejidad cognitiva local: 1.
- `_migrate_self_fk_column(sqlite_conn, pg_conn, table_name, column, sqlite_cols, pg_cols)`: comprobación de presencia de la columna (mismo `MigrationError`), lectura de filas no nulas y aplicación vía `_self_fk_update`. Complejidad: 3.

`_migrate_self_fks` conserva el recorrido por tablas/columnas en el mismo orden y delega por columna. El SQL ejecutado es byte a byte el mismo (las cadenas se movieron, no se alteraron). Sin cambios en migraciones SQL ni en esquemas.

### 4.2. `services/identity/business_customers.py`

Nuevos helpers privados:

- `_require_linkable_customer(conn, customer_id)`: existencia y no-fusión (mismos `IdentityError`). Cognitiva: 2.
- `_verified_phone_channel(conn, customer_id)`: primer canal telefónico verificado o `BusinessCustomerError`. Cognitiva: 1.
- `_find_provisional_link_id(conn, business_id, phone_e164, placeholder) -> int | None`. Cognitiva: 1.
- `_activate_provisional_link(...)`: UPDATE del provisional con control de `rowcount` (`LinkStateError`). Cognitiva: 1.
- `_require_no_existing_verified_link(...)`: rechaza vínculo verificado/bloqueado existente (`LinkAlreadyExistsError`). Cognitiva: 1.
- `_insert_verified_link(...)`: INSERT de vínculo nuevo con ramas PG (`RETURNING id`) y SQLite (`lastrowid`) y sus errores originales. Cognitiva: 4.

`verify_link` conserva firma, docstring, comprobación de identidad habilitada y el orden completo. Ninguna verificación se eliminó ni se fusionó: las 7 condiciones originales siguen existiendo, ahora cada una en su helper.

### 4.3. `services/identity/channels.py`

Nuevos helpers privados:

- `_fetch_channel(conn, channel_id, placeholder) -> dict | None`. Cognitiva: 1.
- `_validate_channel_matches_evidence(channel, *, evidence_customer_id, evidence_destination)`: propietario, destino y estado revocado, con los mensajes originales. Cognitiva: 3.
- `_evidence_query_filters(placeholder, *, ...) -> (filters, params)`: construcción completa de filtros (id numérico vs `evidence_ref`, propósito, negocio global o concreto). Cognitiva: 7.
- `_find_pending_evidence(conn, filters, params)`: búsqueda y `ChannelError` si no hay evidencia válida. Cognitiva: 1.
- `_consume_pending_evidence(conn, *, placeholder, evidence_id, now)`: consumo atómico con control de `rowcount`. Cognitiva: 2.
- `_mark_channel_verified(conn, *, placeholder, channel_id, channel_type, verification_method, verified_ts)`: derivación/validación del método y UPDATE del canal. Cognitiva: 3.

`verify_channel_with_evidence` conserva firma y flujo: canal inexistente → `False`; ya verificado → `True` sin tocar evidencia; evidencia inexistente/consumida → `ChannelError`; método inválido → `ChannelError` después del consumo, igual que antes.

## 5. Complejidad medida antes y después

| Función | SonarCloud (antes) | Local cognitiva (antes) | Local cognitiva (después) | Radon cc (antes → después) |
|---|---:|---:|---:|---:|
| `_migrate_self_fks` | 17 | 17 | **6** | 11 → 5 |
| `verify_link` | 19 | 19 | **4** | 15 → 5 |
| `verify_channel_with_evidence` | 20 | 19 | **3** | 19 → 4 |

Todas por debajo del umbral habitual de 15 con margen. El helper más complejo creado mide 7 (`_evidence_query_filters`). La confirmación oficial corresponde al próximo análisis de SonarCloud tras una publicación autorizada; no se afirma aprobación de SonarCloud sobre estos cambios locales.

## 6. Archivos modificados en esta fase

- `database/migrator.py` (refactor `_migrate_self_fks` + 2 helpers)
- `services/identity/business_customers.py` (refactor `verify_link` + 6 helpers)
- `services/identity/channels.py` (refactor `verify_channel_with_evidence` + 6 helpers)

Sin cambios en contratos públicos: firmas, parámetros, defaults, tipos de retorno, exportaciones y mensajes de error intactos. Sin cambios en `services/identity/consent.py` ni `services/identity/resolution.py` (la fase de incompatibilidad de parámetros se documenta en A-11.43).

## 7. Pruebas ejecutadas (resultados exactos)

| Ejecución | Resultado |
|---|---|
| `tests/test_identity_services.py tests/test_identity_coverage.py tests/test_customer_identity_schema.py tests/test_migrator_coverage.py -n 8` | **163 passed, 0 failed, 0 skipped** |
| `tests/test_identity_services.py tests/test_pg_pool_hardening.py -n 8` (tras A-11.43) | 84 passed, 0 failed |
| `tests_pg/test_identity_services_pg.py tests_pg/test_customer_identity_schema_pg.py -n 8` | 45 passed, 0 failed |
| Suite `tests/` completa (`--ignore=tests/visual -n 8`, con cobertura) | **2455 tests: 2445 passed, 10 skipped, 0 failed** (skips de plataforma Windows) |
| Suite `tests_pg/` completa `-n 8` | **211 passed, 0 failed, 0 skipped** |
| Ruff check / format (archivos tocados por A-11.42+A-11.43) | Limpio (tras `ruff format` en `migrator.py` y `channels.py`) |
| MyPy configuración del proyecto | Success, 43 archivos |

PostgreSQL se ejecutó contra la instancia local aislada verificada (`127.0.0.1:55432`, bases descartables `turnobot_test_*` creadas por la propia suite); no se tocó ninguna base externa ni de producción. Los tests del migrador usan conexiones falsas/SQLite en memoria: no se ejecutaron migraciones reales.

Cobertura de la suite general sobre los archivos refactorizados: `business_customers.py` 82.35%, `channels.py` 85.21%, `migrator.py` 36.14% (bajo preexistente: la ruta PG real del migrador se ejercita en CI Linux; en Windows local no corren esas ramas), `pg_pool.py` 88.40%. Total del proyecto: 79.55%.

## 8. Riesgos y limitaciones

- La equivalencia funcional se apoya en las suites existentes (163 focalizadas + 2445/211 generales en verde), no en pruebas nuevas de comportamiento: no se agregaron tests en A-11.42 porque las ramas ya estaban cubiertas; sí se agregaron en A-11.43 para la regex.
- Riesgo residual bajo y típico de extracción: orden de efectos secundarios. Mitigado preservando el orden instrucción a instrucción (documentado en §4) y con la suite completa en verde en SQLite y PostgreSQL.
- La medición cognitiva local puede diferir ±1 de SonarCloud (visto en `verify_channel_with_evidence`: 19 local vs 20 Sonar). Los valores posteriores (6/4/3) están suficientemente por debajo del umbral para que esa diferencia no afecte la conclusión.
- Confirmación pendiente: reanálisis de SonarCloud sobre un commit publicado (no autorizado en esta tarea).

## 9. Confirmaciones de alcance

- Migraciones 010/011/012 y 032/033/034: sin modificaciones ni ejecuciones.
- Contratos públicos de identidad: sin cambios de firma ni de comportamiento observable.
- SQL de migración/datos: sin cambios (solo movimiento de código Python en `database/migrator.py`).
- Producción/AWS/despliegue: sin acceso ni cambios.
- Guía de ayuda y archivos sin rastrear: intactos.
- Commit/push/merge: no ejecutados.

La matriz consolidada de los 41 hallazgos está en el informe A-11.43.
