# Cierre técnico local — TurnoBot Domicilio

Estado del cierre: **validación local focal**. Este documento no representa una
publicación, despliegue ni aprobación de producción.

## Alcance

Incluye DOM-01 a DOM-07.6 y DOM-08.1 / DOM-08.2 presentes en el árbol local.
DOM-08.3, DOM-08.4 y DOM-08.5 están aplazados y no deben presentarse como
funciones disponibles:

- **DOM-08.3 — Optimización de recorridos:** aplazada.
- **DOM-08.4 — Hora estimada de llegada:** aplazada.
- **DOM-08.5 — WhatsApp automático:** aplazada. El canal manual existente
  requiere que una persona del comercio envíe el aviso.

## Funciones y valores predeterminados

| Función | Estado inicial |
| --- | --- |
| Domicilio global | Apagado (TURNOBOT_DOMICILIO_ENABLED=0 si no se configura) |
| Autorización por comercio | Apagada |
| Módulo por comercio | Apagado; la modalidad predeterminada es local |
| Domicilios guardados | Apagados; requieren identidad habilitada y consentimiento del cliente |
| Confirmación previa | Apagada; anticipación inicial de 1440 minutos y canal none |
| Avisos de visita operativa | Canales none |
| Listas de preparación | Apagadas; no se incluyen en avisos por defecto |
| Reservas grupales | Apagadas; el límite configurado por defecto es 5 |
| Visitas técnicas por servicio | Apagadas; tarifa inicial cero |
| Estimación de rutas | Apagada; proveedor disponible simulated |
| Tarifa avanzada por distancia | Apagada; respaldo inicial manual |

Los defaults se aplican en la base y se vuelven a comprobar en servidor. Los
avisos de confirmación previa no cancelan una reserva cuando el cliente no
responde. El estado de confirmación previa se conserva separado de Confirmada,
En camino y Llegó.

## Guía de activación

La activación exige tres pasos:

1. **Operación de la plataforma:** habilitar Domicilio en la configuración del
   proceso con TURNOBOT_DOMICILIO_ENABLED=1. Este valor no se cambia desde este
   repositorio ni se debe habilitar sin aprobación operativa.
2. **Superadmin:** abrir /superadmin/negocios/<business_id>/domicilio y conceder
   autorización. La revocación también apaga el módulo del comercio.
3. **Owner/admin del comercio:** en /admin/domicilio, activar el módulo,
   seleccionar la modalidad del comercio y las modalidades de sus servicios,
   configurar profesionales, recursos, horarios, márgenes, cobertura y tarifas.
   Las escrituras del panel requieren permiso y CSRF.

Las opciones avanzadas tienen dependencias adicionales:

- **Domicilios guardados:** identidad del comercio habilitada, cliente verificado
  y consentimiento para guardar. Se puede reservar sin guardarlo.
- **Confirmación previa:** Domicilio autorizado, identidad habilitada y
  preferencia explícita de canal/anticipación. whatsapp_manual no envía
  automáticamente mensajes.
- **Listas de preparación:** Domicilio activo y servicio domiciliario. Marcar
  casillas es opcional; su inclusión en avisos requiere una opción aparte.
- **Grupos y visitas técnicas:** requieren Domicilio autorizado y servicios
  habilitados en esa modalidad.
- **Estimación:** requiere Domicilio activo. Hoy solo está disponible la fuente
  simulada local.
- **Tarifa por distancia:** requiere estimación habilitada, zonas del mismo
  comercio y clave de cifrado para el origen privado.

## Migraciones

Aplicar siempre con los migradores del proyecto, en orden ascendente y sobre la
base objetivo autorizada. No editar migraciones ya aplicadas.

- SQLite: DOM-01 a DOM-08.2 ocupa migrations/053 a migrations/064.
- PostgreSQL: DOM-01 a DOM-08.2 ocupa migrations_pg/031 a migrations_pg/043.

Las bases anteriores conservan sus números previos; la numeración distinta
entre motores es intencional. La validación local debe cubrir una base limpia,
una actualización desde la última versión anterior y una segunda ejecución
idempotente.

## Agenda, reservas y avisos

El servidor valida modalidad, servicio, comercio, profesional, zona,
disponibilidad, traslado y precio. Los grupos reservan servicios consecutivos
con un profesional y no crean reservas parciales. Visitas técnicas, presupuestos
versionados y reservas de ejecución conservan sus reglas de identidad,
autorización e idempotencia.

La tarifa avanzada selecciona una sola base, fija o de zona. El adicional usa
centavos enteros:

    ceil(max(0, distance_meters - included_meters) * cents_per_km / 1000)

Se suma una vez a la base; el máximo, si es mayor que cero, limita el traslado
total. Al reprogramar, el servidor vuelve a cotizar y pide aceptación si cambia
el total. Sin distancia autorizada se usa el respaldo fijo/de zona elegido o se
detiene la cotización para revisión manual.

