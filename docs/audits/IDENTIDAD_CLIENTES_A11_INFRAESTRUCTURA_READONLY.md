# Identidad de Clientes — A-11: Auditoría de Infraestructura Productiva (Solo Lectura)

**Fecha y hora de inspección:** 2026-12-10 (UTC).
**Rama / SHA:** `feature/customer-identity-schema` / `295ee593155c6239b4018cee398ded2cb93d12a6`
**A-11: ABIERTO.** Esta auditoría no autoriza ejecutar la migración. Decisión final: propietario.

**Etiquetas:** **Medido** (AWS de solo lectura en esta inspección) · **Documentado** (repo) ·
**Inferencia** · **No verificable** (requiere shell o DSN no autorizados).

---

## 1. Identidad AWS utilizada

- Perfil: `turnobot-readonly` → `arn:aws:iam::528120377808:user/turnobot-agent-readonly`
  (cuenta `528120377808`). **Medido** con `sts get-caller-identity`.
- Región: `us-east-2` (configurada en el perfil). **Medido.**

## 2. Instancia verificada

| Dato | Valor | Estado |
|---|---|---|
| Instancia | `i-008fce10e17156007` (`Turnobot`) | **Medido** |
| Estado | `running` | **Medido** |
| Tipo | `t3.micro` | **Medido** |
| Zona | `us-east-2c` | **Medido** |
| Arquitectura | `x86_64` | **Medido** |
| AMI | `ami-020ba0ae8c230ae28` | **Medido** |
| Plataforma | Linux/UNIX | **Medido** |
| Lanzamiento | 2026-10-21T23:41:37Z | **Medido** |
| Estado system/instance | `ok` / `ok` | **Medido** (`describe-instance-status`) |

## 3. Estado del servidor (general)

Instancia en ejecución y con checks de EC2 en `ok`. El estado interno (servicios, carga, errores)
**no pudo verse**: requiere shell en el servidor (SSM/SSH), no disponible con el perfil de solo lectura
y no autorizado en esta tarea. CloudWatch Logs no tiene grupos de log consultables. **No verificable.**

## 4. Memoria

- RAM nominal del tipo `t3.micro`: **1 GiB (1.024 MiB)**. **Medido** (metadatos del instance type).
- RAM disponible/real usada, buffers/caché, procesos de mayor consumo: **No verificable** (requiere
  `free`, `/proc/meminfo`, `ps` en el servidor). El agente de CloudWatch no publica métricas de memoria
  (`CWAgent` inexistente en CloudWatch). **No se inventan valores.**

## 5. Swap

**No verificable** (requiere `swapon --show`/`/proc/meminfo` en el servidor). Sin métricas de swap
publicadas. Pendiente para la ventana.

## 6. CPU (Medido)

`CPUUtilization` de AWS/EC2, últimos 7 días (enero de puntos por hora):

| Métrica | Valor |
|---|---|
| Promedio de los promedios horarios | 0,275 % |
| Máximo observado | 48,104 % |
| Mínimo | 0,150 % |

La instancia está prácticamente ociosa en CPU. Diferencia importante: el máximo puntual (48 %) no
implica uso sostenido.

## 7. Créditos T3 (Medido)

| Métrica | Promedio | Máximo | Mínimo |
|---|---|---|---|
| `CPUCreditBalance` | 288,0 | 288,0 | 286,745 |
| `CPUCreditUsage` | 0,028 | 2,044 | 0,016 |
| `CPUSurplusCreditBalance` | 0 | 0 | 0 |
| `CPUSurplusCreditsCharged` | 0 | 0 | 0 |

El saldo de créditos está prácticamente al máximo (288 es el tope de `t3.micro`) y no hay cargos por
superávit. **Riesgo de agotamiento de créditos: bajo con la carga actual.** Una construcción de índice
sostenida podría consumir créditos más rápido; el saldo actual da margen, pero el consumo real durante
la migración es **Desconocido**.

## 8. Almacenamiento (Medido)

| Dato | Valor |
|---|---|
| Volumen | `vol-00ef8000e163bca86` |
| Tamaño | 60 GiB |
| Tipo | gp3 |
| IOPS | 3.000 |
| Throughput | 125 MB/s |
| Estado | `in-use` |
| Zona | `us-east-2c` |
| Cifrado | **`false`** (observado; no se modifica) |

`VolumeQueueLength` (AWS/EBS, 7 días): promedio 0,001, máximo 1,047 → sin presión de I/O observable.
Espacio libre en el sistema de archivos: **No verificable** (requiere `df`/`lsblk` en el servidor).

## 9. PostgreSQL

**No verificable.** `TURNOBOT_METRICS_PG_URL` no está configurada en el entorno. No se usaron
`TURNOBOT_PG_URL` ni `DATABASE_URL` (credenciales productivas). No se intentó acceso por otra vía.
Quedan pendientes versión real, `shared_buffers`, `work_mem`, `maintenance_work_mem`, `max_connections`,
timeouts, conexiones, transacciones, locks, tamaño de la base y de `appointments`, y conteo por estado.

## 10. Índice actual

**No verificable** sin conexión a PostgreSQL. No se asume que la migración 010 esté aplicada ni que el
índice tenga la definición antigua; debe comprobarse en el preflight de la ventana.

## 11. Duplicados

