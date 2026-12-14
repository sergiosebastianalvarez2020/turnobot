# Identidad de Clientes — A-11.39: Conciliación final y autorización técnica de publicación

Fecha: 2026-12-12
Rama: `feature/customer-identity-schema`
SHA base (HEAD, sin commits nuevos): `162beffe5579bc9269b434d1e2c21f04cd9ac898`
PR: #61 (OPEN, headRefOid = SHA base)
Documento previo: `docs/audits/IDENTIDAD_CLIENTES_A1138_AUDITORIA_FINAL.md`

Naturaleza: conciliación y verificación documental únicamente. **A-11.39 no modificó código** (solo este informe). Sin commit, sin push, sin merge, sin despliegue, sin AWS, sin producción, sin migraciones, sin A2, sin tocar la Guía de ayuda.

Estado de seguridad preservado:

- A-11: ABIERTO hasta decisión del propietario.
- A2: AUTORIZADA, NO EJECUTADA.
- Migraciones 010/011/012: SIN AUTORIZACIÓN.
- Migraciones 032/033/034: SIN AUTORIZACIÓN.
- Producción: SIN CAMBIOS.
- PR #61: ABIERTO, SIN MERGE.

## 1. Conciliación de las 54 incidencias (correspondencia 1:1 verificada)

Método (repetido en A-11.39): API de SonarCloud `GET /api/issues/search?componentKeys=sergiosebastianalvarez2020_turnobot&pullRequest=61&resolved=false` (páginas 1 y 2, `psize=50`) sobre el SHA base. Resultado: `total=54`, 54 claves únicas OPEN. Cruce mecánico contra la matriz de A-11.38 (extracción de filas por regex y comparación clave/severidad/regla/archivo:línea/estado):

| Comprobación | Resultado |
|---|---|
| Claves API | 54 únicas |
| Filas en matriz A-11.38 | 54, sin duplicados |
| Claves en API y no en informe | 0 |
| Claves en informe y no en API | 0 |
| Discrepancias severidad/regla/ubicación/estado | 0 |
| Estados por clave | exactamente 1 por clave |

Conteos finales (sin ajustes artificiales; coinciden con la aritmética de reglas):

| Estado | Cantidad | Detalle |
|---|---|---|
| RESUELTA-LOCAL | 13 | S6903 x4, S3776 de `resolution.py` x3, S1854 x2, S1192 x1, S9083 x3 (actualizado en A-11.40) |
| REQUIERE DECISIÓN | 9 | S1172 (sección 3 y restauración A-11.40 de `consent_source`) |
| PENDIENTE JUSTIFICADA | 32 | S3776 ajenas a `resolution.py` x3, S9073 x26, S5778 x2, S6353 x1 |
| Total | 54 | CRITICAL 11 / MAJOR 39 / MINOR 4 |

"RESUELTA-LOCAL" significa: corrección presente en el working tree y verificada localmente; el cierre en SonarCloud solo ocurre con el reanálisis posterior a la publicación (sección 5).

### Caso especial: `consent_source`

Veredicto: **`consent_source` SÍ corresponde a una de las 54 incidencias; no fue una limpieza independiente.** Evidencia:

- Clave SonarCloud `AaJl29L5x8d0jdBOiz1p`, regla `python:S1172`, severidad MAJOR, `services/identity/resolution.py:219` en el SHA base: "Remove the unused function parameter consent_source" (devuelta por la API en A-11.38 y re-consultada en A-11.39, sigue OPEN en el SHA base porque el fix aún no se publica).
- `git grep consent_source HEAD` en el SHA base devuelve exactamente 2 líneas: la definición del parámetro y su línea en la docstring. Ningún llamador en todo el repositorio (tests incluidos) lo pasaba jamás, ni por keyword ni por posición.
- La eliminación ocurrió en A-11.36 (cambios locales preexistentes al inicio de A-11.38) y formó parte del diff propuesto (`resolution.py`, hunk `@@ -219 +305,0 @@`); **revertido en A-11.40** por contrato público (sin efecto neto en el diff final).
- Categoría contractual: era un parámetro de una función pública exportada (`verify_and_link_customer`, en `services/identity/__init__.py` y su `__all__`, documentado en Args). Aunque no tiene ningún llamador en el repositorio, **A-11.40 lo restauró**: es parámetro de una función pública exportada y no existe estrategia de deprecación aprobada; se conserva como 9.º parámetro REQUIERE DECISIÓN.

