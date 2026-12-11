# Identidad de Clientes — A-11: Índice Final de Evidencias

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Estado de A-11:** **ABIERTO**
**Dictamen asociado:** `docs/audits/IDENTIDAD_CLIENTES_A11_DICTAMEN_FINAL.md`

**Naturaleza:** consolidación documental y trazabilidad de evidencia. Este documento **no** autoriza
crear el rol de métricas, modificar `pg_hba.conf`, ejecutar 010/011/012, detener servicios, tomar
backups productivos, modificar AWS ni desplegar. No reemplaza la autorización del propietario.

**Regla de precedencia usada en este índice:**

1. Evidencia de producción medida directamente y documentada después: A-11.13, A-11.17 y A-11.18.
2. Evidencia de laboratorio con PostgreSQL 18.7: A-11.17 y A-11.18.
3. Evidencia de laboratorio con PostgreSQL 16.15: A-11.6 y A-11.7, válida solo para semántica de
   locks/timeouts, no para afirmar la versión de producción.
4. Diseño, runbooks y procedimientos: A-11.9, A-11.10, A-11.12, A-11.15 y A-11.19.
5. Documentos anteriores que contradicen evidencia medida: se conservan como histórico y se marcan
   como superados en la sección 7.

---

## 1. Propósito

Este índice responde cuatro preguntas:

- qué se verificó realmente y con qué evidencia;
- qué sigue pendiente antes de una ventana de migración;
- qué documentos deben corregirse o dejar de usarse por contradicciones;
- qué artefactos locales permiten reproducir la validación sin tocar producción.

El dictamen final se emite en documento separado. Este índice no declara A-11 cerrado.

---

## 2. Resumen de estado

| Área | Estado | Evidencia principal |
|---|---|---|
| Producción PostgreSQL | **Verificada** | PostgreSQL `18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)`, base `turnobot`, versiones 1–9 |
| Migración 010 | **No aplicada** | `schema_migrations` máximo 9; 8 tablas de identidad ausentes |
| Compatibilidad PostgreSQL 18 | **Validada en laboratorio** | A-11.17: migración normal y rollback sobre PostgreSQL 18.7 |
| Runner estándar | **No apto sin control de directorio** | A-11.10 y A-11.19: aplica todas las pendientes; 010+011+012 si el repo está completo |
| Runner con directorio 001–010 | **Validado en laboratorio** | Dry-run mostró solo 010 pendiente; versión final 9 |
| Duplicados bajo clave de 010 | **0 en snapshot** | A-11.18: backup 2026-12-10, 23 turnos |
| Restauración de backup | **Verificada en snapshot** | A-11.18: checksum, `pg_restore` exit 0, 42 tablas |
| Rol `turnobot_metrics_ro` | **No existe** | A-11.13 |
| Métricas en vivo con rol dedicado | **Pendientes** | `TURNOBOT_METRICS_PG_URL` ausente; rol no creado |
| Autorizaciones A/B | **Listas, no otorgadas** | A-11.15 |
| Backup fresco previo a ventana | **Pendiente** | El snapshot tiene ≈1 día; no es el backup de ventana |
| Ventana, umbrales y autoridad de aborto | **Pendientes** | A-11.19 propone umbrales; falta aprobación |
| 011/012 | **Fuera de alcance** | No evaluadas ni autorizadas |
| A-11 | **ABIERTO** | Dictamen `APTO CON CONDICIONES` |

---

## 3. Evidencia primaria

### 3.1 Producción

