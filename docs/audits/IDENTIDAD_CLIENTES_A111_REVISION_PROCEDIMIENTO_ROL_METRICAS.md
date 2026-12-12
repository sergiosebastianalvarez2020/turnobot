# Identidad de Clientes — A-11.11: Revisión del procedimiento del rol de métricas

**Estado:** PROPUESTA REVISADA — **NO AUTORIZADA / NO EJECUTADA**

**Objetivo:** revisar la propuesta A-11.11 para crear `turnobot_metrics_ro` y determinar si es
ejecutable tal como está. Esta revisión es documental y de solo lectura: no se conectó a producción,
no se creó el rol, no se ejecutó SQL, no se modificó `pg_hba.conf` ni ningún archivo de configuración.
**A-11 permanece ABIERTO.**

**Base:** `docs/audits/IDENTIDAD_CLIENTES_A119_DISENO_METRICAS_RO.md` (diseño A-11.9),
`database/pg_migrator.py`, `migrations_pg/001_initial_schema.sql`,
`docs/audits/IDENTIDAD_CLIENTES_A11_METRICAS_PRODUCCION_RESULTADOS.md` y el esquema real del repo.

---

## 1. Veredicto

**La propuesta es correcta en su núcleo, pero no debe ejecutarse literalmente.** Los permisos
mínimos, la separación por columnas y la configuración por rol/base son adecuados. Los defectos
están en la **reversión**, en la **cobertura de autenticación** y en **verificaciones que faltan**
(RLS, privilegios de PUBLIC, `password_encryption`, socket Unix, límite de conexiones).

Recomendación: aprobar el diseño con las correcciones de las secciones 5 y 6, y ejecutar únicamente
en una fase autorizada con ventana y responsable identificado.

---

## 2. Lo que está correcto

- Rol dedicado con `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  NOINHERIT` y `CONNECTION LIMIT 5`.
- Sin contraseña literal en SQL, repositorio o historial; uso de `\password` y `.pgpass` `0600`.
- `CONNECT` solo a `turnobot`, `USAGE` solo a `public`, sin `CREATE` ni `TEMP`.
- `SELECT` por columna en `appointments` y `schema_migrations`; sin `SELECT` de tabla completa ni
  permisos de escritura.
- Defensa en profundidad con `default_transaction_read_only`, `statement_timeout`,
  `lock_timeout` e `idle_in_transaction_session_timeout`.
- Prueba funcional de solo lectura y prueba negativa de escritura limitada a entorno aislado.
- Condiciones de aborto y prohibición de corregir automáticamente desviaciones.

---

## 3. Cobertura de las consultas A–G del diseño A-11.9

| Bloque | Objetos/columnas usados | ¿Cubierto por los grants? |
|---|---|---|
| A. Identidad, tamaño, conexiones | `current_database()`, `pg_database_size`, `pg_settings`, `pg_stat_activity` | Sí; `CONNECT` habilita tamaño de base. Sin acceso a tablas de negocio. |
| B. Turnos y tamaño | `status`, `count(*)`, `pg_total_relation_size`, `pg_relation_size`, `pg_indexes_size` | Sí. `count(*)` funciona con `SELECT` sobre al menos una columna; las funciones de tamaño no exigen privilegios de tabla. |
| C. Distribución temporal | `created_at`, `status` | Sí. |
| D. Duplicados | `business_id`, `appointment_date`, `appointment_time`, `resource_id`, `status`, `count(*)` | Sí. |
| E. Índices | `pg_index`, `pg_class`, `pg_get_indexdef`, `'public.appointments'::regclass` | Catálogo; validar en laboratorio que el cast/función no exija privilegio de tabla. |
| F. Migraciones | `version`, `name`, `checksum`, `applied_at` | Sí. |
| G. Distribución por comercio | `business_id`, `count(*)` | Sí. |

**Observación importante:** en PostgreSQL, `SELECT COUNT(*) FROM tabla` se permite si el rol tiene
`SELECT` sobre **al menos una columna** de la tabla, aunque `has_table_privilege(... 'SELECT')`
devuelva `FALSE`. Por eso las consultas B, D y G son compatibles con los grants por columna y la
comprobación de tabla completa debe seguir dando `FALSE`. No se debe conceder `SELECT` de tabla para
hacer funcionar `COUNT(*)`.

`SELECT *` sobre `appointments` sí fallará; las consultas A–G no lo usan. Cualquier consulta futura
debe enumerar columnas.

---

## 4. Hallazgos que impiden ejecutar la propuesta tal cual

### 4.1 La reversión no revoca los privilegios por columna

`REVOKE ALL PRIVILEGES ON TABLE ... FROM ...` revoca privilegios de tabla, pero **no elimina los
ACL por columna** creados con `GRANT SELECT (columna)`. La sección 13 dejaría a
`turnobot_metrics_ro` con `SELECT` sobre las columnas de métricas, y `DROP ROLE` podría fallar por
dependencias. Lo mismo aplica al ejemplo de reversión de A-11.9.

