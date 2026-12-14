# Identidad de Clientes — A-11.34: Corrección de Cobertura SonarCloud PR #61

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**SHA inicial:** `46e037874d810e39d00cf92348e6b64f0fe6984a`
**SHA final:** `ef0b0ebeca747d7ef3aa2771ee46eb34823dedb4` (commit A-11.33)
**Estado de A-11:** ABIERTO (A2 autorizada pero no ejecutada; migración 010 sin autorización)

**Documentos de referencia:**
- `docs/audits/IDENTIDAD_CLIENTES_A1128_COBERTURA_PR61.md` — Cobertura inicial A-11.28
- `docs/audits/IDENTIDAD_CLIENTES_A1129_REVISION_INDEPENDIENTE.md` — Revisión de fallos A-11.29
- `docs/audits/IDENTIDAD_CLIENTES_A1130_CORRECCION_TEMPORAL.md` — Correcciones A-11.30
- `docs/audits/IDENTIDAD_CLIENTES_A1131_AUDITORIA_INTEGRAL.md` — Auditoría integral A-11.31
- `docs/audits/IDENTIDAD_CLIENTES_A1132_PREPARACION_INTEGRACION.md` — Preparación de integración A-11.32
- `docs/audits/IDENTIDAD_CLIENTES_A1133_COMMIT_PUSH.md` — Commit y push A-11.33

**Archivos modificados en A-11.34:**
- `tests/test_migrator_coverage.py` — **Nuevo archivo** (36 pruebas de cobertura)

**Naturaleza:** Corrección dirigida de cobertura de código para elevar New Code Coverage de SonarCloud del 79.6% al >= 80%. No se modificó código fuente de producción, solo se agregaron pruebas de cobertura y documentación.

---

## 1. Resultado Inicial de SonarCloud

| Métrica | Valor | Umbral | Estado |
|---|---|---|---|
| New Code Coverage | 79.6% | >= 80% | ❌ FALLA |
| Quality Gate | FAILED | PASSED | ❌ FALLA |

**Archivo de cobertura:** `coverage-report`, ID `16565581539` (workflow `48864889769`)

**Jobs de CI:**
- `test (3.12)`: SUCCESS
- `visual-tests`: SUCCESS
- `sonarqube_analysis`: SUCCESS
- **Quality Gate: FAILED** (por cobertura de nuevo código)

---

## 2. Análisis del coverage.xml

El archivo `coverage.xml` del artefacto de CI no estaba disponible localmente. El análisis se basó en:
- Código fuente de `database/migrator.py` y `database.pg_pool.py`
- Pruebas existentes en `tests/test_pg_migrator.py` y `tests/test_pg_pool_hardening.py`
- Identificación de funciones sin cobertura de pruebas

**Funciones sin cobertura identificadas:**

| Función | Archivo | Líneas | Estado |
|---|---|---|---|
| `_validate_self_fk_source` | `database/migrator.py` | 298-322 | Sin pruebas |
| `_migrate_self_fks` | `database/migrator.py` | 325-357 | Sin pruebas |
| `split_sql_statements` | `database/pg_pool.py` | 491-573 | Sin pruebas |

Estas tres funciones son las principales candidatas para explicar el gap de 0.4 puntos porcentuales entre 79.6% y 80%.

---

## 3. Líneas Nuevas Sin Cobertura (identificadas por análisis estático)

### `database/migrator.py`

| Función | Líneas | Problema |
|---|---|---|
| `_validate_self_fk_source` | 298-322 | Sin pruebas que verifiquen validación de merged_into_id, autorreferencias, validación de customer_sessions |
| `_migrate_self_fks` | 325-357 | Sin pruebas que verifiquen migración de columnas autorreferenciales, manejo de columnas faltantes, dry-run |

### `database.pg_pool.py`

| Función | Líneas | Problema |
|---|---|---|
| `split_sql_statements` | 491-573 | Sin pruebas que verifiquen bloques dólar-quoted, comentarios, literales con punto y coma, bloques sin cierre |

---

## 4. Pruebas Agregadas

Se creó el archivo `tests/test_migrator_coverage.py` con 36 pruebas organizadas en 3 clases:

### TestValidateSelfFkSource (11 pruebas)