| Dato | Valor | Fuente |
|---|---|---|
| Instancia | `i-008fce10e17156007`, `t3.micro`, `us-east-2c`, Ubuntu 26.04 | A-11.1 / A-11.13 |
| PostgreSQL | `18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)`, `server_version_num=180007` | A-11.13 |
| Base | `turnobot` | A-11.13 |
| `listen_addresses` / puerto / SSL | `localhost` / `5432` / `on` | A-11.13 |
| `password_encryption` | `scram-sha-256` | A-11.13 |
| HBA real | `/etc/postgresql/18/main/pg_hba.conf` | A-11.13 |
| Migraciones aplicadas | 1–9; 10 no aplicada | A-11.13 |
| `appointments` | 16 columnas; sin `customer_id` ni `hold_expires_at` | A-11.13 |
| Índice de slot | `unique_confirmed_appointment_slot`, predicado `status = 'confirmed'` | A-11.13 |
| Roles | `postgres`, `turnobot_app`, `turnobot_test`; `turnobot_metrics_ro` ausente | A-11.13 |
| `PUBLIC` en `turnobot` | `CONNECT` y `TEMPORARY` | A-11.13 |
| RLS / políticas / triggers | Sin RLS, sin políticas, sin triggers en `public` | A-11.13 |
| Funciones `SECURITY DEFINER` | 0 en `public` | A-11.13 |
| `max_connections` | 100; 11 sesiones totales; 2 de `turnobot_app` | A-11.13 |
| Pool por defecto del repo | `max_size=10`, superior a `CONNECTION LIMIT 5` | A-11.13 / A-11.15 |

### 3.2 Snapshot de producción

| Dato | Valor | Fuente |
|---|---|---|
| Backup | `turnobot-pg-20261210-033055.dump` | A-11.18 |
| Fecha del backup | 2026-12-10 03:30:55 UTC | A-11.18 |
| SHA256 | `3fe2fa9ecb6eaf586dd9afa8d1a75b39f9e9ed08a5afbf2b318d4d6371be2ffa` | A-11.18 |
| Restauración | `pg_restore` exit 0, 0 errores, 0 advertencias | A-11.18 |
| Tablas | 42 | A-11.18 |
| Turnos | 23 | A-11.18 |
| Tamaño DB / `appointments` | 11 MB / 152 kB | A-11.18 |
| Versión de migraciones | 9 | A-11.18 |
| Duplicados clave 010 | 0 grupos, 0 filas extra | A-11.18 |
| Índices de `appointments` | 9, todos `valid` y `ready` | A-11.18 |

**Limitación:** es un snapshot de ≈1 día. No reemplaza métricas en vivo ni la revalidación de la
ventana.

### 3.3 Infraestructura

| Dato | Valor | Fuente |
|---|---|---|
| EC2 | `t3.micro`, 2 vCPU, 1024 MiB nominales | A-11.1 / A-11.13 |
| RAM disponible medida | ~498 MiB; swap usado ~136 MiB de 2 GiB | A-11.19 (referencia A-11.6) |
| Disco | 60 GiB gp3, 3.000 IOPS, 125 MB/s, libre ~51 GiB | A-11.1 / A-11.19 |
| Cifrado EBS | **No** (`false`) | A-11.1 |
| CPU / créditos | CPU ociosa; créditos ~288 | A-11.1 |
| Backups S3 | Diarios; bucket `turnobot-backups-528120377808-us-east-2-an` | A-11.18 |

### 3.4 Runner y migración

| Dato | Valor | Fuente |
|---|---|---|
| Descubrimiento | `*.sql`, no recursivo; versión por prefijo; contigüidad `1..N` | A-11.10 |
| Checksum | SHA-256 del texto UTF-8 normalizado (`read_text().encode()`) | A-11.10 |
| Directorio por defecto | `migrations_pg` con 001–012 | A-11.10 |
| Aplicación | Todas las pendientes; no hay `--target-version` | A-11.10 / A-11.19 |
| Transacción | Una transacción por migración; `BEGIN/COMMIT/ROLLBACK` del archivo se descartan | A-11.19 |
| Timeouts del runner | `lock_timeout=5s`, `statement_timeout=30s` | `database/pg_pool.py:71-77` |
| Advisory lock | `_PG_SCHEMA_BOOTSTRAP_LOCK`, espera máxima 60 s por defecto | A-11.10 / A-11.19 |
| Control seguro | `--migrations-dir` con 001–010; el plan debe mostrar solo 10 | A-11.19 |
| 010 | 8 tablas, 2 columnas en `appointments`, 2 índices, reemplazo del único de slot | A-11.19 |
| 011/012 | Fuera de alcance; el repo completo las incluiría | A-11.19 |

