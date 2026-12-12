# Identidad de Clientes — A-11.9: Matriz de Autorizaciones

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Naturaleza:** clasificación de acciones para la migración 010. **A-11 permanece ABIERTO.**
**A-11.9 no ejecutó ninguna acción administrativa ni de migración.**

Leyenda de estado: **Hecho (A-11.9)** · **Permitido (solo lectura)** · **Requiere autorización** ·
**Requiere autorización del propietario** · **Prohibido durante la auditoría**.

---

## 1. Acciones de lectura (permitidas / ya realizadas)

| Acción | Estado | Alcance / condición | Evidencia |
|---|---|---|---|
| Leer repositorio, migraciones, docs y código | Permitido | Sin límite | — |
| `git status`, `git log`, `git diff`, `git rev-parse` | Permitido | Solo lectura | — |
| `aws s3api head-object` sobre backups | Hecho | Metadatos; sin modificar | A-11.8 |
| `aws s3 cp` (GET) de dump + `.sha256` a directorio temporal protegido | Hecho | Copia local; no modifica el backup | A-11.8 |
| `aws sts get-caller-identity` (perfil `turnobot-operator`) | Hecho | Validación de identidad | A-11.8 |
| SSM `AWS-RunShellScript` con comandos de inspección (`systemctl show`, `grep` de nombres de variables) | Hecho | Solo lectura; sin imprimir valores | A-11.8 |
| Restaurar backup en contenedor PostgreSQL aislado (sin red, sin puertos, volumen exclusivo) | Hecho | Entorno local aislado; no producción | A-11.8 |
| Consultas SELECT agregadas sobre la copia restaurada | Hecho | Solo agregados; sin PII | A-11.8 |
| `GET /health` (lectura) | Permitido | Solo lectura | — |
| SQL SELECT de métricas con rol `turnobot_metrics_ro` | Requiere autorización (rol aún no existe) | Transacción `READ ONLY`; solo columnas no PII | Diseño A-11.9 |
| Consultas de pre-ventana (versión, duplicados, índices, locks, actividad) | Requiere autorización | Solo lectura, por DBA/rol autorizado | Runbook A-11.9 |

---

## 2. Acciones administrativas que requieren autorización

Ninguna de estas se ejecutó en A-11.9.

| Acción | Requiere | Riesgo | Notas |
|---|---|---|---|
| Crear rol `turnobot_metrics_ro` | Autorización | Bajo | `NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT` |
| `GRANT SELECT` por columna (`appointments`, `schema_migrations`) | Autorización | Bajo | Sin PII, sin SELECT de tabla |
| `ALTER ROLE ... SET default_transaction_read_only/statement_timeout/lock_timeout` | Autorización | Bajo | Defensa en profundidad |
| Editar `pg_hba.conf` para restringir el rol a `turnobot` | Autorización | Medio | Requiere revisar orden de reglas y TLS |
| Recargar PostgreSQL (`pg_ctl reload` / `systemctl reload postgresql`) | Autorización | Medio | No reinicia, pero afecta auth |
| Generar/rotar contraseña del rol | Autorización | Medio | Canal seguro; no en repo |
| Crear `TURNOBOT_METRICS_PG_URL` / archivo de entorno protegido | Autorización | Medio | `0600`, fuera del repo |
| Pausar/reanudar timers de escritura | Autorización | Medio | Backup, reminders, retry-notifications |
| Detener/iniciar `turnobot.service` | Autorización | Alto (indisponibilidad) | Necesario para ventana tipo A |
| Tomar backup productivo fresco | Autorización | Bajo/Medio | Escritura en disco/S3; no destructivo |
| Instalar/actualizar timers o servicios | Autorización | Medio | Fuera de alcance A-11 |

---

## 3. Acciones de migración que requieren autorización expresa del propietario

