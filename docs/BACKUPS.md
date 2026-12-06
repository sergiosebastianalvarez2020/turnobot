# Sistema de Backups — TurnoBot

## Resumen

Sistema automático de backup PostgreSQL con subida a S3, verificación de integridad y política de retención 3/2/2 (3 diarios + 2 semanales + 2 mensuales = máx. 7 puntos de recuperación en estado estable). Durante la transición inicial, `INITIAL_PROTECTED` protege los siete dumps baseline mientras `replacement_ready=false`; el conjunto `keep` puede superar temporalmente siete.

## Arquitectura

### Componentes

| Componente | Script | Trigger | Estado en AWS EC2 | Descripción |
|---|---|---|---|---|
| Backup diario PG | `backup_postgresql.py` | `turnobot-backup.timer` (03:30 UTC) | Instalado y **activo** | `pg_dump -Fc` → `backups_pg/` |
| Subida S3 | `upload_s3_backup.py` | Handoff `turnobot-backup-s3@<run_id>.service` | Instalado | Streaming a S3 + sidecar `.sha256` |
| Verificación semanal | `verify_backup_postgresql.py` | `turnobot-backup-verify.timer` (dom 04:30 UTC) | Instalado y **activo** | `pg_restore --list` en dump más reciente |
| Recuperación S3 | `s3_backup_recovery.py` | `turnobot-backup-s3-recovery.timer` (30 min) | Instalado, **deshabilitado** | Re-subida idempotente de gaps S3 |
| Poda legacy (obsoleta) | `prune_backups.py` | `turnobot-backup-prune.timer` (04:00 UTC) | Instalado, **deshabilitado** | Política legacy 7/4/6; reemplazar por `backup_retention.py` |
| Retención 3/2/2 (plan) | `backup_retention.py --mode plan --remote-verify` | `turnobot-backup-retention-plan.timer` (04:00 UTC) | **Propuesto** (no instalado) | Planificación no destructiva |
| Retención 3/2/2 (apply) | `backup_retention.py --mode apply --remote-verify` | `turnobot-backup-retention-apply.service` (manual) | **Propuesto** (no instalado) | Aplicación con manifiesto HMAC (TTL 900s) |
| Backup periódico media | `backup_media.py` | `turnobot-backup-media.timer` (05:00 UTC) | **Propuesto** (no instalado) | Tarball `/var/lib/turnobot/media` → S3 |
| Recovery set coordinado | `backup_recovery_set.py` | `turnobot-backup-recovery-set.service` (manual) | Instalado (manual) | Captura PG + media bajo `.media.lock` |
| Restauración media | `restore_media_backup.py` | `turnobot-media-restore.service` (manual) | Instalado (manual) | Restauración atómica con rollback |

### Flujo de Backup

```
03:30 UTC → turnobot-backup.timer
  → turnobot-backup.service
    → backup_postgresql.py
      → pg_dump -Fc → backups_pg/turnobot-pg-YYYYMMDD-HHMMSS.dump
      → Puntero en /run/turnobot-backup/current_run_id
      → Handoff → systemctl start turnobot-backup-s3@<run_id>.service
        → upload_s3_backup.py --mode new --pointer ... --expect-run-id <run_id>
          → Streaming a S3 (dump + .sha256 sidecar)
          → Verificación remota (streaming SHA256)
          → Marker .uploaded en state/s3_backup_uploads/
```

## Configuración S3

- **Bucket**: `turnobot-backups-528120377808-us-east-2-an`
- **Región**: `us-east-2`
- **Prefijo**: `postgres/YYYY/MM/turnobot-pg-YYYYMMDD-HHMMSS.dump`
- **Autenticación**: Instance Profile IAM (sin claves estáticas)
- **Sidecar**: `.sha256` (99 bytes: `<sha256>  s3://bucket/key`)
- **Marker local**: `state/s3_backup_uploads/<dump>.uploaded` → `<sha256>  s3://bucket/key`

## Política de Retención 3/2/2

