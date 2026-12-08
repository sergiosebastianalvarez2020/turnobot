# Auditoría y diseño de integración WhatsApp para TurnoBot

**Fecha de auditoría:** 2026-12-08  
**Alcance:** lectura del código y documentación oficial de Meta. No se modificó código de aplicación, esquema, configuración ni producción. Este archivo es el único entregable creado.

## Resumen ejecutivo

TurnoBot ya tiene tres piezas aprovechables: contexto multiempresa por `business_id`, un motor de disponibilidad y reservas atómico, y una capa conversacional con herramientas de IA y handoff humano. WhatsApp debería incorporarse como adaptador/canal que resuelve la cuenta conectada a un tenant, normaliza eventos, deduplica webhooks y llama esos servicios existentes. Las reservas Flow y las asistidas por IA deben terminar en `services/appointments.py:create_appointment`, sin agenda paralela.

La arquitectura actual no incluye integración Meta, configuración de canales por tenant ni envío/webhook genérico, y el panel de conversaciones no cuenta con respuesta humana saliente. Tampoco existe actualmente un modelo de conexión de WhatsApp ni una instalación verificada de Meta Embedded Signup. Esto representa trabajo nuevo significativo: almacenamiento seguro de credenciales de terceros, onboarding de proveedor tecnológico, recepción fiable de webhooks y operación de mensajería.

**Recomendación:** avanzar primero con una fase de habilitación externa y prueba técnica Meta (Tech Provider/Embedded Signup, permisos y cuentas de prueba), seguida de un MVP aislado que permita conectar/desconectar, recibir mensajes y reservar con Flows. Añadir IA y consola de agentes humanos como fases separadas, tras resolver política de privacidad, ventana y plantillas, costes, retención y seguridad. Diseñar WhatsApp apagado por defecto para todo tenant y tratar su indisponibilidad como independiente del sitio y reservas actuales.

## 1. Diagnóstico de arquitectura actual

### Aplicación, tenant y rutas

- `application/__init__.py:create_app` configura la aplicación Flask, el contexto tenant, seguridad HTTP y el registro de rutas.
- `application/tenant.py` implementa `resolve_business`, `get_current_business_id`, `load_current_business` y la carga del tenant. El tenant se resuelve desde dominio o slug/contexto HTTP. Un webhook Meta no trae un slug de TurnoBot confiable; debe mapear `phone_number_id`/WABA a `business_id` desde una conexión persistida, nunca confiar en un ID de tenant aportado por el payload.
- `routes/__init__.py:register_blueprints` integra registradores. `routes/register_public_api.py:register` mapea rutas públicas `/chat`, `/api/disponibilidad`, `/api/reservar` y sus variantes `/b/<slug>/...`; `routes/register_admin.py:register` registra panel y configuración.
- `routes/public_api.py:chat` valida JSON, historial, rate limits por IP/teléfono y deriva a `services.ai.ask_ai`. Es una ruta web con sesión Flask; no se debe simular esa sesión en webhook. `business_chat` usa slug para fijar el contexto web.
- `routes/public_api.py:_create_public_appointment_response` valida campos, aplica `enforce_public_booking_abuse_checks`, verifica servicio activo, recurso e idempotencia, y termina llamando `create_appointment`. Para canal WhatsApp se recomienda extraer/reutilizar validadores de dominio o añadir un servicio de aplicación común; no acoplar un worker a una respuesta Flask JSON.

### Agenda, datos y disponibilidad

- `services/appointments.py:get_available_slots`, `get_available_times`, `validate_appointment_date`, `validate_appointment_time` y `create_appointment` son el núcleo existente de disponibilidad y creación. `create_appointment` recibe `business_id`, datos de cliente, servicio, fecha/hora, recurso e `idempotency_key`, y contempla locking/validación transaccional.
- `services/appointments.py:normalize_phone`, `validate_phone`, `validate_customer_name`, `validate_email` contienen validación reutilizable. El teléfono del cliente entrante debe normalizarse y preservarse conforme a la semántica de WhatsApp; no debe usarse el `phone_number_id` empresarial como teléfono del cliente.
- La tabla `appointments` ya almacena `business_id`, cliente/teléfono, servicio, fecha/hora, recurso y `idempotency_key`; `migrations/023_appointment_idempotency_key.sql` crea unicidad parcial `(business_id, idempotency_key)`. La agenda se comparte.
- Los catálogos y horarios se consultan mediante funciones scoped, por ejemplo `get_active_services_scoped`, `get_active_resources_scoped` y las funciones de schedules usadas por `services/appointments.py`. No se deben introducir tablas de horarios o citas propias de WhatsApp.
- `database/database.py:get_connection` ofrece el seam SQLite/PostgreSQL, pero su propia documentación indica que PostgreSQL está preparado pero no operativo para las queries SQLite actuales; el estado real de backend debe tenerse en cuenta al diseñar nuevas consultas y migraciones.

### IA, conversaciones y atención humana

- `services/ai_router.py:AIProviderRouter.generate` selecciona proveedor configurado globalmente, aplica fallback y timeout. No es, por sí solo, el manejador de chat ni el router de canal.
- `services/ai.py:ask_ai` gestiona historial/contexto, persistencia, llamada a router, herramientas y resultado conversacional. `services/ai.py:execute_tool` y `_execute_reservar_turno` conectan acciones IA con la agenda existente (`create_appointment`). Son las capas a evaluar para una fachada de aplicación para WhatsApp. Antes de reutilizarlas directamente se debe verificar en implementación que el contexto Flask, idempotencia e historial sean suficientes para invocación asíncrona.
- `services/conversations.py:get_or_create_conversation_session_scoped`, `add_conversation_message_scoped`, `request_human_handoff_scoped`, `resolve_human_handoff_scoped` y las funciones de listado/detalle persisten conversaciones y handoff por `business_id`.
- `migrations/017_conversations.sql` define `conversation_sessions` con `UNIQUE (business_id, customer_phone)` y `conversation_messages` cuyo rol admite `user`, `assistant`, `human`, `system`. Es reutilizable para transcripciones, pero la clave por tenant+téléfono presupone una única sesión por persona y no lleva `channel`, `external_conversation_id`, estado de ventana ni clave del proveedor. Se propone ampliar la identidad del canal de forma compatible; no reutilizar a ciegas si el mismo teléfono debe distinguir Web y WhatsApp.
- `routes/admin.py:admin_conversaciones`, `admin_conversaciones_detalle`, `admin_conversaciones_resolver` y `admin_conversaciones_estado`, con plantillas `templates/admin_conversaciones.html` / `_detalle.html`, ya dan bandeja de lectura y resolución. La revisión verificó que resolver/estado existen, pero no encontró una acción de respuesta humana que envíe un mensaje al canal externo.

### Configuración, credenciales y migraciones

