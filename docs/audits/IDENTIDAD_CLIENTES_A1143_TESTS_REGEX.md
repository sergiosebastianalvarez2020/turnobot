# Identidad de Clientes — A-11.43: Limpieza de pruebas, regex ASCII (S6353) y tratamiento S1172

Fecha: 2026-12-12
Rama: `feature/customer-identity-schema`
SHA inicial: `72598d3461c37e15d8cf88e65aa1e96288ad23a2`. Cambios de esta tarea solo locales, sin commit. Estado final: durante la validación apareció un commit externo ajeno, `8a35c2536946b58b6550eb2a82ce78099c709e25` (`ci: migrate GitHub Actions to Node.js 24 compatible versions`, solo `.github/workflows/tests.yml`, ya en el remoto y no ejecutado por esta tarea); es disjunto de los 7 archivos modificados aquí y no afecta los resultados de las suites locales.
PR: #61 (OPEN, sin merge)

Naturaleza: limpieza de aserciones de prueba y un cambio de regex con equivalencia demostrada. Sin commit/push/merge/despliegue/AWS/producción/migraciones/A2. Guía de ayuda intacta.

## 1. Hallazgos de pruebas tratados

Referencia SonarCloud invocada por la fase: 28 recomendaciones en pruebas (12 en `tests/test_identity_services.py`, 16 en `tests_pg/test_identity_services_pg.py`: 14 aserciones compuestas + 2 bloques `pytest.raises`). Cada ubicación fue reconciliada contra el código local antes de editar; todas seguían vigentes.

### 1.1. `tests/test_identity_services.py` — 12 aserciones compuestas separadas

Patrón uniforme: `assert A and B [and C]` → una aserción por comprobación, mismos operandos, mismo orden (la guarda `x is not None` queda primera, preservando la protección contra indexar None).

| Línea Sonar (original) | Test | Comprobaciones separadas |
|---:|---|---|
| 586 | r02 (evidencia de otro cliente) | `row[0] == "pending"`, `row[1] is None` |
| 588 | r02 | `ch is not None`, `ch["verified_at"] is None` |
| 621 | r03 | `row[0] == "pending"`, `row[1] is None` |
| 656 | r04 | `row[0] == "pending"`, `row[1] is None` |
| 692 | r05 | `row[0] == "consumed"`, `row[1] == "2020-01-01 00:05:00"` |
| 724 | r06 | `row[0] == "pending"`, `row[1] is None` |
| 726 | r06 | `ch is not None`, `ch["verified_at"] is None` |
| 765 | r07 | `row[0] == "pending"`, `row[1] is None` |
| 809 | r07b | `row[0] == "pending"`, `row[1] is None` |
| 814 | r07b | `link is not None`, `link[0] == existing_link`, `link[1] == "verified"` |
| 883 | r09 | `keep is not None`, `keep[0] == link_1` |
| 892 | r09 | `link_2 is not None`, `link_2[1] == "verified"`, `link_2[0] != link_1` |

No se eliminó ni debilitó ninguna comprobación; los datos de prueba no cambiaron.

### 1.2. `tests_pg/test_identity_services_pg.py` — 14 aserciones compuestas separadas

Mismo criterio, con la guarda `is not None` explícita propia de la fila PG:

| Línea Sonar (original) | Test PG | Comprobaciones separadas |
|---:|---|---|
| 600 | r01 | `cust is not None`, `cust["status"] == "unverified"` |
| 633 | r02 | `row is not None`, `row[0] == "pending"`, `row[1] is None` |
| 635 | r02 | `ch is not None`, `ch["verified_at"] is None` |
| 668 | r03 | `row is not None`, `row[0] == "pending"`, `row[1] is None` |
| 702 | r04 | `row is not None`, `row[0] == "pending"`, `row[1] is None` |
| 738 | r05 | `row is not None`, `row[0] == "consumed"` (la igualdad de `consumed_at` ya era aserción separada en la línea siguiente) |
| 770 | r06 | `row is not None`, `row[0] == "pending"`, `row[1] is None` |
| 772 | r06 | `ch is not None`, `ch["verified_at"] is None` |
| 811 | r07 | `row is not None`, `row[0] == "pending"`, `row[1] is None` |
| 814 | r07 | `cust is not None`, `cust["status"] == "unverified"` |
| 856 | r07b | `row is not None`, `row[0] == "pending"`, `row[1] is None` |
| 862 | r07b | `link is not None`, `int(link[0]) == existing_link` |
| 908 | r09 | `keep is not None`, `int(keep[0]) == link_1` |
| 918 | r09 | `link_2 is not None`, `link_2[1] == "verified"` |

