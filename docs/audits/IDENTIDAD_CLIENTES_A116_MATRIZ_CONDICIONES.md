# Identidad de Clientes — A-11.16: Matriz de Condiciones

**Fecha:** 2026-12-11
**Rama:** `feature/customer-identity-schema`
**HEAD:** `295ee593155c6239b4018cee398ded2cb93d12a6`
**Estado de A-11:** ABIERTO
**Dictamen asociado:** `docs/audits/IDENTIDAD_CLIENTES_A11_DICTAMEN_FINAL.md` (APTO CON CONDICIONES)

**Naturaleza:** documento de análisis, preparación y documentación. No ejecuta cambios productivos, no crea el rol de métricas, no modifica `pg_hba.conf`, no aplica migraciones, no modifica infraestructura AWS y no hace commit ni push.

---

## 1. Propósito

Extraer del dictamen final de A-11 todas las condiciones que impiden cerrar A-11 y clasificarlas en la matriz definitiva de fase A, para preparar posteriormente las autorizaciones independientes A1, B y A2, y la futura autorización de la migración 010.

Fuentes utilizadas íntegramente:

- `docs/audits/IDENTIDAD_CLIENTES_A11_DICTAMEN_FINAL.md` (§8 condiciones previas, §12 checklist de cierre, §13 decisiones del propietario)
- `docs/audits/IDENTIDAD_CLIENTES_A11_INDICE_EVIDENCIAS_FINAL.md` (§5 matriz de requisitos, §8 evidencia pendiente)
- `docs/audits/IDENTIDAD_CLIENTES_A115_DECISIONES_CERRADAS.md` (§9 cuadro de cierre, §14 separación A/B/C/D)
- `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_A_RO_METRICAS.md` (división A1/A2)
- `docs/audits/IDENTIDAD_CLIENTES_A115_AUTORIZACION_B_PG_HBA.md` (bloque HBA y recarga)
- `docs/audits/IDENTIDAD_CLIENTES_A112_PROCEDIMIENTO_RO_CORREGIDO.md` (procedimiento base corregido)
- `docs/audits/IDENTIDAD_CLIENTES_A113_PREFLIGHT_METRICAS.md` (evidencia de producción vigente)
- `docs/audits/IDENTIDAD_CLIENTES_A114_DECISIONES_SEGURIDAD_METRICAS.md` (D1–D5 y matriz de autorizaciones)

---

## 2. Condiciones del dictamen final

Tabla extraída de §8 y §12 del dictamen final, con clasificación según la matriz de fase A.

| ID | Condición | Evidencia actual | Estado | Riesgo | Acción necesaria | Tipo de autorización | Responsable | Evidencia necesaria para considerar cumplida |
|---|---|---|---|---|---|---|---|---|
| C1 | Corregir o retirar gates PG16; usar PostgreSQL 18.7 | Runbooks y checklist antiguos indican PostgreSQL 16; A-11.13 verifica 18.7 | PENDIENTE DE VERIFICACIÓN | Alto | Actualizar runbooks y checklist a PostgreSQL 18.7; no usar gates de 16 | Documentación / propietario | Runbooks corregidos a 18.7; checklist vigente |
| C2 | Aceptar D1–D5 o elegir alternativas | D1–D5 cerradas documentalmente en A-11.15; aceptación del propietario pendiente | REQUIERE AUTORIZACIÓN | Medio/Alto | Registro de decisión firmado por el propietario | Propietario | Registro escrito de aceptación de D1–D5 |
| C3 | Autorizar y ejecutar A1 → B → A2 | A1, B, A2 no otorgadas (dictamen §13) | REQUIERE AUTORIZACIÓN | Alto | Autorizaciones separadas del propietario; ejecución en orden | Propietario / operador | A1, B y A2 autorizadas, ejecutadas y verificadas |
| C4 | Implementar pool/DSN dedicado | Pool por defecto `max_size=10` supera `CONNECTION LIMIT 5`; no hay `TURNOBOT_METRICS_PG_URL` | PENDIENTE DE VERIFICACIÓN | Alto operativa | Implementar pool dedicado `max_size<=2`, un proceso, DSN seguro | Operación | Pool dedicado verificado; `.pgpass` `0600` fuera del repo |
| C5 | Obtener métricas A–G con rol dedicado | Rol no existe; métricas en vivo pendientes | REQUIERE AUTORIZACIÓN | Medio | Ejecutar A–G con rol de solo lectura tras A1 → B → A2 | Operación | Resultados A–G; pruebas negativas en aislado |
| C6 | Crear backup fresco y restaurarlo | Snapshot 2026-12-10 de ≈1 día; no es backup de ventana | PENDIENTE DE VERIFICACIÓN | Alto | Backup nuevo, SHA256, `pg_restore -l`, restore aislado | Operación | SHA256, `pg_restore` exit 0, restore aislado verificado |
| C7 | Aprobar ventana, umbrales y aborto | Umbrales propuestos en A-11.19; falta aprobación del propietario | REQUIERE AUTORIZACIÓN | Alto | Documento firmado por el propietario con ventana, umbrales y autoridad de aborto | Propietario | Documento firmado; autoridad de aborto identificada |
| C8 | Ejecutar solo 010 con directorio 001–010 | Runner aplica todas las pendientes; repo completo incluye 011/012 | REQUIERE AUTORIZACIÓN | Alto | Directorio controlado 001–010; dry-run muestra solo 010 | Propietario autoriza / operador ejecuta | Plan con solo 010; ejecución verificada |
| C9 | Verificar post-010 y conservar backup | 010 no aplicada; post-migración pendiente | PENDIENTE DE VERIFICACIÓN | Alto | Checklist post-migración; conservar backup | Operación | `schema_migrations=10`; tablas, columnas, índices, duplicados, `/health` |
| C10 | Aceptar riesgos residuales | 14 riesgos residuales en A-11.15 §13 | REQUIERE AUTORIZACIÓN | Medio | Registro escrito de aceptación | Propietario | Registro escrito de aceptación de riesgos residuales |
| C11 | Revalidar estado vivo inmediatamente antes | Servicios y timers no verificados en vivo en esta evidencia | PENDIENTE DE VERIFICACIÓN | Medio | Preflight de ventana; `systemctl status`, timers, sesiones activas | Operación | Preflight aprobado; sin escritores ni timers activos |
| C12 | Tratar 011/012 como fases separadas | 011/012 fuera de alcance; no evaluadas ni autorizadas | PENDIENTE DE VERIFICACIÓN | Medio | Plan y autorización propios para 011/012 | Propietario | 011/012 excluidas del directorio de la ventana |

