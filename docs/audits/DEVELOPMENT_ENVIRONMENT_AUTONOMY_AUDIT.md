# Auditoría de autonomía del entorno de desarrollo — TurnoBot

> **⚠️ Advertencia de contexto histórico**
>
> Este informe refleja el estado del repositorio y del entorno local a fecha **15 de diciembre de 2026**. Los estados, rutas, ramas y SHA descritos corresponden a ese momento y pueden no reflejar el estado actual del repositorio. Posteriormente, los cambios de **PR #62** (`feat(identity): reintegrar OTP y correcciones PostgreSQL A-11`) se integraron en `main`. El SHA actual de `main` es **`a5e1fca34304930311322a25eb0bf399d224b959`**. Este documento se conserva como evidencia histórica; no debe usarse para validar el estado actual del código.

- Fecha: 2026-12-15 (local)
- Host: `[HOST]\[USUARIO]` — Windows 11 Pro 24H2, build 26100, PowerShell 5.1
- Repositorio: `[RUTA_REPOSITORIO_LOCAL]`
- Rama/HEAD: `feature/customer-identity-schema` @ `b5b70ff37f3e0dbb0d13f8985c9b9d7182aa9963`
- Alcance: inventario real del entorno, diagnóstico de bloqueos, propuesta y aplicación de habilitación sin administrador, y prueba de autonomía de extremo a extremo.
- Restricciones respetadas: sin modificaciones de Git (sin commit/push/merge/config), sin AWS ni producción, sin cambios globales de seguridad (Defender/firewall/UAC), sin modificar código funcional de TurnoBot, sin exponer secretos en respuestas/logs/commits.

## Dictamen

**APTO CON LIMITACIONES**

El entorno quedó habilitado para trabajar de forma autónoma sobre TurnoBot en Windows: `.venv312` completo y funcional, pytest operativo, servidor local, Chromium Playwright y MCP Playwright verificados, y variables de entorno corregidas para evitar el cuelgue de pytest.

Limitaciones que se mantienen y deben tenerse presentes:

1. Los tests funcionales que usan PostgreSQL requieren iniciar manualmente el clúster descartable `[RUTA_POSTGRES_LAB]\data_a1163` en el puerto `55439`; quedó detenido al finalizar la auditoría. Con `connect_timeout=3` en `TURNOBOT_PG_URL`, si el lab está detenido los tests se omiten en pocos segundos en lugar de colgarse.
2. `.env` apunta a `localhost:5432/turnobot` y sus credenciales son rechazadas por el servicio principal `postgresql-x64-18` (`password authentication failed` para el usuario `turnobot`). No se modificó `.env` ni el servicio; es una decisión pendiente del propietario.
3. La suite completa en Windows tiene fallos baseline conocidos (symlinks y concurrencia) y la validación integral sigue siendo GitHub Actions en Linux. En esta auditoría no se ejecutó CI porque no se permite commit/push.
4. La sesión actual de OpenCode heredó el valor viejo de `TURNOBOT_PG_URL`; las terminales nuevas toman el valor corregido del perfil y del entorno de usuario. En la sesión actual se debe exportar explícitamente si se ejecutan tests antes de reiniciar.

---

## Fase 1 — Inventario y verificación real (18 ítems)