La equivalencia SQLite↔PG de los tests r01–r10 se mantiene: mismas comprobaciones en ambos módulos.

### 1.3. Los dos `pytest.raises` de PG (líneas originales 397 y 461)

Diagnóstico: cada bloque contenía una única operación bajo prueba, pero la llamada anidada `_unique_phone()` dentro de sus argumentos se evaluaba dentro del bloque; si ese helper fallara con el tipo esperado, la prueba daría un falso positivo (y la intención quedaba menos clara).

Corrección aplicada, sin cambiar tipo de excepción ni datos:

- `test_create_provisional_link_disabled_pg`: `phone = _unique_phone()` se extrajo antes del `with pytest.raises(IdentityNotEnabledError):`; el bloque ahora contiene solo `create_provisional_link(conn, business_id, phone)`.
- `test_resolve_disabled_pg`: idéntica extracción; el bloque contiene solo `resolve_identity_for_booking(conn, business_id, phone, region="AR")`.

## 2. Expresión regular S6353 — `database/pg_pool.py`

Ubicación: `split_sql_statements`, línea 524 (antes del cambio):
`re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", tag)`

Cambio aplicado (única línea):
`re.fullmatch(r"[A-Za-z_]\w*", tag, flags=re.ASCII)`

### 2.1. Evidencia de equivalencia ASCII

Script de comparación ejecutado sobre 14 casos con la expresión anterior y la nueva: resultados idénticos en todos (`""`, `abc`, `A1_`, `_x9`, `9abc`, `a-b`, `a b`, `añadir`, `aé`, `_`, `Z`, `tab_1`, `a.b`, `a$b`). En particular, el flag `re.ASCII` preserva el rechazo de letras Unicode (`ñ`, `é`) que `\w` sin flag aceptaría. El patrón nuevo, como el anterior, no casa la cadena vacía; en la función, el tag vacío sigue aceptándose por la rama explícita preexistente `tag == ""` (delimitador `$$...$$`, comportamiento intacto).

### 2.2. Pruebas agregadas

Nueva clase `TestSplitSqlDollarTags` en `tests/test_pg_pool_hardening.py` (6 tests conductuales sobre `split_sql_statements`, sin PostgreSQL real):

| Caso | Esperado |
|---|---|
| Tag que empieza con letra (`$abc$`) | Delimitador válido: el `;` interno no separa (2 sentencias) |
| Tag con guion bajo y dígitos (`$_a1$`) | Delimitador válido (2 sentencias) |
| Tag vacío (`$$`) | Delimitador válido por rama explícita (2 sentencias) |
| Tag que empieza con dígito (`$1abc$`) | No es delimitador: el `;` interno sí separa (3 sentencias) |
| Tag con guion (`$a-b$`) | No es delimitador (3 sentencias) |
| Tag con letra Unicode (`$añadir$`) | No es delimitador bajo `re.ASCII` (3 sentencias); sin el flag sería delimitador |

Nota fuera de alcance (documentada, no corregida): `database/pg_pool.py:804` (zona de `replace_placeholders`) contiene una expresión análoga `\$[A-Za-z_][A-Za-z_0-9]*\$` no señalada en el inventario de 41; no se modificó por control de alcance (§8 del prompt de fase).

## 3. Tratamiento de los nueve S1172 (parámetros no utilizados)

Decisión obligatoria de la fase: preservar las firmas públicas. Análisis individual (exports verificados en `services/identity/__init__.py` por `__all__`/imports; uso interno buscado por AST — usos del nombre en el cuerpo = 0 en los nueve casos):

