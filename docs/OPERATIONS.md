# Operaciones y Mantenimiento — TurnoBot

## Resumen

Procedimientos operativos para mantener TurnoBot en producción de forma segura y predecible.

## Servicios Systemd

| Servicio | Descripción | Timer | Estado Normal |
|----------|-------------|-------|---------------|
| `turnobot.service` | Flask + Waitress | — | `active (running)` |
| `turnobot-backup.service` | Backup PostgreSQL | `turnobot-backup.timer` (03:30 UTC) | `inactive (dead)` |
| `turnobot-backup-s3@<run_id>.service` | Subida S3 | Handoff desde backup | `inactive (dead)` |
| `turnobot-backup-verify.service` | Verificación dump | `turnobot-backup-verify.timer` (dom 04:30) | `inactive (dead)` |
| `turnobot-healthcheck.service` | Health check | `turnobot-healthcheck.timer` (cada 5 min) | `inactive (dead)` |
| `turnobot-failure-notify@.service` | Notificación fallos | OnFailure= | `inactive (dead)` |

### Comandos Útiles

```bash
# Estado de todos los servicios turnobot
systemctl list-units 'turnobot*'

# Ver logs de un servicio
journalctl -u turnobot.service -f
journalctl -u turnobot-backup.service --since "24 hours ago"

# Ver estado de timers
systemctl list-timers 'turnobot*'

# Forzar backup manual (crea dump + handoff S3)
systemctl start turnobot-backup.service

# Verificar dump más reciente
systemctl start turnobot-backup-verify.service

# Ver handoff logs
journalctl -t turnobot-backup-handoff -f
```

## Health Checks

| Endpoint | Descripción | Esperado |
|----------|-------------|----------|
| `http://127.0.0.1:5000/health` | Local (DB + app) | `200 {"database":"ok","status":"ok"}` |
| `https://turnobot.net.ar/health` | Público (via Nginx) | `200 {"database":"ok","status":"ok"}` |

```bash
# Verificar local
curl -sS http://127.0.0.1:5000/health

# Verificar público
curl -sSk https://turnobot.net.ar/health
```

## Base de Datos PostgreSQL

### Estado y Conexión
```bash
# Estado servicio
systemctl status postgresql

# Conexión local
psql -U turnobot -d turnobot -c "SELECT version();"

# Tamaño base de datos
psql -U turnobot -d turnobot -c "SELECT pg_size_pretty(pg_database_size('turnobot'));"
```

### Mantenimiento Rutinario
```bash
# Vacuum analyze (semanal, via cron pg)
sudo -u postgres psql -d turnobot -c "VACUUM ANALYZE;"

# Reindex (mensual, ventana mantenimiento)
# REINDEX DATABASE turnobot;  -- Requiere downtime
```

### Backups (ver BACKUPS.md)
- Automático: 03:30 UTC diario (`turnobot-backup.timer`)
- Verificación: domingos 04:30 UTC (`turnobot-backup-verify.timer`)
- Retención: política 3/2/2 (manual con manifiesto)

## Nginx

### Configuración
- **Archivo**: `/etc/nginx/sites-available/turnobot`
- **SSL**: Certbot/Let's Encrypt (renovación automática)
- **Proxy**: `proxy_pass http://127.0.0.1:5000;`
- **Headers**: `X-Forwarded-For`, `X-Forwarded-Proto`, `Host`

### Comandos
```bash
# Test config
nginx -t

# Recargar (sin downtime)
systemctl reload nginx

# Ver logs
tail -f /var/log/nginx/turnobot-access.log
tail -f /var/log/nginx/turnobot-error.log
```

## Logs y Diagnóstico

### Ubicaciones
| Log | Ubicación |
|-----|-----------|
| App (Flask) | `journalctl -u turnobot.service` |
| Nginx access | `/var/log/nginx/turnobot-access.log` |
| Nginx error | `/var/log/nginx/turnobot-error.log` |
| PostgreSQL | `/var/log/postgresql/postgresql-16-main.log` |
| Backup | `journalctl -u turnobot-backup.service` |
| S3 handoff | `journalctl -t turnobot-backup-handoff` |

### Comandos Útiles
```bash
# Seguir logs app en tiempo real
journalctl -u turnobot.service -f

# Últimos errores backup
journalctl -u turnobot-backup.service -p err --since "24 hours ago"

# Filtrar por tenant (si hay request_id)
journalctl -u turnobot.service | grep "tenant_id=123"

# Espacio en disco
df -h /

# Memoria y CPU
free -h
top -bn1 | head -20
```

