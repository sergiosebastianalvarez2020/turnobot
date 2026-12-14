# Identidad de Clientes — A-11.20: Revisión Final de Reglas HBA y Plan de Rollback

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Estado de A-11:** ABIERTO (A1 ejecutada y auditada; B y A2 pendientes)

**Documentos de referencia:**
- `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A1.md` — Autorización A1 (ejecutada)
- `docs/audits/IDENTIDAD_CLIENTES_A117_RESULTADO_A1.md` — Resultado A1
- `docs/audits/IDENTIDAD_CLIENTES_A118_AUDITORIA_A1.md` — Auditoría A1 (APROBADA)
- `docs/audits/IDENTIDAD_CLIENTES_A119_PREFLIGHT_B.md` — Preflight fase B (APTO PARA AUTORIZACIÓN)

**Naturaleza:** revisión final e independiente de solo lectura. No se modificó `pg_hba.conf`, no se ejecutó `pg_reload_conf()`, no se reinició PostgreSQL, no se habilitó LOGIN, no se establecieron contraseñas, no se ejecutó A2, no se aplicaron migraciones, no se modificaron privilegios SQL, no se hizo commit ni push.

---

## 1. Las siete reglas propuestas (literales, en orden exacto de inserción)

El bloque debe insertarse **después de `local all postgres peer` y antes de `local all all peer`**.