| # | Ítem | Evidencia real verificada | Estado |
|---|---|---|---|
| 1 | Sistema operativo / host | `[HOST]\[USUARIO]`; Windows 11 Pro 24H2 build 26100; PowerShell 5.1. | OK |
| 2 | Espacio en disco | `C:` 16.4 GB libres / 101.88 GB usados; `H:` 393.98 GB libres / 53.13 GB usados (tras instalar dependencias en `.venv312`). | OK |
| 3 | Permisos NTFS / ACL del repo | Owner `[HOST]\[USUARIO]`; `CodexSandboxUsers` y `Usuarios autenticados` con Modify; Administradores/SYSTEM FullControl; prueba real crear/leer/borrar archivo y directorio: `RW_OK`. | OK |
| 4 | PowerShell / ExecutionPolicy | `CurrentUser=RemoteSigned`, resto `Undefined`; script local ejecutado correctamente (`POWERSHELL_OK`); sintaxis de `$PROFILE` validada (`PROFILE_SYNTAX_OK`). | OK |
| 5 | Python global | `[RUTA_USUARIO]\\AppData\\Local\\Programs\\Python\\Python312\\python.exe`, Python 3.12.10; Flask, pytest, ruff, mypy, Playwright, psycopg, boto3, google-genai, etc. instalados y operativos. | OK |
| 6 | Entorno virtual `.venv312` | **Inicialmente incompleto**: Python 3.12.10 con pytest/mypy/ruff/psycopg2-binary pero sin Flask, `psycopg` v3, `python-dotenv`, `waitress`, Playwright ni dependencias de la app; `ModuleNotFoundError: No module named 'psycopg'` al colectar tests. **Corregido**: instaladas las versiones fijadas de `requirements.txt`, `requirements-dev.txt` y `requirements-visual.txt`; `pip check` sin problemas; importación de `app` OK (`rules=182`); pytest/ruff/mypy/Playwright funcionan desde `.venv312`. | BLOQUEANTE resuelto |
| 7 | Calidad de código (Ruff/MyPy) | `.venv312`: Ruff 0.16.8 y MyPy 2.3.1 (coinciden con pins del proyecto). Pruebas reales: `ruff check routes/public.py` → `All checks passed!`; `ruff format --check routes/public.py` → `1 file already formatted`; `mypy services/product.py` → `Success: no issues found in 1 source file`. | OK |
| 8 | Pytest / suite de pruebas | **Inicialmente `timeout` de 90 s sin salida** en tests focales. Causa determinada: variable `TURNOBOT_PG_URL` persistida apuntaba a `127.0.0.1:55432` sin servidor, y `psycopg.connect` sin `connect_timeout` quedaba bloqueado; además `.venv312` no tenía `psycopg`. **Corregido y verificado**: test real `tests/test_turnogo_landing_wizard.py::TestLandingPage::test_landing_page_returns_200` → `1 passed in 8.94s` (10.64 s total) con `.venv312` y lab PG 55439; test sonda → `1 passed in 0.30s`; con lab detenido y `connect_timeout=3` → skip controlado en 7.19 s total, sin cuelgue. | BLOQUEANTE resuelto |
| 9 | Node.js / npm / npx | Node v24.21.0; npm 11.19.0; `npx -y @playwright/mcp@latest --version` → `Version 0.0.87`. | OK |
| 10 | Playwright / Chromium | Playwright 1.64.1 en `.venv312` y global; `PLAYWRIGHT_BROWSERS_PATH=[RUTA_USUARIO]\Playwright`; `chromium-1248`, `chromium_headless_shell-1248`, `ffmpeg-1013`, `winldd-1007` presentes; también caché local `[RUTA_USUARIO]\AppData\Local\ms-playwright`. Chrome 156.0.8078.80 y Edge 159.0.4402.55 instalados. Lanzamiento real de Chromium headless desde `.venv312` verificado. | OK |
| 11 | MCP Playwright (OpenCode) | `[RUTA_USUARIO]\\.config\\opencode\\opencode.json` define `mcp.playwright` como `npx -y @playwright/mcp@latest`, `enabled: true`. Prueba real mediante herramientas MCP: navegación a `http://127.0.0.1:5098/mcp_form.html`, título `TurnoBot MCP Probe`, carga de `#q=prueba-mcp` y clic en `#go` → URL `...?q=prueba-mcp`; navegador MCP cerrado. Único error de consola: `favicon.ico` 404 esperado. | OK |
| 12 | Git | Rama `feature/customer-identity-schema`, HEAD `b5b70ff37f3e0dbb0d13f8985c9b9d7182aa9963`; identidad `[USUARIO] <[EMAIL]>`; worktree preexistente con 11 tracked modificados y untracked; estado preservado sin operaciones Git durante la auditoría. | OK (sin escrituras) |
| 13 | GitHub CLI | `gh 2.101.0`; autenticado en `github.com` como `[USUARIO_GITHUB]` (keyring, protocolo HTTPS). Sin operaciones de escritura en GitHub. | OK |
| 14 | PostgreSQL principal (servicio) | `postgresql-x64-18` Running/Automatic, escuchando en `0.0.0.0:5432` y `::1:5432`; binarios 18.7 en `[RUTA_POSTGRES_LAB]\pgsql\bin`. `.env` define `postgresql://turnobot:***@localhost:5432/turnobot`; la autenticación real falla (`password authentication failed`). No se modificó el servicio ni `.env`. | IMPORTANTE (decisión pendiente) |
| 15 | Clúster PostgreSQL descartable / binarios | Binarios 18.7 en `[RUTA_POSTGRES_LAB]\pgsql\bin` (antes fuera de PATH). Clúster lab `[RUTA_POSTGRES_LAB]\data_a1163`: PostgreSQL 18.7, puerto `55439`, bind `127.0.0.1`, autenticación `trust` local, superusuario `[USUARIO_LAB]`. Iniciado con `pg_ctl`, probado con `psql` y pytest real, y detenido al finalizar (`55439` cerrado, sin `postmaster.pid`). Agregado `[RUTA_POSTGRES_LAB]\pgsql\bin` al PATH de usuario. | IMPORTANTE resuelto con lab manual |
| 16 | Variables de entorno / perfiles | `.env` (ignorado) con `TURNOBOT_PG_URL` hacia 5432 (auth fallida). **Bloqueo encontrado**: entorno de usuario `HKCU:\Environment\TURNOBOT_PG_URL` y `$PROFILE` tenían `postgresql://turnobot_test:***@127.0.0.1:55432/postgres`, sobrescribiendo `.env`; ese puerto no tenía servidor. **Corregido** en ambos a `postgresql://[USUARIO_LAB]@127.0.0.1:55439/postgres?connect_timeout=3`; perfil validado y nuevo proceso lo toma correctamente. Backup en `%TEMP%\turnobot_env_audit\`. | BLOQUEANTE resuelto |
| 17 | Red / loopback / puertos / servidor local | Bind loopback efímero verificado (`BIND_OK`); servidor Flask local desde `.venv312` en puerto efímero `61211` respondió HTTP 200; servidor HTTP MCP en `127.0.0.1:5098` respondió 200; puertos `5098`, `55439` y `61211` cerrados al finalizar; PyPI y npm accesibles (descargas/instalación reales completadas). | OK |
| 18 | Seguridad local / TEMP / secretos | Defender desactivado: `AMServiceEnabled=False`, `RealTimeProtectionEnabled=False`, `AntivirusEnabled=False`; Firewall Domain/Private/Public `Enabled=True` (`DefaultInboundAction=NotConfigured`). No se modificó ninguna configuración de seguridad global. `%TEMP%` escribible y usado para evidencias; no se imprimieron contraseñas, tokens ni claves. | Observación MENOR (sin cambios) |

---

## Fase 2 — Bloqueos encontrados

### B-01 — `.venv312` incompleto (BLOQUEANTE)

- **Síntoma**: `python -m pytest` desde `.venv312` falla al cargar `tests/conftest.py` con `ModuleNotFoundError: No module named 'psycopg'`; importar Flask/Playwright desde `.venv312` falla. El entorno exigido para la prueba de autonomía no podía ejecutar la aplicación ni los tests.
- **Causa raíz**: el virtualenv fue creado con Python 3.12.10 pero solo se instalaron algunas herramientas sueltas (pytest 9.2.0, mypy 2.4.1, ruff 0.17.6, psycopg2-binary); nunca se instalaron `requirements.txt`, `requirements-dev.txt` ni `requirements-visual.txt`. Además faltaba `pytest-cov` y `psycopg` v3 (el proyecto usa `psycopg[binary]`, no `psycopg2`).
- **Archivo/config**: `[RUTA_VENV]`; `requirements.txt`, `requirements-dev.txt`, `requirements-visual.txt`.
- **Permiso faltante**: ninguno; el usuario es propietario del repositorio y del venv.
- **Solución**: instalar los tres archivos de requisitos con el Python del venv (sin tocar el Python global ni requerir administrador).
- **¿Requiere admin?**: No.
- **Riesgo**: Bajo. Solo afecta `.venv312` (ignorado por `.gitignore`); se alinearon versiones con los pins del proyecto y se verificó `pip check` limpio.
- **Comando exacto**:

```powershell
& .\.venv312\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt -r requirements-dev.txt -r requirements-visual.txt
```

### B-02 — Timeout de pytest sin salida (BLOQUEANTE)

- **Síntoma**: ejecutar pytest sobre `tests/test_turnogo_landing_wizard.py` o `tests/test_reserva_anti_abuso.py` agotaba 90 s sin mostrar progreso ni error.
- **Causa raíz**: la variable `TURNOBOT_PG_URL` persistida en el entorno de usuario (`HKCU:\Environment`) y en `$PROFILE` apuntaba a `postgresql://turnobot_test:***@127.0.0.1:55432/postgres`, pero en `127.0.0.1:55432` no hay servidor escuchando. `tests/conftest.py` lee `os.getenv("TURNOBOT_PG_URL")` al importar y los fixtures autouse intentan crear bases contra ese DSN usando `psycopg.connect` sin `connect_timeout`; en Windows la conexión quedó bloqueada indefinidamente (sonda aislada: >12 s sin retorno; socket crudo rechazado en ~2 s). Como la variable de entorno de usuario ya existe, `load_dotenv()` no la reemplaza con el valor de `.env`. Contribuyente secundario: `.env` apunta a `localhost:5432/turnobot` con credenciales rechazadas por el servicio principal (`password authentication failed`).
- **Archivo/config**: `HKCU:\Environment\TURNOBOT_PG_URL`; `[RUTA_USUARIO]\OneDrive\Documentos\WindowsPowerShell\Microsoft.PowerShell_profile.ps1`; `.env` (no modificado); `tests/conftest.py` (no modificado).
- **Permiso faltante**: ninguno; cambios en variables de usuario y perfil personal son posibles sin elevación.
- **Solución**: reemplazar el DSN obsoleto por el lab local operativo con timeout corto: `postgresql://[USUARIO_LAB]@127.0.0.1:55439/postgres?connect_timeout=3` en entorno de usuario y `$PROFILE`. Si el lab está detenido, la conexión falla en ~3 s y el test se omite controladamente en lugar de colgarse. Iniciar el lab con `pg_ctl` cuando se requieran tests PostgreSQL.
- **¿Requiere admin?**: No.
- **Riesgo**: Bajo/medio. El cambio es reversible; backup del perfil y PATH en `%TEMP%\turnobot_env_audit\`. La URL nueva no contiene contraseña (el lab usa `trust` solo en loopback). `.env` no se tocó.
- **Comandos exactos**:

```powershell
# Entorno de usuario (sin admin)
[Environment]::SetEnvironmentVariable(
  'TURNOBOT_PG_URL',
  'postgresql://[USUARIO_LAB]@127.0.0.1:55439/postgres?connect_timeout=3',
  'User'
)

