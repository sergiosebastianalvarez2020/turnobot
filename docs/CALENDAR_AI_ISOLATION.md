# Aislamiento de Calendar respecto de IA externa

Propuesta en rama independiente desde `origin/main` (`08fb147`). La PR #90 de
privacidad se conserva en borrador y no se modifica en esta rama. No se opera
Google Cloud, AWS ni producción; no se hace merge ni deploy.

## Flujos revisados y cambios

`services/google_calendar_hybrid.py` consulta campos parciales de eventos del
calendario principal y publica intervalos combinados en `google_calendar_busy`.
`calendar_availability.py` los usa localmente; `appointments.py` filtra horarios
y vuelve a validar dentro de la transacción al crear o reprogramar. Esas
validaciones permanecen intactas, incluyendo el bloqueo ante caché vencida,
pausa, desconexión o cambio de generación. Un recurso distinto del configurado
no hereda sus ocupaciones. Cancelar una reserva no borra ocupaciones externas.

Antes, `services/ai.py` enviaba el resultado de `consultar_disponibilidad` a los
modelos como `function_response`; una búsqueda no vacía de turnos también volvía
al modelo. Además, `static/app.js` incorporaba resúmenes de disponibilidad local
al historial que enviaba a `/chat`. El historial recuperado del servidor podía
contener datos de turnos y mensajes locales de versiones anteriores.

Ahora:

- Disponibilidad y búsquedas de turnos se formatean localmente y terminan la
  iteración sin una segunda llamada al modelo. Éxito, vacío, error y caché
  vencida usan el mismo límite. Reserva, reprogramación y cancelación siguen
  respondiendo localmente, incluso cuando falta el token de gestión.
- El selector nativo existente sigue consultando la API local. Ningún resultado
  local se usa para construir instrucciones, contexto ni resultados de modelo.
- El navegador manda solamente el mensaje actual a `/chat`. El historial visual
  y el recuperado siguen disponibles en pantalla.
- `build_contents` descarta todo el historial recibido, de ambos roles y para
  todos los negocios. No confía en marcas del cliente ni en si Calendar sigue
  conectado: desconectar o cambiar a modalidad básica no vuelve seguro un
  historial antiguo. La validación HTTP del formato histórico se conserva para
  clientes anteriores, pero ese campo no se envía a IA.
- El router rechaza resultados de herramientas de agenda o de procedencia
  desconocida antes de resolver proveedores o credenciales. Solo permite
  respuestas de `consultar_recursos` y `solicitar_atencion_humana`. Así el rechazo
  también precede a reintentos y fallbacks. No registra el contenido rechazado.
- La IA sigue respondiendo consultas actuales y usando las herramientas
  permitidas. Se corrige la lectura de respuestas de texto de los adaptadores
  compatibles con OpenAI, cuyos fragmentos de texto no tienen `function_call`.

El modelo no recibe mensajes de turnos anteriores, aunque se vean en pantalla.
La continuidad de las gestiones se recupera mediante estado estructurado local
del servidor, descrito en [CONVERSATION_STATE.md](CONVERSATION_STATE.md).
El selector/formulario nativo y Mis turnos siguen confirmando las operaciones.
No se elimina la validación final ni el token de gestión.

## Desconexión, eliminación y conservación auditadas

| Acción o dato | Comportamiento observado en el código |
| --- | --- |
| Desconectar | `disconnect_google_calendar` elimina la conexión y tokens del negocio. Los triggers de SQLite y PostgreSQL eliminan los intervalos ocupados e invalidan el estado híbrido. |
| Otros negocios | Las operaciones usan `business_id`; no se elimina la conexión de otro negocio. |
| Modalidad básica | `configure_calendar_mode` elimina configuración híbrida e intervalos locales. |
| Caché vencida | Se deja de usar para disponibilidad, pero no se borra por el solo paso del tiempo. La actualización reemplaza la copia. |
| Pausar | Conserva credenciales y copia; no constituye supresión. |
| Outbox e identificadores de eventos | La desconexión no los elimina. No se encontró una limpieza integral periódica de estas referencias. |
| Reservas y conversaciones | Se conservan independientemente de desconectar. El historial queda excluido de IA, no borrado. |
| Eventos remotos | Desconectar no los elimina. Las cancelaciones normales sincronizan sus eventos propios mientras la conexión está disponible. |
| Revocación OAuth | No hay llamada automática al endpoint de revocación. El usuario debe quitar acceso en las conexiones de su Cuenta de Google. |
| Operación en curso | Una solicitud a Google ya iniciada puede finalizar después de desconectar; las publicaciones locales de snapshots se comprueban contra generación/revisión. |
| Respaldos y logs | Pueden conservar datos y referencias. No se implementa en esta rama supresión de respaldos, de registros ni de copias en proveedores. |

