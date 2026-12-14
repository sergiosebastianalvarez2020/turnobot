# Identidad de Clientes — A-11.58: Autorización General y Resolución de Pendientes

**Fecha:** 2026-12-14
**Rama:** `feature/customer-identity-schema`
**HEAD:** `ef458a2d374da66f40f31517cdbb248bcc3eea11`
**Estado de A-11:** **ABIERTO — en ejecución condicionada**
**Naturaleza:** documento de registro y evidencia. Producción se inspeccionó **solo en lectura**. No se ejecutó A1/B/A2 productivo, no se generaron contraseñas, no se modificó `pg_hba.conf` de producción, no se aplicó 010 en producción, no se modificó AWS más allá de SSM de inspección. Localmente se validó la cadena completa en PostgreSQL 18.7 descartable.

---

## 1. Decisión del propietario (A-11.58)

El propietario autorizó de forma general y condicionada continuar con los trabajos pendientes de A-11 en el orden:

**A1 → B → A2 → métricas A–G → backup fresco y restauración aislada → preflight productivo → ventana de mantenimiento → migración 010 → verificaciones posteriores.**

Condiciones vinculantes aceptadas en el mismo acto:

- Primero local, después producción; PostgreSQL 18.7 para pruebas de compatibilidad.
- No usar producción como laboratorio.
- No ejecutar A2 antes de B validado; no ejecutar 010 si falla cualquier gate previo.
- No ejecutar 011 ni 012; el runner debe aplicar **solo** 010.
- Política de supresión **N=3** aprobada por el propietario (resuelve el bloqueo de A-11.56).
- Mantener roles y pools independientes; no reutilizar el DSN de la aplicación para métricas.
- No exponer PII; no SQL correctivo improvisado; no eliminar backups; no `git clean`/reset destructivo.
- No commit/push/merge/deploy sin autorización adicional.
- La restauración destructiva sobre producción no queda autorizada de antemano.

---

## 2. Resolución de contradicciones documentales y registro de estados

Se cumple la sección 6 del mandato. Se distinguen las cuatro categorías de estado y **no se altera ninguna evidencia histórica**.

| Elemento | Estado registrado por A-11.58 | Evidencia histórica | Aclaración |
|---|---|---|---|
| A1 (`turnobot_metrics_ro`, NOLOGIN + grants por columna) | **AUTORIZADA (vigente) / EJECUTADA históricamente / VALIDADA en lectura** | A-11.17, A-11.18 | No se reejecutó; el rol existe y sus atributos se verificaron (sección 4). |
| A1 (capa admin: `turnobot_metrics_admin_owner` NOLOGIN + `turnobot_metrics_admin_ro` + esquema `metrics_admin` + vistas N=3) | **AUTORIZADA / PREPARADA / VALIDADA localmente / NO EJECUTADA en producción** | A-11.51, A-11.53, A-11.56, `scripts/provision_metrics_admin_ro.sql` | Esta es la "A1 administrativa" que el mandato introduce. |
| B (`pg_hba.conf` para `turnobot_metrics_ro`) | **AUTORIZADA / EJECUTADA históricamente / eficacia positiva PENDIENTE** | A-11.20, A-11.21 | Reglas presentes y cargadas (sección 4); la prueba positiva requiere LOGIN (A2). |
| B (extensión a `turnobot_metrics_admin_ro` y `turnobot_metrics_business_ro`) | **AUTORIZADA / PREPARADA / NO EJECUTADA** | este documento | Pendiente porque esos roles aún no existen en producción. |
| A2 (LOGIN + contraseña SCRAM + DSN dedicado de métricas) | **AUTORIZADA / PREPARADA / NO EJECUTADA** | A-11.22, A-11.27, A-11.37, A-11.46 | Sin contraseña asignada; pooled DSN no configurado. |
| 010 | **AUTORIZADA CONDICIONALMENTE / PREPARADA / NO EJECUTADA** | A-11.9, A-11.46, `migrations_pg/010_customer_identity.sql` | Gates: SHA, backup, restauración aislada, preflight, ventana. |
| 011 / 012 | **EXCLUIDAS** | — | No se aplican. |
| Backup fresco + restauración aislada | **AUTORIZADOS / PENDIENTES de ejecución** | A-11.8 | — |
| Ventana de mantenimiento | **AUTORIZADA SI RESULTA NECESARIA / sin hora asignada** | A-11.9 §4.1 | Requiere fijar fecha/hora/duración antes de 010. |

**Correcciones documentales registradas:**

1. A2 **no** está "autorizada para ejecutar" por A-11.33/A-11.38/A-11.40; esas referencias eran documentales. La autorización operativa es la de A-11.58 (nueva y expresa). A-11.37 se mantiene como evidencia histórica.
2. "Aceptado" en A-11.17/A-11.18 (D2, D3) no era aceptación formal del propietario. A-11.58 la resuelve en bloque para continuar.
3. B fue **ejecutada** (no "no aplicada"); su eficacia positiva sigue pendiente de A2.