# Perfil de PowerShell (se editó la asignación; backup previo en %TEMP%\turnobot_env_audit\PowerShell_profile.backup.ps1)
# $env:TURNOBOT_PG_URL = "postgresql://[USUARIO_LAB]@127.0.0.1:55439/postgres?connect_timeout=3"
```

### B-03 — Credenciales de `.env` rechazadas por PostgreSQL 5432 (IMPORTANTE, no modificado)

- **Síntoma**: conexión con el DSN de `.env` hacia `localhost:5432/turnobot` falla con `OperationalError: FATAL: password authentication failed for user "turnobot"`.
- **Causa raíz**: las credenciales de `.env` no coinciden con las configuradas en el servicio principal `postgresql-x64-18` (puerto 5432) o el usuario/rol no tiene esa contraseña. Además `.env` queda tapado por `TURNOBOT_PG_URL` de usuario cuando existe.
- **Archivo/config**: `[RUTA_REPOSITORIO_LOCAL]\.env` (ignorado por Git); servicio Windows `postgresql-x64-18`.
- **Permiso faltante**: no es un permiso del sistema; requiere decisión del propietario y manejo de la contraseña real. Un cambio de contraseña del rol o de configuración del servicio podría requerir administrador/credenciales de PostgreSQL.
- **Solución**: decidir si el desarrollo local usará el servicio principal 5432 (actualizar `.env` con credenciales válidas o crear/ajustar el rol `turnobot` con autorización) o el lab descartable 55439 (recomendado para tests, sin tocar el servicio principal). Documentado como decisión pendiente; no se modificó `.env` ni el servicio en esta auditoría.
- **¿Requiere admin?**: No para editar `.env`; sí si se decide modificar el servicio/rol del PostgreSQL principal fuera del alcance actual.
- **Riesgo**: Medio si se usa el servicio equivocado; bajo mientras se use el lab para tests. No se expuso la contraseña.
- **Comando exacto de verificación (sin mostrar secreto)**:

```powershell
# Verificación de fallo de autenticación del DSN de .env (enmascarar antes de mostrar)
& .\.venv312\Scripts\python.exe -c "from dotenv import dotenv_values; import psycopg; psycopg.connect(dotenv_values('.env')['TURNOBOT_PG_URL'], connect_timeout=3)"
```

### B-04 — Clúster PostgreSQL de tests no está iniciado por defecto (IMPORTANTE)

- **Síntoma**: sin el lab en `127.0.0.1:55439`, los tests que requieren PostgreSQL se omiten (`PostgreSQL no está disponible...`) o, antes de la corrección de B-02, colgaban.
- **Causa raíz**: `[RUTA_POSTGRES_LAB]\data_a1163` es un clúster descartable detenido tras la tarea A-11.72; no es un servicio automático de Windows.
- **Archivo/config**: `[RUTA_POSTGRES_LAB]\data_a1163`; `[RUTA_POSTGRES_LAB]\pgsql\bin\pg_ctl.exe`.
- **Permiso faltante**: ninguno; el clúster está en `H:` y corre como usuario normal.
- **Solución**: iniciar el lab solo cuando se ejecuten tests funcionales PostgreSQL y detenerlo al terminar. En shells de agente con stdout capturado, lanzar `pg_ctl` con stdio en `DEVNULL` evita que el proceso quede esperando por el pipe heredado (comportamiento observado en PowerShell al capturar salida).
- **¿Requiere admin?**: No.
- **Riesgo**: Bajo. Clúster descartable, `pg_hba.conf` con `trust` solo para loopback, puerto dedicado 55439; no toca el servicio principal 5432 ni producción.
- **Comandos exactos usados**:

```powershell
# Inicio confiable (probado; equivale a iniciar el lab en 127.0.0.1:55439)
@'
import os, subprocess
pg_ctl = r"[RUTA_POSTGRES_LAB]\pgsql\bin\pg_ctl.exe"
log = os.path.join(os.environ["TEMP"], "turnobot_pg_lab.log")
subprocess.run(
    [pg_ctl, "-D", r"[RUTA_POSTGRES_LAB]\data_a1163", "-o", "-p 55439 -h 127.0.0.1", "-l", log, "start"],
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=20
)
'@ | python -

