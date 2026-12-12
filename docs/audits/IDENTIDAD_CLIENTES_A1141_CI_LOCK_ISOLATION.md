# Identidad de Clientes — A-11.41: Corrección del fallo de concurrencia en CI

Fecha: 2026-12-12
Rama: `feature/customer-identity-schema`
SHA base: `418d71ad7cbf02e16496725a9bc58ad056a47422` (`fix(identity): resolve SonarCloud findings A-11.38`)
PR: #61 (OPEN, sin merge)
Ejecución CI fallida analizada: `48929747661` — https://github.com/sergiosebastianalvarez2020/turnobot/actions/runs/48929747661 (jobs: test (3.12) failure, visual-tests success, sonarqube_analysis skipped)

Naturaleza: corrección exclusivamente de aislamiento de tests. Sin commit, sin push, sin merge, sin despliegue, sin AWS, sin producción, sin migraciones, sin A2.

## 1. Estado inicial del repositorio

- Ruta: `C:\Proyectos\turnobot`; rama `feature/customer-identity-schema`.
- HEAD local y remoto verificados idénticos: `418d71ad7cbf02e16496725a9bc58ad056a47422` (`git ls-remote`).
- Working tree trackeado limpio; solo los 41 archivos sin rastrear preexistentes de otras líneas (Guía, SSM, utilidades e informes históricos), intactos y no tocados.
- Leídos íntegramente `scripts/backup_retention.py` (1561 líneas) y `tests/test_backup_retention.py` (2804 líneas).

## 2. Diagnóstico del fallo CI

Resultados de la ejecución 48929747661 según contexto de la fase: 2411 aprobadas, 1 fallida, 2 omitidas, 35 subtests. Fallo único:

`tests/test_backup_retention.py::test_apply_rejects_unsafe_names[state/turnobot-pg-20261101-000000.dump.uploaded]`

Error: `scripts.backup_retention.LockBusy: lock ocupado: /run/lock/turnobot-backup-retention.lock` (`scripts/backup_retention.py:1250`, rama `fcntl`). El log de la ejecución (`gh run view 48929747661 --log-failed`) muestra el caso ejecutándose en **[gw7]** (`tmp_path = PosixPath('/tmp/pytest-of-runner/pytest-1/popen-gw7/test_apply_rejects_unsafe_name2')`, Python 3.12.16 Linux).

## 3. Causa técnica

Cadena exacta en el código (sin suposiciones):

1. `apply_manifest()` valida manifiesto, directorios, `remote_verified`, proveedor, nombres `protected` y duplicados **antes** del bloqueo; pero la validación de los nombres `delete` (regex canónica, línea 1346) ocurre **dentro** de `with retention_lock(lock_path):` (línea 1332), tras ejecutar `plan()`.
2. `retention_lock(None)` resuelve el path por defecto desde constantes de módulo: `DEFAULT_WINDOWS_LOCK_PATH` si `os.name == "nt"`, si no `DEFAULT_LOCK_PATH = /run/lock/turnobot-backup-retention.lock` (líneas 121–122, 1195). Es un único archivo compartido por toda la máquina.
3. Con `pytest -n 8`, los 8 workers corren en el mismo host de CI y comparten ese archivo. La adquisición es no bloqueante (`LOCK_EX | LOCK_NB` en `fcntl`, línea 1248): si otro worker lo tiene, se transforma en `LockBusy` (línea 1250) **antes** de llegar a la validación del nombre inseguro. El test esperaba `ValueError` y recibía `LockBusy`.
4. La víctima fue el worker **gw7**. El worker que mantenía el lock **no es determinable** desde el log de fallos (solo registra la traza del caso víctima; los casos que pasaron en otros workers no dejan traza de adquisición). Candidatos mecanísticamente equivalentes: cualquier otro caso ejecutado en paralelo que adquiere el lock real — otros parámetros de `test_apply_rejects_unsafe_names`, `test_apply_rejects_symlink_candidate` o los tests de revalidación/preflight que no monkeypatchean `retention_lock` (ver §5). No se afirma un holder concreto sin evidencia.