- `routes/admin.py:admin_update_business_settings`, `templates/admin.html` y `services/memberships.py`/acceso de membresías son el patrón existente para configuración tenant y autorización administrativa.
- `services/ai_config.py` + `services/ai_encryption.py` cifran credenciales de proveedores IA con AES-GCM derivado de `AI_ENCRYPTION_KEY`, con versiones de llave en migración `028`. Son patrones útiles, no una solución lista para tokens OAuth de Meta: revisar separación de propósito, rotación, acceso, logs y mecanismo de secretos antes de reutilizarlos.
- `migrations/` es el historial SQLite; `migrations_pg/` contiene baseline PostgreSQL y migraciones posteriores versionadas. Nuevas estructuras deben tener migración equivalente en ambos caminos soportados y pasar los chequeos de esquema; no alterar una migración ya aplicada.
- En la auditoría previa a Fase 1 no se encontró tabla/servicio WhatsApp, cliente Graph API, webhook Meta, Embedded Signup, almacenamiento de token de negocio ni Flow. La Fase 1 agrega únicamente persistencia y cifrado; la recepción de webhooks, el transporte y Embedded Signup siguen pendientes. No se agrega SDK de WhatsApp.

## 2. Archivos/servicios a reutilizar

| Necesidad | Código existente | Reutilización y límites |
|---|---|---|
| Identificar tenant desde contexto web/admin | `application/tenant.py` | Reutilizar para panel/configuración. En webhooks resolver tenant por el ID Meta destino asociado en BD, sin confiar en el body. |
| Crear y consultar turnos | `services/appointments.py:create_appointment`, `get_available_slots`, `get_available_times` | Fuente única de agenda. Introducir una capa de aplicación común si el contrato web actual está demasiado ligado a Flask. |
| Validar y listar servicios/recursos | funciones scoped en `services/memberships.py` y repositorios importados por `routes/public_api.py` | Consultar siempre con el `business_id` resuelto. |
| Antiabuso web existente | `routes/booking_abuse.py:enforce_public_booking_abuse_checks` | Evaluar el mismo control para WhatsApp y las diferencias de IP/identidad; no asumir que el guard actual soporta todos los casos. |
| Idempotencia de reservas | `appointments.idempotency_key`, migración `023` | Generar clave determinística por mensaje/acción Flow validada, dentro de tenant; no basarla solo en texto libre. |
| Conversación y transferencia | `services/conversations.py`; `migrations/017_conversations.sql` | Reutilizar historial y estado, ampliando modelo para canal e identificadores externos con migración compatible. |
| Respuesta IA y herramientas | `services/ai.py:ask_ai`, `execute_tool`, `services/ai_router.py:router.generate` | Entrar por una fachada de aplicación sin sesión Flask web; mantener restricciones de herramientas y scope tenant. |
| Panel admin y autorización | `routes/admin.py`, `routes/register_admin.py`, `templates/admin.html` | Añadir sección/rutas bajo auth, membresía y CSRF existente. Separar conectar/desconectar y estado técnico. |
| Cifrado credenciales existentes | `services/ai_encryption.py`, `services/ai_config.py` | Referencia de implementación, no copiar secretos ni compartir automáticamente llave/propósito sin decisión de seguridad. |
| Registro de rutas | `routes/register_*` y `routes/__init__.py` | Nuevo registrador de webhooks públicos y rutas admin. Confirmar exclusión CSRF solo para webhook Meta y Flow endpoint; protegerlos con firma/protocolo Meta. |

## 3. Arquitectura propuesta

### Componentes

1. **WhatsApp Channel Service** (`services/whatsapp/`): existe ahora como módulo base de cifrado, estado de conexión, eventos y ledger. Cliente Graph API, onboarding OAuth, recepción de webhooks, envío y parseo de tipos siguen pendientes.
2. **Conexión por tenant**: persistir WABA ID, phone number ID, display phone, estado, token de negocio cifrado, fecha/estado de autorización, versión Graph API, timestamps y datos de onboarding requeridos. La clave de lookup entrante será phone number ID (único globalmente si Meta lo garantiza para el scope confirmado), con restricción única y consulta que devuelva un solo `business_id`.
3. **Webhook ingress**: `GET` de verificación según Meta y `POST` de notificaciones en ruta pública dedicada. Validar `X-Hub-Signature-256` sobre los bytes originales con HMAC-SHA256 y comparación constante; limitar tamaño; parsear y validar esquema; deduplicar por Meta message ID/evento; responder rápido tras persistencia y procesar fuera de request cuando la infraestructura disponible lo permita. No se encontró cola durable en repositorio: decidir entre tabla inbox + worker/cron o introducir una cola administrada revisada antes de producción.
4. **Inbox/outbox durable**: guardar ID externo único, tenant, tipo, estado, payload mínimo necesario/redactado, intentos y errores no secretos. Ack solo después de persistir; procesar con reintentos acotados y backoff. Outbox controla orden/idempotencia, estado de envío/entrega y límites.
5. **Orquestación**: inbound -> validar/deduplicar -> resolver conexión activa -> abrir/actualizar sesión canal -> decidir modo `flows_only` o `ai_enabled` -> Flow/`ask_ai` -> política ventana/opt-in -> outbox/sender. Un error de integración no debe afectar rutas ni reservas existentes.
6. **Panel tenant**: toggle apagado por defecto; flujo “Conectar con Meta”; estado conectado/requiere acción/desconectado; modo reservas Flow / IA conversacional; pausa y desconexión; número conectado y estado Flow. Token nunca visible. La facturación permanece directamente en el WABA del comercio; no almacenar/gestionar tarjetas ni facturar mensajes en TurnoBot.

### Separación de fallas y comportamiento por defecto

La migración habilitaría una conexión ausente/inactiva de forma segura. Las funciones actuales no deben leer ni depender de tablas WhatsApp. El toggle afecta solo al enrutamiento de WhatsApp y al envío; no modifica `business_settings.notifications_enabled`, configuración de citas, formularios web ni proveedores IA globales. Tenant sin WhatsApp debe conservar su comportamiento actual.

## 4. Base de datos y seguridad

### Esquema nuevo recomendado (conceptual)

- `business_whatsapp_accounts`: `business_id` FK, `waba_id`, `phone_number_id`, nombre/número display, estado de conexión, enabled, mode, token cifrado + key version, scopes/expiración/rotación si aplica, Graph API version, fechas y estado de revocación. `UNIQUE(phone_number_id)` y `UNIQUE(business_id)` inicialmente, salvo decisión explícita de soportar múltiples números por tenant.
- `whatsapp_webhook_events`: `business_id` nullable hasta resolver, `external_event_id` UNIQUE, phone number ID, tipo, received/processed timestamps, status, attempts, error code sanitizado y referencia/payload cifrado o reducido. Evitar retener bodies íntegros con datos personales por defecto.
- `whatsapp_message_outbox` o tabla común de outbound: tenant, destinatario, categoría/tipo, payload validado, idempotency key, Meta message ID, estado, intentos, `send_after`, error sanitizado, created/updated. No persistir bearer tokens en fila/logs.
- Conversaciones: añadir canal (por ejemplo `web`/`whatsapp`) e ID usuario de canal a las sesiones; migrar la unicidad para preservar la sesión web existente y habilitar separación por canal. Definir política exacta de teléfonos duplicados, consentimiento y merge antes de migrar.
- Para Flow: almacenar IDs de Flow, versión/estado y mapping template por cuenta si se administran Flows desde TurnoBot. Si se mantiene un Flow estándar operado centralmente, registrar solo referencias necesarias y tenant-aware config.

