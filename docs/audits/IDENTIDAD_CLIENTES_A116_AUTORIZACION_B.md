# Identidad de Clientes — A-11.16: Autorización B — `pg_hba.conf` y Recarga

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Estado de A-11:** ABIERTO
**Documento de origen:** `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_B_PG_HBA.md`
**Decisiones de origen:** `docs/audits/IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md` (D1)
**Diseño de acceso local:** `docs/audits/IDENTIDAD_CLIENTES_A114_DECISIONES_SEGURIDAD_METRICAS.md` (§4)

**Naturaleza:** paquete de autorización independiente. No se conecta a producción, no edita `pg_hba.conf`, no recarga PostgreSQL, no crea el rol, no otorga permisos, no aplica migraciones, no modifica infraestructura AWS y no hace commit ni push.

**Alcance exacto:** únicamente B (bloque HBA específico, validación, recarga controlada, pruebas de conexión y reversión). No incluye A1 (rol, grants, settings), ni A2 (contraseña y `LOGIN`), ni 010/011/012.

---

## 1. Objetivo

Aplicar un bloque específico en `pg_hba.conf` para que `turnobot_metrics_ro`:

- solo pueda conectarse a la base `turnobot`;
- solo use loopback IPv4 (`127.0.0.1/32`) e IPv6 (`::1/128`);
- use TLS (`hostssl`) y SCRAM-SHA-256;
- no pueda evitar las reglas por socket Unix;
- no pueda caer en las reglas generales `all/all` al intentar otra base o una conexión sin TLS.

---

## 2. Alcance exacto

Incluye:

- Respaldo de `pg_hba.conf` con permisos y metadatos preservados.
- Inserción del bloque HBA antes de las reglas generales.
- Validación de sintaxis y orden con `pg_hba_file_rules`.
- Recarga controlada sin reinicio (`pg_reload_conf()` o `systemctl reload postgresql`).
- Pruebas de conexión positiva y negativa.
- Reversión si la validación falla.

No incluye:

- Crear el rol, contraseña, grants o settings (A).
- Cambiar `PUBLIC`, `CONNECT`, `TEMP`, `USAGE` o configuración global (C).
- Crear el pool, DSN, `.pgpass` o servicio de métricas (operativo separado).
- Aplicar 010/011/012.
- Reiniciar PostgreSQL.
- Modificar AWS, IAM, SSM, EC2, S3, backups o servicios.
- Commit/push.

---

## 3. Reglas exactas

Insertar **después de `local all postgres peer` y antes de `local all all peer`**. Las líneas pueden desplazarse; usar las reglas como anclas, no números fijos.

```
# A-11.16 - turnobot_metrics_ro: solo turnobot, loopback y TLS.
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

## 4. Orden de inserción

1. Abrir el archivo indicado por `SHOW hba_file`.
2. Localizar `local all postgres peer` (en la producción observada, línea 118; usar la regla como ancla, no el número).
3. Insertar el bloque de §3 inmediatamente después.
4. Confirmar que queda antes de `local all all peer` y antes de las reglas `host all all`.
5. Verificar que no haya líneas duplicadas de intentos previos.
6. Guardar preservando propietario y permisos.

Si no se encuentran las anclas, detenerse. No adivinar la ubicación.

---

## 5. Tratamiento de sockets Unix

- `local all turnobot_metrics_ro reject` rechaza cualquier conexión por socket Unix para este rol, impidiendo que evite las reglas TCP.
- Variante solo si el proceso de métricas no puede usar TCP y el propietario lo autoriza explícitamente: reemplazar el rechazo local por `local turnobot turnobot_metrics_ro scram-sha-256` seguido de `local all turnobot_metrics_ro reject`. Esta variante no está recomendada.
- No usar `peer` para este rol, porque no existe un usuario OS homónimo.

---

## 6. IPv4 e IPv6

- IPv4: `127.0.0.1/32` (`255.255.255.255`).
- IPv6: `::1/128` (`ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff` según la representación de `pg_hba_file_rules`).
- Prohibido: `0.0.0.0/0` y `::/0`.

---

## 7. Reglas host/hostssl

- `hostssl turnobot turnobot_metrics_ro 127.0.0.1/32 scram-sha-256` — permite TLS a `turnobot` desde loopback IPv4.
- `hostssl turnobot turnobot_metrics_ro ::1/128 scram-sha-256` — permite TLS a `turnobot` desde loopback IPv6.
- `hostssl all turnobot_metrics_ro 127.0.0.1/32 reject` — rechaza TLS a cualquier otra base desde IPv4.
- `hostssl all turnobot_metrics_ro ::1/128 reject` — rechaza TLS a cualquier otra base desde IPv6.
- `hostnossl all turnobot_metrics_ro 127.0.0.1/32 reject` — rechaza conexiones sin TLS desde IPv4.
- `hostnossl all turnobot_metrics_ro ::1/128 reject` — rechaza conexiones sin TLS desde IPv6.

El allow de `turnobot` debe ir antes del reject a `all`. El reject a `all` debe ir antes de las reglas generales `host all all`. `hostnossl ... reject` impide fallback sin TLS.

---

## 8. Restricción a la base y usuario correspondientes

- Todas las reglas son específicas por usuario: `user_name = turnobot_metrics_ro`.
- Las reglas de allow son específicas por base: `database = turnobot`.
- Las reglas de reject cubren `database = all` para impedir conexión a otras bases.
- No cambian el acceso de otros roles ni modifican las reglas generales de otros usuarios.

---

## 9. Validación previa

Ejecutar como administrador autorizado, antes de editar:

```bash
sudo -u postgres psql -X -v ON_ERROR_STOP=1 <<'SQL'
SHOW hba_file;
SHOW ssl;
SHOW listen_addresses;
SHOW port;
SHOW password_encryption;

