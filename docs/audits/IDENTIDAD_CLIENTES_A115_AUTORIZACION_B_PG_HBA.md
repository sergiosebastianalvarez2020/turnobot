# Identidad de Clientes — A-11.15: Autorización B — `pg_hba.conf` y Recarga

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Naturaleza:** propuesta de autorización y procedimiento exacto. **No** se conectó a producción,
**no** se editó `pg_hba.conf`, **no** se recargó PostgreSQL, **no** se creó el rol y **no** se
ejecutó SQL de cambio. **A-11 permanece ABIERTO.**

**Decisión de origen:** `docs/audits/IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md`.
**Autorización A asociada:** `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_A_RO_METRICAS.md`.

---

## 1. Objetivo y alcance

Aplicar un bloque específico en `pg_hba.conf` para que `turnobot_metrics_ro`:

- solo pueda conectarse a la base `turnobot`;
- solo use loopback IPv4 (`127.0.0.1/32`) e IPv6 (`::1/128`);
- use TLS (`hostssl`) y SCRAM-SHA-256;
- no pueda evitar las reglas por socket Unix;
- no pueda caer en las reglas generales `all/all` al intentar otra base o una conexión sin TLS.

### 1.1 Qué incluye B

- respaldo de `pg_hba.conf`;
- inserción del bloque antes de las reglas generales;
- validación de sintaxis y orden con `pg_hba_file_rules`;
- recarga controlada sin reinicio;
- pruebas de conexión positiva y negativa;
- reversión si la validación falla.

### 1.2 Qué no incluye B

- Crear el rol, contraseña, grants o settings (A).
- Cambiar `PUBLIC`, `CONNECT`, `TEMP` o `USAGE` (C).
- Cambiar `listen_addresses`, `ssl`, `password_encryption` o timeouts globales (C).
- Crear el pool, DSN, `.pgpass` o servicio de métricas (operativo separado).
- Aplicar 010/011/012.
- Reiniciar PostgreSQL.
- Modificar AWS, IAM, SSM, EC2, S3, backups o servicios.
- Commit/push.

---

## 2. Prerrequisitos

1. A-11.13 revalidado; base `turnobot`, PostgreSQL 18.7, `ssl=on`,
   `password_encryption=scram-sha-256`.
2. D1 aceptada; D2–D5 decididas.
3. Autorización A1 ejecutada o al menos aprobada: rol `turnobot_metrics_ro` `NOLOGIN`.
4. Autorización B otorgada.
5. Ventana operativa acordada: la recarga afecta nuevas conexiones, no reinicia el servicio.
6. Respaldo de HBA y plan de reversión disponibles.
7. A2 **no** ejecutada todavía. El `LOGIN` se habilita después de validar B.

Orden recomendado: **A1 → B → A2**. B se puede aplicar antes de A1, pero la prueba positiva de
conexión requiere el rol y A2.

---

## 3. Preflight de solo lectura

Ejecutar como administrador autorizado, antes de editar. No modifica nada.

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

- `hba_file` es el archivo real; no asumir `/etc/postgresql/18/main/pg_hba.conf` si `SHOW` indica
  otra ruta.
- `ssl = on`. Si está `off`, **detenerse**: este procedimiento usa `hostssl`. La variante sin TLS
  requiere una decisión explícita del propietario y no es la recomendación.
- `listen_addresses = localhost`. Si es `*` o una IP externa, B no corrige la exposición externa;
  detenerse y reevaluar firewall/security group.
- `password_encryption = scram-sha-256`. Si no lo es, B puede aplicarse, pero A2 no debe habilitar
  `LOGIN` hasta resolverlo.
- Existen las anclas `local all postgres peer` y `local all all peer`.
- Las reglas generales `host all all 127.0.0.1/32` y `host all all ::1/128` existen después de las
  anclas.
- `pg_hba_file_rules` no tiene errores.
- No hay una regla previa específica para `turnobot_metrics_ro` sin origen conocido.

Si `hba_file` usa `include`/`include_dir`, revisar el orden real en `pg_hba_file_rules` y editar el
archivo incluido correcto. El bloque debe quedar antes de cualquier regla general que también
coincida.

---

## 4. Bloque HBA exacto

Insertar **después de `local all postgres peer` y antes de `local all all peer`**. Las líneas pueden
desplazarse; usar las reglas como anclas, no números fijos.