```
# A-11.20 - turnobot_metrics_ro: solo turnobot, loopback y TLS.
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

## 2. Análisis individual de cada regla

### Regla 1 — Rechazo de socket Unix

| Campo | Valor |
|---|---|
| Contenido | `local       all         turnobot_metrics_ro                   reject` |
| Tipo de conexión | `local` (socket Unix) |
| Base de datos afectada | `all` (todas las bases) |
| Usuario afectado | `turnobot_metrics_ro` |
| Dirección IP o socket | Socket Unix (sin dirección de red) |
| Método de autenticación | `reject` |
| Resultado esperado | Cualquier intento de conexión por socket Unix desde el rol `turnobot_metrics_ro` es rechazado antes de la autenticación |
| Justificación de seguridad | Impide que el rol evite las reglas TCP mediante socket Unix. El rol no tiene usuario OS homónimo, por lo que `peer` no aplicaría; `reject` es la única opción segura para socket. |

### Regla 2 — Permitir TLS a turnobot desde loopback IPv4

| Campo | Valor |
|---|---|
| Contenido | `hostssl     turnobot    turnobot_metrics_ro  127.0.0.1/32     scram-sha-256` |
| Tipo de conexión | `hostssl` (TCP con TLS obligatorio) |
| Base de datos afectada | `turnobot` (únicamente) |
| Usuario afectado | `turnobot_metrics_ro` (únicamente) |
| Dirección IP o socket | `127.0.0.1/32` (loopback IPv4) |
| Método de autenticación | `scram-sha-256` |
| Resultado esperado | Conexión TLS a `turnobot` desde `127.0.0.1` con el rol `turnobot_metrics_ro` es aceptada tras autenticación SCRAM |
| Justificación de seguridad | Única regla de allow: restringe estrictamente a la base correcta, el usuario correcto, el origen correcto y TLS obligatorio. |

### Regla 3 — Permitir TLS a turnobot desde loopback IPv6

| Campo | Valor |
|---|---|
| Contenido | `hostssl     turnobot    turnobot_metrics_ro  ::1/128          scram-sha-256` |
| Tipo de conexión | `hostssl` (TCP con TLS obligatorio) |
| Base de datos afectada | `turnobot` (únicamente) |
| Usuario afectado | `turnobot_metrics_ro` (únicamente) |
| Dirección IP o socket | `::1/128` (loopback IPv6) |
| Método de autenticación | `scram-sha-256` |
| Resultado esperado | Conexión TLS a `turnobot` desde `::1` con el rol `turnobot_metrics_ro` es aceptada tras autenticación SCRAM |
| Justificación de seguridad | Cubre el caso en que el cliente resuelve `localhost` a IPv6. Misma restricción que la regla 2 pero para IPv6. |

### Regla 4 — Rechazar TLS a cualquier otra base desde IPv4

| Campo | Valor |
|---|---|
| Contenido | `hostssl     all         turnobot_metrics_ro  127.0.0.1/32     reject` |
| Tipo de conexión | `hostssl` (TCP con TLS) |
| Base de datos afectada | `all` (todas las bases excepto las ya coincidentes con reglas anteriores) |
| Usuario afectado | `turnobot_metrics_ro` |
| Dirección IP o socket | `127.0.0.1/32` (loopback IPv4) |
| Método de autenticación | `reject` |
| Resultado esperado | Cualquier conexión TLS desde IPv4 a una base distinta de `turnobot` con el rol `turnobot_metrics_ro` es rechazada |
| Justificación de seguridad | Evita que el rol conecte a `turnobot_migration_test` o `turnobot_test_validation` mediante TLS. Debe ir después de la regla 2 (allow de `turnobot`) para no rechazar la base correcta. |

### Regla 5 — Rechazar TLS a cualquier otra base desde IPv6

| Campo | Valor |
|---|---|
| Contenido | `hostssl     all         turnobot_metrics_ro  ::1/128          reject` |
| Tipo de conexión | `hostssl` (TCP con TLS) |
| Base de datos afectada | `all` (todas las bases excepto las ya coincidentes con reglas anteriores) |
| Usuario afectado | `turnobot_metrics_ro` |
| Dirección IP o socket | `::1/128` (loopback IPv6) |
| Método de autenticación | `reject` |
| Resultado esperado | Cualquier conexión TLS desde IPv6 a una base distinta de `turnobot` con el rol `turnobot_metrics_ro` es rechazada |
| Justificación de seguridad | Equivalente a la regla 4 pero para IPv6. Completa el aislamiento por base en IPv6. |

### Regla 6 — Rechazar conexiones sin TLS desde IPv4

| Campo | Valor |
|---|---|
| Contenido | `hostnossl   all         turnobot_metrics_ro  127.0.0.1/32     reject` |
| Tipo de conexión | `hostnossl` (TCP sin TLS) |
| Base de datos afectada | `all` (todas las bases) |
| Usuario afectado | `turnobot_metrics_ro` |
| Dirección IP o socket | `127.0.0.1/32` (loopback IPv4) |
| Método de autenticación | `reject` |
| Resultado esperado | Cualquier conexión sin TLS desde IPv4 con el rol `turnobot_metrics_ro` es rechazada |
| Justificación de seguridad | Impide fallback sin TLS. Un cliente con `sslmode=disable` o `sslmode=prefer` que intente conectar sin TLS es rechazado antes de llegar a las reglas generales `host`. |

### Regla 7 — Rechazar conexiones sin TLS desde IPv6

| Campo | Valor |
|---|---|
| Contenido | `hostnossl   all         turnobot_metrics_ro  ::1/128          reject` |
| Tipo de conexión | `hostnossl` (TCP sin TLS) |
| Base de datos afectada | `all` (todas las bases) |
| Usuario afectado | `turnobot_metrics_ro` |
| Dirección IP o socket | `::1/128` (loopback IPv6) |
| Método de autenticación | `reject` |
| Resultado esperado | Cualquier conexión sin TLS desde IPv6 con el rol `turnobot_metrics_ro` es rechazada |
| Justificación de seguridad | Equivalente a la regla 6 pero para IPv6. Completa la prohibición de conexiones sin TLS. |

---

## 3. Matriz de verificación de requisitos de seguridad

| Requisito | Regla(s) que lo cumplen | Estado |
|---|---|---|
| Acceso permitido exclusivamente a `turnobot` | Reglas 2, 3 (allow de `turnobot`) | OK |
| Exclusivamente para `turnobot_metrics_ro` | Todas las 7 reglas (user_name específico) | OK |
| IPv4 loopback | Reglas 1, 2, 4, 6 (`127.0.0.1/32`) | OK |
| IPv6 loopback | Reglas 1, 3, 5, 7 (`::1/128`) | OK |
| TLS obligatorio | Reglas 2, 3 (`hostssl` allow); Reglas 6, 7 (`hostnossl ... reject`) | OK |
| SCRAM-SHA-256 | Reglas 2, 3 (`scram-sha-256`) | OK |
| Rechazo de conexiones por socket Unix | Regla 1 (`local ... reject`) | OK |
| Rechazo de otras bases de datos | Reglas 4, 5 (`hostssl all ... reject`) | OK |
| Rechazo de conexiones sin TLS | Reglas 6, 7 (`hostnossl ... reject`) | OK |
| Ausencia de interferencia con conexiones administrativas | Las reglas son específicas por usuario; no modifican reglas de `postgres` ni `turnobot_app` | OK |

---

## 4. Revisión del orden de inserción

### 4.1 Reglas actuales de pg_hba.conf (orden observado en preflight A-11.19)

| Línea | Tipo | Base | Usuario | Dirección | Método |
|---|---|---|---|---|---|
| 118 | local | all | postgres | — | peer |
| 123 | local | all | all | — | peer |
| 125 | host | all | all | 127.0.0.1/32 | scram-sha-256 |
| 127 | host | all | all | ::1/128 | scram-sha-256 |
| 130 | local | replication | all | — | peer |
| 131 | host | replication | all | 127.0.0.1/32 | scram-sha-256 |
| 132 | host | replication | all | ::1/128 | scram-sha-256 |

### 4.2 Punto de inserción

El bloque de las 7 reglas debe insertarse **después de la línea 118 (`local all postgres peer`) y antes de la línea 123 (`local all all peer`)** para las reglas `local`, y efectivamente antes de las líneas 125 y 127 para las reglas TCP.

### 4.3 Verificación de que ninguna regla general anterior capture las conexiones

- La regla 118 (`local all postgres peer`) solo aplica al usuario `postgres`; `turnobot_metrics_ro` no coincide.
- No hay ninguna regla entre la línea 118 y la línea 123 que coincida con `turnobot_metrics_ro`.
- El bloque se inserta inmediatamente después de la línea 118, por lo que las reglas específicas del rol se evalúan antes de `local all all peer` (línea 123) y antes de `host all all` (líneas 125, 127).

### 4.4 Interacción con reglas posteriores

- Las reglas de replicación (líneas 130-132) aplican a `database = replication`; `turnobot_metrics_ro` no usa replicación (`NOREPLICATION`), por lo que no hay interferencia.
- Las reglas generales `host all all` (líneas 125, 127) quedarán después del bloque; cualquier conexión del rol que no coincida con las 7 reglas específicas caerá en estas generales, pero las reglas de reject (4, 5, 6, 7) ya habrían rechazado conexiones a otras bases o sin TLS antes de llegar a ellas.

---

## 5. Procedimiento de respaldo y rollback (diseño, no ejecutar)

### 5.1 Respaldo (A)

Ejecutar antes de cualquier modificación:

```bash
HBA="$(sudo -u postgres psql -Atqc 'SHOW hba_file;')"
BACKUP="/root/pg_hba.conf.a1120.$(date -u +%Y%m%dT%H%M%SZ).bak"