## 2. Matriz completa de las 54 claves

| ID SonarCloud (key) | Severidad real | Regla | Archivo:linea (SHA base) | Estado A-11.38/A-11.39 | Mensaje Sonar |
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

## 3. Decisión sobre los ocho parámetros S1172 (más `consent_source`, restaurado en A-11.40)

Regla de decisión aplicada (consigna A-11.39): conservar los argumentos que forman parte de contratos públicos vigentes salvo plan de deprecación aprobado. **Ninguna firma pública fue modificada en A-11.39** (ni en A-11.38, salvo la baja preexistente de `consent_source` ya auditada).

Hecho común a los 8: las 6 funciones están exportadas en `services/identity/__init__.py` (import + `__all__`): `resolve_identity_for_booking`, `verify_and_link_customer`, `block_link`, `reassign_channel`, `revoke_consent`, `revoke_consent_by_purpose`. Son API pública del subsistema de identidad (sin consumidores en `routes/`/`application/` a la fecha; el test R08 verifica que ninguna ruta pública los expone). Los parámetros son keyword-only salvo `email` en `resolve_identity_for_booking` (posicional con default). Ningún llamador del repositorio pasa estos 8 parámetros por keyword, con la única excepción de del punto 3.6.

| # | Parámetro (clave Sonar) | Función | ¿En cuerpo? | Llamadores que lo pasan | Riesgo de eliminar | Recomendación |
|---|---|---|---|---|---|---|
| 3.1 | `email` (`AaJl29L5x8d0jdBOiz1m`) | `resolve_identity_for_booking` | No (solo firma y docstring "Email opcional") | Ninguno (18 call sites, todos de tests; pasan phone/region/authenticated) | Rompería a cualquier consumidor externo que pase `email=` posicional o keyword; semántica prometida y no cumplida | CONSERVAR; implementar uso real o deprecación aprobada |
| 3.2 | `require_verified` (`AaJl29L5x8d0jdBOiz1l`) | `resolve_identity_for_booking` | No (firma y docstring) | Ninguno (`require_verified=` no aparece en el repo) | Idem; además sugiere una garantía de verificación que hoy no se aplica | CONSERVAR; implementar o deprecación aprobada |
| 3.3 | `consent_policy_version` (`AaJl29L5x8d0jdBOiz1q`) | `verify_and_link_customer` | No (firma y docstring) | Ninguno | Rompería consumidores que fijan versión de política; el consentimiento real se exige por `consent_purpose` | CONSERVAR; persistir la versión o deprecación aprobada |
| 3.4 | `reason` (`AaJl29Lrx8d0jdBOiz1j`) | `block_link` | No (solo firma; ni siquiera está en docstring, que es de una línea) | Ninguno (1 call site de test sin el parámetro) | Bajo dentro del repo; medio como contrato exportado | CONSERVAR; persistir motivo de bloqueo o deprecación aprobada |
| 3.5 | `verification_method` (`AaJl29MHx8d0jdBOiz1w`) | `reassign_channel` | No (el destino se crea sin transferir verificación, A-18; no figura en Args) | Ninguno (2 call sites de test sin él) | Bajo dentro del repo; medio como contrato exportado. Su presencia sugiere un método de verificación aplicado que deliberadamente no ocurre | CONSERVAR; documentar no-uso o deprecación aprobada en ciclo propio |
| 3.6 | `verified_at` (`AaJl29MHx8d0jdBOiz1v`) | `reassign_channel` | No (idem A-18; no figura en Args) | Ninguno (2 call sites de test sin él) | Bajo dentro del repo; medio como contrato exportado. Su presencia sugiere una fecha de verificación transferida que no ocurre | CONSERVAR; documentar no-uso o deprecación aprobada en ciclo propio |
| 3.7 | `reason` (`AaJl29Lix8d0jdBOiz1e`) | `revoke_consent` | No (la tabla no persiste el motivo) | **Sí: 1 llamador interno real** — `grant_consent` en `consent.py:115` pasa `reason="superseded"` | **Alto relativo**: eliminarlo sin tocar el llamador rompe el flujo de supersesión; tocarlo cambia comportamiento de consentimientos | CONSERVAR obligatoriamente hasta plan que persista el motivo o actualice el llamador |
| 3.8 | `reason` (`AaJl29Lix8d0jdBOiz1f`) | `revoke_consent_by_purpose` | No (solo firma) | Ninguno (1 call site de test sin el parámetro) | Bajo dentro del repo; medio como contrato exportado | CONSERVAR; misma salida que 3.7 |