| Nivel | Cantidad | Criterio |
|-------|----------|----------|
| Diario | 3 | El más reciente de cada uno de los últimos 3 días |
| Semanal | 2 | El más reciente de cada una de las últimas 2 semanas ISO |
| Mensual | 2 | El más reciente de cada uno de los últimos 2 meses |

**Máximo 7 puntos de recuperación**. Nunca elimina el backup más reciente ni los del día en curso.

### Requisitos para ser "usable" (candidato a retención)

1. Nombre canónico: `turnobot-pg-YYYYMMDD-HHMMSS.dump`
2. Archivo regular (no symlink)
3. Formato PostgreSQL custom (`pg_restore --list` OK)
4. Sidecar `.sha256` local válido (match local)
5. Marker `.uploaded` local válido
6. Verificación remota S3 OK (SHA256 streaming match + sidecar S3 + metadatos)

### Dry-run vs Apply

```bash
# Solo plan (por defecto)
python scripts/backup_retention.py --mode dry-run --remote-verify

# Plan + manifiesto (requiere --remote-verify)
python scripts/backup_retention.py --mode plan --remote-verify --emit-manifest manifest.json

# Aplicar (requiere manifiesto firmado + --remote-verify)
python scripts/backup_retention.py --mode apply --manifest manifest.json --remote-verify
```

**Nunca elimina por defecto**. `--apply` requiere manifiesto HMAC firmado (`TURNOBOT_RETENTION_MANIFEST_KEY`, TTL máx. 900 s) + `--remote-verify`.

#### Primera aplicación controlada y rollback

1. **Planificar y emitir manifiesto** (requiere `--remote-verify` y `TURNOBOT_RETENTION_MANIFEST_KEY` en entorno):
   ```bash
   export TURNOBOT_RETENTION_MANIFEST_KEY="<clave-hmac-segura>"
   /home/ubuntu/turnobot/.venv312/bin/python scripts/backup_retention.py \
     --mode plan --remote-verify \
     --backups-dir /home/ubuntu/turnobot/backups_pg \
     --state-dir /home/ubuntu/turnobot/state/s3_backup_uploads \
     --emit-manifest /tmp/retention-manifest.json --json
   ```
2. **Revisar** `delete_candidates`, `protected_valid`, `protected_invalid` (debe ser `[]`) y `findings`.
3. **Aplicar** dentro de los 900 s de vigencia (manual o vía `turnobot-backup-retention-apply.service`):
   ```bash
   /home/ubuntu/turnobot/.venv312/bin/python scripts/backup_retention.py \
     --mode apply --manifest /tmp/retention-manifest.json --remote-verify \
     --backups-dir /home/ubuntu/turnobot/backups_pg \
     --state-dir /home/ubuntu/turnobot/state/s3_backup_uploads
   ```
4. **Rollback**: la retención solo elimina copias locales ya verificadas en S3 (objeto + sidecar + marcador). Ante cualquier necesidad de recuperar un dump podado localmente, descargarlo desde `s3://turnobot-backups-528120377808-us-east-2-an/postgres/YYYY/MM/<dump>` junto con su `.sha256` y verificar el hash antes de restaurar.

### Transición inicial: INITIAL_PROTECTED y replacement_ready

`backup_retention.py` define `INITIAL_PROTECTED` como el conjunto de siete dumps baseline que deben
permanecer protegidos durante la primera aplicación de la política 3/2/2. Mientras
`replacement_ready` sea `false`, estos siete dumps no son elegibles para borrado aunque
el algoritmo normal de retención los marcaría como candidatos. Esto permite que existan
backups diarios adicionales (el backup más reciente de cada día) sin que el límite de
siete puntos se aplique prematuramente. El conjunto `keep` puede así superar temporalmente
siete elementos.