```text
# A-11.15 - turnobot_metrics_ro: solo turnobot, loopback y TLS.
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

### 4.1 Por qué este orden

- La primera regla que coincide gana.
- El allow de `turnobot` debe ir antes del reject a `all`; si no, el reject también rechazaría la
  base correcta.
- El reject a `all` debe ir antes de las reglas generales `host all all ...`; si no, una conexión a
  otra base caería en la regla general y sería aceptada.
- `hostnossl ... reject` impide que un cliente con `sslmode=disable` o un fallback de
  `sslmode=prefer` evite TLS cayendo en la regla general `host`.
- `local ... reject` impide que una conexión por socket evite las reglas TCP. El rol es
  `NOREPLICATION`; las reglas de replicación no aplican.
- Las reglas son específicas por usuario; no cambian el acceso de otros roles.

### 4.2 Variante si se necesita socket Unix

Solo si el proceso de métricas no puede usar TCP y el propietario lo autoriza explícitamente.
Reemplazar el rechazo local por:

```text
local       turnobot    turnobot_metrics_ro                   scram-sha-256
local       all         turnobot_metrics_ro                   reject
```

El allow local debe ir antes del reject y antes de `local all all peer`. No se recomienda: agrega
una vía de conexión y no aporta ventaja sobre TCP loopback con TLS. No usar `peer` para este rol,
porque no existe un usuario OS homónimo.

### 4.3 Variante sin TLS

No recomendada. Solo con decisión explícita del propietario y aceptación del riesgo de tráfico
local sin cifrado. Reemplazar `hostssl` por `host` y eliminar los `hostnossl` de rechazo; aun así,
mantener el aislamiento por base y usuario. Esta variante no debe presentarse como equivalente a
TLS.

### 4.4 Prohibiciones

- No usar `0.0.0.0/0` ni `::/0`.
- No usar `trust`, `md5` ni `peer` para `turnobot_metrics_ro`.
- No usar `host all all` para el rol.
- No modificar las reglas generales de otros roles.
- No revocar `CONNECT`/`TEMP` a `PUBLIC`.
- No cambiar `listen_addresses`, `ssl` ni `password_encryption`.
- No modificar reglas de replicación.
- No agregar la regla al final del archivo.

---

## 5. Respaldo y edición

### 5.1 Respaldo exacto

```bash
HBA="$(sudo -u postgres psql -Atqc 'SHOW hba_file;')"
BACKUP="/root/pg_hba.conf.a115.$(date -u +%Y%m%dT%H%M%SZ).bak"

sudo cp -a "$HBA" "$BACKUP"
sudo sha256sum "$HBA" "$BACKUP"
sudo stat -c '%a %U:%G %n' "$HBA" "$BACKUP"
printf 'Respaldo HBA: %s\n' "$BACKUP"
```

Registrar la ruta y el SHA-256. `cp -a` preserva permisos, propietario y timestamps. No guardar el
respaldo en el repositorio.

### 5.2 Edición

Editar `pg_hba.conf` con un editor autorizado (`sudoedit` o equivalente). No usar `sed` automático
para insertar un bloque multilínea: el orden es crítico y un error puede bloquear conexiones.

Pasos:

1. Abrir el archivo indicado por `SHOW hba_file`.
2. Localizar `local all postgres peer`.
3. Insertar el bloque de §4 inmediatamente después.
4. Confirmar que queda antes de `local all all peer` y antes de las reglas `host all all`.
5. Verificar que no haya líneas duplicadas de intentos previos.
6. Guardar preservando propietario y permisos.

Si no se encuentran las anclas, detenerse. No adivinar la ubicación.

---

## 6. Validación antes de recargar

`pg_hba_file_rules` lee y parsea el archivo actual. No aplica las reglas hasta la recarga.

```sql
SELECT line_number, type, database, user_name, address, netmask,
       auth_method, options, error
FROM pg_hba_file_rules
ORDER BY line_number;
```

Validar:

- cero filas con `error IS NOT NULL`;
- las siete líneas del bloque aparecen en el orden de §4;
- todas están antes de las reglas generales `host all all` y de `local all all peer`;
- `database` contiene `turnobot` o `all` según corresponda;
- `user_name` contiene `turnobot_metrics_ro`;
- la pareja `address`/`netmask` corresponde a loopback `127.0.0.1/32` o `::1/128` en las reglas
  TCP (`127.0.0.1`/`255.255.255.255` o `::1`/`ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff`, según la
  representación del view);
- `auth_method` es `scram-sha-256` en los allow y `reject` en los reject;
- no hay reglas adicionales inesperadas para el rol.

Consulta de errores:

```sql
SELECT count(*) AS errores_hba
FROM pg_hba_file_rules
WHERE error IS NOT NULL;
```

Esperado: `0`.

Consulta específica del rol:

```sql
SELECT line_number, type, database, user_name, address, netmask, auth_method, error
FROM pg_hba_file_rules
WHERE user_name @> ARRAY['turnobot_metrics_ro']::text[]
ORDER BY line_number;
```

Esperado: exactamente las siete líneas del bloque, en orden, sin error. Si aparece una línea
duplicada o fuera de orden, **no recargar**: corregir o restaurar.

Si hay error de sintaxis, restaurar el respaldo y no recargar.

---

## 7. Recarga controlada

Solo con B autorizada y validación previa aprobada.

```sql
SELECT pg_conf_load_time() AS antes;
SELECT pg_reload_conf();
SELECT pg_conf_load_time() AS despues;
```

Esperado: `pg_reload_conf()` devuelve `true` y `pg_conf_load_time()` cambia. La recarga no reinicia
PostgreSQL y no corta sesiones existentes; las conexiones nuevas usan las reglas nuevas.

Alternativa administrativa, si se autoriza:

```bash
sudo systemctl reload postgresql
```

No usar `restart`. Si la recarga falla:

1. restaurar el respaldo;
2. recargar de nuevo;
3. validar `pg_hba_file_rules`;
4. si el servicio queda inaccesible, escalar; no reiniciar sin autorización específica.

Después de la recarga, repetir §6 y confirmar que el archivo activo no tiene errores.

---

## 8. Pruebas de conexión

Usar `.pgpass`/`PGPASSFILE` con `0600`; no usar `PGPASSWORD`. La prueba positiva requiere A2
(`LOGIN` y contraseña).

### 8.1 Positiva: `turnobot` con TLS

```bash
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require" \
     -c "SELECT current_user, current_database(),
                (SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()) AS ssl;"