**Regla de cierre del dictamen:** sin C1–C7 no se solicita autorización de 010. Sin C8–C10 no se cierra A-11.

---

## 3. Matriz de condiciones — resumen por clasificación

### COMPLETADA

Ninguna condición está marcada como completada. Todas las condiciones del dictamen requieren acción del propietario, verificación o autorización.

### PENDIENTE DE VERIFICACIÓN

- C1: gates y runbooks en PostgreSQL 18.7
- C4: pool/DSN dedicado
- C6: backup fresco restaurado
- C11: revalidación pre-ventana
- C12: 011/012 tratadas como fases separadas

### REQUIERE AUTORIZACIÓN

- C2: aceptación de D1–D5
- C3: ejecución de A1 → B → A2
- C5: métricas A–G con rol dedicado
- C7: ventana, umbrales y autoridad de aborto
- C8: ejecución de 010 con directorio 001–010
- C10: aceptación de riesgos residuales

### BLOQUEANTE

Ninguna condición es un bloqueante absoluto en esta fase. Los bloqueos de decisión son: autorizaciones A/B y autorización de 010. No hay bloqueo para trabajo documental o de laboratorio aislado.

### RIESGO RESIDUAL ACEPTABLE CON APROBACIÓN

- D1: `PUBLIC CONNECT` mantenido; aislamiento por HBA (B obligatoria)
- D2: `PUBLIC TEMP` aceptado con controles (pool, timeouts, `temp_file_limit`)
- D3: `business_id` como identificador interno (control obligatorio; retirar D/G si no se acepta)
- TLS `sslmode=require` sin `verify-full` (riesgo de identidad del servidor)
- Sin PITR confirmado (RPO mayor)

---

## 4. Condiciones cerradas vs pendientes

### Condiciones cerradas (documentalmente, sin aceptación del propietario)

- D1–D5: recomendaciones técnicas cerradas en A-11.15
- Autorizaciones A y B: listas para autorizar, no otorgadas
- Migración 010: compatible validada en laboratorio PostgreSQL 18.7
- Backup de referencia: restaurado y verificado (snapshot 2026-12-10)

### Condiciones pendientes

Todas las C1–C12 del dictamen. Ninguna está cerrada con aceptación del propietario ni ejecución verificada.

---

## 5. Riesgos y contradicciones relevantes para la matriz

| # | Riesgo / contradicción | Resolución en la matriz |
|---|---|---|
| 1 | A-11.6/A-11.8 indican PostgreSQL 16 | Superado: C1 exige corrección a 18.7; A-11.13 prevalece |
| 2 | A-11.4 propone staging PostgreSQL 16 | Superado: usar 18.7 (C1) |
| 3 | `PUBLIC CONNECT` permite otras bases si B falla | Riesgo residual aceptable con aprobación de B (D1) |
| 4 | `PUBLIC TEMP` permite objetos temporales | Riesgo residual aceptado con controles operativos (D2) |
| 5 | `business_id` visible individualmente | Control obligatorio; retirar D/G si no se acepta (D3) |
| 6 | 011/012 en el repositorio | Tratadas como fases separadas (C12); directorio 001–010 |
| 7 | `pg_default_acl` afecta a `turnobot_app` | No afecta al rol de métricas; reauditar periódicamente |

---

## 6. Dictamen de la matriz

La matriz de condiciones está completa y coherente con el dictamen final de A-11. No se reabren asuntos con evidencia suficiente y vigente. Todas las condiciones pendientes requieren decisión o autorización del propietario antes de avanzar a A1, B o A2.

**A-11 permanece ABIERTO.** Este documento no autoriza ninguna operación productiva.

**No se realizaron cambios productivos.** Archivo no rastreado.

---

**Estado de Git:** archivo nuevo no rastreado `docs/audits/IDENTIDAD_CLIENTES_A116_MATRIZ_CONDICIONES.md`.