| # | Función (archivo:línea actual) | Parámetro | Evidencia | Decisión |
|---|---|---|---|---|
| 1 | `block_link` (`business_customers.py:433`) | `reason: str = ""` | Pública exportada (`"block_link"` en `__all__`) | Conservar — compatibilidad kwargs |
| 2 | `reassign_channel` (`channels.py:479`) | `verification_method` | Pública exportada (`"reassign_channel"`) | Conservar |
| 3 | `reassign_channel` (`channels.py:479`) | `verified_at` | Pública exportada | Conservar |
| 4 | `revoke_consent` (`consent.py:183`) | `reason` | Pública exportada (`"revoke_consent"`) | Conservar |
| 5 | `revoke_consent_by_purpose` (`consent.py:198`) | `reason` | Pública exportada | Conservar |
| 6 | `resolve_identity_for_booking` (`resolution.py:159`) | `email: str \| None = None` | Pública exportada; documentado en docstring como parámetro de la API | Conservar |
| 7 | `resolve_identity_for_booking` (`resolution.py:159`) | `require_verified: bool = True` | Pública exportada; documentado | Conservar |
| 8 | `verify_and_link_customer` (`resolution.py:295`) | `consent_policy_version: str = "v1"` | Pública exportada; documentado | Conservar |
| 9 | `verify_and_link_customer` (`resolution.py:295`) | `consent_source: str = "api"` | Pública exportada; restaurado en A-11.40 para compatibilidad de llamadas por nombre | Conservar |

En ninguno de los nueve casos se aplicaron las operaciones prohibidas (eliminar, renombrar con guion bajo, reordenar, cambiar defaults, asignaciones ficticias `_ = reason` ni usos artificiales). Los nueve quedan como hallazgos técnicamente justificados, pendientes de una eventual decisión de evolución de API con estrategia de deprecación (fuera de esta tarea).

Precisión de inventario: los parámetros homónimos `verification_method`/`verified_at` sí se usan en `add_channel` (2 usos) y `verify_channel` (3/1 usos), y `email` sí se usa en `verify_and_link_customer` (2 usos) y `detect_duplicate_candidates` (2 usos); el hallazgo S1172 corresponde únicamente a las funciones listadas.

## 4. Pruebas ejecutadas (resultados exactos)

| Ejecución | Resultado |
|---|---|
| `tests/test_identity_services.py tests/test_pg_pool_hardening.py -n 8` | **84 passed, 0 failed** (incluye los 6 tests nuevos de dollar-tags) |
| `tests_pg/test_identity_services_pg.py tests_pg/test_customer_identity_schema_pg.py -n 8` | **45 passed, 0 failed** |
| A-11.42 focalizada (identidad + migrador) | 163 passed |
| Suite `tests/` completa con cobertura (`-n 8`, sin visual) | **2455 tests: 2445 passed, 10 skipped, 0 failed** |
| Suite `tests_pg/` completa `-n 8` | **211 passed, 0 failed, 0 skipped** |
| Ruff check (7 archivos tocados) | All checks passed |
| Ruff format --check (7 archivos) | 7 files already formatted (tras formatear `migrator.py` y `channels.py` en A-11.42) |
| MyPy (configuración del proyecto, 43 archivos) | Success: no issues |
| MyPy explícito `database/migrator.py database/pg_pool.py` | Success: no issues (ambos fuera del alcance por defecto de la config) |
| MyPy explícito `tests/test_pg_pool_hardening.py` | 1 error preexistente en `:113` (`_FakePool` vs `ConnectionPool[...]`), ajeno a este cambio (el diff del archivo solo agrega desde la línea 651) y fuera del alcance MyPy de CI |

PostgreSQL: instancia local aislada verificada antes de ejecutar (`127.0.0.1:55432`, bases descartables `turnobot_test_*` de la propia suite). Sin acceso a producción ni AWS. Cobertura total de la suite general: 79.55% (`pg_pool.py` 88.40%, `channels.py` 85.21%, `business_customers.py` 82.35%, `migrator.py` 36.14% — bajo preexistente de rutas PG no ejercitables en Windows).

## 5. Matriz consolidada de los 41 hallazgos