Por qué no estaba aislado: el test llamaba a `apply_manifest()` sin `lock_path` y sin monkeypatch de `retention_lock`, heredando el default global pensado para producción (un solo proceso de backups por host). En CI ese default colisiona entre workers independientes.

Naturaleza del fallo: **exclusivamente de aislamiento de pruebas bajo concurrencia**. No es un defecto del mecanismo de bloqueo ni de la validación de manifiestos: el mismo `LockBusy` es el comportamiento correcto y esperado cuando otro proceso mantiene el lock (hay tests dedicados que lo exigen y que siguen pasando). Tampoco se clasifica como "intermitente sin evidencia": la condición de carrera está demostrada en código (lock no bloqueante + path global compartido + validación dentro del lock) y en el log (worker, path y línea exactos).

## 4. Archivos modificados

Uno solo: `tests/test_backup_retention.py` (+10 líneas). `scripts/backup_retention.py` no fue tocado; ningún archivo de identidad, migración, configuración, Guía, SSM o utilidades fue modificado.

## 5. Solución aplicada

Fixture `autouse` de módulo `isolated_retention_lock` (junto a los fixtures existentes del archivo), que redirige **ambas** constantes de ruta por defecto a un archivo dentro del `tmp_path` propio de cada test:

```python
@pytest.fixture(autouse=True)
def isolated_retention_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock_path = tmp_path / "turnobot-backup-retention.lock"
    monkeypatch.setattr(backup_retention, "DEFAULT_LOCK_PATH", lock_path)
    monkeypatch.setattr(backup_retention, "DEFAULT_WINDOWS_LOCK_PATH", lock_path)
```

Propiedades de la solución:

- Cada caso (incluido cada parámetro del test fallido y cada worker) usa un archivo distinto: desaparece la contención accidental entre tests independientes.
- El mecanismo real se mantiene intacto: se sigue ejecutando `retention_lock()` con `fcntl.flock` en Linux y `msvcrt.locking` en Windows sobre ese archivo temporal. No hay lock ficticio, ni monkeypatch de `retention_lock`, ni ampliación de `pytest.raises`, ni desactivación.
- Alcance `autouse` justificado por inspección completa del módulo: además del caso fallido, otros tests adquieren el lock real por defecto dentro de `apply_manifest` y tenían la misma carrera latente (`test_apply_rejects_symlink_candidate`, `test_apply_rejects_manifest_entry_not_in_preflight`, `test_apply_forwards_signed_protected_to_plan` y los tres `test_apply_revalidates_*_before_unlink`). Los tests que fallan **antes** del lock (directorio distinto, delete no-lista, duplicados, protegido, sin proveedor remoto) no lo necesitan pero tampoco se ven afectados. Los que pasan `lock_path` explícito (`--lock-path` en `main`) o monkeypatchean `retention_lock` quedan intactos (la ruta explícita tiene precedencia sobre el default).
- Alternativa evaluada y descartada: pasar `lock_path=...` solo en el test fallido. Funciona para ese caso, pero deja latentes los otros siete y acopla el aislamiento a cada call site; el fixture cubre el módulo entero en un solo punto, que es la frontera natural (el default global solo es seguro entre procesos de producción, no entre tests).
- El archivo temporal desaparece con `tmp_path` al terminar cada test; `monkeypatch` restaura las constantes al salir.

Expectativas del test sin cambios: sigue exigiendo `ValueError` con `manifiesto|ruta|nombre` para los 6 nombres inseguros, sin operaciones destructivas (el manifiesto se construye sobre directorios temporales y la validación precede a cualquier `unlink`).

## 6. Pruebas específicas ejecutadas