Corrección mínima: revocar primero las columnas y después la tabla.

```sql
ALTER ROLE turnobot_metrics_ro NOLOGIN;

SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE usename = 'turnobot_metrics_ro'
  AND pid <> pg_backend_pid();

REVOKE SELECT (status, business_id, appointment_date, appointment_time, resource_id, created_at)
ON TABLE public.appointments FROM turnobot_metrics_ro;

REVOKE SELECT (version, name, checksum, applied_at)
ON TABLE public.schema_migrations FROM turnobot_metrics_ro;

REVOKE ALL PRIVILEGES ON TABLE public.appointments FROM turnobot_metrics_ro;
REVOKE ALL PRIVILEGES ON TABLE public.schema_migrations FROM turnobot_metrics_ro;
REVOKE USAGE ON SCHEMA public FROM turnobot_metrics_ro;
REVOKE CONNECT ON DATABASE turnobot FROM turnobot_metrics_ro;

ALTER ROLE turnobot_metrics_ro IN DATABASE turnobot RESET ALL;
```

Después: eliminar la regla de `pg_hba.conf`, recargar PostgreSQL, borrar la línea de `.pgpass` y la
variable de entorno, comprobar dependencias/sesiones y, solo con autorización separada, `DROP ROLE`.

### 4.2 `REVOKE CONNECT` y `REVOKE USAGE` no restringen por sí solos

`PUBLIC` tiene `CONNECT` en `turnobot` y normalmente `USAGE` en `public`. Revocar esos privilegios
al rol no impide que siga accediendo por la concesión a `PUBLIC`; el control efectivo es retirar la
regla de `pg_hba.conf` y/o revocar a `PUBLIC` (esto último es un cambio crítico que afecta a todos
los roles y **no** debe hacerse sin autorización específica). La propuesta ya lo advierte para
`CONNECT`; falta advertirlo para `USAGE`.

### 4.3 La regla `pg_hba.conf` puede no cubrir la conexión real

La propuesta solo contempla `host ... 127.0.0.1/32` y `::1/128`. Falta:

- `local` si la aplicación usa socket Unix (host vacío o ruta de socket).
- Confirmar si `localhost` resuelve IPv6 y si el cliente usa `127.0.0.1`, `::1` o socket.
- Verificar que la regla específica quede **antes** de cualquier regla general que ya coincida;
  si una regla `host all all ...` aparece antes, la nueva regla nunca se evalúa.
- Decidir `host` vs `hostssl`. `host` no obliga TLS; si se requiere cifrado en tránsito, usar
  `hostssl` y confirmar `ssl = on`.
- Verificar `password_encryption = scram-sha-256` antes de fijar la contraseña; si el servidor está
  en `md5`, el `\password` guardará un hash incompatible con `scram-sha-256`.

Consultas de inspección previas (solo lectura):

```sql
SHOW hba_file;
SELECT * FROM pg_hba_file_rules ORDER BY line_number;
SHOW password_encryption;
SHOW ssl;
SHOW listen_addresses;
SHOW port;
```

No editar ni recargar sin autorización.

### 4.4 Falta verificar RLS y privilegios de PUBLIC sobre las tablas

Si `public.appointments` tuviera Row Level Security activa, `NOBYPASSRLS` haría que el rol viera
solo las filas permitidas por políticas; sin políticas, las métricas podrían devolver cero. Si
`PUBLIC` tuviera `SELECT` de tabla completa, los grants por columna no restringirían nada y la
verificación de tabla completa daría `TRUE` inesperadamente.

Antes de crear el rol:

```sql
SELECT relrowsecurity, relforcerowsecurity
FROM pg_class
WHERE oid = 'public.appointments'::regclass;

SELECT relname, relacl
FROM pg_class
WHERE oid IN ('public.appointments'::regclass, 'public.schema_migrations'::regclass);

SELECT attname, attacl
FROM pg_attribute
WHERE attrelid = 'public.appointments'::regclass
  AND attacl IS NOT NULL;

SELECT datname, datacl FROM pg_database WHERE datname = 'turnobot';
SELECT nspname, nspacl FROM pg_namespace WHERE nspname = 'public';
```

Si hay RLS o `PUBLIC` con `SELECT`, detenerse: no ampliar permisos ni modificar `PUBLIC` sin
autorización.

### 4.5 La verificación de privilegios es incompleta

La sección 10 comprueba columnas y tabla, pero no demuestra que no existan privilegios heredados o
adicionales. Añadir:

```sql
SELECT r.rolname AS rol_otorgado, m.admin_option
FROM pg_auth_members m
JOIN pg_roles r ON r.oid = m.roleid
WHERE m.member = (SELECT oid FROM pg_roles WHERE rolname = 'turnobot_metrics_ro');

SELECT grantee, table_schema, table_name, privilege_type
FROM information_schema.role_table_grants
WHERE grantee = 'turnobot_metrics_ro';

SELECT grantee, table_schema, table_name, column_name, privilege_type
FROM information_schema.role_column_grants
WHERE grantee = 'turnobot_metrics_ro';

SELECT grantee, object_schema, object_name, privilege_type
FROM information_schema.role_usage_grants
WHERE grantee = 'turnobot_metrics_ro';
```