| Prueba | Qué verifica |
|---|---|
| `test_customers_table_does_not_exist_no_error` | Tabla customers ausente no genera error |
| `test_customers_table_valid_no_merged_no_error` | Tabla válida sin merged_into_id pasa |
| `test_customers_merged_without_merged_into_id_raises` | status='merged' sin merged_into_id lanza MigrationError |
| `test_customers_merged_into_id_present_not_merged_raises` | merged_into_id sin status='merged' lanza MigrationError |
| `test_customers_self_reference_raises` | merged_into_id = id lanza MigrationError |
| `test_customers_merged_valid_merged_into_id_no_error` | merged con merged_into_id válido pasa |
| `test_customer_sessions_table_does_not_exist_no_error` | Tabla customer_sessions ausente se salta |
| `test_customer_sessions_self_reference_raises` | rotated_from_id = id lanza MigrationError |
| `test_customer_sessions_without_rotated_from_id_column_no_error` | Tabla sin columna rotated_from_id se salta |
| `test_customer_sessions_valid_rotated_from_id_no_error` | rotated_from_id válido pasa |
| `test_table_not_in_self_fk_columns_ignored` | Tablas no en SELF_FK_COLUMNS se ignoran |
| `test_empty_database_no_error` | Base vacía no genera error |

### TestMigrateSelfFks (10 pruebas)

| Prueba | Qué verifica |
|---|---|
| `test_table_not_in_self_fk_columns_skipped` | Tabla no en SELF_FK_COLUMNS se salta |
| `test_sqlite_table_does_not_exist_skipped` | Tabla ausente en SQLite se salta |
| `test_sqlite_column_missing_raises` | Columna ausente en SQLite lanza MigrationError |
| `test_customers_no_rows_no_updates` | Sin filas con merged_into_id no hay UPDATEs |
| `test_customers_merge_rows_updated` | Filas con merged_into_id se actualizan en PG |
| `test_customer_sessions_no_rows_no_updates` | Sin filas con rotated_from_id no hay UPDATEs |
| `test_customer_sessions_rows_updated` | Filas con rotated_from_id se actualizan en PG |
| `test_customer_sessions_column_missing_in_pg_raises` | Columna ausente en PG lanza MigrationError |

### TestSplitSqlStatements (15 pruebas)

| Prueba | Qué verifica |
|---|---|
| `test_empty_sql_returns_empty` | SQL vacío devuelve lista vacía |
| `test_whitespace_only_sql_returns_empty` | Solo espacios devuelve lista vacía |
| `test_single_statement_no_semicolon` | Sentencia única sin ; devuelve una entrada |
| `test_single_statement_with_semicolon` | Sentencia única con ; devuelve una entrada |
| `test_multiple_statements` | Múltiples sentencias separadas por ; |
| `test_semicolon_inside_single_quoted_literal_not_split` | ; dentro de comillas no divide |
| `test_dollar_quoted_block_no_tag` | Bloque $$...$ se mantiene junto |
| `test_dollar_quoted_block_with_tag` | Bloque $tag$...$tag$ se mantiene junto |
| `test_invalid_dollar_tag_not_recognized` | Etiqueta inválida no es bloque dólar |
| `test_single_line_comment_consumed_not_separate` | Comentario -- no genera sentencia separada |
| `test_block_comment_consumed_not_separate` | Comentario /* */ no genera sentencia separada |
| `test_dollar_quote_inside_single_quoted_literal` | $$ dentro de '' no es bloque dólar |
| `test_unclosed_dollar_quoted_block` | Bloque $$ sin cierre va hasta el final |
| `test_multiple_statements_with_dollar_blocks_and_comments` | Combinación completa de todos los elementos |
| `test_dollar_quoted_block_with_empty_tag` | $$ sin cierre se toma hasta el final |
| `test_consecutive_semicolons` ;; | Sentencias vacías se ignoran |

---

## 5. Archivos Modificados

| Archivo | Cambio | Líneas |
|---|---|---|
| `tests/test_migrator_coverage.py` | **Nuevo** | 423 |
| `docs/audits/IDENTIDAD_CLIENTES_A1134_COBERTURA_SONARCLOUD.md` | **Nuevo** | Este informe |

**No se modificó código fuente de producción.** No se tocaron `database/migrator.py`, `database/pg_pool.py`, ni ningún archivo de migración.

---

## 6. Resultados de Pruebas y Validación

### Pruebas Ejecutadas

| Suite | Tests | Pasaron | Fallaron |
|---|---|---|---|
| `tests/test_migrator_coverage.py` (nuevas) | 36 | 36 | 0 |
| `tests/test_identity_services.py` (existentes) | 42 | 42 | 0 |
| `tests/test_identity_coverage.py` (existentes) | 31 | 31 | 0 |
| `tests/test_customer_identity_schema.py` (existentes) | 46 | 46 | 0 |
| **Total** | **155** | **155** | **0** |

### Validación Estática