sudo cp -a "$HBA" "$BACKUP"
sudo sha256sum "$HBA" "$BACKUP"
sudo stat -c '%a %U:%G %n' "$HBA" "$BACKUP"
printf 'Respaldo HBA: %s\n' "$BACKUP"
```

- **Copia íntegra:** `cp -a` preserva permisos, propietario y timestamps.
- **Ubicación segura:** fuera del repositorio, en `/root/` (no en Git).
- **Registro:** ruta, fecha, SHA-256 del archivo original y del respaldo.

### 5.2 Validación (B)

Después de editar y antes de recargar:

```sql
SELECT line_number, type, database, user_name, address, netmask,
       auth_method, options, error
FROM pg_hba_file_rules
ORDER BY line_number;

SELECT count(*) AS errores_hba
FROM pg_hba_file_rules
WHERE error IS NOT NULL;
```

- **Cero errores:** `error IS NOT NULL` debe devolver 0 filas.
- **Orden correcto:** las 7 reglas del bloque aparecen en el orden definido, antes de `local all all peer` y de `host all all`.
- **Sin duplicados:** no hay líneas duplicadas para `turnobot_metrics_ro`.

### 5.3 Ejecución futura (C)

Solo después de autorización B explícita:

1. Insertar el bloque en la ubicación correcta (después de `local all postgres peer`, antes de `local all all peer`).
2. Validar con `pg_hba_file_rules` (cero errores, orden correcto).
3. Recargar sin reinicio:

```sql
SELECT pg_conf_load_time() AS antes;
SELECT pg_reload_conf();
SELECT pg_conf_load_time() AS despues;
```

O alternativamente:

```bash
sudo systemctl reload postgresql
```

4. Verificar posterior: repetir la consulta de `pg_hba_file_rules` y confirmar que el archivo activo no tiene errores.

### 5.4 Rollback (D)

Solo si la validación o las pruebas fallan:

```bash
HBA="$(sudo -u postgres psql -Atqc 'SHOW hba_file;')"
BACKUP="/root/pg_hba.conf.a1120.<TIMESTAMP>.bak"

sudo cp -a "$BACKUP" "$HBA"
sudo sha256sum "$HBA" "$BACKUP"
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -c "SELECT pg_reload_conf();"
```

Validar después del rollback:

```sql
SELECT count(*) AS errores_hba
FROM pg_hba_file_rules
WHERE error IS NOT NULL;

SELECT line_number, type, database, user_name, address, netmask,
       auth_method, options, error
