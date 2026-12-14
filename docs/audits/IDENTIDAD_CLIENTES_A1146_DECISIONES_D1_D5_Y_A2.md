# Identidad de Clientes - A-11.46: Decisiones D1-D5 y Resolucion A2

**Fecha:** 2026-12-12
**Rama:** `feature/customer-identity-schema`
**HEAD:** `bc76f7bfe6f1418754d1acde5f21472d2936ac54`
**Estado de A-11:** ABIERTO

**Naturaleza:** documento de preparacion de decisiones. No se conecto a produccion, no se
aplicaron migraciones productivas, no se ejecuto A2, no se modificaron permisos productivos, no se
hizo commit, push ni merge. La validacion de A-11.46 se realizo exclusivamente sobre PostgreSQL
18.7 descartable local.

**Regla de cierre:** ninguna decision se declara aceptada por el propietario en este documento. La
recomendacion tecnica ya fue fijada en A-11.15; aqui se registra el texto exacto, las consecuencias,
el riesgo residual, la evidencia de A-11.46 y la decision que sigue pendiente.

---

## 1. Resultado

- D1-D5 quedan transcriptas sin cambiar su etiqueta ni su recomendacion tecnica.
- A-11.46 aporta evidencia local ejecutable para D3, D4 y D5, y evidencia de que el aislamiento de
  D1/D2 no se probo sobre produccion.
- Se detecta una diferencia entre la recomendacion D4 de A-11.15 y la implementacion de A-11.45:
  `min_size=0`, `max_idle=300s` y `max_lifetime=1800s` frente a `min_size=1`, `max_idle=60s` y
  `max_lifetime=300s`. Requiere decision expresa; no se modifico el codigo en A-11.46.
- La contradiccion de A2 se resuelve como estado documental canonico, no como autorizacion de
  ejecucion.

---

## 2. D1 - `PUBLIC CONNECT`

### 2.1 Texto exacto

> mantener `CONNECT` para `PUBLIC` y restringir el acceso del rol a `turnobot` mediante reglas
> `pg_hba.conf` especificas (autorizacion B).

Fuente: `IDENTIDAD_CLIENTES_A114_DECISIONES_SEGURIDAD_METRICAS.md` seccion 3.1;
`IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md` seccion 4.1.

### 2.2 Recomendacion tecnica

Aceptar D1. No revocar `PUBLIC CONNECT`. El aislamiento por base se logra con la autorizacion B:
regla de allow para `turnobot` y reject explicito para las demas bases, antes de las reglas
generales `all/all`.

### 2.3 Consecuencias

- **Aceptar:** el rol puede conectarse a otras bases si B no se aplica o se aplica mal. El riesgo
  residual es medio/alto y debe aceptarse por escrito si B no se autoriza.
- **Rechazar:** habria que revocar `CONNECT` a `PUBLIC` (autorizacion C), con impacto global, o
  aceptar que no existe aislamiento por base. No se propone C para cubrir un requisito de B.

### 2.4 Evidencia A-11.46

En la base descartable `a1146_admin` se revoco `ALL` sobre la base a `PUBLIC` y se otorgo
`CONNECT` solo a los roles de prueba. Esa configuracion demuestra el objetivo, pero **no valida ni
decide D1 en produccion** y no sustituye la autorizacion B.

### 2.5 Decision requerida

Aceptar o rechazar D1 y, si se acepta, aprobar B. Sin aprobacion de B, el propietario debe aceptar
por escrito el riesgo residual.

---

## 3. D2 - `PUBLIC TEMP`

### 3.1 Texto exacto

> aceptar el privilegio `TEMP` heredado de `PUBLIC`, documentarlo como riesgo residual y
> controlarlo con limites operativos. No revocar `PUBLIC TEMP` en esta fase.

Condicion original:

> si el propietario exige que el rol no pueda crear ni usar objetos temporales, se debe abrir una
> autorizacion C para revocar `TEMP` a `PUBLIC` y evaluar el impacto en la aplicacion y en otros
> roles.

Fuente: `IDENTIDAD_CLIENTES_A114_DECISIONES_SEGURIDAD_METRICAS.md` seccion 3.2;
`IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md` seccion 5.1.

### 3.2 Recomendacion tecnica

Aceptar `TEMP` como riesgo residual controlado con `CONNECTION LIMIT 5`, un solo proceso, pool
dedicado `max_size<=2`, timeouts, `temp_file_limit=128MB` y supervision. No revocar `PUBLIC TEMP`.

### 3.3 Consecuencias

- **Aceptar:** el rol conserva capacidad de crear objetos temporales; el riesgo es operativo
  (disco, memoria, conexiones), no acceso directo a PII por si mismo.
- **Rechazar:** se requiere autorizacion C sobre `PUBLIC`, con impacto en todos los roles y bases.
  No se propone en esta fase.

