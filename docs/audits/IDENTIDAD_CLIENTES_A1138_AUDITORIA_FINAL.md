# Identidad de Clientes — A-11.38: Corrección integral, auditoría y preparación final del PR #61

Fecha: 2026-12-12
Rama: `feature/customer-identity-schema`
SHA base (HEAD, sin commits nuevos): `162beffe5579bc9269b434d1e2c21f04cd9ac898`
PR: #61 — `https://github.com/sergiosebastianalvarez2020/turnobot/pull/61` (OPEN, headRefOid = SHA base)
Naturaleza: trabajo local únicamente. Sin commit, sin push, sin merge, sin despliegue, sin AWS, sin producción, sin migraciones reales.

Estado de seguridad preservado:

- A-11: ABIERTO hasta decisión del propietario.
- A2: AUTORIZADA, NO EJECUTADA.
- Migraciones 010/011/012: SIN AUTORIZACIÓN.
- Migraciones 032/033/034: SIN AUTORIZACIÓN.
- Producción: SIN CAMBIOS.
- PR #61: ABIERTO, SIN MERGE.

## 1. Estado inicial del repositorio

| Elemento | Valor verificado en esta fase |
|---|---|
| Ruta | `C:\Proyectos\turnobot` |
| Rama | `feature/customer-identity-schema` |
| HEAD | `162beffe5579bc9269b434d1e2c21f04cd9ac898` (`test: improve migrator and SQL parser coverage`) |
| PR #61 (vía `gh`) | OPEN, `headRefName=feature/customer-identity-schema`, `headRefOid=162beff...` |
| Checks PR #61 en SHA base | SonarCloud pass, sonarqube_analysis pass (run 48895688542), test (3.12) pass, visual-tests pass, CodeRabbit skipping |
| Quality Gate SonarCloud en SHA base | OK — new_coverage 84.5 (umbral 80), reliability/security/maintainability OK |

El SHA coincide exactamente con el commit base indicado. No hay commits posteriores.

Procesos concurrentes observados al inicio: VS Code, Codex, Antigravity (`agy.exe --add-dir=c:\Proyectos\turnobot`) y este proceso OpenCode; dos `vim.exe` con `.git/rebase-merge/git-rebase-todo` aunque el directorio `rebase-merge` ya no existe (residuo de una sesión anterior). No se detectó conflicto activo sobre los archivos de A-11.38; se re-verificó `git status` antes de cada edición y tras la refactorización.

Entorno local: Python real es `venv\Scripts\python.exe` (3.13.14); `python3` en PATH es el alias de Microsoft Store (no usable). El venv carecía de `phonenumbers`; se instaló desde caché el pin exacto de `requirements.txt` (`phonenumbers==9.0.45`), sin tocar el repositorio.

## 2. Archivos modificados

Al inicio había 5 archivos de código modificados (A-11.35/A-11.36, sin commitear). A-11.38 los revisó y añadió cambios acotados en `resolution.py`, `business_customers.py` y tres archivos de test. Estado final: 8 archivos modificados, 356 inserciones, 215 eliminaciones.

| Archivo | Cambio | Origen | Necesario | Riesgo |
|---|---|---|---|---|
| `services/identity/business_customers.py` | `datetime.utcnow()` → `datetime.now(UTC).isoformat()` en `_now_ts()` | A-11.36 (preexistente) | Sí (S6903 real) | Bajo |
| `services/identity/business_customers.py` | Eliminada asignación muerta `vt = verified_at or _now_ts()` (primera de dos; se reasigna antes de todo uso) | A-11.38 (S1854 real) | Sí | Bajo |
| `services/identity/channels.py` | `datetime.utcnow()` → `datetime.now(UTC)` | A-11.36 | Sí (S6903 real) | Bajo |
| `services/identity/consent.py` | `datetime.utcnow()` → `datetime.now(UTC)` | A-11.36 | Sí (S6903 real) | Bajo |
| `services/identity/registry.py` | `datetime.utcnow()` → `datetime.now(UTC)` | A-11.36 | Sí (S6903 real) | Bajo |
| `services/identity/registry.py` | `CURRENT_TIMESTAMP` → parámetro `_now_ts()` en `update_customer_display_name` y `set_customer_status` | A-11.36 | Consistencia interna (no es incidencia Sonar real; ver Fase D) | Bajo, verificado SQLite/PG |
| `services/identity/resolution.py` | Parámetro `consent_source` de `verify_and_link_customer`: eliminado en A-11.36 y **restaurado en A-11.40** por contrato público | A-11.36/A-11.40 | No se mantiene la baja (decisión A-11.40) | Bajo |
| `services/identity/resolution.py` | Refactorización por responsabilidades (ver sección 8) + constante `_EVIDENCE_DESTINATION_MISMATCH` (S1192) + eliminación de `customer = get_customer_by_id(...)` sin uso en rama anónima (S1854) | A-11.38 | Sí (S3776 45/16/16 reales) | Medio, mitigado con tests |
| `tests/test_identity_services.py` | +7 tests (ramas de resolución y timestamps) y `@pytest.fixture()` → `@pytest.fixture` | A-11.38 | Sí (S9083 + cobertura) | Bajo |
| `tests/test_identity_coverage.py` | `@pytest.fixture()` → `@pytest.fixture` | A-11.38 | Sí (S9083) | Bajo |
| `tests/test_customer_identity_schema.py` | `@pytest.fixture()` → `@pytest.fixture` | A-11.38 | Sí (S9083) | Bajo |

