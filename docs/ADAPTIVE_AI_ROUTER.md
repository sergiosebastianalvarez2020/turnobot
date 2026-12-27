# A-15: selección adaptativa y monitoreo de IA

## Arquitectura

`services/ai_router.py` conserva el límite de privacidad antes de elegir un
proveedor. Delega la selección en `ai_adaptive.py`, la política pura en
`ai_adaptive_policy.py` y las reservas, circuitos e incidentes en
`ai_adaptive_store.py`. Los adaptadores existentes siguen normalizando texto y
herramientas; no se incorpora otro proveedor ni otra IA para decidir.

`ai_request_budget.py` comparte un deadline monotónico mediante ContextVar entre
`ask_ai`, el router, adaptadores e iteraciones de herramientas. La reserva web y
el flujo determinista de conversación siguen siendo independientes de las
métricas. Un fallo del monitor conserva el fallback anterior; una escritura de
métricas fallida no repite una generación que ya respondió correctamente.

Las siete tablas nuevas comparten SQLite/PostgreSQL. No contienen prompts,
conversaciones, respuestas, nombres, teléfonos ni claves. El comercio se identifica
por su ID interno. Los alcances son hashes del proveedor, modelo efectivo y
credencial/grupo de cuota. Las claves continúan cifradas en la infraestructura
existente y sólo se resuelven en memoria.

## Selección y transición inicial

Prioridad inicial: Groq `openai/gpt-oss-120b`, Gemini
`gemini-3.5-flash-lite`, OpenRouter y Cerebras. Se conserva el modelo de OpenRouter
configurado; si falta, el adaptador usa `openrouter/free`. La compatibilidad de su
protocolo se prueba con transporte simulado; la disponibilidad real del modelo
configurado debe comprobarse con una sonda explícita antes del despliegue.

Se reemplaza exclusivamente el valor obsoleto `gemini-3.5-flash`. Se preservan
otros modelos y variables de entorno. Sólo se reordena automáticamente la pareja
de prioridades históricas Gemini=1/Groq=2 si también coincide con sus modelos
predeterminados; las prioridades personalizadas permanecen. Si ese patrón no
coincide, el operador puede establecer la prioridad desde el panel.

Gemini 3.6, 3.8 y Helium se excluyen inicialmente. Registrar un modelo nuevo lo
deja deshabilitado, sin autorización y sin aprobación. Habilitarlo requiere una
decisión expresa del superadmin. No se activa facturación ni se cambia el SDK.

Se excluyen modelos deshabilitados, no autorizados, sin credencial resoluble,
incompatibles con herramientas y con suspensión/cuota confirmada vigente. La
política de datos de Calendar se aplica antes de cualquier fallback: datos de
agenda y resultados locales no se reenvían a la IA. Habilitar un modelo no amplía
ese permiso. Las condiciones del plan gratuito deben revisarse antes de aprobar
un nuevo modelo; esta funcionalidad no autoriza otros tratamientos de datos.

## Fórmula y estabilidad

Por cada muestra terminada en la ventana (inicialmente una hora):

`w = exp(-ln(2) × antigüedad / vida_media)`; vida media inicial: 600 segundos.

Se obtienen proporciones ponderadas de éxito y protocolo de herramientas y media
ponderada de latencia. p50/p95 usan el rango más cercano sobre las latencias de
la ventana. Un rechazo de negocio no se considera fallo del proveedor. Los
errores internos y solicitudes inválidas se excluyen del scoring.

`puntos = 100 × Σ(peso × valor_normalizado) / Σ(pesos)`

| Factor | Peso inicial | Valor normalizado |
| --- | ---: | --- |
| Éxito | 35 | Proporción ponderada de respuestas válidas |
| Velocidad | 25 | `max(0, 1 − media / timeout_individual)` |
| Herramientas | 20 | Proporción de respuestas de herramientas con protocolo válido |
| Cuota | 15 | Fracción RPD interna restante, acotada a 0..1 |
| Costo | 5 | `1 / (1 + precio_salida_USD_por_millón)` |

Un valor desconocido vale 0,5. Éxito, herramientas y velocidad requieren cinco
muestras iniciales. Sin muestras suficientes se usa prioridad; el modo manual
siempre usa prioridad. La histéresis inicial es de cinco puntos respecto del último
alcance seleccionado. Los fallos recientes reducen gradualmente la puntuación;
los éxitos y el envejecimiento de fallos permiten recuperarla.

La reevaluación automática concede como máximo un turno compartido cada cinco
minutos a la alternativa menos recientemente utilizada, usando una solicitud
normal. No duplica tráfico ni genera consultas de comparación. Un circuito vencido
tiene preferencia para su única comprobación de recuperación. La reevaluación
manual libera histéresis, sin levantar suspensiones ni omitir cuotas.

## Presupuesto, efectos e incertidumbre

