# Identidad de Clientes — A-11.25: Revisión Independiente Final de Autorización A2

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1`
**Estado de A-11:** ABIERTO (A1 ejecutada y auditada; B ejecutada; A2 pendiente)

**Documentos examinados:**
1. `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md` — Paquete de autorización A2 (modificado tras A-11.24)
2. `docs/audits/IDENTIDAD_CLIENTES_A1123_REVISION_INDEPENDIENTE_A2.md` — Revisión independiente anterior (no modificado)
3. `docs/audits/IDENTIDAD_CLIENTES_A1124_CIERRE_HALLAZGOS_A2.md` — Cierre de hallazgos (no modificado)

**Naturaleza:** revisión técnica independiente y exhaustiva de solo lectura. No se conectó a AWS, no se utilizó SSM, no se conectó a PostgreSQL de producción, no se ejecutó SQL, no se habilitó LOGIN, no se crearon ni modificaron contraseñas, roles ni permisos, no se ejecutaron migraciones, no se modificaron configuraciones del servidor ni archivos de la aplicación, no se realizaron commits, push, merges ni cambios de ramas. No se modificaron los documentos A-11.22, A-11.23 ni A-11.24.

---

## 1. Alcance y documentación examinada

La revisión cubrió el paquete de autorización A2 completo, verificando:

- Alcance exacto y exclusiones (010/011/012, B, pool, DSN de aplicación)
- Identidad del rol `turnobot_metrics_ro` y permisos mínimos
- Restricciones de conexión (loopback IPv4/IPv6, TLS obligatorio, SCRAM-SHA-256, socket Unix rechazado)
- Ausencia de permisos sobre PII
- Procedimiento de configuración de autenticación
- Validaciones previas y posteriores
- Criterios de aborto
- Rollback completo y verificable
- Protección de información sensible
- Riesgos residuales

---

## 2. Dictamen general

**APTO**

El paquete de autorización A2 (`docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md`) está técnicamente preparado para ser presentado al responsable para su autorización explícita. Los siete hallazgos de la revisión A-11.23 han sido corregidos documentalmente en A-11.24 y verificados en A-11.25. No quedan hallazgos abiertos de la revisión anterior.

**Importante:** esta aptitud es exclusivamente técnica y documental. No constituye autorización operativa para ejecutar A2. A2 permanece SIN AUTORIZACIÓN hasta que el responsable otorgue aprobación explícita e independiente.

---

## 3. Matriz de los siete hallazgos

| ID | Severidad | Descripción | Estado en A-11.24 | Verificación en A-11.25 | Dictamen |
|---|---|---|---|---|---|
| MEDIO-1 | Medio | Verificación de atributos incompleta | CERRADO | Verificado en sección 11.2: 8 atributos + pg_auth_members | CERRADO |
| MEDIO-2 | Medio | Rollback HBA insuficientemente especificado | CERRADO | Verificado en sección 14 paso 6: aclaración de rollback completo D | CERRADO |
| MEDIO-3 | Medio | Revalidación de A-11.13 sin especificar | CERRADO | Verificado en sección 5 punto 4: consultas y valores esperados | CERRADO |
| BAJO-1 | Bajo | Falta de comprobación de `transaction_read_only` | CERRADO | Verificado en sección 11.1: `solo_lectura = on` | CERRADO |
| BAJO-2 | Bajo | Falta de `SHOW password_encryption` después del `SET` | CERRADO | Verificado en sección 7: `SHOW` posterior añadido | CERRADO |
| BAJO-3 | Bajo | Falta de verificación de membresías | CERRADO | Verificado en sección 11.2: consulta `pg_auth_members` | CERRADO |
| BAJO-4 | Bajo | Contingencia D3 / `business_id` no documentada | CERRADO | Verificado en sección 9: bloque de contingencia completo | CERRADO |

**Todos los 7 hallazgos están cerrados.**

---

## 4. Evidencia concreta de cada cierre

### MEDIO-1 — Atributos del rol (sección 11.2, líneas 268-293)

**Evidencia en A-11.22:**

```sql
SELECT rolname, rolsuper, rolcreatedb, rolcreaterole,
       rolreplication, rolbypassrls, rolconnlimit,
       rolcanlogin, rolinherit
FROM pg_roles
WHERE rolname = 'turnobot_metrics_ro';