### 3.5 Evidencia local reproducible

| Elemento | Valor |
|---|---|
| Directorio completo 001–010 | `C:\Users\Seba\AppData\Local\Temp\opencode\a11-final\migrations_010` |
| Contenido | 10 archivos, versiones 1–10 |
| Comparación con repo | Los 10 archivos coinciden mediante checksum normalizado del runner |
| Directorios `a11_runner_*` | Solo conservan 007–010; **no** son un conjunto 001–010 completo |
| DB de laboratorio | `turnobot_a11_exclusive_check_20261211023813` en `turnobot-a11-final-lab` |
| Estado DB de laboratorio | `max(version)=9`, 9 filas en `schema_migrations`, `public.customers` ausente |
| DB de restauración | `turnobot_restore_a118` en `turnobot-a118-restore-pg18-lab` |
| Estado DB restauración | `max(version)=9`, 9 filas, 23 turnos, 0 duplicados |

---

## 4. Inventario documental

| ID | Documento | Tipo | Conclusión principal | Uso en el cierre |
|---|---|---|---|---|
| A-11.1 | `A11_INFRAESTRUCTURA_READONLY.md` | Infraestructura | CPU/EBS favorables; PostgreSQL no verificable en esa fase | Histórico; superado para DB por A-11.13 |
| A-11.2 | `A11_INSPECCION_PRODUCCION_READONLY.md` | Inspección | SSM online; sin DB en esa fase | Contexto de infraestructura |
| A-11.3 | `A11_OPERATOR_READONLY.md` | Identidad AWS | `turnobot-operator` con `AdministratorAccess` | Riesgo de mínimo privilegio |
| A-11.4 | `A11_METRICAS_PRODUCCION.md` | Preparación | Procedimiento de métricas; asume staging 16 | Superado: usar PG 18.7 |
| A-11.5 | `A11_METRICAS_PRODUCCION_RESULTADOS.md` | Resultados AWS | Métricas PostgreSQL pendientes en esa fase | Histórico; A-11.13 aporta catálogo |
| A-11.6 | `A11_CIERRE_TECNICO.md` | Cierre técnico | Timeouts/locks; Preflight y PG 16 | Válido en locks; **superado en versión** |
| A-11.7 | `A11_VALIDACION_FINAL.md` | Validación | 10.000 turnos sintéticos en PG 16.15 | Laboratorio; no prueba producción |
| A-11.8 | `A11_RUNBOOK_PRODUCCION.md` | Runbook | 010 y riesgos; aborta si versión ≠ 16 | **Superado en versión**; usar A-11.19 |
| A-11.9 | `A119_DISENO_METRICAS_RO.md` | Diseño | Rol de métricas, consultas A–G y grants | Base de A/B |
| A-11.10 | `A110_AUDITORIA_RUNNER.md` | Auditoría | Runner aplica todas las pendientes; requiere cambios | Condición de directorio controlado |
| A-11.11 | `A111_REVISION_PROCEDIMIENTO_ROL_METRICAS.md` | Revisión | Fallas del procedimiento original | Histórico de correcciones |
| A-11.12 | `A112_PROCEDIMIENTO_RO_CORREGIDO.md` | Procedimiento | Revocación, ACL, HBA, RLS y pruebas | Base corregida de A/B |
| A-11.13 | `A113_PREFLIGHT_METRICAS.md` | Preflight real | PG 18.7, versiones 1–9, rol ausente, ACL y HBA | **Evidencia vigente de producción** |
| A-11.14 | `A114_DECISIONES_SEGURIDAD_METRICAS.md` | Decisiones | Define D1–D5 y riesgos | Fuente de decisiones |
| A-11.15 | `A115_DECISIONES_CERRADAS.md` | Cierre de decisiones | D1–D5 cerradas; dictamen `LISTO PARA AUTORIZAR A Y B POR SEPARADO` | **Dictamen A/B; no autorización** |
| A-11.15A | `A115_AUTORIZACION_A_RO_METRICAS.md` | Autorización A | Rol `NOLOGIN`, grants, settings, A1/A2 | Procedimiento listo, no autorizado |
| A-11.15B | `A115_AUTORIZACION_B_PG_HBA.md` | Autorización B | Bloque HBA, recarga, pruebas y reversión | Procedimiento listo, no autorizado |
| A-11.17 | `A117_VALIDACION_POSTGRESQL18.md` | Validación PG18 | Compatibilidad y rollback en PostgreSQL 18.7 | **Evidencia para 010** |
| A-11.18 | `A118_METRICAS_RESTORE.md` | Métricas/restore | Snapshot: 42 tablas, 23 turnos, 0 duplicados | **Evidencia de backup** |
| A-11.19 | `A119_MATRIZ_AUTORIZACIONES.md` | Matriz | Separa A/B/C/D y acciones de solo lectura | Control de autorizaciones |
| A-11.19R | `A119_RUNBOOK_PRODUCCION.md` | Runbook | 010, backup, ventana, umbrales y aborto | **Runbook vigente** |