Todos los objetos deben tener `business_id` cuando sean propiedad de tenant, FK, índices por estado/tenant/fecha, restricciones únicas idempotentes y consultas scoped. Webhook debe rechazar mappings ambiguos y conexiones deshabilitadas antes de procesar acciones.

### Controles

- Verificar `X-Hub-Signature-256` con App Secret para webhook de Graph, sobre raw body exacto. Meta recomienda validación de firma SHA-256. El GET de challenge valida `hub.verify_token` configurado con secreto; no exponerlo en URL/logs.
- Flow data endpoint tiene su propio protocolo de cifrado/autenticidad de Meta (payload cifrado y firma/clave, protocolo/versiones según docs); no confundirlo con la firma del webhook. Implementar solo siguiendo el endpoint security guide vigente de Flows. La changelog oficial describe Data API 4.0 y firma opcional de Flow token en nov. 2025.
- Secretos App Secret y token de negocio solo server-side; cifrado autenticado en reposo, separación de llaves/propósito, rotación, redacción en logs/error tracking y no retorno a UI. Evaluar KMS/secret manager operativo disponible; no verificado en el repo.
- Autorización por tenant en todas las acciones admin y en respuesta humana. CSRF para el panel; endpoints webhook exentos del mecanismo CSRF solo porque no llevan sesión de navegador, protegidos en cambio por firma Meta, verify token y rate/body limits.
- Mitigar repetición: unique ID Meta + transacción inbox; idempotencia específica para reserva (Flow submission ID/message ID) y para mensajes salientes.
- Validar tenant desde el `phone_number_id`/WABA conectado, pertenencia de sesión, tipo de evento, longitud y formato. No interpolar payload en SQL, HTML o prompts sin sanitización/contexto.
- Privacidad: consentimiento/opt-in registrado donde se requiere, política de retención y borrado, exportación/borrado de datos personales, minimización de transcripciones y acceso de operadores auditado. Un usuario debe poder solicitar humano/cerrar; evitar seguir respondiendo IA mientras una persona tiene el caso según política definida.
- Control de mensajes: respetar ventana de servicio de 24 horas desde mensaje/llamada entrante; fuera de ventana solo plantillas preaprobadas; mantener tipo/categoría, opt-in, estados entregado/fallido, throttling por tenant/número, calidad y límites Meta; presupuestos/cuotas por tenant configurables y circuit breaker ante errores.

## 5. Integración Meta Cloud API y Flows

### Embedded Signup y requisitos externos

TurnoBot opera como SaaS multiempresa, por lo que si ofrece onboarding embebido a comercios debe confirmar elegibilidad y alta de TurnoBot en el programa Meta Tech Provider/Tech Partner, verificación de negocio, App Review/permisos adecuados, app Meta, URL pública HTTPS, dominios permitidos y configuración de login. El flujo Embedded Signup entrega un código a intercambiar server-to-server por business integration system user token; después se suscribe la app a `/<WABA_ID>/subscribed_apps` y se registra el número de teléfono para Cloud API según el procedimiento de Meta. Las operaciones y permisos exactos dependen del estado del programa, la versión de Embedded Signup y activos compartidos.

**Versión:** la documentación oficial consultada indica que Embedded Signup v2/v3 fue deprecado el 15-oct-2026 y remite a v4. A fecha de esta auditoría, no diseñar sobre ejemplos v2/v3. Confirmar en cuenta Meta/Developer Dashboard el flujo v4, scopes, eventos de callback, intercambio de código, requisitos de revisión y coexistencia antes de implementar. No se verificó si TurnoBot ya posee status Tech Provider ni app aprobada.

El token y los identificadores recibidos desde browser son datos no confiables hasta que backend los valide con Meta y confirme que pertenecen al negocio que inició la conexión. Callback debe estar ligado a usuario autenticado y tenant, usar state/nonce anti-CSRF, caducidad y consumo único. Cada comercio mantiene la relación y facturación de Meta de sus activos; Meta factura al WABA/Messaging Account según su configuración de facturación.

### Mensajes, ventana y facturación

- Enviar mediante Graph API `POST /{PHONE_NUMBER_ID}/messages` con access token de negocio de esa conexión y versión Graph API configurada, no una global codificada en código.
- Webhook recibe mensajes entrantes, actualizaciones de delivery y cambios de cuenta. Confirmar los campos/subscriptions que se procesarán, y soportar eventos no textuales con respuesta segura o fallback.
- La documentación de mensajes de Meta dice que los mensajes libres de servicio solo se permiten dentro de ventana de atención de 24 horas iniciada/reiniciada por mensaje/llamada del usuario; fuera se requieren templates preaprobados. Meta exige opt-in para mensajes. El panel debe dejar claro esto y no disparar confirmaciones proactivas no permitidas.
- La página de precios vigente al consultar especifica cobro por mensaje entregado, según categoría y país; cambios publicados pueden afectar costes. Cada comercio debe configurar pago en Meta. El precio/categoría deben revalidarse en lanzamiento: reglas futuras pueden cambiar.

### WhatsApp Flows sin IA

1. En inbound (o CTA apropiado), enviar interactive Flow configurado en la cuenta de comercio o un Flow compatible con esa cuenta.
2. Para disponibilidad dinámica, Flow consulta un endpoint de datos que ofrece servicios, fechas y slots mediante funciones existentes (`get_available_slots` y scoped catalog). El backend devuelve solo opciones válidas para el `business_id` derivado de la conexión y el contexto seguro del Flow.
3. Al completar, validar nuevamente servicio/recurso/fecha/hora en backend. Nunca asumir que las opciones del Flow siguen disponibles. Crear reserva con `create_appointment`, clave idempotente y las mismas validaciones antiabuso/cuota que el web booking; manejar colisión devolviendo alternativas y no duplicar cita.
4. Registrar resultado en la conversación y enviar confirmación permitida dentro de ventana o con template aprobado según política de Meta.
5. Flows está pensado para interacciones estructuradas; oficial Meta documenta endpoints de datos, Flow JSON, mensajes interactivos y plantilla de reserva de citas. Data API version 4.0 introduce mejoras de seguridad y firma opcional de Flow token. Deben verificarse cifrado de payload, claves públicas/privadas, health check, tiempos de respuesta, errores y versión JSON con documentación técnica vigente.

Para un Flow puramente estático, se puede recopilar preferencia y continuar dentro de la ventana con pasos conversacionales; pero para un slot dinámico con concurrencia real se recomienda endpoint Flow que consulte TurnoBot y valide al reservar. No poner token Meta ni confiar en campos `business_id` mandados por Flow.

### AIProviderRouter y conversación

El mensaje WhatsApp normalizado debe convertirse en entrada a una interfaz conversacional interna que invoca `services/ai.py:ask_ai` o una fachada desacoplada sobre su lógica. El router actual aporta elección/fallback de proveedor, mientras `ask_ai` arma contexto, mantiene conversación y ejecuta funciones; `execute_tool`/`_execute_reservar_turno` son la ruta de reserva IA existente.

