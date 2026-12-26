# Revisión de privacidad y términos (/privacidad y /terminos)

Base revisada: `origin/main` tras la integración de la PR #91 (`3bf7d3e`). No se
inspeccionó ni modificó producción. No se realizó merge ni deploy.

## Datos del responsable incorporados (autorizados por el titular)

- **Responsable legal:** Sebastián Álvarez (persona física).
- **Domicilio:** General Roca 76, Belén, Catamarca, Argentina.
- **Correo oficial de soporte y ejercicio de derechos:** `turnobot.sistema@gmail.com`.
- **Fecha de vigencia y versión inicial:** `26/12/2026` (`2026-12-26`).

## Aceptación expresa y versionada y procedimiento Ley 25.326

- **Aceptación de Términos y Condiciones (`terms_acceptances`):** tanto comercios (`/registro`, `/b/<slug>/invitacion/<token>`) como clientes (`/b/<slug>/reservar/confirmar`, `/api/reservar`, `/b/<slug>/api/reservar`) requieren aceptación expresa sin casillas premarcadas ni aceptación implícita, con `terms_version` obligatoria y coincidente con la vigente, validación del lado servidor (`services/legal_acceptance.py`) y registro auditable (`subject_type`, `subject_id`, `business_id`, `appointment_id`, `terms_version`, `privacy_version`, `channel`, `accepted_at`, `ip_address`, `user_agent`). El alta del comercio, la aceptación de la invitación y la reserva del turno registran la aceptación dentro de la misma transacción: si el registro falla, toda la operación se revierte.
- **Separación de consentimientos opcionales y OAuth:** la aceptación de Términos y Condiciones es independiente de la autorización OAuth de Google Calendar, de la verificación de identidad por OTP y de la habilitación opcional de avisos/WhatsApp.
- **Procedimiento de atención de derechos (Ley 25.326, arts. 14 y 16):**
  - Recepción en `turnobot.sistema@gmail.com` con acreditación razonable de identidad sin requerir información excesiva.
  - **Acceso (art. 14):** respuesta gratuita (a intervalos no inferiores a 6 meses salvo interés legítimo acreditado) dentro de **10 días corridos**.
  - **Rectificación, actualización y supresión (art. 16):** resolución dentro de **5 días hábiles** de recibido el reclamo o advertido el error/falsedad, salvo excepciones legales de conservación.

## Evidencia del código

| Tema | Fuentes |
| --- | --- |
| Cuentas, sesiones y cookies | `routes/auth.py`, `application/config.py`, `application/session_crypto.py` |
| Reservas y verificación opcional | `routes/public.py`, `services/appointments.py`, `services/identity/`, `database/customer_identity.py` |
| Consentimiento y scopes de Calendar | `services/google_calendar.py`, `routes/agenda.py`, `templates/admin_agenda_config.html` |
| Sincronización actual sin nombre/contacto del cliente | `services/google_calendar_outbox.py` (`_event`, `process_calendar_outbox`) |
| Función anterior con nombre del cliente | `services/google_calendar.py:sync_appointment_to_google_calendar`; el worker rechaza tareas legacy (`legacy_calendar_task`) |
| Lectura parcial y copia de intervalos, sin títulos/descripciones/asistentes | `services/google_calendar_hybrid.py` (`_FIELDS`, `_snapshot`, `_publish`) |
| Eliminación de copia híbrida | `services/calendar_hybrid_settings.py`, `migrations/039_google_calendar_hybrid.sql`, `migrations_pg/017_google_calendar_hybrid.sql` |
| Desconexión elimina conexión/tokens, sin revocación remota | `services/google_calendar.py:disconnect_google_calendar`; los triggers limpian intervalos; la outbox no se borra con la conexión |
| Separación Calendar / IA (PR #91) | `services/ai.py`, `services/ai_router.py`, `services/ai_data_boundary.py`, `static/app.js`, `docs/CALENDAR_AI_ISOLATION.md` |
| Memoria local estructurada (PR #91) | `services/conversation_flow.py`, `services/conversation_flow_store.py`, `migrations/040_conversation_flow_state.sql`, `migrations_pg/018_conversation_flow_state.sql`, `docs/CONVERSATION_STATE.md` |
| Cifrado de tokens AES-256-GCM | `services/whatsapp/crypto.py` (clave del entorno; no es garantía sobre toda la base o respaldos) |
| Infraestructura documentada | `docs/operations/SERVERS.md`, `DEPLOYMENT.md`, `docs/BACKUPS.md`, `CUTOVER_PROCEDURE.md` |

## Estado de la declaración de uso limitado de Google

Con la PR #91 integrada, las rutas automáticas identificadas entre Google
Calendar y los proveedores de IA quedaron aisladas: la disponibilidad y búsqueda
de turnos se formatean localmente, el router rechaza resultados de agenda antes
de resolver proveedores/reintentos y el historial de chat no se envía a los
modelos. La memoria local de continuidad (`conversation_flow_state`) guarda
únicamente campos estructurados por comercio y token opaco de visitante, con
vencimiento operativo deslizante de 1.800 segundos (sin borrado automático de
filas ni respaldos).

Sin embargo, **no se declara cumplimiento certificado de Google Limited Use**:
1. Fuera de una gestión estructurada activa, el mensaje actual del usuario sigue
   enviándose al proveedor de IA configurado y no se garantiza detectar si el
   usuario copia manualmente datos de Calendar en ese mensaje o en el
   conocimiento del negocio.
2. No se auditó producción, contratos vigentes con proveedores ni se acredita
   eliminación de eventuales transferencias previas a la PR #91.
3. No se configuró ni verificó aún la pantalla de consentimiento OAuth en Google
   Cloud.

## Pendientes operativos

- Confirmar proveedores activos (IA, SMTP, WhatsApp), ubicaciones efectivas y
  acuerdos de tratamiento/transferencia internacional.
- Verificar si el servidor anterior en OCI o sus timers conservan datos o copias
  residuales y completar su limpieza.
- Definir e implementar criterios y procesos verificables de conservación y
  purga por categoría en base de datos (`conversation_flow_state`, outbox,
  referencias de eventos, historiales), logs y respaldos S3.
- Confirmar en producción configuración efectiva de HTTPS, cookies (`Secure`),
  rotación/resguardo de claves y accesos humanos.
- Configurar en la pantalla de consentimiento OAuth de Google Cloud las URLs
  definitivas de `/privacidad` y `/terminos`, el correo `turnobot.sistema@gmail.com`
  y preparar la evidencia/video si se solicita verificación OAuth.

## Pendientes de revisión legal

- Revisión formal por profesional del derecho en Argentina del texto final de
  `/privacidad` y `/terminos` respecto de la Ley 25.326, su decreto reglamentario,
  disposiciones de la AAIP, Código Civil y Comercial de la Nación y Ley 24.240
  cuando resulte aplicable.
- Validar cláusulas de transferencias internacionales de datos según los
  proveedores efectivamente contratados.
- Validar el procedimiento interno y plazos legales de respuesta ante pedidos de
  acceso, rectificación, actualización y supresión recibidos en
  `turnobot.sistema@gmail.com`.

Referencias consultadas:

- https://support.google.com/cloud/answer/13464321
- https://developers.google.com/terms/api-services-user-data-policy
- https://www.argentina.gob.ar/aaip/datospersonales/derechos
- https://www.argentina.gob.ar/aaip/tramites