SELECT r.rolname AS rol_otorgado, m.admin_option
FROM pg_auth_members m
JOIN pg_roles r ON r.oid = m.roleid
WHERE m.member = (SELECT oid FROM pg_roles WHERE rolname = 'turnobot_metrics_ro');
```

**Valores esperados documentados:** `rolsuper = FALSE`, `rolcreatedb = FALSE`, `rolcreaterole = FALSE`, `rolreplication = FALSE`, `rolbypassrls = FALSE`, `rolconnlimit = 5`, `rolcanlogin = TRUE` después de A2, `rolinherit = FALSE`, cero filas en `pg_auth_members`. Cualquier valor diferente es aborto inmediato.

**Veredicto A-11.25:** CERRADO. La verificación es autocontenida y cubre todos los atributos peligrosos más las membresías.

### MEDIO-2 — Rollback HBA (sección 14, paso 6, línea 360)

**Evidencia en A-11.22:**

> "Retirar `.pgpass` y DSN. **La retirada de HBA (B) solo aplica en el rollback completo D (A+B), no en un rollback aislado de A2.** Si se revierte solo A2, las reglas HBA de B se mantienen activas."

**Veredicto A-11.25:** CERRADO. La distinción entre rollback aislado de A2 y rollback completo D está claramente documentada.

### MEDIO-3 — Revalidación de A-11.13 (sección 5, punto 4, líneas 134-140)

**Evidencia en A-11.22:**

- Base `turnobot`, PostgreSQL 18.7 / `180007`.
- `ssl = on`, `listen_addresses = localhost`, `password_encryption = scram-sha-256`.
- `pg_hba_file_rules` con 0 errores de sintaxis.
- Rol `turnobot_metrics_ro` existe con `rolcanlogin = FALSE`, `rolconnlimit = 5`.
- Cero sesiones activas del rol.
- Grants por columna de A1 activos (10 columnas: 6 en `appointments`, 4 en `schema_migrations`).

**Veredicto A-11.25:** CERRADO. La revalidación ya no deja ambigüedad sobre qué consultas ejecutar ni qué valores aceptar.

### BAJO-1 — `transaction_read_only` (sección 11.1, líneas 252-264)

**Evidencia en A-11.22:**

```sql
psql "postgresql://turnobot_metrics_ro@127.0.0.1:5432/turnobot?sslmode=require" \
     -c "SELECT current_user, current_database(),
                (SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()) AS ssl,
                current_setting('transaction_read_only') AS solo_lectura;"
