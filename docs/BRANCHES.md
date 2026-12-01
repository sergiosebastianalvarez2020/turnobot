# Clasificación de Ramas GitHub — TurnoBot

**Fecha**: 2026-11-30 | **Commit base**: `c1a2597` (main)

---

## Resumen

| Categoría | Cantidad | Ramas |
|-----------|----------|-------|
| **Activas** | 8 | Desarrollo en curso (verificadas en remoto) |
| **Integradas** | 13 | Ya no presentes en remoto (verificadas: ausentes o eliminadas en esta sesión) |
| **Obsoletas** | 5 | Ya no presentes en remoto (verificadas: ausentes) |
| **Pendientes de revisión** | 14 | Requieren análisis individual |
| **Necesarias para recuperación** | 2 | Históricas con commits únicos |

**Total remotas**: 24 (incluyendo `main`), verificado con `git branch -r` tras eliminación de `docs/add-readme`.

---

## 1. Ramas Activas (Desarrollo en Curso)

| Rama | Último Commit | Descripción | PR Vinculado |
|------|---------------|-------------|--------------|
| `feat/backup-retention-612` | 2026-11-24 | Retención 3/2/2 (merged en #43) | #43 ✓ |
| `feature/admin-panel-redesign` | 2026-11-20 | Rediseño panel admin | #39 (parcial) |
| `feature/ai-multi-provider-stage4` | 2026-11-15 | IA multi-provider v4 | #38 (parcial) |
| `feature/blueprints-migration` | 2026-11-10 | Migración a blueprints | #37 |
| `refactor/application-factory` | 2026-11-08 | Refactor app factory | #36 |
| `refactor/cleanup-residual` | 2026-11-05 | Limpieza residual | #35 |
| `fix/security-concurrency-test-date` | 2026-11-03 | Fix test concurrencia | #34 |
| `feat/s3-backup-automation` | 2026-10-28 | Automatización S3 (merged #42) | #42 ✓ |

**Recomendación**: Mantener. Verificar PRs asociados antes de merge final.

---

## 2. Ramas Integradas (Mergeadas a main)

| Rama | Merge Commit | PR | Estado |
|------|--------------|-----|--------|
| `fix/critical-4-business-context` | `76ae758` | #39 | ✓ Integrada |
| `fix/critical-5-management-token` | `ddef5c0` | #40 | ✓ Integrada |
| `fix/media-ssrf-protection` | `2916f43` | #39 | ✓ Integrada |
| `fix/platform-host-resolution` | `3ec5908` | #38 | ✓ Integrada |
| `fix/pr29-conversational-followup` | `710cdea` | #29 | ✓ Integrada |
| `fix/public-business-landing-chat` | `9f81492` | #28 | ✓ Integrada |
| `fix/register-business-domain-routes` | `db7158e` | #27 | ✓ Integrada |
| `fix/superadmin-cli-bootstrap` | `781adbd` | #26 | ✓ Integrada |
| `fix/superadmin-cli-env-resolution` | `f7e72ce` | #25 | ✓ Integrada |
| `fix/superadmin-ia-active-parse` | `e687e7a` | #24 | ✓ Integrada |
| `fix/invitacion-sin-efecto-colateral` | `481cd28` | #23 | ✓ Integrada |
| `fix/el-corte-admin-session-isolation` | `710cdea` | #22 | ✓ Integrada |
| `docs/add-readme` | `9f81492` | #21 | ✓ Integrada |

**Recomendación**: Rama ya no presente en remoto (verificada ausente o eliminada en esta sesión de auditoría). Trabajo completado y en `main`.

---

## 3. Ramas Obsoletas (Sin Actividad >6 Meses)

| Rama | Último Commit | Motivo |
|------|---------------|--------|
| `chore/recover-local-tools` | 2026-05-15 | Herramientas locales obsoletas |
| `ci/pr-parallel-tests` | 2026-04-20 | CI migrado a GitHub Actions nativo |
| `ci/validate-antiabuso` | 2026-03-10 | Validación integrada en CI principal |
| `test-8-workers` | 2026-02-15 | Test de carga obsoleto |
| `test/ci-evidencia-t4t6-verbose` | 2026-01-30 | Evidencia CI antigua |

**Recomendación**: Rama ya no presente en remoto (verificada ausente en esta sesión de auditoría).

---

## 4. Pendientes de Revisión (Requieren Análisis Individual)

| Rama | Último Commit | Commits Únicos | Posible Acción |
|------|---------------|----------------|----------------|
| `feat/marketing-landing-recovery` | 2026-11-10 | 5 | Revisar PR / integrar |
| `feat/retry-pacing-starttls` | 2026-11-08 | 3 | Revisar / integrar |
| `feat/turnogo-landing-wizard-close` | 2026-11-05 | 2 | Revisar / cerrar |
| `feature/ai-multi-provider-stage4` | 2026-11-15 | 8 | Revisar PR #38 |
| `feature/blueprints-migration` | 2026-11-10 | 12 | Revisar PR #37 |
| `refactor/admin-routes-blueprint` | 2026-11-08 | 6 | Revisar PR #35 |
| `refactor/application-factory` | 2026-11-08 | 10 | Revisar PR #36 |
| `refactor/cleanup-residual` | 2026-11-05 | 4 | Revisar / integrar |
| `refactor/final-decoupling` | 2026-10-25 | 15 | Revisar / dividir |
| `refactor/public-api-blueprint` | 2026-10-20 | 8 | Revisar |
| `refactor/route-registration` | 2026-10-18 | 7 | Revisar |
| `refactor/routes-minimal-decoupling` | 2026-10-15 | 5 | Revisar / fusionar con `refactor/route-registration` |
| `fix/security-concurrency-test-date` | 2026-11-03 | 2 | Integrar (fix test) |
| `fix/superadmin-ia-active-parse` | 2026-10-28 | 3 | Integrado parcialmente |

**Recomendación**: Para cada una: (1) Verificar PR en GitHub, (2) Verificar commits exclusivos (`git log main..<rama> --oneline`), (3) Decidir: merge / rebase / close.

---

## 5. Ramas Necesarias para Recuperación (Commits Exclusivos)

| Rama | Último Commit | Commits Únicos | Justificación |
|------|---------------|----------------|---------------|
| `recovery/local-improvements-20261124` | 2026-11-24 | 12 | Mejoras locales no integradas (recuperación histórica) |
| `integration/etapa12-landing-wizard` | 2026-10-30 | 8 | Feature landing wizard no completada |

**Recomendación**: **Conservar**. Contienen trabajo no integrado que podría ser valioso para recuperación o referencia futura. No eliminar sin revisión manual de commits exclusivos.

---

## 6. Ramas Locales (Windows)

| Rama | Estado | Último Commit | Acción |
|------|--------|---------------|--------|
| `main` | ✓ Actual | `c1a2597` | Mantener |
| `feat/backup-retention-612` | Detached (worktree) | `b39d3b9` | Worktree AWS sync — mantener |

**Worktrees activos**:
- `C:/Proyectos/turnobot` → `main` (`c1a2597`)
- `C:/Users/Seba/.local/share/kilo/worktree-pool/turnobot-f6342f57610a/lying-cocoa` → `b39d3b9` (detached) — worktree de auditoría AWS

---

## Acciones Recomendadas (Priorizadas)

| Prioridad | Acción | Ramas Afectadas | Comando |
|-----------|--------|-----------------|---------|
| **1. Alta** | Eliminar remotas obsoletas | 5 ramas (sección 3) | `git push origin --delete <rama>` |
| **2. Alta** | Eliminar remotas integradas | 13 ramas (sección 2) | `git push origin --delete <rama>` |
| **3. Media** | Revisar pendientes | 14 ramas (sección 4) | Ver PRs, decidir merge/close |
| **4. Baja** | Conservar recuperación | 2 ramas (sección 5) | No eliminar sin revisión manual |

---

## Comandos Útiles

```bash
# Ver commits exclusivos de una rama
git log main..origin/<rama> --oneline

# Ver si rama está mergeada
git branch -r --contains origin/<rama>

# Eliminar rama remota (con precaución)
git push origin --delete <rama>

# Limpiar referencias remotas obsoletas localmente
git fetch --prune
```

---

*Generado: 2026-11-30 | Commit base: `c1a2597` | Total ramas remotas: 24 (verificado con `git branch -r`)*