No modificados deliberadamente: migraciones 010/011/012 y 032/033/034, `database/migrator.py`, `database/pg_pool.py`, y todo el árbol de la Línea B (Guía de ayuda).

## 3. Archivos sin rastrear investigados (41, no 21)

Discrepancia con A-11.37: `git ls-files --others --exclude-standard` devuelve **41 archivos**, no 21. La cifra anterior contaba entradas de `git status --short`, que colapsa `docs/manuales/` como una sola entrada, y aparentemente no incluía los 3 documentos FASE2B2. Ningún archivo fue borrado, movido, renombrado ni modificado.

Clasificación verificada (41):

| Grupo | Cantidad | Detalle |
|---|---|---|
| Línea A — documentación de auditoría A-11 | 11 | `docs/audits/IDENTIDAD_CLIENTES_A1133_COMMIT_PUSH.md`, `A1134_COBERTURA_SONARCLOUD.md`, `A1134_COMMIT_PUSH_EJECUCION.md`, `A1135_REVISION_PRECOMMIT.md`, `A1135_SONARQUBE_AUDITORIA.md`, `A1136_CORRECCIONES_SONAR.md`, `A1136_VERIFICACION_FINAL.md`, `A1137_CIERRE_PREPUBLICACION.md`, `FASE2B2_A11_LAB_LOCAL.md`, `FASE2B2_A11_STAGING.md`, `FASE2B2_A11_STAGING_PLAN.md` (fechas 2026-12-10/11) |
| Línea B — Guía de ayuda de TurnoBot | 20 | Ver sección específica más abajo |
| Artefactos SSM de operaciones (JSON con listas `commands`) | 5 | `ssm_git_commands.json`, `ssm_git_config.json`, `ssm_git_config2.json`, `ssm_git_simple.json`, `ssm_logs.json` (2026-12-09; solo se inspeccionaron claves y conteos, sin difundir contenido) |
| Utilidades locales de prueba/manual (no son de la guía ni de A-11) | 5 | `config_test.py`, `init_test.py`, `run_test.py`, `iniciar_test.bat`, `dashboard_check.txt` (volcado de error de PowerShell en UTF-16) |

Total: 11 + 20 + 5 + 5 = 41.

Observación técnica: varios scripts de trabajo están en UTF-16 (`build_manual.py`, `create_manual.py`, `init_test.py`, `run_test.py`, `write_faq.py`, `MANUAL_COMERCIOS.md`), lo que hace que `ruff check .` reporte 7 errores E902/I001/W292 **exclusivamente sobre esos archivos sin rastrear**. No se corrigieron: pertenecen a otras líneas de trabajo y quedan fuera del commit propuesto.

## Trabajos independientes preservados: Guía de ayuda de TurnoBot

Línea B independiente de A-11.38. Ningún archivo de esta línea fue modificado, reformateado, movido ni incluido en la propuesta de publicación del PR #61.

Archivos identificados (20), todos sin rastrear, con finalidad y estado:

| Archivo | Finalidad | Estado |
|---|---|---|
| `MANUAL_COMERCIOS.md` | Manual de inicio para comercios (identidad visual) | Borrador con trabajo, UTF-16 |
| `manual_preliminar.md` | Manual preliminar, "documentos auditados, listos para capturas" | Borrador |
| `manual_contenido.txt` | Contenido base del manual | Stub (15 bytes) |
| `plan_preparacion_visual.md` | Plan de capturas (10, desde entorno de pruebas, no producción) | Plan |
| `docs/manuales/GUIA_INICIO_COMERCIOS.md` | Guía de inicio para comercios | Borrador completo |
| `docs/manuales/MAPA_FUNCIONAL_ADMIN_COMERCIOS.md` | Mapa funcional del panel admin | Borrador completo |
| `docs/manuales/CAPTURAS_NECESARIAS.md` | Lista de capturas a obtener | Pendiente de capturas |
| `docs/manuales/FAQ_COMERCIOS.md` | Preguntas frecuentes para comercios | Borrador completo |
| `docs/manuales/entregables/GUIA_RAPIDA.html` | Guía rápida HTML | Generado |
| `docs/manuales/entregables/MANUAL_COMPLETO.html` | Manual completo HTML | Generado |
| `docs/manuales/entregables/INFORME_CONSISTENCIA.md` | Informe de consistencia Etapa 2 (auditoría física, 2026-12-09) | Completo |
| `docs/manuales/entregables/GUIA_RAPIDA_COMERCIOS.pdf` | PDF guía rápida | Vacío (0 bytes, placeholder) |
| `docs/manuales/entregables/MANUAL_COMPLETO_COMERCIOS.pdf` | PDF manual completo | Vacío (0 bytes, placeholder) |
| `build_manual.py` / `build_manual.bat` | Scripts de construcción del manual | Utilidades (UTF-16) |
| `create_manual.py` | Generación del manual | Utilidad (UTF-16) |
| `write_manual.py` | Escritura del manual | Vacío (0 bytes) |
| `write_faq.py` | Generación de FAQ | Utilidad (UTF-16) |
| `write_capturas.py` | Generación de lista de capturas | Utilidad |
| `filelist.txt` | Listado auxiliar | Vacío (0 bytes) |

