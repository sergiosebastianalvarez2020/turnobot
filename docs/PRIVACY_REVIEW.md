# Revisión de privacidad para /privacidad

Base revisada: `08fb147` (origin/main). La página es una propuesta con faltantes
visibles, pendiente de revisión del texto definitivo. No desplegar ni hacer merge
antes de esa revisión. No se inspeccionó ni modificó producción.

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
| Cifrado de tokens AES-256-GCM | `services/whatsapp/crypto.py` (clave del entorno; no es garantía sobre toda la base o respaldos) |
| Infraestructura documentada | `docs/operations/SERVERS.md`, `DEPLOYMENT.md`, `docs/BACKUPS.md`, `CUTOVER_PROCEDURE.md` |
| Mensajes y resultados de herramientas a proveedores de IA | `services/ai.py`, `services/ai_router.py`, `services/ai_providers/` |

## Bloqueo de la declaración de uso limitado de Google

No se identificaron integraciones que envíen Calendar a publicidad. Sin embargo,
`services/appointments.py` aplica `calendar_availability` a la disponibilidad;
`services/ai.py:_execute_consultar_disponibilidad` devuelve esos horarios y
`_run_tool_iteration` agrega resultados de herramientas a `contents` para
`_generate_with_router`. Hay por tanto un flujo de información derivada de Calendar
a proveedores de IA en modo híbrido. No se puede afirmar que no hay transferencias
a IA. No se modificó este comportamiento como parte de la página.

Antes de declarar cumplimiento, revisar y resolver ese flujo, los consentimientos
y las condiciones de los proveedores. La ausencia de entrenamiento o usos
secundarios por proveedores no puede acreditarse leyendo solo este repositorio.

## Pendientes del responsable antes de aprobar y desplegar

- Identidad legal/razón social, domicilio y correo de privacidad. El WhatsApp
  comercial de la portada no se presume canal de ejercicio de derechos.
- Proveedores activos, contratos, destinos y mecanismos de transferencias
  internacionales; confirmar datos residuales y timers de OCI.
- Criterios por categoría para conservación y eliminación en base, logs y
  respaldos. No se promete un plazo que el código no implementa.
- Procedimiento verificable de atención de derechos y supresión completa de
  datos de Calendar, referencias de eventos, outbox y copias.
- Confirmar configuración efectiva de HTTPS, cookies, claves y accesos.
- Al publicar la política aprobada, configurar su misma URL en la pantalla de
  consentimiento OAuth y confirmar dominio y nombre de aplicación. Esta tarea
  no modifica Google Cloud ni inicia un trámite de verificación.

Referencias consultadas:

- https://support.google.com/cloud/answer/13464321
- https://developers.google.com/terms/api-services-user-data-policy
- https://www.argentina.gob.ar/aaip/datospersonales/derechos
- https://www.argentina.gob.ar/aaip/tramites
