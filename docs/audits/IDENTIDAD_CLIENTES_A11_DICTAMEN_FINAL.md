# Identidad de Clientes — A-11: Dictamen Final

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Estado de A-11:** **ABIERTO**
**Naturaleza:** dictamen técnico y documental. No ejecuta cambios productivos y no sustituye la
autorización del propietario.

## Dictamen

**`APTO CON CONDICIONES`**

A-11 no está cerrado y **no** se emite `MIGRACIÓN AUTORIZADA POR EL PROPIETARIO` ni
`APTO PARA SOLICITAR AUTORIZACIÓN DE MIGRACIÓN` en este momento. La evidencia permite afirmar que
010 es compatible con PostgreSQL 18 y que el camino operativo es viable, pero faltan condiciones
previas obligatorias: métricas en vivo con el rol dedicado, backup fresco restaurado, ventana
aprobada, aceptación de riesgos residuales y autorizaciones A/B.

---

## 1. Resumen ejecutivo

| Dimensión | Resultado |
|---|---|
| Producción | PostgreSQL **18.7**, base `turnobot`, migraciones 1–9 |
| 010 | No aplicada; 8 tablas de identidad ausentes |
| Compatibilidad 010 / PostgreSQL 18 | **Validada en laboratorio** |
| Duplicados bajo clave 010 | **0 en snapshot** |
| Backup de referencia | Restaurado y verificado; válido para el snapshot |
| Backup de ventana | **Pendiente** |
| Rol `turnobot_metrics_ro` | **No existe** |
| HBA específico y TLS | **Pendiente de autorización B** |
| Pool/DSN dedicado | **Pendiente** |
| Métricas A–G en vivo | **Pendientes** |
| Autorización A/B | **No otorgada** |
| Autorización de 010 | **No otorgada** |
| 011/012 | **Fuera de alcance** |
| Dictamen | **`APTO CON CONDICIONES`** |

La decisión correcta hoy es preparar y autorizar A/B, completar métricas y backup, y recién entonces
solicitar autorización separada para 010.

---

## 2. Alcance y límites

### 2.1 Incluido

- revisión documental de A-11;
- verificación de producción de solo lectura ya documentada;
- validación de PostgreSQL 18.7 en laboratorio;
- restauración de un backup de producción en base aislada;
- verificación de la migración 010, del runner y de los checksums;
- definición de condiciones, ventana, aborto y recuperación.

### 2.2 No incluido

- creación del rol de métricas;
- modificación de `pg_hba.conf` o recarga;
- concesión de permisos;
- ejecución de 010, 011 o 012;
- backup productivo nuevo;
- detención de `turnobot.service` o timers;
- cambios en AWS, S3, IAM, EC2, EBS o red;
- commit, push o despliegue.

### 2.3 Límites de la evidencia

- El snapshot de producción es del **2026-12-10**; los datos pueden haber cambiado.
- No se ejecutaron métricas A–G con el rol dedicado porque el rol no existe.
- No se verificaron en vivo servicios, timers ni carga concurrente real.
- La validación de 10.000 turnos sintéticos se hizo en PostgreSQL 16.15 y no representa producción.
- La compatibilidad con PostgreSQL 18.7 se validó en laboratorio, no en la instancia productiva.
- No se confirmó PITR ni una ventana de recuperación sin pérdida.

---

## 3. Evidencia utilizada y vigencia