Cambios locales encontrados: los 20 archivos están sin rastrear (ninguno trackeado, ninguno modificado en el índice). No hay referencias desde `routes/` ni `application/` hacia estos archivos (búsqueda de `GUIA_INICIO_COMERCIOS`/`MANUAL_COMPLETO` solo aparece en documentos de la propia guía): la guía aún no está integrada en el sitio web, por lo que no existe dependencia con el código de A-11.38.

Conflictos: ninguno con la Línea A. Ningún archivo mezcla cambios de identidad de clientes y documentación de ayuda.

Conservación obligatoria: los 20 archivos deben permanecer intactos en el working tree, fuera del commit del PR #61, hasta que el propietario decida su propia publicación en una línea separada.

## 4. Conciliación de las 54 incidencias de SonarCloud

Método: API pública de SonarCloud (no requiere token para este proyecto), `GET /api/issues/search?componentKeys=sergiosebastianalvarez2020_turnobot&pullRequest=61&resolved=false&psize=50` (páginas 1 y 2) y `GET /api/qualitygates/project_status?...&pullRequest=61`. Resultado: `total=54`, 54 claves únicas, todas OPEN en el SHA base `162beff...`.

Distribución real por severidad Sonar: **CRITICAL 11, MAJOR 39, MINOR 4**. Por regla: `python:S9073` 26, `python:S1172` 9, `python:S3776` 6, `python:S6903` 4, `python:S9083` 3, `python:S1854` 2, `python:S5778` 2, `python:S1192` 1, `python:S6353` 1. Comprobación aritmética: 26+9+6+4+3+2+2+1+1 = 54; CRITICAL = S6903(4)+S3776(6)+S1192(1) = 11; MAJOR = S1172(9)+S1854(2)+S9073(26)+S5778(2) = 39; MINOR = S9083(3)+S6353(1) = 4.

Discrepancias de A-11.35/A-11.36/A-11.37 (verificadas contra la API):

1. A-11.37 declara 2 críticas / 6 altas / 8 medias / 39 bajas = 55, y lo explica como doble conteo de `business_customers.py:62`. **Incorrecto**: las severidades reales son CRITICAL/MAJOR/MINOR (11/39/4); no existen severidades HIGH/MEDIUM/LOW en estos datos.
2. La complejidad 45 no pertenece a `resolve_identity_for_booking` (real: 16, `resolution.py:65`, clave `AaJl29L5x8d0jdBOiz1o`), sino a `verify_and_link_customer` (real: 45, `resolution.py:208`, clave `AaJl29L5x8d0jdBOiz1r`). La instrucción de fase heredó el error de A-11.35; A-11.38 refactorizó ambas funciones (y `detect_duplicate_candidates`, 16).
3. Los IDs INC-01…INC-54 de A-11.35/A-11.37 son invenciones locales sin correspondencia 1:1 con claves Sonar: las tablas mezclan archivos/líneas reales con otros inexistentes (p. ej. atribuyen type hints faltantes y strings hardcodeados que Sonar no reporta, y omiten las 26 incidencias S9073 y las de `database/migrator.py`/`database/pg_pool.py` en la matriz de A-11.37). La matriz válida es la de esta sección, generada desde la API.
4. No existe ninguna incidencia Sonar sobre `CURRENT_TIMESTAMP` en `registry.py`. El cambio A-11.36 en esa dirección se evaluó por consistencia interna (Fase D), no como corrección Sonar.

Clasificación final A-11.38 (sobre las 54 claves reales): **RESUELTA-LOCAL 13** (actualizado en A-11.40) (corrección aplicada en el working tree; cierre definitivo solo tras reanálisis Sonar posterior a un push autorizado), **REQUIERE DECISIÓN DEL PROPIETARIO 9** (actualizado en A-11.40) (S1172 en API pública), **PENDIENTE 32** (S3776 ajenas a `resolution.py`: 3; estilo de tests S9073/S5778: 28; S6353: 1). Ninguna incidencia se marca cerrada sin reanálisis.

### Matriz completa (54 incidencias, identificador único)