Antes de invocar `ask_ai`, resolver `business_id` desde la conexión; usar teléfono/BSUID asociado a usuario, sesión separada por canal y estado de handoff. Preservar rate limits antiabuso con cuotas por cuenta/número y cliente. Si `needs_human` está activo, pausar generación automática o aplicar una política explícita.

Los Flows no necesitan IA: su modo debe estar disponible con todos los proveedores IA deshabilitados. Además, `AIProviderRouter` actualmente usa configuración de proveedores global (`platform_ai_providers`), por lo que ofrecer IA implica costes de inferencia del operador TurnoBot distintos de la facturación Meta del comercio. El alcance de autorización, consumo y límites debe explicitarse por tenant. No se identificó configuración de modelo IA por negocio en la inspección.

## 6. Plan de implementación por etapas

1. **Validación de negocio/Meta y contratos**: confirmar status de Tech Provider, Embedded Signup v4, App Review, permisos, webhooks, facturación del merchant, países/números/coexistencia, Flows y términos de privacidad. Crear Meta app de desarrollo y dos WABAs de prueba; no tocar producción.
2. **Diseño técnico de datos y seguridad**: decidir uno vs varios números por tenant, clave de identidad de conversación, retención, cifrado/rotación, inbox/outbox, worker, colas y política de handoff. Especificar SQLite + PostgreSQL y mantener sin dependencia del canal en funcionalidades existentes.
3. **Base aislada de canal**: migraciones paralelas; repositorio de conexión scoped; cliente Graph API con timeouts, retry idempotente y clasificación de errores; cifrado testable; toggle apagado; estado de conexión y desconexión segura en panel. No enviar mensajes todavía.
4. **Webhook y onboarding de prueba**: Embedded Signup v4 state/callback server-side; validar activos y permisos; subscribe WABA; registrar número cuando aplique; webhook verify/signature, inbox durable, deduplicación y trazas redacted. Pruebas con cuentas de Meta test.
5. **MVP Flows de reservas**: lista de servicios/disponibilidad vía endpoint Flow; validación de datos/Flow token; reserva a través de motor actual con idempotencia; colisiones, alternativas y confirmación dentro de política. Tenant sin WhatsApp sin cambio observable.
6. **Atención conversacional IA**: adaptador inbound a `ask_ai`; contexto de negocio y herramientas allowlist; cuota/timeout; decisión de handoff que apaga IA; no usar ruta HTTP `/chat` como API interna.
7. **Bandeja humana y outbox**: respuesta desde `admin_conversaciones_detalle`/nueva vista y servicio sender; estados, ventana de 24h, plantillas, opt-in, auditoría de quién respondió, exclusión mutua IA/humano y feedback delivery. La UI actual resuelve handoff pero no envía mensajes.
8. **Rollout controlado**: piloto interno y pocos comercios opt-in; límites por cuenta, métricas, alertas, playbook de revocación/token expiry/Meta outage; habilitar gradualmente. Desconexión o apagado debe parar procesamiento y no borrar historial/agenda.

## 7. Pruebas, dependencias y riesgos pendientes

### Pruebas requeridas antes de lanzamiento

- Migraciones SQLite/PostgreSQL: upgrade, downgrade si política lo exige, constraints, FK, índices y compatibilidad con datos conversacionales actuales; comprobar que las citas previas y pantallas web conservan su comportamiento.
- Multi-tenant: WABA/número A no puede leer sesiones, servicios, disponibilidad, turnos, token o mensajes de B; phone_number_id desconocido, ambiguo, disabled y revocado se manejan sin fallback a tenant por defecto.
- Seguridad webhook: firma correcta/incorrecta, cuerpo alterado, replay, tamaño extremo, JSON inválido, challenge token, requests concurrentes, logging sin secretos y respuestas rápidas.
- Idempotencia y concurrencia: reentrega del mismo webhook, misma respuesta Flow, dos clientes tomando último slot, timeouts luego de creación, reintento sender y estados duplicados no generan citas ni mensajes duplicados.
- Flow crypto/protocol: vectores oficiales, payload cifrado, claves, firma opcional, versiones soportadas, health check, malformed payload, timeout y error codes. Probar móvil/plataformas donde Flows tienen soporte, fallback a ruta textual.
- Graph API sandbox: Embedded Signup v4, cancelación/callback duplicado, activos con scopes insuficientes, token inválido/expirado, suscripción a webhook, registro de número, mensajes entrantes/salientes y statuses.
- Mensajería: ventana abierta/cerrada, plantilla aprobada/no aprobada, opt-in presente/ausente, límites de frecuencia, categorías/costes visibles y errores de calidad/limitación; no enviar a usuarios reales en pruebas.
- IA: modo IA apagado/Flow activo, proveedores globales caídos, timeout/fallback, prompt injection, herramientas limitadas a tenant, reserva/cancelación con autorización correcta, AI suspendida mientras handoff humano está activo.
- Operación: cola/backlog, retry poison event, Meta outages, revocación/desconexión, retención y redacción de PII, reintentos de token, métricas por tenant sin PII.

### Dependencias externas y preguntas sin verificar

- Estado legal/técnico de TurnoBot como Meta Tech Provider/Tech Partner y aprobación de App Review/permisos requeridos.
- Embedded Signup v4: scopes, UX, webhook/callback, mecanismo de intercambio y particularidades de nuevos negocios. Reconfirmar directamente en App Dashboard y documentación oficial al iniciar implementación.
- Estado de hosting público HTTPS, capacidad de recibir webhooks desde Meta, cola/worker durable, secret manager/KMS y estrategia de rotación: no verificados en esta auditoría de código.
- Dependencias HTTP/criptográficas actuales disponibles y aceptables para Meta Graph API/Flow endpoint: no se evaluaron versiones ni compatibilidad de librerías para no elegir una dependencia improvisada.
- Países de lanzamiento, elegibilidad de números, coexistencia con WhatsApp Business App, política de opt-in, templates y localización/categoría.
- Decidir si los mensajes Flow completados se incorporan a `conversation_messages` completos o solo resultado estructurado; PII y período de retención.
- La BD app tiene un seam Postgres, pero queries actuales usan placeholders SQLite `?`; soporte real para una nueva capa debe ser implementado y verificado para backend activo.
- No se verificó sistema de colas ni scheduling de trabajadores. Un webhook síncrono que invoque IA y Graph en cadena arriesga timeout, duplicados y pérdida de eventos.

## 8. Evidencia de soporte SQLite/PostgreSQL en la infraestructura actual

### Qué hace realmente GitHub Actions

Revisión del workflow `.github/workflows/tests.yml` y sus logs en GitHub Actions (consultado el 2026-12-08):