**Nomenclatura:** los nombres de la columna "Documento" son el sufijo abreviado. El archivo real en
`docs/audits/` se llama `IDENTIDAD_CLIENTES_` + el nombre indicado; por ejemplo,
`IDENTIDAD_CLIENTES_A113_PREFLIGHT_METRICAS.md`.

---

## 5. Matriz de requisitos, evidencia y brechas

| # | Requisito | Evidencia | Estado | Brecha / acción |
|---|---|---|---|---|
| R1 | Identidad y versión de producción | A-11.13: PG 18.7, `turnobot` | **Cumplido** | Revalidar en ventana |
| R2 | Migraciones 1–9 y 010 ausente | A-11.13 / A-11.18 | **Cumplido** | Revalidar antes de 010 |
| R3 | Esquema de `appointments` sin columnas 010 | A-11.13 | **Cumplido** | Reauditar si cambia |
| R4 | Índice actual definido y válido | A-11.13 / A-11.18 | **Cumplido** | Revalidar `pg_get_indexdef` |
| R5 | Duplicados bajo clave 010 | A-11.18: 0 en snapshot | **Cumplido con limitación** | Repetir en vivo en ventana |
| R6 | Backup restaurable | A-11.18: checksum + restore | **Cumplido para snapshot** | Backup fresco antes de ventana |
| R7 | Compatibilidad PG 18.7 | A-11.17 | **Cumplido en laboratorio** | Repetir preflight productivo |
| R8 | Runner aplica solo 010 | A-11.10 / A-11.19 | **No cumplido por defecto** | Directorio 001–010 y dry-run |
| R9 | Checksums de 001–010 | Índice §6 | **Cumplido en copia local** | Verificar en servidor |
| R10 | Rol de métricas | A-11.13: ausente | **Pendiente** | Autorización A1/A2 |
| R11 | HBA específico y TLS | A-11.13 / A-11.15B | **Pendiente** | Autorización B |
| R12 | Pool dedicado | A-11.13 / A-11.15 | **Pendiente** | Implementación operativa |
| R13 | Métricas A–G en vivo | A-11.13 / A-11.18 | **Pendiente** | Crear rol y ejecutar A–G |
| R14 | PII no concedida | A-11.13 / A-11.15A | **Diseñado** | Verificar tras A |
| R15 | `business_id` decidido | A-11.15 D3 | **Pendiente de aceptación** | Aceptar con control o retirar D/G |
| R16 | `PUBLIC CONNECT/TEMP` | A-11.13 / A-11.15 | **Riesgo residual** | Aceptación escrita o C |
| R17 | Ventana y umbrales | A-11.19 | **Propuesto** | Aprobación del propietario |
| R18 | Backup fresco | A-11.18 / A-11.19 | **Pendiente** | Tomar y restaurar antes de ventana |
| R19 | Autorizaciones A/B/010 | A-11.19 | **No otorgadas** | Decisión del propietario |
| R20 | 011/012 | A-11.19 | **Fuera de alcance** | Fases separadas |

