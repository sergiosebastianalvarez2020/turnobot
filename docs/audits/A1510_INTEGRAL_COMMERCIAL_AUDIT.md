# A-15.10 — Auditoría integral del centro de gestión comercial

## A-15.10.2 — Remediación sobre `origin/main` actualizado

Esta sección registra el trabajo posterior a la auditoría independiente. El
dictamen y las reproducciones de la fase original se conservan más abajo como
evidencia histórica de `c129e90`; no describen el estado actual de la rama.
La remediación parte de `df5144b` (PR #116 integrado), en el worktree
`a1510-audit`, sin acceso a producción ni notificaciones reales.

| Hallazgo | Antes | Después y prueba permanente |
| --- | --- | --- |
| A1510-01, SQLite | `executescript` confirmaba DDL previo al fallo; versión y auditoría no avanzaban. | `database/database.py` separa sentencias con el parser de SQLite, respeta triggers, ejecuta el contenido y metadatos dentro de `BEGIN IMMEDIATE`, restaura la política de claves externas y revalida la versión tras tomar el lock. Fallo intermedio, reintento, datos previos y concurrencia se prueban en `tests/test_a1510_independent_audit.py`. Instalación limpia hasta 052 y actualización real 051→052 con cargo de 12.501 centavos conservado. |
| A1510-02, CSRF | El formulario HTML público aceptaba POST sin token en la base auditada. | El PR #116 ya integrado valida el token en `routes/public_api.py` antes de cancelación, reprogramación y canje; las tres acciones de `templates/gestionar_turno.html` lo incluyen. `test_manage_turno_rejects_missing_and_invalid_csrf` confirma 403 y turno intacto; cancelación y reprogramación con token válido pasan. La revisión de límites equivalentes se documenta en `docs/audits/S05_CSRF_COVERAGE_REVIEW.md`; APIs JSON, identidad y webhooks mantienen controles propios. |
| A1510-03, panel | 22 consultas para un comercio, 42 para dos. | `services/billing_notices.py` agrupa cargos, asignaciones, ajustes, pagos, contratos, suspensiones y reglas por página. Reutiliza las funciones financieras de `services/billing.py`. Pruebas de paridad SQLite/PostgreSQL comparan resumen y decisión con el cálculo individual. Con 1, 10, 50 y 100 comercios sintéticos: **9 consultas por página** en ambos motores; 100 requiere dos páginas. Primera página de una muestra local SQLite: 11,6 / 8,3 / 14,6 / 11,5 ms; PostgreSQL: 73,3 / 57,1 / 57,2 / 55,7 ms. Son tiempos de una ejecución local, no P95 ni capacidad productiva. |
| A1510-04, recuperación | La restauración previa no contenía libro financiero poblado. | `tests/test_a1510_independent_audit.py` respalda/restaura SQLite con cargo y 52 versiones. `tests_pg/test_a1510_restore_live.py` usa `pg_dump`/`pg_restore` 16 en dos bases descartables y verifica cargo de 12.501, pago confirmado de 1.000, asignación de 1.000 y 30 versiones. La entrega a proveedores externos y la capacidad de infraestructura real siguen **no verificables** bajo la prohibición de avisos reales y cambios de producción. |

La ruta PostgreSQL 029→030 con cargo poblado, verificación de 30 registros de
versión y reintento idempotente queda cubierta por
`tests_pg/test_pg_migrator_live.py`. No se alteró el motor de migración
PostgreSQL: el fallo de DDL y su rollback ya tienen pruebas propias.

### Controles ejecutados y límites

- **SQLite:** instalación limpia 001→052, actualización 051→052 con libro
  poblado y restauración aislada; fallos de DDL y del registro de auditoría
  revertidos, reintentos y dos migradores concurrentes con una sola versión.
  Pasaron la prueba independiente y las baterías de cobros, avisos, reservas,
  seguridad y migraciones.
- **PostgreSQL 16 real descartable:** actualización 029→030, reintento,
  paridad del panel, 9 consultas por página hasta 100 comercios, cobros,
  portal, avisos, suspensión, reservas concurrentes y migrador. El simulacro
  poblado de `pg_dump`/`pg_restore` pasó con el cliente 16 del contenedor
  propio. El primer intento con el cliente local 18 falló por el parámetro
  `transaction_timeout`, que el servidor 16 no reconoce; no fue un defecto
  del esquema ni se usó ese archivo para la restauración aprobada.
- **Seguridad y navegador:** rechazo CSRF con estado intacto, operación con
  token válido, permisos financieros y rutas de gestión; Playwright y axe del
  panel superadmin, portal comercial y avisos aprobados. Ninguna prueba envió
  avisos reales.
- **Estáticos:** Ruff del repositorio, formato de los archivos Python
  modificados, MyPy configurado (165 archivos), MyPy explícito de los siete
  Python modificados y `git diff --check` aprobados.

Los grupos locales completados registraron **74 aprobadas** en la batería
SQLite/seguridad/migraciones inicial, **10 aprobadas** al repetir la prueba
independiente tras las últimas guardas, **42 aprobadas** en PostgreSQL real,
**11 aprobadas** en Playwright/axe y **10 aprobadas** en la selección CSRF y
límites financieros; en esos grupos hubo **0 fallidas, 0 omitidas y 0 errores**.
Son ejecuciones parciales que pueden compartir pruebas entre sí, por lo que
no constituyen ni se suman como una suite integral. El SHA de base local fue
`df5144b`, rama `feat/a15102-commercial-audit-remediation`; el SHA del commit
de remediación quedará en el PR. La suite integral de GitHub Actions y su
enlace están pendientes porque la instrucción de esta tarea exige detenerse
inmediatamente después de abrir el PR, sin esperar CI ni SonarCloud.

**Dictamen actual:** GO técnico para revisión del PR de remediación. El
dictamen de lanzamiento comercial sigue condicionado a un ensayo de entrega
con proveedores de prueba y a mediciones de capacidad en infraestructura
equivalente; esos hechos no pueden verificarse con la restricción de no enviar
avisos reales ni modificar producción. Los defectos reproducidos A1510-01 a
A1510-03 quedaron corregidos y cubiertos por regresiones permanentes; la
brecha de recuperación aislada de A1510-04 quedó cerrada con libro poblado.

## Alcance y método

Auditoría independiente, de solo lectura sobre el código funcional de
`origin/main` en `c129e9076f6212a6cca53069ee10e85bc4ca7cd7`. Se creó
un worktree separado. Todas las escrituras de prueba usaron bases temporales
SQLite o el contenedor propio `turnobot-a1510-audit` con datos PostgreSQL
en memoria. No se contactaron proveedores de correo, WhatsApp, pagos ni
servicios de producción.

Se contrastaron rutas, servicios, migraciones y contratos de A-15.1 a
A-15.9 con pruebas funcionales y de navegador. La referencia de A-15.0
aparece en el informe de A-15.1, pero no hay un artefacto A-15.0 autónomo
en esta base. Las pruebas independientes añadidas para esta revisión están
en `tests/test_a1510_independent_audit.py`.

**Dictamen comercial: NO-GO para una actualización o lanzamiento sin
mitigación.** Una migración SQLite que falla puede dejar DDL aplicado sin
registrar la versión y bloquear el siguiente arranque. Se debe definir
recuperación probada o atomicidad antes de depender de actualizaciones
desatendidas. También debe integrarse y verificarse la corrección del
formulario público de gestión de turnos incluida en el PR #116.

No se confirmó pérdida de datos financieros ni un camino que cree una
reserva nueva atravesando una suspensión. Tampoco se verificó capacidad
de infraestructura real o entrega a proveedores externos.

## Matriz de funcionalidades

| Área | Resultado | Evidencia y límite |
| --- | --- | --- |
| A-15.0 y A-15.1, centro superadmin | Parcialmente comprobado | Rutas y pruebas de gestión presentes. La especificación autónoma A-15.0 no está en la base. |
| A-15.2, alta asistida | Comprobado en pruebas | Borrador, pasos, publicación e invitación ejercitados con datos sintéticos; navegador en cinco anchos. |
| A-15.3, gestión delegada | Comprobado por código y regresión | Allowlist de acciones, sesión y CSRF en `routes/superadmin_delegation.py`; no se probó una sesión delegada externa. |
| A-15.4, configuración visual | Parcialmente comprobado | Contratos y rutas inspeccionados; no se repitieron todas las pruebas del editor. |
| A-15.5, planes y precios | Comprobado en pruebas | Validación de planes y montos enteros ejercitada en SQLite y PostgreSQL. |
| A-15.6, contratación, prueba y renovación | Comprobado en pruebas | Estados contractual y operativo separados, snapshots y transiciones ejercitados; no se probó un calendario de meses reales. |
| A-15.7, cobros | Comprobado en pruebas | Cargos, pagos parciales, anticipos, créditos, confirmación, anulaciones, historial y constancias ejercitados. La precisión se conserva en centavos enteros. |
| A-15.8, portal comercial | Comprobado en pruebas | Lecturas acotadas al comercio, pagos confirmados, solicitudes comerciales y descargas ejercitadas en rutas, PostgreSQL y navegador. |
| A-15.9, avisos y suspensión | Comprobado en pruebas | Valores -5, 0, 3 y 7 días, gracia de 7 días, automatismos apagados inicialmente, prórrogas, simulación, deduplicación, suspensión y reactivación. Entrega externa no verificada. |
| Reservas e integraciones | Parcialmente comprobado | Escrituras de web, API, IA, WhatsApp e identidad llegan a `services/appointments.py`; el bloqueo se revalida en su transacción. Se repitieron regresiones de identidad, OTP, WhatsApp y Calendar. No hubo tráfico a proveedores externos. |
| Migración y recuperación | Riesgo confirmado | Instalación limpia SQLite 052 y PostgreSQL 030, restauración aislada PostgreSQL 030. Falla parcial SQLite reproducida. Actualización exacta 051→052 y 029→030 con datos históricos no reproducida en esta fase. |
| Experiencia y accesibilidad | Comprobado en navegador local | Playwright y axe para alta, portal, avisos y cobros en anchos de 320, 375, 390, 768 y 1440 px. No acredita todas las pantallas ni lectores de pantalla humanos. |
| Rendimiento y capacidad | Parcialmente comprobado | Se midió el crecimiento de consultas del panel. Latencia, memoria y capacidad de la infraestructura actual quedan sin verificar. |

## Hallazgos

### Alto — A1510-01, migración SQLite parcialmente aplicada

- **Evidencia reproducible.** Ejecutar
  `python -m pytest tests/test_a1510_independent_audit.py::test_failed_sqlite_migration_leaves_partial_schema -q -p no:cacheprovider --no-cov`.
  La prueba aplica un archivo temporal que crea una tabla y luego falla. La
  tabla queda presente, `schema_version` permanece sin avanzar y el reintento
  falla porque la tabla ya existe. Se observó en una base descartable.
- **Archivo.** `database/database.py`, función `apply_migrations`,
  especialmente `connection.executescript(sql)` y el registro posterior de
  versión. La migración `migrations/052_billing_notices.sql` contiene DDL
  sin transacción explícita.
- **Impacto.** Un fallo durante la actualización puede dejar un esquema
  incompleto y bloquear el arranque siguiente. La intervención manual eleva
  el riesgo de incoherencia y de indisponibilidad.
- **Corrección recomendada.** Ejecutar cada migración y su registro en una
  transacción comprobada, o exigir que cada archivo incluya control
  transaccional y un procedimiento de recuperación ensayado con fallo
  inyectado. Verificar también la ruta de actualización desde versiones
  previas con datos representativos.

### Medio — A1510-02, formulario público de gestión sin CSRF en main

- **Evidencia reproducible.** En `origin/main`, la ruta
  `POST /b/<slug>/turno/<token>?id=<id>` ejecuta
  `_handle_manage_action` sin comprobar un token CSRF. La plantilla
  `templates/gestionar_turno.html` no lo incluye en los formularios. La
  prueba existente
  `tests/test_public_api_service_isolation.py::TestPublicApiServiceIsolation::test_manage_turno_post_cancela_el_turno`
  pasó en PostgreSQL enviando solo `action` e `id`, y cambió el estado a
  `cancelled`. La URL contiene un token de gestión secreto, por lo que esta
  evidencia no demuestra una explotación desde un origen que desconozca
  el enlace.
- **Archivo.** `routes/public_api.py`, función `public_manage_turno`;
  `templates/gestionar_turno.html`. SonarCloud mantiene abierto S4502 en
  `application/__init__.py:100`, además de tres aserciones compuestas.
- **Impacto.** Falta una defensa en profundidad para acciones de
  cancelación, reprogramación y canje iniciadas en el navegador. El hallazgo
  global S4502 requiere análisis por ruta porque APIs y webhooks emplean
  credenciales específicas.
- **Corrección recomendada.** Integrar y verificar el PR #116, que agrega
  CSRF a estos formularios y separa las aserciones señaladas. Revisar el
  resultado del análisis posterior sin introducir una protección global que
  altere APIs o webhooks.

### Medio — A1510-03, consultas repetidas en el panel de vencimientos

- **Evidencia reproducible.** Ejecutar
  `python -m pytest tests/test_a1510_independent_audit.py::test_financial_dashboard_queries_grow_with_business_count -q -s -p no:cacheprovider --no-cov`.
  Con trazas SQLite se observaron 22 consultas para un comercio y 42
  para dos. `panel_data` calcula el resumen, luego `_decision` vuelve
  a calcularlo y ejecuta otras lecturas por cada comercio de la página.
- **Archivo.** `services/billing_notices.py`, función `panel_data`;
  `services/billing.py`, función `_current_summary`.
- **Impacto.** El panel permite hasta 50 comercios por página. El trabajo
  SQL crece con el número de comercios y podría afectar el tiempo de respuesta
  sobre datos reales. No se midió latencia de producción.
- **Corrección recomendada.** Reutilizar el resumen ya calculado en la
  decisión y agrupar lecturas de cargos, pagos, estados y reglas por página.
  Medir consultas y tiempos con un volumen sintético representativo antes
  de establecer un objetivo de capacidad.

### Bajo — A1510-04, evidencia operativa aún incompleta

- **Evidencia.** Las pruebas de entrega sustituyen proveedores; la
  restauración real ejecutada cubrió una base con esquema y metadatos, sin
  medios ni un libro financiero poblado. No hubo medición de memoria, P95,
  saturación del pool o recursos de la infraestructura actual.
- **Impacto.** No permite afirmar que los avisos salgan a proveedores ni
  fijar capacidad comercial real o tiempo objetivo de recuperación.
- **Corrección recomendada.** Realizar simulacros aislados con datos
  sintéticos poblados y proveedores de prueba, medir entrega, restauración,
  conexiones y latencia. No usar datos productivos en esos ensayos.

No se confirmaron hallazgos críticos. La clasificación de A1510-02 considera
el token secreto del enlace y la falta de una prueba de explotación externa.

## Evidencia ejecutada

- Pruebas funcionales sobre alta, planes, suscripciones, cobros, política,
  avisos, reservas y portal. La batería mixta SQLite/PostgreSQL final pasó.
  El primer intento falló por `TEMP` inaccesible y después por un DSN
  implícito a un contenedor ajeno; se corrigió el entorno de prueba y se
  repitió apuntando exclusivamente al contenedor propio.
- PostgreSQL real descartable para suscripciones, cobros, avisos y portal,
  más esquema y migrador. Pasaron las suites ejecutadas.
- Instalación limpia SQLite con versión 52 y tabla
  `billing_financial_holds`. Instalación limpia PostgreSQL hasta versión
  30. `pg_dump` y `pg_restore --exit-on-error` restauraron una segunda
  base aislada con 30 registros en `schema_migrations` y la tabla de
  suspensión presente.
- Cuatro escenarios independientes de auditoría pasaron. Comprueban
  protección frente a pago pendiente, bloqueo de reservas y reactivación,
  crecimiento de consultas y falla parcial de migración.
- Las pruebas de Playwright y axe seleccionadas pasaron en alta asistida,
  portal comercial, avisos y cobros. Se comprobaron anchos móviles y de
  escritorio. No se enviaron notificaciones reales.
- La consulta pública a SonarCloud devolvió cuatro problemas abiertos en
  main: S4502 en `application/__init__.py:100` y S9073 en
  `tests/test_persistent_identity.py:259` y
  `tests/visual/test_password_recovery_navigation.py:45,52`.
  El PR #116 está fuera de esta base; no se asumió su integración.

## Comprobado, inferido y no verificable

**Comprobado.** Resultados de las pruebas ejecutadas, estados y saldos
consultados en bases temporales, SQL observado en el panel, DDL parcial
tras fallo y restauración PostgreSQL aislada. El bloqueo de reservas se
consulta dentro de la transacción en `services/appointments.py`.

**Inferido del código.** Todas las rutas halladas que crean o reprograman
turnos llaman al servicio común; la política inicial desactiva los dos
automatismos; los identificadores únicos de avisos limitan duplicados.
Las rutas inspeccionadas de superadmin, delegación y portal validan sesión,
permisos y token CSRF. Esto no equivale a una prueba exhaustiva de ataques.

**No verificable aquí.** Entrega efectiva a SMTP o WhatsApp, pagos externos,
Google Calendar real, comportamiento de la infraestructura de producción,
capacidad con tráfico comercial, recuperación de medios y datos históricos,
o métricas posteriores al PR #116. No se inspeccionaron recursos AWS ni
datos productivos por el alcance de esta fase.

## Pendientes antes de GO

1. Resolver A1510-01 con una actualización fallida y un reintento probados
   en ambos motores. Ensayar explícitamente SQLite 051→052 y PostgreSQL
   029→030 con datos sintéticos.
2. Integrar y verificar la corrección de A1510-02 y revisar el estado de
   los cuatro hallazgos de SonarCloud sobre la base nueva.
3. Medir y reducir el costo del panel de vencimientos con un volumen
   comercial representativo.
4. Ejecutar un simulacro de respaldo y restauración poblado y una prueba
   de entrega contra proveedores de prueba antes de declarar capacidad
   operativa.