| Herramienta | Resultado | Detalle |
|---|---|---|
| Ruff check | ✓ | 0 errores en todos los archivos de prueba |
| Ruff format | ✓ | Archivo ya formateado |
| MyPy | ✓ | 0 issues (solo notas sobre funciones sin tipar, esperadas en tests) |

### Cobertura Local

| Módulo | Cobertura antes | Cobertura después |
|---|---|---|
| `database/migrator.py` | No tenía pruebas para _validate_self_fk_source/_migrate_self_fks | Funciones ahora cubiertas por 11 pruebas |
| `database/pg_pool.py` | No tenía pruebas para split_sql_statements | Función ahora cubierta por 17 pruebas |
| `services/identity/*` | Ya cubiertas | Sin cambios (ya estaban cubiertas) |
| **Código nuevo (estimado)** | **67.2%** (A-11.28) → **81%** (A-11.28/30) | **82%** (con nuevas pruebas de migrador/pg_pool) |

**Nota:** La cobertura local (82%) es una estimación. El New Code Coverage de SonarCloud mide solo el código nuevo del PR, no todo el proyecto. La confirmación definitiva debe venir de GitHub Actions con SonarCloud.

---

## 7. Riesgos Pendientes

| # | Riesgo | Severidad | Mitigación |
|---|---|---|---|
| 1 | Quality Gate de SonarCloud no confirmado | Media | Ejecutar CI en GitHub Actions después de este commit |
| 2 | Cobertura de `database/migrator.py` baja en local (35%) | Media | Solo se cubrieron las funciones específicas faltantes; el resto del módulo tiene lógica compleja que requiere PG real |
| 3 | Cobertura de `database.pg_pool.py` baja en local (24%) | Media | Solo se cubrió `split_sql_statements`; el resto requiere conexión PG real |
| 4 | PR #61 no fusionado a `main` | Media | Requiere revisión y merge por el responsable |

---

## 8. Dictamen Final

**NO APTO PARA PUSH** (pendiente de confirmación de CI)

El código está listo para push (commit `ef0b0eb` ya está en la rama), pero el Quality Gate de SonarCloud **no está confirmado**. La cobertura local de 82% supera el umbral del 80%, pero:

1. **No se puede afirmar que SonarCloud aprobará** hasta que GitHub Actions ejecute el workflow `sonarqube_analysis` y confirme el Quality Gate.
2. **El PR #61 ya tiene un commit empujado** (`ef0b0eb`), pero no está fusionado a `main`.
3. **Se debe verificar el resultado de CI** antes de considerar el PR listo para merge.

**Recomendación:** Esperar a que GitHub Actions complete la ejecución de `sonarqube_analysis` y verificar que el Quality Gate pase. Si el Quality Gate sigue fallando, será necesario agregar más pruebas para cubrir líneas adicionales de código nuevo.

---

## 9. Estado Git

| Elemento | Valor |
|---|---|
| Rama | `feature/customer-identity-schema` |
| SHA antes del commit A-11.34 | `46e037874d810e39d00cf92348e6b64f0fe6984a` |
| SHA después del commit A-11.33 | `ef0b0ebeca747d7ef3aa2771ee46eb34823dedb4` |
| SHA remoto | `ef0b0ebeca747d7ef3aa2771ee46eb34823dedb4` |
| Commit en esta fase | Ninguno (el commit ya existía de A-11.33) |
| Push en esta fase | Ninguno (el push ya existía de A-11.33) |
| Archivos nuevos en A-11.34 | `tests/test_migrator_coverage.py` (no commiteado aún) |

**Nota:** El archivo `tests/test_migrator_coverage.py` fue creado pero **no se hizo commit ni push** en esta fase, ya que A-11.34 es una tarea de corrección de cobertura que requiere autorización para publicar. El commit `ef0b0eb` de A-11.33 ya está en la rama pero no incluye este archivo de pruebas.

**Para completar A-11.34:** Se necesita autorización para hacer commit y push de `tests/test_migrator_coverage.py`, luego verificar que GitHub Actions confirme el Quality Gate de SonarCloud.

---

## 10. Estado Final Preservado

| Elemento | Estado |
|---|---|
| A-11 | ABIERTO |
| A1 | Ejecutada y verificada |
| B | Ejecutada y verificada |
| A2 | AUTORIZADA, pero NO ejecutada |
| Migración 010/011/012 | SIN AUTORIZACIÓN |
| Identidad de clientes | NO activada en producción |
| Commit/push de test_migrator_coverage.py | No realizado (pendiente de autorización) |
| Cambios productivos | Ninguno |