## Despliegue y Actualización

### Procedimiento Estándar (No Automatizado — Requiere Aprobación)

```bash
# 1. En servidor AWS
cd /home/ubuntu/turnobot

# 2. Verificar estado actual
git status
git log -1 --oneline

# 3. Fetch y verificar diff
git fetch origin
git log HEAD..origin/main --oneline

# 4. Backup pre-deploy (manual)
pg_dump -Fc -U turnobot -d turnobot > backups_pg/turnobot-pg-predeploy-$(date -u +%Y%m%d-%H%M%S)Z.dump

# 5. Fast-forward merge
git pull --ff-only origin main

# 6. Instalar dependencias si cambió requirements
pip install -r requirements.txt

# 7. Migraciones (si las hay)
python scripts/migrate_pg.py

# 8. Reiniciar servicio app (zero-downtime preferible)
systemctl reload turnobot.service
# O si requiere reinicio completo:
systemctl restart turnobot.service

# 9. Verificar health
curl -sS http://127.0.0.1:5000/health
curl -sSk https://turnobot.net.ar/health
```

**Nota**: No usar `git reset --hard`, `git clean`, ni `git push` sin autorización explícita.

## Mantenimiento de Backups (ver BACKUPS.md)

### Verificación Diaria
```bash
# Verificar que backup de ayer existe
ls -lh /home/ubuntu/turnobot/backups_pg/turnobot-pg-$(date -d "yesterday" +%Y%m%d)*.dump

# Verificar marker S3
cat /home/ubuntu/turnobot/state/s3_backup_uploads/turnobot-pg-$(date -d "yesterday" +%Y%m%d)*.uploaded
```

### Verificación Semanal (Domingo)
```bash
# Ejecutar verificación manual
systemctl start turnobot-backup-verify.service
journalctl -u turnobot-backup-verify.service -f
```

### Limpieza (Solo con Autorización)
```bash
# Dry-run retención
python scripts/backup_retention.py --mode dry-run --remote-verify

# Si OK y autorizado: generar manifiesto + apply
# python scripts/backup_retention.py --mode plan --remote-verify --emit-manifest manifest.json
# python scripts/backup_retention.py --mode apply --manifest manifest.json --remote-verify
```

## Escalado y Capacidad

### Límites Actuales (EC2 t3.medium / 4GB RAM)
| Recurso | Uso Actual | Límite | Acción si >80% |
|---------|------------|--------|----------------|
| CPU | ~15% | 80% | Escalar a t3.large |
| RAM | ~45% | 80% | Optimizar queries / escalar |
| Disco | 11% (6.3/58 GB) | 80% | Limpiar logs / escalar volumen |
| Conexiones PG | ~15/100 | 80% | Aumentar `max_connections` |

### Alertas Configuradas (Manual)
- Disco > 80% → Revisar logs/backups
- CPU > 80% sostenido 10 min → Investigar
- Backup fallido > 2 días → Alerta crítica
- Health check fallido > 5 min → Alerta crítica

## Actualizaciones de Sistema

```bash
# Solo paquetes de seguridad (no kernel)
apt update && apt list --upgradable 2>/dev/null | grep -i security

# Aplicar solo seguridad
apt upgrade -y --only-upgrade $(apt list --upgradable 2>/dev/null | grep -i security | cut -d/ -f1)

# NO hacer: apt upgrade (puede romper dependencias)
# NO reiniciar sin ventana de mantenimiento
```

## Contactos y Escalamiento

| Rol | Contacto | Escala |
|-------|----------|--------|
| DevOps Principal | (interno) | 15 min |
| DBA PostgreSQL | (interno) | 30 min |
| AWS Support | Business | 1 hora |
| Certificados TLS | Certbot auto | 30 días antes expiración |

---

## Checklists Rápidos

### Pre-Deploy
- [ ] Backup pre-deploy creado
- [ ] Tests pasan en CI
- [ ] Diff revisado
- [ ] Ventana de mantenimiento acordada

### Post-Deploy
- [ ] Health local OK
- [ ] Health público OK
- [ ] Logs sin errores nuevos
- [ ] Backup de hoy creado (03:30 UTC)

### Semanal (Lunes)
- [ ] Verificar backups últimos 7 días
- [ ] Revisar logs errores
- [ ] Espacio disco < 70%
- [ ] Certificados TLS > 30 días

---

*Última actualización: 2026-11-30 — Basado en commit `c1a2597` y auditoría operativa*