SELECT line_number, type, database, user_name, address, netmask,
       auth_method, options, error
FROM pg_hba_file_rules
ORDER BY line_number;
SQL
```

Verificar:

- `hba_file` es el archivo real (no asumir `/etc/postgresql/18/main/pg_hba.conf` si `SHOW` indica otra ruta).
- `ssl = on`. Si está `off`, detenerse: este procedimiento usa `hostssl`.
- `listen_addresses = localhost`. Si es `*` o una IP externa, B no corrige la exposición externa; detenerse y reevaluar firewall/security group.
- `password_encryption = scram-sha-256`.
- Existen las anclas `local all postgres peer` y `local all all peer`.
- Existen las reglas generales `host all all 127.0.0.1/32` y `host all all ::1/128` después de las anclas.
- `pg_hba_file_rules` no tiene errores.
- No hay una regla previa específica para `turnobot_metrics_ro` sin origen conocido.

Si `hba_file` usa `include`/`include_dir`, revisar el orden real en `pg_hba_file_rules` y editar el archivo incluido correcto.

---

## 10. Backup del archivo

```bash
HBA="$(sudo -u postgres psql -Atqc 'SHOW hba_file;')"
BACKUP="/root/pg_hba.conf.a116.$(date -u +%Y%m%dT%H%M%SZ).bak"

sudo cp -a "$HBA" "$BACKUP"
sudo sha256sum "$HBA" "$BACKUP"
sudo stat -c '%a %U:%G %n' "$HBA" "$BACKUP"
printf 'Respaldo HBA: %s\n' "$BACKUP"
```

Registrar la ruta y el SHA-256. `cp -a` preserva permisos, propietario y timestamps. No guardar el respaldo en el repositorio.

---

## 11. Procedimiento de recarga

Solo con B autorizada y validación previa aprobada.

```sql
SELECT pg_conf_load_time() AS antes;
SELECT pg_reload_conf();
SELECT pg_conf_load_time() AS despues;
```

Esperado: `pg_reload_conf()` devuelve `true` y `pg_conf_load_time()` cambia. La recarga no reinicia PostgreSQL y no corta sesiones existentes; las conexiones nuevas usan las reglas nuevas.

Alternativa administrativa, si se autoriza:

```bash
sudo systemctl reload postgresql
```

No usar `restart`. Si la recarga falla:

1. Restaurar el respaldo.
2. Recargar de nuevo.
3. Validar `pg_hba_file_rules`.
4. Si el servicio queda inaccesible, escalar; no reiniciar sin autorización específica.

Después de la recarga, repetir §9 y confirmar que el archivo activo no tiene errores.

---

## 12. Pruebas positivas y negativas

Usar `.pgpass`/`PGPASSFILE` con `0600`; no usar `PGPASSWORD`. La prueba positiva requiere A2 (`LOGIN` y contraseña).

### 12.1 Positiva: `turnobot` con TLS

```bash
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require" \
     -c "SELECT current_user, current_database(),
                (SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()) AS ssl;"
```

Esperado: conexión exitosa; `current_user = turnobot_metrics_ro`; `current_database = turnobot`; `ssl = t`.

### 12.2 Negativa: otra base

```bash
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot_migration_test?sslmode=require" \
     -c "SELECT 1;"