### 3.4 Evidencia A-11.46

La base descartable revoco `TEMP` a `PUBLIC`, de modo que `CREATE TEMP TABLE` falla. Esa es una
configuracion de prueba mas estricta que D2 y **no demuestra el riesgo residual de produccion** ni
decide D2. Los limites `CONNECTION LIMIT 5` y `temp_file_limit=128MB` si se aplicaron al rol
descartable y se verificaron.

### 3.5 Decision requerida

Aceptar D2 con sus controles, o abrir C si el propietario exige eliminar `TEMP` a `PUBLIC`.

---

## 4. D3 - `business_id`

### 4.1 Texto exacto

> aceptar `business_id` como identificador interno de comercio, no PII de cliente, y concederlo
> solo por columna. Las consultas D y G deben devolver unicamente agregados.

Fuente: `IDENTIDAD_CLIENTES_A114_DECISIONES_SEGURIDAD_METRICAS.md` seccion 3.3;
`IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md` seccion 6.1.

### 4.2 Recomendacion tecnica

Aceptar D3 con `SELECT (business_id)` solo por columna. D y G no devuelven `business_id`; lo usan
para agrupar y devuelven agregados. Si el propietario no acepta el acceso a identificadores
individuales, retirar D y G del alcance del rol o crear una vista/funcion agregada en una fase DDL
separada.

### 4.3 Consecuencias

- **Aceptar:** D y G pueden ejecutarse; el rol puede consultar identificadores individuales de
  comercio, informacion sensible de negocio aunque no sea PII de cliente.
- **Rechazar:** D y G salen del alcance del rol de metricas. La verificacion de duplicados previa a
  010 queda a cargo de un rol autorizado de migraciones.

### 4.4 Evidencia A-11.46

El rol descartable recibio `SELECT (business_id)` y ejecuto D y G con resultados agregados
correctos. Es evidencia de viabilidad tecnica, **no aceptacion de D3 ni autorizacion de grants
productivos**.

### 4.5 Decision requerida

Aceptar D3 con el riesgo de identificadores individuales, o rechazarlo y retirar D/G.

---

## 5. D4 - Pool dedicado y acotado

### 5.1 Texto exacto

> el rol se usa desde un proceso de metricas dedicado, con un pool propio. No se reutiliza el pool
> de la aplicacion ni el DSN de la aplicacion.

Fuente: `IDENTIDAD_CLIENTES_A114_DECISIONES_SEGURIDAD_METRICAS.md` seccion 3.4;
`IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md` seccion 7.1.

### 5.2 Recomendacion tecnica

Un solo proceso, pool dedicado, `min_size=1`, `max_size<=2`, `timeout=5.0s`, `max_idle=60.0s`,
`max_lifetime=300.0s`, `connect_timeout=5`, `CONNECTION LIMIT 5`, reintentos acotados con backoff
solo para errores transitorios, cierre del pool al terminar, DSN sin contrasena embebida y TLS
obligatorio.

### 5.3 Diferencia detectada con la implementacion A-11.45

`database/pg_pool.py` implementa:

- `min_size=0`
- `max_size=2`
- `timeout=5.0`
- `max_idle=300.0`
- `max_lifetime=1800.0`
- `connect_timeout=5`

La funcionalidad de pool dedicado, limite de dos conexiones, timeout y ausencia de fallback esta
demostrada. La diferencia de `min_size`, `max_idle` y `max_lifetime` debe decidirse: aceptar la
variante implementada o alinear el codigo con la recomendacion A-11.15. No se cambio en A-11.46.

### 5.4 Consecuencias

- **Aceptar la variante implementada:** menos conexiones en reposo y reciclaje mas lento; el limite
  de dos conexiones sigue vigente.
- **Alinear con A-11.15:** una conexion en reposo y reciclaje mas agresivo; requiere cambio de
  codigo y pruebas.
- **Rechazar D4:** no hay diseño alternativo aprobado; usar el pool de la aplicacion
  (`max_size=10`) es incompatible con `CONNECTION LIMIT 5`.

### 5.5 Evidencia A-11.46

Se verifico en PostgreSQL 18.7 descartable: pool independiente, `max_size=2`, tercera adquisicion
con `PoolTimeout`, `application_name=turnobot-metrics-ro`, usuario distinto del rol de aplicacion,
transaccion read-only, `idle_in_transaction_session_timeout=1min`, `statement_timeout` no nulo,
cierre limpio, rechazo de DSN identico al de la aplicacion y errores sin secreto.

### 5.6 Decision requerida

Aceptar D4 y decidir explicitamente entre la variante implementada y la recomendacion A-11.15.

---

## 6. D5 - Verificacion PII

### 6.1 Texto exacto

