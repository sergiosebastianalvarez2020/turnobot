# Identidad de Clientes — A-11.19: Preflight y Diseño de Fase B (pg_hba.conf)

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Estado de A-11:** ABIERTO (A1 ejecutada y auditada; B y A2 pendientes)

**Documentos de referencia:**
- `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A1.md` — Autorización A1 (ejecutada)
- `docs/audits/IDENTIDAD_CLIENTES_A117_RESULTADO_A1.md` — Resultado A1
- `docs/audits/IDENTIDAD_CLIENTES_A118_AUDITORIA_A1.md` — Auditoría A1 (APROBADA)
- `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_B_PG_HBA.md` — Diseño de autorización B

**Naturaleza:** preflight y diseño técnico de solo lectura. No se modificó `pg_hba.conf`, no se ejecutó recarga ni reinicio de PostgreSQL, no se habilitó LOGIN, no se establecieron contraseñas, no se ejecutó A2, no se aplicaron migraciones, no se modificaron permisos SQL, no se hizo commit ni push.

---

## 1. Estado actual

### 1.1 Entorno

| Elemento | Valor |
|---|---|
| Instancia EC2 | `i-008fce10e17156007` |
| Región | `us-east-2` |
| Base de datos | `turnobot` |
| Versión PostgreSQL | `18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)` |
| SSL | `on` |
| `listen_addresses` | `localhost` |
| Puerto | `5432` |
| `password_encryption` | `scram-sha-256` |
| Archivo HBA | `/etc/postgresql/18/main/pg_hba.conf` |
| Perfil AWS | `turnobot-operator` |

### 1.2 Rol `turnobot_metrics_ro`

El rol existe con `NOLOGIN` (`rolcanlogin = FALSE`), `CONNECTION LIMIT 5`, sin membresías, y grants por columna sobre `appointments` y `schema_migrations` (ver A-11.17 y A-11.18).

---

## 2. Evidencias obtenidas (preflight de solo lectura)

### 2.1 Reglas actuales de pg_hba.conf

El archivo tiene 7 reglas, 0 errores de sintaxis, en el siguiente orden:

| Línea | Tipo | Base | Usuario | Dirección | Máscara | Método |
|---|---|---|---|---|---|---|
| 118 | local | all | postgres | — | — | peer |
| 123 | local | all | all | — | — | peer |
| 125 | host | all | all | 127.0.0.1 | 255.255.255.255 | scram-sha-256 |
| 127 | host | all | all | ::1 | ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff | scram-sha-256 |
| 130 | local | replication | all | — | — | peer |
| 131 | host | replication | all | 127.0.0.1 | 255.255.255.255 | scram-sha-256 |
| 132 | host | replication | all | ::1 | ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff | scram-sha-256 |

**Observaciones críticas:**

- La primera regla que coincide gana en `pg_hba.conf`.
- Las reglas generales `host all all` (líneas 125 y 127) aceptan cualquier usuario y cualquier base desde loopback IPv4/IPv6 con SCRAM-SHA-256.
- No existe ninguna regla específica para `turnobot_metrics_ro`.
- La regla `local all all peer` (línea 123) permite conexión por socket Unix para cualquier usuario con autenticación peer.
- Las reglas de replicación (líneas 130-132) no deben modificarse.

### 2.2 Sesiones activas

| Usuario | Base de datos | Estado | Sesiones |
|---|---|---|---|
| postgres | turnobot | active | 1 |
| postgres | (vacío) | — | 1 |
| turnobot_app | turnobot | idle | 1 |
| (vacío) | (vacío) | — | 7 |

### 2.3 Roles existentes

| Rol | Puede iniciar sesión | Límite de conexiones |
|---|---|---|
| postgres | sí | -1 |
| turnobot_app | sí | -1 |
| turnobot_metrics_ro | **no (NOLOGIN)** | 5 |
| turnobot_test | sí | -1 |

### 2.4 Bases de datos y ACL

| Base de datos | ACL resumida |
|---|---|
| turnobot | `PUBLIC=CTc`, `postgres=CTc`, `turnobot_app=c`, `turnobot_metrics_ro=c` |
| turnobot_migration_test | `PUBLIC=CTc`, `postgres=CTc`, `turnobot_app=c` |
| turnobot_test_validation | `PUBLIC=CTc`, `turnobot_test=CTc` |
| postgres, template0, template1 | Valores por defecto |

