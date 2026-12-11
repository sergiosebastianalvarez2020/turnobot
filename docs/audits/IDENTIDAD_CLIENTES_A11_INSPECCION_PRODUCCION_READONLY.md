# Identidad de Clientes — A-11: Inspección Final de Producción (SSM, Solo Lectura)

**Fecha y hora:** 2026-12-11 02:35–03:00 UTC (hora del servidor).
**Rama / SHA:** `feature/customer-identity-schema` / `295ee593155c6239b4018cee398ded2cb93d12a6`
**A-11: ABIERTO.** Este informe no autoriza ejecutar la migración.

**Estados usados:** VERIFICADO · NO VERIFICADO · PENDIENTE · RIESGO DETECTADO.

---

## 1. Identidad AWS utilizada

- Perfil `turnobot-operator` → `arn:aws:iam::528120377808:user/turnobot-agent-operator`
  (cuenta `528120377808`), región `us-east-2`. **VERIFICADO** (`sts get-caller-identity`).
- SSM: instancia `i-008fce10e17156007` administrada, `PingStatus=Online`, plataforma `Ubuntu 26.04`.
  **VERIFICADO.**

## 2. Recursos inspeccionados

Instancia EC2 `i-008fce10e17156007` (`t3.micro`, `running`, `us-east-2c`, x86_64, AMI
`ami-020ba0ae8c230ae28`), volumen `vol-00ef8000e163bca86` (60 GiB gp3, 3.000 IOPS, 125 MB/s, sin
cifrado), servicios systemd, timers, memoria, swap, disco, procesos y backups en S3. **No** se
inspeccionó el contenido de la base (sin conexión de solo lectura autorizada).

## 3. Comandos de lectura ejecutados

Vía `AWS-StartNonInteractiveCommand` (sesión SSM), uno a uno y secuencialmente:

`uptime` · `free -h` · `cat /proc/meminfo` · `swapon --show` · `vmstat 1 5` · `ps aux --sort=-%mem` ·
`df -h` · `lsblk` · `ls /usr/lib/postgresql` · `systemctl list-timers --all --no-pager` ·
`systemctl status turnobot.service --no-pager` · `systemctl status postgresql --no-pager` ·
`systemctl status postgresql@18-main --no-pager` ·
`systemctl list-units --type=service --state=running --no-pager` ·
`journalctl -u turnobot.service -p warning -n 100 --no-pager` ·
`journalctl -u postgresql@18-main -p warning -n 100 --no-pager` · `journalctl -k -p err -n 30 --no-pager` ·
`tail -n 30 /var/log/postgresql/postgresql-18-main.log` · `ls -lh /home/ubuntu/turnobot/backups_pg`.

Ninguno modifica estado. Las sesiones ejecutan como `ssm-user` (no root).

## 4. Memoria, swap, CPU y disco

### Memoria — VERIFICADO
`free -h`: total **908 MiB** (`MemTotal` 930.432 kB), usado 409 MiB, libre 78 MiB, buff/cache 563 MiB,
**disponible 498 MiB**.

### Swap — VERIFICADO
`/swapfile` de **2,0 GiB**, con **136 MiB usados**. `SwapCached` ~78 MB indica que ya hubo intercambio.
Por servicio: `turnobot.service` usa **49,4 MiB** de swap (pico 49,4 MiB); `postgresql@18-main` usa
**12,1 MiB** (pico 17,5 MiB).

### CPU — VERIFICADO
`uptime`: carga 0,00/0,01/0,00. `vmstat 1 5`: CPU idle 98–100 %, `wa` 0–1. CloudWatch (7 días):
CPUUtilization promedio 0,275 %, máximo puntual 48,1 %. `CPUCreditBalance` ~288 (tope), `CPUCreditUsage`
máximo 2,044, superávit 0 → créditos T3 sanos.

### Disco — VERIFICADO
`df -h`: `/dev/root` 58 G, usados 6,4 G, disponibles **51 G (12 %)**; `/boot` 989 M al 18 %; `tmpfs`
pequeños. EBS gp3 sin presión de I/O (`VolumeQueueLength` ~0).

### Procesos principales (RSS) — VERIFICADO
`waitress-serve` (TurnoBot, usuario `ubuntu`) ~74 MB (7,9 %); `fwupd` ~35 MB; `systemd-journald`
~31 MB; `snapd` ~27 MB; `ssm-agent-worker` ~25 MB; `postgres: 18/main` (idle, usuario `turnobot_app`)
~18 MB; `postgres` principal ~13 MB.

### OOM / errores de disco — NO VERIFICADO
No hay evidencia de OOM en el journal accesible, pero `ssm-user` no pertenece a `adm`/`systemd-journal`,
por lo que el journal está restringido y "sin entradas" no prueba ausencia de OOM.

## 5. Servicios y timers

### Servicios activos relevantes — VERIFICADO
`turnobot.service` (TurnoBot Flask/Waitress, activo desde 2026-12-10 06:21 UTC, 20 h, memoria 76,8 MB,
pico 110,9 MB), `postgresql@18-main.service`, `nginx.service`, `cron.service`, `rsyslog.service`,
`ssh.service`, `unattended-upgrades.service`, `snap.amazon-ssm-agent`.
**No hay servicio de CloudWatch Agent** en ejecución.

### Timers activos de TurnoBot — VERIFICADO
- `turnobot-healthcheck.timer` (cada ~5 min).
- `turnobot-backup.timer` (diario 03:30 UTC; última ejecución 2026-12-10 03:30:54).
- `turnobot-backup-verify.timer` (semanal, domingo 04:30 UTC; última 2026-12-06).

