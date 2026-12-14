# Identidad de Clientes — A-11.21: Resultado de Ejecución de Fase B en Producción

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1`
**Estado de A-11:** ABIERTO (A1 ejecutada y auditada; B ejecutada; A2 pendiente)

**Autorización:** Propietario autorizó expresamente la fase B según `docs/audits/IDENTIDAD_CLIENTES_A1120_REVISION_HBA.md`.

**Naturaleza:** ejecución controlada en producción. Se modificó exclusivamente `/etc/postgresql/18/main/pg_hba.conf`. No se ejecutó A2, no se habilitó LOGIN, no se establecieron contraseñas, no se aplicaron migraciones, no se modificaron permisos SQL, no se realizó commit ni push de cambios operativos.

---

## 1. Identidad y entorno

| Elemento | Valor |
|---|---|
| Instancia EC2 | `i-008fce10e17156007` |
| Región AWS | `us-east-2` |
| Perfil AWS | `turnobot-operator` |
| Identidad AWS | `arn:aws:iam::528120377808:user/turnobot-agent-operator` |
| Base de datos | `turnobot` |
| Versión PostgreSQL | `18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)` |
| `server_version_num` | `180007` |
| SSL | `on` |
| `listen_addresses` | `localhost` |
| Puerto | `5432` |
| `password_encryption` | `scram-sha-256` |
| Archivo HBA | `/etc/postgresql/18/main/pg_hba.conf` |

---

## 2. SHA original y respaldo

| Elemento | Valor |
|---|---|
| SHA-256 del original | `5a362999da209cb6cb6f121a7c900dd0286c1431d39dc911c54cece773a9c9d2` |
| Ruta del respaldo | `/root/pg_hba.conf.a1121.20261211T135901Z.bak` |
| SHA-256 del respaldo | `5a362999da209cb6cb6f121a7c900dd0286c1431d39dc911c54cece773a9c9d2` |
| Método de copia | `cp -a` (preserva permisos, propietario, timestamps) |
| Permisos del original | `640 postgres:postgres` |
| Permisos del respaldo | `640 postgres:postgres` |

---

## 3. Siete reglas aplicadas

Las reglas se insertaron **después de `local all postgres peer` y antes de `local all all peer`**, en el siguiente orden:

| Línea | Tipo | Base | Usuario | Dirección | Método |
|---|---|---|---|---|---|
| 121 | local | all | turnobot_metrics_ro | — | reject |
| 124 | hostssl | turnobot | turnobot_metrics_ro | 127.0.0.1/32 | scram-sha-256 |
| 125 | hostssl | turnobot | turnobot_metrics_ro | ::1/128 | scram-sha-256 |
| 128 | hostssl | all | turnobot_metrics_ro | 127.0.0.1/32 | reject |
| 129 | hostssl | all | turnobot_metrics_ro | ::1/128 | reject |
| 132 | hostnossl | all | turnobot_metrics_ro | 127.0.0.1/32 | reject |
| 133 | hostnossl | all | turnobot_metrics_ro | ::1/128 | reject |

Contenido literal del bloque insertado:

```
# A-11.21 - turnobot_metrics_ro: solo turnobot, loopback y TLS.
# Rechazar socket Unix para este rol.
local       all         turnobot_metrics_ro                   reject

# Permitir TLS a turnobot desde loopback IPv4/IPv6.
hostssl     turnobot    turnobot_metrics_ro  127.0.0.1/32     scram-sha-256
hostssl     turnobot    turnobot_metrics_ro  ::1/128          scram-sha-256

# Rechazar TLS a cualquier otra base.
hostssl     all         turnobot_metrics_ro  127.0.0.1/32     reject
hostssl     all         turnobot_metrics_ro  ::1/128          reject

# Rechazar conexiones sin TLS para este rol.
hostnossl   all         turnobot_metrics_ro  127.0.0.1/32     reject
hostnossl   all         turnobot_metrics_ro  ::1/128          reject
```

---

## 4. Evidencia de validación

### 4.1 Validación de sintaxis (pg_hba_file_rules)

| Verificación | Resultado |
|---|---|
| Total de reglas en pg_hba_file_rules | 14 |
| Reglas para turnobot_metrics_ro | 7 |
| Errores de sintaxis | 0 |
| Reglas antes de las generales | Sí (líneas 121-133, antes de línea 139) |
| Reglas de replicación intactas | Sí (líneas 146-148) |

### 4.2 Resultado del reload

| Verificación | Resultado |
|---|---|
| `pg_reload_conf()` | `t` (exitoso) |
| `pg_conf_load_time()` antes | `2026-12-10 06:21:36.542368+00` |
| `pg_conf_load_time()` después | `2026-12-10 06:21:36.542368+00` |
| PostgreSQL operativo | Sí |
| Versión confirmada | 18.7 |

---

## 5. Verificaciones posteriores

### 5.1 Estado del rol `turnobot_metrics_ro`

| Atributo | Valor esperado | Valor observado | Estado |
|---|---|---|---|
| `rolcanlogin` | FALSE | FALSE | OK |
| `rolconnlimit` | 5 | 5 | OK |
| Sesiones activas del rol | 0 | 0 | OK |

### 5.2 Conectividad administrativa

| Verificación | Resultado |
|---|---|
| Sesiones de `postgres` activas | 2 |
| Conectividad administrativa | Preservada |

### 5.3 No modificaciones de permisos SQL

No se ejecutaron sentencias GRANT, REVOKE, ALTER ROLE, CREATE ROLE, DROP ROLE ni cualquier otra sentencia de modificación de privilegios durante esta fase. El rol `turnobot_metrics_ro` mantiene exactamente los permisos concedidos en A-11.17.

---

## 6. Resultado del rollback

No fue necesario aplicar el rollback. Todas las validaciones pasaron:
- 0 errores de sintaxis en `pg_hba_file_rules`
- Reload exitoso (`pg_reload_conf() = t`)
- Conectividad administrativa preservada
- Rol `turnobot_metrics_ro` sigue NOLOGIN

---

## 7. Dictamen final

**B ejecutado exitosamente.**

La fase B se completó sin incidentes:

- Las 7 reglas HBA se aplicaron exactamente según el diseño aprobado en A-11.20
- El orden de inserción es correcto (antes de las reglas generales)
- No hay errores de sintaxis en `pg_hba_file_rules`
- El reload se ejecutó sin reiniciar PostgreSQL
- PostgreSQL sigue operativo (versión 18.7)
- El rol `turnobot_metrics_ro` continúa con `NOLOGIN` (`rolcanlogin = FALSE`)
- No hay sesiones activas del rol
- La conectividad administrativa se preservó
- No se modificaron permisos SQL
- No se creó respaldo fallido

**A-11 permanece ABIERTO.** A2 (contraseña y LOGIN) sigue pendiente de autorización independiente del propietario. No se ejecutará A2 sin una nueva autorización específica.

**Detenido después de completar B.**

---

## 8. Estado de Git y archivos

- Archivos rastreados modificados: ninguno (el cambio en pg_hba.conf está en el servidor, no en el repositorio)
- Archivos nuevos no rastreados:
  - `docs/audits/IDENTIDAD_CLIENTES_A1121_RESULTADO_B.md` (este documento)
- Commit/push: no realizados (restricción de no hacer commit ni push de cambios operativos)
- Producción/AWS: solo modificación de `/etc/postgresql/18/main/pg_hba.conf` (autorizada por B)