---

## 6. Evidencia de la migración 010

### 6.1 Alcance

`migrations_pg/010_customer_identity.sql`:

- crea 8 tablas de identidad;
- agrega `customer_id` y `hold_expires_at` a `appointments`;
- crea `idx_appointments_business_customer_date` e `idx_appointments_pending_hold`;
- reemplaza `unique_confirmed_appointment_slot` por la clave
  `(business_id, appointment_date, appointment_time, COALESCE(resource_id,-1))`
  con `status IN ('confirmed','pending_verification')`;
- agrega columnas a `business_settings`.

### 6.2 Checksums del runner

Checksums calculados con la misma normalización del runner
(`Path.read_text(encoding="utf-8").encode("utf-8")`):

| Versión | Archivo | SHA-256 |
|---|---|---|
| 001 | `001_initial_schema.sql` | `ec50c033fd07fbd528467311734c5d0b1282495609c6320a791123f37de1a75e` |
| 002 | `002_notification_retry_policy.sql` | `57dd8e92ded98957e51cfa85202d3b968007c1cc73a1a769f0f410ec25de6ac7` |
| 003 | `003_business_domains.sql` | `21569cd375a410262965edf662b43098847851ca0feec91fe7b21f2adfd3141f` |
| 004 | `004_business_visual_identity.sql` | `77aff896a6601f264e17061c1b8c72303dbf67f534dbed013961ece7a2b5c4c9` |
| 005 | `005_platform_ai_providers.sql` | `b8ea24bf5a1073b1b874318da7a74cffafcf41a0fb82885ebeb4d34b9839ad86` |
| 006 | `006_ai_encryption_key_version.sql` | `6107cd5815c9b9030cf2e4c757a859219154b3926b41eae402abcfefe7fcb210` |
| 007 | `007_whatsapp_foundation.sql` | `5c991e32740e1a8bc9df0437b8d79b3339280e388c54e432bd365ac064e61a1f` |
| 008 | `008_whatsapp_embedded_signup.sql` | `fd6aa4f4ce47a9dbcc9e9880ebddd4c916ba53cd24b7ba9305fedd91fa61c680` |
| 009 | `009_whatsapp_phase3.sql` | `f4f7d337e6cbdf6a609aa78d81323c828b2796e7f1a151c57bf4b0d0e831dc10` |
| 010 | `010_customer_identity.sql` | `4df164a74da221478092080249ee4d848233eac446dace35cfe6d5939fd5b556` |

Nota: el archivo local de 009 tiene CRLF. El hash del runner es el del texto normalizado a LF; el
hash de bytes crudos no es el valor que usa el runner. No es una deriva de esquema.

No se usa un hash de manifiesto compuesto. El control se hace con la lista de checksums individuales
y la verificación del runner.

### 6.3 Estado de la copia controlada

- `a11-final/migrations_010` contiene los 10 archivos y coincide con el repositorio para las
  versiones 1–10.
- Los directorios `a11_runner_010_check_20261211023705` y
  `a11_runner_exclusive_20261211023813` contienen solo 007–010. No deben usarse solos como conjunto
  001–010.
- La DB de laboratorio quedó en versión 9; `public.customers` no existe.
- La DB restaurada quedó en versión 9; 23 turnos; 0 duplicados.

### 6.4 Lo que no está demostrado

- Que producción tenga hoy los mismos 23 turnos del snapshot.
- Que no aparezcan duplicados nuevos antes de la ventana.
- Que el backup de ventana sea restaurable.
- Que el runner use en producción el directorio controlado correcto.
- Que 010 se ejecute en el tiempo esperado con la carga real.

---

## 7. Contradicciones y datos superados

