# Identidad de Clientes — A-11.3: Preparación de Staging Representativo

**Fecha:** 2026-12-10
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Naturaleza:** preparación de entorno y procedimiento. **No** se ejecutó la migración 010 en
staging ni en producción. **No** se creó infraestructura. A-11 permanece **ABIERTO**; I0/I1/I2
**sin aprobación definitiva**.

**Etiquetas:** **Verificado** (comprobado en el repositorio) · **Observado** (medido en el
laboratorio local) · **Inferencia** (deducción no medida) · **No comprobado** (pendiente).

---

## 1. Resultado de la búsqueda de un staging existente

**Clasificación: INEXISTENTE.**

Búsqueda realizada (solo en el repositorio, sin conexiones):

- Variable `TURNOBOT_STAGING_PG_URL`: **no aparece** en el repositorio ni en el entorno del proceso.
  **Verificado.**
- `docs/operations/SERVERS.md`: documenta únicamente **AWS EC2 de producción** (instancia
  `i-008fce10e17156007`, directorio `/home/ubuntu/turnobot`) y un servidor OCI anterior.
  **No** describe un staging PostgreSQL dedicado. **Verificado.**
- `DEPLOYMENT.md`: menciona la configuración de producción en `/etc/turnobot.env`; no define staging.
  **Verificado.**
- Menciones de "staging" en el repositorio: corresponden a staging de **multimedia/backups** y a
  planes futuros ("E2.5 Preproducción AWS: Pendiente"), **no** a una base PostgreSQL de staging
  operativa. **Verificado.**
- Existe `.env` y `.env.bak` en el repositorio: **no se leyeron** (pueden contener secretos). Su mera
  presencia no constituye un staging.

**Nota importante:** no se asume que una instancia o base sea staging por su nombre. Tampoco se
usó `DATABASE_URL` ni `TURNOBOT_PG_URL` como posible staging: apuntan a producción.

## 2. Evidencia de aislamiento

No aplica: **no hay entorno de staging** que aislar. No se realizó ninguna comprobación de
aislamiento porque no existe candidato.

## 3. Clasificación APTO / NO APTO / INEXISTENTE

**INEXISTENTE.** Sin staging dedicado no puede evaluarse aislamiento, credenciales propias, recursos
ni capacidad de generar/eliminar datos sintéticos.

## 4. Diferencias entre el laboratorio local y un staging representativo

| Dimensión | Laboratorio local (A-11.2) | Staging representativo (a crear) |
|---|---|---|
| Datos | Sintéticos, 1 comercio, distribución uniforme | Sintéticos, multi-comercio con distribución sesgada |
| Volumen | Hasta 100.000 turnos | Comparable a producción (por determinar) |
| Hardware | Docker local, 4 vCPU, ~6,9 GiB, disco local | EC2 equivalente a producción |
| Almacenamiento | Efímero en contenedor | EBS gp3 |
| Concurrencia | Sondas sintéticas (lector/escritor) | Tráfico de prueba controlado |
| Realismo estadístico | Bajo | Medio (aún sintético, no datos reales) |
| Reproducibilidad | Alta (descartable) | Media (requiere aprovisionar/derrumbar) |

El laboratorio **no** equivale a staging: carece de volumen y distribución realistas y de hardware
comparable. **Inferencia.**

## 5. Requisitos para el entorno definitivo

Para clasificar un entorno como staging válido debe demostrarse:

1. **Separación de producción:** cuenta/red/instancia distinta; sin rutas a la base productiva.
2. **Base PostgreSQL independiente:** cluster propio, no una base del servidor de producción.
3. **Credenciales propias:** DSN distinta de `DATABASE_URL` productiva; variable
   `TURNOBOT_STAGING_PG_URL` explícita.
4. **Ausencia de conexiones hacia producción:** verificar `pg_stat_activity`/config, sin conectarse a producción.
5. **Posibilidad de generar y eliminar datos sintéticos:** base descartable o `DROP DATABASE`.
6. **Pruebas sin afectar reservas reales:** datos artificiales, notificaciones deshabilitadas.
7. **Recursos suficientes** para reproducir una carga representativa.

Requisitos técnicos recomendados:

- **PostgreSQL 16** (misma major que producción; idealmente misma minor).
- Instancia tipo `t3.medium` (2 vCPU / 4 GiB) como mínimo, `t3.large` (2 vCPU / 8 GiB) preferible para
  construir índices y correr cargas concurrentes sin swap. **Recomendación.**
- EBS gp3 ≥ 20 GB.
- Acceso restringido por Security Group (solo IP administrativa, puerto 5432) o vía SSM, sin exposición pública.
- `postgresql.conf` con parámetros razonables para la prueba (registrar `shared_buffers`,
  `work_mem`, `maintenance_work_mem`, `max_connections`).

## 6. Diseño de datos sintéticos

Generador propuesto (a implementar solo cuando exista staging autorizado), **sin datos reales**:

- **Multi-comercio:** por ejemplo 50–200 comercios con distribución **sesgada** (Zipf/Pareto):
  pocos comercios concentran muchas reservas y muchos tienen pocas.
- **Estados:** mayoría `confirmed`; una fracción `pending_verification`; algo de `cancelled`/`completed`
  para realismo (fuera del índice parcial).
- **Fechas/horarios:** spread en varios meses, con picos en horarios laborales y fines de semana.
- **Recursos:** algunos turnos con `resource_id` asignado y otros `NULL` (ambos casos del
  `COALESCE(resource_id,-1)`).
