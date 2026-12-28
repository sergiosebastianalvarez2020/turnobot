# Despliegue

## Dependencias del entorno activo

Antes de cambiar el SHA o reiniciar la aplicación, sincronizar las dependencias
de `requirements.txt` en el virtualenv que utiliza systemd y ejecutar, desde la
raíz del checkout y con ese mismo intérprete:

```bash
python -m pip check
python -c "import phonenumbers; import services.identity.verification"
```

Un checkout actualizado y `/health` exitoso no demuestran que las dependencias
de rutas cargadas bajo demanda estén instaladas. `phonenumbers` ya está fijado
en `requirements.txt`: su ausencia impide reservas con identidad/OTP habilitados.
No deshabilitar esos controles para compensar una dependencia faltante. Si la
comprobación falla, corregir el entorno mediante el procedimiento autorizado
antes de desplegar; no continuar con un virtualenv incompleto.

## Configuración

El archivo `.env` debe contener `FLASK_ENV=production`, `COOKIE_SECURE=1`,
`SECRET_KEY`, `ADMIN_PASSWORD_HASH`, `PUBLIC_BASE_URL` (origen HTTPS canónico),
`GEMINI_API_KEY` y, en OCI, un `DATABASE_URL` válido de PostgreSQL. Nunca debe
publicarse.

OCI producción requiere una `DATABASE_URL` válida de PostgreSQL. Si falta, está
vacía, malformada o usa un esquema distinto de PostgreSQL, el arranque falla
con un error explícito; nunca hay fallback silencioso a SQLite. En desarrollo
y tests, SQLite solo se habilita mediante `DB_BACKEND=sqlite` explícito.

## Imágenes de identidad visual

Las imágenes se guardan fuera del repositorio mediante `TURNOBOT_MEDIA_DIR`.
En AWS EC2, configurar estas dos variables en `/etc/turnobot.env`, compartido
por `turnobot.service`, los procesos de backup y el proceso manual de
restauración:

```dotenv
TURNOBOT_MEDIA_DIR=/var/lib/turnobot/media
TURNOBOT_MEDIA_LOCK_PATH=/var/lib/turnobot/.media.lock
```

La ruta del lock es canónica: corresponde al archivo `.media.lock` junto al
directorio configurado de media. Las rutas relativas se normalizan contra la
raíz del checkout, no contra el directorio de trabajo de cada proceso;
`media_lock_path()` rechaza valores que no coincidan con esa ruta. Si se omite
`TURNOBOT_MEDIA_LOCK_PATH`, el mismo archivo canónico se deriva del único
`TURNOBOT_MEDIA_DIR`; no hay fallback por proceso. Si se omite también
`TURNOBOT_MEDIA_DIR`, desarrollo usa `~/.turnobot/media` y su lock hermano.
En producción, definir ambas variables explícitamente con rutas absolutas y
fuera del checkout. El soporte para rutas relativas normalizadas es solo una
facilidad de desarrollo; la configuración real de `/etc/turnobot.env` debe
verificarse durante el despliegue.

Antes de iniciar los procesos, crear la estructura persistente y asignarla a
`ubuntu:ubuntu`:

```bash
sudo install -d -o ubuntu -g ubuntu -m 0750 /var/lib/turnobot
sudo install -d -o ubuntu -g ubuntu -m 0750 /var/lib/turnobot/media
```

El padre `/var/lib/turnobot` y `media/` deben ser `ubuntu:ubuntu`, modo `0750`.
El lock se crea bajo demanda como `ubuntu:ubuntu`, modo `0600`; el proceso no lo
elimina ni reemplaza. También se crea el archivo auxiliar
`.media.lock.gate`, con el mismo propietario y modo, para coordinar la admisión
de escritores entre threads. `ubuntu` debe poder buscar/escribir en el padre
para crear ambos archivos y leer/escribirlos. Si no puede abrirlos o crearlos, el proceso falla
explícitamente y no opera sin lock. No cambiar permisos, borrar ni reemplazar el
archivo mientras pueda haber procesos activos; mantenerlo persistente tras
reinicios.

La espera para adquirir el lock tiene límites configurables, independientes del
tiempo que dura la operación una vez adquirido:

```dotenv
TURNOBOT_MEDIA_LOCK_INTERACTIVE_TIMEOUT_SECONDS=30
TURNOBOT_MEDIA_LOCK_LONG_TIMEOUT_SECONDS=300
```

El primer valor limita las escrituras interactivas de imágenes y configuración;
30 segundos deja margen para una operación de aplicación en curso sin mantener
una petición HTTP bloqueada indefinidamente. El segundo se aplica a backups y
restauraciones; 5 minutos permiten que una escritura interactiva termine, pero
evitan esperar indefinidamente por otra tarea larga. Si se agota el plazo, la
operación falla explícitamente y puede reintentarse. Son límites de adquisición,
no de duración del backup/restauración. Los valores deben mantenerse alineados
con los timeouts del proxy y de systemd.

Los drop-ins propuestos, no instalados, están en
`deploy/systemd-aws-proposal/`: `turnobot.service.d/media-lock.conf` y
`turnobot-backup.service.d/media-lock.conf` cargan `/etc/turnobot.env` y fijan
`User=ubuntu`/`Group=ubuntu`. El servicio manual
`turnobot-backup-recovery-set.service` captura PostgreSQL y media bajo el mismo
lock. Para restaurar, `turnobot-media-restore.service` carga el mismo archivo y
un archivo operativo adicional `/etc/turnobot-media-restore.env`, que contiene
solo `TURNOBOT_MEDIA_RESTORE_TARBALL=/ruta/al/backup.tar.gz` (no secretos).
Revisar e instalar estos archivos requiere el procedimiento y autorización
operativos habituales; no se instalan automáticamente.
Proteger `/etc/turnobot.env` con permisos que permitan lectura al usuario
`ubuntu` sin exponerlo a otros usuarios (por ejemplo, propietario `root`,
grupo `ubuntu`, modo `0640`). No imprimir ni registrar su contenido. El archivo
de restore debe tener permisos equivalentes y contener únicamente la ruta del
tarball, no credenciales.

Luego de cualquier cambio de configuración, el operador debe recargar systemd y
reiniciar el servicio según el procedimiento normal de despliegue. No se debe
confiar en la ruta por defecto (`~/.turnobot/media`) para una sustitución de
instancia o recuperación: es persistente solo mientras se conserve el volumen
o filesystem que la contiene. La documentación no identifica si
`/var/lib/turnobot/media` está en el filesystem raíz, dentro de un volumen o en
un punto de montaje independiente; no asumir que existe un EBS dedicado. Las
unidades propuestas omiten intencionalmente `RequiresMountsFor=` hasta que el
montaje previsto se confirme en una ventana operativa autorizada. Los backups
de PostgreSQL y el envío de dumps a S3 no incluyen `/var/lib/turnobot/media`; la
propuesta de backup periódico de media vive en
`deploy/systemd-aws-proposal/turnobot-backup-media.service` y `.timer` (05:00 UTC,
deshabilitado hasta aprobación y cutover). Ver [docs/BACKUPS.md](docs/BACKUPS.md)
y [deploy/systemd-aws-proposal/README.md](deploy/systemd-aws-proposal/README.md).

Las cargas conservan los topes por campo: logo 512 KB, favicon 64 KB y portada
y fondo de cabecera 2 MB cada uno. El máximo global de 512 KB sigue vigente
para el resto de rutas; el endpoint autenticado de imágenes permite solo el
tamaño del campo solicitado más 64 KB para la envoltura multipart.

## Migraciones PostgreSQL

El router adaptativo A-15 agrega las migraciones PostgreSQL 020/021 y SQLite
042/043. Su arquitectura, activación, validación y rollback sin eliminar tablas
están documentados en [ADAPTIVE_AI_ROUTER.md](docs/ADAPTIVE_AI_ROUTER.md).
Estas migraciones requieren una ventana de despliegue autorizada; publicar el PR
no las aplica a producción.

El arranque solo aplica `migrations_pg/001_initial_schema.sql` a una base vacía.
Si ya existe `businesses`, asume que el esquema está actualizado y no aplica
migraciones incrementales. Los cambios de esquema tienen un proceso EXPLÍCITO,
separado del arranque:

```powershell
# La CLI carga `.env` (igual que la app) y `--url` es opcional si
# `DATABASE_URL` ya está en el entorno o en `.env`.
python scripts\migrate_pg.py --dry-run   # revisar
python scripts\migrate_pg.py             # aplicar
```

La URL también puede fijarse explícitamente con `--url "$env:DATABASE_URL"`.
Para acotar la espera del advisory lock, agregar `--lock-timeout SEGUNDOS`
(por defecto 60 s; debe ser estrictamente mayor que 0).

Flujo recomendado: backup → dry-run → aplicar → verificar → arrancar.

El runner (`database/pg_migrator.py`) mantiene `migrations_pg/` versionada y
registra en `schema_migrations` (`version`, `name`, `checksum`, `applied_at`):

- Aplica migraciones pendientes (`migrations_pg/00N_nombre.sql`) en orden
  determinista, cada una en su propia transacción (rollback si una falla).
- Nunca repite una ya aplicada; falla ante checksum modificado, huecos de
  versión o un registro más nuevo que el código.
- En una base vacía aplica `001_initial_schema.sql` y lo registra.
- Si la base ya fue bootstrapeada por el arranque (001 completo, sin
  `schema_migrations`) **y solo existe la migración 001**, registra el baseline
  sin re-ejecutarlo y continúa.
- Si la base tiene 001 completo, falta `schema_migrations` **y se descubren
  migraciones posteriores a la 001**, el runner falla con `MigrationError`
  explicando la pérdida de metadata. No es posible determinar si las
  migraciones posteriores ya fueron aplicadas (p.ej. `ALTER TABLE` sin `CREATE
  TABLE` detectable). Requiere intervención manual: restaurar backup o
  reconstruir metadata antes de continuar.
- Un esquema parcial produce un error explícito sin tocar DDL.
- **Verificación de "esquema completo" solo por nombre (D11):** tanto la
  clasificación del baseline (`_classify_against_baseline`) como el bootstrap
  (`database/database.py::_init_postgresql`) comprueban **nombres** de tablas
  (`information_schema.tables`) e índices (`pg_indexes`), no columnas, `CHECK`,
  `NOT NULL`, claves foráneas, `UNIQUE` ni la definición real de los índices. Una
  base con todos los nombres esperados pero a la que le falte una columna o un
  constraint se clasifica `complete`. Para una comprobación estructural completa,
  usar una verificación externa (p. ej. `pg_dump --schema-only` contra un baseline
  conocido).
- **`migrations_pg/001_initial_schema.sql` congelado:** no debe editarse
  retroactivamente. El runner compara el SHA-256 del archivo **completo**
  (comentarios incluidos) contra el registrado en `schema_migrations`, de modo que
  cualquier edición —aunque sea de un comentario— provoca `MigrationError`
  (checksum modificado) en bases que ya registraron la 001. Por eso su encabezado
  puede quedar desactualizado respecto al número de archivos de `migrations/`.
- Usa un advisory lock compartido con el bootstrap para serializar ejecuciones
  concurrentes, con una espera **acotada**: por defecto 60 s, configurable con
  `lock_timeout` (`run_migrations`/`apply_pending_migrations`) o el flag
  `--lock-timeout SEGUNDOS` de la CLI. Si otro runner
  o el bootstrap retiene el lock más tiempo, la ejecución falla con
  `MigrationLockTimeout` en lugar de quedarse bloqueada indefinidamente.
- **Alcance global del advisory lock (D17):** la clave (`_PG_SCHEMA_LOCK` =
  `6076853768564197445`) es un `bigint` constante compartido entre el runner y el
  bootstrap. En PostgreSQL, los advisory locks identificados por un `bigint` tienen
  **alcance global al servidor**, no por base de datos. En un despliegue con
  múltiples bases en un mismo servidor PostgreSQL, migraciones o bootstraps de
  distintas bases se serializan entre sí hasta el límite de espera (60 s o
  `lock_timeout`). Esto no afecta a despliegues single-database-per-server.