# Verificación
& '[RUTA_POSTGRES_LAB]\pgsql\bin\pg_isready.exe' -h 127.0.0.1 -p 55439

# Detención al finalizar
@'
import subprocess
subprocess.run(
    [r"[RUTA_POSTGRES_LAB]\pgsql\bin\pg_ctl.exe", "-D", r"[RUTA_POSTGRES_LAB]\data_a1163", "stop", "-m", "fast"],
    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True, timeout=30
)
'@ | python -
```

### B-05 — Binarios PostgreSQL fuera de PATH (MENOR, resuelto)

- **Síntoma**: `psql`, `pg_ctl` e `initdb` no estaban disponibles como comandos directos.
- **Causa raíz**: el PATH de usuario no incluía `[RUTA_POSTGRES_LAB]\pgsql\bin`.
- **Archivo/config**: `HKCU:\Environment\Path` (PATH de usuario); `%TEMP%\turnobot_env_audit\user_path.backup.txt`.
- **Permiso faltante**: ninguno para PATH de usuario.
- **Solución**: agregar `[RUTA_POSTGRES_LAB]\pgsql\bin` al final del PATH de usuario sin duplicar entradas.
- **¿Requiere admin?**: No.
- **Riesgo**: Bajo; cambio reversible; terminales nuevas lo toman, la sesión actual de OpenCode mantiene el PATH heredado y puede usar rutas absolutas.
- **Comando exacto**:

```powershell
$p = [Environment]::GetEnvironmentVariable('Path','User')
$parts = @($p -split ';' | Where-Object { $_ })
if ($parts -notcontains '[RUTA_POSTGRES_LAB]\pgsql\bin') {
  [Environment]::SetEnvironmentVariable('Path', (($parts + '[RUTA_POSTGRES_LAB]\pgsql\bin') -join ';'), 'User')
}
```

### B-06 — Sesión actual de OpenCode conserva el entorno heredado (MENOR, operativo)

- **Síntoma**: tras corregir `HKCU:\Environment` y `$PROFILE`, los comandos lanzados desde esta sesión de OpenCode siguen viendo el valor viejo `127.0.0.1:55432` porque el proceso padre conserva el bloque de entorno previo.
- **Causa raíz**: herencia de variables de entorno en procesos ya iniciados; Windows no actualiza el entorno de un proceso padre existente.
- **Archivo/config**: proceso actual de OpenCode/terminal; perfil y registro ya corregidos.
- **Permiso faltante**: ninguno.
- **Solución**: reiniciar terminal/OpenCode para tomar el valor nuevo, o exportar el valor en la sesión actual antes de ejecutar pytest.
- **¿Requiere admin?**: No.
- **Riesgo**: Bajo.
- **Comando exacto para la sesión actual**:

```powershell
$env:TURNOBOT_PG_URL = 'postgresql://[USUARIO_LAB]@127.0.0.1:55439/postgres?connect_timeout=3'
```

### B-07 — Suite completa en Windows con limitaciones baseline conocidas (MENOR)

- **Síntoma**: la suite integral en Windows puede presentar fallos intermitentes por symlinks y concurrencia.
- **Causa raíz**: limitaciones de Windows documentadas en `AGENTS.md` (`test_admin_reschedule_returns_json`, `test_prune_backups.py::TestPrunePlan::test_symlink_is_preserved_not_deleted`, concurrencia en `test_security_concurrency.py`). La validación integral de verdad se ejecuta en GitHub Actions/Linux.
- **Archivo/config**: `AGENTS.md`; tests citados.
- **Permiso faltante**: symlinks requieren privilegios elevados o modo desarrollador; no se cambiaron permisos globales.
- **Solución**: no insistir con la suite completa en Windows; usar grupos focales y validar integralmente en GitHub Actions (con el commit correspondiente, fuera de esta auditoría).
- **¿Requiere admin?**: No para el flujo recomendado (CI); sí sería necesario para habilitar symlinks nativos en Windows si se quisiera correr esos tests localmente.
- **Riesgo**: Bajo para la autonomía de desarrollo diario; relevante solo para la declaración de suite integral aprobada.
- **Comando exacto (validación focal realizada)**:

```powershell
$env:TURNOBOT_PG_URL = 'postgresql://[USUARIO_LAB]@127.0.0.1:55439/postgres?connect_timeout=3'
& .\.venv312\Scripts\python.exe -m pytest tests\test_env_audit_probe.py -q -p no:cacheprovider --no-cov
```

### B-08 — Defender desactivado / firewall activo (MENOR, observación sin cambios)

- **Síntoma**: `AMServiceEnabled=False`, `RealTimeProtectionEnabled=False`, `AntivirusEnabled=False`; Firewall Domain/Private/Public activo.
- **Causa raíz**: configuración local preexistente de la máquina, ajena al repositorio.
- **Archivo/config**: seguridad local de Windows; no se tocó por restricción expresa de no modificar seguridad global.
- **Permiso faltante**: cualquier cambio requeriría administrador; no es necesario para el desarrollo.
- **Solución**: ninguna acción en esta auditoría; si se desea hardening, tratarlo como tarea separada con autorización y administrador.
- **¿Requiere admin?**: Sí (solo si se decide cambiar Defender/firewall; no se ejecutó).
- **Riesgo**: Aceptado/documented; no bloquea la autonomía de desarrollo.
- **Comando exacto de verificación (solo lectura)**:

```powershell
Get-MpComputerStatus | Select-Object AMServiceEnabled,RealTimeProtectionEnabled,AntivirusEnabled
Get-NetFirewallProfile | Select-Object Name,Enabled,DefaultInboundAction
```

---

## Fase 3 — Propuesta de habilitación priorizada

| Prioridad | Acción | Permiso requerido | Estado |
|---|---|---|---|
| P1 | Completar `.venv312` con requisitos pinned (`requirements*.txt`) | Ninguno (propietario del repo) | Implementado y verificado |
| P1 | Corregir `TURNOBOT_PG_URL` obsoleto en entorno de usuario y `$PROFILE` hacia lab 55439 con `connect_timeout=3` | Ninguno (HKCU/perfil de usuario) | Implementado y verificado |
| P1 | Iniciar/detener el lab PostgreSQL descartable cuando se ejecuten tests PG | Ninguno (H: propiedad del usuario) | Implementado durante auditoría; lab detenido al cierre |
| P2 | Agregar `[RUTA_POSTGRES_LAB]\pgsql\bin` al PATH de usuario | Ninguno | Implementado y verificado en registro |
| P2 | Decidir si `.env` debe alinearse con 5432 o estandarizarse al lab 55439 | Decisión del propietario; posible secreto/credencial | Pendiente; no modificado |
| P3 | Homologar suite completa en CI Linux | Commit/push autorizados fuera de esta tarea | Pendiente por restricción de auditoría |
| P3 | Hardening de Defender/firewall o ExecutionPolicy global | Administrador | No necesario; no ejecutado |

No se requirió ningún permiso de administrador ni una aprobación amplia para las tareas ordinarias de desarrollo.

---

## Fase 4 — Implementación controlada

### Cambios aplicados

| Elemento | Acción | Tipo de comando / permiso | Verificación |
|---|---|---|---|
| `.venv312` | Instalación de `requirements.txt`, `requirements-dev.txt`, `requirements-visual.txt` | PowerShell normal, sin admin | Imports OK; Flask 3.1.3, pytest 9.1.1, Playwright 1.64.1; `pip check` → `No broken requirements found`; app import `APP_IMPORT_OK rules=182` |
| `TURNOBOT_PG_URL` usuario | Reemplazado DSN stale 55432 por lab 55439 con `connect_timeout=3` | PowerShell normal (`[Environment]::SetEnvironmentVariable(...,'User')`) | Registro de usuario actualizado; proceso nuevo lee el valor nuevo |
| `$PROFILE` PowerShell | Reemplazado bloque de `postgresql://turnobot_test:...@127.0.0.1:55432` por lab 55439 | Edición de archivo de usuario; backup previo | Sintaxis OK; `powershell` nuevo proceso mostró DSN nuevo enmascarado |
| PATH usuario | Agregado `[RUTA_POSTGRES_LAB]\pgsql\bin` sin duplicar | PowerShell normal | Registro confirma presencia; `psql`/`pg_ctl` funcionan por ruta absoluta y quedarán en PATH nuevo |
| Lab PostgreSQL | Iniciado para pruebas y detenido al terminar | PowerShell/Python normal, sin admin | `55439` aceptó conexiones y `psql` respondió; al cierre `pg_isready` sin respuesta y puerto cerrado |
| Repo/archivos temporales | Creados archivos de prueba dentro del repo y eliminados al finalizar | Sin admin | `.audit_env_tmp` y `tests/test_env_audit_probe.py` eliminados; `git status` idéntico al baseline más este informe |

