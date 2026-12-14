# Identidad de Clientes — A-11.5: Métricas de Producción (Resultados)

> **ESTADO: SUPERADO (PostgreSQL 16).** Este documento se conserva como evidencia histórica y **no debe usarse como runbook vigente**. La referencia operativa actual es PostgreSQL 18.7: [`IDENTIDAD_CLIENTES_A119_RUNBOOK_PRODUCCION.md`](IDENTIDAD_CLIENTES_A119_RUNBOOK_PRODUCCION.md). Sus resultados corresponden al entorno y la versión documentados; no se reinterpretan como ejecutados en 18.7.

**Fecha:** 2026-12-10
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Referencia:** `docs/audits/IDENTIDAD_CLIENTES_A11_METRICAS_PRODUCCION.md` (A-11.4)
**A-11: ABIERTO.** I0/I1/I2 sin aprobación. La migración 010 no se despliega.

**Etiquetas:** **Medido** · **Verificado** · **Inferencia** · **Pendiente** (no disponible).

---

## A. Infraestructura AWS

**Perfil utilizado:** `turnobot-readonly` (identidad `arn:aws:iam::528120377808:user/turnobot-agent-readonly`, cuenta `528120377808`). **Verificado** con `sts get-caller-identity`.
**Región:** `us-east-2` (configurada en el perfil y confirmada). **Verificado.**

Instancia TurnoBot (`i-008fce10e17156007`), vía `ec2 describe-instances`:

| Dato | Valor (medido) |
|---|---|
| Tipo de instancia | `t3.micro` |
| Estado | `running` |
| Zona de disponibilidad | `us-east-2c` |
| Plataforma | Linux/UNIX |
| Lanzamiento | 2026-10-21T23:41:37Z |
| vCPU | 2 |
| Memoria | 1.024 MiB (1 GiB) |
| Arquitectura | x86_64 |

Volúmenes EBS asociados (`ec2 describe-volumes`):

| Dato | Valor (medido) |
|---|---|
| Capacidad | 60 GiB |
| Tipo | `gp3` |
| IOPS aprovisionadas | 3.000 |
| Throughput aprovisionado | 125 MB/s |
| Estado | `in-use` |
| Zona | `us-east-2c` |
| Cifrado | `false` (observado; no se modifica) |

**Nota:** `t3.micro` es una instancia burstable con línea base de CPU baja; los créditos de CPU influyen en la duración real de una construcción de índice. **Inferencia.**

## B. PostgreSQL

**Pendiente.** No se ejecutaron consultas SQL.

Motivo: la variable `TURNOBOT_METRICS_PG_URL` **no está configurada** en el entorno. Por regla de la tarea no se usó `TURNOBOT_PG_URL`, `DATABASE_URL` ni credenciales de administrador o de la aplicación, y no se leyeron archivos `.env`.

Las consultas preparadas (versión, configuración, tamaño de base, de `appointments`, índices y tablas relacionadas) están listas en A-11.4, sección 3 (A–B), dentro de transacciones `READ ONLY` con `statement_timeout = 30s` y `lock_timeout = 5s`.

## C. Actividad

**Pendiente.** No se ejecutaron las consultas de reservas, estados, distribución por comercio ni actividad 30/90/365 días por falta de la conexión de métricas autorizada (A-11.4, sección 3, C–E).

## D. Métricas no disponibles

| Dato faltante | Motivo | Permiso estrictamente necesario | Alternativa menos costosa |
|---|---|---|---|
| Versión/config PostgreSQL | Sin `TURNOBOT_METRICS_PG_URL` | `CONNECT` + `USAGE` en `public` | `SHOW server_version` (A-11.4 A) |
| Tamaño de base y `appointments` | Ídem | `SELECT` por columna o funciones de tamaño | `pg_database_size`, `pg_total_relation_size` |
| Reservas totales / por estado | Ídem | `SELECT (status)` | `GROUP BY status` |
| Distribución por comercio | Ídem | `SELECT (business_id)` | Agregado sin identificadores |
| Actividad 30/90/365 días | Ídem | `SELECT (created_at)` | Estimación `reltuples` si el conteo es costoso |
| CPU/RAM del SO en detalle | Sin acceso de shell autorizado (SSM/SSH fuera de alcance) | Sesión autorizada del operador | Los datos de EC2 ya cubren vCPU/RAM |

## E. Evaluación

- **Diferencias frente al laboratorio local (100.000 reservas):** el laboratorio corrió con 4 vCPU y ~6,9 GiB; la producción es `t3.micro` con 2 vCPU y 1 GiB y 60 GiB gp3. El hardware de producción es **más chico** que el del laboratorio, por lo que los tiempos del laboratorio **no** son un techo optimista seguro. **Inferencia.**
- **Volumen real:** **desconocido** hasta ejecutar las consultas de A-11.4. No se inventa.
- **Volumen recomendable para staging:** al menos `max(100.000, reservas_de_producción)` si la capacidad lo permite; la mezcla de estados y el sesgo por comercio deben reproducirse (A-11.4, sección 9).
- **CPU y memoria sugeridas:** como mínimo comparables a producción (`t3.micro`/2 vCPU/1 GiB) para no subestimar el bloqueo; para pruebas de concurrencia, más margen.
- **Almacenamiento necesario:** disco del staging ≥ 2× el tamaño de la base de producción (margen para índices temporales y `CONCURRENTLY`).
- **Limitaciones:** sin métricas SQL no puede dimensionarse con evidencia; los valores de CPU/RAM/almacenamiento de producción sí están medidos.

## F. Próxima decisión

Dos alternativas (precios de referencia de A-11.3, dic-2026, `us-east-2`, **no** son cotizaciones confirmadas):

| Alternativa | Configuración | Uso |
|---|---|---|
| **Económica** | EC2 `t3.small` (2 vCPU/2 GiB) o equivalente + PostgreSQL 16 local + EBS gp3 20 GB | Pruebas breves, migración normal, preflight |
| **Con margen** | EC2 `t3.medium` (2 vCPU/4 GiB) + PostgreSQL 16 + EBS gp3 40 GB | Pruebas de concurrencia, `CONCURRENTLY`, sondas de bloqueo |

Referencia de precio on-demand: `t3.small` ~US$0,0208/h y `t3.medium` ~US$0,0416/h (más EBS). El costo final depende de horas activas y almacenamiento.

---

## Instrucciones para el operador (habilitar la recopilación SQL)

1. Crear (fuera de esta tarea) un rol dedicado de solo lectura con privilegios por columna según A-11.4, sección 6.1 (`status`, `business_id`, `created_at` en `appointments`; sin columnas personales).
2. Exportar la conexión **sin imprimirla**, por ejemplo:
   `$env:TURNOBOT_METRICS_PG_URL = "postgresql://turnobot_metrics_ro@<host>:5432/<base>"` (contraseña vía `.pgpass` o prompt de libpq, nunca en el repositorio).
3. Reejecutar esta fase: primero la verificación de permisos efectivos (A-11.4, sección 6.1) y, solo si coincide con el mínimo privilegio, las consultas A–E en `READ ONLY`.

---

**Estado: A-11 ABIERTO. Infraestructura medida; métricas PostgreSQL PENDIENTES por falta de `TURNOBOT_METRICS_PG_URL`. Sin DDL, DML, cambios de permisos ni de configuración.**