| Evidencia | Fecha / entorno | Uso | Vigencia |
|---|---|---|---|
| A-11.13 `A113_PREFLIGHT_METRICAS.md` | 2026-12-11, producción | Versión, esquema, roles, ACL, HBA | **Vigente** |
| A-11.17 `A117_VALIDACION_POSTGRESQL18.md` | Laboratorio PostgreSQL 18.7 | Compatibilidad y rollback de 010 | **Vigente para 010** |
| A-11.18 `A118_METRICAS_RESTORE.md` | Snapshot 2026-12-10, restore PostgreSQL 18.7 | Duplicados, índices, restauración | **Vigente con limitación temporal** |
| A-11.15 A/B | Documental | Rol, grants, HBA, pruebas | **Listo, no autorizado** |
| A-11.10 | Documental | Comportamiento del runner | **Vigente** |
| A-11.19 | Documental | Matriz A/B/C/D y runbook | **Vigente** |
| A-11.6 / A-11.7 | PostgreSQL 16.15 | Locks, timeouts, carga sintética | **Histórico; no usar para versión** |
| A-11.8 | PostgreSQL 16 | Runbook anterior | **Superado por A-11.19** |
| A-11.1 / A-11.2 / A-11.5 | Infraestructura | CPU, EBS, SSM | **Parcial; DB superada por A-11.13** |

**Precedencia:** A-11.13, A-11.17 y A-11.18 prevalecen sobre documentos anteriores cuando hay
contradicción. La tabla completa está en el índice final, sección 7.

---

## 4. Estado actual de producción

| Elemento | Estado observado | Fuente |
|---|---|---|
| Instancia | `i-008fce10e17156007`, `t3.micro`, `us-east-2c` | A-11.1 / A-11.13 |
| Sistema | Ubuntu 26.04 | A-11.13 |
| PostgreSQL | `18.7 (Ubuntu 18.7-0ubuntu0.26.04.1)` | A-11.13 |
| `server_version_num` | `180007` | A-11.13 |
| Base | `turnobot` | A-11.13 |
| Migraciones | 1–9 aplicadas; 10 no aplicada | A-11.13 |
| `schema_migrations` | 9 filas, máximo 9 | A-11.13 / A-11.18 |
| Tablas de identidad | 8 tablas de 010 ausentes | A-11.13 |
| `appointments.customer_id` | Ausente | A-11.13 |
| `appointments.hold_expires_at` | Ausente | A-11.13 |
| Índice de slot | `unique_confirmed_appointment_slot` sobre `(business_id, appointment_date, appointment_time)` con `status='confirmed'` | A-11.13 |
| `turnobot_app` | Existe; `CONNECTION LIMIT 5`; sin `SUPERUSER`/`CREATEDB`/`CREATEROLE` | A-11.13 |
| `turnobot_test` | Existe; `NOLOGIN`; `CONNECTION LIMIT 2` | A-11.13 |
| `turnobot_metrics_ro` | **No existe** | A-11.13 |
| `PUBLIC` en `turnobot` | `CONNECT` y `TEMPORARY`; sin `USAGE` en `public` | A-11.13 |
| RLS / políticas / triggers | Sin RLS, sin políticas, sin triggers | A-11.13 |
| HBA | `local all all peer`; `host all all 127.0.0.1/32 scram-sha-256`; reglas `all/all` para IPv6 | A-11.13 |
| `ssl` | `on` | A-11.13 |
| `password_encryption` | `scram-sha-256` | A-11.13 |
| `max_connections` | 100; 11 sesiones; 2 de `turnobot_app` | A-11.13 |
| Pool por defecto | `max_size=10` | A-11.13 |
| Servicios / timers | **No verificados en vivo en esta evidencia** | Pendiente |

**Conclusión:** producción es PostgreSQL 18.7 y no tiene 010. No hay base para usar gates de
PostgreSQL 16.

---

## 5. Repositorio, runner y migraciones

### 5.1 Repositorio

| Dato | Valor |
|---|---|
| Rama | `feature/customer-identity-schema` |
| HEAD | `295ee593155c6239b4018cee398ded2cb93d12a6` |
| Cambios rastreados | Ninguno |
| Documentos A-11 | No rastreados |
| Commit / push | No realizados |

### 5.2 Runner

