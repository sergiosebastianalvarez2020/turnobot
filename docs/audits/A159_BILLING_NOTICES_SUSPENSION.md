# A-15.9 — Avisos y suspensión financiera

## Base y alcance

La rama `feat/a159-billing-notices-suspension` se reconcilió con
`origin/main` en `f585ce1`, que incluye el portal de PR #112 y el motor
de cobros de PR #111. Se conservó una copia del trabajo anterior en el
stash local durante la reconciliación. Los archivos temporales anteriores
se preservaron fuera del worktree.

## Contratos y decisiones

- A-15.6 conserva los estados contractuales y operativos. A-15.7 aporta
  cargos, pagos y saldos. La suspensión financiera se registra por separado
  y su reversión conserva las restricciones administrativas.
- Los avisos se programan a las 09:00 de Argentina, con almacenamiento UTC.
  Los desplazamientos iniciales son -5, 0, 3 y 7 días. La gracia inicial
  propuesta es de 7 días desde el vencimiento efectivo.
- Ambos automatismos comienzan desactivados. Un pago pendiente impide
  suspender. La suspensión manual exige motivo, confirmación y deuda
  elegible. La reactivación automática solo revierte suspensiones automáticas.
- La evaluación y las escrituras financieras comparten el bloqueo por
  comercio. PostgreSQL toma además un bloqueo compartido de política durante
  la transición. SQLite serializa escritores mediante `BEGIN IMMEDIATE`.
- La creación y reprogramación usan el control central en la transacción.
  Web, API, IA y WhatsApp llaman al servicio común. El panel administrativo
  utiliza la misma comprobación. Los reintentos idempotentes de creación
  devuelven el turno previo. Las cancelaciones y consultas siguen disponibles.
- El portal obtiene el comercio de la sesión autorizada existente y recibe
  únicamente avisos y fechas de ese comercio. Las prórrogas y excepciones
  conservan motivo, actor y vigencia en el historial de plataforma.
- Los avisos tienen identidad única por comercio, cargo, vencimiento,
  desplazamiento y canal. Cambiar la versión de política conserva la identidad
  de los avisos equivalentes. La entrega revalida su vigencia.
- El correo usa la cola existente. Los destinos requieren verificación de
  plataforma. WhatsApp requiere cuenta conectada del comercio y plantilla
  aprobada con una variable de fecha. La salida usa la cola de WhatsApp.
  Las respuestas ambiguas quedan para revisión y evitan reenvíos automáticos.

## Migraciones

SQLite 052 y PostgreSQL 030 siguen a SQLite 051 y PostgreSQL 029 del portal.
Las claves compuestas impiden relacionar excepciones o avisos con cargos de
otro comercio.

## Validación local

Se utilizaron bases descartables. Las pruebas de correo y WhatsApp sustituyen
los proveedores por dobles y no envían notificaciones reales. PostgreSQL 16
se verificó en el contenedor local identificado como
`turnobot-a159-validation`. Su volumen se preservó.

- Batería funcional SQLite y PostgreSQL real, incluida la carrera entre pago
  y suspensión y la serialización de avisos. Resultado final de la batería
  de servicios, rutas y portal con PostgreSQL habilitado: 32 pruebas aprobadas.
- Cobertura de los cinco módulos Python nuevos de servicios y rutas con
  ramas habilitadas: 93,50 %. Sentencias 545/571 y ramas 146/168.
  Los cambios en módulos existentes se ejercitan mediante las pruebas de
  integración y de contratos de rutas.
- Playwright y axe sobre el panel y el portal a 320, 375, 390, 768 y 1440 px.
  Se verificaron accesibilidad y ausencia de desbordamiento horizontal.
- Contratos de rutas, fábrica de aplicación y migraciones validados mediante
  sus pruebas locales. Ruff, formato, MyPy (165 archivos) y
  `git diff --check` sin errores.
- `python scripts/check_a159_complexity.py` calcula una estimación AST local
  de complejidad con anidamiento sobre los módulos nuevos. Máximo observado
  14. Es una aproximación local y no sustituye el cálculo de SonarCloud.

No se modificaron reglas de SonarCloud. No se ejecutaron despliegues ni
operaciones sobre producción. Las pruebas no acreditan la entrega real de
correo o WhatsApp a proveedores externos.