El presupuesto global es **30 segundos**, no editable. Cada intento recibe
`min(timeout_individual, tiempo_restante)`; inicialmente siete segundos. Los SDK
reciben un intento y no multiplican reintentos. Sólo después de recorrer las
alternativas se admite un segundo intento por error transitorio/timeout, si queda
presupuesto. No se repite por credenciales, cuota o solicitud inválida.

No se inicia otra llamada ni herramienta sin tiempo restante; una respuesta
posterior al deadline no se acredita ni ejecuta. Se conserva la clave de
idempotencia y el tratamiento terminal de reservas, cancelaciones y
reprogramaciones, incluso ante resultado incierto. No se reenvían resultados de
Calendar al cambiar de proveedor. La contingencia pública incluye la acción
`booking_action` a la reserva tradicional del comercio.

El deadline es cooperativo: limita los tiempos entregados al transporte y las
decisiones posteriores. No mata transacciones de reservas ni un SDK/OS que ignore
su timeout. No representa una garantía de tiempo real frente a una operación
externa no interrumpible. Un resultado de mutación incierto exige reconciliar su
estado y nunca se vuelve a ejecutar por fallback. Se limita a 16 la caché de
clientes Gemini con distintos timeouts y se invalidan todas las variantes al
rotar una credencial.

## Circuitos, cuotas y persistencia

Tres fallos transitorios consecutivos abren el circuito por 300 segundos; aperturas
posteriores duplican la espera hasta 3600 segundos. Estados: CLOSED, OPEN,
HALF_OPEN y SUSPENDED para problemas de autenticación/permisos. Una reserva atómica
con lease de 31 segundos permite una sola recuperación concurrente. Una respuesta
vieja no puede cerrar el lease de otro proceso. Un éxito reduce el backoff y
resuelve el incidente; un fallo en HALF_OPEN vuelve a abrirlo.

401/403 conservan categorías diferentes y suspenden 24 horas con aviso crítico.
429 respeta Retry-After; un detalle estructurado que confirme cuota diaria usa la
medianoche del proveedor. Gemini usa America/Los_Angeles, incluyendo DST. No se
deduce cuota diaria del texto libre del error. 503/504/timeout pasan directamente
a la alternativa. 400 no suspende indiscriminadamente.

Flash-Lite parte de 15 RPM / 250.000 TPM / 500 RPD. Los modelos Gemini inicialmente
inactivos tienen referencias de 5 RPM / 250.000 TPM / 20 RPD. Todo es configurable;
Groq/OpenRouter no reciben cuotas inventadas. Un `quota_group` común une claves
del mismo proyecto para el mismo modelo efectivo. Alias conocidos comparten ese
modelo. No se infieren relaciones entre cuotas de modelos distintos.

Las reservas serializan RPM/RPD/TPM concurrentes. Para TPM se reserva conservadoramente
el tamaño estimado del prompt más el máximo de salida; al finalizar se reemplaza
por los tokens informados por API. Esto puede rechazar una consulta que en realidad
cabría: es una estimación interna, no consumo oficial. El costo requiere precios
de entrada y salida configurados; cero sin precio no acredita gratuidad.

Las transacciones del router usan esperas de lock de hasta 200 ms, limitadas por
el presupuesto restante, y nunca mantienen locks durante HTTP/SMTP. PostgreSQL usa
un advisory lock; SQLite usa BEGIN IMMEDIATE. Hay índices de alcance/fecha y
comercio/fecha. Los eventos detallados se retienen 90 días por defecto (30..365),
con borrado de hasta 1000 por pasada horaria del worker. Agregados diarios e
incidentes resueltos se retienen un año. Las vistas de muestras se acotan a 10.000.

## Alertas

Sólo existen **IMPORTANTE, CRITICO y RECUPERACION**. Suspensión/cuota confirmada
genera IMPORTANTE; credenciales inválidas, caída general, error interno que impide
responder y herramientas recurrentemente incompatibles generan CRITICO. Las
excepciones de ejecución de herramientas tienen su contador propio: no castigan al
proveedor ni incluyen rechazos legítimos del negocio.

No se envían correos por porcentaje de consumo, lentitud ocasional, cambios de
proveedor, puntuación o informes periódicos. La recuperación requiere un incidente
efectivamente notificado. Deduplicación persistente `(incidente, severidad)`,
escalamiento sin descenso, agrupación de caída general y reutilización del
incidente durante cooldown evitan avisos redundantes por oscilación.

El worker existente procesa una outbox de plataforma separada de comercios y
contraseñas y reutiliza `_send_email`. SMTP ocurre fuera de la petición y de la
transacción. Hasta cinco intentos con backoff. Una entrega en proceso que vence
tras reinicio queda `uncertain`, visible para revisión y sin reenvío automático:
SMTP no permite prometer entrega exactamente una vez ante aceptación incierta.
No se generan alertas recursivas por fallos SMTP.

Destino inicial: `turnobot.sistema@gmail.com`. Contenido HTML/texto en español con
hora argentina, proveedor/modelo, motivo seleccionado de una lista segura,
impacto, acción, alternativa, próxima comprobación, intervención e ID. El enlace
usa `PUBLIC_BASE_URL` HTTPS sin usuario embebido; si falta, muestra ruta relativa.
Nunca se incluyen excepciones libres, payloads, conversaciones o credenciales.