- Descubre `*.sql` no recursivo, ordena por prefijo y exige contigüidad `1..N`.
- Calcula SHA-256 del texto UTF-8 normalizado.
- Aplica **todas** las pendientes; no existe `--target-version`.
- Con el repo completo planifica 010, 011 y 012.
- `--migrations-dir` limita el conjunto, pero no valida externamente el directorio.
- `--dry-run` no mantiene lock ni garantiza estabilidad del conjunto.
- Usa una transacción por migración; descarta `BEGIN/COMMIT/ROLLBACK` del archivo.
- Advisory lock `_PG_SCHEMA_BOOTSTRAP_LOCK`, espera máxima 60 s.
- `lock_timeout=5s` y `statement_timeout=30s`.
- 010 tiene hash de runner
  `4df164a74da221478092080249ee4d848233eac446dace35cfe6d5939fd5b556`.

### 5.3 Copia controlada

- `a11-final/migrations_010` contiene 001–010 y coincide con el repositorio.
- Los directorios `a11_runner_*` contienen solo 007–010; no son un conjunto 001–010.
- La DB de laboratorio quedó en versión 9 y sin `public.customers`.
- La DB restaurada quedó en versión 9, 23 turnos, 0 duplicados y 9 índices válidos.

### 5.4 011/012

No están evaluadas, no están autorizadas y no deben incluirse en el directorio de la ventana. Si
010 se ejecuta con el repo completo, el runner intentaría aplicarlas. Esa es una condición de
aborto, no un efecto aceptable.

---

## 6. Validación técnica de 010

### 6.1 Alcance de la migración

010 crea el modelo de identidad de clientes:

- 8 tablas nuevas;
- `customer_id` y `hold_expires_at` en `appointments`;
- índices `idx_appointments_business_customer_date` e `idx_appointments_pending_hold`;
- reemplazo del índice único de slot por una clave con `COALESCE(resource_id,-1)` y estados
  `confirmed` / `pending_verification`;
- columnas de control en `business_settings`.

### 6.2 Evidencia de compatibilidad

- A-11.17 ejecutó la migración y su reversión en PostgreSQL 18.7.
- A-11.18 restauró un backup productivo en PostgreSQL 18.7 y verificó 42 tablas, 23 turnos,
  0 duplicados y 9 índices válidos.
- A-11.6/A-11.7 aportan evidencia de locks y timeouts en PostgreSQL 16.15; no acreditan la versión
  de producción ni reemplazan la prueba en 18.7.

### 6.3 Evidencia de seguridad transaccional

- La migración corre en una transacción.
- Un error antes de `COMMIT` permite `ROLLBACK`.
- Un timeout de sentencia o lock produce error y la transacción no queda confirmada.
- Después de `COMMIT` no existe rollback automático; la recuperación requiere backup/restore o
  intervención manual autorizada.

### 6.4 Lo que no está demostrado

- duración real en producción;
- comportamiento con la carga concurrente real;
- ausencia de duplicados en el momento exacto de la ventana;
- que el backup de ventana sea restaurable;
- que 011/012 no se incluyan por error;
- que el pool dedicado esté correctamente dimensionado.

---

## 7. Seguridad y autorizaciones

### 7.1 Decisiones D1–D5

| ID | Decisión | Estado |
|---|---|---|
| D1 | Mantener `PUBLIC CONNECT`; aislar por HBA con allow + reject y TLS | Aceptada documentalmente |
| D2 | Aceptar `PUBLIC TEMP` como riesgo residual; `temp_file_limit='128MB'` | Aceptada documentalmente |
| D3 | Aceptar `business_id` con control de exposición o retirar consultas D/G | **Pendiente de aceptación final** |
| D4 | Proceso dedicado, pool propio `max_size<=2`, timeouts y `CONNECTION LIMIT 5` | Aceptada documentalmente |
| D5 | PII en dos fases; `external_customer_id` y PII en `FALSE` hasta 010 | Aceptada documentalmente |

### 7.2 Autorizaciones separadas