### Backups y evidencias

Directorio `%TEMP%\turnobot_env_audit\`:

- `PowerShell_profile.backup.ps1` — copia del perfil previo a la edición.
- `user_path.backup.txt` — PATH de usuario previo.
- `old_turnobot_pg_url_masked.txt` — DSN viejo enmascarado (sin secreto).
- `autonomy_result.json` y `autonomy_playwright.png` — evidencia de la prueba Playwright.
- `mcp_http.log` — log del servidor local usado para la prueba MCP.
- `evidence\` — copias de `probe_autonomy.py`, `probe_ps.ps1`, `mcp_form.html`, `test_env_audit_probe.py`.

### Comandos normal vs administrador

- **Ejecutados sin administrador**: `pip install` en `.venv312`; `SetEnvironmentVariable` de usuario; edición de `$PROFILE`; actualización de PATH de usuario; inicio/detención y pruebas del lab PostgreSQL; pruebas Flask/Playwright/pytest/MCP; limpieza de procesos propios.
- **No ejecutados / requerirían administrador**: modificar servicio PostgreSQL principal, cambiar contraseña/rol del PostgreSQL principal, habilitar symlinks de Windows o Defender/firewall global, cambiar ExecutionPolicy de máquina. Ninguno fue necesario para habilitar el flujo autónomo.

### Verificación real de herramientas

| Herramienta / prueba | Comando / método | Resultado |
|---|---|---|
| Python `.venv312` | `.\.venv312\Scripts\python.exe --version` | Python 3.12.10 |
| Importación app TurnoBot | `.\.venv312\Scripts\python.exe -c "import app; ..."` con SQLite/DB_BACKEND temporal | `APP_IMPORT_OK rules=182` |
| Dependencias | `.\.venv312\Scripts\python.exe -m pip check` | `No broken requirements found.` |
| Ruff check | `.\.venv312\Scripts\python.exe -m ruff check routes\public.py` | `All checks passed!` |
| Ruff format | `.\.venv312\Scripts\python.exe -m ruff format --check routes\public.py` | `1 file already formatted` |
| MyPy | `.\.venv312\Scripts\python.exe -m mypy services\product.py` | `Success: no issues found in 1 source file` |
| Pytest sonda (sin PG) | `.\.venv312\Scripts\python.exe -m pytest tests\test_env_audit_probe.py -v -p no:cacheprovider --no-cov` | `1 passed in 0.30s` |
| Pytest test real existente con PG lab | `.\.venv312\Scripts\python.exe -m pytest tests/test_turnogo_landing_wizard.py::TestLandingPage::test_landing_page_returns_200 -vv -p no:cacheprovider --no-cov` | `1 passed in 8.94s` (total 10.64 s) |
| Pytest con lab detenido | mismo test con `connect_timeout=3` | `SKIPPED ... PostgreSQL no está disponible`; total 7.19 s, sin timeout |
| Playwright Python desde `.venv312` | `probe_autonomy.py`: Flask local + Chromium headless + formulario + captura | `ok: true`; HTTP 200; título `TurnoBot Env Probe`; formulario `OK:Agente Autonomo`; PNG 5488 bytes |
| Playwright MCP | Herramientas MCP OpenCode: navegar, completar `#q`, clic `#go` | Navegación 200; URL final `http://127.0.0.1:5098/mcp_form.html?q=prueba-mcp`; navegador cerrado |
| PowerShell | `probe_ps.ps1` escribiendo/leyendo marcador en repo | `POWERSHELL_OK` |
| Lab PostgreSQL | `pg_isready`, `psql -U [USUARIO_LAB] -d postgres`, pytest real | PostgreSQL 18.7, conexión `[USUARIO_LAB]` OK, tests contra lab OK |