```

**Valor esperado:** `solo_lectura = on`.

**Veredicto A-11.25:** CERRADO. La comprobación de solo lectura está incluida en la prueba de conexión positiva.

### BAJO-2 — `SHOW password_encryption` (sección 7, línea 164)

**Evidencia en A-11.22:**

```sql
SHOW password_encryption;              -- debe ser scram-sha-256
SET password_encryption = 'scram-sha-256';
SHOW password_encryption;              -- confirma scram-sha-256 aplicado
\password turnobot_metrics_ro
ALTER ROLE turnobot_metrics_ro LOGIN;
```

**Veredicto A-11.25:** CERRADO. El `SHOW` posterior confirma que el ajuste de sesión a SCRAM-SHA-256 surtió efecto.

### BAJO-3 — Membresías (sección 11.2, líneas 275-278)

**Evidencia en A-11.22:**

```sql
SELECT r.rolname AS rol_otorgado, m.admin_option
FROM pg_auth_members m
JOIN pg_roles r ON r.oid = m.roleid
WHERE m.member = (SELECT oid FROM pg_roles WHERE rolname = 'turnobot_metrics_ro');
```

**Valor esperado:** Cero filas.

**Veredicto A-11.25:** CERRADO. La verificación de membresías está incluida junto con los atributos del rol.

### BAJO-4 — Contingencia D3 / `business_id` (sección 9, líneas 217-224)

**Evidencia en A-11.22:** Bloque completo de contingencia que documenta:

- Condición que activa la contingencia: propietario rechaza D3.
- Riesgo de aislamiento entre comercios.
- Evidencia necesaria: `has_column_privilege` para `business_id`.
- Comportamiento seguro esperado.
- Condiciones para detener A2.
- Tratamiento sin ampliar privilegios.

**Veredicto A-11.25:** CERRADO. La contingencia D3 está documentada de forma completa y segura.

---

## 5. Hallazgos nuevos

Ninguno. La revisión integral del paquete A2 no identificó hallazgos nuevos de severidad CRÍTICA, ALTA, MEDIA o BAJA.

---

## 6. Riesgos residuales

Estos riesgos permanecen documentados en la sección 16 de A-11.22 y no son hallazgos del procedimiento, sino riesgos operativos aceptados o mitigados:

| # | Riesgo | Severidad | Mitigación |
|---|---|---|---|
| 1 | Si B no está verificado antes de A2, el rol puede conectarse sin el aislamiento HBA previsto | Alta | Verificar B antes de ejecutar A2 |
| 2 | `sslmode=require` cifra pero no verifica la identidad del servidor | Baja/Media | Usar `verify-full` o aceptar el riesgo por escrito |
| 3 | La contraseña en `.pgpass` con permisos laxos expone el secreto | Media | Permisos `0600`, fuera del repositorio |
| 4 | `default_transaction_read_only` es reversible por la sesión | Media | No usarlo como frontera de seguridad |
| 5 | `PUBLIC TEMP` permite objetos temporales y consumo de recursos | Media | Pool <=2, un proceso, timeouts, supervisión de disco |
| 6 | `PUBLIC CONNECT` permite conexión a otras bases si el orden HBA es incorrecto | Media/Alta | Pruebas negativas obligatorias |

---

## 7. Condiciones necesarias para autorizar A2

1. El propietario debe otorgar **autorización independiente y específica** para A2 (habilitar `LOGIN` y establecer contraseña en `turnobot_metrics_ro`).
2. B debe estar aplicado y verificado (ya cumplido: 7 reglas HBA, 0 errores, reload exitoso).
3. A1 debe estar ejecutado y verificado (ya cumplido: rol NOLOGIN, 10 grants por columna, configuración por rol/base).
4. La evidencia de A-11.13 debe revalidarse antes de ejecutar (consultas y valores esperados definidos en sección 5 punto 4 de A-11.22).
5. No ejecutar 010/011/012 como parte de A2.

---

## 8. Confirmación expresa de que no hubo cambios en producción

- No se conectó a AWS.
- No se utilizó SSM ni AWS CLI.
- No se conectó a PostgreSQL de producción.
- No se ejecutó SQL contra producción.
- No se habilitó `LOGIN`.
- No se crearon ni modificaron contraseñas.
- No se modificaron roles ni permisos.
- No se ejecutaron migraciones (010, 011, 012).
- No se modificó `pg_hba.conf`.
- No se modificaron archivos de la aplicación.
- No se realizaron commits, push, merges ni cambios de ramas.
- No se modificaron los documentos A-11.22, A-11.23 ni A-11.24.

---

## 9. Estado Git y archivos modificados

| Elemento | Valor |
|---|---|
| Rama | `feature/customer-identity-schema` |
| SHA | `2ddfdfb65a815dfa93fd52f47d6e8bbe75459ad1` |
| Archivo modificado | `docs/audits/IDENTIDAD_CLIENTES_A1122_AUTORIZACION_A2.md` (modificado en A-11.24, no en esta fase) |
| Archivo creado | `docs/audits/IDENTIDAD_CLIENTES_A1125_REVISION_INDEPENDIENTE_A2.md` (este informe) |
| Archivos rastreados modificados | Ninguno |
| Commit/push | No realizados |
| Producción/AWS | Sin cambios |

---

## 10. Dictamen final

**APTO**

El paquete de autorización A2 está técnicamente preparado para ser presentado al responsable para su autorización explícita. Los siete hallazgos de la revisión A-11.23 han sido corregidos documentalmente en A-11.24 y verificados como realmente cerrados en esta revisión A-11.25.

**A2 permanece SIN AUTORIZACIÓN** hasta que el responsable del proyecto revise el paquete definitivo y otorgue aprobación explícita, independiente y limitada al alcance aprobado.

**A-11 permanece ABIERTO.** La migración 010 permanece SIN AUTORIZACIÓN.

**DETENIDO al finalizar A-11.25.** No continuar automáticamente con A2. No interpretar esta aptitud técnica como autorización operativa.

**Validación de formato:** UTF-8 sin BOM, finales de línea LF, sin tabs, sin espacios finales en blanco.
