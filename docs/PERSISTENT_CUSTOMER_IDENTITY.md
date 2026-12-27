# Identidad persistente de clientes — A-16

## Arquitectura y contratos

Parte de `5504895cdc761ce86c7e85c86ca468ccd0c28abd`. Reutiliza `customers`,
`customer_channels`, `business_customers`, `contact_verifications`,
`customer_sessions`, `trusted_devices`, `customer_consents` y `audit_log`.
No introduce otro registro de clientes, proveedor de autenticación ni worker.

SQLite 044 / PostgreSQL 022 agregan la configuración global singleton,
`customer_sessions.device_id`, `authenticated_at`,
`contact_verifications.session_issued_at` e índices. Son aditivas; las sesiones
antiguas sin dispositivo autenticado no sirven como prueba de identidad.
La configuración persistente nace **deshabilitada**; ningún comercio se activa.

La autorización reside en `services/identity/authorization.py` y se aplica dentro
de la transacción nativa de reservas, también para llamadas de IA o WhatsApp.
El `customer_id` declarado no autentica. Con identidad habilitada, nivel 2/3 y
`block_until_verified`, la API exige OTP confirmado del navegador o una sesión
válida y CSRF; conserva nivel 1 y `allow_unverified_booking` como políticas
explícitas. El operador administrativo utiliza un contexto interno, después de
validar sesión administrativa, membresía del comercio y CSRF.

La API ahora transmite la evidencia OTP que ya transmitía el wizard. El código
solo confirma identidad una vez; su evidencia de primera reserva se consume
atómicamente con reserva, vínculo y aceptación legal. Los fallos de persistencia
real se propagan como error y hacen rollback. Los reintentos idempotentes deben
pertenecer al cliente autenticado: conocer la clave no autoriza datos privados.

## Sesiones y privacidad

Los tokens de sesión y dispositivo tienen 256 bits aleatorios y solo se guarda
SHA-256. Cookies host-only, Path=/, Secure, SameSite=Lax; ambas credenciales son
HttpOnly. Una tercera cookie CSRF legible por JavaScript debe coincidir con su
hash de sesión y con el header `X-Customer-CSRF`. También se rechaza Origin ajeno.
No se utilizan IP ni user-agent para autenticar.

Valores iniciales: absoluto 90 días, inactividad 30 días, dispositivo compartido
12 horas sin cookie persistente, rotación 24 horas, verificación reciente para
acciones de riesgo 15 minutos. Los límites se validan en servidor y formulario.
La rotación conserva la autenticación y vencimiento absolutos; no crea sesiones
infinitas. Las reducciones de plazo absoluto/inactividad afectan sesiones ya
emitidas. Deshabilitar globalmente revoca sesiones y dispositivos: reactivar no
los revive. Las revocaciones y rotaciones se serializan por configuración/cliente.

Logout, olvidar, cambiar identidad, revocar un dispositivo, otros o todos se
ofrecen desde Mis turnos. Las acciones de riesgo requieren OTP reciente. Cerrar
sesión de cliente preserva las sesiones independientes de administración y
superadministración. Bloqueo/fusión/supresión/anónimización impiden reutilizar la
identidad; las FKs y estados existentes se mantienen. El worker limpia como
máximo 500 sesiones y 500 dispositivos por iteración, vencidos/revocados hace
más de 30 días por defecto; no elimina reservas ni aceptaciones legales.

Una cookie de sesión robada sin su dispositivo no autentica. El robo del juego
completo de credenciales vigentes sigue siendo un riesgo propio de cualquier
sesión bearer: HTTPS, protección XSS, vencimientos, step-up y revocación reducen
ese riesgo, pero no permiten prometer detección universal del robo. En equipos
compartidos hay que cerrar sesión; algunos navegadores restauran cookies de
sesión al restaurar ventanas.

Reconocimiento global significa mismo origen de TurnoBot: las cookies host-only
no se comparten con dominios personalizados. Esos dominios requieren verificar
la identidad por separado. Visitar otro comercio no crea vínculo. La operación
de reserva requiere consentimiento explícito para ese comercio y crea el vínculo
en su propia transacción. Historial, métricas y notas nunca se cruzan.

Se conserva la política pública y la aceptación legal versionada existente.
`remember_device` registra consentimiento separado al marcar la casilla;
`identity_link` se limita al comercio y usa la versión de privacidad vigente.
La auditoría de sesiones contiene acciones e identificadores internos, sin
tokens, códigos, destinos OTP, IP ni mensajes privados.

## Web, asistente, WhatsApp y Calendar

`/b/<slug>/cliente` ofrece identidad, dispositivos, próximos turnos/historial y
operaciones de dos pasos. El backend vuelve a comprobar cliente, comercio,
propiedad y disponibilidad al confirmar. Los enlaces y hashes de gestión
existentes siguen funcionando. No se entrega ningún hash de gestión al cliente
autenticado ni al modelo.