| Código | Acción | Estado |
|---|---|---|
| A1 | Crear rol `NOLOGIN` | **No autorizada** |
| A2 | Grants y settings | **No autorizada** |
| B | Bloque HBA específico y recarga | **No autorizada** |
| C | Cambios de plataforma (TEMP, RLS, vistas, TLS verify-full) | **No propuesta** |
| D | Reversión de A/B | **No autorizada** |

Orden obligatorio: **A1 → B → A2**. A2 no puede ejecutarse antes de B. Ninguna autorización de A/B
autoriza 010. A-11.15 emitió `LISTO PARA AUTORIZAR A Y B POR SEPARADO`; eso es una recomendación
documental, no una autorización.

### 7.3 Reglas HBA de B

El bloque debe:

- rechazar `local all turnobot_metrics_ro`;
- permitir `hostssl turnobot turnobot_metrics_ro 127.0.0.1/32 scram-sha-256`;
- permitir el equivalente `::1/128`;
- rechazar `hostssl all all ...` y `hostnossl all all ...`;
- insertarse después de `local all postgres peer` y antes de `local all all peer`.

Prohibido: `0.0.0.0/0`, `trust`, `md5`, `peer` para el rol, `host all all`. La conexión usa
`.pgpass`/`PGPASSWORDFILE` con permisos `0600`; no `PGPASSWORD`. `sslmode=require` es el mínimo.

### 7.4 Datos sensibles

- `business_id` es dato de negocio y debe decidirse D3.
- `customer_phone`, `customer_email`, `customer_name`, `external_customer_id` y `notes` son PII.
- `external_customer_id` y PII quedan en `FALSE` en esta fase.
- `customer_id` y `hold_expires_at` solo después de 010.
- No se deben imprimir secretos, `.pgpass`, `.env` ni claves.

---

## 8. Condiciones previas

| ID | Condición | Evidencia de cierre | Responsable |
|---|---|---|---|
| C1 | Corregir o retirar gates PG16; usar PostgreSQL 18.7 | Runbooks y checklist actualizados | Propietario / documentación |
| C2 | Aceptar D1–D5 o elegir alternativas | Registro de decisión | Propietario |
| C3 | Autorizar y ejecutar A1 → B → A2 | Autorizaciones y pruebas | Propietario / operador |
| C4 | Implementar pool/DSN dedicado | Configuración y prueba de conexión | Operación |
| C5 | Obtener métricas A–G con rol dedicado | Resultados y pruebas negativas | Operación |
| C6 | Crear backup fresco y restaurarlo | SHA256, `pg_restore -l`, restore aislado | Operación |
| C7 | Aprobar ventana, umbrales y aborto | Documento firmado | Propietario |
| C8 | Ejecutar solo 010 con directorio 001–010 | Dry-run, plan y post-verificación | Propietario autoriza / operador ejecuta |
| C9 | Verificar post-010 y conservar backup | Checklist post-migración | Operación |
| C10 | Aceptar riesgos residuales | Registro escrito | Propietario |
| C11 | Revalidar estado vivo inmediatamente antes | Preflight de ventana | Operación |
| C12 | Tratar 011/012 como fases separadas | Plan y autorización propios | Propietario |

Sin C1–C7 no se solicita autorización de 010. Sin C8–C10 no se cierra A-11.

---

## 9. Backup, ventana y operación

### 9.1 Backup previo

Antes de la ventana:

1. verificar que no haya backup, `autovacuum` ni `pg_dump` en curso;
2. tomar un backup nuevo de `turnobot`;
3. calcular SHA256 y conservar un sidecar;
4. ejecutar `pg_restore -l` para validar el archivo;
5. restaurar en una base aislada y verificar versión, tablas, turnos y duplicados;
6. conservar el backup y no borrar versiones anteriores;
7. registrar ruta, tamaño, fecha y checksum.

Sin restore aislado no hay autorización para la ventana.

### 9.2 Ventana propuesta