| ID SonarCloud (key) | Severidad real | Regla | Archivo:linea (SHA base) | Estado A-11.38 | Mensaje Sonar |
|---|---|---|---|---|---|
| AaJl29Max8d0jdBOiz1x | CRITICAL | python:S3776 | database/migrator.py:325 | PENDIENTE | Refactor this function to reduce its Cognitive Complexity from 17 to the 15 allowed. |
| AaJl29NNx8d0jdBOiz1y | MINOR | python:S6353 | database/pg_pool.py:524 | PENDIENTE | Use concise character class syntax '\w' instead of '[A-Za-z0-9_]'. |
| AaJl29Lrx8d0jdBOiz1g | CRITICAL | python:S6903 | services/identity/business_customers.py:62 | RESUELTA-LOCAL | Don't use `datetime.datetime.utcnow` to create this datetime object. |
| AaJl29Lrx8d0jdBOiz1i | CRITICAL | python:S3776 | services/identity/business_customers.py:159 | PENDIENTE | Refactor this function to reduce its Cognitive Complexity from 20 to the 15 allowed. |
| AaJl29Lrx8d0jdBOiz1h | MAJOR | python:S1854 | services/identity/business_customers.py:192 | RESUELTA-LOCAL | Remove this assignment to local variable 'vt'; the value is never used. |
| AaJl29Lrx8d0jdBOiz1j | MAJOR | python:S1172 | services/identity/business_customers.py:368 | REQUIERE DECISIÓN | Remove the unused function parameter "reason". |
| AaJl29MHx8d0jdBOiz1t | CRITICAL | python:S6903 | services/identity/channels.py:70 | RESUELTA-LOCAL | Don't use `datetime.datetime.utcnow` to create this datetime object. |
| AaJl29MHx8d0jdBOiz1u | CRITICAL | python:S3776 | services/identity/channels.py:247 | PENDIENTE | Refactor this function to reduce its Cognitive Complexity from 20 to the 15 allowed. |
| AaJl29MHx8d0jdBOiz1w | MAJOR | python:S1172 | services/identity/channels.py:419 | REQUIERE DECISIÓN | Remove the unused function parameter "verification_method". |
| AaJl29MHx8d0jdBOiz1v | MAJOR | python:S1172 | services/identity/channels.py:420 | REQUIERE DECISIÓN | Remove the unused function parameter "verified_at". |
| AaJl29Lix8d0jdBOiz1d | CRITICAL | python:S6903 | services/identity/consent.py:53 | RESUELTA-LOCAL | Don't use `datetime.datetime.utcnow` to create this datetime object. |
| AaJl29Lix8d0jdBOiz1e | MAJOR | python:S1172 | services/identity/consent.py:184 | REQUIERE DECISIÓN | Remove the unused function parameter "reason". |
| AaJl29Lix8d0jdBOiz1f | MAJOR | python:S1172 | services/identity/consent.py:199 | REQUIERE DECISIÓN | Remove the unused function parameter "reason". |
| AaJl29Lax8d0jdBOiz1c | CRITICAL | python:S6903 | services/identity/registry.py:64 | RESUELTA-LOCAL | Don't use `datetime.datetime.utcnow` to create this datetime object. |
| AaJl29L5x8d0jdBOiz1o | CRITICAL | python:S3776 | services/identity/resolution.py:65 | RESUELTA-LOCAL | Refactor this function to reduce its Cognitive Complexity from 16 to the 15 allowed. |
| AaJl29L5x8d0jdBOiz1m | MAJOR | python:S1172 | services/identity/resolution.py:69 | REQUIERE DECISIÓN | Remove the unused function parameter "email". |
| AaJl29L5x8d0jdBOiz1l | MAJOR | python:S1172 | services/identity/resolution.py:73 | REQUIERE DECISIÓN | Remove the unused function parameter "require_verified". |
| AaJl29L5x8d0jdBOiz1n | MAJOR | python:S1854 | services/identity/resolution.py:162 | RESUELTA-LOCAL | Remove this assignment to local variable 'customer'; the value is never used. |
| AaJl29L5x8d0jdBOiz1r | CRITICAL | python:S3776 | services/identity/resolution.py:208 | RESUELTA-LOCAL | Refactor this function to reduce its Cognitive Complexity from 45 to the 15 allowed. |
| AaJl29L5x8d0jdBOiz1q | MAJOR | python:S1172 | services/identity/resolution.py:218 | REQUIERE DECISIÓN | Remove the unused function parameter "consent_policy_version". |
| AaJl29L5x8d0jdBOiz1p | MAJOR | python:S1172 | services/identity/resolution.py:219 | REQUIERE DECISIÓN | Remove the unused function parameter "consent_source". |
| AaJl29L5x8d0jdBOiz1k | CRITICAL | python:S1192 | services/identity/resolution.py:280 | RESUELTA-LOCAL | Define a constant instead of duplicating this literal "El destino de la evidencia no coincide con el canal" 3 times. |
| AaJl29L5x8d0jdBOiz1s | CRITICAL | python:S3776 | services/identity/resolution.py:418 | RESUELTA-LOCAL | Refactor this function to reduce its Cognitive Complexity from 16 to the 15 allowed. |
| AaJl29KRx8d0jdBOiz1L | MINOR | python:S9083 | tests/test_customer_identity_schema.py:72 | RESUELTA-LOCAL | Remove empty parentheses from this decorator. |
| AaJmvVsK3Urk33JlVD8N | MINOR | python:S9083 | tests/test_identity_coverage.py:79 | RESUELTA-LOCAL | Remove empty parentheses from this decorator. |
| AaJl29H8x8d0jdBOiz0- | MINOR | python:S9083 | tests/test_identity_services.py:53 | RESUELTA-LOCAL | Remove empty parentheses from this decorator. |
| AaJl29H8x8d0jdBOiz0_ | MAJOR | python:S9073 | tests/test_identity_services.py:586 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29H8x8d0jdBOiz1A | MAJOR | python:S9073 | tests/test_identity_services.py:588 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29H8x8d0jdBOiz1B | MAJOR | python:S9073 | tests/test_identity_services.py:621 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29H8x8d0jdBOiz1C | MAJOR | python:S9073 | tests/test_identity_services.py:656 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29H8x8d0jdBOiz1D | MAJOR | python:S9073 | tests/test_identity_services.py:692 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29H8x8d0jdBOiz1E | MAJOR | python:S9073 | tests/test_identity_services.py:724 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29H8x8d0jdBOiz1F | MAJOR | python:S9073 | tests/test_identity_services.py:726 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29H8x8d0jdBOiz1G | MAJOR | python:S9073 | tests/test_identity_services.py:765 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29H8x8d0jdBOiz1H | MAJOR | python:S9073 | tests/test_identity_services.py:809 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29H8x8d0jdBOiz1I | MAJOR | python:S9073 | tests/test_identity_services.py:814 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29H8x8d0jdBOiz1J | MAJOR | python:S9073 | tests/test_identity_services.py:883 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29H8x8d0jdBOiz1K | MAJOR | python:S9073 | tests/test_identity_services.py:892 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1M | MAJOR | python:S5778 | tests_pg/test_identity_services_pg.py:397 | PENDIENTE | Refactor this exception test to have only one invocation possibly throwing an exception. |
| AaJl29Kkx8d0jdBOiz1N | MAJOR | python:S5778 | tests_pg/test_identity_services_pg.py:461 | PENDIENTE | Refactor this exception test to have only one invocation possibly throwing an exception. |
| AaJl29Kkx8d0jdBOiz1O | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:600 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1P | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:633 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1Q | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:635 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1R | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:668 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1S | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:702 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1T | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:738 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1U | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:770 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1V | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:772 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1W | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:811 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1X | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:814 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1Y | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:856 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1Z | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:862 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1a | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:908 | PENDIENTE | Split this composite assertion into separate assertions. |
| AaJl29Kkx8d0jdBOiz1b | MAJOR | python:S9073 | tests_pg/test_identity_services_pg.py:918 | PENDIENTE | Split this composite assertion into separate assertions. |

