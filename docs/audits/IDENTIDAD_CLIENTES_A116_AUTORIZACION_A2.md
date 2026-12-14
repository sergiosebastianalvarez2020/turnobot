# Identidad de Clientes — A-11.16: Autorización A2 — Contraseña SCRAM y LOGIN

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Estado de A-11:** ABIERTO
**Documento de origen:** `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_A_RO_METRICAS.md` (etapa A2)
**Depende de:** `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A1.md` (A1) y `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_B.md` (B)

**Naturaleza:** paquete de autorización independiente. No se conecta a producción, no ejecuta SQL, no crea el rol, no genera contraseña, no otorga permisos, no modifica `pg_hba.conf`, no aplica migraciones, no modifica infraestructura AWS y no hace commit ni push.

**Alcance exacto:** únicamente A2 (contraseña SCRAM, `.pgpass` `0600`, `ALTER ROLE ... LOGIN` y verificación de conexión positiva). No incluye A1 (rol, grants, settings), ni B (HBA y recarga), ni 010/011/012.

**A1 no autoriza A2.** A2 solo se ejecuta si B está aplicado y verificado.

---

## 1. Objetivo

Habilitar `LOGIN` en `turnobot_metrics_ro` con una contraseña SCRAM generada aleatoriamente, gestionada únicamente en `.pgpass`/`PGPASSFILE` con permisos `0600`, fuera del repositorio, y verificar que la conexión positiva a `turnobot` con TLS funciona.

---

## 2. Alcance exacto

Incluye:

- Verificación de `password_encryption = scram-sha-256`.
- Ajuste de sesión `SET password_encryption = 'scram-sha-256'` (no cambia el valor global).
- Asignación de contraseña mediante el prompt de `\password` (no se escribe en SQL, historial, informe, Git, DSN ni variable de entorno).
- `ALTER ROLE turnobot_metrics_ro LOGIN`.
- Creación de `.pgpass`/`PGPASSFILE` con permisos `0600`, fuera del repositorio.
- DSN sin contraseña embebida: `postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require&connect_timeout=5&application_name=turnobot-metrics-ro`.
- Verificación de conexión positiva con TLS.

No incluye:

- Creación del rol, grants ni settings (corresponde a A1).
- Edición de `pg_hba.conf` ni recarga de PostgreSQL (corresponde a B).
- Configuración del pool, `TURNOBOT_METRICS_PG_URL` ni servicio de métricas (paso operativo separado).
- Migraciones 010/011/012.
- Commit/push.

---

## 3. SQL o comandos exactos

```sql
-- A-11.16 / Autorización A2
-- Requiere A1 y B verificado.
-- No ejecutar sin B aplicado y validado.

SHOW password_encryption;              -- debe ser scram-sha-256
SET password_encryption = 'scram-sha-256';
\password turnobot_metrics_ro
ALTER ROLE turnobot_metrics_ro LOGIN;
```

La contraseña se ingresa por el prompt de `\password`; no se escribe en SQL, historial, informe, Git, DSN ni variable de entorno. No usar `PGPASSWORD`.

### `.pgpass` y DSN

Después de A2, el operador del proceso de métricas debe usar un `.pgpass`/`PGPASSFILE` con permisos `0600`, fuera del repositorio:

```
127.0.0.1:5432:turnobot:turnobot_metrics_ro:<CONTRASEÑA>
```

DSN sin contraseña:

```
postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require&connect_timeout=5&application_name=turnobot-metrics-ro
```

- `sslmode=require` es el mínimo; `verify-full` es preferido si el certificado lo permite.
- `sslmode=prefer` no es aceptable: puede degradar a no-TLS y B lo rechazará, pero el proceso debe fallar de forma explícita.
- `require` cifra, pero no verifica la identidad del servidor. Si no se usa `verify-full`, el riesgo residual debe aceptarse por escrito.
- No configurar `TURNOBOT_METRICS_PG_URL`, el pool ni el servicio en A-11.16. Es un paso operativo separado.

---

## 4. Precondiciones

1. A1 ejecutado y verificado: rol `turnobot_metrics_ro` existe con `NOLOGIN`, grants y settings correctos.
2. B aplicado y verificado: bloque HBA específico activo, `pg_hba_file_rules` sin errores, pruebas positiva y negativas aprobadas.
3. Base `turnobot`, PostgreSQL 18.7 / `180007`, `ssl = on`, `listen_addresses = localhost`, `password_encryption = scram-sha-256`.
4. Evidencia de A-11.13 revalidada antes de ejecutar.

Detenerse si falta cualquiera. No corregir automáticamente ninguna condición inesperada.

---

## 5. Identidad PostgreSQL que ejecutaría la operación

Usuario administrador `postgres` conectado vía socket local en la instancia de producción, con perfil AWS `turnobot-operator` y SSM. La contraseña se genera aleatoriamente y se guarda solo en `.pgpass` del usuario operativo (`0600`), fuera del repositorio. No se imprime ni se incluye en el DSN.

---

## 6. Impacto esperado

- `turnobot_metrics_ro` tiene `LOGIN = TRUE`.
- El rol puede autenticarse con SCRAM a través de `.pgpass`.
- La conexión positiva a `turnobot` con TLS funciona.
- El aislamiento por base y TLS impuesto por B está activo.

---

## 7. Riesgos