> reemplazar la verificacion literal de A-11.12 por dos fases:
>
> 1. **Fase actual (sin 010):** verificar solo columnas existentes y anadir
>    `external_customer_id` como columna no concedida.
> 2. **Fase posterior a 010:** anadir `customer_id` y `hold_expires_at` a las columnas que deben
>    dar `FALSE`.

Fuente: `IDENTIDAD_CLIENTES_A114_DECISIONES_SEGURIDAD_METRICAS.md` seccion 3.5;
`IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md` seccion 8.1.

### 6.2 Recomendacion tecnica

Aceptar D5. Verificacion en dos fases. En la fase actual, todas las columnas no concedidas deben
dar `FALSE`, incluida `external_customer_id`. `customer_id` y `hold_expires_at` se verifican solo
despues de 010. Reauditar grants y funciones `SECURITY DEFINER` despues de 010/011.

### 6.3 Consecuencias

- **Aceptar:** la verificacion es correcta antes y despues de 010; no falla por columnas
  inexistentes.
- **Rechazar:** se mantiene una verificacion incompleta o una consulta que falla antes de 010.

### 6.4 Evidencia A-11.46

Se verificaron grants por columna: concedidas solo las necesarias para A-G; denegadas `id`,
`customer_name`, `phone`, `customer_email`, `external_customer_id`, `customer_id`,
`hold_expires_at`, `service`, `appointment_end` y `duration`. La salida A-G no contiene valores
PII. La cadena `phone` aparece unicamente como metadato del indice `idx_appointments_phone` en la
metrica E, no como valor de dato. Los valores marcadores de PII sembrados no aparecen en el JSON.

### 6.5 Decision requerida

Aceptar D5 y confirmar que el metadato de nombre de indice no se considera exposicion de PII.

---

## 7. Contradiccion A2

### 7.1 Documentos en conflicto

| Documento | Afirmacion |
|---|---|
| `IDENTIDAD_CLIENTES_A1133_COMMIT_PUSH.md` | `A2 authorized but not executed`; tabla: `A2 AUTORIZADA, pero NO ejecutada` |
| `IDENTIDAD_CLIENTES_A1138_AUDITORIA_FINAL.md` | `A2: AUTORIZADA, NO EJECUTADA` |
| `IDENTIDAD_CLIENTES_A1140_DECISION_API_PUBLICACION.md` | `A2: AUTORIZADA, NO EJECUTADA` |
| `IDENTIDAD_CLIENTES_A1137_CIERRE_PREPUBLICACION.md` | `no autoriza A2 para ejecucion productiva (permanece SIN AUTORIZACION operativa)` |

### 7.2 Lectura coherente propuesta

No se puede afirmar a la vez que A2 esta autorizada para ejecutar y que no tiene autorizacion
operativa. La unica lectura consistente es distinguir:

1. una autorizacion documental o preparatoria registrada en A-11.33, y
2. una autorizacion operativa vigente para ejecutar sobre produccion.

A-11.37 niega expresamente la segunda. Por lo tanto, el estado canonico debe ser:

> **A2 no fue ejecutada. No existe autorizacion operativa vigente para ejecutarla. La referencia de
> A-11.33 a una autorizacion previa no habilita su ejecucion. Cualquier ejecucion requiere una
> autorizacion expresa, nueva y separada del propietario.**

Esta redaccion no ejecuta A2, no crea roles, no modifica permisos y no autoriza migraciones.

### 7.3 Decision requerida

Aprobar la redaccion canonica anterior y corregir las referencias documentales que presenten A2 como
autorizada para ejecutar. No se propone ninguna accion operativa de A2 en A-11.46.

---

## 8. Evidencia de validacion A-11.46

- PostgreSQL descartable `postgres:18`, version real 18.7 (`180007`), puerto local efimero.
- Bases `a1146_admin` y `a1146_empty`; migraciones 001-010 aplicadas, version 10.
- Manifiesto exacto de 10 archivos; SHA 010 correcto; 011/012 excluidas y no aplicadas.
- 33 pruebas de integracion aprobadas (`tests/test_a1146_integration_live.py`), incluyendo C4,
  C5, C8, C12, permisos por columna, fallo parcial real y base vacia.
- El contenedor y las bases son descartables; no son produccion.

---

## 9. Estado de aprobacion

| Elemento | Estado | Aprobacion del propietario |
|---|---|---|
| D1 | Recomendacion cerrada | Pendiente |
| D2 | Recomendacion cerrada | Pendiente |
| D3 | Recomendacion cerrada | Pendiente |
| D4 | Recomendacion cerrada; variante implementada a decidir | Pendiente |
| D5 | Recomendacion cerrada | Pendiente |
| A2 | No ejecutada; sin autorizacion operativa vigente | Pendiente de redaccion canonica |

**Ninguna decision de este documento esta aceptada.** A-11 permanece ABIERTO.