**No verificable** sin conexión. La consulta está preparada (misma expresión del índice: `business_id,
appointment_date, appointment_time, COALESCE(resource_id, -1)` con `status IN
('confirmed','pending_verification')`) en el runbook de producción y debe ejecutarse en la ventana.

## 12. Servicios y timers

**No verificable en vivo** (requiere `systemctl` en el servidor). Unidades **documentadas** en
`deploy/systemd/` (no confirmadas como instaladas): `turnobot.service`, `turnobot-healthcheck.timer`,
`turnobot-backup.timer`, `turnobot-backup-verify.timer`, `turnobot-backup-prune.timer`,
`turnobot-reminders.timer`, `turnobot-retry-notifications.timer`. Persisten referencias a rutas OCI
(`/home/opc/...`, `/opt/turnobot/venv312`) frente a AWS (`/home/ubuntu/turnobot`): **inconsistencia
documental no resuelta**.

## 13. Backups

**No verificable.** El acceso a S3 está prohibido y la restauración no se ejecuta. Evidencia
suficiente de restaurabilidad del último backup: **pendiente**. El perfil de instancia de producción
tiene acceso S3 de backups, pero no se usó.

## 14. Riesgos

1. RAM de 1 GiB compartida con la aplicación; margen real **desconocido**.
2. Swap y riesgo de OOM **desconocidos**.
3. `statement_timeout=30s` puede ser insuficiente con volumen real (no medido en producción).
4. Bloqueo de `appointments` durante 010 (el healthcheck `SELECT 1` no lo detecta).
5. Volumen real y estado de PostgreSQL **desconocidos**.
6. Problema posterior al COMMIT sin rollback automático.
7. Rutas de servicio OCI/AWS inconsistentes.
8. EBS sin cifrado (observado).

## 15. Diferencias con el runbook

- **Cumplido/confirmado:** identidad y tipo de EC2, EBS 60 GiB gp3 3.000 IOPS/125 MB/s, región,
  arquitectura, PostgreSQL 16 (antecedente; versión exacta no verificada), créditos T3 sanos.
- **Parcialmente confirmado:** CPU: muy baja; créditos con margen.
- **No cumplido / no verificable:** memoria, swap, umbrales, estado de PostgreSQL, índice,
  duplicados, servicios, timers, backups. El runbook ya los listaba como evidencia pendiente.
- **Riesgos nuevos:** `CWAgent` ausente (sin métricas de memoria), EBS sin cifrado, ninguna evidencia
  de restauración de backup reciente.
- No se modificó el runbook.

## 16. Evaluación de I0

I0 sigue siendo **técnicamente viable en principio**: CPU ociosa, créditos T3 altos, disco con I/O
despreciable. Los factores que podrían aumentar el tiempo real: volumen real de `appointments`,
presión de memoria/swap, agotamiento de créditos durante una construcción sostenida, latencia de EBS,
y contención de locks.

**Condiciones de advertencia/aborto (valores numéricos pendientes de definir con la ventana):**
- Abortar si swap en uso crece de forma sostenida o `MemAvailable` cae a un nivel crítico.
- Abortar si los créditos T3 bajan de forma marcada durante la operación.
- Abortar si hay duplicados, escrituras activas, locks incompatibles o backup no restaurable.

**La evidencia es insuficiente** para declarar la infraestructura lista: falta verificación de RAM,
swap, PostgreSQL y backups.

## 17. Condiciones pendientes

- DSN de métricas PostgreSQL de solo lectura (`TURNOBOT_METRICS_PG_URL` o equivalente) o acceso autorizado.
- Sesión de shell autorizada (SSM) o ventana con 5432 restringido para memoria/swap/servicios.
- Evidencia de restauración de backup reciente.
- Volumen real y preflight de duplicados.
- Definición numérica de umbrales.

## 18. Tabla de resultados

| Área | Resultado | Evidencia |
|---|---|---|
| Identidad EC2 | **OK** | `t3.micro`, running, `us-east-2c`, x86_64 |
| RAM | **Parcial** | 1.024 MiB nominales; disponible real no verificable |
| Swap | **No verificable** | Requiere shell en servidor |
| CPU | **OK** | 7d: prom. 0,275 %, máx. 48,1 % |
| Créditos T3 | **OK** | Saldo ~288 (tope); sin superávit |
| Disco | **Parcial** | 60 GiB gp3, cola I/O ~0; espacio libre no verificable |
| PostgreSQL | **No verificable** | Sin DSN de métricas autorizada |
| Índice actual | **No verificable** | Sin conexión |
| Duplicados | **No verificable** | Consulta preparada para la ventana |
| Servicios | **No verificable** | Solo unidades documentadas |
| Timers | **No verificable** | Solo unidades documentadas |
| Backups | **No verificable** | Sin evidencia de restauración |
| Viabilidad I0 | **Condicional** | Factores CPU/disco favorables; faltan RAM/PG/backups |

## 19. Conclusión

### APTO CON CONDICIONES

La infraestructura observada (CPU ociosa, créditos T3 con margen, almacenamiento sin presión) no
presenta señales de agotamiento, pero **no hay evidencia suficiente** sobre memoria, swap, estado de
PostgreSQL, servicios ni backups. Esta clasificación **no autoriza** ejecutar la migración.

---

**A-11 ABIERTO. Sin migración ejecutada. Sin cambios en datos, índices, servicios, configuración ni AWS.**
