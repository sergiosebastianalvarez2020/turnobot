# Identidad de Clientes — A-11.40: Verificación del contrato público y cierre de publicación

Fecha: 2026-12-12
Rama: `feature/customer-identity-schema`
SHA base (HEAD, sin commits nuevos): `162beffe5579bc9269b434d1e2c21f04cd9ac898`
PR: #61 (OPEN, headRefOid = SHA base)
Documentos previos: `IDENTIDAD_CLIENTES_A1138_AUDITORIA_FINAL.md` e `IDENTIDAD_CLIENTES_A1139_CONCILIACION_PUBLICACION.md` (ambos enmendados en esta fase, ver §4)

Naturaleza: verificación de contrato público con un único cambio de código (restauración de `consent_source`) y actualización documental. Sin commit, sin push, sin merge, sin despliegue, sin AWS, sin producción, sin migraciones, sin A2, sin tocar la Guía de ayuda.

Estado de seguridad preservado:

- A-11: ABIERTO hasta decisión del propietario.
- A2: AUTORIZADA, NO EJECUTADA.
- Migraciones 010/011/012: SIN AUTORIZACIÓN.
- Migraciones 032/033/034: SIN AUTORIZACIÓN.
- Producción: SIN CAMBIOS.
- PR #61: ABIERTO, SIN MERGE.

## 1. Decisión sobre `consent_source`: RESTAURADO

Identificación exacta pedida por la consigna:

| Pregunta | Respuesta verificada |
|---|---|
| ¿Qué función lo contiene? | `verify_and_link_customer` en `services/identity/resolution.py` (parámetro keyword-only; en el SHA base, línea 219, default `"api"`) |
| ¿Está exportada en `services/identity/__init__.py`? | Sí: import en la línea 94 y entrada en `__all__` en la línea 179 |
| ¿Forma parte de una API pública? | Sí: es API pública del subsistema de identidad (exportada y documentada en la docstring Args de la función). A-11.39 ya la había clasificado así |
| ¿Existen consumidores externos documentados? | Ninguno dentro del repositorio: sin llamadores en `routes/`/`application/`/`services/` (salvo la propia definición) y sin menciones en documentación fuera de los informes de auditoría. Los únicos llamadores del repo son tests, y ninguno pasa `consent_source`. No hay paquete publicado ni consumidores externos conocibles desde este repo |
| ¿Su eliminación rompe llamadas con argumentos nombrados? | **Sí**: un llamador que pase `consent_source="..."` recibe `TypeError: unexpected keyword argument` (comprobado por inspección de firma sobre el working tree previo a la restauración: parámetro ausente) |

Aplicación de la regla de decisión (consigna A-11.40 §1): la función **es pública** y **no existe estrategia explícita de deprecación aprobada** (búsqueda de "deprecat*" en `docs/` y `services/` fuera de los informes A-11: cero resultados). Por tanto correspondía **recuperar el parámetro**, que es lo que se hizo:

- Restaurado en la firma, en su posición original tras `consent_policy_version`: `consent_source: str = "api",` y su línea de docstring `consent_source: Origen del consentimiento.`, byte-equivalentes a los del SHA base.
- No se implementó ninguna semántica nueva: el parámetro permanece sin uso en el cuerpo, exactamente como en el SHA base (no se inventan funcionalidades para satisfacer a Sonar).
- Efecto neto en el diff contra el SHA base: la baja de A-11.36 dejó de existir (los hunks `@@ -219` desaparecen; `resolution.py` queda en 236 inserciones / 197 eliminaciones).
- Compatibilidad demostrada con test funcional nuevo: `test_verify_and_link_accepts_consent_source_kwarg` ejecuta una llamada real y exitosa a `verify_and_link_customer(..., consent_source="api")`.

Consecuencia en la conciliación Sonar: la clave `AaJl29L5x8d0jdBOiz1p` (S1172) deja de estar RESUELTA-LOCAL y pasa a **REQUIERE DECISIÓN** (9.º parámetro), en igualdad contractual con los otros ocho. Su cierre exigirá la misma salida que ellos: justificación en SonarCloud, ciclo de deprecación aprobado o implementación de semántica.

## 2. Los ocho parámetros S1172: CONSERVADOS (decisión de compatibilidad)

Se mantienen sin cambios los ocho parámetros ya analizados en A-11.39 §3 (ahora §3.1–3.8): `email` y `require_verified` de `resolve_identity_for_booking`; `consent_policy_version` de `verify_and_link_customer`; `reason` de `block_link`; `verification_method` y `verified_at` de `reassign_channel`; `reason` de `revoke_consent` (con llamador interno real en `grant_consent`, `consent.py:115`) y de `revoke_consent_by_purpose`.

Decisión documentada: **conservación por compatibilidad de contrato público**. No se implementó ninguna funcionalidad supuesta para contentar a Sonar ni se modificó ninguna otra firma pública. Con `consent_source` restaurado, el conjunto S1172 de identidad queda en 9 parámetros REQUIERE DECISIÓN; su destino (justificar en SonarCloud, deprecación aprobada o semántica real) es decisión exclusiva del propietario.

## 3. Matriz Sonar actualizada (54 claves, un estado por clave)

Conteos finales tras A-11.40 (recomputados mecánicamente sobre esta matriz):

| Estado | Cantidad | Detalle |
|---|---|---|
| RESUELTA-LOCAL | 13 | S6903 x4, S3776 de `resolution.py` x3, S1854 x2, S1192 x1, S9083 x3 |
| REQUIERE DECISIÓN | 9 | S1172 de identidad, incluido `consent_source` restaurado |
| PENDIENTE JUSTIFICADA | 32 | S3776 ajenas a `resolution.py` x3, S9073 x26, S5778 x2, S6353 x1 |
| Total | 54 | CRITICAL 11 / MAJOR 39 / MINOR 4 |