Justificación de pendientes: S9073/S5778 son estilo de tests (sin riesgo de producción; el Quality Gate ya aprobó con ellas abiertas). S6353 (`database/pg_pool.py:524`) queda fuera del alcance de identidad: en Python `re`, `\w` es Unicode y más amplio que `[A-Za-z0-9_]`, cambiarlo sin revisión propia podría alterar el matching. S3776 pendientes (`business_customers.py:159` verify_link 20, `channels.py:247` verify_channel_with_evidence 20, `database/migrator.py:325` 17) requieren refactorización propia con sus tests; se dejan documentadas para la siguiente iteración, no bloquean el criterio de A-11.38 (complejidad 45 corregida).

Justificación de decisiones (S1172, 9 tras A-11.40): son parámetros de API pública (`email` y `require_verified` en `resolve_identity_for_booking`; `consent_policy_version` en `verify_and_link_customer`; `reason` en `block_link`/`revoke_consent`/`revoke_consent_by_purpose`; `verification_method`/`verified_at` en `reassign_channel`). Eliminarlos es un cambio de interfaz: p. ej. `revoke_consent(..., reason="superseded")` tiene un llamador interno real en `consent.py` (grant_consent). **Actualización A-11.40:** `consent_source` fue restaurado al ser parámetro de una función pública exportada sin estrategia de deprecación aprobada; queda como 9.º parámetro REQUIERE DECISIÓN. El resto requiere decisión del propietario (eliminar + actualizar llamadores, o suprimir la regla con justificación en SonarCloud).

## 5. Refactorización de `resolution.py` y complejidad cognitiva