---

## 3. Estado verificado de producción (solo lectura)

Snapshot vía SSM `AWS-RunShellScript`, `2026-12-14T03:16Z`, instancia `i-008fce10e17156007`, región `us-east-2`, identidad `arn:aws:iam::528120377808:user/turnobot-agent-operator`.

| Elemento | Valor observado |
|---|---|
| PostgreSQL | `18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)`, `server_version_num=180007`, `ssl=on` |
| Base / puerto | `turnobot` / 5432 |
| `schema_migrations` | **máx = 9**, 9 registros (001–009). 010 ausente. |
| Checksums 001–009 | Idénticos a los archivos del repo (verificado uno a uno). |
| Índice slot | `unique_confirmed_appointment_slot`, único/válido/listo, con `WHERE (status = 'confirmed'::text)` (definición **anterior** a 010). |
| `appointments` | 23 filas: cancelled 11, confirmed 9, completed 3. |
| Duplicados (predicado 010) | **0**. |
| Tablas de 010 | **0 de 8** presentes. |
| Rol `turnobot_metrics_ro` | `NOLOGIN`, `rolconnlimit=5`, sin membresías; settings read-only/30s/5s/60s/128MB; `SELECT` tabla = falso; `business_id` por columna = verdadero; `external_customer_id` = falso; CONNECT/TEMP heredados = verdadero. |
| Roles admin/comercial | `turnobot_metrics_admin_owner`, `turnobot_metrics_admin_ro`, `turnobot_metrics_business_ro` **no existen**. |
| `pg_hba_file_rules` | 14 reglas; 7 para `turnobot_metrics_ro` (reject socket + allow TLS a `turnobot` + reject otras/sin TLS). `pg_conf_load_time = 2026-12-13 06:29:33Z`. |
| Servicio | `turnobot.service` activo, `NRestarts=0`. |
| Timers | `healthcheck` 5 min; `backup` diario **03:30 UTC**; `backup-verify` semanal. |
| Recursos | RAM 908 MiB (429 usados, 545 disponibles), swap 2047 MiB (71 usados), disco 51 GiB libres, 2 vCPU, load 0.00. |
| `migrations_pg/` en host | Solo **001–009**. **010 no está desplegado.** |
| Venv | `/home/ubuntu/turnobot/.venv312` presente. |

**Consecuencia operativa:** el directorio de producción no contiene 010; la ejecución controlada exige un directorio controlado 001–010 (sección 6) generado con `scripts/prepare_pg_migration_window.py`, o el despliegue explícito del archivo aprobado.

---

## 4. Validación local en PostgreSQL 18.7 (evidencia ejecutada)

Contenedor descartable `turnobot-a1158-pg18` (`postgres:18`, `PostgreSQL 18.7`), puerto efímero `127.0.0.1:55440`. Base descartable; sin datos de producción.

| Prueba | Resultado |
|---|---|
| `prepare_pg_migration_window.py` | Ventana 001–010 creada; SHA-256 de 010 = `4df164a7…9fd5b556` (aprobado); 011/012 excluidas. |
| Dry-run sobre base vacía | 10 pendientes (001–010). |
| Migración completa 001–010 (base vacía) | Éxito; versión 10; 8 tablas presentes; índice nuevo con `WHERE status IN ('confirmed','pending_verification')`, `indisunique/valid/ready = t`. |
| Checksums 001–009 en local | Idénticos a los de producción. |
| Base "tipo producción" a versión 9 → ventana 001–010 | Dry-run: **solo 010 pendiente**. Aplicación: solo 010; versión resultante 10. |
| Duplicado bajo predicado 010 (1 confirmed + 1 pending_verification, misma clave) | 010 falla con `could not create unique index … is duplicated`; exit 1; **rollback**: versión queda 9, índice antiguo intacto, tablas/columnas de 010 ausentes. |
| `provision_metrics_business_ro.sql` | OK; grants por columna correctos; PII denegada. |
| `provision_metrics_admin_ro.sql` | OK en transacción (COMMIT); owner NOLOGIN, admin_ro LOGIN; esquema `metrics_admin` + 5 vistas; verificación fail-closed superada. |
| Vistas N=3 (0 y 3 filas) | Sin datos: `total_appointments=NULL`, `total_suppressed=t`. Con 3 filas: `total_appointments=3`, `total_suppressed=f`; `businesses_with_appointments=NULL` (1 comercio < 3, suprimido). `v_status_counts` y `v_monthly_counts` permanecen `SUPPRESSED` (no reconstruibles). |
| `SET ROLE admin_ro` | Lee vistas OK; `SELECT` de tabla base y de columna sensibles → **permission denied**. |
| `SET ROLE business_ro` | Lee columnas permitidas OK; `customer_name` → **permission denied**. |