El asistente resuelve localmente saludo, Mis turnos, cancelación y reprogramación.
Admite `reservar <servicio> YYYY-MM-DD HH:MM` para servicios sin selección de
recurso, con nombre y teléfono verificados: exige una confirmación explícita que
acepte la versión vigente de los términos. La disponibilidad se comprueba de
nuevo al confirmar. Si hacen falta datos/recurso, conduce al selector nativo
con la identidad ya disponible. La propuesta vence a los cinco minutos y usa
una clave idempotente. Las herramientas del modelo no pueden ejecutar cambios
privados en nombre de la sesión: se resuelven en este flujo local confirmado.

Los datos de perfil autenticado y las conversaciones privadas no se suministran
al modelo. Se descarta el historial cliente y se redactan los contactos/nombre
verificados y cookies cuando el mensaje general de un autenticado llega a IA.
Esto minimiza datos conocidos, no garantiza detectar todo dato personal que una
persona escriba libremente. No cambia prioridades, proveedores, cuotas, circuit
breaker, categorías de alertas ni presupuesto monotónico global A-15 de 30 s.
Las reservas/cambios siguen usando los servicios nativos y su outbox Calendar.

WhatsApp conserva firma del webhook, cifrado Flow, token y sesión. Solo el contexto
de un Flow validado puede reutilizar un canal personal ya verificado, con relación
comercial y consentimiento existentes. BSUID solo, un nombre o teléfono declarado
no vinculan identidades. Las credenciales web y WhatsApp son independientes.
No se implementa una entrega Meta ficticia: el adaptador telefónico sigue
declarando explícitamente que requiere integración de entrega real aprobada.

## Preparación productiva y rollback

Esta entrega no accede a AWS, genera secretos productivos ni activa identidad.
La ausencia de `TURNOBOT_OTP_SECRET` informada en A-15.16 debe reconfirmarse en
un preflight futuro autorizado: no se presenta como diagnóstico actual de AWS.

1. Aprobar CI integral Linux/Python 3.12/PostgreSQL y Quality Gate en el PR.
2. En una intervención autorizada, respaldar PostgreSQL y configuración, comprobar
   restauración en una base aislada y conservar el SHA productivo y manifiestos.
3. Aplicar PostgreSQL 022 mediante el migrador establecido, con web/worker parados
   cuando corresponda. Verificar permisos y ausencia de migraciones pendientes.
4. Un operador debe provisionar y respaldar de forma segura `TURNOBOT_OTP_SECRET`
   y mantenerlo consistente entre web/worker. No imprimirlo ni incluirlo en Git.
   También se necesita una `SECRET_KEY` Flask estable y protegida y HTTPS correcto.
5. Para email, el adaptador reutiliza SMTP existente (`SMTP_HOST`, `SMTP_USER`,
   `SMTP_PASSWORD`, puerto/remitente habituales) con mensajes `sensitive=True`.
   Comprobar entrega real a una dirección de prueba autorizada antes de activar.
   La presencia de variables solo acredita configuración, no entrega operativa.
   WhatsApp OTP requiere cuenta Meta/plantilla y completar el transporte real;
   configurar solo `TURNOBOT_WA_OTP_TEMPLATE` no lo habilita.
6. Habilitar globalmente en superadmin y luego únicamente un comercio de prueba,
   con consentimiento informado, nivel/política elegidos y monitoreo de errores.
   Probar OTP, segundo turno sin OTP, revocación, worker y Calendar con datos
   sintéticos; limpiar solo esos datos. Expandir gradualmente con autorización.

Para volver atrás, deshabilitar globalmente para revocar tokens y deshabilitar
los comercios de prueba mediante controles autorizados. Conservar las tablas,
columnas, hashes y aceptaciones: no ejecutar DOWN destructivo ni restaurar una
base antigua sobre reservas posteriores. Volver al binario/SHA previo requiere
compatibilizar su preflight estricto con los manifiestos de migración ya aplicados;
conservar los SQL aprobados en la release de rollback o preparar una release de
rollback compatible antes de desplegar. No falsificar ni borrar `schema_migrations`.
Verificar salud, worker y reservas antes de reabrir tráfico.

## Validación y límites

Pruebas focales reales de SQLite/PostgreSQL, concurrencia y Playwright HTTPS.
Los transportes externos y proveedores IA se simulan: no se envían notificaciones
reales ni se usa Calendar productivo. Los tests de navegador cubren reapertura
de contexto, nueva instancia Flask/servidor, cookies, reserva y cancelación,
375/768/1440 px y axe-core. Sin baseline visual aprobado, la comparación visual
es inconclusa; un escaneo automático no acredita accesibilidad manual completa.
No se ejecuta suite integral local: GitHub Actions es su fuente de verdad.

Ver [manual de clientes y comercios](manuales/IDENTIDAD_CLIENTES.md).
