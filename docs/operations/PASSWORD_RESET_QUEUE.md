# Cola durable de recuperación de contraseña

La ruta `/forgot` cifra y guarda una solicitud para **cualquier** dirección. No
consulta la cuenta ni espera a SMTP. El proceso existente
`python -m services.queue_worker` procesa esta tabla en dos hilos separados del
despacho comercial. La tabla `password_reset_queue` no tiene `business_id`
porque la identidad de `users.email` es global; el worker resuelve la cuenta
activa y nunca usa el contexto de un comercio del request. La cola comercial
`notification_queue` y su historial permanecen independientes.

## Configuración y claves

- Definir `PASSWORD_RESET_ENCRYPTION_KEY` como secreto propio y aleatorio de al
  menos 32 caracteres en **web y worker**, antes de habilitar la nueva versión.
  No reutilizar la clave de WhatsApp, IA, Flask ni SMTP. Un ejemplo de
  generación local es `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
  Instalarla por el mecanismo de secretos habitual; no guardarla en Git ni
  imprimirla en logs.
- Se usa AES-256-GCM con nonce aleatorio y HKDF-SHA256; HMAC-SHA256 indexa el
  correo. La base conserva solo el payload cifrado y el hash SHA-256 del token.
  Al finalizar, descartar, agotar reintentos o vencer, el payload se pone en
  `NULL`. Los backups hechos mientras había tareas pendientes pueden contener
  ciphertext; protegerlos con los controles habituales.
- Mantener la misma clave hasta que todas las tareas pendientes terminen o
  venzan. Para rotar, detener nuevas solicitudes, drenar la cola durante una
  hora como máximo, comprobar que no haya filas `queued` o `processing`,
  actualizar la clave en web y worker y reanudar. Perder la clave impide
  recuperar tareas pendientes; el usuario puede solicitar otro enlace.
- SMTP debe estar configurado con STARTTLS válido. El módulo de notificaciones
  rechaza envíos sensibles si falla TLS o la verificación de certificado.

## Despliegue propuesto

1. Respaldar la base y registrar el SHA a desplegar. No hacer la migración
   durante la ejecución de pruebas ni desde el worker.
2. Aplicar **solo en la ventana autorizada** `migrations/036_password_reset_queue.sql`
   para SQLite, o usar `python scripts/migrate_pg.py --dry-run` y después
   `python scripts/migrate_pg.py` para PostgreSQL (`014_password_reset_queue.sql`).
   Las migraciones anteriores no cambian.
3. Configurar la clave idéntica en web y worker; arrancar el worker y verificar
   que su proceso esté activo. Después desplegar/arrancar la web. Un worker
   anterior no consume la tabla nueva.
4. Probar una solicitud con SMTP simulado o una casilla de prueba autorizada.
   Observar conteos por estado, sin consultar ni registrar `payload_encrypted`.
   El worker recupera tareas `processing` abandonadas tras dos minutos.

## Semántica y límites

- Un claim cambia `queued → processing` en transacción. La emisión del hash
  del token y la asociación a la tarea se confirman juntas; tras un reinicio se
  reutiliza el mismo token. La solicitud posterior prevalece sobre una antigua.
  Las tareas desconocidas, desactivadas, vencidas o reemplazadas se descartan.
- SMTP fallido reintenta hasta cuatro veces con backoff de 60, 120 y 240
  segundos. La caducidad de una hora prevalece. Ningún fallo SMTP revierte una
  contraseña que ya fue cambiada.
- SMTP no ofrece confirmación transaccional con PostgreSQL/SQLite. Si el proceso
  muere después de que SMTP aceptó el correo y antes de registrar `sent`, puede
  repetirse **el mismo enlace**. Esto no genera otro token ni amplía su plazo.
- Si la escritura durable falla, `/forgot` conserva la respuesta genérica,
  pero esa solicitud no queda aceptada. Monitorizar errores de cola y
  disponibilidad de la base. La tasa del endpoint sigue limitada.

## Rollback de aplicación

Detener la nueva web y el worker, restaurar el binario anterior y conservar la
tabla y la clave. Las solicitudes pendientes en esta cola quedarán sin procesar
por la versión anterior; volver a desplegar esta versión antes de su vencimiento
permite recuperarlas. No eliminar la tabla, sus filas ni la clave como parte de
un rollback de código. Una reversión de esquema que borre la tabla requiere
aprobación y manejo explícito de las tareas pendientes.