FROM pg_hba_file_rules
ORDER BY line_number;
```

- **Esperado:** cero errores y las reglas generales restauradas (`local all all peer`, `host all all` activas).
- **Comprobación de conectividad administrativa:** probar una conexión general autorizada (no la del rol de métricas) para confirmar que el servicio sigue operativo.
- Si la restauración falla, no reiniciar sin autorización específica; escalar con el respaldo y el SHA-256.

---

## 6. Análisis de riesgos

| # | Riesgo | Severidad | Descripción | Mitigación |
|---|---|---|---|---|
| 1 | Bloqueo de acceso administrativo | Media | Un error en el orden o contenido del bloque podría afectar otras reglas | Las reglas son específicas por usuario (`turnobot_metrics_ro`); no tocan reglas de `postgres` ni `turnobot_app`. Respaldar antes de editar. |
| 2 | Reglas que no coincidan con el tráfico esperado | Media | Si el proceso de métricas usa socket Unix o sin TLS, la conexión será rechazada | El diseño prevé socket Unix rechazado y sin TLS rechazado. El proceso debe usar TCP loopback con TLS. |
| 3 | Exposición de otras bases | Alta | Si el orden es incorrecto, el rol podría conectar a `turnobot_migration_test` o `turnobot_test_validation` | El allow de `turnobot` va antes del reject a `all`. El reject a `all` va antes de las reglas generales. Pruebas negativas obligatorias. |
| 4 | Problemas con IPv4 o IPv6 | Baja | Si el cliente solo usa IPv4 o IPv6, la conexión fallaría | Ambas direcciones (`127.0.0.1/32` y `::1/128`) están cubiertas en todas las reglas. |
| 5 | Errores de autenticación | Baja | Si el cliente usa `sslmode=disable` o `prefer`, la conexión será rechazada por `hostnossl ... reject` | Esto es intencional: TLS es obligatorio. El DSN debe usar `sslmode=require` o `verify-full`. |
| 6 | Fallos de restauración | Media | Si `cp -a` o `pg_reload_conf()` fallan durante el rollback | No reiniciar sin autorización. Escalar con el respaldo y el SHA-256. Verificar conectividad administrativa después. |

---

## 7. Evidencias

- Archivo HBA confirmado: `/etc/postgresql/18/main/pg_hba.conf` (vía `SHOW hba_file` en A-11.19)
- SSL: `on` (A-11.19)
- `listen_addresses`: `localhost` (A-11.19)
- Puerto: `5432` (A-11.19)
- `password_encryption`: `scram-sha-256` (A-11.19)
- Reglas actuales: 7 reglas, 0 errores de sintaxis (A-11.19)
- Anclas de inserción: `local all postgres peer` (línea 118), `local all all peer` (línea 123) (A-11.19)
- Rol `turnobot_metrics_ro`: `NOLOGIN`, `CONNECTION LIMIT 5`, sin membresías (A-11.17, A-11.18)
- Bases con `PUBLIC CONNECT/TEMP`: `turnobot_migration_test`, `turnobot_test_validation` (A-11.19)

---

## 8. Dictamen final

**APROBADO**

La revisión final de A-11.20 demuestra que:

- Las 7 reglas propuestas son técnicamente correctas y cumplen con todos los requisitos de seguridad: solo base `turnobot`, solo usuario `turnobot_metrics_ro`, solo loopback IPv4/IPv6, TLS obligatorio, SCRAM-SHA-256, socket Unix rechazado, rechazo de otras bases, rechazo de conexiones sin TLS.
- El orden de inserción es correcto: después de `local all postgres peer` y antes de `local all all peer`, garantizando que las reglas específicas se evalúen antes de las reglas generales.
- No hay interferencia con conexiones administrativas existentes (`postgres`, `turnobot_app`) ni con las reglas de replicación.
- Existe un procedimiento de respaldo y rollback verificable: copia íntegra con `cp -a`, validación con `pg_hba_file_rules`, recarga sin reinicio, y restauración exacta del archivo original en caso de fallo.

**Condiciones para ejecutar B:**

1. El propietario debe otorgar autorización B explícita.
2. El bloque debe insertarse en la ubicación correcta y validarse con `pg_hba_file_rules` (cero errores).
3. La recarga debe ser controlada (`pg_reload_conf()` o `systemctl reload postgresql`), sin reinicio.
4. Deben ejecutarse pruebas positiva (turnobot con TLS) y negativa (otra base, sin TLS, socket Unix) antes de considerar B completada.
5. Cualquier fallo debe restaurar el respaldo y recargar.

**A-11 permanece ABIERTO.** B no se ha ejecutado; A2 no se ha ejecutado. Esperar autorización expresa del propietario para continuar con B.

---

## 9. Cierre

- Informe entregado: `docs/audits/IDENTIDAD_CLIENTES_A1120_REVISION_HBA.md`
- Archivos creados: 1 (nuevo, no rastreado en Git)
- Estado de Git: archivo nuevo no rastreado; ningún archivo rastreado modificado
- Commit/push: no realizados
- Modificaciones de producción: ninguna (esta fase es exclusivamente de revisión y diseño de solo lectura)
- Continuación con B ni A2: **no autorizada**. Esperar autorización expresa del propietario.

**Esta tarea fue exclusivamente de revisión y planificación. No se autorizó ninguna modificación de producción durante esta fase.**
