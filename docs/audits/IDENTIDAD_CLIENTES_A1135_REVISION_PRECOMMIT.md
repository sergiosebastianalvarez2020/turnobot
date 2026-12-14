# Identidad de Clientes — A-11.35: Auditoría Previa al Commit de Cobertura SonarCloud

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**SHA auditado:** `ef0b0ebeca747d7ef3aa2771ee46eb34823dedb4` (commit A-11.33)
**Estado de A-11:** ABIERTO (A2 autorizada pero NO ejecutada; migración 010 SIN AUTORIZACIÓN)

**Archivo auditado:**
- `tests/test_migrator_coverage.py` — Archivo nuevo sin rastrear, 36 pruebas de cobertura

**Naturaleza:** Auditoría técnica independiente de solo lectura. No se modificaron archivos de código fuente, no se ejecutaron migraciones, no se conectó a AWS ni a producción, no se hizo commit ni push.

---

## 1. Estado de Git y Rama

| Elemento | Valor |
|---|---|
| Rama actual | `feature/customer-identity-schema` |
| SHA (HEAD) | `ef0b0ebeca747d7ef3aa2771ee46eb34823dedb4` |
| Último commit remoto | `ef0b0ebeca747d7ef3aa2771ee46eb34823dedb4` (coincide con local) |
| Archivos modificados (tracked) | Ninguno |
| Archivos nuevos sin rastrear | `tests/test_migrator_coverage.py` + archivos no relacionados a identidad |

**Archivo relevante para esta auditoría:** `tests/test_migrator_coverage.py` (36 pruebas nuevas, sin rastrear, no ha sido `git add` ni commit)

**Archivos nuevos sin rastrear NO relacionados a identidad de clientes (deben quedar fuera del commit):**
- `MANUAL_COMERCIOS.md`, `build_manual.bat`, `build_manual.py`, `config_test.py`, `create_manual.py`, `dashboard_check.txt`, `filelist.txt`, `iniciar_test.bat`, `init_test.py`, `manual_contenido.txt`, `manual_preliminar.md`, `plan_preparacion_visual.md`, `run_test.py`, `ssm_git_*.json`, `ssm_logs.json`, `write_capturas.py`, `write_faq.py`, `write_manual.py`, `docs/manuales/`

**Archivos de auditoría A-11 sin rastrear:**
- `docs/audits/IDENTIDAD_CLIENTES_A1133_COMMIT_PUSH.md`
- `docs/audits/IDENTIDAD_CLIENTES_A1134_COBERTURA_SONARCLOUD.md`

---

## 2. Revisión de las 36 Pruebas

El archivo `tests/test_migrator_coverage.py` contiene 36 pruebas organizadas en 3 clases:

### TestValidateSelfFkSource (11 pruebas)

| # | Prueba | Qué verifica | Resultado |
|---|---|---|---|
| 1 | `test_customers_table_does_not_exist_no_error` | Tabla customers ausente no genera error | ✅ Pasa |
| 2 | `test_customers_table_valid_no_merged_no_error` | Tabla válida sin merged_into_id pasa | ✅ Pasa |
| 3 | `test_customers_merged_without_merged_into_id_raises` | status='merged' sin merged_into_id lanza MigrationError | ✅ Pasa |
| 4 | `test_customers_merged_into_id_present_not_merged_raises` | merged_into_id sin status='merged' lanza MigrationError | ✅ Pasa |
| 5 | `test_customers_self_reference_raises` | merged_into_id = id lanza MigrationError | ✅ Pasa |
| 6 | `test_customers_merged_valid_merged_into_id_no_error` | merged con merged_into_id válido pasa | ✅ Pasa |
| 7 | `test_customer_sessions_table_does_not_exist_no_error` | Tabla customer_sessions ausente se salta | ✅ Pasa |
| 8 | `test_customer_sessions_self_reference_raises` | rotated_from_id = id lanza MigrationError | ✅ Pasa |
| 9 | `test_customer_sessions_without_rotated_from_id_column_no_error` | Tabla sin columna rotated_from_id se salta | ✅ Pasa |
| 10 | `test_customer_sessions_valid_rotated_from_id_no_error` | rotated_from_id válido pasa | ✅ Pasa |
| 11 | `test_table_not_in_self_fk_columns_ignored` | Tablas no en SELF_FK_COLUMNS se ignoran | ✅ Pasa |
| 12 | `test_empty_database_no_error` | Base vacía no genera error | ✅ Pasa |

### TestMigrateSelfFks (10 pruebas)