**Observación crítica:** `turnobot_metrics_ro` hereda `CONNECT` y `TEMP` de `PUBLIC` en todas las bases. Con las reglas HBA actuales (`host all all` desde loopback), el rol podría conectarse a `turnobot_migration_test` y `turnobot_test_validation` además de `turnobot`.

---

## 3. Reglas actuales relevantes

Las reglas que afectan directamente al diseño de B son:

1. **Línea 118:** `local all postgres peer` — ancla de inserción para reglas `local`.
2. **Línea 123:** `local all all peer` — regla general de socket Unix; el bloque de B debe insertarse antes de esta.
3. **Línea 125:** `host all all 127.0.0.1/32 scram-sha-256` — regla general TCP IPv4; el bloque de B debe insertarse antes de esta.
4. **Línea 127:** `host all all ::1/128 scram-sha-256` — regla general TCP IPv6; el bloque de B debe insertarse antes de esta.
5. **Líneas 130-132:** reglas de replicación — no deben modificarse.

---

## 4. Reglas propuestas (diseño, no ejecutar)

Insertar el siguiente bloque **después de `local all postgres peer` (línea 118) y antes de `local all all peer` (línea 123)** para las reglas `local`, y antes de las reglas `host all all` (líneas 125, 127) para las reglas TCP:

```
# A-11.19 - turnobot_metrics_ro: solo turnobot, loopback y TLS.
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

### 4.1 Orden de inserción

1. Abrir `/etc/postgresql/18/main/pg_hba.conf` (confirmado por `SHOW hba_file`).
2. Localizar `local all postgres peer` (línea 118 observada; usar la regla como ancla, no el número fijo).
3. Insertar el bloque inmediatamente después de `local all postgres peer`.
4. Confirmar que queda antes de `local all all peer` (línea 123) y antes de `host all all` (líneas 125, 127).
5. Verificar que no haya líneas duplicadas de intentos previos.
6. Guardar preservando propietario y permisos.

---

## 5. Justificación de seguridad

| Propiedad | Cómo se cumple |
|---|---|
| Solo base `turnobot` | `hostssl turnobot ... scram-sha-256` permite solo `turnobot`; `hostssl all ... reject` rechaza otras bases |
| Solo loopback IPv4/IPv6 | Direcciones `127.0.0.1/32` y `::1/128`; prohibido `0.0.0.0/0` y `::/0` |
| TLS obligatorio | `hostssl` para allow; `hostnossl ... reject` para impedir fallback sin TLS |
| SCRAM-SHA-256 | `auth_method = scram-sha-256` en las reglas de allow |
| Socket Unix rechazado | `local all turnobot_metrics_ro reject` impide conexión por socket |
| No cae en reglas generales | El bloque se inserta antes de `host all all` y `local all all`; la primera regla que coincide gana |
| No debilita otros roles | Las reglas son específicas por usuario (`turnobot_metrics_ro`); no modifican reglas de otros usuarios |
| No toca replicación | Las reglas de replicación (líneas 130-132) se dejan intactas |

### 5.1 Por qué el orden es crítico

1. El allow de `turnobot` debe ir **antes** del reject a `all`; si no, el reject también rechazaría la base correcta.
2. El reject a `all` debe ir **antes** de las reglas generales `host all all`; si no, una conexión a otra base caería en la regla general y sería aceptada.
3. `hostnossl ... reject` impide que un cliente con `sslmode=disable` o `sslmode=prefer` evite TLS cayendo en la regla general `host`.
4. `local ... reject` impide que una conexión por socket evite las reglas TCP.

---

## 6. Riesgos

| # | Riesgo | Severidad | Mitigación |
|---|---|---|---|
| 1 | El bloque se inserta después de una regla general que coincida | Alta | Verificar orden con `pg_hba_file_rules` antes de recargar; usar anclas, no números de línea |
| 2 | `listen_addresses = localhost` limita exposición externa, pero no elimina riesgo interno | Media | El bloque HBA restringe por base y usuario; firewall/security group como defensa adicional |
| 3 | `PUBLIC CONNECT` permite conexión a otras bases si el orden HBA es incorrecto | Media/Alta | Pruebas negativas obligatorias: otra base, sin TLS, socket Unix |
| 4 | Error de sintaxis en `pg_hba.conf` puede bloquear conexiones | Media | Respaldar archivo, validar con `pg_hba_file_rules` (cero errores), recarga controlada con reversión |
| 5 | Línea duplicada o regla previa inesperada para el rol | Media | Verificar que no exista una regla previa específica para `turnobot_metrics_ro` sin origen conocido |
| 6 | Recarga fallida deja el servicio inaccesible | Alta | No usar `restart`; restaurar respaldo y recargar de nuevo; escalar si persiste |

---

## 7. Alternativas más seguras evaluadas

| Alternativa | Descripción | ¿Por qué no se elige? |
|---|---|---|
| `sslmode=verify-full` en el DSN | Verifica identidad del servidor con certificado | Preferido si el certificado lo permite; `sslmode=require` es el mínimo aceptable. El riesgo residual de `require` (cifrado sin verificación de identidad del servidor) debe aceptarse por escrito si no se usa `verify-full`. |
| Socket Unix con `peer` | Conexión por socket Unix con autenticación peer | No recomendado: no existe un usuario OS homónimo para `turnobot_metrics_ro`; agregaría una vía de conexión adicional sin ventaja sobre TCP loopback con TLS. |
| `host` sin TLS (hostnossl omitido) | Permitir conexiones sin cifrado desde loopback | No recomendado: tráfico local sin cifrado; requiere decisión explícita del propietario y aceptación de riesgo por escrito. |
| Regla al final del archivo | Insertar el bloque al final de `pg_hba.conf` | No viable: la primera regla que coincide gana; las reglas generales `host all all` eclipsarían una regla posterior. |

---

## 8. Requisitos pendientes antes de ejecutar B

1. **A1 ejecutada y verificada:** rol `turnobot_metrics_ro` existe con `NOLOGIN` (confirmado en A-11.17 y A-11.18).
2. **Autorización B otorgada por el propietario:** este documento es solo el diseño; se requiere autorización explícita para editar `pg_hba.conf` y recargar PostgreSQL.
3. **`ssl = on` vigente:** confirmado en el preflight; si cambia a `off`, detenerse y solicitar decisión explícita.
4. **`listen_addresses = localhost` vigente:** confirmado; si es `*` o IP externa, B no corrige la exposición externa.
5. **`password_encryption = scram-sha-256` vigente:** confirmado.
6. **Respaldo de `pg_hba.conf` preparado:** `cp -a` preservando permisos, propietario y timestamps; registrar SHA-256.
7. **Plan de reversión documentado:** restaurar respaldo, recargar, validar `pg_hba_file_rules`.
8. **Pruebas de conexión definidas:** positiva (turnobot con TLS), negativa (otra base, sin TLS, socket Unix).

---

## 9. Dictamen final

**APTO PARA AUTORIZACIÓN**

El preflight de fase B demuestra que:

- La ubicación real de `pg_hba.conf` es `/etc/postgresql/18/main/pg_hba.conf` (confirmado por `SHOW hba_file`).
- Las reglas actuales son 7, con 0 errores de sintaxis.
- Existen las anclas necesarias (`local all postgres peer` en línea 118, `local all all peer` en línea 123).
- `ssl = on`, `listen_addresses = localhost`, `password_encryption = scram-sha-256` están vigentes.
- El diseño de reglas propuesto cumple con todos los requisitos de seguridad: solo base `turnobot`, solo loopback, TLS obligatorio, SCRAM-SHA-256, socket Unix rechazado, no cae en reglas generales.
- No se debilitan las reglas existentes ni se toca la configuración de replicación.

**Condiciones para ejecutar B:**

1. El propietario debe otorgar autorización B explícita.
2. El bloque debe insertarse antes de las reglas generales y validarse con `pg_hba_file_rules` (cero errores).
3. La recarga debe ser controlada (`pg_reload_conf()` o `systemctl reload postgresql`), sin reinicio.
4. Deben ejecutarse pruebas positiva y negativa antes de considerar B completada.
5. Cualquier fallo debe restaurar el respaldo y recargar.

**A-11 permanece ABIERTO.** B no se ha ejecutado; A2 no se ha ejecutado. Esperar autorización expresa del propietario para continuar con B.

---

## 10. Cierre

- Informe entregado: `docs/audits/IDENTIDAD_CLIENTES_A119_PREFLIGHT_B.md`
- Archivos creados: 1 (nuevo, no rastreado en Git)
- Estado de Git: archivo nuevo no rastreado; ningún archivo rastreado modificado
- Commit/push: no realizados
- Modificaciones de producción: ninguna (esta fase es exclusivamente de diseño y preflight de solo lectura)
- Continuación con B ni A2: **no autorizada**. Esperar autorización expresa del propietario.

**Esta tarea fue exclusivamente de preflight y diseño. No se autorizó ninguna modificación de producción durante esta fase.**