`replacement_ready` pasa a `true` cuando, entre los backups **no protegidos** (es decir, excluidos
los de `INITIAL_PROTECTED`), existen al menos:
- 3 puntos diarios (el backup más reciente de cada uno de los últimos 3 días),
- 2 puntos semanales (el más reciente de cada una de las últimas 2 semanas ISO),
- 2 puntos mensuales (el más reciente de cada uno de los últimos 2 meses ISO),

todos con formato CUSTOM, integridad verificada (`pg_restore --list`), sidecar válido, marcador
`.uploaded` válido y evidencia remota verificada (SHA-256 del objeto remoto coincidente con el
sidecar y el manifiesto).

No se verifica emparejamiento fecha a fecha contra los baseline protegidos; se verifica la
disponibilidad de puntos diarios, semanales y mensuales disjuntos entre los no protegidos.

Una vez que `replacement_ready` es `true`, la protección de `INITIAL_PROTECTED` se levanta y el
objetivo normal de hasta siete puntos disjuntos (3 diarios + 2 semanales + 2 mensuales) entra en
vigor. No aplicar una poda basándose únicamente en el límite normal de siete sin revisar el
estado de transición.

### Conciliación de marcadores, punteros y dumps históricos (verificado 2026-12-05)

- **4 marcadores remotos sin copia local** (`20261118-061126`, `20261119-033055`, `20261121-033032`, `20261122-033055`): todos verificados en S3 con objeto, sidecar `.sha256` y SHA-256 coincidente; las copias locales fueron podadas previamente. No recrear copias locales artificialmente.
- **`turnobot-pg-20261117-033015.dump`**: archivo local válido (`PGDMP`, `112297` bytes, `pg_restore --list` OK), sin sidecar local ni copia en S3 (`404`). Clasificado como `NO_VALID_SIDECAR` (no generar sidecar artificial).
- **3 nombres no canónicos en `backups_pg/`** (`turnobot-pg-predeploy-20261103-043838.dump`, `turnobot-pg-prepare-deploy-.dump`, `turnobot-pg-pre-deploy-20261111T045143Z.dump`): backups históricos pre-deploy; `backup_retention.py` los clasifica `NON_CANONICAL_NAME` / `PRESERVED` y nunca los elimina ni renombra.
- **Punteros handoff en `/run/turnobot-backup/`**: los 4 archivos `backup.<uuid>.ptr` están en `state=ready` y tienen marcador `.uploaded` coincidente en `state/s3_backup_uploads/`. Para conciliar punteros antiguos en una ventana autorizada, verificar primero que `marker_exists` y `sha256` coincidan y conservar `current_run_id` y el puntero activo más reciente.

## Verificación de Integridad

### Local
```bash
# Verificar dump específico
python scripts/verify_backup_postgresql.py backups_pg/turnobot-pg-YYYYMMDD-HHMMSS.dump

# Verificar el más reciente
python scripts/verify_backup_postgresql.py
```

## Punto de Recuperación PostgreSQL + Media

Los backups diarios de PostgreSQL y los backups independientes de media no
constituyen por sí solos un punto de recuperación coordinado. Una identidad
visual puede cambiar entre ambos horarios, por lo que no se deben emparejar solo
por fecha o por tener timestamps cercanos.

Para crear un conjunto coordinado, ejecutar como el mismo usuario del servicio y
con `/etc/turnobot.env` compartido por Waitress y los jobs. En AWS, las variables
canónicas son:

```dotenv
TURNOBOT_MEDIA_DIR=/var/lib/turnobot/media
TURNOBOT_MEDIA_LOCK_PATH=/var/lib/turnobot/.media.lock
```

La propuesta de almacenamiento mantiene media propia del negocio en
/var/lib/turnobot/media y ubica la caché regenerable del proxy externo en
/var/lib/turnobot/external-cache, fuera del árbol respaldado. La caché usa
archivos temporales únicos, permisos 0600, fsync y os.replace atómico.
No participa del lock exclusivo de captura: dicho lock coordina únicamente las
escrituras y snapshots de archivos de negocio. No hace falta restaurar la caché
junto con PostgreSQL; el proxy la vuelve a generar.