- Job `test (3.12)` sobre `ubuntu-latest`, servicio `postgres:16-alpine`, y diagnóstico de conexión real mediante `SELECT version()`, `current_database()` y `SELECT 1`.
- Inyecta `TURNOBOT_PG_URL` tanto en `tests_pg` como en la suite general. El workflow ejecuta `tests_pg` primero y luego `tests` en paralelo (`-n 8`) en push/PR; `workflow_dispatch` también tiene modo secuencial.
- El paso `tests_pg` corre `python -m pytest tests_pg -v --tb=short -p no:cacheprovider --no-cov`, con un guard que falla si no hay tests, skips o deselections. No genera cobertura de `tests_pg` (`--no-cov`).
- Las pruebas generales reciben la misma variable. En `tests/conftest.py:pg_isolate_module_app`, cada test que no esté marcado `no_pg` y no suministre una app fixture propia obtiene una BD PostgreSQL temporal, schema/seed y pool dedicado. `pg_test_database` hace lo mismo para pruebas que usan explícitamente ese fixture. Tests `no_pg` y tests con `sqlite_temp_db` son SQLite/independientes intencionalmente; por eso no debe afirmarse que cada prueba de `tests/` cubre ambos backends.
- `tests_pg/_helpers.py:apply_current_schema` aplica el baseline `migrations_pg/001_initial_schema.sql` y todos los SQL `migrations_pg/NNN_*.sql` en bases descartables. A su vez, `tests_pg/test_pg_migrator_live.py` prueba el runner incremental real (orden, idempotencia, checksum, rollback, gaps, locks, dry-run y CLI). `tests_pg/test_schema_live.py` inspecciona el schema y constraints reales.

### Cobertura real inspeccionada

En `tests_pg/` hay 17 módulos de test y 129 funciones/métodos de test declarados por búsqueda estática (los parámetros de pytest elevan el número de casos ejecutados). En el último run completo los 145 casos de `tests_pg` pasaron. Los módulos cubren:

- Esquema/DDL, tipos PostgreSQL, PK/FK/índices/idempotencia: `test_schema_live.py`.
- Bootstrap, pool, proxy/lifecycle, UTC/lock/statement timeouts: `test_session_live.py`, `test_pool_live.py`.
- Runner de migraciones PostgreSQL, recuperación/serialización: `test_pg_migrator_live.py`, `test_migrator_advisory_lock_d14.py`, `test_migrator_d15_timeout.py`.
- Locks por tenant/día, concurrencia de reserva/reprogramación/cancelación e idempotencia: `test_advisory_lock_live.py`, `test_business_write_lock_live.py`, `test_concurrency.py`, `test_reschedule_admin_lock_live.py`.
- Dominios tenant, FTS, métricas y secuencias: `test_business_domains_live.py`, `test_knowledge_search_live.py`, `test_metrics_live.py`, `test_seed_sequences.py`.
- Migración de datos SQLite → PostgreSQL: `test_migrator.py` (IDs, FK, booleanos, tipos, nulls, secuencias, columnas generated, FTS, rollback, dry-run, base representativa).
- Helpers de seguridad de DB y tests auxiliares de política de retry: `test_helpers_security.py`, `test_notification_retry_policy.py`; no todos los casos de estos dos módulos son consultas a servidor PostgreSQL.

`tests_pg` es buena cobertura de compatibilidad de infraestructura, adaptador y casos base del dominio, pero no sustituye pruebas específicas de cada servicio nuevo/cada SQL nueva. El JUnit/cobertura publicados por el job pertenecen a la suite general: el paso de `tests_pg` explícitamente usa `--no-cov`; no hay porcentaje separado de cobertura PostgreSQL. El reporte global medido no permite inferir cobertura de tablas/servicios de WhatsApp que todavía no existen.

### Evidencia de runs consultados