1. confirmar versión PostgreSQL **18.7 / 18.x**;
2. confirmar `max(version)=9` y 010 ausente;
3. confirmar 0 duplicados bajo la clave 010;
4. detener `turnobot.service`;
5. detener timers/automatizaciones de escritura;
6. confirmar que no hay escritores ni sesiones de la app;
7. ejecutar dry-run con directorio 001–010; el plan debe mostrar **solo 010**;
8. ejecutar 010 con el runner;
9. verificar `schema_migrations=10`;
10. verificar tablas, columnas, índices y duplicados;
11. ejecutar `/health`;
12. reactivar servicio y timers;
13. observar logs y errores;
14. conservar backup y evidencia.

Si el servicio no puede detenerse, la ventana no debe ejecutarse sin una decisión explícita del
propietario y un análisis de concurrencia.

### 9.3 Umbrales propuestos

| Momento | Umbral | Acción |
|---|---|---|
| Preflight | Versión distinta de 18.7/18.x | Abortar |
| Preflight | `max(version) != 9` o 010 ya aplicada | Abortar |
| Preflight | Duplicados > 0 | Abortar |
| Preflight | Backup sin restore aislado | Abortar |
| Preflight | Escritores activos | Abortar |
| Ejecución | `lock_timeout` 5 s | Abortar |
| Ejecución | `statement_timeout` 30 s | Abortar |
| Ejecución | SQLSTATE `55P03`, `57014`, `40P01`, `53100`, `53200`, `53300` | Abortar |
| Ejecución | Plan incluye 011/012 | Abortar |
| Ejecución | Error de conexión o autenticación | Abortar |
| Ejecución | Memoria/swap o disco crítico | Abortar |
| Post | `schema_migrations != 10` | Abortar y recuperar |
| Post | Tablas/columnas/índices faltantes | Abortar y recuperar |
| Post | Duplicados > 0 | Abortar y recuperar |
| Post | `/health` falla | Abortar y recuperar |

Los valores numéricos finales de duración, memoria y disco deben ser aprobados por el propietario.
La autoridad de aborto debe ser una persona identificada, no el agente.

---

## 10. Criterios de aborto y recuperación

### 10.1 Abortar antes de ejecutar

- no hay backup fresco restaurado;
- no hay autorización A/B o de 010;
- el rol no existe o no tiene los privilegios previstos;
- el HBA no tiene el bloque específico o conserva reglas inseguras;
- el pool dedicado no está configurado;
- hay duplicados bajo la clave 010;
- hay escritores o timers activos;
- la versión no es 18.7/18.x;
- el dry-run no muestra solo 010;
- el disco, memoria o swap están fuera de umbral;
- hay errores de conexión o autenticación.

### 10.2 Abortar durante la ejecución

- lock wait mayor a 5 s;
- sentencia mayor a 30 s;
- error SQL o pérdida de conexión;
- plan inesperado o migración distinta de 010;
- fallo de salud del servicio;
- agotamiento de disco, memoria o conexiones.

### 10.3 Recuperación

- Antes de `COMMIT`: `ROLLBACK` y restaurar el estado del servicio.
- Después de `COMMIT`: no existe rollback automático. Recuperar desde backup verificado o aplicar
  una intervención manual autorizada.
- No ejecutar DDL manual “correctiva” ni `ROLLBACK` después de `COMMIT`.
- No borrar el backup ni los logs.
- Documentar hora, SQLSTATE, mensaje, estado de la transacción y acciones.
- Comunicar el resultado al propietario antes de reintentar.

---

## 11. Riesgos residuales y contradicciones

### 11.1 Riesgos residuales

