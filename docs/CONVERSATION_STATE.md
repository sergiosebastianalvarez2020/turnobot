# Continuidad conversacional con estado local

Esta ampliación de la PR #91 conserva el límite de datos de Calendar. El historial
visual no se restaura como contexto del modelo. La continuidad de las gestiones
de turnos se implementa con una máquina de estados local y persistente.

## Identidad y almacenamiento

`conversation_flow_state` se agrega mediante `040_conversation_flow_state.sql`
(SQLite) y `018_conversation_flow_state.sql` (PostgreSQL). La clave es
`(business_id, session_id)`, con una FK compuesta a `conversation_sessions`.
El identificador se resuelve con el token opaco de visitante guardado en la
cookie firmada de Flask para ese comercio. No se acepta un ID de sesión, estado,
marca de privacidad ni token de conversación enviado en el JSON del navegador.
Un teléfono declarado tampoco selecciona la memoria de otro visitante.

Las columnas son explícitas: intención, servicio y recurso locales por ID,
paso pendiente, fecha y hora locales, revisión y vencimiento. No hay un resumen
libre, mensajes crudos, listas de eventos/intervalos ni credenciales en esa tabla.
Los datos de servicio/recurso se cotejan con el catálogo activo del comercio
en cada turno. Un recurso desactivado exige una nueva selección explícita.

El estado se lee de la base en cada petición, no de memoria del proceso. Las
escrituras usan comparación de revisión; una petición obsoleta no sobrescribe
las elecciones de otra. Ante conflicto se devuelve una indicación local de
continuar o abrir el selector. Los errores de almacenamiento no se derivan a IA;
se conserva el token de una sesión recién creada incluso si falla su primer
guardado. Los logs de ese fallo solo incluyen el tipo de excepción.

## Conversaciones soportadas

| Gestión | Ejemplo de mensajes y continuación |
| --- | --- |
| Reservar | «Quiero reservar» → servicio → recurso → fecha → horario → formulario nativo con las selecciones conservadas. «Confirmar» en el chat no crea una reserva. |
| Disponibilidad | «Quiero consultar disponibilidad» → servicio → recurso → fecha. Los horarios se calculan y formatean localmente. Se puede indicar otra fecha u horario; elegir horario inicia la preparación de una reserva. |
| Consultar turnos propios | «Quiero consultar mis turnos» → enlace/código de gestión o botón Mis turnos. No se revelan reservas por declarar nombre/teléfono. |
| Reprogramar/cancelar | Intención → solicitar enlace de gestión → validar el enlace contra comercio, ID y token → formulario nativo autorizado para revisar y confirmar. Un token inválido no devuelve un enlace accionable ni modifica datos. |

Se admiten nombres exactos o números de las opciones enumeradas. Las fechas son
`AAAA-MM-DD`, `DD/MM/AAAA`, «hoy», «mañana» y «pasado mañana», según la zona del
negocio. Las horas se indican como `HH:MM`. «Cambiar servicio», «cambiar recurso»
y «empezar de nuevo» reinician las selecciones correspondientes. «Salir» cierra
la gestión local sin cambiar la sesión; después se pueden hacer consultas
generales a la IA. La respuesta inicial explica ese comando.

«El primero», respuestas ambiguas y datos incompletos no seleccionan un horario
por inferencia. Se conserva la intención y se ofrece el selector nativo. Una
fecha, hora o recurso inválidos no dan autorización para reservar. El selector
recibe el servicio, recurso y fecha ya elegidos, y la hora cuando está verificada.

## Límite respecto de modelos externos

`/chat` resuelve el flujo local antes de llamar a `ask_ai`. Mientras hay una
gestión activa, también las respuestas parciales, ambiguas, enlaces de gestión,
fechas y horas se consumen localmente. Pegar directamente un enlace de gestión
reconocible inicia ese flujo sin enviar el enlace al modelo.

Ninguna columna de la nueva tabla ni las respuestas del flujo se agregan a
instrucciones, herramientas o contexto de IA. El estado no se serializa en
payloads de Gemini, Groq, OpenRouter o Cerebras. Se mantienen la exclusión del
historial de ambos roles y el rechazo de resultados de agenda en el router de
la primera versión de #91, incluyendo reintentos y fallbacks.

El historial de pantalla puede mostrar respuestas locales para recuperar la
conversación visual. Se registra un estado local de la respuesta, sin guardar
el mensaje de entrada ni los enlaces/tokens de gestión en ese historial. No se
usa ese historial para reconstruir memoria ni para alimentar modelos. La
cookie solo conserva el token opaco; las elecciones viven en la base.

## Confirmación nativa y autorización

La selección de horario se vuelve a consultar con `get_available_times`, con el
recurso correcto. La caché híbrida vencida, desconectada o incompatible no
autoriza un horario. Presentar una selección tampoco la bloquea ni la reserva.

La creación final sigue pasando por el formulario nativo, sus controles de
contacto, CSRF, verificación cuando corresponda, protección contra abuso y la
validación transaccional de `create_appointment`. Reprogramación y cancelación
siguen exigiendo el token de gestión y el comercio correcto; el estado del chat
no sustituye esa autorización. La validación de disponibilidad sigue vigente
en `reschedule_appointment`. Cancelar un turno de TurnoBot no elimina los
intervalos ocupados externos de Google.

Solo después de un éxito nativo se intenta cerrar la memoria de la gestión en
la misma sesión y comercio. Un fallo de limpieza de memoria no revierte ni
repite una reserva ya confirmada. Un error de token o disponibilidad conserva
el flujo para reintentar por el canal nativo.