La estimación DOM-08.1 usa un proveedor simulado local, caché HMAC acotada por
comercio y vencimiento. simulated, datos ausentes, inválidos y fuentes no
permitidas no son facturables. No existe proveedor real de rutas, envío de
coordenadas a un tercero ni clave de API habilitada. En consecuencia, hoy la
tarifa avanzada solo puede mostrar el respaldo o pedir cotización manual en una
operación real; no produce un cargo por distancia.

Los avisos vencen y se revalidan antes del envío. Reprogramar o cancelar
invalida avisos previos. No hay pagos integrados en la aceptación de un
presupuesto técnico.

## Seguridad y privacidad

- Los servicios consultan y mutan datos usando business_id; las funciones de
  cuenta además vinculan el principal autenticado, cliente y turno.
- Las escrituras administrativas requieren owner/admin y CSRF. Las operaciones
  de cliente requieren la sesión/identidad verificada y los mecanismos CSRF
  existentes.
- Los domicilios guardados y snapshots de ubicación se cifran. La configuración
  del origen de rutas se cifra con el mecanismo de Domicilio. La caché de rutas
  no usa coordenadas legibles como clave.
- La política de salida de IA ahora es global. El router valida una intención
  pública estructurada y una instrucción/configuración fija antes de proveedor,
  reintento o fallback. Rechaza historia, contexto comercial libre, campos de
  herramientas y cualquier carga no incluida en la lista permitida.
- El chat público habitual responde localmente, con Domicilio activo o inactivo.
  Servicios, precios y horarios se consultan localmente; reservas, cambios,
  cancelaciones, cobertura y cotización permanecen en flujos locales o
  autenticados. Las consultas ambiguas reciben una guía local y el texto no se
  reenvía a IA.
- El riesgo residual es que los filtros locales no identifican perfectamente
  cada dirección arbitraria y texto libre puede llegar a procesamiento local o
  retención según el camino de la aplicación. Las pruebas acreditan que no se
  transmite a proveedores IA, no que el chat libre sea un canal privado.
- No se habilitaron proveedores externos ni comunicaciones reales durante esta
  validación.

## Desactivación funcional

Para detener el uso de Domicilio sin borrar datos:

1. El owner/admin desactiva el módulo en /admin/domicilio.
2. El superadmin puede revocar autorización desde
   /superadmin/negocios/<business_id>/domicilio; eso también deja el módulo
   apagado.
3. La operación de plataforma puede apagar la compuerta global del proceso.
4. Antes de reabrir, verificar avisos encolados, estado de trabajadores y
   modalidad local del comercio.

Para una desactivación parcial, apagar por separado confirmación, listas,
grupos, visitas técnicas, estimación y tarifa avanzada. La desactivación no
borra domicilios cifrados, snapshots, presupuestos ni historial. Su retención y
eventual eliminación deben seguir la política de datos aprobada.

## Riesgos y requisitos pendientes para producción

- No se ha habilitado ni evaluado un proveedor externo de rutas. Antes de
  hacerlo se requiere autorización explícita del comercio, información y
  tratamiento informado al cliente, minimización de datos, timeout, contrato y
  pruebas del proveedor. No enviar nombres, teléfonos, presupuestos ni notas
  privadas.
- La precisión de una ruta simulada no representa distancia vial; nunca debe
  usarse para cobro o promesa de horario.
- El chat libre perdió respuestas generativas; esto reduce flexibilidad, pero
  conserva respuestas locales de catálogo, precios, horarios y rutas de reserva.
- La validación local no sustituye la ejecución integral autorizada de GitHub
  Actions en Linux/Python 3.12 ni la revisión de la salida del workflow.
- Antes de un piloto: revisar gestión y rotación de DOMICILIO_LOCATION_KEY,
  restauración de respaldos, entregabilidad de correo, expiración/reintento de
  avisos, identidad/OTP, auditoría, zona horaria, disponibilidad y soporte
  manual.
- No se enviaron mensajes, no se hicieron cobros y no se probaron bases reales.

## Checklist para piloto

- [ ] CI integral autorizado y verde en Linux con tests/ y tests_pg/.
- [ ] PostgreSQL limpio y actualización desde versión anterior aprobados;
      segunda aplicación de migraciones sin cambios pendientes.
- [ ] Flujos de comercio, servicio, profesional, agenda, márgenes y tarifa
      revisados por el owner/admin.
- [ ] Reserva local y domiciliaria, reprogramación, cancelación, grupo y visita
      técnica comprobados con datos descartables.
- [ ] Autorización, identidad/OTP, CSRF, aislamiento entre clientes/comercios,
      cifrado y privacidad de IA revisados.
- [ ] Cliente entiende el precio, el respaldo aplicado y el estado manual de
      confirmación/avisos.
- [ ] Pruebas visuales móviles/escritorio y accesibilidad focal aprobadas.
- [ ] Claves de cifrado gestionadas fuera del repositorio y procedimiento de
      recuperación documentado.
- [ ] Mensajería real y eventual proveedor de rutas autorizados y probados por
      separado antes de activarlos.