- **Seguridad del directorio de migraciones (D13):** por defecto, el runner solo
  acepta directorios dentro del repositorio (`BASE_DIR`). El directorio oficial
  `migrations_pg/` funciona sin flags adicionales. Para usar un directorio
  externo (p.ej. en tests o desarrollo), se debe autorizar explícitamente con
  `--allow-external-migrations-dir` en la CLI o `allow_external=True` en la
  API Python. Un directorio externo sin autorización produce `MigrationError`
  **antes** de conectar a PostgreSQL, adquirir locks o ejecutar SQL. La
  autorización solo permite cambiar la ubicación del SQL; **no** desactiva las
  validaciones de nombres, huecos, checksums, versiones ni downgrades.

### Restricción del parser SQL

`split_sql_statements` (el parser que parte el `.sql` en sentencias) NO soporta:

- Cuerpos procedimentales `$...$` (funciones/`DO`/configuración con `$$...$$`):
  el parser parte por `;` y un `$$` no cerrado produce SQL inválido o
  sentencias truncadas.
- `SET TRANSACTION` ni `SAVEPOINT` (y el runner descarta `BEGIN`/`COMMIT`/
  `ROLLBACK` propios del archivo para conservar la atomicidad por migración).

### Incompatibilidad de `CONCURRENTLY` (D16)

El runner aplica cada migración en una única transacción. PostgreSQL no permite
ejecutar `CREATE INDEX CONCURRENTLY`, `DROP INDEX CONCURRENTLY` ni
`REINDEX CONCURRENTLY` dentro de un bloque transaccional, así que una migración
que los use fallará siempre. `DEPLOYMENT.md` documenta otras restricciones del
parser (`$...$`, `SET TRANSACTION`, `SAVEPOINT`) pero **no** menciona ésta.

Si se necesitara un índice concurrente en el futuro, la migración debe aplicarse
fuera de este runner (ej. `psql -d "$URL" -c "CREATE INDEX CONCURRENTLY ..."`
como paso manual documentado), o bien se debe introducir un modo explícito de
ejecución no transaccional. Hasta entonces, se recomienda crear índices con
`CREATE INDEX` estándar dentro de las migraciones del runner.

Las migraciones deben ser **DDL puro** (una o más sentencias `CREATE`/`ALTER`/
`DROP`/`COMMENT`/`GRANT`, terminadas en `;`). Si se necesitara un cuerpo
procedimental, hay que migrar el esquema por otro medio y documentar el cambio
aquí; el parser no se va a ampliar para cubrirlo.

Cualquier cambio de esquema se agrega como un nuevo archivo
`migrations_pg/00N_nombre.sql` (N = siguiente versión) y se aplica con este
runner; `001_initial_schema.sql` no debe editarse retroactivamente.

### Convención de nombres de migraciones (D1/D10)

Los archivos de migración en `migrations_pg/` deben seguir estrictamente el formato:

```
<versión>_<nombre>.sql
```

- **Versión**: número entero de **al menos 3 dígitos** (p.ej. `001`, `002`, `010`, `1000`). No hay límite superior arbitrario (no está restringido a 999).
- **Nombre**: debe empezar con una **letra ASCII** (`A-Z` o `a-z`), seguida de letras, dígitos o guiones bajos (`_`). Ejemplos válidos: `initial_schema`, `add_widgets`, `fix_user_bug`.
- **Extensión**: obligatoriamente `.sql`.

**Ejemplos válidos:**
- `001_initial_schema.sql`
- `002_add_widgets.sql`
- `010_fix_user_bug.sql`
- `1000_add_big_feature.sql`

**Ejemplos INVÁLIDOS (producen MigrationError):**
- `schema.sql` — falta prefijo de versión
- `002_2badname.sql` — el nombre empieza con dígito
- `2024_01_01_fix.sql` — prefijo tipo fecha, el nombre empieza con dígito
- `1_initial.sql` — versión con menos de 3 dígitos
- `001_.sql` — nombre vacío

Los archivos que **no** tienen extensión `.sql` se ignoran silenciosamente (p.ej. `notes.txt`, `README.md`).

Cualquier archivo `.sql` que no cumpla el patrón provoca `MigrationError` **explícito** antes de tocar la base de datos (D1). Esto evita que migraciones mal formadas pasen desapercibidas.