| ID SonarCloud (key) | Severidad real | Regla | Archivo:linea (SHA base) | Estado A-11.40 | Mensaje Sonar |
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

## 4. Informes A-11.38 y A-11.39 actualizados

Para que el conjunto publicable no afirme estados falsos, A-11.40 enmendó quirúrgicamente ambos informes (sin reescribir su historia: cada enmienda se marca como actualización A-11.40):

- `IDENTIDAD_CLIENTES_A1138_AUDITORIA_FINAL.md`: fila de cambios de `resolution.py` (baja de `consent_source` → restaurado en A-11.40), fila de matriz de la clave `AaJl29L5x8d0jdBOiz1p` (RESUELTA-LOCAL → REQUIERE DECISIÓN), párrafo de clasificación final (14/8 → 13/9), justificación de decisiones S1172 (8 → 9) y su actualización sobre la restauración.
- `IDENTIDAD_CLIENTES_A1139_CONCILIACION_PUBLICACION.md`: tabla de conteos (14/8 → 13/9), sección "Caso especial: consent_source" (veredicto y bullets actualizados a la restauración), fila de matriz, título y comparación de la §3, precisión de origen y hunks de la §4.1, y recomendación de la §7 (13 + 9 + 32).

Verificación mecánica posterior: ambas matrices contienen 54 filas con la misma distribución 13/9/32 y ningún otro estado para la clave afectada.

## 5. Conjunto final de publicación: diez archivos (Línea A)

| # | Archivo | Estado git | Inserciones | Eliminaciones |
|---|---|---|---|---|
| 1 | `services/identity/business_customers.py` | Modificado | 2 | 3 |
| 2 | `services/identity/channels.py` | Modificado | 2 | 2 |
| 3 | `services/identity/consent.py` | Modificado | 2 | 2 |
| 4 | `services/identity/registry.py` | Modificado | 8 | 6 |
| 5 | `services/identity/resolution.py` | Modificado | 236 | 197 |
| 6 | `tests/test_customer_identity_schema.py` | Modificado | 1 | 1 |
| 7 | `tests/test_identity_coverage.py` | Modificado | 1 | 1 |
| 8 | `tests/test_identity_services.py` | Modificado | 124 | 1 |
| 9 | `docs/audits/IDENTIDAD_CLIENTES_A1138_AUDITORIA_FINAL.md` | Nuevo (enmendado en A-11.40) | — | — |
| 10 | `docs/audits/IDENTIDAD_CLIENTES_A1139_CONCILIACION_PUBLICACION.md` | Nuevo (enmendado en A-11.40) | — | — |

Diff de trackeados: `8 files changed, 376 insertions(+), 213 deletions(-)`. Reproducible con `git diff -- services/identity tests/test_identity_services.py tests/test_identity_coverage.py tests/test_customer_identity_schema.py`. Los informes 9 y 10 son archivos nuevos (su diff de creación es su contenido completo).

Este informe A-11.40 sería un **undécimo** archivo si el propietario decide publicarlo; la consigna definió el conjunto en diez y no se lo agregó automáticamente.

Excluidos expresamente: documentos A-11.33 a A-11.37 (y FASE2B2) sin rastrear, los 20 archivos de la Guía de ayuda, los 5 artefactos SSM y las 5 utilidades ajenas. Verificado por `git status --short`: solo los 8 modificados de la Línea A figuran como cambios; todo lo demás permanece sin rastrear e intacto (mts y hashes verificados en A-11.39, sin escrituras posteriores).

## 6. Validación realizada en A-11.40

Cambio de código acotado a restaurar una línea de firma + docstring y agregar un test. Pruebas pertinentes ejecutadas tras el cambio:

| Comprobación | Resultado |
|---|---|
| Test nuevo `test_verify_and_link_accepts_consent_source_kwarg` (+ bloque A1138) | 8 passed |
| `tests/test_identity_services.py` + `tests/test_identity_coverage.py` (`-n 8`) | **95 passed** |
| Ruff check + format sobre `resolution.py` y el test | Limpio, sin cambios de formato |
| MyPy (config del proyecto, 43 archivos incl. `resolution.py` y el test) | Success: no issues |
| Diff sin archivos ajenos | Verificado (§5): solo Línea A |

No re-ejecutados en A-11.40 (sin cambios que los afecten más allá de la restauración de firma, cubierta por las suites anteriores): PostgreSQL local (45 passed en A-11.38), suite general (2403 passed/10 skipped), visual (4 passed) y cobertura (86% paquete / 93% `resolution.py`, referencia local). La confirmación integral en Linux/PG queda para CI tras la publicación.

**No se declara aprobado el nuevo Quality Gate**: el análisis oficial de SonarCloud sobre el nuevo código solo puede ocurrir después del push autorizado. En ese reanálisis debe esperarse que la clave `AaJl29L5x8d0jdBOiz1p` (S1172) reaparezca como abierta — es el estado correcto y esperado tras restaurar el contrato público — y que las 13 RESUELTA-LOCAL restantes se cierren si no hay regresiones.

## 7. Recomendación y detención

La publicación está lista para autorización expresa del propietario con el conjunto de diez archivos de la §5. Pendientes de decisión del propietario (no bloquean el commit, sí el cierre de Sonar): destino de los 9 parámetros S1172 y destino de los documentos históricos A-11.33–A-11.37 sin rastrear.

A-11.40 termina aquí: sin commit, sin push, sin merge, sin despliegue, sin AWS, sin producción, sin migraciones, sin A2 y sin tocar la Guía de ayuda. Se detiene para autorización expresa.