## Operación y panel

`/superadmin/ia/monitoreo` usa la sesión de plataforma existente. No admite sesiones
de comercio/cliente. POST requiere CSRF y rate limit. Configuración validada y
acciones auditadas; sondas, prueba de correo, defaults y reevaluación requieren
confirmación. No se admiten URLs arbitrarias como modelo ni endpoints nuevos.

El panel muestra estado, selección y motivo, ranking, circuitos, latencias,
cuotas, tokens, costos, cambios, incidentes y entrega SMTP. Incluye día UTC, 7/30
días y fechas personalizadas, tendencias y distribución por proveedor/comercio.
Los totales usan días UTC completos; percentiles y detalle se limitan a muestras
retenidas. Los éxitos de herramientas miden protocolo, no aprobación de una
reserva. La sonda es explícita, sintética, de 64 tokens de salida y un intento;
requiere un modelo registrado con credencial y respeta circuitos/cuotas.

## Migraciones, despliegue futuro y rollback

Esta entrega no modifica AWS ni aplica migraciones productivas.

| Backend | Migraciones aditivas |
| --- | --- |
| SQLite | `042_adaptive_ai_router.sql`, `043_ai_usage_rollups.sql` |
| PostgreSQL | `020_adaptive_ai_router.sql`, `021_ai_usage_rollups.sql` |

Para un despliegue posterior autorizado, seguir `DEPLOYMENT.md` y
`CUTOVER_PROCEDURE.md`: respaldo consistente y restauración aislada verificada,
revisión del SHA/CI y del virtualenv efectivo, detención coordinada de web/workers,
`python scripts/migrate_pg.py --dry-run`, revisión de todas las pendientes y
aplicación con el migrador existente. Verificar esquema, permisos, checksums y
ausencia de pendientes antes de iniciar servicios. SQLite aplica incrementales
mediante `database.database.apply_migrations` en el entorno correspondiente.
Las ventanas autorizadas antiguas 001-010 siguen excluyendo estas migraciones.

Ante regresión, desactivar Router adaptativo en el panel: conserva proveedores,
credenciales y el fallback anterior con presupuesto global. Desactivar las tres
categorías impide nuevas entregas en el worker sin afectar otras colas. Para
rollback de código, detener procesos, volver al SHA conocido y conservar las
siete tablas aditivas y sus metadatos; no ejecutar un migrador antiguo contra una
metadata más nueva ni bajar versiones manualmente. Comprobarlo antes en una copia
aislada. Restaurar una base sólo si la recuperación lo exige y con reconciliación
de las reservas posteriores al respaldo; no borrar tablas como procedimiento normal.

## Validación y límites

Pruebas con SQLite real, proveedores y SMTP simulados, reloj controlado y navegador
Chromium por HTTP real a un servidor local aislado. Incluyen 400/401/403/429/503/504,
deadline de 30 segundos, herramientas, circuitos concurrentes, cuotas, scoring,
histéresis, alertas y navegación en 360/390/1440 px. Las pruebas PG usan el proxy
real, conexiones diferentes y migraciones completas cuando hay PostgreSQL aislado.

No se realizaron consultas reales a proveedores ni correos reales. Los tiempos
de la auditoría previa no se presentan como SLA. Rendimiento en t3.micro,
disponibilidad/precio real de cada modelo y compatibilidad operativa del rollback
productivo deben validarse antes del despliegue. La suite integral y Sonar se
validan por CI Linux/Python 3.12/PostgreSQL; las pruebas locales focales no la
sustituyen. No hay JavaScript nuevo o modificado.

Validación local de esta entrega: un grupo ampliado de 312 casos seleccionados
terminó con **311 aprobados y un fallo**, más 23 deseleccionados por no ejecutar
casos PostgreSQL sin servidor aislado. El fallo es
`TestRegistroPublico::test_registro_exitoso_envia_email_al_superadmin`: reproducido
sin cambios A-15 en `origin/main` (`2c90a2e`), con 16 aprobados y un fallo al ejecutar
su archivo completo. En SQLite esos tests comparten base/correo del propietario;
un registro duplicado devuelve la respuesta neutral sin otro correo. La prueba
del aviso y la de correo duplicado pasaron juntas en un proceso separado (2/2).
No se modificó esa prueba ni el contrato de registro para ocultar el fallo.

En una ejecución separada, navegador: **3 aprobadas**; PostgreSQL: **3 omitidas** por
ausencia de servidor local. Ruff check y formato Python aprobados; MyPy comprueba
explícitamente 96 archivos, incluidos todos los módulos nuevos y Python modificado.
La validación integral del commit final queda pendiente de GitHub Actions.

Después de las últimas correcciones se revalidaron por separado el núcleo de
política/router/alertas (**58 aprobadas**) y el panel con navegador (**25 aprobadas**).
Son ejecuciones focales independientes, no un total de suite integral.