El orden de aplicación es **numérico por versión** (orden natural de enteros). Las versiones deben ser **contiguas desde 1** sin huecos ni duplicados.

## Arranque

```powershell
venv\Scripts\pip.exe install -r requirements.txt
venv\Scripts\python.exe wsgi.py
```

En Windows, `scripts\run_production.ps1` ejecuta el mismo proceso desde la raíz.
Para reinicio automático, usar el Programador de tareas o NSSM con ese script.

## HTTPS y proxy

Waitress debe quedar escuchando solo en `127.0.0.1`. Exponer al público mediante
IIS, Caddy o Nginx con certificado TLS. El proxy debe reenviar tráfico a
`http://127.0.0.1:5000` y permitir únicamente HTTPS desde Internet.

### Cookie de sesión y HTTPS

La cookie de sesión se marca como `Secure` únicamente si el `.env` define
`COOKIE_SECURE=1` (requerido en producción). NO debe desactivarse para "hacer
funcionar" la cookie en HTTP local de pruebas: eso debilita la protección y
puede exponer la sesión en tránsito. Si la cookie no llega en un entorno, el
problema se resuelve sirviendo la app por HTTPS detrás del proxy, no
desactivando el flag. La aplicación nunca desactiva esta protección por sí sola.

### IP del cliente y rate limiting

La aplicación no confía en `X-Forwarded-For` ni `X-Real-IP` por defecto.
Si existe exactamente un reverse proxy confiable delante de Waitress, configurar
`TRUSTED_PROXY_COUNT=1`; para una cadena de dos proxies confiables, usar `2`.
El valor debe coincidir con la cantidad real de proxies controlados por el
operador. No activarlo si la aplicación recibe tráfico directo de Internet:
un cliente podría falsificar su IP mediante cabeceras reenviadas. ProxyFix solo
se activa cuando `TRUSTED_PROXY_COUNT` es mayor que cero.

### HTTPS para la identidad persistente en AWS

En EC2, Nginx termina TLS y envía a Waitress el `Host` efectivo y
`X-Forwarded-Proto` con el esquema que observó. Waitress 3 elimina las
cabeceras reenviadas que no estén autorizadas. Si se ejecuta con el `ExecStart`
anterior, Flask puede ver `http` mientras el navegador envía un `Origin` HTTPS.
El control CSRF de identidad rechaza entonces escrituras legítimas.

El [drop-in propuesto](deploy/systemd-aws-proposal/turnobot.service.d/nginx-https.conf)
mantiene la escucha en `127.0.0.1:5000` y autoriza exclusivamente
`X-Forwarded-Proto` del Nginx que conecta desde `127.0.0.1`. Antes de instalarlo,
verificá que el virtual host Nginx conserva estas directivas:

```nginx
proxy_pass http://127.0.0.1:5000;
proxy_set_header Host $host;
proxy_set_header X-Forwarded-Proto $scheme;
```

Validá el `ExecStart` efectivo y el healthcheck HTTPS después del reinicio de
web. Antes de reactivar el piloto, verificá el POST de una sesión de prueba con
su CSRF, el rechazo con Origin ajeno y con CSRF ausente, y la reserva posterior
sin otro OTP. Si el arranque falla, retirá únicamente el drop-in nuevo y
restaurá el estado anterior del piloto. La configuración de PostgreSQL y el
registro de migraciones siguen su propio procedimiento de recuperación.

Los límites actuales son 10 intentos de login por IP, 20 mensajes de chat por
IP/negocio y 60 solicitudes por IP/endpoint/negocio para la API pública.
El tenant se obtiene del slug resuelto por la aplicación, nunca de datos del cliente.

El rate limiting usa memoria del proceso: se pierde al reiniciar y distintos
workers pueden tener buckets independientes. Para escalar horizontalmente se
necesitará posteriormente un almacenamiento compartido, como Redis.
El arranque documentado con `wsgi.py` usa un único proceso Waitress (sus threads
comparten el estado). Con más de un proceso, los límites no son globales; además,
el tope de claves puede expulsar buckets activos bajo tráfico de muchas IPs.

## Gestión pública de turnos