Conclusión local: la cadena A1(admin) → B(conceptual) → A2(grants) → 010 está demostrada en PG 18.7, incluido el aborto limpio por duplicados y la supresión N=3. **La validación local no equivale a ejecución productiva.**

---

## 5. Plan productivo restante (preparado, no ejecutado)

Orden y gates. Cada paso con su evidencia requerida; ninguno se marca EJECUTADO hasta verificarlo.

| Paso | Acción | Gate / criterio |
|---|---|---|
| P-A1a | Ejecutar `scripts/provision_metrics_admin_ro.sql` en `turnobot` (crea owner NOLOGIN, admin_ro LOGIN sin contraseña, esquema, vistas N=3, grants). Fail-closed. | `pg_roles`/`information_schema.views` coherentes; verificación interna COMMIT. |
| P-A1b | Ejecutar `scripts/provision_metrics_business_ro.sql` si se incluye el circuito comercial (A-11.55). | Grants por columna; PII denegada. |
| P-B | Respaldo `pg_hba.conf`, insertar 7 reglas por rol LOGIN nuevo (admin_ro, business_ro) con el patrón aprobado; `pg_reload_conf()`; verificar `pg_hba_file_rules` (0 errores) y `pg_conf_load_time` cambia. | Sin errores de sintaxis; conectividad admin preservada. |
| P-A2 | Generar contraseña SCRAM aleatoria por rol; `ALTER ROLE … PASSWORD` (sin imprimir secreto); escribir `TURNOBOT_METRICS_ADMIN_PG_URL`/`TURNOBOT_METRICS_BUSINESS_PG_URL` en `/etc/turnobot.env` (modo 640); reiniciar servicio; prueba positiva TLS a `turnobot` y negativas (otra base / sin TLS / socket). | DSN no impreso; conectividad correcta; endpoint deja de responder 503 solo si se decide habilitarlo. |
| P-métricas | Validaciones A–G con acceso de solo lectura (rol métricas) contra copia/preflight. | Resultados agregados, sin PII, N=3. |
| P-backup | `backup_postgresql.py` fresco + `.sha256` + `pg_restore -l`; restaurar en base aislada y verificar tablas/filas/índice/versión. | Restauración satisfactoria; backup no se elimina. |
| P-preflight | Identidad, versión, `schema_migrations=9`, índice anterior, 0 duplicados, sin locks/escrituras, recursos, SHA 010, dry-run solo 010. | Todo sin condición de aborto. |
| P-ventana | Fijar fecha/hora/duración; detener escrituras (`turnobot.service` + timers que escriben), evitar el backup de 03:30 UTC. | Ventana aprobada y registrada. |
| P-010 | Aplicar 010 desde directorio controlado 001–010 con `--require-window-manifest`; solo 010. | Versión 10 + 8 tablas + índice nuevo; rollback si falla. |
| P-post | Verificación posterior + reanudar servicio/timers + observación 15–30 min. | `/health` 200; logs limpios. |

---

## 6. Riesgos y decisiones que requieren al propietario

Aunque A-11.58 autoriza la ejecución, estos puntos no se resuelven por deducción y deben confirmarse antes de la fase que los usa (no son autorizaciones por comando, son parámetros del propio mandato):

1. **Ventana de mantenimiento:** fijar **fecha, hora UTC, duración máxima y autoridad de aborto**. El backup diario corre a las 03:30 UTC; la ventana debe evitarlo. Es requisito del runbook (§4.1) y del mandato (§4).
2. **A2 — manejo de secretos/DSN:** confirmar que se genere contraseña aleatoria por rol y se escriba en `/etc/turnobot.env` (nunca impresa ni en el repositorio), y reiniciar `turnobot.service`. Alternativa: dejarlo preparado sin habilitar.
3. **Habilitación del endpoint admin:** hoy responde 503 por DSN ausente. Configurar el DSN lo habilita. ¿Se habilita en esta fase o se mantiene fail-closed hasta después de 010?
4. **Alcance del circuito comercial** (`turnobot_metrics_business_ro`, A-11.55): ¿forma parte de A-11.58 o se ejecuta en otra fase?
5. **010:** confirmar el uso del directorio controlado 001–010 (dado que 010 no está en el host) y que la ventana usa ese directorio con `--require-window-manifest`.

Ninguna de estas preguntas reabre lo ya autorizado; son parámetros operativos sin los cuales la ejecución productiva sería especulativa y contraria a la regla "no usar producción como laboratorio".

---

## 7. Distinción de estados y dictamen