Como propuesta para Linux, el propietario de /var/lib/turnobot, media/ y
external-cache/ es ubuntu:ubuntu; usar modo 0750 para el directorio padre y
media/, y 0700 para external-cache/. El lock /var/lib/turnobot/.media.lock y
.media.lock.gate deben ser ubuntu:ubuntu con modo 0600. Estos permisos describen
la preparación operativa pendiente; no indican que se hayan aplicado en
producción.

Una instalación anterior puede tener media/external/. El backup excluye solo
una entrada llamada exactamente external y solo si es un directorio normal.
Rechaza symlinks/reparse points, archivos con ese nombre y todo otro directorio
inesperado. No migra ni elimina esa caché antigua; las imágenes business_<id>
continúan incluyéndose y sus controles SHA-256/sidecar no cambian.

```bash
sudo systemctl start turnobot-backup-recovery-set.service
```

El recovery set es actualmente manual. La retención PostgreSQL 3/2/2 no es
retención coordinada: siguen pendientes la frecuencia, la retención por
set_id, la protección operativa y las alertas. No hay borrado automático de
conjuntos completos y no se deben crear reglas Lifecycle ni limpiar objetos
huérfanos/pendientes. No habilitar una carga real de imágenes hasta que exista
una política de protección adecuada.

La propuesta IAM revisada, la matriz de acciones S3 y el JSON válido están en
deploy/systemd-aws-proposal/README.md y
deploy/systemd-aws-proposal/turnobot-backup-s3-policy.proposal.json. Es una
propuesta pendiente de aprobación y verificación; no describe permisos
efectivos del instance role y no se aplicó en AWS.

El script mantiene el lock exclusivo común mientras crea y verifica localmente
el dump PostgreSQL y el tarball de media. Las escrituras que cambian la
configuración visual o sus referencias multimedia esperan durante esa captura;
las lecturas públicas siguen disponibles. `save_locked_options` solo actualiza
`locked_options` y `updated_at`, no cambia URLs, rutas ni archivos, por lo que no
necesita el lock de media. La subida/verificación remota ocurre después de soltar
el lock.

Si el directorio de media todavía no existe o está vacío, el conjunto coordinado
genera y verifica un tarball con manifiesto y sidecar, `file_count=0` y
`total_size=0`. El comando independiente `backup_media.py` conserva su resultado
`EMPTY` y no crea un tarball cuando no hay archivos.

El backup coordinado debe usar el mismo directorio de estado que los backups
PostgreSQL y la retención: `/home/ubuntu/turnobot/state/s3_backup_uploads`. La
unidad `turnobot-backup-recovery-set.service` pasa esa ruta explícitamente con
`--state-dir`, aunque `TURNOBOT_MEDIA_DIR` apunte a otra ubicación, para que los
marcadores `.uploaded` de PostgreSQL y los recovery sets sean los mismos y no se
dupliquen en directorios distintos.

El manifiesto local `backups_pg/recovery_sets/recovery-set-*.json` vincula
nombres, SHA-256 y claves remotas de ambos artefactos. El publicador sube primero
los dos archivos, luego sus sidecars; descarga y valida sus hashes antes de
publicar el manifiesto remoto en estado `pending` y su sidecar. Al final publica
un marcador de completitud independiente, junto con un sidecar previamente
subido y verificado. Solo ese marcador `status=complete`, cuyo hash coincide con
su sidecar y que referencia el manifiesto y los artefactos verificados, confirma
un conjunto remoto recuperable. El manifiesto remoto permanece `pending`; el
`remote_status=verified` del manifiesto local se escribe después de leer y
verificar el marcador remoto.