Al crear un turno, la API devuelve un `management_token` aleatorio. Debe
conservarse y enviarse en el cuerpo POST para cancelar o reprogramar junto con
`appointment_id`. Solo se almacena su hash SHA-256.

Para cancelar o reprogramar, el `management_token` es OBLIGATORIO y el único
factor de gestión: sin él, el turno no se modifica (el par nombre+teléfono ya
no autoriza). Se compara el hash SHA-256 del token contra
`management_token_hash` del turno, scoped por negocio y solo si el turno está
confirmado. El `appointment_id` por sí solo — incluso enumerando IDs — no
autoriza ninguna operación sobre turnos ajenos: un tercero que conozca solo el
ID no puede cancelar ni reprogramar el turno de otra persona.

`/api/turnos`, la API pública y el asistente de IA exponen únicamente columnas
públicas del turno; `management_token_hash` nunca sale en las respuestas.

## CSRF

Los formularios de login, logout y todas las operaciones administrativas POST
requieren el campo oculto `csrf_token`, asociado a la sesión Flask. Las APIs
JSON públicas (`/chat`, reservas, cancelación y reprogramación) no requieren
CSRF porque no usan la sesión administrativa como autenticación; cancelación y
reprogramación exigen `management_token` (obligatorio). El
`management_token` es independiente del token CSRF y no debe confundirse con él.

## Provisioning

El alta de negocios se administra desde el panel de superadmin, protegido por
credenciales separadas. El superadmin crea un negocio con slug propio y genera
una invitación por token; el owner pendiente la acepta (`active=0`, sin acceso
hasta completar el alta). Las invitaciones expiran según
`INVITATION_LIFETIME_HOURS` (72 h por defecto) y se pueden reenviar desde el
panel (la migración `012_platform.sql` agregó las tablas de la plataforma).
La identidad de plataforma es independiente de la de negocio. El bootstrap del
primer superadmin se hace con `python scripts/create_superadmin.py`. No se
expone ninguna creación de negocio como endpoint público.

## Backups

### OCI producción (PostgreSQL)

```powershell
venv\Scripts\python.exe scripts\backup_postgresql.py
venv\Scripts\python.exe scripts\verify_backup_postgresql.py
```

La verificación anterior comprueba que `pg_restore --list` puede leer el dump;
no equivale a una restauración completa. La prueba de restore debe realizarse
en una base desechable. No apuntar el restore de prueba a la base productiva.

`restore_postgresql.py` rechaza, **antes de ejecutar `dropdb`**, cualquier
destino que coincida con la base productiva definida por `DATABASE_URL` (host,
puerto y nombre). Si omite `DBNAME` usa un nombre temporal
`turnobot_restore_<timestamp>` (siempre seguro). Un destino que coincida con
producción aborta con error sin tocarla. El mismo nombre en otro servidor no
se considera peligroso.

En OCI, los units `turnobot-backup*` programan el backup y su verificación.
El timer `turnobot-backup-prune.timer` en OCI ejecuta `prune_backups.py` sobre
`database/backups`; en AWS, `turnobot-backup-prune.timer` está deshabilitado y
debe reemplazarse por `backup_retention.py` (política 3/2/2, unidades propuestas
`turnobot-backup-retention-plan.*` y `turnobot-backup-retention-apply.service`).
Ver [docs/BACKUPS.md](docs/BACKUPS.md).

### SQLite legacy

Los scripts siguientes se conservan para el fallback SQLite y copias históricas;
no son el mecanismo de backup de PostgreSQL:

```powershell
venv\Scripts\python.exe scripts\backup_database.py
venv\Scripts\python.exe scripts\verify_backup.py
venv\Scripts\python.exe scripts\restore_database.py database\backups\appointments-YYYYMMDD-HHMMSS.db
venv\Scripts\python.exe scripts\prune_backups.py
```

Restaurar una copia SQLite anterior al cutover no recupera ni conserva las
escrituras que se hayan realizado posteriormente en PostgreSQL; no debe
considerarse un rollback válido de producción.

## Health check y pruebas

`GET /health` debe devolver `200` y `{"status":"ok"}`. Antes de publicar,
probar login, reserva, cancelación, reprogramación, panel y una consulta de Gemini.
