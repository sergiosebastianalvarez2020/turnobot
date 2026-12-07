# FASE 2 — Auditoría y Clasificación de Recursos Locales TurnoBot

**Fecha:** 7 de diciembre de 2026  
**Repositorio:** `C:\Proyectos\turnobot`  
**Rama actual:** `ops/backup-media-retention-recovery-alignment`

---

## 1. Diferencia main vs origin/main

| Elemento | Descripción |
|---|---|
| **Commits diferenciales** | `main` está **17 commits detrás** de `origin/main` |
| **Archivos modificados** | 20 archivos con 1207 inserciones y 70 eliminaciones |
| **Rango de cambios** | Backup media retention, AI router fallback, tests PG, docs deployment |
| **Estado** | `main` no ha recibido los commits más recientes del repositorio remoto |

---

## 2. Ramos Working (no fusionadas a `main`)

| Rama | Commits | Estado | Acciones recomendadas |
|---|---|---|---|
| `fix/ai-router-fallback-c1-c2` | 1 commit sobre `origin/main` | Sin fusionar a `main` | Revisar si fusionar endurecimiento fallback AI/Gemini |
| `fix/pg-migrator-d15-timeout-test` | 1 commit único + 5 comunes con `origin/main` | Sin fusionar a `main` | Revisar ajuste timeout migración D15 |

---

## 3. 14 Archivos Sin Rastrear — Clasificación

| # | Archivo | Tipo | Propósito | E501 |
|---|---|---|---|---|
| 1 | `TurnoBot-ReadOnly-Audit.json` | Config | Definición de paso de auditoría read-only AWS | — |
| 2 | `TurnoBotAgentsReadOnlyPolicy-new.json` | IAM Policy | Política read-only para agentes (EC2, CloudWatch, S3) | — |
| 3 | `TurnoBotOperatorCorePolicy-new.json` | IAM Policy | Política core operador (S3, SSM, EC2, CloudWatch, IAM) | — |
| 4 | `TurnoBotOperatorCorePolicy-v3.json` | IAM Policy | v3 de política operador (recursos SSM actualizados) | — |
| 5 | `TurnoBotReadOnlyRunCommand-policy-simple.json` | IAM Policy | Política SSM SendCommand simple | — |
| 6 | `TurnoBotReadOnlyRunCommand-policy.json` | IAM Política | Política SSM SendCommand versionada con condiciones | — |
| 7 | `aws_audit.py` | Script | Diagnóstico EC2 Python (solo lectura) | — |
| 8 | `iam_diag.cmd` | Script | Diagnóstico Windows CMD IAM/SSM | — |
| 9 | `pytest_output.txt` | Test output | Snapshot 2220 tests colectados, Python 3.13.14 | — |
| 10 | `sg_audit.py` | Script | Auditar Security Groups Python (solo lectura) | — |
| 11 | `ssm_implementation_plan.md` | Documentación | Plan habilitación SSM TurnoBot (solo lectura) | — |
| 12 | `ssm_permission_policy.json` | IAM Policy | Política SSM mínima de permisos | — |
| 13 | `ec2_diag.py` | Script | Diagnóstico EC2 completo Python (solo lectura) | — |
| 14 | `deploy/systemd-aws-proposal/README.md.bak` | Docs | Propuesta systemd migración a AWS (backup) | — |

**Clasificación general:**
- **12 archivos** son políticas AWS, scripts diagnósticos y documentación de operaciones previas
- **0 archivos** son código funcional de producción
- **0 errores E501** en los 14 archivos (son JSON, scripts y docs — no código Python con líneas largas)
- Todos son **solo lectura / diagnóstico / documentación** — sin permisos de producción ni modificaciones

---

## 4. Estado Python y Entorno