Fuentes: `services/google_calendar.py`, `services/google_calendar_outbox.py`,
`services/google_calendar_hybrid.py`, `services/calendar_hybrid_settings.py`,
`services/calendar_availability.py`, `services/appointments.py`,
`services/conversations.py`, `routes/public_api.py`,
`migrations/039_google_calendar_hybrid.sql` y
`migrations_pg/017_google_calendar_hybrid.sql`.

## Pendientes reales para revisar Limited Use

Esta corrección cierra las rutas automáticas identificadas en el código revisado;
no constituye una declaración de cumplimiento ni una verificación OAuth aprobada.

1. Revisar el texto final de #90 tras revisar e integrar esta corrección. Completar
   responsable y contacto, destinatarios activos, transferencias y derechos.
2. Definir conservación y un procedimiento verificable de supresión de tokens,
   intervalos, referencias de eventos, outbox, logs, conversaciones y respaldos.
   No inventar un plazo uniforme ni equiparar desconexión a borrado completo.
3. Confirmar accesos humanos, permisos de infraestructura, configuración de claves,
   TLS y respaldos en el entorno real. No se auditaron producción ni contratos.
4. Evaluar datos que pudieron haber sido enviados a proveedores por versiones
   anteriores y el procedimiento de eliminación con esos proveedores. No se
   puede deshacer ni demostrar el borrado de transferencias previas con este PR.
5. El mensaje actual escrito por la persona sigue llegando a la IA. No se analiza
   ni se garantiza detectar si alguien copia manualmente datos de su calendario
   en ese mensaje o en el conocimiento del negocio. No reintroducir datos de
   Calendar mediante importaciones manuales, prompts o futuras herramientas.
6. Mantener pruebas del límite al agregar herramientas o proveedores. Las
   llamadas de prueba de proveedor en superadmin usan un texto fijo sin agenda;
   el asistente de estadísticas de agenda calcula sobre reservas de TurnoBot,
   sin leer `google_calendar_busy`. No se encontró exportación publicitaria de
   Calendar en el código revisado; esto no prueba prácticas externas al repo.
7. Confirmar dominio, identidad/nombre OAuth, scopes solicitados, URL de política
   idéntica en portada y consentimiento, y preparar el video del flujo real.
   No se modificó la configuración de Google ni se solicitó verificación.

Referencias consultadas:

- [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy)
- [Guía de requisitos de verificación](https://support.google.com/cloud/answer/13464321)

## Evidencia de pruebas y TDD

Historias derivadas del pedido: consultar disponibilidad híbrida sin exportarla;
reservar, mover y cancelar con validación local; conversar después sin reenviar
historial; conservar IA para otras consultas; desconectar con límites explícitos.

- RED: `tests/test_calendar_ai_isolation.py`, 13 casos fallaron antes del cambio.
  Los casos directos muestran `function_response` con horarios y los de Gemini
  muestran la llamada adicional. Los compatibles también alcanzaban una rama
  de texto con un defecto preexistente, reproducido separadamente.
- GREEN inicial: los mismos 13 casos pasaron tras cerrar el flujo y el historial.
- RED de disponibilidad de IA: 3 proveedores compatibles fallaron con
  `AttributeError: '_TextPart' object has no attribute 'function_call'`;
  Gemini pasó. GREEN: los 4 proveedores respondieron texto.
- Regresión posterior: 172 pruebas de aislamiento/proveedores pasaron. Se ajustó
  la prueba de error de router para usar `consultar_recursos`, porque una búsqueda
  de turnos ya no debe llegar a esa segunda llamada.
- Datos reales de prueba siempre sintéticos. No se usan cuotas de IA, correo,
  WhatsApp ni cuentas de Google reales. Los adaptadores se ejercitan hasta el
  límite HTTP/SDK con respuestas simuladas.

| Garantía | Prueba |
| --- | --- |
| Payloads de los cuatro proveedores, dos negocios | `tests/test_calendar_ai_isolation.py` |
| Reintentos y cadena completa de fallback sin historial | `tests/test_calendar_ai_isolation.py` |
| Router rechaza resultados locales antes de elegir proveedor | `tests/test_calendar_ai_isolation.py` |
| Caché, recursos, reservas, reprogramación, cancelación y desconexión | `tests/test_google_calendar_hybrid.py`, parametrizada SQLite/PostgreSQL |
| Historial recuperado y selector nativo no se envían al chat | `tests/visual/test_calendar_chat_boundary.py`, móvil y escritorio |

La validación integral corresponde al workflow Tests de la nueva PR en Linux,
Python 3.12 y PostgreSQL. El enlace, SHA y recuentos definitivos se registran en
la PR. Las ejecuciones parciales locales no se suman como una suite integral.

Validación local definitiva:

```text
PYTHON_DOTENV_DISABLED=1 python -m pytest tests/test_calendar_ai_isolation.py tests/test_ai_stage3.py tests/test_ai_openai_compatible.py tests/test_google_calendar_hybrid.py -k "not postgresql" --basetemp=.test-tmp-calendar-final -o addopts='' -p no:cacheprovider -q --tb=short
197 passed, 9 deselected (variantes PostgreSQL destinadas a CI), 0 fallos/errores

python -m pytest tests/visual/test_calendar_chat_boundary.py -o addopts='' -p no:cacheprovider -q --tb=short
2 passed, 0 fallos/errores/omisiones

python -m pytest tests/test_calendar_ai_isolation.py -o addopts='' -p no:cacheprovider -q --cov=services.ai_data_boundary --cov-report=term-missing
32 passed; services/ai_data_boundary.py: 100% (13 sentencias, 0 sin cubrir)
```

Ruff check y formato: los 8 Python modificados aprobados. MyPy configurado:
71 archivos aprobados, incluidos esos 8. Se habilitó `check_untyped_defs` para
los tres módulos de producción modificados, la nueva suite de aislamiento,
la suite híbrida y la nueva prueba visual. Los tests anteriores `test_ai_stage3.py`
y `test_observability.py` mantienen la comprobación incremental sin esa opción.

La primera CI del aislamiento (`90dde31`) detectó tres expectativas anteriores
en `test_observability.py`: exigían una segunda llamada al modelo después de una
consulta de disponibilidad o de detectar un token faltante. Se actualizaron
para exigir respuesta local, una sola llamada y ausencia de confirmaciones
falsas. La regresión focal definitiva ejecutó:

```text
python -m pytest tests/test_calendar_ai_isolation.py tests/test_observability.py -o addopts='' -p no:cacheprovider -q --tb=short
112 passed, 0 fallos/errores/omisiones
```

Esa CI fallida registró 3027 aprobadas, 3 fallidas, 9 omitidas y 129 subtests
aprobados en la suite general; no se presenta como integral aprobada. La CI
definitiva se vuelve a ejecutar con las expectativas corregidas.

Una exploración con `--check-untyped-defs` global sobre siete targets produjo
34 diagnósticos al extender el análisis a dependencias y pruebas anteriores.
Se corrigieron los de los módulos nuevos/modificados incluidos en el alcance
reforzado. No se presenta esa exploración como aprobada ni se amplía la tarea
a tipar todo el repositorio. Ejemplos de límites fuera del alcance reforzado:

```text
services/appointments.py:1455: error: Need type annotation for "counts" (hint: "counts: dict[<type>, <type>] = ...") [var-annotated]
services/loyalty.py:426: error: Need type annotation for "grouped" (hint: "grouped: dict[<type>, <type>] = ...") [var-annotated]
services/platform.py:296: error: Incompatible types in assignment (expression has type "None", variable has type "str") [assignment]
services/knowledge.py:84: error: Incompatible types in assignment (expression has type "tuple[Any, Any, Any]", variable has type "tuple[Any, Any, Any, Any]") [assignment]
services/google_calendar_hybrid.py:35: error: Need type annotation for "merged" (hint: "merged: list[<type>] = ...") [var-annotated]
tests/test_ai_stage3.py:184: error: Value of type "ProviderError | None" is not indexable [index]
```

Los primeros intentos locales de fixtures encontraron permisos en el directorio
temporal compartido de pytest y un 500 en un servidor visual aislado. Se usó un
`basetemp` propio y la prueba visual sirve las rutas reales con el cliente Flask
aislado a Chromium, sin depender de ese servidor ni de servicios externos.
