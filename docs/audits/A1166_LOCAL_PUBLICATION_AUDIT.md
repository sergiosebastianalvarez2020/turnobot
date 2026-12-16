# A-11.66 — Auditoría de archivos locales pendientes de publicación en GitHub

> **⚠️ Advertencia de contexto histórico**
>
> Este informe refleja el estado del repositorio a fecha **14 de diciembre de 2026**. Los estados, ramas y SHA descritos corresponden a ese momento y pueden no reflejar el estado actual del repositorio. Posteriormente, los cambios de **PR #61** y **PR #62** se integraron en `main`. El SHA actual de `main` es **`a5e1fca34304930311322a25eb0bf399d224b959`**. Este documento se conserva como evidencia histórica; no debe usarse para validar el estado actual del código.

- Fecha de auditoría: 2026-12-14
- Alcance: lectura/diagnóstico (sin modificaciones de archivos existentes, sin git add/commit/push/merge/reset/clean/checkout)
- Repositorio local: `[RUTA_REPOSITORIO_LOCAL]`
- Remoto: `https://github.com/[USUARIO]/[REPO].git`

## 1. Estado de Git local y remoto

| Ítem | Valor |
|---|---|
| Rama actual | `feature/customer-identity-schema` |
| HEAD | `b5b70ff37f3e0dbb0d13f8985c9b9d7182aa9963` |
| Mensaje HEAD | `ci: allow A-11.46 live integration module skip when disposable PG env is absent` |
| Tracking de rama actual | `origin/feature/customer-identity-schema` (misma punta: `b5b70ff`, sin ahead/behind respecto de esa rama remota) |
| `origin/main` (remoto) | `8348629` (`feat(A-11): identidad de clientes (010) + métricas aisladas + ventana 001–010 (#61)`) |
| Relación local vs `origin/main` | Local está **detrás 1 commit** de `origin/main` (el merge PR #61) y **adelante 29 commits** (historia lineal de la feature ya incorporada en `origin/main` como squash/merge commit). No hay diff de contenido de archivos rastreados entre `HEAD` y `origin/main` (`git diff --name-only` vacío en ambos sentidos); la divergencia es de historia, no de contenido rastreado. |
| Commits locales no publicados en `origin/main` (historia) | 29 commits (`acaaed0`..`b5b70ff`, cadena A-11 identidad/métricas) — ya representados en `origin/main` por `8348629` (#61). |
| Commits remotos no incorporados localmente | 1 (`8348629` en `origin/main`). |
| Cambios staged | Ninguno. |
| Cambios tracked modificados/eliminados | Ninguno. |
| Archivos untracked (no ignorados por `.gitignore`) | 30 entradas (26 archivos + 2 directorios con contenido + 2 PDFs de 0 bytes en subdir). |
| Archivos ignorados relevantes presentes | `.env` (75 B, ignorado), `venv/` (ignorado, gran árbol), `.gitignore` rastreado. |

### Ramas locales (resumen)
`main` (local, behind 1 de `origin/main`), `feature/customer-identity-schema` (actual), más ramas de fix/refactor/ops/whatsapp-test (varias behind `origin/main`). No se detectaron ramas locales con trabajo rastreado no reflejado en remoto aparte de la divergencia histórica de la rama actual ya explicada.

### Conclusión de etapa 1
No hay modificaciones rastreadas pendientes. La "pendiente de publicación" real se concentra en **archivos untracked locales** (manuales/scripts/artifacts de diagnóstico/lab). La rama actual no debe publicarse tal cual por historia divergente ya mergeada en `main` (riesgo de duplicar commits).

## 2. Inventario completo (archivos locales pendientes / untracked)

Total examinado (entradas untracked no ignoradas): **30**. Total de archivos dentro de directorios untracked: 31 (`.a1158_lab`: 20 archivos SQL/manifest; `docs/manuales`: 11 archivos).

| Archivo | Estado | Tamaño | Fecha mod. | Propósito / Funcionalidad | Existe en GitHub | Diff vs remoto | Dependencias | Riesgos |
|---|---|---:|---|---|---|---|---|---|
| `.a1158_lab/window/001_initial_schema.sql` | untracked (no ignorado) | 23493 B | 2026-12-14 00:23 | Snapshot SQL esquema base (ventana lab A-11.58) | No | N/A | Parte del set window 001-010 / MANIFEST | Bajo técnico; contiene nombres de columnas sensibles (password_hash/token_hash) como esquema, no secretos |
| `.a1158_lab/window/002_notification_retry_policy.sql` | untracked | 254 B | 2026-12-14 00:23 | Snapshot migración 002 | No | N/A | Set window | Esquema, sin secretos |
| `.a1158_lab/window/003_business_domains.sql` | untracked | 1684 B | 2026-12-14 00:23 | Snapshot migración 003 | No | N/A | Set window | Esquema (verification_token_hash) |
| `.a1158_lab/window/004_business_visual_identity.sql` | untracked | 444 B | 2026-12-14 00:23 | Snapshot migración 004 | No | N/A | Set window | Bajo |
| `.a1158_lab/window/005_platform_ai_providers.sql` | untracked | 930 B | 2026-12-14 00:23 | Snapshot migración 005 | No | N/A | Set window | Esquema (api_key_encrypted columna) — no valor |
| `.a1158_lab/window/006_ai_encryption_key_version.sql` | untracked | 435 B | 2026-12-14 00:23 | Snapshot migración 006 | No | N/A | Set window | Bajo |
| `.a1158_lab/window/007_whatsapp_foundation.sql` | untracked | 3560 B | 2026-12-14 00:23 | Snapshot migración 007 | No | N/A | Set window | Esquema (access_token_encrypted columna) |
| `.a1158_lab/window/008_whatsapp_embedded_signup.sql` | untracked | 2384 B | 2026-12-14 00:23 | Snapshot migración 008 | No | N/A | Set window | Bajo |
| `.a1158_lab/window/009_whatsapp_phase3.sql` | untracked | 4482 B | 2026-12-14 00:23 | Snapshot migración 009 | No | N/A | Set window | Esquema (endpoint_token/flow_token_hash) |
| `.a1158_lab/window/010_customer_identity.sql` | untracked | 12393 B | 2026-12-14 00:23 | Snapshot migración 010 identidad clientes | No | N/A | Set window; relacionado con migraciones publicadas | Bajo (esquema) |
| `.a1158_lab/window/MANIFEST.json` | untracked | 2178 B | 2026-12-14 00:23 | Manifiesto de ventana lab | No | N/A | Set window | Bajo |
| `.a1158_lab/window9/001_initial_schema.sql` | untracked | 23493 B | 2026-09-28 23:21 | Snapshot anterior (window9) | No | N/A | Set window9 | Obsoleto/redundante vs window |
| `.a1158_lab/window9/002_notification_retry_policy.sql` | untracked | 254 B | 2026-10-26 14:17 | Snapshot anterior | No | N/A | Set window9 | Obsoleto/redundante |
| `.a1158_lab/window9/003_business_domains.sql` | untracked | 1684 B | 2026-11-03 14:05 | Snapshot anterior | No | N/A | Set window9 | Obsoleto/redundante |
| `.a1158_lab/window9/004_business_visual_identity.sql` | untracked | 444 B | 2026-11-13 17:44 | Snapshot anterior | No | N/A | Set window9 | Obsoleto/redundante |
| `.a1158_lab/window9/005_platform_ai_providers.sql` | untracked | 930 B | 2026-11-23 23:45 | Snapshot anterior | No | N/A | Set window9 | Obsoleto/redundante |
| `.a1158_lab/window9/006_ai_encryption_key_version.sql` | untracked | 435 B | 2026-11-23 23:45 | Snapshot anterior | No | N/A | Set window9 | Obsoleto/redundante |
| `.a1158_lab/window9/007_whatsapp_foundation.sql` | untracked | 3560 B | 2026-12-08 19:46 | Snapshot anterior | No | N/A | Set window9 | Obsoleto/redundante |
| `.a1158_lab/window9/008_whatsapp_embedded_signup.sql` | untracked | 2384 B | 2026-12-08 19:46 | Snapshot anterior | No | N/A | Set window9 | Obsoleto/redundante |
| `.a1158_lab/window9/009_whatsapp_phase3.sql` | untracked | 4482 B | 2026-12-08 19:46 | Snapshot anterior | No | N/A | Set window9 | Obsoleto/redundante (sin 010) |
| `MANUAL_COMERCIOS.md` | untracked | 4312 B | 2026-12-09 23:08 | Borrador preliminar manual comercios (raíz) | No | N/A | Supersedido por `docs/manuales/*` | Redundante/desactualizado respecto de docs/manuales |
| `manual_preliminar.md` | untracked | 1507 B | 2026-12-09 21:56 | Borrador preliminar manual | No | N/A | Ninguna | Redundante/borrador |
| `manual_contenido.txt` | untracked | 15 B | 2026-12-09 22:23 | Placeholder de contenido | No | N/A | Ninguna | Artefacto temporal |
| `plan_preparacion_visual.md` | untracked | 249 B | 2026-12-09 21:49 | Nota de plan capturas | No | N/A | Relacionado a manuales | Borrador incompleto |
| `build_manual.bat` | untracked | 88 B | 2026-12-09 22:22 | Script local build manual (Windows) | No | N/A | Requiere python/entorno local | Local; ruta/uso ad-hoc |
| `build_manual.py` | untracked | 26 B | 2026-12-09 23:02 | Stub script build manual | No | N/A | Incompleto | Incompleto/no útil |
| `create_manual.py` | untracked | 314 B | 2026-12-09 23:02 | Script local generación manual | No | N/A | Incompleto | Incompleto/borrador |
| `write_manual.py` | untracked | 0 B | 2026-12-09 23:03 | Stub vacío | No | N/A | Ninguna | Vacío, sin valor |
| `write_capturas.py` | untracked | 5788 B | 2026-12-09 20:47 | Script local para generar doc capturas | No | N/A | Genera docs/manuales | Herramienta local puntual |
| `write_faq.py` | untracked | 16212 B | 2026-12-09 19:04 | Script local para generar FAQ | No | N/A | Genera docs/manuales | Herramienta local puntual |
| `docs/analyze_guide.py` | untracked | 1475 B | 2026-12-14 01:29 | Script local análisis guía | No | N/A | docs/manuales | Herramienta local puntual |
| `docs/escribir_guia.py` | untracked | 3914 B | 2026-12-14 00:36 | Script local escritura guía | No | N/A | docs/manuales | Herramienta local puntual |
| `docs/recrear_guia.py` | untracked | 5303 B | 2026-12-14 00:24 | Script local recreación guía | No | N/A | docs/manuales | Herramienta local puntual |
| `docs/manuales/CAPTURAS_NECESARIAS.md` | untracked | 4259 B | 2026-12-09 19:00 | Checklist capturas para manual comercios | No | N/A | GUIA/MAPA/FAQ | Revisar PII en capturas futuras (doc en sí OK) |
| `docs/manuales/FAQ_COMERCIOS.md` | untracked | 7455 B | 2026-12-09 19:08 | FAQ comercios | No | N/A | GUIA | Contenido a validar contra producto |
| `docs/manuales/GUIA_INICIO_COMERCIOS.md` | untracked | 8965 B | 2026-12-14 14:06 | Guía inicio comercios (versión actual local) | No | N/A | CAPTURAS/FAQ/MAPA | Validar exactitud funcional antes de publicar |
| `docs/manuales/GUIA_INICIO_COMERCIOS_BACKUP.md` | untracked | 3 B | 2026-12-14 00:30 | Backup residual (3 bytes) | No | N/A | Ninguna | Residual/sin valor |
| `docs/manuales/MAPA_FUNCIONAL_ADMIN_COMERCIOS.md` | untracked | 6587 B | 2026-12-09 18:57 | Mapa funcional admin comercios | No | N/A | GUIA | Validar contra rutas reales |
| `docs/manuales/entregables/GUIA_RAPIDA.html` | untracked | 3284 B | 2026-12-10 00:30 | Entregable HTML generado | No | N/A | Fuente MD | Artefacto generado; mantener fuente |
| `docs/manuales/entregables/GUIA_RAPIDA_COMERCIOS.pdf` | untracked | 0 B | 2026-12-09 23:26 | PDF generado (vacío) | No | N/A | Fuente MD | Archivo vacío/corrupto |
| `docs/manuales/entregables/INFORME_CONSISTENCIA.md` | untracked | 11681 B | 2026-12-10 01:26 | Informe consistencia manuales | No | N/A | docs/manuales | Útil internamente; revisar antes de publicar |
| `docs/manuales/entregables/MANUAL_COMPLETO.html` | untracked | 7186 B | 2026-12-10 00:28 | Entregable HTML generado | No | N/A | Fuente MD | Artefacto generado |
| `docs/manuales/entregables/MANUAL_COMPLETO_COMERCIOS.pdf` | untracked | 0 B | 2026-12-09 23:25 | PDF generado (vacío) | No | N/A | Fuente MD | Archivo vacío/corrupto |
| `config_test.py` | untracked | 429 B | 2026-12-10 01:40 | Script local que imprime config de test (lee env) | No | N/A | application.config | Imprime presencia de campos sensibles de config (hash/password) a stdout; no contiene secretos pero riesgo operativo |
| `init_test.py` | untracked | 294 B | 2026-12-09 22:11 | Script local init BD test | No | N/A | application/database | Uso local; no producción |
| `run_test.py` | untracked | 808 B | 2026-12-09 22:09 | Script local arranque/test | No | N/A | application/database | Uso local |
| `iniciar_test.bat` | untracked | 92 B | 2026-12-10 01:42 | BAT arranque test; fija `ADMIN_PASSWORD_HASH=testhash123` | No | N/A | run_app.py | Contiene valor placeholder tipo credencial (test); no publicar |
| `dashboard_check.txt` | untracked | 3898 B | 2026-12-10 02:12 | Salida/notes de check dashboard | No | N/A | Ninguna | Artefacto diagnóstico |
| `filelist.txt` | untracked | 0 B | 2026-12-09 18:50 | Archivo vacío | No | N/A | Ninguna | Sin valor |
| `ssm_git_commands.json` | untracked | 207 B | 2026-12-09 00:47 | Payload JSON comandos SSM (git) | No | N/A | Operación SSM | Operativo local; no sensible pero no aporta al repo |
| `ssm_git_config.json` | untracked | 79 B | 2026-12-09 00:41 | Payload SSM | No | N/A | Operación SSM | Operativo local |
| `ssm_git_config2.json` | untracked | 97 B | 2026-12-09 00:45 | Payload SSM | No | N/A | Operación SSM | Operativo local |
| `ssm_git_simple.json` | untracked | 162 B | 2026-12-09 00:40 | Payload SSM | No | N/A | Operación SSM | Operativo local |
| `ssm_logs.json` | untracked | 139 B | 2026-12-09 00:48 | Payload SSM logs | No | N/A | Operación SSM | Operativo local |

**Nota:** `venv/` existe localmente y está ignorado por `.gitignore` (confirmado con `git check-ignore`); no se considera publicable ni se lista como pendiente. `.env` existe localmente e ignorado (no untracked pendiente).

## 3. Auditoría de seguridad (archivos candidatos)

Método: escaneo de patrones (`password/secret/api_key/token/AKIA/BEGIN PRIVATE/postgresql://|postgres://|smtp_pass/GEMINI/WHATSAPP_TOKEN/AWS_SECRET/aws_access_key/client_secret/Bearer`) sobre archivos untracked no binarios; revisión manual de archivos de riesgo (config_test, iniciar_test, ssm_*.json, init/run_test). No se exponen valores completos.

| Archivo | Hallazgo | Clasificación seguridad | Motivo |
|---|---|---|---|
| `.a1158_lab/window/*.sql`, `.a1158_lab/window9/*.sql` | Coincidencias de patrón en **nombres de columnas** (`password_hash`, `token_hash`, `api_key_encrypted`, `access_token_encrypted`, etc.) | Sin secreto expuesto | Esquema SQL (DDL), no valores. Revisado: no hay DSN, ni claves, ni datos reales. |
| `config_test.py` | Imprime nombres/valores de variables de config (`ADMIN_PASSWORD_HASH`, `ADMIN_PASSWORD`) leídos del entorno | Riesgo operativo (bajo-medio) | No contiene secretos hardcodeados; el script puede volcar secretos si se ejecuta en entorno real. No publicar. |
| `iniciar_test.bat` | Contiene `ADMIN_PASSWORD_HASH=testhash123` (placeholder de prueba) | Bloqueado por higiene de credenciales | Aunque parece placeholder, es un patrón de credencial en script; no debe publicarse. |
| `ssm_*.json` (5 archivos) | Comandos operativos (git/journalctl/tail) con rutas de servidor `/home/ubuntu/turnobot` | Sensible operativo (bajo) | Sin credenciales/tokens, pero expone detalle operativo interno; mantener local. |
| `dashboard_check.txt` | Salida de error PowerShell local | Sin secreto | Artefacto diagnóstico local. |
| Docs/manuales (`*.md`, `*.html`) | Sin coincidencias de secretos | OK | Contenido documental. Verificar que futuras capturas no incluyan PII. |
| PDFs en `docs/manuales/entregables/` | Binarios 0 bytes | Sin secreto (vacíos) | No publicar (vacíos/corruptos). |
| Scripts `write_*.py`, `docs/*guia*.py`, `build/create_manual.*` | Sin secretos detectados | OK | Herramientas locales; revisar antes de publicar. |
| `.env` (ignorado, no untracked) | Presente localmente | BLOQUEADO (ya protegido por .gitignore) | No está en candidatos de publicación; debe permanecer ignorado. |

**Hallazgos bloqueantes de publicación:** `iniciar_test.bat` (patrón de hash de contraseña hardcodeado), `config_test.py` (volcado de config sensible por stdout). **Ningún secreto real fue extraído ni reproducido en este informe.**

## 4. Evaluación técnica

- **Compatibilidad arquitectura/stack:** No hay cambios de código rastreado pendientes. Los scripts untracked son utilidades locales ad-hoc, no integradas al paquete Flask ni al entrypoint.
- **PostgreSQL 18.7 / SQLite / Python 3.12 / Flask:** Sin impacto (no hay cambios en código de app/tests/migraciones rastreadas).
- **Migraciones:** Los SQL en `.a1158_lab/` son snapshots/lab; las migraciones oficiales están en `migrations/` y `migrations_pg/` (ya rastreadas/publicadas en historial de la feature). No mover snapshots lab a migraciones.
- **Seguridad multi-tenant / auth / identidad clientes:** Sin cambios de código. Riesgo sería publicar scripts que imprimen config auth (`config_test.py`) o fijan hash (`iniciar_test.bat`).
- **WhatsApp:** Sin cambios.
- **Métricas:** Sin cambios rastreados.
- **CI/CD, SonarCloud, Ruff, MyPy:** Ningún archivo untracked está wired a CI. Agregar `.a1158_lab/` o scripts sueltos podría generar ruido; no recomendado.
- **Dependencias:** Los docs/manuales dependen de validación funcional/manual (capturas reales faltantes; PDFs vacíos). Scripts `write_*.py`/`docs/*guia*.py` son generadores puntuales, no parte del build.
- **Estado de A-11.45+ / feature actual:** La feature A-11 (identidad clientes + métricas) ya fue mergeada a `origin/main` como PR #61 (`8348629`). La rama local tiene la misma base de contenido pero historia paralela (29 commits). No hay trabajo A-11.45+ nuevo rastreado pendiente de publicar; solo artefactos locales.

## 5. Clasificación final

| Archivo | Clasificación | Motivo |
|---|---|---|
| `.a1158_lab/window/*` (11 archivos) | D. MANTENER LOCAL | Artefactos de laboratorio A-11.58; no son migraciones oficiales; útil localmente. |
| `.a1158_lab/window9/*` (9 archivos) | F. OBSOLETO O REDUNDANTE | Snapshot anterior incompleto; redundante con window/. |
| `MANUAL_COMERCIOS.md` | F. OBSOLETO O REDUNDANTE | Borrador raíz supersedido por `docs/manuales/`. |
| `manual_preliminar.md` | F. OBSOLETO O REDUNDANTE | Borrador preliminar. |
| `manual_contenido.txt` | F. OBSOLETO O REDUNDANTE | Placeholder 15 bytes. |
| `plan_preparacion_visual.md` | D. MANTENER LOCAL | Nota de trabajo local incompleta. |
| `build_manual.bat` | D. MANTENER LOCAL | Script local Windows ad-hoc. |
| `build_manual.py` | F. OBSOLETO O REDUNDANTE | Stub incompleto (26 B). |
| `create_manual.py` | F. OBSOLETO O REDUNDANTE | Borrador/incompleto. |
| `write_manual.py` | F. OBSOLETO O REDUNDANTE | Vacío. |
| `write_capturas.py` | D. MANTENER LOCAL | Generador puntual; no integrado. |
| `write_faq.py` | D. MANTENER LOCAL | Generador puntual; no integrado. |
| `docs/analyze_guide.py` | D. MANTENER LOCAL | Herramienta puntual de análisis. |
| `docs/escribir_guia.py` | D. MANTENER LOCAL | Herramienta puntual. |
| `docs/recrear_guia.py` | D. MANTENER LOCAL | Herramienta puntual. |
| `docs/manuales/CAPTURAS_NECESARIAS.md` | C. REQUIERE CORRECCIONES | Útil, pero depende de capturas reales/anonimizadas; validar antes de publicar. |
| `docs/manuales/FAQ_COMERCIOS.md` | C. REQUIERE CORRECCIONES | Requiere validación funcional contra producto actual. |
| `docs/manuales/GUIA_INICIO_COMERCIOS.md` | C. REQUIERE CORRECCIONES | Requiere validación funcional/capturas; versión activa pero no auditada para publicación. |
| `docs/manuales/GUIA_INICIO_COMERCIOS_BACKUP.md` | F. OBSOLETO O REDUNDANTE | Backup residual de 3 bytes. |
| `docs/manuales/MAPA_FUNCIONAL_ADMIN_COMERCIOS.md` | C. REQUIERE CORRECCIONES | Requiere validación contra rutas/roles reales. |
| `docs/manuales/entregables/GUIA_RAPIDA.html` | D. MANTENER LOCAL | Artefacto generado; publicar solo fuente MD si aplica. |
| `docs/manuales/entregables/GUIA_RAPIDA_COMERCIOS.pdf` | F. OBSOLETO O REDUNDANTE | PDF vacío (0 B). |
| `docs/manuales/entregables/INFORME_CONSISTENCIA.md` | D. MANTENER LOCAL | Informe interno de consistencia; decidir si aporta al repo público. |
| `docs/manuales/entregables/MANUAL_COMPLETO.html` | D. MANTENER LOCAL | Artefacto generado. |
| `docs/manuales/entregables/MANUAL_COMPLETO_COMERCIOS.pdf` | F. OBSOLETO O REDUNDANTE | PDF vacío (0 B). |
| `config_test.py` | E. BLOQUEADO POR SEGURIDAD | Imprime campos sensibles de config (hash/password) a stdout. |
| `init_test.py` | D. MANTENER LOCAL | Script de prueba local; no endurecido para repo. |
| `run_test.py` | D. MANTENER LOCAL | Script de prueba local. |
| `iniciar_test.bat` | E. BLOQUEADO POR SEGURIDAD | Contiene `ADMIN_PASSWORD_HASH` hardcodeado (placeholder). |
| `dashboard_check.txt` | D. MANTENER LOCAL | Artefacto diagnóstico. |
| `filelist.txt` | F. OBSOLETO O REDUNDANTE | Vacío. |
| `ssm_git_commands.json` | D. MANTENER LOCAL | Payload operativo SSM. |
| `ssm_git_config.json` | D. MANTENER LOCAL | Payload operativo SSM. |
| `ssm_git_config2.json` | D. MANTENER LOCAL | Payload operativo SSM. |
| `ssm_git_simple.json` | D. MANTENER LOCAL | Payload operativo SSM. |
| `ssm_logs.json` | D. MANTENER LOCAL | Payload operativo SSM. |

## 6. Análisis de publicación (propuesta, sin ejecutar)

No hay conjunto listo para publicar sin acción previa. Propuesta por lotes si se autoriza más adelante:

1. **No publicar (bloqueados):** `config_test.py`, `iniciar_test.bat` — eliminar de candidatos; mantener locales o reescribir sin exposición de secretos antes de considerar.
2. **No publicar (local/operativo/lab):** `.a1158_lab/*`, `ssm_*.json`, `dashboard_check.txt`, `plan_preparacion_visual.md`, scripts generadores sueltos, HTML/PDF generados.
3. **Candidatos documentales (requieren corrección/validación):** `docs/manuales/GUIA_INICIO_COMERCIOS.md`, `MAPA_FUNCIONAL_ADMIN_COMERCIOS.md`, `FAQ_COMERCIOS.md`, `CAPTURAS_NECESARIAS.md` — publicar solo juntos tras validar contra producto real, agregar capturas anonimizadas, y decidir si los entregables HTML/PDF se regeneran. No mezclar con código.
4. **Limpieza local (fuera de git, decisión del usuario):** vacíos/redundantes (`filelist.txt`, `write_manual.py`, PDFs 0B, backup 3B, borradores raíz) — preservar por ahora (no borrar).

**Dependencias críticas:** los 4 MD de `docs/manuales/` se referencian entre sí; publicar como conjunto. Los HTML/PDF dependen de esos MD. Los `.a1158_lab/window` dependen del contexto A-11.58 (no migraciones oficiales). Ningún archivo no rastreado depende de código rastreado no publicado (el código A-11 ya está en `origin/main`).

## 7. Comandos sugeridos para una futura publicación (NO ejecutar ahora)

Solo tras autorización expresa y correcciones:
```powershell
# 1) Sincronizar vista de main (no descartar trabajo local)
git fetch origin
# 2) Crear rama limpia desde origin/main para docs validados
git switch -c docs/manuales-comercios origin/main
# 3) Agregar SOLO archivos aprobados (ejemplo)
git add docs/manuales/GUIA_INICIO_COMERCIOS.md docs/manuales/MAPA_FUNCIONAL_ADMIN_COMERCIOS.md docs/manuales/FAQ_COMERCIOS.md docs/manuales/CAPTURAS_NECESARIAS.md
git commit -m "docs: agregar manuales de inicio para comercios"
git push -u origin docs/manuales-comercios
```
No incluir `.a1158_lab/`, `ssm_*`, `config_test.py`, `iniciar_test.bat`, `venv/`, `.env`, PDFs vacíos ni borradores.

## 8. Verificaciones necesarias antes de push

- Confirmar que no hay secretos/PII en diff (`git diff --staged` + escaneo).
- Validar contenido de manuales contra comportamiento real (rutas, roles, flujos).
- Regenerar PDFs/HTML si se van a publicar (los actuales PDF están vacíos).
- Ejecutar lint/format sobre scripts solo si se decide publicarlos; para docs no aplica.
- Validación integral por GitHub Actions (Linux) para cualquier cambio de código; para docs-only, al menos CI verde en PR.
- Confirmar rama base correcta (`origin/main`) y no publicar la historia divergente de `feature/customer-identity-schema`.

## 9. Dictamen

**DICTAMEN: APTO CON OBSERVACIONES (sin publicación inmediata).**

- Archivos publicables con seguridad **ahora mismo**: **0** (sin corrección/decisión previa).
- Candidatos publicables tras validación: **4** (`docs/manuales/GUIA_INICIO_COMERCIOS.md`, `FAQ_COMERCIOS.md`, `MAPA_FUNCIONAL_ADMIN_COMERCIOS.md`, `CAPTURAS_NECESARIAS.md`).
- Mantener locales (operativos/lab/generados): **18**.
- Obsoletos/redundantes (preservados, no borrar): **10**.
- Bloqueados por seguridad/higiene: **2** (`config_test.py`, `iniciar_test.bat`).

**Funcionalidades locales no disponibles en remoto:** no se detectan funcionalidades de código rastreado pendientes; lo pendiente es documentación de manuales para comercios (borrador) y artefactos locales de lab/diagnóstico. La funcionalidad A-11 ya está en `origin/main` (PR #61).

**Riesgo principal:** publicar por error scripts con manejo de credenciales o artefactos operativos SSM; y/o publicar la rama feature con historia divergente ya mergeada.
