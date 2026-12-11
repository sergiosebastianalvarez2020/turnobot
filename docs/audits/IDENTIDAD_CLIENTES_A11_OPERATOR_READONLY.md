# Identidad de Clientes — A-11: Auditoría de Producción con Perfil Operador

**Fecha:** 2026-12-10
**Rama / SHA:** `feature/customer-identity-schema` / `295ee593155c6239b4018cee398ded2cb93d12a6`
**A-11: ABIERTO.** La clasificación de este informe **no** autoriza ejecutar la migración.

**Etiquetas:** **Medido** (AWS de solo lectura) · **Documentado** (repo) · **Inferencia** ·
**No verificable** (requiere ejecución remota no autorizada o DSN inexistente).

---

## 1. Identidad AWS utilizada

- Perfil `turnobot-operator` → `arn:aws:iam::528120377808:user/turnobot-agent-operator`
  (cuenta `528120377808`). **Medido.**
- Región `us-east-2`. **Medido.**

## 2. Permisos efectivos relevantes

- Política administrada adjunta al usuario: **`AdministratorAccess`**. **Medido** (solo lectura IAM).
- Grupo: `TurnoBotAgentsOperator`.
- **Implicación:** el perfil puede escribir, pero esta auditoría usó únicamente operaciones de lectura.
  No se ejecutó ninguna acción de escritura sobre AWS, PostgreSQL ni el servidor.

## 3. Instancia verificada

| Dato | Valor | Estado |
|---|---|---|
| Instancia | `i-008fce10e17156007` | **Medido** |
| Tipo / estado | `t3.micro` / `running` | **Medido** |
| Zona | `us-east-2c` | **Medido** |
| Arquitectura | `x86_64` | **Medido** |
| Checks de EC2 | system `ok`, instance `ok` | **Medido** |
| SSM | administrada, `PingStatus=Online`, agente 3.3.4793.0 | **Medido** |
| SO (SSM) | `Ubuntu`, plataforma `26.04` | **Medido** |
| Host interno | `ip-172-31-33-110.us-east-2.compute.internal` | **Medido** |
| Volumen | `vol-00ef8000e163bca86`, 60 GiB gp3, 3.000 IOPS, 125 MB/s, sin cifrado | **Medido** |

## 4. RAM y swap

- RAM nominal del tipo `t3.micro`: **1.024 MiB**. **Medido** (metadatos del instance type).
- RAM disponible real, buffers/caché, swap total/usado, procesos de mayor consumo: **No verificable.**
  Requieren ejecutar `free`, `/proc/meminfo`, `swapon`, `vmstat`, `ps` en el servidor. La sesión SSM
  existe, pero esta tarea **prohíbe** `SendCommand`/`AWS-RunShellScript` y sesiones interactivas con
  capacidad de escritura, y no existe un mecanismo restringido de solo lectura. No se intentó eludir.
  El agente de CloudWatch no publica memoria/swap (`CWAgent` ausente).

## 5. CPU y créditos T3

**Medido** en AWS/EC2 (últimos 7 días; misma cuenta): CPUUtilization promedio de promedios horarios
0,275 %, máximo puntual 48,104 %, mínimo 0,150 %; `CPUCreditBalance` promedio 288,0 (tope), mínimo
286,745; `CPUCreditUsage` máximo 2,044; créditos de superávit y cargos 0. Coincide con la inspección
previa del perfil de solo lectura. Riesgo de agotamiento de créditos: bajo con la carga actual.

## 6. Almacenamiento

**Medido:** EBS gp3 60 GiB, 3.000 IOPS, 125 MB/s, `in-use`, sin cifrado, `us-east-2c`.
`VolumeQueueLength` promedio ~0,001 (máx. 1,047) en 7 días → sin presión de I/O. Espacio libre dentro
del SO: **No verificable** (requiere `df`/`lsblk` en el servidor).

## 7. PostgreSQL

**No verificable.** No hay DSN de métricas autorizada (`TURNOBOT_METRICS_PG_URL` sigue sin configurarse).
No se usaron `DATABASE_URL` ni `TURNOBOT_PG_URL` (credenciales productivas) ni se leyeron secretos.
No se inició sesión remota. Quedan pendientes versión exacta, parámetros, conexiones, locks, estado y
conteos.

## 8. Tamaño de base y `appointments`

**No verificable** sin conexión a PostgreSQL.