```

Esperado: falla por HBA (`no pg_hba.conf entry` o rechazo equivalente). Si conecta, el reject de otra base no está actuando: abortar y restaurar.

### 12.3 Negativa: sin TLS

```bash
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=disable" \
     -c "SELECT 1;"
```

Esperado: falla por HBA. Si conecta, `hostnossl ... reject` no está actuando: abortar y restaurar.

### 12.4 Negativa: socket Unix

```bash
psql "postgresql://turnobot_metrics_ro@/turnobot?host=/var/run/postgresql" \
     -c "SELECT 1;"
```

Esperado: falla por HBA si se eligió el rechazo local. Si conecta, la regla `local ... reject` no está actuando: abortar y restaurar.

---

## 13. Reversión

Solo con B autorizada. La reversión restaura el HBA anterior y recarga; no toca el rol ni los grants (D se encarga de eso).

```bash
HBA="$(sudo -u postgres psql -Atqc 'SHOW hba_file;')"
BACKUP="/root/pg_hba.conf.a116.<TIMESTAMP>.bak"

sudo cp -a "$BACKUP" "$HBA"
sudo sha256sum "$HBA" "$BACKUP"
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -c "SELECT pg_reload_conf();"
```

Validar después:

```sql
SELECT count(*) AS errores_hba
FROM pg_hba_file_rules
WHERE error IS NOT NULL;

SELECT line_number, type, database, user_name, address, netmask, auth_method, error
FROM pg_hba_file_rules
ORDER BY line_number;
```

Esperado: cero errores y reglas generales restauradas. Probar una conexión general autorizada (no la del rol de métricas) para confirmar que el servicio sigue operativo.

Si la restauración falla, no reiniciar sin autorización; escalar con el respaldo y el SHA-256.

---

## 14. Criterios de aborto

Detener y restaurar si:

- `ssl` no está activo y no hay decisión explícita de aceptar no-TLS.
- `listen_addresses` no es loopback y no se reevaluó la exposición externa.
- No se encuentran las anclas o el archivo usa `include` de forma no comprendida.
- `pg_hba_file_rules` tiene errores después de editar.
- El bloque queda después de una regla general que coincide.
- Hay líneas duplicadas o una regla previa inesperada para el rol.
- La recarga falla.
- La conexión positiva a `turnobot` con TLS falla por HBA.
- La conexión a otra base, sin TLS o por socket tiene éxito.
- Se intenta reiniciar PostgreSQL, cambiar `PUBLIC`, `listen_addresses`, `ssl` o `password_encryption` como parte de B.
- Se intenta aplicar 010/011/012 o desplegar.
- Se intenta ejecutar A2 antes de validar B.

No corregir automáticamente. Restaurar y reportar.

---

## 15. No ejecutado y no autorizado

- No se conectó a producción.
- No se editó `pg_hba.conf`.
- No se recargó PostgreSQL.
- No se reinició PostgreSQL.
- No se creó el rol ni la contraseña.
- No se otorgaron ni revocaron permisos.
- No se cambió `PUBLIC`, `listen_addresses`, `ssl` ni `password_encryption`.
- No se configuró pool, DSN ni `.pgpass`.
- No se aplicaron 010/011/012.
- No se modificó AWS ni archivos rastreados.
- No se hizo commit ni push.

---

## 16. Dictamen

**LISTO PARA AUTORIZAR B.**

Condiciones:

- A1 crea el rol `NOLOGIN`; B se aplica y valida; A2 habilita `LOGIN` después.
- `ssl=on`, `listen_addresses=localhost`, `password_encryption=scram-sha-256` vigentes.
- El bloque se inserta antes de las reglas generales y sin errores en `pg_hba_file_rules`.
- La recarga es controlada, sin reinicio.
- Las pruebas positiva y negativas se ejecutan con `.pgpass` `0600`; no se usa `PGPASSWORD`.
- Cualquier fallo restaura el respaldo y recarga.
- 010/011/012 no se aplican.

Si el propietario no autoriza B, el rol debe quedar `NOLOGIN` o no crearse; no se puede afirmar aislamiento por base. Si `ssl` o el orden HBA no permiten el bloque, el dictamen cambia a **REQUIERE CORRECCIONES ANTES DE CUALQUIER AUTORIZACIÓN**.

**A-11 permanece ABIERTO.**

**Estado de Git:** archivo nuevo no rastreado `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_B.md`.