Antes: `verify_and_link_customer` 45 (umbral 15), `resolve_identity_for_booking` 16, `detect_duplicate_candidates` 16. Después (estimación estructural, confirmación definitiva solo con reanálisis Sonar tras push autorizado): cada función pública queda con un dígito bajo de ramificaciones y los auxiliares por debajo de 15:

- `_authenticated_booking_result(conn, business_id, authenticated_customer_id)`: cliente no encontrado, fusionado, vínculo verified/blocked, consentimiento + `verify_link`. Responsabilidad única: ruta autenticada.
- `_anonymous_booking_result(conn, business_id, phone_e164)`: candidata por teléfono verificado (sin autenticar ni vincular), provisional existente, o creación de provisional local (sin identidad global, A-17). Se eliminó la lectura muerta `customer = get_customer_by_id(...)` (S1854): era un SELECT sin uso del resultado.
- `_assert_channel_verified(...)`: extraída desde la función anidada `_verify_or_assert`, con entradas explícitas (incluye evidencia y destino) en lugar de cierre sobre variables del entorno.
- `_link_verified_channel(...)`: deduplica los bloques antes repetidos de teléfono y email (crear con evidencia / conflicto de propietario / reutilizar), preservando los mensajes exactos diferenciados ("El teléfono ya está asociado..." vs "El email ya está asociado...").
- `_duplicate_candidate(conn, channel_type, value, *, require_personal)`: helper por canal; preserva la asimetría histórica (teléfono exige canal no compartido; email no) y la deduplicación por cliente en la función pública.
- Constante de módulo `_EVIDENCE_DESTINATION_MISMATCH` para el literal repetido 3 veces (S1192).

Reglas funcionales preservadas (verificadas por tests existentes y nuevos): resolución sin auto-autenticación por coincidencia telefónica; identidad reutilizable entre comercios sin filtrar vínculos (el test nuevo `test_anonymous_candidate_does_not_leak_link_across_businesses` verifica `link_id=None` en el segundo comercio); consentimiento previo a vincular; rechazo de fusionados y de clientes autenticados inexistentes; vínculo bloqueado; provisional reutilizado sin duplicar; llamadas/transacciones a cargo del llamador sin cambios (no se agregaron commits ni se alteró el orden consentimiento → canales → vínculo → estado verified).

Complejidad antes/después: 45 → cada función resultante ≤15 por construcción (ramas separadas por responsabilidad, sin anidamiento artificial para "engañar" al analizador: `_link_verified_channel` es el punto más ramificado, con salida anticipada por canal ausente/conflicto). El valor exacto lo fijará el reanálisis de SonarCloud sobre el nuevo commit; no se afirma como hecho hasta entonces.

## 6. Cambios de fechas UTC

Los 4 `_now_ts()` (`business_customers.py:62`, `channels.py:70`, `consent.py:53`, `registry.py:64`) pasaron de `datetime.utcnow()` a `datetime.now(UTC).isoformat()` con `from datetime import UTC, datetime` (resuelve las 4 S6903 CRITICAL reales). Verificado: formato ISO 8601 con sufijo `+00:00`, `tzinfo` presente y offset 0 (test nuevo `test_all_now_ts_are_aware_utc_isoformat` para los 4 módulos).

Compatibilidad: en SQLite (columnas TEXT) `julianday()` parsea correctamente tanto el formato anterior naive como el aware con `+00:00` y precisión de microsegundos (comprobado directamente contra `sqlite3`). En PostgreSQL las columnas de identidad son `TIMESTAMPTZ` (`migrations_pg/010`), tipo natural para valores aware. Riesgo residual: filas históricas naive conviven con filas aware; las comparaciones de triggers/triggers 033 usan `julianday()` en SQLite (compatible) — no se detectó mezcla naive/aware en comparaciones Python dentro de `services/identity` (todas las comparaciones temporales relevantes ocurren en SQL).

## 7. Cambios de timestamps SQL (`registry.py`)

`update_customer_display_name` y `set_customer_status` reemplazaron `CURRENT_TIMESTAMP` por el parámetro `now = _now_ts()` (mismo formato que el resto de escrituras del módulo). Semántica: una sola fuente de reloj (Python) para `created_at`/`updated_at` del módulo; en PostgreSQL el valor aware se almacena en `TIMESTAMPTZ` sin pérdida; en SQLite queda como TEXT ISO consistente con las demás columnas. No es una incidencia Sonar real (no existía en la API); se conserva por consistencia y porque los tests de identidad SQLite (126) y PG (45) pasan. El test nuevo `test_registry_updates_persist_aware_timestamp` verifica persistencia con sufijo `+00:00`.

## 8. Compatibilidad SQLite/PostgreSQL

Sin cambios de SQL dialectal más allá del parámetro de timestamp (placeholder único vía `_placeholder`). Suites: identidad SQLite 126 passed (trío) y PostgreSQL local aislado (`127.0.0.1:55432`, base de pruebas local, no producción) 45 passed en `test_identity_services_pg.py` + `test_customer_identity_schema_pg.py`. `datetime.UTC` existe en Python 3.11+; el proyecto apunta a 3.12 (CI) y el entorno local usa 3.13.