**Indicio indirecto (Documentado/Medido):** el dump diario pesa ~178 KB, lo que sugiere una base pequeña sin volumen comercial relevante; no es una medición del tamaño de `appointments` y no se usa como tal.

## 9. Índices

**No verificable** sin conexión. No se asume si la migración 010 está aplicada. Se comprobará en el
preflight de la ventana.

## 10. Duplicados

**No verificable** sin conexión. Consulta preparada (misma semántica del índice) en el runbook de
producción para ejecutar en la ventana.

## 11. Servicios y timers

**No verificable en vivo** (requiere `systemctl`/`journalctl` remotos, no autorizados). Unidades
**documentadas** en `deploy/systemd/`: `turnobot.service`, `turnobot-healthcheck.timer`,
`turnobot-backup.timer`, `turnobot-backup-verify.timer`, `turnobot-backup-prune.timer`,
`turnobot-reminders.timer`, `turnobot-retry-notifications.timer`. No confirmadas como instaladas.
CloudWatch Logs no tiene grupos de log consultables (lista vacía), por lo que tampoco hay evidencia
de logs desde AWS.

## 12. Backups

**Medido (solo lectura, S3):** bucket `turnobot-backups-528120377808-us-east-2-an`, prefijo `postgres/`.
Últimos objetos:

| Objeto | Tamaño | Fecha |
|---|---|---|
| `postgres/2026/12/turnobot-pg-20261210-033055.dump` | 177.776 B | 2026-12-10T03:30:58Z |
| `...dump.sha256` | 99 B | 2026-12-10T03:30:58Z |
| `postgres/2026/12/turnobot-pg-20261209-033055.dump` | 124.045 B | 2026-12-09T03:30:57Z |
| `postgres/2026/12/turnobot-pg-20261208-033055.dump` | 122.700 B | 2026-12-08T03:30:57Z |

Hay backups diarios recientes con sidecar `.sha256`. `BACKUPS.md` documenta una verificación semanal
(`pg_restore --list`, `turnobot-backup-verify.timer`). **No se descargó ni restauró ningún dump**
(contiene datos reales; además no se autoriza restaurar). **Evidencia de que el último backup puede
restaurarse: PENDIENTE** (no hay prueba de restauración reciente verificada).

## 13. Riesgos encontrados

1. RAM de 1 GiB compartida con la aplicación; margen real desconocido.
2. Swap y riesgo de OOM desconocidos.
3. `statement_timeout=30s` puede ser insuficiente con volumen real.
4. Bloqueo de `appointments` durante 010; el healthcheck (`SELECT 1`) no lo detecta.
5. Sin evidencia reciente de restauración del backup.
6. Inconsistencia de rutas de servicio OCI/AWS sin resolver.
7. EBS sin cifrado (observado).
8. El perfil operador tiene `AdministratorAccess`: alto riesgo de error humano; esta auditoría se limitó a lecturas.

## 14. Evaluación de I0

I0 sigue siendo **viable condicionalmente**: CPU ociosa, créditos T3 altos y disco sin presión. Los
factores que podrían aumentar el tiempo real son el volumen de `appointments`, la presión de memoria /
swap, el agotamiento de créditos durante una construcción sostenida y la contención de locks. La
evidencia sigue siendo **insuficiente** para declarar la infraestructura lista, porque faltan memoria,
swap, estado de PostgreSQL, índice, duplicados y restaurabilidad.

## 15. Información pendiente

- Memoria disponible, swap y procesos (requiere ejecución remota autorizada de comandos de lectura).
- Estado real de PostgreSQL, tamaño de base/`appointments`, índice, migraciones y duplicados
  (requiere DSN de métricas de solo lectura).
- Servicios/timers activos y logs (requiere `systemctl`/`journalctl` remotos).
- Prueba de restauración de backup en entorno aislado.
- Umbrales numéricos de memoria/swap/CPU.

## 16. Recomendación final

### APTO CON CONDICIONES

La infraestructura AWS observada no muestra señales de agotamiento (CPU, créditos, I/O), pero las
comprobaciones internas del servidor y de PostgreSQL siguen bloqueadas por restricciones de acceso de
esta tarea. **No se declara producción preparada.**

---

**A-11 ABIERTO. Sin migraciones, sin cambios en datos/índices/permisos, sin detención de servicios, sin reinicios, sin cambios en AWS ni en backups, sin despliegues.**