Opciones para el propietario (fuera de esta fase): (a) mantener los 8 y marcar S1172 como falso positivo/justificado en SonarCloud por contrato público; (b) aprobar un ciclo de deprecación (advertencia en una versión, eliminación en la siguiente) parámetro por parámetro, empezando por los de menor riesgo (3.4, 3.5, 3.6, 3.8) y dejando 3.7 para cuando el motivo se persista o el llamador se actualice; (c) implementar la semántica prometida (p. ej. usar `email`/`require_verified` en `resolve_identity_for_booking`, persistir `consent_policy_version` y los `reason`), que además cerraría las incidencias sin tocar firmas.

Comparación con `consent_source`: es el único parámetro S1172 de identidad sin ningún llamador histórico en el repo **y** sin llamador interno vigente (a diferencia de 3.7). Por eso su eliminación, ya presente en el diff desde A-11.36, es la única baja propuesta; A-11.40 lo restauró igualmente: sin deprecación aprobada, también se conserva.

## 4. Verificación final de publicación

### 4.1 Los nueve archivos propuestos (Línea A exclusivamente)

Precisión de origen: los 9 archivos son exclusivamente de la Línea A (identidad de clientes). Dentro de ellos conviven cambios de A-11.36 (UTC x4, `CURRENT_TIMESTAMP`→`_now_ts()`, baja de `consent_source`, revertida en A-11.40) y de A-11.38 (refactorización de `resolution.py`, asignación muerta `vt`, constante S1192, 7 tests, S9083 x3), sin ningún contenido de la Línea B ni de terceros.

| # | Archivo | Estado git | Inserciones | Eliminaciones |
|---|---|---|---|---|
| 1 | `services/identity/business_customers.py` | Modificado | 2 | 3 |
| 2 | `services/identity/channels.py` | Modificado | 2 | 2 |
| 3 | `services/identity/consent.py` | Modificado | 2 | 2 |
| 4 | `services/identity/registry.py` | Modificado | 8 | 6 |
| 5 | `services/identity/resolution.py` | Modificado | 236 | 199 |
| 6 | `tests/test_customer_identity_schema.py` | Modificado | 1 | 1 |
| 7 | `tests/test_identity_coverage.py` | Modificado | 1 | 1 |
| 8 | `tests/test_identity_services.py` | Modificado | 104 | 1 |
| 9 | `docs/audits/IDENTIDAD_CLIENTES_A1138_AUDITORIA_FINAL.md` | Nuevo (sin rastrear, 305 líneas) | 305 | 0 |

Diff exacto (reproducible; los 8 primeros son trackeados, el noveno es archivo nuevo):