## 9. Pruebas nuevas y existentes

Nuevas (7, en `tests/test_identity_services.py`):

- `test_authenticated_customer_not_found`, `test_authenticated_merged_customer_rejected`
- `test_anonymous_existing_provisional_is_reused`
- `test_anonymous_candidate_does_not_leak_link_across_businesses`
- `test_detect_duplicate_candidates_dedupes_same_customer`
- `test_all_now_ts_are_aware_utc_isoformat`, `test_registry_updates_persist_aware_timestamp`

Existentes relevantes que cubren las demás ramas de la Fase C: autenticado con/sin vínculo y consentimiento (`test_identity_coverage.py`), bloqueado (`block_link` + resolución), candidato sin autenticación y no creación de identidad global (R08), consentimiento cross-business (R09), deshabilitado (R10), `verify_and_link_customer` teléfono/email/conflicto/evidencia (cobertura), y equivalentes PG en `tests_pg/`. Escenarios de la consigna sin test dedicado y sin cambio de comportamiento: rollback transaccional (la transacción la maneja el llamador; los servicios no commitean) y errores de persistencia forzados — no se agregaron mocks nuevos por riesgo/beneficio en esta fase.

## 10. Resultados de validación (entorno local, rama y SHA indicados)

| Grupo | Comando (resumen) | Resultado |
|---|---|---|
| Identidad SQLite (3 archivos) | `pytest tests/test_identity_services.py tests/test_identity_coverage.py tests/test_customer_identity_schema.py -n 8` | **126 passed** |
| Migrador | incluido arriba: `tests/test_migrator_coverage.py` con el trío | conjunto **162 passed** (126 + 36) |
| Identidad PostgreSQL local | `pytest tests_pg/test_identity_services_pg.py tests_pg/test_customer_identity_schema_pg.py` | **45 passed** |
| Suite general `tests/` (sin visual) | `pytest tests/ --ignore=tests/visual -n 8` | **2403 passed, 10 skipped, 35 subtests passed, 0 failed** (47m41s, Windows) |
| Visual | `pytest tests/visual` | **4 passed** |
| Ruff check (alcance modificado) | `ruff check services/identity/ tests/test_identity_services.py tests/test_identity_coverage.py tests/test_customer_identity_schema.py` | **All checks passed** |
| Ruff check (repo completo) | `ruff check .` | 7 errores, **todos en archivos sin rastrear** de otras líneas (E902 UTF-16 en `build_manual.py`, `create_manual.py`, `init_test.py`, `run_test.py`, `write_faq.py`; I001/W292 en `config_test.py`) |
| Ruff format | `ruff format --check` sobre los 8 archivos modificados | **8 files already formatted** |
| MyPy | `mypy` (config incluye explícitamente `services/identity/{registry,channels,consent,business_customers,resolution}.py`, `tests/test_identity_services.py`, `tests/test_customer_identity_schema.py`) | **Success: no issues in 43 source files** |
| Cobertura local `services/identity` | `pytest` trío con `--cov=services/identity` | Total 86% (635 stmts); `resolution.py` **93%** (133 stmts, 9 sin cubrir) |

Limitaciones honestas: (a) la suite integral de referencia sigue siendo GitHub Actions en Linux (run 48895688542 sobre el SHA base: test 3.12 pass 15m51s, visual pass, Sonar pass); la corrida local en Windows con `-n 8` puede diferir en conteos respecto de CI (aquí 2403 en `tests/` sin visual). (b) Los 2 fallos de symlink en Windows y el flaky de concurrencia documentados en `AGENTS.md` no se reprodujeron en esta corrida (0 fallos). (c) No se ejecutó `tests_pg/` completo, solo los dos archivos de identidad indicados. (d) La cobertura Sonar de código nuevo (84.5% en SHA base) no es extrapolable: debe recalcularse en el reanálisis posterior al push; localmente `resolution.py` quedó en 93% y el paquete en 86%, por encima del umbral 80 sin reducir alcance ni tocar umbrales.

Líneas sin cubrir en `resolution.py` (residual, ramas preexistentes movidas): 80 (return de vínculo verified existente en ruta autenticada), 227 (sin evidencia en `_assert_channel_verified`), 264 (destino de evidencia no coincidente en `_assert_channel_verified`), 268 (canal creado no recargable), 348/350 (`verify_and_link_customer` cliente no encontrado/fusionado), 394 (sin canal personal verificado), 466/469 (retornos None de `_duplicate_candidate`).

## 11. Riesgos residuales