| # | Contradicción | Documentos afectados | Dato correcto / vigente | Acción |
|---|---|---|---|---|
| 1 | Producción descrita como PostgreSQL 16 | A-11.4, A-11.6, A-11.8, A-11.1 | **PostgreSQL 18.7**, A-11.13 / A-11.17 / A-11.18 | No usar gates de versión 16; usar 18.7 |
| 2 | Preflight exige `SHOW server_version` = 16.x | A-11.6 §6, A-11.8 §3 | Debe ser **18.7 / 18.x** | Corregir antes de reutilizar |
| 3 | Abortar si versión ≠ 16 | A-11.6 §6, A-11.8 §5 | Abortar si no es **18.7 / 18.x** | Corregir antes de reutilizar |
| 4 | Laboratorio PG 16.15 como prueba principal | A-11.6, A-11.7 | Válido para locks/timeout; **no** para versión productiva | Mantener como histórico |
| 5 | Staging recomendado en PostgreSQL 16 | A-11.4 | Usar **PostgreSQL 18.7** | Corregir si se reutiliza |
| 6 | “No se ejecutó SQL administrativo con `turnobot-operator`” | A-11.18 §1 | A-11.13 ejecutó **SQL de catálogo de solo lectura** vía SSM como `postgres` | A-11.13 supersede el método; A-11.18 sigue válido como snapshot |
| 7 | PostgreSQL “no verificable” | A-11.1, A-11.5 | A-11.13 verificó catálogo, versión, roles, ACL y HBA | A-11.13 supersede para DB |
| 8 | Métricas “pendientes” | A-11.5, A-11.8 | Catálogo verificado; **métricas de datos en vivo** siguen pendientes | Mantener la brecha de datos |
| 9 | Servicios/timers “no verificables” | A-11.1, A-11.2 | No hay verificación en vivo posterior en esta evidencia | Sigue pendiente para la ventana |
| 10 | 42 tablas / 23 turnos vs 48 tablas / 10.000 turnos | A-11.18 vs A-11.7 | No es contradicción: snapshot productivo vs laboratorio sintético | Etiquetar el entorno |

**Consecuencia:** los runbooks A-11.6 y A-11.8 no deben ejecutarse literalmente. A-11.19 es el
runbook vigente y ya espera `18.x`. Antes de una ventana, cualquier copia local de los runbooks
antiguos debe corregirse o descartarse.

---

## 8. Evidencia pendiente y bloqueos

| Pendiente | Por qué importa | Evidencia necesaria |
|---|---|---|
| Rol `turnobot_metrics_ro` | Sin rol no hay métricas en vivo ni pruebas A–G | Autorización A1/A2 y verificación de privilegios |
| HBA específico | `PUBLIC CONNECT` y reglas `all/all` permiten otras bases | Autorización B y pruebas positiva/negativas |
| Pool dedicado | El default `max_size=10` supera `CONNECTION LIMIT 5` | Implementación y prueba de carga controlada |
| Métricas A–G | El snapshot no refleja el estado actual | Ejecución con rol de solo lectura |
| Backup fresco | El snapshot de 2026-12-10 no es el backup de ventana | Backup, SHA256, `pg_restore -l`, restore aislado |
| Duplicados en vivo | El snapshot puede haber cambiado | Consulta D antes de la ventana |
| Servicios y timers | No se verificaron en vivo en esta evidencia | `systemctl status`, `list-timers`, logs |
| Ventana y umbrales | Sin aprobación no hay autoridad de aborto | Documento firmado por el propietario |
| 011/012 | No están evaluadas | Plan y autorización separados |

**Bloqueos de decisión:** autorizaciones A/B/C/D y autorización de 010. **No** hay bloqueo para
trabajo documental o de laboratorio aislado.

---

## 9. Reproducibilidad local

### 9.1 Verificación de copia 001–010

```text
Directorio: C:\Users\Seba\AppData\Local\Temp\opencode\a11-final\migrations_010
Archivos: 10
Versiones: 1..10
Resultado: los 10 checksums normalizados coinciden con migrations_pg/
```