## Límites y pendientes

- El modelo sigue sin memoria libre de conversaciones. La continuidad recuperada
  corresponde a las gestiones estructuradas de turnos, no a recordar cualquier
  charla anterior. Durante una gestión activa, «salir» permite cambiar a una
  consulta general sin perder la sesión. No se interpretan expresiones abiertas
  como «el jueves de la otra semana» o «el de antes» como autorización.
- Reservar, reprogramar y cancelar no se ejecutan por un «sí» ambiguo del chat.
  La confirmación se hace en el formulario/selector nativo.
- Los tokens de gestión no se guardan en el estado ni en el transcript local.
  Tras recargar puede ser necesario volver a presentar el enlace o usar Mis
  turnos; la intención y los demás pasos locales siguen conservados.
- El estado tiene un vencimiento operativo deslizante de 1.800 segundos. Al
  retomar uno vencido se limpian selecciones y se vuelve a preguntar, conservando
  la sesión. No hay un job de purga de filas: vencer no equivale a borrar de la
  base, historiales o respaldos. Los éxitos nativos y «salir» limpian selecciones.
  La retención/supresión integral sigue pendiente de definir y verificar.
- Las fechas y horas de esta memoria son datos locales, no cifrados mediante
  el mecanismo de tokens OAuth. Los controles de infraestructura, acceso a base
  y respaldos conservan los pendientes de la auditoría de #91.
- Borrar/rotar la cookie o la clave de sesión puede impedir recuperar una sesión
  anónima. La concurrencia entre peticiones con una sesión ya establecida se
  protege con revisiones; no se promete coordinar dos primeras peticiones sin
  cookie de visitante todavía.
- Fuera de una gestión activa se sigue enviando el mensaje actual a la IA.
  No se garantiza detectar datos de Calendar copiados manualmente en ese
  mensaje o en conocimiento del negocio. No se declara cumplimiento de Limited
  Use ni se acredita eliminación de transferencias hechas por versiones previas.

No se realizó merge, despliegue ni migración de producción. El despliegue futuro
necesita aplicar las migraciones nuevas por el procedimiento habitual autorizado.
La PR #90 continúa en borrador y su texto debe revisarse antes de publicar.

## Evidencia de validación

Las historias se derivaron del pedido de continuidad, sin un plan externo.
Los checkpoints RED/GREEN de esta ampliación conservan pruebas que fallaban
antes de cada corrección: pérdida de continuidad; selección nativa vacía;
identidad por teléfono y enlace pegado; cierre tras confirmación; recurso
desactivado y fallo de almacenamiento. No se reescribieron esos commits.

`tests/test_conversation_flow.py` usa datos sintéticos y está parametrizada para
SQLite y PostgreSQL. Cubre sesiones/comercios, marcas falsificadas, caducidad,
revisión obsoleta, tokens, CSRF, caché vencida y operaciones nativas. Captura
solicitudes HTTP/SDK de los cuatro proveedores, con reintentos y fallback, antes
y después de una gestión de varios mensajes, sin reenviar estado ni historial.

`tests/visual/test_conversation_flow_browser.py` ejecuta Chromium a 390 y 1440
píxeles: conversa, recarga, continúa y abre el formulario nativo con las elecciones
preservadas. Los fixtures bloquean servicios externos y no envían notificaciones
reales. Las pruebas originales de aislamiento de Calendar se conservan.

La evidencia local y la CI integral final, con rama, SHA y recuentos separados,
se registran en la PR #91. Los resultados parciales locales no se suman como una
ejecución integral; PostgreSQL y la suite completa se validan en GitHub Actions.

Validaciones locales realizadas:

```text
PYTHON_DOTENV_DISABLED=1 python -m pytest tests/test_conversation_flow.py tests/test_calendar_ai_isolation.py tests/test_chat_recovery.py tests/test_migration_window.py -k "not postgresql" --basetemp=out/conversation-release -o addopts='' -p no:cacheprovider -q --tb=short --cov=services.conversation_flow --cov=services.conversation_flow_store --cov-report=term-missing
81 passed, 22 deselected (variantes PostgreSQL), 0 fallos/errores
conversation_flow.py: 94%; conversation_flow_store.py: 100%; combinado: 95%

python -m pytest tests/visual/test_conversation_flow_browser.py tests/visual/test_calendar_chat_boundary.py --basetemp=out/conversation-visual-release -o addopts='' -p no:cacheprovider -q --tb=short
4 passed, 0 fallos/errores/omisiones
```

Ruff check y formato: los nueve Python modificados en esta ampliación aprobados.
MyPy: 77 archivos configurados, incluidos esos nueve. Se comprueban los cuerpos
del código nuevo de flujo/almacenamiento y las anotaciones de los nuevos helpers
de rutas, además del alcance reforzado previo de #91. No se afirma tipado estricto
de todos los módulos anteriores; sus límites constan en la auditoría anterior.

Una selección local más amplia incluyó grupos antiguos que requieren PostgreSQL
y fue interrumpida al acumular omisiones, sin presentarla como aprobada. La CI
integral es la evidencia final para esas variantes y la suite completa.

La primera CI de esta ampliación (`2f1023c`, run `51964695850`) registró 224
aprobadas y una fallida en `tests_pg`, sin omisiones ni errores: el inventario
cerrado de tablas no incluía aún `conversation_flow_state`. Se actualizó el
contrato y se añadió una comprobación explícita de columnas, PK y FK compuestas.
Esa ejecución fallida no se presenta como validación integral aprobada.