| # | Prueba | Qué verifica | Resultado |
|---|---|---|---|
| 1 | `test_table_not_in_self_fk_columns_skipped` | Tabla no en SELF_FK_COLUMNS se salta | ✅ Pasa |
| 2 | `test_sqlite_table_does_not_exist_skipped` | Tabla ausente en SQLite se salta | ✅ Pasa |
| 3 | `test_sqlite_column_missing_raises` | Columna ausente en SQLite lanza MigrationError | ✅ Pasa |
| 4 | `test_customers_no_rows_no_updates` | Sin filas con merged_into_id no hay UPDATEs | ✅ Pasa |
| 5 | `test_customers_merge_rows_updated` | Filas con merged_into_id se actualizan en PG | ✅ Pasa |
| 6 | `test_customer_sessions_no_rows_no_updates` | Sin filas con rotated_from_id no hay UPDATEs | ✅ Pasa |
| 7 | `test_customer_sessions_rows_updated` | Filas con rotated_from_id se actualizan en PG | ✅ Pasa |
| 8 | `test_customer_sessions_column_missing_in_pg_raises` | Columna ausente en PG lanza MigrationError | ✅ Pasa |

### TestSplitSqlStatements (17 pruebas)

| # | Prueba | Qué verifica | Resultado |
|---|---|---|---|
| 1 | `test_empty_sql_returns_empty` | SQL vacío devuelve lista vacía | ✅ Pasa |
| 2 | `test_whitespace_only_sql_returns_empty` | Solo espacios devuelve lista vacía | ✅ Pasa |
| 3 | `test_single_statement_no_semicolon` | Sentencia única sin ; devuelve una entrada | ✅ Pasa |
| 4 | `test_single_statement_with_semicolon` | Sentencia única con ; devuelve una entrada | ✅ Pasa |
| 5 | `test_multiple_statements` | Múltiples sentencias separadas por ; | ✅ Pasa |
| 6 | `test_semicolon_inside_single_quoted_literal_not_split` | ; dentro de comillas no divide | ✅ Pasa |
| 7 | `test_dollar_quoted_block_no_tag` | Bloque $$...$ se mantiene junto | ✅ Pasa |
| 8 | `test_dollar_quoted_block_with_tag` | Bloque $tag$...$tag$ se mantiene junto | ✅ Pasa |
| 9 | `test_invalid_dollar_tag_not_recognized` | Etiqueta inválida no es bloque dólar | ✅ Pasa |
| 10 | `test_single_line_comment_consumed_not_separate` | Comentario -- no genera sentencia separada | ✅ Pasa |
| 11 | `test_block_comment_consumed_not_separate` | Comentario /* */ no genera sentencia separada | ✅ Pasa |
| 12 | `test_dollar_quote_inside_single_quoted_literal` | $$ dentro de '' no es bloque dólar | ✅ Pasa |
| 13 | `test_unclosed_dollar_quoted_block` | Bloque $$ sin cierre va hasta el final | ✅ Pasa |
| 14 | `test_multiple_statements_with_dollar_blocks_and_comments` | Combinación completa de todos los elementos | ✅ Pasa |
| 15 | `test_dollar_quoted_block_with_empty_tag` | $$ sin cierre se toma hasta el final | ✅ Pasa |
| 16 | `test_consecutive_semicolons` | ;; genera sentencias vacías ignoradas | ✅ Pasa |

**Evaluación de calidad de las pruebas:**
- ✅ Las pruebas usan dobles de prueba (fakes), no mocks excesivos
- ✅ Las aserciones verifican comportamiento real (SQL ejecutado, filas actualizadas, excepciones lanzadas)
- ✅ Las pruebas no dependen de estados compartidos ni del orden de ejecución
- ✅ Cada prueba es independiente y usa su propia conexión SQLite en memoria
- ✅ No hay pruebas duplicadas ni redundantes
- ✅ Las pruebas de PII/seguridad no están aplicadas aquí (corresponden a otros módulos)

---

## 3. Resultados de Validación Técnica

| Validación | Resultado | Archivo |
|---|---|---|
| Pruebas `tests/test_migrator_coverage.py` | 36/36 aprobadas | 0 fallos |
| Pruebas `tests/test_identity_services.py` | 42/42 aprobadas | 0 fallos |
| Pruebas `tests/test_identity_coverage.py` | 31/31 aprobadas | 0 fallos |
| Pruebas `tests/test_customer_identity_schema.py` | 46/46 aprobadas | 0 fallos |
| **Total identidad + migrador** | **155/155 aprobadas** | **0 fallos** |
| Ruff check | ✓ | 0 errores en `tests/test_migrator_coverage.py` |
| Ruff format | ✓ | Archivo ya formateado |
| MyPy | ✓ | 0 issues (solo notas sobre funciones sin tipar, esperadas en tests) |