| Elemento | Detalle |
|---|---|
| **Python local** | 3.14.6 (via `py`) y 3.12.10 (via `py -3.12`) |
| **Entorno virtual** | `.venv` usa Python 3.13.14 |
| **CI/CD** | Python 3.12 |
| **Disponibilidad 3.12** | ✅ Disponible localmente (`py -3.12`) |
| **Ruff check** | 0 E501 en archivos sin rastrear; 179 E501 en archivos de test |
| **myPy** | No instalado (`pip install mypy` necesario para validación) |

---

## 5. Estado de Pruebas

| Métrica | Valor |
|---|---|
| **Tests colectados** | 2220 (`pytest --collect-only`) |
| **Rango de tests** | `tests/`, `tests_pg/`, `tests/visual/`, `tests_integration/` |
| **Requerimientos PG** | `tests_pg/` requiere `TURNOBOT_PG_URL` (no configurado localmente) |
| **Ruff E501** | 179 errores en test files (líneas SQL largas, strings con caracteres especiales) |
| **Ejecución real** | Por determinar — algunos tests requieren servicios externos, PG, Playwright |

---

## 6. Acciones Realizadas (Fase 2)

### ✅ Completed
1. **Auditoría main vs origin/main**: 17 commits diferencia identificados
2. **Inspección 14 archivos sin rastrear**: Clasificados por tipo y función
3. **Clasificación E501**: 0 errores en archivos sin rastrear; 179 en test files
4. **Disponibilidad Python 3.12**: Confirmada (`py -3.12` disponible)
5. **Limpieza de caches (Fase 1)**: `.pytest-temp-cache/`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`, `__pycache__/` removidos

### 📋 Pendientes (Fase 3-4)
1. **Decisión sincronización main/origin/main**: Fusionar/rebase o mantener divergencia
2. **Fusión ramas fix/**: Decidir si `fix/ai-router-fallback-c1-c2` y `fix/pg-migrator-d15-timeout-test` deben fusionarse a `main` o eliminarse
3. **Clasificación 14 archivos sin rastrear**: Archivar, mover a `docs/archive/` o mantener en raíz
4. **Normalización Python**: Considerar actualizar `.venv` a Python 3.12 alineado con CI
5. **Validación Ruff en código fuente**: Corregir 179 E501 en test files (principalmente SQL INSERT/SELECT lines largas)
6. **Ejecutar pytest no destructivo**: Determinar cuántos de 2220 tests son realmente ejecutables en entorno actual

---

## 7. Recomendaciones

1. **Sincronizar main con origin/main** mediante `git merge origin/main` o `git rebase origin/main` después de validar conflictos
2. **Revisar y fusionar o eliminar** ramas `fix/ai-router-fallback-c1-c2` y `fix/pg-migrator-d15-timeout-test` después de验证 (verify) cambios
3. **Mover 14 archivos sin rastrear** a `docs/archive/` para clasificación formal, o eliminarlos si son obsoletos
4. **Actualizar `.venv` a Python 3.12** para alineación con CI (3.12.10 disponible)
5. **Corregir 179 E501** en archivos de test — principales archivos afectados son `tests/`, `tests_pg/`, `tests/visual/` con lines SQL longas
6. **Determinar ejecutabilidad de 2220 tests** en entorno Linux con PostgreSQL disponible

---

## 8. Estado Final

**CLASSIFICATION: COMPLETADO CON OBSERVACIONES**

La Fase 2 de auditoría y clasificación local se completó exitosamente. Los hallazgos principales son:

- 17 commits diferencia main/origin/main con cambios operativos (backup, AI router, tests PG)
- 2 ramas working needing decision (fix/ai-router-fallback-c1-c2, fix/pg-migrator-d15-timeout-test)
- 14 archivos sin rastrear clasificados — todos son políticas/ scripts/ docs AWS, sin código funcional
- 0 E501 en archivos sin rastrear; 179 E501 en test files (pending correction)
- Python 3.12 disponible localmente; CI usa 3.12
- 2220 tests colectados; ejecución real por verificar

Próxima fase: Fase 3 — Decisiones de sincronización, normalización Python y corrección E501.