No aparecen timers de `reminders` ni `retry-notifications` activos en el sistema real (los documentos de
`deploy/systemd/` son una referencia que no coincide completamente con lo instalado).

### Rutas reales vs documentación — RIESGO DETECTADO (resuelto parcialmente)
El proceso real es `/home/ubuntu/turnobot/.venv312/bin/...` (no `/opt/turnobot/venv312`). Las unidades
de `deploy/systemd/` con rutas `/home/opc/...` corresponden a la era OCI y no reflejan la instalación AWS.

## 6. PostgreSQL

### Versión del motor — RIESGO DETECTADO
La inspección de procesos y servicios muestra **PostgreSQL 18** (`/usr/lib/postgresql/18/bin/postgres`,
cluster `18-main`; `/usr/lib/postgresql` contiene solo `18`). El contexto de A-11 asumía **16**.
Ninguna migración de identidad se validó en PostgreSQL 18 (el laboratorio fue 16.15).

### Estado y datos de la base — PENDIENTE
No se consultó la base: no existe una conexión de solo lectura previamente configurada
(`TURNOBOT_METRICS_PG_URL` no está definida) y no se usaron credenciales administrativas ni de la
aplicación. Pendientes: tamaño de la base, tablas, `appointments`, conteo por estado, índices,
`schema_migrations`, `shared_buffers`/`work_mem`, `lock_timeout`/`statement_timeout` efectivos y
`max_connections`.

### Índices — PENDIENTE
### Duplicados — PENDIENTE
No ejecutados. Consulta preparada con la clave exacta
(`business_id, appointment_date, appointment_time, COALESCE(resource_id, -1)`, `status IN
('confirmed','pending_verification')`) para una ventana con DSN de solo lectura.

## 7. Estado de los índices

**PENDIENTE** sin conexión a la base. No se asume si la migración 010 está aplicada.

## 8. Resultado de detección de duplicados

**PENDIENTE.** No se ejecutó. No se corrigieron datos.

## 9. Estado de backups

**VERIFICADO (metadatos S3, solo lectura):** bucket `turnobot-backups-528120377808-us-east-2-an`.
Último objeto `postgres/2026/12/turnobot-pg-20261210-033055.dump` de **177.776 B**,
modificado 2026-12-10T03:30:58Z, con sidecar `.sha256` (99 B). Backups diarios los días 08, 09 y 10.
Backup local (`/home/ubuntu/turnobot/backups_pg`): **NO VERIFICADO** (permiso denegado al usuario de sesión).
**Evidencia de restaurabilidad: PENDIENTE** (no se descargó ni restauró ningún dump; la existencia no
equivale a restauración verificada). Verificación del checksum: **PENDIENTE** (requeriría transferir el
dump; no se autoriza destino de restauración).

## 10. Riesgos identificados

1. **RIESGO DETECTADO** — Producción PostgreSQL **18** frente a migración validada solo en **16**.
2. **RIESGO DETECTADO** — Swap ya en uso (136 MiB) con ~498 MiB disponibles en RAM: margen limitado.
3. RAM de 1 GiB compartida entre la app (~77 MB) y PostgreSQL (~36 MB) más el sistema.
4. `statement_timeout=30s` puede ser insuficiente con volumen real (no medido en producción).
5. Bloqueo de `appointments` durante 010; el healthcheck (`SELECT 1`) no lo detecta.
6. Backup sin evidencia de restauración verificada.
7. Journal restringido: errores de servicios no completamente verificables.
8. EBS sin cifrado (observado).

## 11. Datos que no pudieron verificarse

- Tamaño de la base y de `appointments`; conteo y distribución por estado.
- Índices actuales, definición/validez/unicidad, `schema_migrations`.
- Duplicados.
- Parámetros de PostgreSQL y timeouts efectivos.
- Contenido de backups locales y prueba de restauración.
- Errores de logs (journal restringido, log de PostgreSQL sin permiso).

## 12. Comparación con el laboratorio

El laboratorio (10.000 turnos, PostgreSQL **16.15**, hardware del host de desarrollo) demostró:
migración en 0,405 s, rollback ante duplicados, `lock_timeout` ~5,4 s, `statement_timeout` real a
30,005 s, `DROP INDEX` bloqueando lecturas/escrituras y `CREATE INDEX` permitiendo lecturas. Producción
difiere en **versión del motor (18 vs 16)** y en hardware (`t3.micro`, 1 GiB); los tiempos del
laboratorio **no** se extrapolan.

## 13. Recomendación final sobre I0

### APTO CON CONDICIONES

I0 (migración transaccional en ventana con escrituras suspendidas) sigue siendo conceptualmente viable
—CPU ociosa, créditos T3 sanos, disco holgado con 51 G libres y sin presión de I/O—, pero hay
condiciones bloqueantes antes de autorizar cualquier ejecución:

1. **Validar la migración 010 en PostgreSQL 18** (el laboratorio actual es 16): repetir las pruebas clave
   en un laboratorio PG 18 antes de producción.
2. Obtener una **DSN de métricas de solo lectura** para verificar tamaño, índice, migraciones y
   duplicados.
3. **Verificar una restauración** del backup más reciente en un entorno aislado.
4. Planificar la **ventana con escrituras y cron suspendidos** y monitoreo de memoria/swap.
5. Revisar el log de PostgreSQL y los errores de servicios con acceso autorizado.
6. Aprobar umbrales numéricos de memoria/swap/CPU.

---

**A-11 ABIERTO.** Sin migraciones, sin cambios en datos/índices/permisos, sin detención de servicios,
sin reinicios, sin cambios en AWS ni en backups, sin despliegues.