- `git diff --stat` → `8 files changed, 356 insertions(+), 215 deletions(-)` (business_customers 5, channels 4, consent 4, registry 14, resolution 435, test_customer_identity_schema 2, test_identity_coverage 2, test_identity_services 105 líneas con cambios en el formato `--stat`).
- `git diff --numstat` → business_customers 2/3, channels 2/2, consent 2/2, registry 8/6, resolution 236/199, test_customer_identity_schema 1/1, test_identity_coverage 1/1, test_identity_services 104/1.
- Hunks (`git diff -U0`): business_customers `@@ -9, -62, -192` (import UTC, `_now_ts`, baja `vt`); channels `@@ -11, -70`; consent `@@ -9, -53`; registry `@@ -11, -64, -141/-143/-145` (display_name), `@@ -159/-161/-163` (status); resolution: constante `@@ -39`, helpers de autenticado/anónimo `@@ -64`, delegación en `resolve_identity_for_booking` `@@ -109…-196`, baja de `consent_source` `@@ -219` (revertida en A-11.40, sin efecto neto), helpers `_assert_channel_verified`/`_link_verified_channel` y simplificación de `verify_and_link_customer` `@@ -273…-348`, `_duplicate_candidate` `@@ -417…-450`; tests: solo `@pytest.fixture()`→`@pytest.fixture` (schema/coverage) y append de tests A-11.38 (services, `@@ -908+`).
- El comando exacto para inspeccionar el diff completo en cualquier momento: `git diff -- services/identity tests/test_identity_services.py tests/test_identity_coverage.py tests/test_customer_identity_schema.py`. El noveno archivo no tiene diff contra HEAD por ser nuevo; su diff de creación es su contenido completo.

Nota: este informe A-11.39 sería un **décimo** archivo si el propietario decide publicarlo; no forma parte de los nueve verificados y no se agregó automáticamente a la propuesta.

### 4.2 Archivos ajenos intactos (mtime + SHA-256 recalculados en A-11.39)

Todos los mtime son anteriores al inicio de A-11.38; ningún archivo fue abierto en escritura por A-11.38/A-11.39. SHA-256 abreviado a 12 hex (carpetas vacías de 0 bytes comparten el hash del vacío `e3b0c44298fc`).

Guía de ayuda de TurnoBot — Línea B (20 archivos, mtime más reciente 2026-12-10T01:26:53):

| Archivo | Bytes | mtime | SHA-256 (12) |
|---|---|---|---|
| MANUAL_COMERCIOS.md | 4312 | 2026-12-09T23:08:35 | 647b88e0ca53 |
| build_manual.bat | 88 | 2026-12-09T22:22:42 | acaf22034d94 |
| build_manual.py | 26 | 2026-12-09T23:02:49 | 96e1f36cbd4b |
| create_manual.py | 314 | 2026-12-09T23:02:50 | fdfc15999926 |
| filelist.txt | 0 | 2026-12-09T18:50:33 | e3b0c44298fc |
| manual_contenido.txt | 15 | 2026-12-09T22:23:38 | be3cd9a8bbb0 |
| manual_preliminar.md | 1507 | 2026-12-09T21:56:57 | 56c4fe1d2708 |
| plan_preparacion_visual.md | 249 | 2026-12-09T21:49:26 | f4c78b08843a |
| write_capturas.py | 5788 | 2026-12-09T20:47:54 | 6bc6830a85f1 |
| write_faq.py | 16212 | 2026-12-09T19:04:22 | 101ab6dbc81f |
| write_manual.py | 0 | 2026-12-09T23:03:50 | e3b0c44298fc |
| docs/manuales/CAPTURAS_NECESARIAS.md | 4259 | 2026-12-09T19:00:20 | 1f6e8585156d |
| docs/manuales/FAQ_COMERCIOS.md | 7455 | 2026-12-09T19:08:51 | dc4c4d8a760d |
| docs/manuales/GUIA_INICIO_COMERCIOS.md | 7343 | 2026-12-09T18:55:52 | fb318b1f7a69 |
| docs/manuales/MAPA_FUNCIONAL_ADMIN_COMERCIOS.md | 6587 | 2026-12-09T18:57:04 | ead879ca9564 |
| docs/manuales/entregables/GUIA_RAPIDA.html | 3284 | 2026-12-10T00:30:15 | e166f603488b |
| docs/manuales/entregables/GUIA_RAPIDA_COMERCIOS.pdf | 0 | 2026-12-09T23:26:39 | e3b0c44298fc |
| docs/manuales/entregables/INFORME_CONSISTENCIA.md | 11681 | 2026-12-10T01:26:53 | 3a18152ddb8b |
| docs/manuales/entregables/MANUAL_COMPLETO.html | 7186 | 2026-12-10T00:28:46 | 211f607a3911 |
| docs/manuales/entregables/MANUAL_COMPLETO_COMERCIOS.pdf | 0 | 2026-12-09T23:25:36 | e3b0c44298fc |