---

## Fase 5 — Prueba de autonomía

### Archivos de prueba dentro del repo (temporales, eliminados al cierre)

- `.audit_env_tmp\probe_autonomy.py` — escritura/lectura en repo, servidor Flask local, Chromium Playwright, navegación localhost, interacción con formulario, captura.
- `.audit_env_tmp\probe_ps.ps1` — escritura/lectura con PowerShell.
- `.audit_env_tmp\mcp_form.html` — página servida en `127.0.0.1:5098` para probar MCP Playwright.
- `tests\test_env_audit_probe.py` — test pytest temporal marcado `no_pg`.

Todos fueron eliminados del repositorio; sus copias quedaron en `%TEMP%\turnobot_env_audit\evidence\`.

### Resultado de la prueba

```json
{
  "python_executable": "[RUTA_VENV]\\Scripts\\python.exe",
  "python_version": "3.12.10",
  "venv_prefix": "[RUTA_VENV]",
  "repo_write": true,
  "server_url": "http://127.0.0.1:61211/",
  "server_localhost": true,
  "page_status": 200,
  "page_title": "TurnoBot Env Probe",
  "form_result": "OK:Agente Autonomo",
  "screenshot": "[RUTA_TEMP_LOCAL]\\turnobot_env_audit\\autonomy_playwright.png",
  "screenshot_exists": true,
  "ok": true
}
```

- Captura: `%TEMP%\turnobot_env_audit\autonomy_playwright.png` (5.488 bytes).
- MCP HTTP log: `GET /mcp_form.html` 200 y `GET /mcp_form.html?q=prueba-mcp` 200; el 404 de `favicon.ico` es esperado.
- PowerShell: `POWERSHELL_OK`.
- Pytest sonda: `1 passed in 0.30s`.
- Pytest real focal con PostgreSQL lab: `PASSED` en 8.94 s.

### Cierre de procesos propios

- Navegador Playwright Python: cerrado por `browser.close()` dentro de `probe_autonomy.py`.
- Servidor Flask de prueba: `server.shutdown()` y salida del proceso Python; puerto efímero `61211` cerrado.
- Navegador MCP: cerrado con `playwright_browser_close`.
- Servidor HTTP MCP `127.0.0.1:5098`: PID propio `14792` detenido; puerto `5098` cerrado.
- Clúster PostgreSQL lab `data_a1163`: detenido con `pg_ctl stop -m fast`; `pg_isready` sin respuesta, puerto `55439` cerrado, `postmaster.pid` ausente.
- No se detuvo ni modificó el servicio principal `postgresql-x64-18` ni procesos ajenos.

---

## Estado final y pendientes

- **Worktree Git**: sin cambios introducidos por la auditoría salvo este informe; se preservaron las 11 modificaciones tracked y los untracked preexistentes. No se ejecutó commit, push ni merge.
- **Código funcional**: no modificado.
- **Configuración local**: `.venv312` completado; `TURNOBOT_PG_URL` de usuario y `$PROFILE` corregidos; PATH de usuario ampliado con binarios PostgreSQL; backup disponible en `%TEMP%\turnobot_env_audit\`.
- **Servicios**: `postgresql-x64-18` sigue Running/Automatic sin cambios; lab PostgreSQL detenido al cierre.
- **Pendiente del propietario**: decidir si `.env` se alinea al servicio 5432 o se estandariza el uso del lab 55439; ejecutar validación integral en CI Linux cuando se autoricen commit/push.
- **Recomendación de uso diario**: reiniciar la terminal/OpenCode para heredar el entorno actualizado; para tests PostgreSQL iniciar el lab con el comando documentado y detenerlo al finalizar; para la suite integral usar GitHub Actions.