| Ejecución | Comando (resumen) | Resultado |
|---|---|---|
| Test exacto secuencial | `pytest tests/test_backup_retention.py::test_apply_rejects_unsafe_names -v` | **6 passed** (los 6 parámetros, incluido `state/turnobot-pg-20261101-000000.dump.uploaded`) |
| Test exacto en paralelo, repetición 1/5 | `pytest ...::test_apply_rejects_unsafe_names -n 8` | **6 passed** |
| Repetición 2/5 | idem | **6 passed** |
| Repetición 3/5 | idem | **6 passed** |
| Repetición 4/5 | idem | **6 passed** |
| Repetición 5/5 | idem | **6 passed** |
| Módulo completo en paralelo | `pytest tests/test_backup_retention.py -n 8` | **129 passed** |
| Subconjunto lock (regresión) | `pytest tests/test_backup_retention.py -k lock` | **17 passed** (adquisición, `LockBusy` deliberado con backend falso y real, fail-closed sin backend, posición de byte fija, inicialización concurrente, holds-through-preflight) |

Sin `LockBusy` inesperados, sin skips artificiales y sin cambios en expectativas originales. Nota de entorno: las corridas locales fueron en Windows (backend real `msvcrt`); el backend `fcntl` se ejercita con fakes en los tests de regresión y en CI Linux tras la publicación. Se descarta reproducir el fallo "en vivo" post-fix a propósito: la evidencia pre-fix es el log de CI 48929747661 más el análisis de código de la §3.

## 7. Suite completa (comando de CI, en paralelo)

Comando ejecutado en local (adaptación Windows solo en la ruta de `--junitxml`, a un directorio temporal absoluto; el resto idéntico, incluida `--cov=. --cov-append` y `-n 8`):

`python -m pytest tests --ignore=tests/visual -n 8 --cov=. --cov-append --cov-report=term-missing --cov-report=xml:coverage.xml -p no:cacheprovider --junitxml=<temp>/a1141_junit.xml`

Resultado: **2404 passed, 10 skipped, 35 subtests passed, 0 failed** en 2594,79 s (43m14s). Los 10 skips son de plataforma Windows (symlinks sin privilegios y `fcntl` requiere Linux), coherentes con el baseline conocido; el total recolectado (2414) coincide con el de CI (2411+1+2) salvo la distribución passed/skipped propia de la plataforma.

Incidencia de ejecución local, documentada sin ocultarla: un primer intento de lanzamiento en background murió al inicio por fallo de bootstrap de un worker xdist en esta máquina (`[gw7] node down: Not properly terminated`, `OSError` en el arranque del worker al lanzarlo desacoplado); no dejó resultados de tests y se repitió limpio (sin procesos concurrentes) hasta el resultado de arriba. No guarda relación con el cambio: el worker murió antes de ejecutar tests y la segunda ejecución, con el mismo comando y el mismo código, completó en verde.

PostgreSQL: **no re-ejecutado en A-11.41**. El cambio es exclusivamente de test en un módulo marcado `pytestmark = pytest.mark.no_pg`, sin tocar servicios de identidad ni persistencia. Según el contexto de la fase, las pruebas PostgreSQL (211) pasaron en la ejecución anterior; la confirmación sobre este cambio corresponde a CI tras la publicación. Las pruebas visuales tampoco se modificaron (en la ejecución de CI fallida ya constaban en success).

## 8. Ruff, MyPy y cobertura

| Herramienta | Resultado |
|---|---|
| Ruff check (`tests/test_backup_retention.py`, `scripts/backup_retention.py`) | All checks passed |
| Ruff format --check (ambos archivos) | 2 files already formatted |
| MyPy (config del proyecto; incluye `scripts/backup_retention.py` y su test) | Success: no issues in 43 source files |
| Cobertura (suite general con `--cov=.`) | TOTAL 80% (16977 stmts); `scripts/backup_retention.py` 81% (1059); `services/identity/resolution.py` 93% (133, idéntico a A-11.40) |

Las líneas sin cubrir de `backup_retention.py` incluyen la rama `fcntl` real (1239–1253), no ejecutable en Windows local; en CI Linux sí se ejercita. Los artefactos generados por la corrida (`coverage.xml`, `.coverage`) se eliminaron del working tree tras medir; no forman parte del diff propuesto. Avisos de cobertura sobre archivos sin rastrear en UTF-16 (`write_faq.py`, etc.) son preexistentes y ajenos a este cambio.