- Si B no está verificado antes de A2, el rol puede conectarse sin el aislamiento HBA previsto.
- Si `password_encryption` no es SCRAM y se ajusta solo en sesión, futuras conexiones podrían usar otro método si el valor global no se corrige.
- `sslmode=require` cifra pero no verifica la identidad del servidor; aceptar `verify-full` o el riesgo por escrito.
- La contraseña en `.pgpass` con permisos laxos expone el secreto.

---

## 8. Verificaciones posteriores

### 8.1 Verificación de conexión positiva

Solo con A2 y B:

```bash
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require" \
     -c "SELECT current_user, current_database(),
                (SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()) AS ssl;"
```

Esperado:

- Conexión exitosa.
- `current_user = turnobot_metrics_ro`.
- `current_database = turnobot`.
- `ssl = t`.

Si el error es de contraseña, corregir `.pgpass`. Si el error es de HBA, no continuar: B no está correcto.

### 8.2 Atributos y membresías

```sql
SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb,
       rolcanlogin, rolreplication, rolbypassrls, rolconnlimit
FROM pg_roles
WHERE rolname = 'turnobot_metrics_ro';
```

Esperado: `rolcanlogin = TRUE` después de A2; `rolconnlimit = 5`; cero membresías; atributos peligrosos en `FALSE`.

### 8.3 Conexiones activas

```sql
SELECT count(*) AS sesiones_metricas
FROM pg_stat_activity
WHERE usename = 'turnobot_metrics_ro';
```

Después de A2, el proceso de métricas debe mantenerse dentro de `CONNECTION LIMIT 5` y del pool `max_size<=2`.

---

## 9. Pruebas negativas

En producción, solo comprobaciones de privilegios. Las pruebas de escritura y lectura de PII se ejecutan únicamente en entorno aislado con los mismos grants:

- `SELECT customer_name, phone, customer_email FROM public.appointments;` → debe fallar.
- `SELECT external_customer_id FROM public.appointments;` → debe fallar.
- `SELECT * FROM public.appointments;` → debe fallar.
- `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE` sobre `appointments` → deben fallar.
- `CREATE TABLE ...` → debe fallar.
- `SELECT` sobre tablas no autorizadas → debe fallar.

No usar `PGPASSWORD`; usar `.pgpass` o el prompt de libpq.

---

## 10. Criterios de aborto

Detener A2 si:

- B no está aplicado y verificado.
- `password_encryption` no es SCRAM y no se autoriza el ajuste de sesión.
- `ssl` no está activo y no hay una decisión explícita de aceptar no-TLS.
- La conexión positiva a `turnobot` con TLS falla por HBA.
- Aparecen membresías, ownership o privilegios no previstos.
- Se intenta aplicar 010/011/012 o desplegar como parte de A2.

---

## 11. Procedimiento de reversión

La reversión de A es D, no A/B:

1. `ALTER ROLE turnobot_metrics_ro NOLOGIN`.
2. Identificar y, solo con autorización D, terminar sesiones del rol.
3. Revocar primero `SELECT` por columna; después privilegios de tabla.
4. Revocar `USAGE` y `CONNECT` explícitos.
5. `ALTER ROLE ... IN DATABASE turnobot RESET ALL`.
6. Retirar HBA (B), `.pgpass` y DSN.
7. Verificar cero sesiones, cero grants y cero dependencias; recién entonces `DROP ROLE` (solo con autorización D).
8. No usar `DROP OWNED BY` como atajo.

---

## 12. Evidencia que debe conservarse

- SHA y rama del repositorio; estado de Git; hash del presente documento.
- Identidad del operador, fecha/hora y autorización A2.
- Salida de precondiciones: A1 verificado, B verificado, base, versión, instancia.
- `SHOW password_encryption` antes y después del ajuste de sesión.
- Resultado de la verificación de conexión positiva (sin contraseña).
- Ruta y permisos `0600` de `.pgpass`/`PGPASSFILE` (sin contenido del archivo).
- Atributos del rol, membresías, grants por tabla/columna y privilegios efectivos.
- Confirmación de que no se expusieron contraseñas ni secretos.

---

## 13. No ejecutado y no autorizado

- No se conectó a producción.
- No se ejecutó SQL.
- No se creó el rol.
- No se generó ni guardó contraseña.
- No se otorgaron ni revocaron permisos.
- No se modificó HBA ni se recargó PostgreSQL.
- No se configuró pool, DSN ni `.pgpass`.
- No se aplicaron 010/011/012.
- No se crearon vistas/funciones.
- No se modificó AWS ni archivos rastreados.
- No se hizo commit ni push.

---

## 14. Dictamen

**LISTO PARA AUTORIZAR A2.**

Condiciones:

- A1 ejecutado y verificado.
- B aplicado y verificado antes de A2.
- `.pgpass` `0600` fuera del repositorio; DSN sin contraseña.
- `sslmode=require` mínimo; `verify-full` preferido o riesgo aceptado por escrito.
- 010/011/012 no se aplican.

Si el propietario no autoriza A2 o B no está verificado, el rol debe quedar `NOLOGIN` o no crearse.

**A-11 permanece ABIERTO.**

**Estado de Git:** archivo nuevo no rastreado `docs/audits/IDENTIDAD_CLIENTES_A116_AUTORIZACION_A2.md`.