| Acción | Requiere | Notas |
|---|---|---|
| Ejecutar `migrations_pg/010_customer_identity.sql` | **Autorización expresa del propietario** | Solo tras cerrar condiciones del runbook |
| Ejecutar `scripts/migrate_pg.py` (real, no `--dry-run`) | **Autorización expresa del propietario** | Runner real; transaccional |
| Suspender escrituras (parar app o mantenimiento) | **Autorización expresa del propietario** | Define ventana e indisponibilidad |
| Aplicar 011 y 012 | **Autorización expresa del propietario** | Fases separadas; no incluir en 010 |
| Restaurar backup sobre producción | **Autorización expresa del propietario** | Destructivo; pérdida de escrituras posteriores |
| Cambiar configuración de PostgreSQL (timeouts globales, `shared_buffers`, etc.) | **Autorización expresa del propietario** | No propuesto en A-11.9 |

**Regla:** el `--dry-run` es lectura y puede ejecutarse con autorización de lectura; la ejecución
real nunca se autoriza por esta documentación.

---

## 4. Acciones prohibidas durante la auditoría (A-11.9)

| Acción | Estado |
|---|---|
| Ejecutar DDL/DML sobre producción | Prohibido |
| Ejecutar la migración 010 o cualquier otra migración | Prohibido |
| Crear el rol `turnobot_metrics_ro` | Prohibido |
| Conceder/revocar privilegios | Prohibido |
| Crear usuarios, contraseñas o secretos | Prohibido |
| Editar `pg_hba.conf`, `postgresql.conf` o archivos de entorno | Prohibido |
| Modificar AWS (IAM, SSM, EC2, S3, parámetros) | Prohibido |
| Crear instancias o recursos pagos | Prohibido |
| Modificar o eliminar backups | Prohibido |
| Detener/modificar laboratorios existentes | Prohibido |
| Detener servicios, cron o timers | Prohibido |
| Reiniciar servicios | Prohibido |
| Desplegar | Prohibido |
| `git commit` / `git push` | Prohibido |
| Usar credenciales de la aplicación | Prohibido |
| Leer/mostrar valores de `.env` | Prohibido |
| Usar `turnobot-operator` para modificaciones | Prohibido |
| Restaurar backup sobre producción | Prohibido |
| Ejecutar `EXPLAIN ANALYZE` en producción | Prohibido (ejecuta la consulta) |

---

## 5. Acciones prohibidas sin protección adicional (incluso con autorización genérica)

Estas acciones, si alguna vez se consideran, requieren una autorización **específica y explícita**
por su carácter destructivo o crítico:

- `DROP DATABASE` / `DROP TABLE` / `TRUNCATE` en producción.
- Eliminar backups o versiones históricas.
- Destruir buckets o recursos AWS.
- Terminar la instancia EC2.
- Modificar políticas IAM, roles o credenciales.
- Modificar reglas críticas de red/seguridad (`pg_hba`, security groups).
- `REVOKE CONNECT ... FROM PUBLIC` (afecta a todos los roles).

---

## 6. Resumen de autorizaciones por fase

| Fase | Autoriza | Estado A-11.9 |
|---|---|---|
| Métricas en vivo (crear rol + DSN) | Propietario / DBA autorizado | **No ejecutado** (diseñado) |
| Backup fresco + verificación | Propietario | **No ejecutado** (procedimiento listo) |
| Ventana y suspensión de escrituras | Propietario | **No ejecutado** (runbook listo) |
| Ejecución de 010 | Propietario (expresa) | **No ejecutado** |
| 011 / 012 | Propietario (expresa, fase aparte) | **No evaluado** |
| Restauración de producción | Propietario (expresa) | **No ejecutado** |

---

## 7. Estado de Git y de producción

| Verificación | Resultado |
|---|---|
| Archivos rastreados modificados | **Ninguno** |
| Archivos nuevos no rastreados | 3 documentos A-11.9 |
| Commit / push | **No realizados** |
| Cambios en producción | **Ninguno** |
| Cambios en AWS | **Ninguno** |
| Backups modificados | **Ninguno** |
| Laboratorios previos | **Intactos** |
| Rol de métricas | **No creado** |
| Migración 010 | **No ejecutada** |

**A-11 ABIERTO. La decisión y la autorización corresponden al propietario.**
