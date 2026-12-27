# A-16 — validación local y preparación de revisión

Fecha: 2026-12-27. Rama: `feature/persistent-customer-identity`.
Base: `5504895cdc761ce86c7e85c86ca468ccd0c28abd`.
Commit de implementación y pruebas: `b50f3e51c298dea0ed883cce4b22d1d77aceeada`.
El commit posterior agrega únicamente documentación y manual; no cambia el código
verificado. Worktree aislado; no se modifica la rama de trabajo principal.

## Causas corregidas

- La API pública no transmitía la evidencia OTP del navegador al servicio nativo.
- El resultado anónimo de resolución indicaba `requires_verification`, pero el
  servicio de reserva no lo exigía. Un identificador declarado no debe autenticar.
- Confirmar el mismo código podía volver a confirmar identidad. Ahora hay marca
  de emisión única y serialización del desafío; el consumo de reserva sigue siendo
  transaccional con aceptación legal y vínculo.
- Los reintentos necesitaban comprobar el propietario antes de devolver datos.
  La consulta de replay ahora incluye `customer_id`; revocación no puede caer a
  la evidencia OTP inicial cuando las sesiones persistentes están habilitadas.
- Sesiones, cookies y dispositivos existentes carecían de un servicio operativo
  de emisión, rotación, revocación, expiración y limpieza.
- El vínculo comercial exigía teléfono incluso ante email personal verificado.
  Se acepta ese email sin convertir el teléfono de contacto en un canal verificado.
- El adaptador PostgreSQL consume `RETURNING` para exponer `lastrowid`. La nueva
  creación de dispositivo y los fixtures respetan ese contrato.
- El chat y wizard necesitan enviar CSRF propio del cliente; el wizard conserva
  una clave idempotente estable para los reintentos del mismo formulario.

## Ejecuciones focales

Python 3.12.10 / Windows. SQLite real y PostgreSQL 18 descartable, enlazado solo
a localhost:55496, con bases aisladas por caso. El clúster propio se detuvo al
terminar; no se intervino el servicio PostgreSQL preexistente.

Cada fila representa una ejecución independiente. **No deben sumarse como una
suite integral.** No se ejecutaron `tests/` + `tests_pg/` completos localmente.

| Alcance | Aprobadas | Fallidas | Omitidas | Errores |
|---|---:|---:|---:|---:|
| SQLite: `test_identity_services`, `test_identity_coverage`, `test_persistent_identity`, excluyendo parámetros PostgreSQL | 132 | 0 | 0 | 0 |
| PostgreSQL: archivo nuevo de identidad persistente, antes del último caso adicional de revocación | 34 | 0 | 0 | 0 |
| SQLite/PostgreSQL: revisión final focal de primera reserva, legal, idempotencia, OTP inicial vencido/consumido y revocación | 14 | 0 | 0 | 0 |
| SQLite: entrega, endpoints OTP, verificación, multicanal, reserva OTP y worker | 64 | 0 | 4 | 0 |
| Compatibilidad: identidad/esquema/operaciones PG, herramientas IA, WhatsApp, outbox e híbrido Calendar | 107 + 7 subtests | 2 | 0 | 0 |
| Reejecución de los dos casos anteriores corregidos en PostgreSQL | 2 | 0 | 0 | 0 |
| Playwright HTTPS: cliente y superadmin, móvil/tablet/escritorio | 5 | 0 | 0 | 0 |
| Interfaz pública/identidad visual existente | 7 | 0 | 0 | 0 |

Los cuatro skips del worker requieren permisos POSIX/fcntl en Windows. La
interfaz pública se reejecutó con acceso al lock local de medios fuera del
sandbox; dejó una advertencia de escritura de caché pytest, sin fallo funcional.

Los dos fallos de compatibilidad fueron: una comparación de TIMESTAMPTZ que
asumía representación textual UTC (ahora compara el mismo instante), y una
prueba de rollback que dependía de rechazar email verificado sin teléfono.
Esta última ahora inyecta el fallo de vinculación **después de comprobar que la
evidencia fue consumida**, conserva las aserciones de rollback y no elude el
control transaccional. Ambos casos pasaron al reejecutarse. No se presenta la
ejecución inicial como totalmente aprobada ni se repite todo el grupo.

## Seguridad y navegador

Se verifican OTP de primer turno y reutilización de sesión, hashes sin tokens
en base, CSRF/Origin, fijación y manipulación de cookies, cookie robada sin
dispositivo, sesión revocada sin fallback OTP, vencimiento absoluto/inactividad,
rotación concurrente, una sola sesión por confirmación OTP concurrente,
idempotencia de reserva/aceptación legal, rollback y propiedad entre clientes y
comercios. También se prueban modo clásico y guardas de herramientas IA.

Playwright usa Chromium real y HTTPS local: 375/768/1440 px para cliente,
375/1440 px para superadmin. Comprueba OTP email con entrega simulada, cookies
Secure/HttpOnly, dos reservas, reapertura del navegador, nueva instancia Flask y
servidor, datos autocompletados, cancelación confirmada y cambio de identidad.
El panel verifica límites HTML, login real de plataforma y persistencia del cambio.
Los escaneos axe-core del área de cliente no reportaron violaciones de las reglas
seleccionadas. No hay baseline visual aprobado ni evaluación manual completa de
accesibilidad; no se reportan Core Web Vitals que no se midieron.

No hubo llamadas a SMTP, Meta, Calendar ni proveedores IA reales en estas pruebas.
Los casos de compatibilidad conservan los transportes simulados existentes.

## Calidad y publicación

- Ruff check: aprobado.
- Ruff format check: 353 archivos Python versionados/nuevos, aprobados.
- MyPy: aprobado, 115 archivos explícitos en `pyproject.toml`; todos los Python
  modificados están incluidos. Los módulos nuevos de producción se comprueban
  también con `check_untyped_defs`. Persisten notas informativas de módulos
  históricos sin cuerpos completamente tipados; no se presentan como tipado total.
- `node --check`: `customer_identity.js`, `landing.js`, `landing-chat.js`, aprobados.
- `git diff --check`: aprobado. No se incluyen `out/`, respaldos, credenciales ni
  evidencias locales sensibles.

La suite integral y SonarCloud quedan a GitHub Actions tras publicar el único PR.
Por instrucción, no se esperan sus resultados ni se declara CI aprobada para
esta rama. Acceso a [GitHub Actions del repositorio](https://github.com/sergiosebastianalvarez2020/turnobot/actions).

**Dictamen: GO técnico para revisión del PR; activación productiva pendiente.**
Antes de activar se requieren CI/Quality Gate, intervención autorizada, respaldo
restaurable, migración PG 022, secreto OTP protegido y entrega real autorizada
probada. WhatsApp OTP todavía requiere completar su transporte Meta. Sin merge,
deploy, acceso AWS, generación de secretos productivos ni activación automática.

Ver [procedimiento técnico y rollback](../PERSISTENT_CUSTOMER_IDENTITY.md) y
[manual](../manuales/IDENTIDAD_CLIENTES.md).
