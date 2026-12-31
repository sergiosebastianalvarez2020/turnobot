# Modo demo comercial local

## Auditoría y decisiones

- La portada real está en `templates/marketing_home.html`, con sus recursos en `static/marketing.css`, `static/marketing-refinements.css` y `static/marketing.js`.
- Flask se construye desde `application.create_app()`. `routes/__init__.py` coordina los registros y la app existente incluye rutas públicas, comerciales, de cliente y de plataforma.
- La capa SQLite mantenía una ruta fija (`database/appointments.db`). Se agregó una ruta SQLite por app para que el proceso demo use `var/demo/turnobot-demo.sqlite3` sin compartir el archivo normal.
- Las migraciones presentes antes de este cambio llegaban a `migrations/052_billing_notices.sql` y `migrations_pg/030_billing_notices.sql`. No se agregó una migración de plataforma. El esquema efímero de sesiones demo se crea solo dentro del SQLite aislado al iniciar la demo.
- Se reutiliza `services.business_templates.starter_payload()` para presets visuales, `services.appointments` para disponibilidad, reservas y reprogramaciones, y `application.qr_code` para el QR de vista previa.
- Se detectaron SMTP y proveedores directos en notificaciones, reportes, WhatsApp, Google Calendar y proveedores compatibles con OpenAI. En el proceso demo las rutas administrativas y de integraciones no se registran. Los despachadores de email, WhatsApp, IA y Calendar además revisan una compuerta central de demo.
- La página de solicitud sigue usando `/registro`, con su CSRF, validación de términos y aprobación pendiente. La escritura cae en el SQLite local aislado y los despachos email se rechazan. No se crean suscripciones ni activaciones automáticamente.

## Aislamiento y controles

- `DEMO_MODE=1` requiere backend SQLite. Se fija un archivo dedicado dentro de `var/demo`.
- `run_demo.py` borra de su proceso las variables de configuración para SMTP, WhatsApp, Meta, Google, IA y pagos antes de construir Flask. No edita `.env` ni usa credenciales de cliente.
- El registro de rutas demo omite todas las rutas superadmin, admin, OTP, proveedores y workers. El endpoint de login se muestra como deshabilitado.
- Los registros demo guardan hash de sesión efímera, caducidad, vínculo reserva-sesión y códigos de emparejamiento con hash, expiración y uso único.
- El panel demo solo muestra reservas vinculadas a la sesión actual. Cancelar, reprogramar o restablecer requiere CSRF y vínculo de sesión. Restablecer elimina únicamente sus propias reservas ficticias.
- Las reservas demo usan un teléfono reservado `0000000000` y nombre `Visitante Demo`. El visitante recibe la advertencia de no ingresar datos reales.
- El asistente usa respuestas deterministas locales.`r`n- La portada y el registro omiten Google Fonts en demo. En Playwright local, el navegador solo pidió recursos al proceso demo.

## Ejecución local

En PowerShell desde la raíz del worktree:

```powershell
.\.venv312\Scripts\python.exe run_demo.py
```

Si ese entorno virtual no existe en el worktree, usar el Python 3.12 del entorno local disponible:

```powershell
python run_demo.py
```

La primera ejecución aplica las migraciones SQLite existentes al archivo aislado y crea los tres tenants ficticios. La aplicación escucha solo en loopback.

- Portada local: `http://localhost:5050/`
- Entrada demo: `http://localhost:5050/demo`
- Barbería: `http://localhost:5050/demo/barberia`
- Pádel: `http://localhost:5050/demo/padel`
- Estética: `http://localhost:5050/demo/estetica`

Para restablecer el entorno local completo, detener el servidor y borrar únicamente `var/demo/turnobot-demo.sqlite3` junto con los archivos SQLite auxiliares `-wal` y `-shm`. Al iniciar, los seeds se reconstruyen.

## Límites pendientes

- La demo de este cambio es local y no publica `demo.turnobot.net.ar`. El despliegue futuro necesita una instancia/proceso y almacenamiento separados, política de cookies HTTPS y configuración de salida denegada.
- No se integra la UI con la base PostgreSQL de producción. `DEMO_MODE` falla al arrancar si se configura con PostgreSQL.
- Los estilos se revisan con breakpoints y CSS, pero Playwright y axe requieren correr en un entorno con Chromium y dependencias visuales instaladas.

## Evidencia local de esta revisión

Fecha: 2026-12-31. Rama: `feat/demo-commercial-mode`. HEAD base probado: `239435546f7dc662fc8133630f2e50efd3d922b2`. Los cambios siguen sin commit.

- `python -m ruff check .`: correcto.
- `python -m ruff format --check` sobre los 18 archivos Python tocados: correcto.
- `python -m mypy --follow-imports=silent` con los 18 archivos Python tocados pasados explícitamente: correcto.
- Regresión focal (`test_demo_mode`, browser demo, appointments, resources appointments y business onboarding): 31 aprobadas, 73 omitidas y 0 fallidas. Los casos omitidos pertenecen al backend PostgreSQL, ya que `TURNOBOT_PG_URL` no está disponible localmente.
- Último pase específico de demo y navegador tras aislar el nombre de cookie: 7 aprobadas.
- Chromium: widths 320, 375, 390, 768 y 1440 sin overflow, errores JavaScript ni solicitudes fuera del proceso demo.
- axe-core local 4.14.1: 0 violaciones WCAG 2.1 A/AA en la portada, selector de rubro y agenda con reserva.
- `ruff format --check .` global todavía encuentra documentos de auditoría preexistentes sin formato y un documento con bytes que no son UTF-8. El formato de todos los archivos tocados sí pasó.
- No se ejecutó GitHub Actions. No se hizo push, por lo que no hay una ejecución integral ni URL de CI que atribuir a estos cambios.
- El `origin/main` local usado coincide con el HEAD base indicado. `git ls-remote` no pudo autenticar con GitHub en este entorno, así que no se pudo verificar si el remoto avanzó después de esa referencia local.
