# Propuesta systemd — Migración de schedulers y mantenimiento a AWS

**Estado:** PROPUESTA — nada de esto está instalado ni activado. Archivos nuevos, separados de
`deploy/systemd/` (plantillas OCI vigentes) y de las unidades ya instaladas en AWS.

**Destino:** AWS EC2 `18.191.0.23` (`ubuntu`), proyecto `/home/ubuntu/turnobot`, venv
`/home/ubuntu/turnobot/.venv312`.

**Evidencia de CI de la base de esta propuesta:** [GitHub Actions run 47155945336](https://github.com/sergiosebastianalvarez2020/turnobot/actions/runs/47155945336),
commit `f200b7d5d024b44bc5e3cf3ce35375ea6eab026d` (`main`). Esta evidencia corresponde
solo a la base indicada, no a los cambios de esta rama. La instalación en AWS requiere
autorización explícita y ventana de cutover.

**Evidencia de CI de la rama `ops/backup-media-retention-recovery-alignment`:**
[GitHub Actions run del merge de `origin/main`](https://github.com/sergiosebastianalvarez2020/turnobot/actions) (commit
`580538747c488a335cc0ed2f327efdbc2e42c5b7`). Esta evidencia corresponde a la fusión de
`origin/main` (que incluye los cambios de la PR #51 y la PR #50) en la rama de backups. La
instalación en AWS requiere autorización explícita y ventana de cutover.

## Contenido

| Tarea | Servicio | Timer | Horario (paridad con OCI) |
|---|---|---|---|
| Recordatorios diarios | `turnobot-reminders.service` | `turnobot-reminders.timer` | `*-*-* 13:00:00` UTC |
| Reintento notificaciones (15 min) | `turnobot-retry-notifications.service` | `turnobot-retry-notifications.timer` | `*:0/15` |
| Poda / retención PG (planificación) | `turnobot-backup-retention-plan.service` | `turnobot-backup-retention-plan.timer` | `*-*-* 04:00:00` UTC (no destructivo) |
| Poda / retención PG (aplicación) | `turnobot-backup-retention-apply.service` | ejecución manual | exige manifiesto HMAC + `--remote-verify` |
| Backup periódico de media | `turnobot-backup-media.service` | `turnobot-backup-media.timer` | `*-*-* 05:00:00` UTC |
| Verificación backup PG | `turnobot-backup-verify.service` | `turnobot-backup-verify.timer` | `Sun *-*-* 04:30:00` UTC |
| Subida backup PG a S3 | `turnobot-backup-s3.service` | drop-in `ExecStartPost` en `turnobot-backup.service` | tras backup local exitoso; reintenta pendientes por marcadores |
| Recuperación S3 pendientes | `turnobot-backup-s3-recovery.service` | `turnobot-backup-s3-recovery.timer` | cada 30 min; `Persistent=true` + `OnBootSec=5min` |
| Backup coordinado PG + media | `turnobot-backup-recovery-set.service` | ejecución manual | lock exclusivo compartido durante las dos capturas locales |
| Restauración manual de media | `turnobot-media-restore.service` | ejecución manual | carga `/etc/turnobot.env` y `/etc/turnobot-media-restore.env` |

## Configuración persistente del media lock (propuesta)

`turnobot.service`, el backup y la restauración deben cargar el mismo
`/etc/turnobot.env`, con estas rutas no secretas:

```dotenv
TURNOBOT_MEDIA_DIR=/var/lib/turnobot/media
TURNOBOT_MEDIA_LOCK_PATH=/var/lib/turnobot/.media.lock
```

Crear `/var/lib/turnobot` y `/var/lib/turnobot/media` como `ubuntu:ubuntu`,
modo `0750`. El proceso crea `.media.lock` y su archivo auxiliar
`.media.lock.gate` como `ubuntu:ubuntu`, modo `0600`; mantener ambos fuera del
checkout, persistentes y sin borrarlos ni reemplazarlos mientras haya procesos.
La aplicación falla explícitamente si no puede abrirlos con seguridad. El
archivo `/etc/turnobot-media-restore.env` contiene solo
`TURNOBOT_MEDIA_RESTORE_TARBALL=/ruta/al/backup.tar.gz`, sin secretos. Las
unidades de esta propuesta no se han instalado; cualquier cambio en EC2 requiere
autorización explícita y una ventana de mantenimiento.

La caché del proxy de imágenes externas es regenerable y vive en
`/var/lib/turnobot/external-cache`, separada de `/var/lib/turnobot/media`.
Crear el directorio como `ubuntu:ubuntu`, modo `0700`. La escritura usa un
temporal único de modo `0600`, `fsync` y `os.replace`; cada request publica un
archivo completo. Esta caché no forma parte del backup ni del lock exclusivo de
captura de medios de negocio. Una instalación previa puede conservar
`media/external/`: el recolector ignora solo ese directorio normal exacto y no
lo migra ni lo borra. La caché no requiere restauración junto con PostgreSQL.

Las rutas `/var/lib/turnobot/media` y `/var/lib/turnobot/.media.lock` son
ubicaciones configuradas, no evidencia de un montaje dedicado. El inventario
documental no determina si `/var/lib/turnobot` está en el filesystem raíz,
dentro de un volumen o en un mountpoint independiente. Por eso estas unidades
no incluyen `RequiresMountsFor=` ni condiciones de montaje; confirmar primero el
montaje previsto durante una intervención autorizada y solo entonces declarar
una dependencia systemd.

## Límites de espera y duración (propuesta)

La aplicación espera hasta 30 s por un lock compartido; backup y restauración
esperan hasta 300 s por el lock exclusivo. Se configuran con
`TURNOBOT_MEDIA_LOCK_INTERACTIVE_TIMEOUT_SECONDS` y
`TURNOBOT_MEDIA_LOCK_LONG_TIMEOUT_SECONDS` en `/etc/turnobot.env`. Son límites
de adquisición, no de duración.

| Unidad propuesta | `TimeoutStartSec` | Motivo |
|---|---:|---|
| `turnobot.service.d/media-lock.conf` | 2 min | Arranque de la aplicación |
| `turnobot-backup.service.d/media-lock.conf` | 3 h | Dump PostgreSQL y el `ExecStartPost` de subida existente |
| `turnobot-backup-recovery-set.service` | 4 h | Captura PostgreSQL + media y verificación remota de artefactos, manifiesto y marcador |
| `turnobot-media-restore.service` | 3 h | Extracción, verificación local y publicación con journal |

El backup coordinado declara `Wants=network-online.target` y
`After=network-online.target` porque valida y publica objetos en S3. La
disponibilidad efectiva depende de que el proveedor de red tenga habilitado su
servicio `wait-online`; eso no se comprobó aquí.

Los límites largos superan la adquisición máxima de 5 min y reservan margen
respecto del baseline documentado de hasta ~2 GB para PostgreSQL y el límite de
~1 GB de media. No son mediciones del host; revisar tras una ejecución
controlada. `TimeoutStartSec` puede interrumpir una operación que exceda el
límite: los locks se liberan al cerrar el proceso, y la restauración debe
reanudar la recuperación desde su journal. Nada de esto se instaló ni se probó
en systemd en esta etapa.

## Subida S3 de backups (propuesta actualizada)

- `turnobot-backup-s3.service` usa el venv de producción:
  `/home/ubuntu/turnobot/.venv312/bin/python`.
- `scripts/upload_s3_backup.py` usa `boto3.client.upload_file()` con
  `TransferConfig(multipart_threshold=64MiB, multipart_chunksize=16MiB,
  max_concurrency=4, use_threads=True)`, evitando cargar el dump completo en RAM.
- El servicio selecciona dumps válidos `turnobot-pg-YYYYMMDD-HHMMSS.dump`,
  ordena por más reciente primero, omite los ya confirmados por marcador en
  `/home/ubuntu/turnobot/state/s3_backup_uploads/<dump>.uploaded`, continúa con
  los pendientes si uno falla y sale con error si quedó algún fallo.
- El marcador local solo se escribe después de verificación remota y
  confirmación del hash local final.
- `TimeoutStartSec=3600` cubre dumps grandes (~2 GB) en EC2 con ancho de banda
  variable. Ajustar solo con evidencia.
- Alertas: `OnFailure=turnobot-failure-notify@%N.service` en la unidad y
  marcadores de log documentados en `BACKUP_S3_ALERTING_PROPOSAL.md`.

## Diferencias respecto de las plantillas `deploy/systemd/` (OCI)

1. Rutas: `User/Group=ubuntu`, `WorkingDirectory=/home/ubuntu/turnobot`,
   `ExecStart=/home/ubuntu/turnobot/.venv312/bin/python`.
2. SMTP: los servicios de recordatorios y reintentos cargan **dos** EnvironmentFiles:
   `/etc/turnobot.env` (DATABASE_URL y config de app) **más** `/etc/turnobot-monitoring.env`
   (SMTP_*), porque en AWS los secretos SMTP están solo en el segundo. En OCI están en un solo
   archivo. Así **no se modifican los archivos de entorno existentes**.
3. Retención PostgreSQL 3/2/2: reemplaza `turnobot-backup-prune.*` (`prune_backups.py` legacy)
   por `turnobot-backup-retention-plan.service`/`.timer` (solo `--mode plan --remote-verify`,
   nunca elimina ni emite manifiestos) y `turnobot-backup-retention-apply.service` (manual,
   exige `/etc/turnobot-retention-apply.env` con `TURNOBOT_RETENTION_MANIFEST_KEY` y
   `TURNOBOT_RETENTION_MANIFEST_PATH`, `--mode apply --remote-verify`). En el cutover,
   deshabilitar y retirar `turnobot-backup-prune.*` para no mantener dos mecanismos.
4. Backup periódico de media: `turnobot-backup-media.service`/`.timer` (`*-*-* 05:00:00` UTC,
    `TimeoutStartSec=3600`, `--media-dir /var/lib/turnobot/media --state-dir /home/ubuntu/turnobot/state/s3_backup_uploads`).
    Comparte `/var/lib/turnobot/.media.lock` y el directorio de estado; los horarios separados reducen
    la competencia entre tareas. No garantizan ausencia de solapamientos si una ejecución anterior
    supera su ventana. `After=` establece orden entre unidades, pero no constituye exclusión mutua ni
    garantiza que una ejecución prolongada haya finalizado. El lock compartido protege las operaciones
    que efectivamente utilizan ese mismo lock. No afirmar que existe un lock global para todos los
    backups. Permanece deshabilitado hasta autorización.
5. `OnFailure=turnobot-failure-notify@%N.service` va inline en cada `[Unit]` (sin drop-ins
   para `OnFailure`), alineado con el template del healthcheck ya instalado en AWS. El único
   drop-in de esta propuesta es `turnobot-backup.service.d/s3-upload.conf` (`ExecStartPost`
   que dispara la subida S3).
6. Timer de planificación de retención: `After=network-online.target turnobot-backup.service`.

## Comandos de instalación propuestos (NO ejecutar sin autorización)

```bash
# Copiar los 12 archivos a AWS (desde la máquina local; ajustar rutas).
# Se incluye el subdirectorio del drop-in turnobot-backup.service.d/, que un
# comodín plano (`deploy/systemd-aws-proposal/*`) NO copiaría.
scp -r -i '<clave AWS>' deploy/systemd-aws-proposal/. ubuntu@18.191.0.23:/tmp/proposal/

# En AWS (requiere sudo, previa revisión visual de cada archivo)
sudo cp /tmp/proposal/*.service /tmp/proposal/*.timer /etc/systemd/system/
# systemd exige <unidad>.service.d/<archivo>.conf para los drop-ins.
sudo install -d /etc/systemd/system/turnobot-backup.service.d
sudo cp /tmp/proposal/turnobot-backup.service.d/s3-upload.conf \
  /etc/systemd/system/turnobot-backup.service.d/s3-upload.conf
sudo systemctl daemon-reload

# 1) Validación previa en frío con systemd-analyze (sin activar nada).
# El drop-in NO se pasa como unidad independiente: se valida la unidad principal
# turnobot-backup.service (ya existente en AWS; la propuesta solo añade su
# drop-in) y systemd carga turnobot-backup.service.d/s3-upload.conf desde la
# ruta de drop-ins.
systemd-analyze verify \
  /etc/systemd/system/turnobot-{reminders,retry-notifications,backup-retention-plan,backup-verify,backup-media}.{service,timer} \
  /etc/systemd/system/turnobot-backup-retention-apply.service \
  /etc/systemd/system/turnobot-backup.service \
  /etc/systemd/system/turnobot-backup-s3.service \
  /etc/systemd/system/turnobot-backup-s3-recovery.service \
  /etc/systemd/system/turnobot-backup-s3-recovery.timer

# 2) Prueba de una sola pasada de cada script SIN tocar scheduling (sudo del operador)
sudo -u ubuntu env $(cat /etc/turnobot.env | xargs) $(cat /etc/turnobot-monitoring.env | xargs) \
  /home/ubuntu/turnobot/.venv312/bin/python /home/ubuntu/turnobot/scripts/send_reminders.py     # dry: notifica y sale
sudo -u ubuntu /home/ubuntu/turnobot/.venv312/bin/python /home/ubuntu/turnobot/scripts/backup_retention.py \
  --mode plan --remote-verify --backups-dir /home/ubuntu/turnobot/backups_pg --state-dir /home/ubuntu/turnobot/state/s3_backup_uploads

# 3) Activación (recién con aprobación explícita y ventana de cutover)
#    Nota: mantener turnobot-backup-prune.timer deshabilitado/retirado y NO activar
#    turnobot-backup-media.timer ni turnobot-backup-s3-recovery.timer sin aprobación.
sudo systemctl enable --now turnobot-retry-notifications.timer turnobot-reminders.timer \
  turnobot-backup-retention-plan.timer turnobot-backup-verify.timer

# 4) En cutover (con autorización): desactivar los 4 timers equivalentes en OCI
#    sudo systemctl disable --now turnobot-{reminders,retry-notifications}-{*}t* ...
```

## Riesgos cubiertos

- **Duplicación**: sin cron en ambos servidores ni schedulers in-process (verificado). Los
  recordatorios y reintentos son idempotentes por `notification_log` (claim + estado `sent`
  evita reenvío; reintentos solo procesan filas `failed` con `next_retry_at <= now`).
  El riesgo restante es el solape OCI+AWS tras la activación: la ventana debe cerrarse
  desactivando los timers OCI en el cutover (requiere autorización; incluida la decisión
  de si se repara el `PUBLIC_BASE_URL` de OCI o se apaga).
- **Pérdida de backups**: la poda nunca borra el dump más reciente ni los del día en curso,
  ignora symlinks, no sale del directorio, aborta si el plan supera 1000 borrados y deja
  PRESERVED todo lo que no matchee el patrón automático. Retención legacy (OCI, `prune_backups.py`):
  7 diarios + 4 semanales + 6 mensuales por formato. Retención AWS (`backup_retention.py`): política 3/2/2
  (3 diarios + 2 semanales + 2 mensuales = máx. 7 puntos disjuntos). `backup_retention.py`
  genera inicialmente un plan no destructivo. Aplica únicamente con manifiesto firmado y verificación
  remota. Protege los siete dumps baseline definidos en `INITIAL_PROTECTED` mientras
  `replacement_ready` sea false. Durante esa transición, `keep` puede superar temporalmente
  siete cuando existen backups diarios adicionales. El objetivo normal de hasta siete puntos
  disjuntos se aplica una vez completada la transición.
- **Backoff de reintentos**: el intervalo real vive en BD (`next_retry_at` por fila,
  calculado con `retry_count`), el timer de 15 min solo actúa como poller — no reenvía
  más rápido que el backoff configurado.

## Análisis de concurrencia systemd Type=oneshot

**Escenario**: `turnobot-backup.service` (timer diario 03:30 UTC, `Type=oneshot`) dispara
`turnobot-backup-s3.service` (también `Type=oneshot`) vía `ExecStartPost=+/bin/bash -c
'/bin/systemctl start --no-block turnobot-backup-s3.service || true'`.

**Riesgo de solape**: Si la subida S3 del día anterior no ha terminado cuando se ejecuta el
backup del día siguiente, se iniciarían dos instancias concurrentes de
`turnobot-backup-s3.service`.

**Fuentes de concurrencia** (distintas, no equivalentes):

1. **Reinicio repetido de la misma unidad systemd**: `systemctl start` sobre una unidad
   `Type=oneshot` ya en ejecución devuelve error inmediato (`Job ... already running`);
   no lanza una segunda instancia. El riesgo real viene de `ExecStartPost` con
   `--no-block` que dispara el servicio S3 sin esperar; si el timer diario dispara
   `turnobot-backup.service` mientras la subida S3 anterior sigue viva, systemd **sí**
   permite la segunda ejecución porque son dos invocaciones separadas de la unidad S3.

2. **Ejecuciones externas independientes**: Otro proceso (cron, script manual, otra
   unidad) que invoque `upload_s3_backup.py` directamente con el mismo `--state-dir`.

3. **Ejecuciones manuales directas del script**: Operador que corre
   `python scripts/upload_s3_backup.py ...` fuera de systemd.

`Type=oneshot` **no genera por sí mismo** ejecuciones concurrentes; la concurrencia
solo ocurre si hay múltiples disparadores independientes (timer + `ExecStartPost` sin
esperar, o procesos externos).

**Mitigaciones existentes**:
1. **Marcadores atómicos**: `scripts/upload_s3_backup.py` usa archivos `.uploaded` con
   `os.replace()` atómico. Cada proceso construye su lista de pendientes comprobando
   `is_upload_done()` (lee y valida el marcador: SHA-256 64 hex + `s3://` URI) antes de subir.
2. **Idempotencia de contenido**: El marcador contiene `SHA-256  s3://...`. Si dos
   procesos suben el mismo archivo (mismo hash), escriben el mismo marcador; la
   segunda escritura `os.replace()` es segura y no corrompe el estado.
3. **Ventana realista**: Backups diarios a las 03:30 UTC; subida típica < 10 min
   (dumps ~100–500 MB, multipart 4 hilos, us-east-2). Probabilidad de solape > 24 h:
   despreciable salvo degradación severa de red o S3.

**Riesgo residual**: *Race condition* entre `is_upload_done()` y `mark_uploaded()`.
Dos procesos concurrentes podrían:
- Ambos leer `is_upload_done() == False` para el mismo dump
- Ambos subirlo a S3 (duplicado de ancho de banda y tiempo)
- Ambos escribir el mismo marcador (seguro por `os.replace()`)

**Solución implementada**: **Lock exclusivo dentro de `upload_s3_backup.py` (fcntl.flock) + timer de recuperación**

1. **Lock en el propio script**: `upload_lock()` abre `/run/lock/turnobot-s3-upload.lock` y aplica `fcntl.flock(fd, LOCK_EX | LOCK_NB)`; el descriptor permanece abierto durante **toda la subida** y se cierra en un `finally`.
   - Funciona igual para ejecución directa y para systemd. Ya no hay wrapper `flock` en `ExecStart`: eso producía una doble adquisición del mismo lock y, además, invocar `flock` sin un comando hijo no mantiene el lock durante la subida.
   - `-E 75` de `flock` **no** convierte 75 en éxito: 75 es el código de "lock ocupado". El script devuelve 75 en ese caso y los servicios lo tratan como omisión del dump (sin `OnFailure`).
   - Error al adquirir el lock (falta `fcntl`, `/run/lock` inexistente o sin permisos): código 6 con mensaje en stderr; activa `OnFailure`. No se disfraza de "ocupado".
   - Fallo real de S3/verificación/marcador: códigos 6/7/8; se propaga y activa `OnFailure`.

2. **Timer de recuperación `turnobot-backup-s3-recovery.timer`** (cada 30 min):
   - Servicio asociado: `turnobot-backup-s3-recovery.service`, sin wrapper `flock`; usa el mismo lock desde Python.
   - Códigos: **75 -> se omite sin alerta**, **0 -> éxito**, **otro -> error real**.
   - `OnBootSec=5min` dispara 5 minutos después del arranque; `OnUnitActiveSec=30min` cuenta desde la última activación del servicio.
   - `Persistent=true` solo tiene efecto con `OnCalendar`; con `OnUnitActiveSec` no recupera disparos perdidos durante el apagado.
   - `RandomizedDelaySec=2min`: evita choques exactos con otras unidades.

**Comportamiento ante solape**:
- Backup local termina → dispara S3 service (vía `ExecStartPost`)
- Si S3 anterior sigue corriendo: el nuevo `main()` devuelve 75 sin subir; el servicio registra `S3_UPLOAD_SKIPPED_BUSY` y no marca fallo.
- Timer de recuperación (30 min) o próximo backup diario reintenta → lock libre → procesa todos los pendientes (lista construida comprobando `validate_marker_file()`)

**Garantías**:
1. **Sin subidas duplicadas concurrentes**: un único lock `flock(2)` por proceso serializa el estado local y S3 durante **toda la subida**.
2. **Sin backups perdidos**: Los pendientes quedan registrados por ausencia de marcador válido; la siguiente ejecución (recuperación o backup diario) los procesa.
3. **Backup local independiente**: Fallo/lock S3 nunca afecta el estado del backup local.
4. **Sin locks abandonados**: el descriptor se cierra en `finally` ante excepciones y retornos normales; si el proceso termina por señal (SIGTERM/SIGKILL), el kernel libera el lock automáticamente al cerrar el descriptor.
5. **Recuperación automática**: Timer cada 30 min + `OnBootSec=5min` tras reboot.
6. **Errores reales propagados**: Cualquier fallo de subida (red, S3, permisos) propaga su código de salida → systemd activa `OnFailure`.

**Por qué no `ExecStartPre` ni un wrapper `flock`**: un proceso `flock` separado adquiere y libera el lock al terminar, dejando el `ExecStart` real sin protección; envolver además el script duplica la adquisición. El lock se mantiene en el mismo proceso que sube.

**Alternativas evaluadas y descartadas**:
- **Cola explícita (ficheros/BD)**: Complejidad innecesaria; los marcadores ya son una cola implícita robusta.
- **`flock` bloqueante (`-w`)**: Podría bloquear systemd indefinidamente; el lock no bloqueante delega la reentrada al timer de recuperación.
- **`systemd-run`**: Más complejo de operar; la unidad estática es más auditable y versionable.

## Propuesta IAM para backups S3 (pendiente de aprobación y verificación)

El archivo turnobot-backup-s3-policy.proposal.json es una propuesta para revisión. No se aplicó en AWS. La auditoría disponible no permitió leer el instance profile ni confirmar la policy efectiva, bucket policy, versioning, Object Lock o cifrado del bucket. Este documento no afirma que el rol actual tenga estos permisos.

El flujo PostgreSQL tradicional usa postgres/*. El backup independiente de media usa media/*. El recovery set coordinado escribe artefactos en ambos prefijos y manifiesto/marcador en recovery-sets/*.

| Acción | postgres/* | media/* | recovery-sets/* |
|---|---|---|---|
| s3:PutObject | Sí: dump/sidecar y evidencia de reparación | Sí: tarball/sidecar | Sí: manifiesto, marcador y sidecars |
| s3:GetObject | Sí: descarga para SHA-256 y pg_restore --list | Sí: descarga/verificación integral | Sí: descarga/verificación de manifiesto, marcador, sidecars y artefactos |
| s3:AbortMultipartUpload | Sí: upload_file puede usar multipart | Sí: tarball puede usar multipart | No en el flujo actual: JSON y sidecars pequeños |
| s3:DeleteObject | No | No | Sí: limpieza compensatoria del marcador y su sidecar |
| s3:ListBucket | Necesario para HeadObject de claves ausentes | Necesario para HeadObject de claves ausentes | Necesario para preflight y confirmar ausencia |
| s3:GetBucketVersioning | Sí: flujo de reparación PostgreSQL | No | No |

HeadObject requiere s3:GetObject sobre el ARN del objeto. AWS devuelve 404 para una clave inexistente si el principal también tiene s3:ListBucket en el bucket; sin ese permiso devuelve 403. El código solo trata 404/NoSuchKey/NotFound como ausencia y propaga 403 como acceso denegado. Así evita interpretar falta de permiso como clave libre. HeadObject no lleva parámetro prefix, por lo que una condición IAM s3:prefix no puede restringir el ListBucket necesario para que HEAD distinga la ausencia. La policy concede ListBucket solo en el bucket indicado; esto permite técnicamente listar nombres de claves de todos sus prefijos, aunque no leer sus objetos sin GetObject. No se concede GetBucketLocation, ListAllMyBuckets, PutObjectTagging ni acciones de retención.

s3:DeleteObject está limitado al ARN recovery-sets/*, pero eso habilita técnicamente borrar cualquier clave bajo ese prefijo. El código solo lo llama con el UUID de la ejecución para el marcador y su sidecar. IAM no restringe aquí un sufijo garantizando esas dos claves; separar marcadores a un subprefijo sería una mejora futura que requeriría compatibilidad y plan de transición. No se requiere s3:DeleteObjectVersion: el código no envía VersionId.

Si Versioning está habilitado, DeleteObject sin VersionId crea un delete marker y no elimina permanentemente las versiones anteriores. Con ListBucket, HEAD de esa clave pasa a informar ausencia y satisface la comprobación de limpieza, aunque los datos versionados sigan retenidos. Sin versioning, el objeto se elimina permanentemente. Object Lock protege la versión retenida contra borrado permanente; una petición simple sin VersionId puede crear un delete marker, pero el resultado depende de retención y de las policies del bucket. La configuración real no pudo verificarse.

upload_file usa multipart a partir del umbral configurado; para SSE-KMS AWS requiere kms:GenerateDataKey en cargas simples, y kms:GenerateDataKey más kms:Decrypt para multipart. Descargar objetos SSE-KMS requiere kms:Decrypt. Para SSE-S3 no hacen falta permisos KMS. No se conoce el ARN ni tipo de clave efectivo, así que no se inventa un recurso KMS en el JSON; si el bucket usa SSE-KMS, preparar una declaración separada con ARN real, región correcta y permiso en la key policy.

Fuentes oficiales: HeadObject (https://docs.aws.amazon.com/AmazonS3/latest/API/API_HeadObject.html), acciones S3 (https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-with-s3-policy-actions.html), Versioning (https://docs.aws.amazon.com/AmazonS3/latest/userguide/Versioning.html), DeleteObject (https://docs.aws.amazon.com/AmazonS3/latest/API/API_DeleteObject.html), Object Lock (https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html) y permisos SSE-KMS (https://docs.aws.amazon.com/AmazonS3/latest/userguide/UsingKMSEncryption.html).
### Auditoría administrativa S3/IAM de solo lectura

Para verificar el estado real del bucket `turnobot-backups-528120377808-us-east-2-an`
sin otorgar permisos de escritura ni modificación, usar la política mínima propuesta en
`deploy/systemd-aws-proposal/turnobot-backup-s3-audit-readonly-policy.proposal.json`
(acciones `s3:GetBucketLocation`, `s3:GetBucketVersioning`, `s3:GetEncryptionConfiguration`,
`s3:GetBucketPublicAccessBlock`, `s3:GetBucketOwnershipControls`,
`s3:GetLifecycleConfiguration`, `s3:GetBucketPolicy`, `s3:GetBucketPolicyStatus`,
`s3:GetBucketAcl` y `s3:ListBucket`, limitadas al ARN del bucket). Comandos de consulta para el administrador:

```bash
BUCKET=turnobot-backups-528120377808-us-east-2-an
aws s3api get-bucket-location --bucket "$BUCKET" --region us-east-2
aws s3api get-bucket-versioning --bucket "$BUCKET" --region us-east-2
aws s3api get-bucket-encryption --bucket "$BUCKET" --region us-east-2
aws s3api get-public-access-block --bucket "$BUCKET" --region us-east-2
aws s3api get-bucket-ownership-controls --bucket "$BUCKET" --region us-east-2
aws s3api get-bucket-lifecycle-configuration --bucket "$BUCKET" --region us-east-2
aws s3api get-bucket-policy --bucket "$BUCKET" --region us-east-2
aws s3api get-bucket-policy-status --bucket "$BUCKET" --region us-east-2
aws s3api get-bucket-acl --bucket "$BUCKET" --region us-east-2
```

### Alertas IAM relacionadas

Ver `BACKUP_S3_ALERTING_PROPOSAL.md` §3: `AccessDenied`, `InvalidAccessKeyId`,
`SignatureDoesNotMatch` → alerta inmediata (no transitorio). `NoSuchBucket`,
`PermanentRedirect` → configuración inválida.