| Ejecución | Estado/resultados observables | Alcance |
|---|---|---|
| [GitHub Actions #295](https://github.com/sergiosebastianalvarez2020/turnobot/actions/runs/48092114234) | PR `fix/admin-responsive`, SHA `58311be08281a2b6de27b72df829dc1da078375b`; el run más nuevo al consultar seguía en curso. Ruff check, Ruff format, MyPy, diagnóstico PostgreSQL y `tests_pg` ya concluían en success; `tests_pg` pasó su guard sin skips/deselections. `tests` paralelo seguía en curso y faltaban guard final y pasos posteriores. Por tanto, no es evidencia de suite completa aprobada todavía. | Run más reciente para el HEAD del checkout (mismo SHA), pero GitHub ejecuta el commit y no incorpora los cambios locales sin commit. La conclusión definitiva de `tests_pg` (cantidad de casos/logs) no estaba disponible en el log del job mientras ese workflow seguía activo; el conteo se cita abajo para el último run completo. |
| [GitHub Actions #294](https://github.com/sergiosebastianalvarez2020/turnobot/actions/runs/47997253413) | `main`, SHA `2e59ca4be95225d4722cb21b51c5e4029e26662e`, completed/success. PostgreSQL 16.16; `tests_pg`: **145 passed**, sin skips/deselections; suite general: **2220 passed, 2 skipped, 35 subtests passed**; Ruff check OK, format OK (237 archivos), MyPy OK; `visual-tests` y SonarCloud success. | Evidencia completa más reciente disponible al momento de consulta. Este SHA de `main` es anterior al PR #295/SHA actual, así que no valida esos cambios locales ni la auditoría no comprometida. |

La conclusión correcta al cierre de esta inspección es: CI ya ofrece una ruta real para validar PostgreSQL 16 además de SQLite, y la infraestructura actual tiene evidencia reciente positiva; el run más nuevo ya pasó la parte PostgreSQL, pero aún no había terminado la suite general. El workspace también contenía modificaciones locales sin commit, que el run no incluye. No se ejecutó una nueva suite desde este agente. No es evidencia de que las futuras migraciones/servicios WhatsApp estén implementadas o validadas.

### Comentario histórico vs comportamiento observable

`database/database.py:get_connection` conserva un comentario que dice que el seam no reescribe queries/`?` y que PostgreSQL no está operativo hasta migrar queries. Ese texto no describe el comportamiento completo actual: `database/pg_pool.py:PgConnectionProxy.execute` usa `adapt_query_for_postgres` para adaptar placeholders, sentencias SQLite compatibles, booleanos y otras diferencias. `database/database.py:init_database`/`_init_postgresql`, el pool real y sus adaptadores se ejercitan en tests; los runs citados conectaron a PostgreSQL 16 y completaron casos generales y específicos. Por eso no se debe concluir desde ese comentario que todas las queries siguen siendo exclusivamente SQLite.

La misma evidencia tampoco demuestra paridad total: el adaptador cubre transformaciones conocidas, algunas pruebas seleccionan explícitamente SQLite, algunas APIs o consultas pueden no tener casos PG, y el backend configurado en producción no se determina por CI. La prueba para una función nueva debe ejecutar el caso funcional en PostgreSQL a través de `get_connection`/pool y en SQLite mediante la fixture correspondiente cuando ambos backends son soportados.

### Implicaciones para las tablas/servicios WhatsApp

- Se puede desarrollar con seguridad razonable sobre la infraestructura existente siempre que cada cambio tenga migración SQLite y migración incremental PostgreSQL (`migrations/` + `migrations_pg/`) y pruebas para bootstrap/baseline y runner incremental donde aplique.
- Tipos y sintaxis deben ser compatibles con ambas bases: evitar basarse solo en `AUTOINCREMENT`, `INTEGER`-como-boolean, `INSERT OR IGNORE`, placeholders `?`, funciones SQLite, defaults/fechas o índices parciales sin verificar su adaptación/esquema equivalente en `migrations_pg/`.
- Añadir casos específicos de WhatsApp para unicidad de `phone_number_id`, claves idempotentes de webhook/outbox, aislamiento tenant, cifrado/token version, update/retry, y migración de sesiones con canal; incluir tanto pruebas PG reales (`tests_pg` o fixtures PG en `tests/`) como pruebas SQLite aisladas. Verificar tipos/constraints en `test_schema_live.py` o equivalente y ejecutar migraciones incrementales con el runner en la base descartable.
- El workflow actual ya arranca PostgreSQL 16 y no requiere cambiar infraestructura para esa validación. Para el alcance completo bastaría con que los nuevos tests formen parte de `tests_pg`/`tests` y el CI existente siga recibiendo `TURNOBOT_PG_URL`; no se ha comprobado compatibilidad PostgreSQL de código WhatsApp nuevo porque aún no existe.

## 9. Implementación Fase 1 — infraestructura base

**Rama:** `feature/whatsapp-foundation-phase1`. La implementación funcional se validó en el commit `49e9443800c8326fd9f493d33967c591fefd7af1`, con el run #298 de GitHub Actions descrito abajo. Este apartado registra también el resultado del primer run que descubrió una incompatibilidad del adaptador PostgreSQL.

### Código y esquema agregados

- `services/whatsapp/crypto.py`: AES-256-GCM, HKDF-SHA256 y AAD tenant-scoped para secretos; usa las variables dedicadas `WHATSAPP_ENCRYPTION_KEY` y `WHATSAPP_ENCRYPTION_KEY_PREVIOUS`, con versión embebida en el ciphertext. La llave de WhatsApp no comparte el dominio HKDF de IA. El guardado falla cerrado si falta una llave válida.
- `services/whatsapp/accounts.py`: alta/actualización de una conexión por `business_id`, lectura de configuración sin exponer ciphertext, recuperación server-side del token, activación/desactivación y desconexión local. El canal nace apagado; activarlo requiere conexión `connected` con credencial. La cuenta se persiste sin habilitar automáticamente el canal.
- `services/whatsapp/messaging.py`: deduplicación de eventos por `(phone_number_id, external_event_id)`, verificación del mapeo phone-number/tenant, hash SHA-256 sin guardar el body del webhook, estados de procesamiento, registro de mensajes y payload opcional cifrado. Reutilizar una clave de idempotencia con contenido distinto se rechaza. No se hace POST a Meta ni se recibe HTTP.
- `migrations/029_whatsapp_foundation.sql` (SQLite) y `migrations_pg/007_whatsapp_foundation.sql` (PostgreSQL): tablas equivalentes `business_whatsapp_settings`, `business_whatsapp_accounts`, `whatsapp_webhook_events` y `whatsapp_messages`. Incluyen FK/índices/checks, unicidad de ID externo/idempotencia, unicidad phone-number global, y FK compuesta `(account_id,business_id)` para impedir registrar un mensaje de un tenant en la cuenta de otro. V1 permite una conexión/número por comercio.
- `requirements.txt`: pin explícito `cryptography==50.0.1`, ya usada por la capa de cifrado existente pero no declarada directamente. No se incorporó SDK de WhatsApp ni cliente HTTP Meta.
- `pyproject.toml`: `mypy.files` incluye explícitamente los tres módulos Python nuevos. `tests_pg/test_schema_live.py` incorpora las tablas a su inventario.
- `tests/test_whatsapp_storage.py`: seis pruebas SQLite para cifrado/AAD/rotación, apagado por defecto, credenciales, tenant, eventos y mensajes idempotentes, y desconexión.
- `tests_pg/test_whatsapp_storage_live.py`: tres pruebas PostgreSQL reales para cuenta/settings, restricciones tenant, deduplicación y payload cifrado. Está escrito para el fixture/PG16 de Actions y no fue ejecutado fuera de CI.

### Resultados locales y límites de validación

- SQLite puntual: `python -m pytest tests/test_whatsapp_storage.py -v --tb=short -p no:cacheprovider` — **6 passed** en Python 3.13/Windows. Ejercita `sqlite_temp_db`, que inicializa las migraciones SQLite reales.
- **GitHub Actions #298** ([run](https://github.com/sergiosebastianalvarez2020/turnobot/actions/runs/48102296879)), `workflow_dispatch`, rama `feature/whatsapp-foundation-phase1`, SHA probado `49e9443800c8326fd9f493d33967c591fefd7af1`, finalizado en success el 2026-12-08. PostgreSQL 16.16 y Python 3.12 en Linux.
- `tests_pg`: **148 passed**, 0 failed, 0 skipped. Incluye las tres nuevas pruebas PostgreSQL de WhatsApp y el guard CI confirmó que no hubo skips ni deselections.
- Suite general: **2236 passed, 2 skipped, 0 failed, 35 subtests passed**. Los dos skips están permitidos por las reglas del workflow: la integración opcional de Gemini y el contrato SQLite cuya escritura se verifica en PostgreSQL. T4–T6: **3 passed**.
- Ruff check global sobre los archivos Python versionados — **OK**; Ruff format check global — **OK**; MyPy global (Python 3.12, archivos de `[tool.mypy].files`, incluidos los tres módulos nuevos) — **OK**. También finalizaron en success `visual-tests` y `sonarqube_analysis`.
- El primer run, [#297](https://github.com/sergiosebastianalvarez2020/turnobot/actions/runs/48101309502), falló en la prueba PostgreSQL que habilita la configuración: el adaptador agrega `RETURNING id` a los `INSERT`, mientras que `business_whatsapp_settings` no tenía columna `id`. Se ajustaron las migraciones SQLite y PostgreSQL para agregar una PK `id` y mantener `business_id` único. El run #298 validó la corrección.
- No se ejecutó la suite completa en Windows; la validación integral reportada es el run Linux/Python 3.12 de Actions. La prueba SQLite específica sí pasó localmente.

### Funcionalidad que queda fuera de Fase 1

- No hay ruta/pantalla administrativa conectada a `get_business_whatsapp_settings`/`set_business_whatsapp_enabled`; la configuración existe como API de servicio y esquema. La UI de conexión/toggle se debe añadir en la etapa de Embedded Signup/onboarding, para evitar presentar una conexión usable cuando aún no existe transporte.
- No hay Embedded Signup, cliente Graph API, endpoint HTTP webhook, worker/cola, envío, templates, WhatsApp Flows ni integración IA.
- Se almacena metadata de eventos, no el body; los eventos no se pueden reprocesar desde el body en una fase posterior. El ledger puede guardar payload de mensaje solo si quien llama lo provee, y lo almacena cifrado.
- No se añadió política de retención/pruning, auditoría de accesos a tokens/payloads ni rotación operacional de `WHATSAPP_ENCRYPTION_KEY`; definir antes de producción. La llave debe inyectarse desde el gestor de secretos del entorno, que no se configuró aquí.
- El servicio de token devuelve texto claro solo a código backend y el acceso a payload requiere `business_id`; futuros handlers deben mantener autorización y evitar logs. No está conectado aún a una ruta.
- La migración PostgreSQL `007` se aplicó y ejercitó mediante el bootstrap de `tests_pg` en Actions; el run #298 pasó 148 pruebas, incluidas las tres pruebas WhatsApp. La migración SQLite `029` se ejercitó en las seis pruebas locales específicas. Esto confirma la ruta de ambos motores para el alcance de Fase 1; no demuestra rutas funcionales aún no implementadas (webhooks, transporte o reservas por WhatsApp).

## Referencias de código revisadas

- `application/__init__.py`, `application/tenant.py`
- `routes/__init__.py`, `routes/register_admin.py`, `routes/register_public_api.py`, `routes/admin.py`, `routes/public_api.py`, `routes/booking_abuse.py`
- `services/appointments.py`, `services/conversations.py`, `services/ai.py`, `services/ai_router.py`, `services/ai_config.py`, `services/ai_encryption.py`, `services/memberships.py`
- `database/database.py`, `database/pg_migrator.py`
- `migrations/017_conversations.sql`, `migrations/023_appointment_idempotency_key.sql`, `migrations/027_platform_ai_providers.sql`, `migrations/028_ai_encryption_key_version.sql`, `migrations_pg/001_initial_schema.sql`
- `templates/admin.html`, `templates/admin_conversaciones.html`, `templates/admin_conversaciones_detalle.html`

## Documentación oficial de Meta consultada

- [WhatsApp Business Platform overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/overview)
- [Onboarding business customers as a Tech Provider or Tech Partner](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/onboarding-customers-as-a-tech-provider) — incluye deprecación v2/v3 el 15-oct-2026, intercambio server-to-server, webhook subscription y registro de número.
- [Embedded Signup v4](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/version-4)
- [WhatsApp Flows](https://developers.facebook.com/documentation/business-messaging/whatsapp/flows/)
- [WhatsApp Flows changelog](https://developers.facebook.com/documentation/business-messaging/whatsapp/flows/changelog/) — Data API 4.0 y cambios de Flow documentados en noviembre de 2025.
- [Webhooks signature validation](https://developers.facebook.com/docs/graph-api/webhooks/getting-started) — firma SHA-256 en `X-Hub-Signature-256`.
- [Send messages and customer service windows](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/send-messages) — ventana de 24h, templates fuera de ventana y opt-in.
- [WhatsApp Platform pricing](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing/) — precios y políticas de facturación publicados, sujetos a cambios.

## 10. Sincronización, hardening y Fase 2 Embedded Signup v5

**Estado del trabajo:** rama `feature/whatsapp-foundation-phase1`, sincronizada mediante merge local `5534203` con `origin/main` en `3b3684a`. El merge se conserva en esta rama; esta implementación no se integra a `main`. Los archivos locales ajenos `check_status.sh`, `commit_msg.txt` y `pr_body.txt` permanecen sin modificar.

### Hardening de Fase 1

- `services/whatsapp/messaging.py:update_whatsapp_webhook_event` exige un `business_id` explícito y limita el `UPDATE` al tenant; `business_id=None` solo modifica eventos aún no asignados. Los eventos mapeados a otro negocio no se pueden actualizar por ID.
- `record_whatsapp_message` rechaza la reutilización de una clave idempotente si difiere cualquier dato inmutable guardado: negocio, cuenta, ID externo, dirección, destinatario, tipo o existencia/contenido del payload. El estado de entrega sigue siendo mutable.
- Cobertura añadida a `tests/test_whatsapp_storage.py` y `tests_pg/test_whatsapp_storage_live.py` para evento de otro tenant, evento sin asignar y replay con campos distintos.

### Cambios Fase 2 locales

- `migrations/030_whatsapp_embedded_signup.sql` y `migrations_pg/008_whatsapp_embedded_signup.sql` agregan a la cuenta `messaging_account_id`, `primary_waac_id` e `is_on_biz_app`, con índices únicos separados para Messaging Account y WAAC. La columna legada `waba_id` se conserva como alias de Messaging Account ID por compatibilidad; no representa un WAAC. Se añaden `whatsapp_onboarding_attempts` (hash de state y hash del binding de sesión; sin código OAuth; índice único parcial de intento iniciado por comercio) y `whatsapp_account_update_events` (dedupe por cuenta/evento, tenant nullable y sin body almacenado). V1 sigue limitado a una cuenta/número por comercio; una extensión futura debe modelar una fila por número y una relación del tenant con las cuentas, y revisar la idempotencia y ajustes admin asociados.
- `services/whatsapp/embedded_signup.py` gestiona state aleatorio de un solo uso ligado a `business_id`, usuario y CSRF/session binding; versión Graph configurable por `META_GRAPH_API_VERSION` (fallback `WHATSAPP_GRAPH_API_VERSION`, default `v27.0`); intercambio server-to-server; validación del ID de Messaging Account y pertenencia del `phone_number_id` a su edge `phone_numbers`; `subscribed_apps`; registro del número normal con PIN transitorio de seis dígitos; coexistencia omite registro y conserva `is_on_biz_app`; token guardado con cifrado Fase 1. Si Meta envía información final sin código intercambiable (por ejemplo, cerrar la pantalla final en vez de presionar Finish), se registra como fallo recuperable y se puede iniciar otra vez. Ningún bearer token, App Secret, PIN ni código se devuelve a la UI.
- `routes/whatsapp.py` define endpoints admin con membresía owner/admin, CSRF y tenant del contexto autenticado (no del JSON): inicio, cancelación, fallo recuperable sin código, completion, toggle y desconexión. Desconectar intenta retirar `subscribed_apps` y siempre desactiva/revoca la copia local aunque Meta no responda.
- `routes/register_admin.py` registra esas rutas para `/admin` y `/b/<slug>/admin`; `templates/admin.html` muestra estado, número, coexistencia y toggle apagado por defecto, y carga el SDK JavaScript oficial al iniciar conexión. `extras.version` se envía como `v5`; el listener acepta solo `https://www.facebook.com` y `https://web.facebook.com` como orígenes exactos y procesa `FINISH`/`FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING`.
- `services/whatsapp/webhooks.py` verifica firma HMAC-SHA256 de `X-Hub-Signature-256` sobre bytes originales con comparación constante. El GET valida challenge/token. El POST persiste/deduplica únicamente `account_update`, mapea `entry.id` (Messaging Account ID) contra datos previamente guardados y registra en estado de negocio nulo cualquier cuenta desconocida. No confía en `business_id` del webhook ni guarda el body. Los eventos de desvinculación conocidos apagan el canal y eliminan el token local.
- `tests/test_whatsapp_meta.py` prueba SQLite: alta/cifrado y apagado por defecto, flujo normal, coexistencia, vínculo tenant/usuario/sesión, cancelación y fallo recuperable de un solo uso, CSRF y que el `business_id` del navegador se ignora, pertenencia de número, firma y deduplicación de eventos desconocidos. `tests_pg/test_whatsapp_storage_live.py` suma pruebas PostgreSQL de onboarding simulado, cancelación y eventos sin asignar; `tests_pg/test_schema_live.py` exige las nuevas tablas. `pyproject.toml` incorpora explícitamente los módulos nuevos a `mypy.files`.

El código Graph usa `urllib` de la biblioteca estándar; no incorpora un cliente o SDK externo. Los tests reemplazan Graph con mocks: no usan credenciales o cuentas reales de Meta. No se implementaron envío de mensajes, Flows, IA, handoff humano ni cambios a reservas/agenda.

### Verificación ejecutada y evidencia pendiente

- SQLite específico, Python 3.12/Windows: `python -m pytest tests/test_whatsapp_storage.py tests/test_whatsapp_meta.py -q --no-cov` — **13 passed**, 0 failed. Inicializa las migraciones SQLite reales. Pytest emitió un warning de permisos al intentar actualizar `.pytest_cache`; no afectó el resultado.
- PostgreSQL real: `python -m pytest tests_pg/test_whatsapp_storage_live.py tests_pg/test_schema_live.py -q --no-cov` — **19 passed**, 0 failed. El módulo de schema comprueba `server_version_num >= 160000`; el entorno de prueba satisface PostgreSQL 16 y aplica migraciones versionadas completas en una base descartable. No es la suite integral de `tests_pg/`.
- Ruff check del alcance editado: una primera ejecución encontró imports, formato y una referencia mal ubicada en pruebas PostgreSQL. Se corrigieron; Ruff volvió a aplicarse con `--fix` y formatter. MyPy: `python -m mypy` — **Success**, 31 source files, incluidos `routes/whatsapp.py`, `services/whatsapp/embedded_signup.py` y `services/whatsapp/webhooks.py`.
- **PostgreSQL real todavía no ejecutado para estos cambios.** Hay pruebas para Actions en `tests_pg`, pero sin nuevo commit/push CI no puede ejecutar este árbol de trabajo. El último resultado citado arriba, Actions #298 en SHA `49e9443…`, solo valida Fase 1; no valida merge `5534203`, hardening ni Fase 2. La validación integral de ambas suites sigue pendiente en una ejecución Linux/Python 3.12/PostgreSQL 16 de GitHub Actions.
- Ruff y formatter se corrieron sobre archivos afectados (no se ejecutó Ruff global). MyPy usó la lista explícita actualizada de `pyproject.toml`. No se corrió la suite general local ni una prueba manual de UI/SDK.

### Configuración Meta y dependencias externas


### Límites y riesgos pendientes antes de habilitar comercios

- El flujo de número normal solicita el PIN en una ventana del navegador, lo envía por HTTPS una vez y no lo conserva. Confirmar en una cuenta de prueba de Meta el orden exacto, requisitos de PIN y elegibilidad de registro; coexistencia no ejecuta `/register`.
- Las operaciones de onboarding Graph son síncronas y tienen timeout de 8 segundos, sin retry automático. Un fallo después de consumir el state/código requiere iniciar un nuevo Embedded Signup; la UI muestra error recuperable mediante un nuevo intento. Validar el comportamiento final del SDK v5 real, el `postMessage` en dominios de Meta y cancelaciones en browser QA.
- El edge de números se consulta en páginas de hasta 100 elementos con cursor, limitado a diez páginas por petición para acotar el trabajo. Cuentas con más de 1.000 números requieren ampliar explícitamente ese límite.
- El webhook almacena metadata mínima y responde tras persistencia, sin cola/worker ni reintento interno. Las reentregas Meta quedan deduplicadas, pero una falla transitoria de aplicación devuelve error HTTP para que Meta reintente. Definir observabilidad, política de retención, rate limiting y alertas antes de producción.
- Se manejan explícitamente eventos de desvinculación conocidos; falta validar contra payloads reales qué eventos de restricciones, calidad, tokens/permisos o cambios de número deben llevar el estado a “requiere atención”. La tabla de intentos registra `last_error_code`, pero los errores de onboarding todavía se devuelven al navegador sin persistir una taxonomía por intento.
- PostgreSQL aún no está validado en CI para las migraciones `008`, servicios, o consultas nuevas. El estado para conectar se debe considerar experimental hasta que una Actions integral pase `tests_pg`, `tests`, Ruff, formato y MyPy con el SHA publicado.
- El manejo de `primary_waac_ids` es opcional y conserva el ID por separado. Meta indica que el modelo de cuentas evoluciona por fases; validar de nuevo los endpoints Graph WAAC cuando Meta habilite su fase correspondiente. No usar el WAAC para sustituir `phone_number_id` en APIs actuales.

### Referencias oficiales de Meta para esta implementación

- [Embedded Signup versions](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/versions/) y [Embedded Signup v5](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/version-5/) — versión vigente, `extras.version`, eventos FINISH, coexistencia y campos v5.
- [Embedded Signup implementation](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/implementation/) — flujo SDK, callback/session info, requisitos del dominio y exchange code.
- [Onboarding customers as a Tech Provider](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/onboarding-customers-as-a-tech-provider/) — exchange, subscription y registro de número.
- [Account model evolution](https://developers.facebook.com/documentation/business-messaging/whatsapp/account-model-evolution/) — distinción Messaging Account/WAAC y fases.
- [Webhook signature validation](https://developers.facebook.com/docs/graph-api/webhooks/getting-started) y [account_update](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/account_update/) — firma y evento recibido.



## Fase 3 — Recepción de mensajes, Inbox/Outbox durable y WhatsApp Flows

Estado: Implementado en rama `feature/whatsapp-foundation-phase1` (4/5 pruebas locales en verde, 1 en depuración; pendiente de CI integral y verificación con cuenta real de Meta).

Componentes implementados:
- Migraciones `031_whatsapp_phase3.sql` (SQLite y PostgreSQL): `whatsapp_inbox_events`, `whatsapp_outbox_messages`, `whatsapp_flow_keys`, `whatsapp_flow_sessions` y columna `appointments.external_customer_id` para soporte BSUID sin teléfono.
- Webhook extendido (`services/whatsapp/webhooks.py`, `routes/whatsapp.py`): recepción de `messages`, `statuses`, `interactive.nfm_reply` y `flows`, con deduplicación y persistencia cifrada previa a HTTP 200.
- Worker asíncrono (`services/whatsapp/worker.py`) y outbox (`services/whatsapp/outbox.py`): procesamiento seguro, clasificación de errores definitivos vs ambiguos, y actualización de estados.
- Flow Endpoint (`services/whatsapp/flows.py`, `/webhooks/whatsapp/flows/<endpoint_token>`): par RSA-2048 por Messaging Account, descifrado RSA-OAEP/AES-GCM, IV invertido en respuesta, manejo de `INIT`, `data_exchange`, `BACK`, `ping` y `error_notification`, conectado al motor `services/appointments.py`.

Limitaciones conocidas:
- La verificación en cuentas reales de Meta (Embedded Signup v5, Flows publicados y mensajería saliente real) queda pendiente de credenciales y aprobación externa.