| Elemento | AUTORIZADO | PREPARADO | EJECUTADO (prod) | VERIFICADO |
|---|---|---|---|---|
| A1 histórico (`turnobot_metrics_ro`) | Sí | Sí | Sí (histórico) | Sí (lectura) |
| A1 admin (owner NOLOGIN + vistas) | Sí | Sí | **No** | Local PG18.7 |
| B histórico | Sí | Sí | Sí (histórico) | Parcial (positiva pendiente de A2) |
| B extensión nuevos roles | Sí | Sí | No | No |
| A2 | Sí | Sí | No | No |
| Métricas A–G | Sí | Sí | No | Local |
| Backup + restauración aislada | Sí | Sí | No | No |
| 010 | Condicional | Sí | No | Local PG18.7 (éxito + aborto) |
| 011/012 | Excluidas | — | No | — |

**Dictamen A-11.58 (parcial):** documentación reconciliada y cadena completa validada en PostgreSQL 18.7. Producción **no** fue mutada (solo lectura). A-11 sigue **ABIERTO**; la ejecución productiva queda lista para iniciar en cuanto se fijen los parámetros de la sección 6.

---

*No se hicieron commit, push, merge ni deploy. No se imprimieron secretos. No se eliminó ningún backup.*

---

## 8. A-11.59 — Resultados de ejecución (2026-12-14)

**Decisión:** A-11.59 reitera la autorización general y ordena ejecutar producción. Se ejecutó lo posible sin violar los límites de §7 y se aisló un bloqueo material.

### 8.1 Verificado (EJECUTADO / VERIFICADO)

| Elemento | Resultado | Evidencia |
|---|---|---|
| Backup automático 03:30 UTC | Éxito | `turnobot-backup.service` Result=success, `ExecMainExitTimestamp=2026-12-14 03:30:55Z`; `backups_pg/turnobot-pg-20261214-033055.dump` (181016 B) + `.sha256`; S3 handoff `154b6f09…` despachado. |
| Integridad del dump | SHA-256 coincide con `.sha256` | `79bbb83d…f391d9ca` |
| Restauración aislada | Éxito; scratch eliminada | DB `turnobot_restore_a1159`: appointments=23 (cancelled 11, completed 3, confirmed 9), `schema_migrations` 9|9, índice antiguo intacto, 42 tablas públicas; `dropdb` OK. |
| Próximo backup | `2026-12-15 03:30 UTC` (≥23 h) | `systemctl list-timers`; sin colisión de ventana. |
| Estado actual prod | `schema_migrations` 9|9; 23 filas; índice `WHERE status='confirmed'` | Consultas psql. |

### 8.2 Bloqueo material (no resuelto por deducción)

La producción ejecuta **código anterior** (HEAD `9aa667a`), no la rama local `ef458a2`. En el host **no existen ni están soportados**:

- `database/metrics_ro.py` (circuito global) — **ausente**; `TURNOBOT_METRICS_PG_URL` no figura en `pg_pool.py`.
- Pools/env `TURNOBOT_METRICS_ADMIN_PG_URL` y `TURNOBOT_METRICS_BUSINESS_PG_URL` — **0 referencias** en `pg_pool.py`.
- `database/migration_window.py`, `scripts/prepare_pg_migration_window.py`, `scripts/provision_metrics_*.sql`, `database/metrics_admin.py` — **ausentes**.
- `migrations_pg/010_customer_identity.sql` — **ausente**.
- Runner `scripts/migrate_pg.py` (sha `78ca54c8…`) **sin** `--require-window-manifest`.

Consecuencia: **A1 (habilitación de circuitos), A2 (pools/DSN usables), métricas A–G vía app y 010 con runner de ventana no pueden ejecutarse correctamente en producción** sin desplegar el código nuevo. La A-11.59 §7 prohíbe explícitamente `deploy` sin autorización adicional. Por tanto el orden obligatorio se detiene en el paso 1 hasta resolver el despliegue.

### 8.3 Opciones concretas

| Opción | Alcance | Efecto |
|---|---|---|
| **A** | Autorizar el despliegue de la rama `feature/customer-identity-schema` (o del conjunto A-11) a `/home/ubuntu/turnobot` | Permite ejecutar A1→B→A2→métricas→preflight→010→post completo. |
| **B** | Autorizar ejecución de solo el tooling de migración desde copia aislada `/tmp` (sin tocar la app) | Permite aplicar **solo 010** con ventana controlada; el circuito de métricas seguiría sin desplegar. Rompe el orden A1→A2 previo. |
| **C** | Mantener producción intacta | Nada más se ejecuta hasta un despliegue controlado. |

Recomendación: **Opción A** (despliegue controlado de la rama, con backup ya verificado y ventana libre de backup hasta 03:30 UTC del 15/12).

*Ninguna de las opciones modifica lo ya verificado; la decisión es de despliegue, explícitamente reservada por §7.*