## Preparación de integración

El árbol mezcla archivos específicos de Domicilio con puntos de integración.
Entre los archivos DOM directos están routes/domicilio*.py,
services/domicilio*.py, migrations/053–064, migrations_pg/031–043,
templates/domicilio*.html, static/domicilio.css, docs/DOM*.md y sus pruebas
tests/test_domicilio*.py, tests/test_dom*.py, tests/visual/test_dom*.py y
tests_pg/test_dom*.py.

Los cambios DOM que cruzan módulos existentes incluyen services/appointments.py,
services/appointment_changes.py, services/calendar_availability.py,
services/ai.py, services/ai_data_boundary.py, services/queue_worker.py,
routes/public.py, routes/public_api.py, routes/customer_identity.py,
routes/register_*.py, static/landing.js, static/customer_identity.*,
templates/reservar_wizard.html, templates/gestionar_turno.html y pruebas de
esas integraciones. database/migration_window.py y tests_pg/test_schema_live.py
también contienen cambios de compatibilidad/esquema de DOM.

El diff local de .gitignore solo agrega /turnobot.db, un ignore local que se
preserva. El repositorio no tiene commits que permitan atribuir cronología
adicional; los worktrees enlistados en git worktree list son worktrees
existentes y quedan fuera de este cierre. Los directorios .tmp-* no se
limpiaron; dos estaban bloqueados con Acceso denegado.

## Comprobaciones para CI

1. Ejecutar el workflow integral autorizado en GitHub Actions sobre la rama/SHA
   que se publique; debe incluir tests/ y tests_pg/ en Linux con Python 3.12.
2. Confirmar conteos reales de passed/failed/skipped/errores sin sumar corridas
   parciales.
3. Revisar migraciones desde esquema limpio y desde esquema anterior con datos
   descartables, y reejecución idempotente.
4. Confirmar que MyPy incluya todos los archivos Python DOM modificados.
5. Ejecutar visuales móviles/escritorio; verificar desbordes, CSRF y controles
   de activación.
6. Verificar que no se envíen comunicaciones reales ni se haga acceso a
   producción durante la suite.

CI queda pendiente de publicación autorizada. No se creó commit ni se disparó
ningún workflow.

## Evidencia local de este cierre

Los resultados siguientes son corridas locales focales, no una suite integral
de CI:

| Comprobación | Resultado |
| --- | --- |
| SQLite e integración DOM, incluyendo visuales focales | 122 passed, 9 skipped, 0 failed; 238.40 s; exit 0. Los 9 skips son variantes PG omitidas porque `TURNOBOT_PG_URL` se quitó solo del proceso de pytest. |
| PostgreSQL descartable propio, regresión seleccionada DOM-05 a DOM-08.2 | 18 passed, 0 skipped, 0 failed; 160.69 s; exit 0. Cluster verificado en `127.0.0.1:64318`, con `data_directory` dentro de `%TEMP%`; `pg_ctl stop -m fast -w` exit 0 y el puerto dejó de escuchar. |
| SQLite migraciones limpias, actualización e idempotencia | Esquema limpio y actualización desde 63 hasta 64; segunda ejecución quedó en 64, `schema_migrations` en 64 y configuración previa conservada; exit 0. |
| PostgreSQL migración DOM-08.2 limpia/actualización/idempotencia | DOM-08.2 focal: 2 passed; la migración 43 aplicada una vez sobre 42, segunda ejecución sin migraciones pendientes y fila de comercio conservada; exit 0. Esa prueba también está incluida en la regresión PG de 18 pruebas. |
| Ruff check | `python -m ruff check .`: exit 0, “All checks passed”; emitió dos advertencias de acceso denegado al recorrer temporales bloqueados, que se dejaron intactos. |
| Ruff format | `python -m ruff format --check` sobre los seis archivos Python focales DOM-08.2: exit 0, ya formateados. |
| MyPy | `python -m mypy`: exit 0, 206 source files, sin issues. |
| JavaScript | `node --check static/landing.js` y `node --check static/customer_identity.js`: ambos exit 0. |
| Diff | `git diff --check`: exit 0. La comprobación de whitespace del documento nuevo también encontró 0 líneas con whitespace final. |

Una primera invocación exploratoria del grupo SQLite heredó un
`TURNOBOT_PG_URL` de la sesión y sus fixtures PG dieron timeout al puerto
configurado; no se estableció conexión. Se repitió el grupo con esa variable
eliminada solo dentro del proceso de prueba, dando los conteos anteriores.
No se usó esa URL para apuntar a otra base. Dos directorios temporales
preexistentes permanecen inaccesibles con `Permission denied`; no se intentó
cambiar permisos ni eliminarlos.

## Dictamen

La evidencia disponible respalda **GO LOCAL** para continuar la revisión e
integración local. El dictamen de publicación sigue **NO-GO / pendiente** hasta
CI integral autorizado y aprobación operativa de un piloto. No se autoriza
producción mediante este documento.