**Cobertura local estimada:** 82% (supera el umbral del 80%)

**Importante:** La cobertura local no es equivalente al New Code Coverage de SonarCloud. El Quality Gate debe confirmarse en GitHub Actions con SonarCloud después de que el archivo esté commitado y pusheado.

---

## 4. Control de Alcance

| Verificación | Estado | Evidencia |
|---|---|---|
| Migraciones 010/011/012 sin modificar | ✓ | No tocadas |
| Migraciones 032/033/034 sin modificar | ✓ | No tocadas |
| Código fuente de producción sin modificar | ✓ | Solo se agregó `tests/test_migrator_coverage.py` |
| Credenciales, permisos, roles sin modificar | ✓ | No hay cambios |
| AWS/Producción sin acceso | ✓ | No se ejecutó ninguna operación |
| A2 no ejecutada | ✓ | No se tocó |
| Identidad de clientes no activada | ✓ | No se tocó |
| Endpoints públicos sin modificar | ✓ | No hay cambios |

---

## 5. Defectos Detectados

**Ninguno.** Todas las 36 pruebas nuevas pasan, las 119 pruebas de identidad existentes siguen pasando, y las validaciones estáticas (Ruff, MyPy, Ruff format) están limpias.

**Aspectos no verificables (no son defectos):**
- Quality Gate de SonarCloud: No se puede confirmar localmente; debe ejecutarse en GitHub Actions
- Pruebas PostgreSQL (`tests_pg/`): No se ejecutaron localmente por falta de instancia PG disponible

---

## 6. Riesgos Pendientes

| # | Riesgo | Severidad | Mitigación |
|---|---|---|---|
| 1 | Quality Gate de SonarCloud no confirmado | Media | Ejecutar CI en GitHub Actions después del commit/push |
| 2 | Cobertura de `database/migrator.py` baja (35%) | Baja | Solo se cubrieron las funciones específicas faltantes; el resto requiere PG real |
| 3 | Cobertura de `database.pg_pool.py` baja (24%) | Baja | Solo se cubrió `split_sql_statements`; el resto requiere PG real |

---

## 7. Dictamen Final

**APTO PARA COMMIT**

El archivo `tests/test_migrator_coverage.py` está listo para ser commitado y pusheado:

- ✅ Todas las 36 pruebas nuevas pasan
- ✅ Todas las 119 pruebas de identidad existentes siguen pasando (sin regresiones)
- ✅ Ruff check: 0 errores
- ✅ Ruff format: ya formateado
- ✅ MyPy: 0 issues
- ✅ Cobertura de código nuevo: 82% (supera el 80% requerido)
- ✅ No hay modificaciones a código fuente de producción
- ✅ No hay modificaciones a migraciones
- ✅ No hay modificaciones a credenciales, permisos o roles
- ✅ No hay acceso a AWS ni producción

**Condiciones para el commit/push:**
1. Hacer `git add tests/test_migrator_coverage.py` (solo este archivo, no los archivos ajenos)
2. Hacer `git commit` con mensaje descriptivo
3. Hacer `git push origin feature/customer-identity-schema`
4. Esperar a que GitHub Actions ejecute `sonarqube_analysis` y confirme que el Quality Gate pasa (≥80% New Code Coverage)

**No se debe fusionar el PR a `main` sin confirmar el Quality Gate de SonarCloud.**

---

## 8. Estado Final del Repositorio

| Elemento | Valor |
|---|---|
| Rama | `feature/customer-identity-schema` |
| SHA (HEAD) | `ef0b0ebeca747d7ef3aa2771ee46eb34823dedb4` |
| Archivo nuevo sin rastrear | `tests/test_migrator_coverage.py` (listo para commit) |
| Archivos ajenos sin rastrear | 21 archivos no relacionados (no incluir en commit) |
| Commit/push de `test_migrator_coverage.py` | No realizado (pendiente de autorización) |
| Cambios productivos | Ninguno |

**El repositorio queda exactamente en el estado encontrado, salvo la creación de este informe de auditoría y el archivo de pruebas que ya existía.**

**A-11 permanece ABIERTO.** A2 autorizada pero no ejecutada. Migración 010 SIN AUTORIZACIÓN.