Artefactos SSM (5 archivos, mtime más reciente 2026-12-09T00:48:34):

| Archivo | Bytes | mtime | SHA-256 (12) |
|---|---|---|---|
| ssm_git_commands.json | 207 | 2026-12-09T00:47:26 | 1abd15d53c86 |
| ssm_git_config.json | 79 | 2026-12-09T00:41:26 | a5e4539d0bbf |
| ssm_git_config2.json | 97 | 2026-12-09T00:45:12 | b35d15b1230d |
| ssm_git_simple.json | 162 | 2026-12-09T00:40:36 | 459004a26841 |
| ssm_logs.json | 139 | 2026-12-09T00:48:34 | 600d1db701d7 |

Utilidades locales (5 archivos, mtime más reciente 2026-12-10T02:12:30):

| Archivo | Bytes | mtime | SHA-256 (12) |
|---|---|---|---|
| config_test.py | 429 | 2026-12-10T01:40:16 | da7422a30c29 |
| dashboard_check.txt | 3898 | 2026-12-10T02:12:30 | 241ad9910066 |
| iniciar_test.bat | 92 | 2026-12-10T01:42:30 | 30e982335962 |
| init_test.py | 294 | 2026-12-09T22:11:07 | 33ce899d64fb |
| run_test.py | 808 | 2026-12-09T22:09:17 | 66e38318cc62 |

Documentos históricos A-11 (11 archivos, mtime más reciente 2026-12-11T21:57:06) — **no** incorporados al commit propuesto:

| Archivo | Bytes | mtime | SHA-256 (12) |
|---|---|---|---|
| docs/audits/IDENTIDAD_CLIENTES_A1133_COMMIT_PUSH.md | 7451 | 2026-12-11T17:08:14 | b26239376ee1 |
| docs/audits/IDENTIDAD_CLIENTES_A1134_COBERTURA_SONARCLOUD.md | 11677 | 2026-12-11T18:39:52 | bb1b3c30890f |
| docs/audits/IDENTIDAD_CLIENTES_A1134_COMMIT_PUSH_EJECUCION.md | 6920 | 2026-12-11T20:16:01 | 7a523d08a828 |
| docs/audits/IDENTIDAD_CLIENTES_A1135_REVISION_PRECOMMIT.md | 10929 | 2026-12-11T19:50:01 | 5b8c84219a2a |
| docs/audits/IDENTIDAD_CLIENTES_A1135_SONARQUBE_AUDITORIA.md | 15146 | 2026-12-11T20:49:32 | 125ab3965773 |
| docs/audits/IDENTIDAD_CLIENTES_A1136_CORRECCIONES_SONAR.md | 6618 | 2026-12-11T21:19:20 | f3b07fa339da |
| docs/audits/IDENTIDAD_CLIENTES_A1136_VERIFICACION_FINAL.md | 10775 | 2026-12-11T21:35:20 | 4ea2272198bc |
| docs/audits/IDENTIDAD_CLIENTES_A1137_CIERRE_PREPUBLICACION.md | 18409 | 2026-12-11T21:57:06 | 4fda74bdc188 |
| docs/audits/IDENTIDAD_CLIENTES_FASE2B2_A11_LAB_LOCAL.md | 9836 | 2026-12-10T12:45:23 | 583e867886fa |
| docs/audits/IDENTIDAD_CLIENTES_FASE2B2_A11_STAGING.md | 36178 | 2026-12-10T12:15:30 | d5d954353152 |
| docs/audits/IDENTIDAD_CLIENTES_FASE2B2_A11_STAGING_PLAN.md | 10158 | 2026-12-10T13:07:53 | 3f83f6a46456 |