Comprobar además `has_any_column_privilege(... 'SELECT')`, que las columnas PII den `FALSE`,
que no haya `CREATE` sobre `public`, ni `TEMP` sobre `turnobot`, ni membresías con
`pg_read_all_data`, `pg_read_all_stats`, `pg_monitor` o roles de escritura. `NOINHERIT` no impide
`SET ROLE`; la ausencia de membresías es la garantía real.

### 4.6 El límite de conexiones debe coordinarse con el cliente

`CONNECTION LIMIT 5` es razonable para métricas, pero un pool de aplicación con `max_size` mayor
puede fallar al abrir conexiones. Ajustar el pool de métricas (por ejemplo, `max_size <= 2`) o
justificar un límite mayor antes de la ejecución. No reutilizar el pool de la aplicación.

---

## 5. Hallazgos menores y recomendaciones

- `NOINHERIT` es aceptable, pero no aporta seguridad si el rol no tiene membresías; verificar que
  siga así.
- `default_transaction_read_only` es una defensa adicional, no una frontera de seguridad: el rol
  puede cambiarla en su sesión. La protección principal siguen siendo los privilegios mínimos.
- `statement_timeout` y `lock_timeout` también son configurables por sesión; sirven como valores
  por defecto, no como límites inviolables.
- La configuración `ALTER ROLE ... IN DATABASE` solo aplica a sesiones nuevas; comprobar que no
  queden sesiones previas del rol.
- Añadir `search_path = public` si se van a usar nombres sin calificar; las consultas A–G ya
  califican `public`, pero la consistencia ayuda.
- En `.pgpass`, el campo de host debe coincidir con el DSN: `127.0.0.1` si se usa esa dirección;
  `localhost` si se usa ese nombre; revisar el caso de socket Unix. Propietario y `0600`.
- Si se usa `TURNOBOT_METRICS_PG_URL`, no incluir contraseña; construirlo como
  `postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require` solo si TLS está
  verificado. Si no hay TLS, no afirmar que la conexión es cifrada.
- `\password` debe ejecutarse desde una sesión administrativa autorizada (superusuario o
  `CREATEROLE`); confirmar el privilegio del administrador antes de empezar.
- La prueba negativa de escritura debe ejecutarse en un entorno aislado con los mismos grants, no
  en producción.
- La verificación de la sección 10 debe ejecutarse con el rol recién creado y sin sesiones activas
  de la aplicación, para evitar resultados ambiguos.

---

## 6. Correcciones propuestas al procedimiento

1. **Antes de crear:** verificar identidad del clúster, base, versión, tablas/columnas, ausencia del
   rol, ACL de `PUBLIC`, RLS, membresías, `pg_hba_file_rules`, `password_encryption`, `ssl`,
   `listen_addresses` y método real de conexión.
2. **Crear** el rol exactamente como en la sección 2; fijar contraseña con `\password` tras
   confirmar `password_encryption`.
3. **Conceder** permisos de las secciones 3–7 sin ampliarlos.
4. **Autenticación:** añadir la regla `host`/`hostssl` correcta antes de reglas generales, o
   confirmar que la regla existente ya restringe; recargar solo con autorización.
5. **Verificar** privilegios efectivos, ausencia de membresías, PII `FALSE`, tabla completa `FALSE`
   y cobertura de las consultas A–G en un entorno aislado.
6. **Probar** conexión y lectura; la prueba negativa de escritura, solo en laboratorio.
7. **Reversión:** usar la secuencia de 4.1; eliminar regla de `pg_hba.conf`, `.pgpass` y variable de
   entorno; comprobar dependencias; `DROP ROLE` solo con autorización separada.

---

## 7. Condiciones de aborto adicionales

Además de las de la propuesta:

- `pg_hba.conf` no permite una regla específica antes de una regla general, o la conexión requiere
  abrir acceso externo.
- `password_encryption` no es `scram-sha-256` y no se autoriza cambiarla en la sesión.
- `appointments` tiene RLS activa sin política adecuada.
- `PUBLIC` tiene `SELECT` sobre las tablas o columnas que se pretenden restringir.
- El cliente de métricas exige un pool mayor que `CONNECTION LIMIT`.
- Aparece cualquier membresía o privilegio no previsto.
- No se puede garantizar que la reversión elimine también los grants por columna.

---

## 8. Estado

**Revisión completada. Nada ejecutado.** No se creó el rol, no se ejecutó SQL, no se conectó a
producción, no se modificó `pg_hba.conf` ni archivos de configuración. El rol
`turnobot_metrics_ro` **no existe** según el alcance de esta fase.

**La propuesta A-11.11 queda PENDIENTE DE CORRECCIÓN Y APROBACIÓN DEL PROPIETARIO.**
