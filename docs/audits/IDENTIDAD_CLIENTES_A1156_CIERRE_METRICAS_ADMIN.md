# A-11.56 — Cierre técnico del circuito administrativo de métricas

**Fecha:** 2026-12-13  
**Rama:** `feature/customer-identity-schema`  
**HEAD base observado:** `ef458a2d374da66f40f31517cdbb248bcc3eea11`  
**Dictamen:** **BLOQUEADO para habilitar datos globales. A-11 permanece ABIERTO.**

## Hallazgo que determina el dictamen

La arquitectura aprobada en A-11.51 (Opción C) autoriza al rol `turnobot_metrics_admin_ro` a leer únicamente vistas agregadas, con propietario dedicado `NOLOGIN`; prohíbe acceso directo del rol a tablas base. El documento A-11.53 recomienda N=5 pero dice explícitamente que no está aprobado definitivamente. La prueba exploratoria con datos sintéticos del ejecutor A–G mostró que las métricas por estado y mes pueden revelar conteos exactos de 1.

Por ello, la primera implementación experimental de esta etapa —que concedía SELECT por columnas de tablas base y exponía A–G— no es arquitectura válida y no se considera aprobada. Se retiró esa ruta de datos: un superadmin con sesión de plataforma vigente recibe HTTP 503 genérico y `Cache-Control: no-store`; no se abre el pool ni se ejecuta consulta. El instalador SQL es fail-closed y aborta con una excepción explícita. No se codificó N=5 ni otra política por decisión propia.

**Decisión concreta pendiente del propietario:** aprobar expresamente la exposición de grupos pequeños, o definir umbral y regla de supresión complementaria; luego aprobar las vistas agregadas globales (incluyendo dimensiones y medidas) bajo ese criterio. Hasta entonces no se puede crear un instalador admin efectivo ni habilitar la ruta.

## Estado C1–C12

| ID | Estado | Evidencia / límite |
|---|---|---|
| C1 — PostgreSQL 18.7 en gates/runbooks | PENDIENTE | Se identificó el laboratorio propio PG 18.7; no se cambia la política general de gates ni se ejecuta suite integral. |
| C2 — D1–D5 | RESUELTO para arquitectura | Se conserva la Opción C aprobada en A-11.51; no se reabre ni se interpreta como aceptación de riesgos operativos adicionales. |
| C3 — A1→B→A2 | BLOQUEADO | A2 no se ejecuta en esta tarea. |
| C4 — pool y DSN admin separados | IMPLEMENTADO, no habilitado | `database/pg_pool.py` mantiene DSN/rol/pool admin dedicados y prohíbe reutilización con los circuitos conocidos. El endpoint no los consume mientras está bloqueado. |
| C5 — métricas globales por rol dedicado | BLOQUEADO | Falta la capa aprobada de vistas agregadas y política de supresión. No se acepta la prueba exploratoria de acceso directo a tablas como evidencia de cumplimiento. |
| C6 — backup fresco/restaurado | PENDIENTE | No se operó sobre backup real, producción ni AWS. |
| C7 — ventana, umbrales y aborto | PENDIENTE | Requiere aprobación operativa independiente. |
| C8 — ejecutar solo 010 | BLOQUEADO | No se ejecutó 010 ni otra migración. |
| C9 — post-010 y conservar backup | BLOQUEADO | No hubo 010. |
| C10 — aceptar riesgos residuales | PENDIENTE | En especial, falta la decisión sobre inferencia por grupos pequeños. |
| C11 — preflight de ventana | BLOQUEADO | Requiere entorno operativo fuera del alcance local. |
| C12 — 011/012 como etapas separadas | RESUELTO en el alcance | Se mantuvieron fuera de esta etapa; no se ejecutaron. |

## Cambios de A-11.56

- `database/pg_pool.py`: circuito de pool/DSN administrativo dedicado y separación frente al circuito comercial.
- `routes/superadmin.py`, `routes/register_superadmin.py`: ruta superadmin registrada con autenticación de plataforma; fail-closed hasta aprobar agregados y supresión.
- `scripts/provision_metrics_admin_ro.sql`: guard fail-fast; no crea roles ni concede privilegios base.
- `scripts/provision_metrics_business_ro.sql`: valida ausencia de membresías de rol para mantener separación comercial.
- `tests/test_metrics_admin.py`: valida aislamiento DSN/pools, sesión plataforma, rechazo de sesiones revocadas, cierre del endpoint y guard del instalador.

Se preservaron los cambios preexistentes ajenos; el workspace ya contenía numerosos archivos modificados y untracked antes de esta tarea. No se hizo staging ni commit.

## Validación
- Pruebas relacionadas focalizadas: **63 passed, 6 skipped, 0 failed** (`test_metrics_admin.py`, `test_metrics_pool.py`, `test_metrics_ro.py`, `test_metrics_business_pg.py`). Los seis skips requieren `TURNOBOT_A11554_PG_URL`; no son skips de pruebas admin.
- Ruff check: **OK** para `database/pg_pool.py`, `routes/superadmin.py`, `routes/register_superadmin.py`, `tests/test_metrics_admin.py`. Ruff format check: **OK**, 4 archivos. MyPy explicito: **OK**, 4 archivos; solo notas `annotation-unchecked` preexistentes en `services/visual_identity.py` y `services/ai.py`.
- `git diff --check`: **OK** para archivos modificados de A-11.56.
- Suite integral y GitHub Actions: no ejecutados para A-11.56. La referencia CI anterior no valida estos cambios.
- Limpieza: verificados ID, label, montaje y puerto de los recursos descartables. Eliminados `turnobot-a1156-admin-pg-20261213` y `turnobot-a1156-admin-data-20261213`; la inspeccion posterior confirmo su ausencia. `turnobot-pg-isolated` conservo ID `5ddc3e1e9201af289fa4e00729df978c4d31f7ed2eb7e2e81f5b50f2ef355ad5`, activo en puerto 55432.
- AWS, producción, credenciales persistentes, migraciones, A2, commit, push, merge y deploy: no ejecutados.

## Cierre

La ruta administrativa permanece cerrada y el instalador impide accidentalmente conceder acceso a tablas base. Para completar la función hacen falta la decisión del propietario sobre pequeños grupos y un diseño/implementación de vistas globales que cumpla A-11.51. Después corresponderá validar desde cero e idempotencia en PostgreSQL descartable, más pruebas y CI según las reglas del proyecto.

**A-11.56 queda BLOQUEADO respecto de la exposición de métricas y A-11 sigue ABIERTO.**