- **Teléfonos/emails:** valores sintéticos con longitud y variabilidad similares al esquema.
- **Clientes:** identidades sintéticas enlazadas opcionalmente (`appointments.customer_id`).
- **Integridad:** respetar FKs (`businesses`, `resources`, `services`) y el nuevo índice (sin
  duplicados por defecto).

**Volumen:** no se conoce el volumen real de producción a partir del repositorio (**No comprobado**).
Primera prueba: mínimo **100.000 reservas** (comparable al laboratorio) y luego escalar según la
capacidad medida del entorno; el techo debe fijarse con el volumen de producción provisto por el
operador, no inventado. **No se afirma representatividad sin evidencia.**

## 7. Procedimiento de validación (para ejecutar con autorización)

Reproducible; todo en la base de staging descartable, nunca en producción.

- **A. Preflight de duplicados.** Agrupación exacta por `business_id, appointment_date,
  appointment_time, COALESCE(resource_id,-1)` con `status IN ('confirmed','pending_verification')`;
  precedido de `EXPLAIN` (sin ANALYZE) para estimar costo. Debe devolver 0 grupos.
- **B. Medición de la migración 010 normal.** Ejecutar el runner real (`run_migrations`) y medir la
  duración total.
- **C. Medición de `DROP INDEX` y `CREATE UNIQUE INDEX`.** Medir por separado (transacción revertida)
  o mediante `pg_stat_progress_create_index` durante la ejecución real.
- **D. Observación de SELECT y escrituras concurrentes.** Sondas de lectura/escritura y muestreo de
  `pg_locks`/`pg_stat_activity`; registrar bloqueos y tiempos.
- **E. `lock_timeout` (5 s).** Con una transacción bloqueante sobre `appointments`, comprobar que el
  `DROP INDEX` falla tras ~5 s y revierte.
- **F. `statement_timeout` (30 s).** Verificar el valor efectivo en la sesión del runner; registrar si
  las construcciones quedan por debajo. No forzar cargas destructivas.
- **G. Registro de la migración.** Verificar `schema_migrations` (versión 10 presente solo si tuvo éxito).
- **H. Rollback y recuperación.** Ante fallo: confirmar que 010 no está registrada, que el índice
  antiguo sigue vigente y que el esquema queda consistente. Para un índice `CONCURRENTLY` inválido:
  inspeccionar `indisvalid`/`indisready`, confirmar `pg_get_indexdef`, eliminar y recrear.
- **I. Comparación con `CREATE UNIQUE INDEX CONCURRENTLY`.** Solo si resulta necesaria; fuera del
  bloque transaccional; verificar flags y definición.
- **J. Verificación final de integridad.** `pg_get_indexdef` del índice, `indisvalid/indisready/
  indisunique`, versión de migración, constraints y conteo de filas.

**Cuando se evalúe I0:** suspender escrituras **desde el preflight hasta la validación final** (evita
la carrera preflight→índice).

**Cuando se evalúe I2:** las operaciones `CONCURRENTLY` van **fuera** del bloque transaccional y
requieren **coordinación explícita con el migrador** mediante advisory lock con un identificador,
modo y duración definidos (ver la auditoría A-11 principal, §4.4).

## 8. Estimación de recursos y costos

Precios de lista consultados en diciembre de 2026 para Linux on-demand en `us-east-2`; pueden variar
y excluyen almacenamiento, red y descuentos:

| Recurso | Precio de referencia | Uso corto |
|---|---|---|
| EC2 `t3.medium` (2 vCPU/4 GiB) | ~US$0,0416/h (~US$30,37/mes 24/7) | ~US$1–3 por una prueba de pocas horas |
| EC2 `t3.large` (2 vCPU/8 GiB) | ~US$0,0832/h (~US$61/mes 24/7) | ~US$2–5 por una prueba de pocas horas |
| EBS gp3 20 GB | ~US$0,08/GB-mes (verificar) | ~US$1,6/mes |

Si la instancia se detiene fuera de la ventana de prueba, el costo se reduce a horas activas + EBS.
**No se creó ningún recurso facturable.** Cifras orientativas, no cotización oficial.

## 9. Riesgos pendientes

| Riesgo | Estado |
|---|---|
| No existe staging representativo | **Abierto**, bloquea la validación |
| Volumen real de producción desconocido | **No comprobado**, lo debe aportar el operador |
| `statement_timeout` de 30 s no demostrado con carga real | **No comprobado** |
| Duplicados bajo el nuevo predicado en datos reales | **Por verificar** (preflight) |
| Bloqueo de `appointments` (lecturas y escrituras) durante 010 | **Abierto** (A-11) |
| Costo y autorización de crear infraestructura | **Decisión pendiente** |
| Coordinación advisory lock para I2 | **Decisión pendiente** |

## 10. Próxima acción necesaria y autorización requerida

**Próxima acción:** el operador debe (a) autorizar la creación de un staging independiente y (b)
aportar el volumen/dimensiones representativas. Luego se ejecutará únicamente una **evaluación de
aislamiento en solo lectura** antes de cualquier prueba con datos.

**Autorización requerida:** expresa, para crear/operar el entorno de staging. Hasta entonces,
**no se crea infraestructura ni se ejecuta la migración 010 en ningún entorno existente**.

---

**Estado: A-11 ABIERTO. Staging INEXISTENTE. Sin ejecución de DDL, sin despliegue, sin creación de infraestructura. I0/I1/I2 sin aprobación.**