Un fallo de subida no elimina el dump PostgreSQL ni publica un manifiesto de
conjunto remoto como verificado. El manifiesto local registra el fallo y el
staging multimedia se conserva. Si se pierde la respuesta de la subida final,
el proceso descarga y verifica el marcador: si su sidecar y todos los hashes
referenciados son correctos, reconcilia la operación como exitosa. Si no puede
verificarlo, elimina únicamente el marcador y sidecar del identificador UUID
reservado para esa ejecución y comprueba su ausencia antes de informar fallo.
Esta limpieza compensatoria requiere `s3:DeleteObject` sobre el prefijo
`recovery-sets/`; si no se puede confirmar, el error informa que la limpieza
remota quedó pendiente. No considerar un conjunto listo para recuperación
basándose solo en un manifiesto: debe verificarse la cadena completa del
marcador.

Los identificadores de conjunto contienen un UUID completo. Los dumps
PostgreSQL y las claves S3 existentes no se sobrescriben: el creador reserva el
nombre local con creación exclusiva y el publicador falla si alguna clave remota
ya existe. La API boto3 instalada no expone una escritura condicional `If-None-Match`,
por lo que la comprobación remota no es una transacción distribuida; los UUID
únicos y la reserva local evitan las colisiones accidentales ordinarias, y una
colisión observada se aborta sin sobreescritura.

El servicio y los scripts deben cargar el mismo `/etc/turnobot.env`; las unidades
de AWS propuestas asignan `User=ubuntu` y `Group=ubuntu`. La restauración manual
usa además `/etc/turnobot-media-restore.env` para indicar
`TURNOBOT_MEDIA_RESTORE_TARBALL` y ejecuta
`turnobot-media-restore.service`. Mantener ese archivo operativo sin secretos.

La configuración propuesta de Nginx requiere añadir client_max_body_size 4m;
al bloque server correspondiente para admitir uploads dentro del límite de la
aplicación. Es un cambio pendiente: debe revisarse en el host y validarse con
nginx -t antes de cualquier activación. No se requiere un proxy_read_timeout
120s fijo sin evidencia de que sea necesario.

El lock canónico es `/var/lib/turnobot/.media.lock`, hermano de `media/` y
externo al checkout. Si se omite `TURNOBOT_MEDIA_LOCK_PATH`, el único lock se
deriva determinísticamente de `TURNOBOT_MEDIA_DIR`; no hay fallback diferente
por proceso. Las rutas relativas se resuelven desde la raíz del checkout. Un
valor configurado que no coincida con la ruta canónica, un
directorio de media distinto, permisos insuficientes o un archivo no regular
producen un error explícito y abortan la operación. Linux usa `flock`; Windows
usa `LockFileEx` para admitir lectores compartidos reales. La coordinación aplica
a procesos de una misma máquina y filesystem con locks compatibles; no ofrece
garantías distribuidas entre hosts ni sobre filesystems de red cuya semántica no
esté verificada.

El archivo auxiliar `.media.lock.gate` también debe permanecer junto al lock,
con propietario `ubuntu:ubuntu` y modo `0600`; no borrarlo ni reemplazarlo
mientras haya procesos activos.

Timeouts de adquisición configurables:

| Operación | Variable | Predeterminado | Alcance |
|---|---|---:|---|
| Escritura interactiva | `TURNOBOT_MEDIA_LOCK_INTERACTIVE_TIMEOUT_SECONDS` | 30 s | Espera máxima antes de fallar la petición |
| Backup/restauración | `TURNOBOT_MEDIA_LOCK_LONG_TIMEOUT_SECONDS` | 300 s | Espera máxima antes de fallar la tarea |

El plazo se mide con reloj monotónico y funciona mediante `flock` en Linux y
`LockFileEx` no bloqueante en Windows. No limita el tiempo de trabajo bajo lock.
Las unidades propuestas reservan hasta 4 h para la captura y verificación
conjuntas, y 3 h para el backup PostgreSQL o la restauración de media; esos
límites incluyen la espera máxima de adquisición de 5 min. Se dimensionan a
partir del backup PostgreSQL existente de hasta ~2 GB, el límite de media de
~1 GB y la verificación remota adicional; no son una medición de rendimiento
del host y deben revisarse con evidencia de operación. La unidad de aplicación
reserva 2 min para iniciar y usa el límite interactivo de 30 s.