| Grupo | Hallazgo | Archivo/función | Estado | Evidencia |
|---|---|---|---|---|
| S3776 | Complejidad 17 | `database/migrator.py` `_migrate_self_fks` | Resuelto (local) | Cognitiva local 17→6, Radon 11→5; 163 tests focalizados + suite completa |
| S3776 | Complejidad 19 | `services/identity/business_customers.py` `verify_link` | Resuelto (local) | Cognitiva local 19→4, Radon 15→5; suites identidad SQLite/PG |
| S3776 | Complejidad 20 | `services/identity/channels.py` `verify_channel_with_evidence` | Resuelto (local) | Cognitiva local 19→3, Radon 19→4; suites identidad SQLite/PG |
| S1172 | `reason` | `business_customers.block_link` | Conservado por compatibilidad | Exportada en `__all__` |
| S1172 | `verification_method` | `channels.reassign_channel` | Conservado por compatibilidad | Exportada en `__all__` |
| S1172 | `verified_at` | `channels.reassign_channel` | Conservado por compatibilidad | Exportada en `__all__` |
| S1172 | `reason` | `consent.revoke_consent` | Conservado por compatibilidad | Exportada en `__all__` |
| S1172 | `reason` | `consent.revoke_consent_by_purpose` | Conservado por compatibilidad | Exportada en `__all__` |
| S1172 | `email` | `resolution.resolve_identity_for_booking` | Conservado por compatibilidad | Exportada y documentada |
| S1172 | `require_verified` | `resolution.resolve_identity_for_booking` | Conservado por compatibilidad | Exportada y documentada |
| S1172 | `consent_policy_version` | `resolution.verify_and_link_customer` | Conservado por compatibilidad | Exportada y documentada |
| S1172 | `consent_source` | `resolution.verify_and_link_customer` | Conservado por compatibilidad | Restaurado en A-11.40 por compatibilidad kwargs |
| Tests | Aserciones compuestas 586, 588, 621, 656, 692, 724, 726, 765, 809, 814, 883, 892 | `tests/test_identity_services.py` | Resuelto (local) | Separadas 1 por condición; 84 tests del módulo en verde |
| Tests | Aserciones compuestas 600, 633, 635, 668, 702, 738, 770, 772, 811, 814, 856, 862, 908, 918 | `tests_pg/test_identity_services_pg.py` | Resuelto (local) | Separadas 1 por condición; 45 tests PG focalizados + 211 suite PG |
| Tests | `pytest.raises` con llamada anidada (397) | `tests_pg` `test_create_provisional_link_disabled_pg` | Resuelto (local) | `_unique_phone()` extraído del bloque |
| Tests | `pytest.raises` con llamada anidada (461) | `tests_pg` `test_resolve_disabled_pg` | Resuelto (local) | `_unique_phone()` extraído del bloque |
| S6353 | Regex sin `\w` | `database/pg_pool.py:524` `split_sql_statements` | Resuelto (local) | `[A-Za-z_]\w*` + `re.ASCII`; equivalencia en 14 casos; 6 tests nuevos |

Totales: **32 resueltos localmente** (3 S3776 + 26 aserciones + 2 raises + 1 S6353), **9 conservados por compatibilidad** (S1172), **0 obsoletos**, **0 pendientes**. Suma: 41. Los 32 «resueltos» son resoluciones locales verificadas por pruebas; la desaparición en SonarCloud solo se confirma tras publicar y reanalizar (no autorizado aquí).

## 6. Limitaciones

- PostgreSQL ejecutado solo contra la instancia local aislada verificada; la suite PG en CI Linux sigue siendo la confirmación definitiva.
- Visual tests no re-ejecutados (sin cambios en esa área; se excluyeron igual que en el comando CI de `tests/`).
- El error MyPy preexistente en `tests/test_pg_pool_hardening.py:113` queda documentado, no corregido (fuera de alcance y fuera de la config MyPy de CI).
- La regex análoga de `pg_pool.py:804` quedó intacta por control de alcance.

## 7. Confirmaciones de alcance

- Sin modificaciones en migraciones (010/011/012, 032/033/034), SQL, esquemas ni datos.
- Sin cambios de firma en ninguna API pública (los 9 S1172 se conservaron tal cual).
- Sin commit, push, merge, despliegue, AWS ni producción.
- Archivos fuera de alcance intactos (incluida la Guía de ayuda); artefactos de cobertura dirigidos a temporales, ninguno en el repo.
- El aislamiento de locks A-11.41 (`tests/test_backup_retention.py`) no fue tocado; las suites se corrieron con `-n 8` sin colisiones.