```

Esperado:

- conexión exitosa;
- `current_user = turnobot_metrics_ro`;
- `current_database = turnobot`;
- `ssl = t`.

Si falla por HBA, B no está correcto. Si falla por contraseña, corregir `.pgpass`; no cambiar HBA
para “resolver” un error de autenticación.

### 8.2 Negativa: otra base

```bash
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot_migration_test?sslmode=require" \
     -c "SELECT 1;"
```

Esperado: falla por HBA (`no pg_hba.conf entry` o rechazo equivalente). Si conecta, el reject de
otra base no está actuando: abortar y restaurar.

### 8.3 Negativa: sin TLS

```bash
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=disable" \
     -c "SELECT 1;"
```

Esperado: falla por HBA. Si conecta, `hostnossl ... reject` no está actuando: abortar y restaurar.

### 8.4 Negativa: socket Unix

```bash
psql "postgresql://turnobot_metrics_ro@/turnobot?host=/var/run/postgresql" \
     -c "SELECT 1;"
```

Esperado: falla por HBA si se eligió el rechazo local. Si conecta, la regla `local ... reject` no
está actuando: abortar y restaurar.

### 8.5 Interpretación

- Un rechazo de HBA ocurre antes de la autenticación; no debe pedir contraseña ni llegar a SQL.
- Si una prueba negativa pide contraseña, la regla no coincidió; revisar orden y dirección.
- Si una prueba positiva falla por HBA, revisar `database`, `user_name`, `address`, `type` y orden.
- Registrar resultados sin incluir contraseñas.

---

## 9. Reversión

Solo con B autorizada. La reversión restaura el HBA anterior y recarga; no toca el rol ni los
grants (D se encarga de eso).

```bash
HBA="$(sudo -u postgres psql -Atqc 'SHOW hba_file;')"
# Usar la ruta registrada en §5.1.
BACKUP="/root/pg_hba.conf.a115.<TIMESTAMP>.bak"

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

Esperado: cero errores y reglas generales restauradas. Probar una conexión general autorizada (no la
del rol de métricas) para confirmar que el servicio sigue operativo.

Si la restauración falla, no reiniciar sin autorización; escalar con el respaldo y el SHA-256.

---

## 10. Criterios de aborto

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
- Se intenta reiniciar PostgreSQL, cambiar `PUBLIC`, `listen_addresses`, `ssl` o
  `password_encryption` como parte de B.
- Se intenta aplicar 010/011/012 o desplegar.
- Se intenta ejecutar A2 antes de validar B.

No corregir automáticamente. Restaurar y reportar.

---

## 11. No ejecutado y no autorizado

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
- B no está autorizada.

---

## 12. Dictamen

**LISTO PARA AUTORIZAR A Y B POR SEPARADO.**

Recomendación operativa para B: **A1 → B → A2**.

Condiciones:

- A1 crea el rol `NOLOGIN`; B se aplica y valida; A2 habilita `LOGIN` después.
- `ssl=on`, `listen_addresses=localhost`, `password_encryption=scram-sha-256` vigentes.
- El bloque se inserta antes de las reglas generales y sin errores en `pg_hba_file_rules`.
- La recarga es controlada, sin reinicio.
- Las pruebas positiva y negativas se ejecutan con `.pgpass` `0600`; no se usa `PGPASSWORD`.
- Cualquier fallo restaura el respaldo y recarga.
- 010/011/012 no se aplican.

Si el propietario no autoriza B, el rol debe quedar `NOLOGIN` o no crearse; no se puede afirmar
aislamiento por base. Si `ssl` o el orden HBA no permiten el bloque, el dictamen cambia a
**REQUIERE CORRECCIONES ANTES DE CUALQUIER AUTORIZACIÓN**.

**A-11 permanece ABIERTO.**
