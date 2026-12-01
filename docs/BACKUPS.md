# Sistema de Backups — TurnoBot

## Resumen

Sistema automático de backup PostgreSQL con subida a S3, verificación de integridad y política de retención 3/2/2 (3 diarios + 2 semanales + 2 mensuales = máx. 7 puntos de recuperación).

## Arquitectura

### Componentes

| Componente | Script | Trigger | Descripción |
|------------|--------|---------|-------------|
| Backup diario | `backup_postgresql.py` | `turnobot-backup.timer` (03:30 UTC) | `pg_dump -Fc` → `backups_pg/` |
| Subida S3 | `upload_s3_backup.py` | Handoff desde backup (`turnobot-backup-s3@<run_id>.service`) | Streaming a S3 + sidecar `.sha256` |
| Verificación semanal | `verify_backup_postgresql.py` | `turnobot-backup-verify.timer` (dom 04:30 UTC) | `pg_restore --list` en dump más reciente |
| Retención | `backup_retention.py` | Manual / `--mode dry-run` | Política 3/2/2 + manifiesto HMAC |
| Recuperación S3 | `s3_backup_recovery.py` | Manual | Re-subida de gaps S3 |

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
3. Marker `.uploaded` local válido
4. Verificación remota S3 OK (SHA256 streaming match + sidecar S3 + metadatos)

### Dry-run vs Apply

```bash
# Solo plan (por defecto)
python scripts/backup_retention.py --mode dry-run --remote-verify

# Plan + manifiesto (requiere --remote-verify)
python scripts/backup_retention.py --mode plan --remote-verify --emit-manifest manifest.json

# Aplicar (requiere manifiesto firmado + --remote-verify)
python scripts/backup_retention.py --mode apply --manifest manifest.json --remote-verify
```

**Nunca elimina por defecto**. `--apply` requiere manifiesto HMAC firmado + verificación remota activa.

## Verificación de Integridad

### Local
```bash
# Verificar dump específico
python scripts/verify_backup_postgresql.py backups_pg/turnobot-pg-YYYYMMDD-HHMMSS.dump

# Verificar el más reciente
python scripts/verify_backup_postgresql.py
```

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