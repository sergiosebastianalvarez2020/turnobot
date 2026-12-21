# SonarCloud · revisión CSRF en application/__init__.py L100

## Reevaluación sobre `origin/main` `302924c` (2026-12-21)

Se reutiliza el inventario y la prueba de navegador de esta auditoría. Entre
`a632db9` (PR #77) y `302924c` (PR #81) no cambiaron `application/__init__.py`,
`routes/agenda.py`, `routes/auth.py` ni el registro de rutas. Los cambios en
`routes/public.py` y `routes/public_api.py` extrajeron validadores de payload;
`services/whatsapp/webhooks.py` extrajo la lógica de encolado, sin mover la
validación de firma de `routes/whatsapp.py`. `extensions.py` sólo cambió el
pruning del rate limiter. El inventario de POST de abajo sigue siendo aplicable.

La factory crea `Flask` y expone `csrf_token` a las plantillas; las vistas
autenticadas por cookie validan `valid_csrf_token` antes de mutar. El token es
aleatorio, se vincula a la sesión, se compara en tiempo constante y se renueva
al establecer la sesión de negocio. El inicio de Google Calendar exige CSRF.
Su GET de retorno sólo entrega el formulario sin intercambiar códigos ni
establecer cookie; el POST valida membresía y consume un estado firmado,
vinculado al usuario y al hash de la sesión mediante un UPDATE condicionado y
de un solo uso, antes de llamar a Google.

Se revisaron las excepciones del inventario: webhooks de WhatsApp con firma
sobre el cuerpo original, APIs públicas de gestión con token de turno y negocio,
reserva JSON sin autoridad de la cookie de operador, y chat que exige objeto
JSON. No se encontró configuración que emita `Access-Control-Allow-Origin` para
orígenes ajenos; la prueba de preflight y tipos simples del inventario sigue
siendo la evidencia dinámica, condicionada a que CORS y el parser no cambien.
En GET, el acceso manual sólo existe bajo las condiciones de desarrollo ya
documentadas; la inicialización de fidelización usa valores fijos y deja el
programa desactivado. No se identificó un GET que conceda autoridad nueva o
ejecute una operación sensible con parámetros del atacante.

Dictamen: `python:S4502` en la creación de `Flask` no demuestra una
vulnerabilidad actual. El analizador no reconoce las verificaciones CSRF de
las vistas ni la defensa específica del callback. Se recomienda resolver la
incidencia manualmente como **False Positive** en SonarCloud, adjuntando esta
auditoría y la evidencia de PR #77; no silenciarla mediante configuración ni
activar Flask-WTF globalmente. Reabrir la evaluación si se añade una ruta
mutante, cambia CORS/parser JSON, el proxy modifica estas políticas o cambia
la semántica de cookies/OAuth.

Validación de esta reevaluación: selección de seis pruebas focales OAuth/CSRF
en Windows; **0 aprobadas, 0 fallidas, 6 omitidas** porque el fixture requiere
PostgreSQL de prueba no disponible en este worktree. No se repitió la suite
integral ni la prueba de navegador, y no se hizo afirmación de aprobación
dinámica nueva. La evidencia previa de PR #77 se conserva abajo.

Rama `audit/sonar-main-csrf`, base `origin/main` en
`8d597c3fbc8d691d35abd1cd3898bdb2f581cd14`. El inventario inicial corresponde a esa base.

## Dictamen

La línea 100 crea la instancia Flask. En las líneas 168–170 la aplicación
expone el generador de tokens a Jinja. Los hooks globales cargan el negocio
y limitan el tamaño de la solicitud. Las vistas deben verificar el token.
`extensions.py` genera un valor aleatorio con `secrets.token_urlsafe(32)` y
compara el valor recibido con la sesión mediante `secrets.compare_digest`.
El login de negocio limpia la sesión y genera un token nuevo en
`routes/auth.py::_establish_session`.

Mantener el hallazgo abierto hasta integrar y verificar la corrección de
Google Calendar. La cobertura en la base era incompleta. La falla
demostrada está en el flujo de Agenda.
No se cambió la política de cookies, la configuración de Sonar ni la fábrica.

## Inventario

Se enumeraron las reglas de `app.url_map.iter_rules()` y sus vistas en
`app.view_functions` con el entorno local de pruebas. Se siguieron las
delegaciones en `routes/register_*.py`, las ramas por método y los controles
anteriores a las operaciones sensibles. El recuento incluye los alias
`/b/<slug>` y las rutas mixtas GET/POST. Es revisión de código con pruebas
selectivas, sin afirmar cobertura dinámica exhaustiva.

En la base había 217 reglas, 140 con POST, sin PUT, PATCH ni DELETE.
De esas 140, 125 verificaban el token de sesión. Tras la corrección, 127
lo verifican. Los dos alias del callback también admiten ahora POST y
validan el estado OAuth de un solo uso. Hay 142 reglas con POST en total.
Las 13 excepciones restantes se detallan abajo.

| Vistas | POST | Evidencia de validación tras el cambio |
| --- | ---: | --- |
| Administración | 55 | `routes/admin.py`, incluidos medios en `_admin_visual_identity_media_locked` y la rama POST de recompensas |
| Dominios | 16 | `routes/business_domains.py`, alta y siete acciones por variante |
| Plataforma | 16 | `routes/superadmin.py`, incluidas las dos lambdas de activar y desactivar proveedor |
| Agenda | 12 | `routes/agenda.py::_csrf_ok` acepta cabecera o formulario. Antes faltaban las dos reglas de conexión |
| Callback de Agenda | 2 | `consume_google_oauth_state` valida el negocio firmado y consume un estado de la sesión administrativa |
| WhatsApp administrativo | 12 | `routes/whatsapp.py`, cabecera `X-CSRF-Token` o formulario según la acción |
| Login y logout de negocio | 4 | `routes/auth.py`, rutas con y sin slug |
| Registro y recuperación | 3 | `routes/auth_public.py`, formulario |
| Invitaciones | 4 | `routes/invitation.py`, aceptación y creación de enlace |
| Reserva guiada y verificación de identidad | 5 | `routes/public.py::_handle_wizard_booking_post`, `public_verify_request` y `public_verify_confirm` antes de usar o establecer la identidad verificada |

### Excepciones al token de sesión

| Reglas POST | Cantidad | Motivo |
| --- | ---: | --- |
| `/api/turnos` | 2 | Consulta, incluso por POST. Exige datos del cliente y token de gestión explícito |
| `/api/reservar` | 2 | Alta pública JSON. Los datos provienen del cuerpo. No usa la sesión del operador ni la identidad verificada del asistente de reserva |
| `/api/cancelar`, `/api/reprogramar`, `/b/<slug>/turno/<token>` | 5 | `routes/public_api.py` exige token de gestión o enlace válido del turno y negocio, también para el canje. La cookie no concede esos permisos |
| `/webhooks/whatsapp` y `/webhooks/whatsapp/flows/<endpoint_token>` | 2 | `routes/whatsapp.py` valida la firma de Meta sobre el cuerpo original antes de procesarlo. Flows también resuelve la clave por token |
| `/chat` | 2 | La cookie conserva la conversación anónima por negocio. `application/requests.py::json_object` exige un objeto JSON. El control depende de rechazar tipos simples y mantener restringido CORS |

Para cada alias de chat, el cliente Flask con sesión anónima y la IA simulada
obtuvo 400 con formulario URL-encoded, multipart y texto plano, antes de llamar
a la IA. El preflight de un origen ajeno carecía de `Access-Control-Allow-Origin`
y el control JSON devolvió 200. Revisar esta excepción si cambia CORS o el
parser. El proxy de producción quedó fuera del alcance. Véase la
[guía CSRF de OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html#disallowing-simple-content-types).

En GET se revisó en particular el callback OAuth. `/b/<slug>/manual-access`
solo establece una sesión en el entorno de capturas de desarrollo con
habilitación explícita, base de manual y loopback (`routes/auth.py`).
La vista de fidelización puede inicializar la configuración ausente con
valores fijos y el programa desactivado (`database/database.py:1678`).
No acepta cambios de configuración por GET. La inicialización de cachés,
tokens de formulario y contexto de sesión tampoco autoriza cambios de negocio.

## Google Calendar

Se revisaron `/admin/agenda/google-calendar/conectar` y
`/admin/agenda/google-calendar/callback`, también con el prefijo `/b/<slug>`.
Antes, conectar ignoraba el CSRF y la firma del estado identificaba al negocio
sin vincular el intento a una sesión. Con dos clientes Flask autenticados como
el mismo usuario, el servidor aceptaba tanto el retorno de otra sesión como el
segundo uso del estado. Ambos alcanzaban el intercambio simulado.

- El inicio exige `_csrf_ok()`. Registra el hash del estado y un límite de
  diez minutos en la sesión persistente. Un nuevo inicio reemplaza al anterior.
- El GET de retorno sirve un formulario sin recursos externos con
  `Cache-Control: no-store` y `Referrer-Policy: no-referrer`. Limpia la URL
  del historial con JavaScript y envía un POST local. Hay un botón para
  continuar manualmente. El GET no autoriza ni intercambia códigos.
- El POST exige sesión administrativa activa, membresía y estado firmado para
  el mismo negocio. Un único UPDATE condicionado por usuario, sesión, hash y
  vencimientos retira el estado. Solo se continúa si se actualizó una fila y
  se confirmó la transacción. Una denegación de Google o un fallo del
  intercambio también requieren un nuevo inicio. Véase el
  [RFC 9700, sección 2.1](https://www.rfc-editor.org/rfc/rfc9700.html#section-2.1).

### Comprobación en navegador

Chromium 156 con Playwright, Flask local sobre HTTPS y la cookie real de
sesión con `SameSite=Strict`, `Secure` y `HttpOnly`. El cliente inició sesión,
obtuvo la URL de autorización y navegó desde una página de consentimiento
simulada en `https://provider.test` al URI de retorno generado por TurnoBot.
Se usaron cuenta de prueba, certificado local y canje simulado.

| Paso | Cookie de sesión | HTTP | Intercambios acumulados |
| --- | --- | ---: | ---: |
| Antes del cambio de navegador, GET cross-site | Ausente | 302 a login | 0 |
| Tras la corrección, GET cross-site | Ausente | 200 | 0 |
| POST del formulario desde el mismo origen | Presente | 200 | 1 |
| Nuevo retorno con el mismo estado, POST | Presente | 403 | 1 |

### Validación focal de cierre

- 16 aprobadas, 0 fallidas, 0 omitidas, 0 errores y 4 subpruebas aprobadas.
  Se deseleccionaron 101 casos. Se ejecutaron únicamente los tests de
  conexión y callback, denegación por membresía y compatibilidad de la
  ventana de migraciones. Ruff check y formato pasaron en los siete Python
  modificados. La validación integral corresponde al workflow del PR.
- Token CSRF ausente o incorrecto en ambos alias del inicio, 400. Estado
  inválido, de otra sesión, vencido al segundo 600 o reutilizado, 403.
  En SQLite y PostgreSQL 18 temporal, dos clientes sincronizados con copias
  de la misma cookie y códigos distintos obtuvieron un 200 y un 403, con
  una sola llamada al intercambio por motor.
- Diagnóstico separado de SQLite. La selección inicial anterior al cierre
  produjo 37 aprobadas, 7 fallidas y 5 omitidas. Las siete fallaron durante
  `setUp` al insertar de nuevo `businesses.id = 2` en la misma base.
  Esos siete casos de fidelización y membresías pasaron con la fixture
  `sqlite_temp_db` por caso, sin modificar sus aserciones. Las cinco omisiones
  requerían PostgreSQL. La selección previa de 49 ya había pasado con la
  infraestructura de PostgreSQL habilitada. No se repitió completa.

### Condiciones para una futura instalación

Aplicar la migración PostgreSQL 015 (SQLite 037 en ese backend) antes de
usar el flujo. Añade dos columnas opcionales a `sessions`. La ventana
histórica 001–010 sigue excluyendo las migraciones posteriores. Ninguna
base persistente se modificó para la validación.

Comprobar en el entorno de destino que el URI registrado en Google coincida
con el que genera el servicio, en el host que tiene la cookie y la ruta del
negocio correcto. El ensayo comprueba el comportamiento entre sitios en un
navegador real. Quedan fuera las credenciales, el consentimiento real de Google,
la configuración del proxy y la escritura de tokens reales.