### Recuperar un conjunto coordinado

1. Seleccionar un marcador de completitud y verificar su sidecar y su SHA-256.
   Descargar el manifiesto `pending` indicado por el marcador, verificar su
   sidecar y hash, y luego descargar exactamente los dos objetos indicados,
   validando los sidecars y SHA-256; no escoger cada backup por separado ni por
   timestamps. No existe aún un comando automático que verifique toda esta
   cadena remota.
2. Verificar el dump con `python scripts/verify_backup_postgresql.py <dump>`.
   Restaurarlo primero en una base PostgreSQL aislada y descartable y validar
   allí el esquema y los datos.
3. En una ventana de mantenimiento, indicar el tarball en
   `/etc/turnobot-media-restore.env` y ejecutar
   `sudo systemctl start turnobot-media-restore.service`. El servicio carga
   también `/etc/turnobot.env` y corre como `ubuntu`; equivale a ejecutar
   `restore_media_backup.py --tarball <media.tar.gz> --target-dir <TURNOBOT_MEDIA_DIR> --replace-existing`.
   El script exige backup y sidecar válidos, conserva el árbol anterior como
   rollback y mantiene un journal si la publicación se interrumpe.
4. Aplicar el dump PostgreSQL validado como parte de la misma ventana de
   mantenimiento. No reabrir tráfico entre la sustitución de media y la
   restauración de la base: el intercambio del directorio y la restauración de
   PostgreSQL no son una transacción atómica conjunta.
5. Validar que las URLs de `business_visual_identity` correspondan a archivos
   presentes y legibles en el árbol restaurado. Mantener el directorio
   `rollback-*` hasta terminar las verificaciones; eliminarlo únicamente tras
   confirmar el conjunto restaurado.

La restauración de media no cambia PostgreSQL y la restauración de PostgreSQL
no cambia media. Por tanto, nunca se debe ejecutar solo una mitad de un conjunto
coordinado para reabrir el servicio. El lock no coordina otras aplicaciones o
escrituras directas a PostgreSQL que no pasen por las rutas/servicios de
TurnoBot; esas escrituras deben permanecer detenidas durante la captura y la
recuperación.

### Verificación de sidecars y retención coordinada (propuesta)

`verify_media_backup.py` exige el sidecar por defecto, igual que la restauración.
El único modo sin sidecar es explícito:
`python scripts/verify_media_backup.py --tarball RUTA --local-archive-only`.
Ese modo informa `verification_mode=local_archive_only` y el sidecar faltante;
no valida un conjunto remoto recuperable y nunca se usa en restauración.

La retención PostgreSQL existente conserva puntos locales 3/2/2 (máximo 7) y
solo permite `--apply` con manifiesto HMAC y evidencia remota activa. No gestiona
conjuntos PostgreSQL+media ni borra objetos de S3. Propuesta segura, aún no
implementada:

1. Seleccionar como puntos retenidos hasta 3 conjuntos completos diarios, 2
   semanales ISO y 2 mensuales. Un punto es completo solo si su marcador y su
   sidecar verifican manifiesto, sidecars y ambos artefactos.
2. Aplicar retención al `set_id` como unidad: mantener o eliminar juntos dump,
   tarball, sidecars, manifiesto y marcador. No emparejar por timestamp.
3. No hacer elegibles para borrado los objetos huérfanos o conjuntos pendientes
   por edad. Mantenerlos en una lista de revisión y exigir resolución manual;
   los reintentos generan un nuevo UUID y no reutilizan ni sobrescriben claves.
4. Conservar staging local fallido o de estado ambiguo hasta reconciliarlo con
   S3 y el marcador. No existe limpieza automática por edad; alertar al operador
   al umbral de disco operativo vigente y detener nuevas tareas si no hay espacio.
5. Antes de integrar con la retención actual, extender el plan HMAC para
   representar referencias desde conjuntos completos y demostrar que cada
   artefacto conserva al menos una copia remota íntegra. Solo entonces diseñar
   borrados remotos con doble comprobación y aprobación explícita.