## 9. Verificación del mecanismo de bloqueo (sin debilitamiento)

- El diff no toca `scripts/backup_retention.py`: el mecanismo productivo (defaults globales, `flock`/`msvcrt`, `LockBusy` fail-closed) es byte a byte el publicado.
- Los tests que verifican contención **deliberada** sobre un mismo path siguen pasando sin cambios: `test_retention_lock_uses_windows_backend_when_fcntl_missing` (segundo intento sobre el mismo archivo → `LockBusy`), `test_windows_lock_concurrent_empty_file_initialization_uses_same_byte` (dos hilos, un `ok` y un `busy`), `test_lock_busy_prevents_apply`, `test_retention_lock_fails_closed_without_os_backend`, `test_apply_holds_lock_through_preflight_and_deletion`.
- Distinción aplicada: la contención deliberada usa siempre una ruta explícita compartida por el propio test; la colisión accidental provenía del default global entre tests independientes. El fixture separa solo lo segundo.

## 10. Riesgos residuales

| # | Riesgo | Evidencia / mitigación |
|---|---|---|
| 1 | La rama `fcntl` real solo se ejercitará de verdad en CI Linux tras publicar | En local Windows corrieron la rama `msvcrt` real y los fakes de `fcntl`; ambas constantes quedan parcheadas, y CI ya mostró que el mecanismo `flock` se alcanza (fue la rama del fallo) |
| 2 | Un futuro test del módulo que espere el path global real chocaría con el fixture | Ninguno existe hoy; el fixture es visible y localizado al inicio del módulo |
| 3 | El Quality Gate sigue sin reanalizar sobre el nuevo commit | Pendiente de publicación autorizada + push; el run 48929747661 falló antes de Sonar (`sonarqube_analysis skipped`) |

## 11. Diff final propuesto (no publicado)

```
tests/test_backup_retention.py | 10 ++++++++++
1 file changed, 10 insertions(+)
```

Contenido exacto del cambio (fixture tras `manifest_signing_key`):

```diff
+@pytest.fixture(autouse=True)
+def isolated_retention_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
+    # Aislamiento entre workers de xdist: cada test usa su propio archivo de
+    # bloqueo dentro de tmp_path, ejercitando el mecanismo real (flock/msvcrt)
+    # sin competir por el lock global del sistema.
+    lock_path = tmp_path / "turnobot-backup-retention.lock"
+    monkeypatch.setattr(backup_retention, "DEFAULT_LOCK_PATH", lock_path)
+    monkeypatch.setattr(backup_retention, "DEFAULT_WINDOWS_LOCK_PATH", lock_path)
```

Si el propietario decide publicar también este informe, el conjunto sería ese archivo de test más `docs/audits/IDENTIDAD_CLIENTES_A1141_CI_LOCK_ISOLATION.md`. Mensaje de commit sugerido: `test: isolate backup retention locks under xdist`.

## 12. Recomendación de publicación

Autorizar un commit independiente sobre `418d71ad` con este único cambio de test (más este informe si se desea), push normal a `feature/customer-identity-schema` y verificación de CI/SonarCloud sobre el nuevo head. No se requiere tocar producción, identidad ni el mecanismo de bloqueo.

A-11.41 termina aquí: sin commit, sin push, sin merge, sin despliegue, sin AWS, sin migraciones, sin A2 y sin tocar la Guía de ayuda. Se detiene para autorización expresa del propietario.

Estado preservado: PR #61 ABIERTO SIN MERGE · commit publicado `418d71ad…` · A-11 ABIERTO · A2 AUTORIZADA NO EJECUTADA · migraciones 010/011/012 y 032/033/034 SIN AUTORIZACIÓN · producción SIN CAMBIOS · Guía de ayuda INTACTA Y SEPARADA.
