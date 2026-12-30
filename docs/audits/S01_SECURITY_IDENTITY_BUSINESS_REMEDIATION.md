# S-01 — Saneamiento de seguridad, identidad, reservas y gestión comercial

## Base y alcance

- Rama: `fix/sonar-security-business-core`
- Base local de `origin/main`: `924e00bc6f342852a722eac524f93349f3081d44`
- Issues abiertos consultados mediante la API pública de SonarCloud el 2026-12-30.
- Alcance: los módulos de seguridad, identidad, reservas, suscripciones, notificaciones y WhatsApp indicados en S-01, junto con sus pruebas directas. Se excluyeron los módulos de IA.

## Auditoría CSRF

SonarCloud reporta `python:S4502` en la creación de la aplicación porque no se instala un único middleware CSRF global. La aplicación usa controles explícitos por frontera y no se debe reemplazarlos por un middleware que interrumpa webhooks o APIs públicas:

- Formularios administrativos y de autenticación verifican el token de sesión mediante `valid_csrf_token`.
- Las operaciones de OTP verifican el token CSRF del navegador antes de crear o confirmar desafíos.
- Las escrituras de identidad persistente requieren una sesión del cliente, el token CSRF almacenado en la sesión del servidor, coincidencia con la cookie CSRF y validación del `Origin` cuando se envía.
- Las rutas públicas sin sesión autenticada solo crean estado anónimo acotado; las operaciones sensibles requieren el token de gestión, un desafío OTP o identidad autenticada con CSRF.
- Los webhooks de Meta verifican `X-Hub-Signature-256` y el endpoint de verificación usa el token de Meta.

Esta alerta se considera un falso positivo de la regla genérica de middleware: los controles alternativos están aplicados en cada tipo de operación. La verificación focal debe conservar los rechazos de CSRF ausente/inválido y Origin ajeno, además de los flujos legítimos de proveedores.

## Cambios y evidencia

### Remediación

- Se redujo complejidad extrayendo validación y estado de aprovisionamiento en `database/database.py`, administración y delegación, acciones de sesión, confirmación OTP, procesamiento de chat, autorización de identidad, aceptación legal, notificaciones y el worker de WhatsApp. Se conservaron los límites transaccionales y las comprobaciones existentes.
- `create_appointment` conserva los argumentos keyword de seguridad y términos mediante un `TypedDict` tipado. La identidad autenticada ahora se contrasta explícitamente con la identidad de la reserva; se añadió una regresión SQLite para rechazar un identificador no probado.
- El parser del chat privado dejó de usar expresiones regulares con retroceso no acotado. Se agregaron parsers acotados para solicitudes de reserva y comandos de gestión, junto con pruebas de formatos válidos e inválidos. Las consultas privadas continúan ejecutándose localmente y filtradas por comercio y cliente.
- Se centralizaron literales repetidos y se quitaron capturas redundantes, parámetros sin uso y llamadas de logging no adecuadas. Las aserciones compuestas se dividieron conservando cada condición.
- Se documentó por qué la alerta S4502 no justifica instalar CSRF global: formularios, OTP, escrituras de identidad y webhooks aplican controles específicos. No se añadieron exclusiones ni supresiones.

### Validación local

- Ruff: aprobado para los 24 archivos Python del cambio.
- Ruff format: aprobado, 24 archivos revisados.
- MyPy: aprobado sobre 16 archivos fuente explícitamente listados (`Success: no issues found in 16 source files`).
- `compileall` y `git diff --check`: aprobados.
- Pruebas focales: parser 12 aprobadas; identidad SQLite 41 aprobadas; suscripciones SQLite 15 aprobadas; superadmin SQLite 2 aprobadas; chat autenticado Playwright SQLite 2 aprobadas; navegación administrativa Playwright 2 aprobadas; WhatsApp 13 aprobadas y 7 subtests; grupo de delegación y API pública 31 aprobadas y 44 subtests.
- No se midió cobertura porcentual en esta ejecución. Las pruebas nuevas del parser y de rechazo de identidad no se presentan como una medición de cobertura.
- Ejecuciones focales que no terminaron en verde: un grupo funcional se detuvo tras 24 aprobadas y 183 omitidas en `test_notifications.py::TestConfirmationEmail::test_envia_y_es_idempotente`, porque el fixture SQLite no inicializa `services` sin PostgreSQL; otra ejecución de contratos terminó con 59 aprobadas y dos expectativas existentes de 283 rutas frente a 280 registradas. Se conservan ambas comprobaciones y se informan como pendientes, no como aprobadas.

### Límites pendientes

- PostgreSQL local no quedó disponible para las pruebas: el servidor en `127.0.0.1:55439` rechazó conexiones por falta de contraseña (`fe_sendauth: no password supplied`). Las variantes PostgreSQL no se declaran aprobadas; deben ejecutarse en CI.
- Dos contratos existentes de rutas esperaban 283 rutas y la aplicación registró 280. Este cambio no agregó ni quitó decoradores o endpoints. No se alteraron esos contratos fuera del alcance de S-01.
- Un conjunto legacy de notificaciones no configura una base SQLite aislada cuando PostgreSQL está ausente; su ejecución local falló con `no such table: services`. Las pruebas de ese conjunto dependientes de PostgreSQL quedaron sin validación local.
- La API de SonarCloud consultada antes de los cambios no reemplaza un análisis de la rama: el resultado actualizado de issues y Quality Gate queda pendiente del análisis de PR. No se esperó CI ni SonarCloud.
