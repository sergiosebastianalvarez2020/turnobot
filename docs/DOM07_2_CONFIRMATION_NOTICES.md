# DOM-07.2: avisos de confirmación previa

La confirmación previa es opcional por comercio y está desactivada por defecto. El panel Domicilio permite configurar entre 15 y 10080 minutos de anticipación y elegir correo encolado, WhatsApp manual, ambos o sin aviso. Requiere Domicilio autorizado y activo, identidad de clientes habilitada y cifrado configurado para el correo.

El worker crea solicitudes pendientes para reservas domiciliarias vinculadas a clientes verificados, únicamente dentro de la ventana configurada. Cada solicitud conserva fecha, hora, cliente y una clave de aviso. Los correos llevan payload cifrado y una clave idempotente por solicitud y revisión de configuración. La respuesta previa permanece separada del estado operativo de DOM-04. La falta de respuesta nunca cancela la reserva.

Antes de enviar, el worker vuelve a validar autorización, configuración, ventana temporal, estado de reserva, cliente, destinatario, horario y clave de solicitud. Los avisos caducan al iniciar el turno; los obsoletos son fallos terminales, sin reintentos. La invalidación transaccional ya integrada en cancelación y reprogramación elimina la solicitud anterior; una nueva reserva de horario genera otra clave.

En la reserva del panel se ofrece WhatsApp manual cuando existe una solicitud pendiente y vigente. El mensaje se genera con el teléfono actual y debe revisarse y enviarse manualmente. El texto de ambos canales no contiene dirección ni coordenadas. Cuando `PUBLIC_BASE_URL` está configurada, incluye `/b/<slug>/cliente`, sin identificadores de cliente ni tokens públicos de gestión. La página pide verificar la identidad antes de mostrar reservas. Sin ese origen configurado, el texto indica ingresar a la cuenta, sin construir enlaces desde cabeceras del navegador.

La cuenta del cliente muestra la solicitud pendiente, permite confirmar asistencia por la ruta autenticada con CSRF y muestra fecha y hora de la respuesta registrada. Usa las acciones existentes para reprogramar y cancelar. La consulta de horarios toma la modalidad guardada de la reserva, para respetar la agenda domiciliaria. Confirmar asistencia conserva el estado operativo DOM-04. Si una solicitud se elimina por cancelación o reprogramación, deja de mostrarse en el horario anterior.

Migraciones: SQLite 058/059, PostgreSQL 036/037 y la nueva `038_domicilio_confirmation_enabled_boolean.sql`. La 038 convierte `enabled` a BOOLEAN para compatibilidad con el adaptador PostgreSQL, conservando valores y sin reescribir 037. Las inserciones en confirmaciones declaran `RETURNING appointment_id`, porque esa tabla no tiene columna `id`.

El planificador usa el worker existente y su intervalo de sondeo. El momento real del aviso depende de que ese proceso esté activo. La revalidación se realiza inmediatamente antes de invocar el transporte; un cambio concurrente después de esa comprobación puede coincidir con una entrega ya iniciada. Los enlaces de WhatsApp ya copiados o abiertos no se pueden revocar externamente.

Validación local del bloque: `tests/test_dom072_notices.py` — 10 passed, código 0; `tests/visual/test_dom072_panel.py` — 2 passed, código 0 (390 y 1440 px). El grupo previo de regresión focal (avisos, panel, HTTP, invalidación y DOM-04) registró 28 passed y 1 failed; el fallo HTTP se corrigió y su grupo completo volvió a pasar. Los resultados parciales no acreditan una suite integral ni una ejecución nueva en CI. Ruff, formato de los cinco archivos Python de este bloque y `git diff --check` aprobados.

## Cierre de interfaz y PostgreSQL (2027-01-01)

Rama `main`, HEAD `9270128eaaa0ca1e362be540cf2ae7eec8ec4539`, con cambios locales sin commit. No hay ejecución nueva en GitHub Actions para estos cambios.

- `python -m pytest tests/visual/test_dom072_customer.py -q --tb=short -o addopts='' -p no:cacheprovider --basetemp .tmp-dom072-customer-b`: 2 passed, 0 failed, 0 skipped, código 0, en 390/1440 px. OTP simulado con verificación real mediante helper, enlace a cuenta protegida, reserva pendiente sin respuesta, confirmación, persistencia y estado DOM-04 sin cambios.
- `python -m pytest tests/test_dom072_notices.py tests/test_dom072_http.py tests/test_dom072_invalidation.py -k 'not postgresql' -q --tb=short -o addopts='' -p no:cacheprovider --basetemp .tmp-dom072-final-sqlite`: 22 passed, 0 failed, 0 skipped, 8 deselected, código 0.
- `python -m pytest tests_pg/test_dom072_live.py tests/test_dom072_http.py -k 'not sqlite' -vv -x --tb=short -o faulthandler_timeout=60 -o addopts= -p no:cacheprovider --basetemp <temporal_propio>/pytest`: 10 passed, 0 failed, 0 skipped, 8 deselected, código 0. Las variantes SQLite se excluyeron deliberadamente de esta ejecución PostgreSQL.

PostgreSQL se inició con los binarios existentes en un directorio temporal nuevo; se comprobaron `SELECT 1`, `data_directory`, puerto y PID antes de iniciar pytest. Se pasaron variables solo al subproceso de pruebas. El bloque `finally` detuvo el clúster propio mediante `pg_ctl -D ... stop -m fast -w`; se comprobó que el puerto 63026 rechazaba conexiones. Evidencia final (stdout, stderr y código): `%TEMP%/turnobot-dom072-_plrikw4/pytest.stdout.log`, `pytest.stderr.log`, `pytest.exit.txt`. Los intentos anteriores fallidos también cerraron sus clústeres.

Ruff y formato de los archivos Python afectados, MyPy explícito sobre nueve archivos Python, `node --check static/customer_identity.js` y `git diff --check`: código 0. MyPy utiliza la configuración existente; emite notas sobre cuerpos de funciones sin anotaciones. Dictamen: GO LOCAL para DOM-07.2. La validación es focal y local, sin acreditar la suite integral de CI.