Confirmaciones: (a) `git status --short` muestra los 8 modificados de la Línea A y el resto como sin rastrear, sin staged changes; (b) ningún archivo de la Guía, SSM o utilidades está en la lista de publicación; (c) los documentos A1133–A1137 (y FASE2B) no se incorporan automáticamente; (d) no hay archivos ajenos en el conjunto de nueve.

## 5. Validación

A-11.39 no cambió código, por lo que **no se repitieron suites**. Se confirman como evidencia vigente los resultados locales de A-11.38 sobre el mismo working tree de código (SHA base `162beff...` + diff de los nueve archivos):

- Identidad SQLite (trío) + migrador: 162 passed.
- Identidad PostgreSQL local aislado: 45 passed.
- Suite general `tests/` sin visual (Windows, `-n 8`): 2403 passed, 10 skipped, 35 subtests, 0 failed.
- Visual: 4 passed.
- Ruff check/format en alcance modificado: limpio. MyPy (43 archivos según config): Success.
- Cobertura local `services/identity`: 86% total, `resolution.py` 93% (referencia local; no equivale a la métrica de código nuevo de SonarCloud).

**Expreso: el Quality Gate oficial de SonarCloud para el código nuevo todavía necesita reanálisis después de publicar.** El Quality Gate OK (cobertura nueva 84.5) y los checks en verde del PR #61 corresponden al SHA base `162beff...`, no a los cambios locales. Tras la publicación autorizada deben verificarse en PR #61: GitHub Actions (test 3.12 en Linux con `tests/` + `tests_pg/`), visual-tests, Ruff, MyPy, cobertura de código nuevo ≥80 y cierre de las 14 incidencias RESUELTA-LOCAL (en particular S3776 45/16/16 y S6903 x4).

## 6. Propuesta final de publicación (no ejecutada)

Commit propuesto (Línea A únicamente), 9 archivos de la sección 4.1:

- Mensaje sugerido: `fix(identity): resolve SonarCloud findings A-11.38 (UTC timestamps, cognitive complexity, dead code)`
- Comando sugerido (no ejecutado): `git add` acotado a esos 9 archivos, excluyendo explícitamente todo lo demás del working tree. Opcional, si el propietario lo autoriza, agregar este informe A-11.39 como décimo archivo.

Excluidos del commit: 20 archivos de la Guía de ayuda, 5 SSM, 5 utilidades, 11 documentos históricos A-11 sin rastrear (A1133–A1137 y FASE2B2), y cualquier otro cambio fuera de los nueve.

## 7. Recomendación

La conciliación está cerrada documentalmente: 54 claves reales = 13 RESUELTA-LOCAL + 9 REQUIERE DECISIÓN + 32 PENDIENTES JUSTIFICADAS (actualizado en A-11.40), con `consent_source` confirmado como una de las 54 (clave `AaJl29L5x8d0jdBOiz1p`) y restaurado por contrato público. Los 8 S1172 restantes deben conservarse por ser contrato público vigente sin plan de deprecación aprobado (con la excepción grave de `revoke_consent.reason`, que además tiene un llamador interno real). El conjunto publicable está verificado archivo por archivo y el diff es reproducible.

Se recomienda al propietario: autorizar (o no) el commit/push de los nueve archivos, decidir el destino de los 8 S1172 (justificar en SonarCloud, ciclo de deprecación o implementar la semántica) y el de los documentos históricos, y solo entonces pedir el reanálisis de SonarCloud/CI sobre el nuevo head antes de cualquier merge.

A-11.39 termina aquí: sin commit, sin push, sin merge, sin despliegue, sin AWS, sin migraciones, sin A2 y sin tocar la Guía de ayuda. Se detiene para decisión del propietario.