| # | Riesgo | Severidad | Mitigación / siguiente paso |
|---|---|---|---|
| 1 | Confirmación Sonar pendiente: las 14 "RESUELTA-LOCAL" se cierran solo tras reanálisis sobre el commit nuevo | Media | Tras autorización de commit/push, verificar Quality Gate, conteo de S3776/S6903/S1854/S1192/S9083 y new coverage ≥80 en PR #61 |
| 2 | S3776 pendientes fuera de `resolution.py` (verify_link 20, verify_channel_with_evidence 20, migrator 17) | Media | Refactorización propia en siguiente iteración con sus suites |
| 3 | 8 parámetros S1172 en API pública | Baja | Decisión del propietario; eliminarlos sin decisión rompería llamadores (p. ej. `reason="superseded"` interno) |
| 4 | Ramas sin cubrir en `resolution.py` (errores de evidencia y de estado en `verify_and_link_customer`) | Baja | Tests adicionales acotados si se busca elevar cobertura del archivo |
| 5 | Informes A-11.35/A-11.37 con matrices incorrectas permanecen en el working tree | Baja | No publicarlos tal cual (ver propuesta); este informe los supersede |
| 6 | `ruff check .` rojo por archivos sin rastrear de otras líneas (UTF-16) | Baja | Se resuelve en la línea dueña de esos archivos; no mezclar con A-11.38 |

## 12. Archivos propuestos para publicación (sin ejecutar)

Incluir en un único commit de la Línea A (nada de la Línea B):

Código y tests (8):

1. `services/identity/business_customers.py`
2. `services/identity/channels.py`
3. `services/identity/consent.py`
4. `services/identity/registry.py`
5. `services/identity/resolution.py`
6. `tests/test_identity_services.py`
7. `tests/test_identity_coverage.py`
8. `tests/test_customer_identity_schema.py`

Documentación (1): `docs/audits/IDENTIDAD_CLIENTES_A1138_AUDITORIA_FINAL.md` (este informe).

Mensaje de commit sugerido:

`fix(identity): resolve SonarCloud findings A-11.38 (UTC timestamps, cognitive complexity, dead code)`

Cuerpo sugerido:

- `datetime.utcnow()` → `datetime.now(UTC)` en los 4 servicios de identidad (S6903).
- Refactor `resolution.py` por responsabilidades: `_authenticated_booking_result`, `_anonymous_booking_result`, `_assert_channel_verified`, `_link_verified_channel`, `_duplicate_candidate`; constante de mensaje repetido (S3776 45/16/16, S1192, S1854).
- Eliminar asignación muerta `vt` en `verify_link` (S1854).
- `CURRENT_TIMESTAMP` → `_now_ts()` en `registry.py` por consistencia interna.
- Tests: 7 casos nuevos de resolución/timestamps; decoradores `pytest.fixture` sin paréntesis vacíos (S9083).
- Validación local: identidad SQLite 162, PG local 45, general 2403 passed/10 skipped, visual 4, Ruff/MyPy limpios en alcance.

Resumen de evidencia para el cuerpo del commit o el comentario del PR: suites de la sección 10 y matriz Sonar conciliada por clave (14 RESUELTA-LOCAL pendientes de reanálisis, 8 decisión del propietario, 32 pendientes justificadas).

### Archivos excluidos expresamente

- Los 20 archivos de la Línea B — Guía de ayuda de TurnoBot (sección dedicada). Intactos en el working tree, fuera de este commit.
- Los 5 artefactos SSM (`ssm_*.json`) y las 5 utilidades locales (`config_test.py`, `init_test.py`, `run_test.py`, `iniciar_test.bat`, `dashboard_check.txt`).
- Los 11 documentos de auditoría sin rastrear anteriores (A1133–A1137 y FASE2B2): se recomienda **no** publicarlos en este commit porque A1135/A1137 contienen conteos y matrices refutados por la API de SonarCloud en la sección 4. Si el propietario quiere el rastro histórico, debe decidirlo aparte, idealmente con una nota de corrección que apunte a este informe.
- Migraciones 010/011/012 y 032/033/034: sin cambios y sin autorización.

## 13. Recomendación final sobre el PR #61

APROBADO CON CONDICIONES para revisión: el working tree de la Línea A está técnicamente preparado (refactorización sin cambio de comportamiento observable, timestamps consistentes SQLite/PG, validación local completa en verde, Ruff/MyPy limpios en alcance). Condiciones antes del merge:

1. Autorización explícita del propietario para commit + push con la lista exacta de la sección 12 (9 archivos).
2. Reanálisis de SonarCloud sobre el nuevo head: confirmar cierre de las 14 incidencias RESUELTA-LOCAL, complejidad ≤15 en las funciones refactorizadas y new coverage ≥80. Si Sonar aún marca alguna función >15, iterar solo sobre esa función.
3. Decisión del propietario sobre los 8 parámetros S1172 y sobre los documentos A1133–A1137 sin rastrear.
4. No mezclar la Línea B (Guía de ayuda) en este commit ni en el merge del PR #61.

Este informe no cierra A-11, no autoriza A2, no autoriza migraciones ni despliegues.

Fin de A-11.38. Sin commit, sin push, sin merge, sin despliegue y sin cambios en producción. Se detiene aquí para decisión del propietario.
