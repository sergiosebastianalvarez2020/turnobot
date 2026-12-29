# A-15.3 — Gestión delegada segura

## Alcance y arquitectura

La ficha integral del comercio ofrece «Gestionar comercio» al superadministrador autenticado. El acceso reutiliza el panel administrativo existente bajo `/b/<slug>/admin`. La identidad del actor sigue siendo la cuenta de plataforma: no se crea una sesión del propietario ni se cambia su contraseña.

Las migraciones SQLite 046 y PostgreSQL 024 agregan `platform_delegations`. Cada registro vincula el usuario de plataforma, su sesión vigente y un único comercio mediante hashes SHA-256. El token aleatorio está en la sesión firmada de Flask; la base conserva solo su hash. Cada petición permitida consulta la base y verifica sesión principal, vencimiento de 30 minutos, revocación, identificador de comercio y slug. Salir o cerrar la sesión de plataforma revoca la delegación. No se permiten delegaciones anidadas.

La migración es aditiva; no modifica los comercios existentes. Se necesita persistencia en base para revocación, vencimiento y comprobación en todos los procesos web. El manifiesto PostgreSQL y el contrato estricto de esquema incluyen la tabla nueva.

## Política de permisos

`routes/superadmin_delegation.py` aplica una lista explícita de endpoints y métodos. Permite el panel, servicios, recursos, horarios, identidad visual, vista previa y configuración operativa existente. El resto se deniega por defecto, incluidos usuarios, turnos y datos personales, autorizaciones de integraciones, credenciales, métricas privadas, finanzas y operaciones de plataforma. Cada POST permitido requiere token CSRF y Origin propio. Los controles se aplican en servidor incluso si se manipula la interfaz o `business_id`.

El panel delegado oculta turnos, datos de clientes, SMTP, WhatsApp, navegación a secciones prohibidas y estadísticas de citas. Conserva la barra visible de gestión y el botón de salida en escritorio y móvil. Los bloqueos de identidad visual existentes siguen vigentes; cualquier override se realiza exclusivamente por el editor de plataforma existente y queda auditado allí.

La prueba de creación de recursos encontró una incompatibilidad previa en la ruta administrativa: esperaba un diccionario cuando el servicio existente devuelve el ID creado. La ruta ahora consume ese ID y la regresión verifica la persistencia del recurso. La edición de descripción de servicios reutiliza el campo ya presente en los esquemas A-15.2.

## Auditoría

`audit_log` registra inicio, fin, operaciones HTTP y accesos denegados con actor de plataforma, comercio, endpoint y estado. No guarda token, contraseñas ni payloads. Las transacciones de inicio y fin incluyen su evento de auditoría. Las modificaciones de dominio conservan sus controles y registros existentes.

## Criterios de aceptación

- Sin sesión de plataforma o con CSRF/Origin inválido no se inicia la gestión.
- La delegación solo sirve para el comercio elegido y los métodos listados.
- Expiración, revocación y cierre de la sesión principal eliminan el acceso.
- El panel no revela turnos ni secretos y permite editar servicios y descripción.
- El navegador presenta la barra de gestión, sin desbordamiento ni violaciones axe en 320, 375, 390, 768 y 1440 px.
- Las migraciones y el esquema coinciden en SQLite y PostgreSQL descartable.

## Validación local

Las pruebas focales `tests/test_platform_delegation.py` pasan en SQLite y PostgreSQL 18 descartable. La cobertura medida para `routes/superadmin_delegation.py` y `services/platform_delegation.py` es 94 % combinada (97 % y 90 % respectivamente). Chromium y axe pasan en los cinco anchos. La suite general y el Quality Gate corresponden a CI del PR; no se declaran aprobados antes de su ejecución.

## Límites

El acceso delegado no ejecuta tareas del propietario como vincular Calendar o WhatsApp. Los controles de la lista de endpoints deben revisarse ante nuevas rutas de administración para agregarlas expresamente si son seguras.