### 9.2 Estado de laboratorio

```text
docker exec turnobot-a11-final-lab psql -U labuser \
  -d turnobot_a11_exclusive_check_20261211023813 \
  -Atc "SELECT max(version), count(*), to_regclass('public.customers') IS NULL FROM schema_migrations;"

Resultado: 9|9|t
```

### 9.3 Estado del restore

```text
docker exec turnobot-a118-restore-pg18-lab psql -U postgres \
  -d turnobot_restore_a118 \
  -Atc "SELECT max(version), count(*) FROM schema_migrations;
        SELECT count(*) FROM appointments;
        SELECT count(*) FROM (SELECT business_id, appointment_date, appointment_time,
          COALESCE(resource_id,-1) FROM appointments
          WHERE status IN ('confirmed','pending_verification')
          GROUP BY 1,2,3,4 HAVING count(*) > 1) q;"

Resultado: 9|9 / 23 / 0
```

Estos comandos no tocan producción y no usan credenciales productivas. No copiar el volumen de
producción a un entorno con red sin autorización.

---

## 10. Artefactos y cadena de custodia

| Artefacto | Ubicación / valor | Estado |
|---|---|---|
| Rama | `feature/customer-identity-schema` | Verificada |
| HEAD | `295ee593155c6239b4018cee398ded2cb93d12a6` | Verificado |
| Cambios rastreados | Ninguno | Verificado |
| Documentos A-11 | `docs/audits/` | No rastreados |
| Directorio 001–010 | `a11-final/migrations_010` | Completo y coincidente |
| Directorios `a11_runner_*` | 007–010 solamente | Incompletos para 001–010 |
| Laboratorio PG 16 | `turnobot-a11-final-lab` | Activo, preservado |
| Laboratorio PG 18 | `turnobot-a117-pg18-lab` | Activo, preservado |
| Restore PG 18 | `turnobot-a118-restore-pg18-lab` | Activo, preservado |
| Backup de referencia | `turnobot-pg-20261210-033055.dump` | No modificado |
| Commit / push | No realizados | Verificado |
| Producción / AWS | Sin cambios por esta revisión | Verificado |

**Secretos:** no se leyeron ni imprimieron contraseñas, `.pgpass`, `.env` ni claves. No se deben
incluir en informes, Git ni logs.

---

## 11. Criterios para declarar A-11 cerrado

A-11 no se cierra por tener documentos. Se cierra cuando el propietario haya aceptado condiciones,
se hayan ejecutado las autorizaciones y exista verificación posterior. Como mínimo:

- C1: versión y runbooks corregidos a PostgreSQL 18.7.
- C2: D1–D5 aceptadas o alternativas elegidas.
- C3: A1 → B → A2 ejecutadas y verificadas.
- C4: pool dedicado y DSN seguro implementados.
- C5: métricas A–G en vivo y pruebas negativas en aislado.
- C6: backup fresco, checksum y restore aislado.
- C7: ventana, umbrales y autoridad de aborto aprobados.
- C8: 010 ejecutada con directorio controlado y verificada.
- C9: post-010 verificado; backup conservado.
- C10: 011/012 tratadas como fases separadas.

Si cualquiera falla, A-11 permanece abierto.

---

## 12. Conclusión del índice

La evidencia técnica es suficiente para afirmar que:

- producción está en PostgreSQL 18.7, versión 9, sin 010;
- 010 es compatible con PostgreSQL 18 en laboratorio;
- el snapshot no muestra duplicados y el backup es restaurable;
- el runner requiere un directorio controlado para no aplicar 011/012;
- A/B están documentadas y listas para autorización, pero no otorgadas.

La evidencia **no** es suficiente para ejecutar 010. Faltan métricas en vivo con el rol dedicado,
backup fresco, ventana aprobada y condiciones de seguridad aceptadas. El dictamen se emite en
`docs/audits/IDENTIDAD_CLIENTES_A11_DICTAMEN_FINAL.md`.