| Riesgo | Impacto | Mitigación / condición |
|---|---|---|
| IAM `AdministratorAccess` en `turnobot-operator` | Alto privilegio | Aceptación del propietario; no exponer credenciales |
| EBS sin cifrar | Exposición en reposo | Aceptación o cifrado fuera de alcance |
| `t3.micro` con ~1 GiB | Presión de memoria/swap | Umbrales y aborto |
| `PUBLIC CONNECT` / `TEMPORARY` | Otras bases y TEMP | HBA específico; aceptar D1/D2 o C |
| Sin RLS | Aislamiento solo por aplicación | Aceptar o fase C |
| `sslmode=require` | No valida identidad del servidor | Aceptar o `verify-full` en C |
| PII en tablas | Exposición si se conceden columnas | D5; no conceder PII |
| Backup de un solo día | RPO mayor | Backup fresco antes de ventana |
| Sin PITR confirmado | Recuperación limitada | Confirmar o aceptar RPO |
| Sin carga concurrente real | Duración y locks inciertos | Preflight y ventana |
| 011/012 en el repo | El runner las aplicaría | Directorio 001–010 y dry-run |

### 11.2 Contradicciones documentales

| # | Contradicción | Resolución |
|---|---|---|
| 1 | A-11.6/A-11.8 indican PostgreSQL 16 y abortan si no es 16 | **Superado:** producción y objetivo son 18.7/18.x |
| 2 | A-11.4 propone staging PostgreSQL 16 | **Superado:** usar 18.7 |
| 3 | A-11.18 dice que no se usó SQL administrativo con `turnobot-operator` | **Superado en método por A-11.13**, que usó SQL de catálogo de solo lectura vía SSM como `postgres` |
| 4 | A-11.1/A-11.5 indican PostgreSQL no verificable o métricas pendientes | **Superado para catálogo por A-11.13**; métricas de datos siguen pendientes |
| 5 | 42 tablas/23 turnos vs 48 tablas/10.000 turnos | No es contradicción: snapshot productivo vs laboratorio sintético |

**Acción obligatoria:** no ejecutar los runbooks antiguos literalmente. A-11.19 es el runbook
vigente. Cualquier copia local de A-11.6/A-11.8 debe corregirse o descartarse antes de la ventana.

---

## 12. Checklist de cierre

| ID | Condición | Estado |
|---|---|---|
| C1 | Gates y runbooks en PostgreSQL 18.7 | Pendiente |
| C2 | D1–D5 aceptadas | Pendiente |
| C3 | A1 → B → A2 ejecutadas | Pendiente |
| C4 | Pool/DSN dedicado | Pendiente |
| C5 | Métricas A–G en vivo | Pendiente |
| C6 | Backup fresco restaurado | Pendiente |
| C7 | Ventana/umbrales aprobados | Pendiente |
| C8 | 010 ejecutada solo con 001–010 | Pendiente |
| C9 | Post-010 verificado | Pendiente |
| C10 | Riesgos residuales aceptados | Pendiente |
| C11 | Revalidación pre-ventana | Pendiente |
| C12 | 011/012 separadas | Pendiente |

**Cambio de dictamen:** solo cuando C1–C7 estén cerradas y A/B estén autorizadas y verificadas podrá
emitirse `APTO PARA SOLICITAR AUTORIZACIÓN DE MIGRACIÓN`. La autorización de 010 es una decisión
separada del propietario. El agente no puede autoautorizarse ni ejecutar 010 por este dictamen.

---

## 13. Decisión del propietario

| Autorización | Estado | Fecha / observación |
|---|---|---|
| A1: crear rol `NOLOGIN` | **NO OTORGADA** | |
| B: HBA específico y recarga | **NO OTORGADA** | |
| A2: grants y settings | **NO OTORGADA** | |
| 010: migración de identidad | **NO OTORGADA** | |
| 011/012 | **NO OTORGADAS** | Fuera de alcance |
| C: cambios de plataforma | **NO PROPUESTA** | Requiere diseño separado |
| D: reversión A/B | **NO OTORGADA** | Solo si se ejecuta A/B |

**Firma del propietario:** ____________________

**Fecha:** ____________________

**Decisión:** ____________________________________________________________

**Declaración final:** A-11 permanece **ABIERTO**. El dictamen `APTO CON CONDICIONES` no autoriza
ninguna operación productiva. La migración 010 solo puede ejecutarse después de completar C1–C7 y
de recibir autorización explícita, separada e informada del propietario.
