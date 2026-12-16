# A-11.68 — Validación y preparación de documentación para GitHub

- Fecha: 2026-12-14
- Base: `docs/audits/A1166_LOCAL_PUBLICATION_AUDIT.md`
- Alcance: auditoría de lectura (sin publicar, sin commit/push, sin modificar archivos auditados, sin tocar producción/credenciales)
- Evidencia: contraste contra código actual (`routes/`, `templates/`, `services/`, `application/`) en HEAD `b5b70ff` (contenido equivalente a `origin/main` #61 según A-11.66)

## 1. Resumen ejecutivo

| Documento | Clasificación | Motivo resumido |
|---|---|---|
| `docs/manuales/GUIA_INICIO_COMERCIOS.md` | **APTO CON CORRECCIONES** | Buen alcance general, pero contiene errores funcionales (login, recordatorios, SMS, QR, recovery) y contradicciones con UI/código. |
| `docs/manuales/FAQ_COMERCIOS.md` | **APTO CON CORRECCIONES** | Mayormente alineada, pero afirma “no hay recordatorios automáticos” pese a script/servicio/UI; incluye detalles de endpoints internos y texto/encoding a corregir. |
| `docs/manuales/MAPA_FUNCIONAL_ADMIN_COMERCIOS.md` | **APTO CON CORRECCIONES** | Mapa útil, pero omite/tergiversa rutas (cancelar no-slug no registrada), mezcla nomenclatura interna y tiene afirmaciones no totalmente verificables. |
| `docs/manuales/CAPTURAS_NECESARIAS.md` | **APTO CON CORRECCIONES** | Checklist útil, pero pide elementos inexistentes (enlace de recuperación en login) y describe pantallas/gráficos con imprecisiones. |

**¿Pueden publicarse juntos?** **No, todavía no.** Pueden publicarse juntos **solo después** de aplicar correcciones coordinadas (especialmente recordatorios, login/recuperación, SMS/QR y rutas de cancelación).

## 2. Matriz de validación por documento

### 2.1 `GUIA_INICIO_COMERCIOS.md`

| Sección / afirmación | Evidencia real | Estado | Corrección necesaria |
|---|---|---|---|
| “Reservas sin cuenta requerida (solo nombre y teléfono); email opcional…” | Wizard público pide nombre/teléfono/email opcional (`templates/reservar_wizard.html`: campos nombre/teléfono/email; `routes/public.py` valida email opcional salvo notificaciones). | OK | Mantener, aclarando “email puede ser requerido si el negocio activa notificaciones por email”. |
| “Ingresar a /admin o /b/<tu-slug>/admin, usuario y contraseña” | Login real usa **email** y contraseña (`routes/auth.py`: `request.form.get("email")`, `check_password_hash`; template `templates/login.html` campo “Correo electrónico”). | **Incorrecto** | Cambiar “usuario y contraseña” por “correo electrónico y contraseña”. |
| “Si es tu primera vez, tu cuenta fue creada por el super administrador” | Existe flujo de invitación/usuarios (`routes/admin.py`/`register_admin.py` usuarios/invitar) y superadmin; no es la única vía visible. | Impreciso | Reformular: “Tu cuenta puede ser creada por el administrador/superadministrador o por invitación”. |
| Panel muestra “Próximos turnos, Servicios disponibles, Horarios de atención” | Admin template contiene secciones Turnos/Próximos turnos, Servicios, Horarios (`templates/admin.html`). | OK (parcial) | Ajustar a nombres reales de secciones visibles (“Turnos”, “Servicios”, “Horarios”). |
| “Configuración del negocio…” campos nombre/tipo/descripcion/zona horaria/duración/intervalo | `routes/admin.py` `admin_update_business_settings` + template admin config (`#configuracion`, slot/interval). | OK | Ninguna. |
| “Servicios ? Gestionar servicios / Añadir nuevo servicio” | Ruta guardar servicio existe (`/admin/servicios/guardar` + slug). UI en sección Servicios (`#servicios`). Texto exacto del botón no verificado. | Parcial | Evitar comillas de UI no verificadas o confirmarlas en captura. |
| “Horarios ? Configurar horarios semanales” / grilla 7 días | `/admin/horarios/guardar` existe; template muestra “Horarios semanales” y grilla. | OK | Ninguna. |
| URL pública `/b/<tu-slug>`; ejemplo `turnobot.tu-negocio.com` | Ruta real `/b/<slug>` (`routes/register_public.py`). Dominio depende de despliegue. | Impreciso | Quitar dominio inventado; usar “`https://<tu-dominio>/b/<tu-slug>` (según dominio configurado)”. |
| “QR se genera automáticamente…” / “se actualiza si cambian tus configuraciones públicas…” | QR se genera al renderizar admin con `generate_qr_code(public_url(...))` (`routes/admin.py`); codifica URL pública. No se “regenera por cambios de horarios/servicios” salvo que cambie URL; la imagen cambia solo si cambia la URL. | **Incorrecto/engañoso** | Aclarar: “El QR contiene tu URL pública; si la URL no cambia, el QR sigue siendo válido. Se muestra/descarga desde el panel”. |
| “Los clientes pueden acceder sin iniciar sesión” | Ruta pública sin login. | OK | Ninguna. |
| Admin turnos: filtrar por estado, cancelar, actualizar estado, reprogramar | Template admin tiene filtro estado + formularios de estado/reprogramación (`templates/admin.html`). Cancelación directa por endpoint existe solo forma slug en registro (`routes/register_admin.py` registra `/b/<slug>/admin/turnos/.../cancelar`; no se halló no-slug). UI usa cambio de estado a cancelado. | Parcial | Decir “cancelar (cambiando estado a Cancelado) o acciones disponibles según pantalla”; no prometer endpoint/botón separado no visible. |
| “Cliente recibe enlaces para gestionar su propia reserva si se proporciona su email” | Existe gestión pública por token (`routes/public_api.py`: `/b/<slug>/turno/<token>`, API cancelar/reprogramar con token). Confirmación email existe (`send_confirmation_email` / business confirmation). No se verificó que el email incluya enlace de gestión con ese texto. | **No verificado / potencialmente incorrecto** | Confirmar plantilla de email real; si no se confirma, decir “puede gestionar con el enlace/token de gestión provisto por el sistema” o validar antes de publicar. |
| “El cliente recibe una confirmación por email/SMS (si están configuradas)” | Confirmación email implementada (`routes/public.py` llama `send_confirmation_email`/`send_business_confirmation_email`). No hay evidencia de envío SMS en flujo revisado. | **Incorrecto (SMS)** | Eliminar SMS o marcarlo como no disponible. |
| “Reservas manuales /admin/turnos/crear” | Existe (registro admin). | OK | Ninguna. |
| “Protección anti-abuso: 5 turnos…” | `services/appointments.py`: `MAX_ACTIVE_BOOKINGS_PER_CONTACT = 5`, enforcement en creación. | OK | Ninguna. |
| “Recordatorios… No hay recordatorios automáticos programados, solo la confirmación inmediata…” | Contradice: `services/notifications.py` define `send_reminder_email`/REMINDER (“Recordatorio: tu turno mañana”); `scripts/send_reminders.py` envía recordatorios (cron ejemplo); UI admin dice “recordatorio 24 h antes” (`templates/admin.html`). | **Incorrecto / contradicción crítica** | Corregir: existen recordatorios por email (requieren SMTP habilitado y ejecución programada del script/operación). No afirmar “no hay”. |
| “Código QR…” (sección 8 FAQ interna guía) | QR generado desde URL pública. | Parcial | Igual que arriba. |

### 2.2 `FAQ_COMERCIOS.md`

| Afirmación | Evidencia real | Estado | Corrección |
|---|---|---|---|
| Clientes no necesitan cuenta | Confirmado. | OK | — |
| “Cancelar/reprogramar… endpoints /admin/turnos/<id>/cancelar o /admin/turnos/<id>/estado” | Estado/reprogramar existen (slug y no-slug). Cancelar: solo se encontró registro slug en `register_admin.py` (no no-slug). UI no expone cancelar dedicado. | Parcial/incorrecto | Quitar endpoints internos o precisarlos; indicar acción real en panel (“cambiar estado / reprogramar”). |
| Límite 5 turnos por contacto | Confirmado (`MAX_ACTIVE_BOOKINGS_PER_CONTACT=5`). | OK | — |
| Horarios en `/admin/horarios/guardar`, slots por duración/intervalo | Confirmado. | OK | — |
| 8 presets de tema y nombres | Confirmado (`application/themes.py` THEME_PRESETS: minimalista, elegante, moderno, corporativo, premium, urbano, claro, oscuro). | OK | Ajustar encoding de tildes (se ve corrupto en archivo). |
| “No hay recordatorios automáticos programados, solo confirmación inmediata…” | Falso/incompleto frente a código: existe `send_reminder_email`, plantilla recordatorio, script `scripts/send_reminders.py`. | **Incorrecto crítico** | Reescribir: confirmación inmediata al reservar; recordatorios disponibles por mecanismo programado (script) cuando SMTP está configurado. |
| QR contiene `/b/<tu-slug>` y se genera automáticamente | `generate_qr_code(public_url)` en admin. | OK | Aclarar dónde se ve (panel/descarga). |
| “El codigo QR no funciona…” checklist | Parcialmente útil; QR depende de URL pública. | Parcial | Evitar culpar a horarios/servicios por QR; separar problemas de reserva vs QR. |
| Vista previa identidad visual en iframes desktop/tablet/mobile, draft en sesión | Confirmado (`admin_visual_identity_preview*`, template admin). | OK | — |
| Puntos automáticos al completar turno | Confirmado (`routes/admin.py`: `loyalty.award_points_for_completed` en transición a completado). | OK | — |
| Ajuste manual puntos `/admin/fidelizacion/<id>/ajustar` | Confirmado. | OK | Considerar lenguaje no técnico para usuarios finales. |
| Recalcular `/admin/fidelizacion/recalcular` | Confirmado. | OK | — |
| Email opcional salvo notificaciones activas | Confirmado por validación en `routes/public.py`. | OK | — |
| Anti-abuso: 5 cupos, idempotencia, rate limit, honeypot | Cupo 5 e idempotencia/honeypot visibles (`routes/public.py`, `services/appointments.py`). Rate limit por IP/negocio mencionado: no se verificó completamente en esta lectura. | Parcial | Mantener lo verificable; suavizar/validar “rate limiting por IP y negocio” antes de publicar como hecho firme. |
| Datos seguros / no se almacenan direcciones completas | Se almacenan nombre/teléfono/email normalizados; dirección no forma parte del flujo revisado. “Seguros/cumple…” es afirmación fuerte. | Impreciso | Evitar promesas absolutas de seguridad/cumplimiento; describir medidas concretas observadas. |
| Email falla pero turno se crea | Confirmado (try/except alrededor de envío en `routes/public.py`). | OK | — |

### 2.3 `MAPA_FUNCIONAL_ADMIN_COMERCIOS.md`

| Fila / afirmación | Evidencia real | Estado | Corrección |
|---|---|---|---|
| Servicios/horarios/config/identidad/recursos/conocimiento/conversaciones/usuarios/fidelización/métricas/WhatsApp | Rutas registradas en `routes/register_admin.py` y handlers en `routes/admin.py`. | OK | — |
| “Cancelar turno … /admin/turnos/<int:appointment_id>/cancelar … /b/<slug>/.../cancelar” | Solo se encontró registro **slug** (`/b/<slug>/admin/turnos/<id>/cancelar`). No se encontró no-slug. | **Incorrecto/incompleto** | Agregar nota “ruta slug registrada; cancelar también puede hacerse por cambio de estado”. O corregir tras validar runtime. |
| “Actualizar estado…” | Confirmado. | OK | — |
| “Reprogramar…” y “Reprogramar con recurso” | Confirmado. | OK | — |
| “Métricas … filtros por estado, rango de fechas” | Template métricas muestra filtros de fecha/rango; estados se muestran como resumen, no filtro de estado como en turnos. | Parcial | Corregir: métricas filtran por rango/fecha; turnos filtran por estado. |
| “Configuración del negocio … /admin/configuracion” (POST) | Confirmado (`methods=["POST"]`). | OK | Aclarar método POST. |
| “Identidad visual media…” | Confirmado (`/admin/identidad/media/<field>`). | OK | — |
| “WhatsApp … webhooks” | Registrados en `register_admin.py` (`/webhooks/whatsapp`, flows). | OK | — |
| Acciones/condiciones detalladas | Muchas coinciden; algunas son interpretativas. | Parcial | Marcar “basado en código” y evitar garantías no contractuales. |
| Formato/encoding | Texto con mojibake (`ConfiguraciÃ³n`, etc.). | Corrección editorial | Normalizar a UTF-8 legible. |

### 2.4 `CAPTURAS_NECESARIAS.md`

| Ítem | Evidencia real | Estado | Corrección |
|---|---|---|---|
| “Login: usuario y contraseña, enlace de recuperación” | Login real: correo electrónico + contraseña (`templates/login.html`). No hay enlace de recuperación. | **Incorrecto** | Cambiar a “correo electrónico y contraseña”; eliminar “enlace de recuperación” salvo que exista. |
| “Panel principal…” | Secciones existen (Turnos, Servicios, etc.). | OK | Ajustar nombres a UI real. |
| “Gestionar servicios / formulario agregar/editar” | Existe sección servicios. | OK | — |
| “Horarios semanales” | Existe. | OK | — |
| “Página pública /b/<slug>” | Existe. | OK | — |
| “Cuarto paso del wizard (confirmación)” | Wizard tiene 4 pasos (`reservar_wizard.html` CURRENT_STEP/step 4). | OK | — |
| “Generación de Código QR” | QR visible en admin (share section), no pantalla separada de “generación”. | Parcial | Renombrar a “Código QR en panel admin (compartir/descargar)”. |
| “Configuración de identidad visual” | Existe. | OK | — |
| “Fidelización (puntos y recompensas)” | Existe. | OK | — |
| “Métricas: gráficos de conteo…” | Métricas usan barras/tablas CSS (`admin_metricas.html`), no gráficos canvas tipo charting complejo. | Parcial | Decir “barras/indicadores visuales de conteos”, no “gráficos” genéricos. |
| Regla PII | Adecuada y alineada con política. | OK | Mantener; agregar “no capturar .env, tokens, URLs internas SSM, IDs sensibles”. |

## 3. Contradicciones entre documentos

1. **Recordatorios automáticos**: Guía y FAQ dicen “No hay recordatorios automáticos programados…”; `services/notifications.py`, `scripts/send_reminders.py` y UI admin (`templates/admin.html`) indican que sí existe capacidad de recordatorio 24 h (supeditada a configuración/ejecución). **Contradicción crítica.**
2. **Login**: Capturas pide “usuario y contraseña + enlace de recuperación”; código usa email+contraseña y no hay recuperación. Guía dice “usuario y contraseña”.
3. **Canal de confirmación**: Guía menciona “email/SMS”; implementación verificada solo email.
4. **QR “se actualiza si cambian configuraciones públicas”** (Guía) vs implementación real (QR codifica URL pública; no depende de horarios/servicios).
5. **Gestión de reserva por cliente**: Guía/FAQ sugieren enlace de gestión por email; existe token/endpoint público, pero no se verificó texto/enlace en plantilla de email.
6. **Cancelar turno**: Mapa lista endpoint cancelar (no-slug + slug) como disponible; registro real hallado solo para slug; UI usa cambio de estado.

## 4. Seguridad y datos sensibles (documentación)

- No se detectaron credenciales reales, tokens, DSN, claves privadas ni PII de clientes en los 4 documentos.
- Contienen ejemplos genéricos (`/b/<tu-slug>`, `turnos@mi-negocio.com`, `XXX-XXXX`) adecuados.
- Riesgo residual: publicar docs con afirmaciones de seguridad absolutas (“datos seguros… cumple…”). Recomendado tono factual.
- **Capturas futuras**: riesgo de PII si se toman en entorno real; la regla de anonimización ya está, pero debe cumplirse estrictamente.

## 5. Funcionalidades/rutas inexistentes o no verificadas en docs

| Afirmación | Resultado |
|---|---|
| Enlace de recuperación en login | **No existe** en `templates/login.html` / `routes/auth.py`. |
| Confirmación por SMS | **No verificada / no evidenciada** en flujo público revisado. |
| “No hay recordatorios automáticos programados” | **Falso** respecto a capacidad existente; ejecución depende de cron/script. |
| Endpoint cancelar no-slug `/admin/turnos/<id>/cancelar` | **No registrado** en `register_admin.py` (solo slug encontrado). |
| Métricas con “gráficos” tipo chart interactivo | **Impreciso**; plantilla usa barras/contadores CSS. |
| QR se regenera/actualiza por cambios de servicios/horarios | **No evidenciado**; QR deriva de URL. |

## 6. Inspección de seguridad: `config_test.py` e `iniciar_test.bat`

### `config_test.py` (riesgo: fuga de secretos por stdout)
- **Qué hace:** carga config y **imprime** `ADMIN_PASSWORD_HASH` y `ADMIN_PASSWORD` (además de DB/public URL) en consola.
- **Riesgo:** aunque no hardcodea secretos, expone valores sensibles si se ejecuta en entorno real; no apto para repo público.
- **Propuesta (sin aplicar):**
  1. Reemplazar por un chequeo no sensible: imprimir solo presencia booleana (`configured=True/False`) y nunca valores/hash.
  2. Enmascarar: mostrar longitud o `***` fijo (pero mejor no mostrar hash).
  3. Mover a script local ignorado (`scripts/local/` o nombre bajo patrón ignorado) o agregar regla `.gitignore` específica si se decide mantener local.
  4. Usar logging local opcional con bandera explícita `--show-sensitive` deshabilitada por defecto y bloqueada en CI (aun así preferible no soportar).
  5. Alternativa segura: convertir en test/diagnóstico que valide claves requeridas sin imprimir valores.

### `iniciar_test.bat` (riesgo: credencial hardcodeada)
- **Qué hace:** setea `ADMIN_PASSWORD_HASH=testhash123` y ejecuta `python run_app.py`.
- **Riesgo:** patrón de secreto hardcodeado (aunque placeholder) y fomenta mala práctica; además fija hash inválido/ambiguous.
- **Propuesta (sin aplicar):**
  1. Eliminar valor hardcodeado; requerir variable externa (`if not defined ADMIN_PASSWORD_HASH ...`).
  2. Cargar desde `.env.local`/`.env.test` (ya ignorado por patrón) mediante script que no se publique, o documentar `set` manual.
  3. Renombrar a `.local.bat` y agregar a `.gitignore` (`*.local.bat` / `iniciar_test.bat`).
  4. Cambiar a modo seguro: solo arranque (`python run_app.py`) y dejar que `build_config`/entorno provea credenciales.

**Recomendación:** no publicar ninguno; si se necesita utilidad, crear versión saneada sin secretos y con salida no sensible.

## 7. Lista de correcciones necesarias (priorizada)

### P0 (bloqueantes antes de publicar)
- Corregir afirmación de recordatorios en Guía y FAQ (contradicción crítica con código/UI/script).
- Corregir login en Guía y Capturas: “correo electrónico + contraseña”; quitar “enlace de recuperación”.
- Quitar “SMS” de confirmaciones (o validar implementación real).
- Corregir/precisar QR (no se regenera por horarios/servicios; se basa en URL pública).
- Corregir mapa: ruta cancelar no-slug no registrada; ajustar métricas (filtros por fecha/rango).

### P1 (importantes)
- Validar si el email de confirmación incluye enlace/token de gestión; ajustar Guía/FAQ.
- Suavizar claims de seguridad (“seguros/cumple”) a hechos observables.
- Eliminar o generalizar endpoints internos en FAQ/Mapa para audiencia de comercios.
- Normalizar encoding/acentos (mojibake visible en FAQ, Mapa, Capturas).
- Unificar terminología (Turnos/Próximos turnos/Configurar horarios semanales).

### P2 (editoriales)
- Corregir typos (“Brecha descripción”, “Qu muestra”, “Puedo…” sin “¿”, “Usa en materiales…”).
- Quitar ejemplos de dominio que puedan confundirse con real.
- Alinear nombre de secciones con capturas reales cuando se tomen.

## 8. Veredicto de publicación conjunta

- **Estado conjunto:** **NO APTO PARA PUBLICAR EN CONJUNTO** en su estado actual.
- **Condición para pasar a “APTO CON OBSERVACIONES” de publicación:** aplicar P0 + revisión P1 en los 4 MD en una misma pasada, luego revalidar contra código/UI.
- **Conjunto mínimo publicable:** los 4 MD juntos (mantienen coherencia) solo tras correcciones; no publicar FAQ/Guía con contradicción de recordatorios.

## 9. Dictamen final

**DICTAMEN: APTO CON CORRECCIONES (los 4 documentos).**

Ninguno presenta secretos detectados, pero los 4 requieren correcciones antes de GitHub por precisión funcional y consistencia. `config_test.py` e `iniciar_test.bat` deben permanecer fuera de publicación; se proponen remediaciones sin tocar archivos en esta auditoría.