Hasta implementar y aprobar esa política, los conjuntos completos e
incompletos pueden acumular objetos remotos y staging local. No configurar una
regla lifecycle que los borre automáticamente.

### Remota (streaming SHA256)
```bash
# Verificar dump específico en S3
python -c "
import boto3, hashlib
s3 = boto3.client('s3', region_name='us-east-2')
obj = s3.get_object(Bucket='turnobot-backups-...', Key='postgres/2026/11/turnobot-pg-20261124-033055.dump')
data = obj['Body'].read()
print(hashlib.sha256(data).hexdigest())
"
```

## Restauración (Entorno Aislado — NO PRODUCCIÓN)

```bash
# Crear DB temporal
createdb -U postgres turnobot_restore_test

# Restaurar
pg_restore -U postgres -d turnobot_restore_test -v backups_pg/turnobot-pg-YYYYMMDD-HHMMSS.dump

# Verificar
psql -U postgres -d turnobot_restore_test -c "\dt"
psql -U postgres -d turnobot_restore_test -c "SELECT count(*) FROM tenants;"

# Limpiar
dropdb -U postgres turnobot_restore_test
```

**NUNCA** restaurar sobre la base de producción (`turnobot`). Usar siempre base temporal descartable.

## Monitoreo y Alertas

| Check | Frecuencia | Alerta |
|-------|------------|--------|
| `turnobot-backup.service` | Cada 5 min (healthcheck) | Fallo backup |
| `turnobot-backup-verify.service` | Semanal (dom 04:30) | Dump corrupto |
| Marker `.uploaded` faltante | Manual / script | Gap en S3 |
| Sidecar `.sha256` mismatch | Dry-run retención | Corrupción local |

## Recuperación de Gaps S3

```bash
# Re-subida de dumps sin marker
python scripts/s3_backup_recovery.py --backups-dir backups_pg --state-dir state/s3_backup_uploads

# Subida manual de un dump específico
python scripts/upload_s3_backup.py --mode new \
  --pointer /run/turnobot-backup/backup.<run_id>.ptr \
  --expect-run-id <run_id>
```

## Troubleshooting

| Síntoma | Causa probable | Solución |
|---------|----------------|----------|
| `handoff_dispatch_failed` | Polkit/permission en handoff | Verificar prefijo `+` en `ExecStartPost` (ver `s3-upload.conf`) |
| `marker_invalid` | Marker corrupto o SHA mismatch | Regenerar marker tras verificar SHA256 local/S3 |
| `sidecar_invalid` | Sidecar corrupto o tamaño ≠ 99 | Regenerar: `sha256sum dump > dump.sha256` |
| `remote_verification_failed` | S3 mismatch o permisos | Verificar IAM + recalcular SHA256 streaming |

## Métricas Actuales (2026-11-30)

| Métrica | Valor |
|---------|-------|
| Dumps locales (canónicos) | 13 |
| Sidecars locales | 9 |
| Marcadores `.uploaded` | 10 |
| Objetos S3 (dumps) | 16 |
| Objetos S3 (sidecars) | 16 |
| Espacio local `backups_pg/` | 2.2 MB |
| Espacio S3 | 1.8 MB |
| Retención dry-run KEEP | 7 |
| Retención dry-run DELETE_CANDIDATES | 1 (11/30-033055) |

---

## Referencias

- `scripts/backup_postgresql.py` — Backup principal
- `scripts/upload_s3_backup.py` — Subida S3
- `scripts/backup_retention.py` — Retención 3/2/2
- `scripts/verify_backup_postgresql.py` — Verificación
- `scripts/s3_backup_recovery.py` — Recuperación gaps
- `/etc/systemd/system/turnobot-backup*.timer/.service` — Timers y servicios
- `state/s3_backup_uploads/*.uploaded` — Marcadores locales

---

*Última actualización: 2026-11-30 — Basado en commit `c1a2597` y auditoría de conciliación*
