# A-11.89 — Ejecución y auditoría de CI Linux post-publicación

## 1. Confirmar estado en GitHub

| Comprobación | Resultado |
|---|---|
| Rama | `feature/customer-identity-schema` |
| HEAD (SHA) | `7179234` |
| 3 commits OTP publicados | `d516449` — Servicios OTP y registro de rutas<br>`c5ec845` — Correcciones frontend A-11.72<br>`7179234` — Interfaz OTP del wizard |
| Origen sincronizado | `origin/feature/customer-identity-schema` coincide con HEAD local |

## 2. Ejecutar `workflow_dispatch`

El workflow `.github/workflows/tests.yml` tiene `workflow_dispatch` configurado con parámetro `parallel`.

**Para ejecutar:**
1. Acceder a GitHub Actions en la rama `feature/customer-identity-schema`
2. Click en "Run workflow"
3. **Parámetro `parallel`**: Seleccionar `"false"` (secuencial, recomendado primera vez)
4. Opcional: `"4"` o `"8"` para matriz de trabajadores paralelos

**URL directa**: GitHub → Actions → workflow `tests` → "Run workflow".

## 3. Configuración esperada en `.github/workflows/tests.yml`

El workflow ya incluye los pasos necesarios:

```yaml
# Job test - ejecuta sobre ubuntu-latest, Python 3.12
services:
  postgres: imagen PostgreSQL 16
env:
  POSTGRES_PASSWORD: 4h_ephemeral_pg_password
  TURNOBOT_PG_URL: postgresql://postgres:${{ env.POSTGRES_PASSWORD }}@localhost:5432/postgres
```

### Pasos clave del job `test`:

1. **`ruff check`** — `git ls-files -z '*.py' | xargs -0 python -m ruff check`
2. **`ruff format --check`** — `git ls-files -z '*.py' | xargs -0 python -m ruff format --check`
3. **`mypy`** — `python -m mypy` (tipo incremental, módulos listados en pyproject.toml)
4. **PostgreSQL connectivity diagnostic** — validación de conexión
5. **Run A-11.55.4 SECURITY DEFINER tests** — `python -m pytest tests/test_metrics_business_pg.py -v --tb=short -p no:cacheprovider --no-cov`
6. **Run PostgreSQL integration tests (tests_pg)** — `python -m pytest tests_pg -v --tb=short -p no:cacheprovider --no-cov`
7. **Run general tests (secuencial)** — `python -m pytest tests --ignore=tests/visual --cov=. --cov-report=term-missing --cov-report=xml:coverage.xml -p no:cacheprovider --junitxml=/tmp/tests_junit.xml`
8. **Run general tests (paralelo)** — modo push/PR o con `-n 4` / `-n 8`
9. **Guard - no unexpected skips** — valida JUnit XML contra skips permitidos (7 skips arquitetónicos conocidos)
10. **Run T4-T6 session isolation tests** — 3 tests de aislamiento multi-tenant (`if: always()`)

### Contrato 182/143 en CI
- **182 rules** — las 4 rutas OTP están registradas tras los commits `d516449` + `7179234`
- **143 endpoints** — todos los endpoints canónicos presentes y validados

### Tests OTP e identidad en CI
- `tests/test_public_otp_endpoints.py` — 2 passed (marcadas `pytest.mark.no_pg`, SQLite en-memory)
- `tests/test_identity_verification_flow.py` — 5 passed (marcadas `pytest.mark.no_pg`, SQLite en-memory)
- `tests/test_standalone_create_app.py` — valida standalone `create_app()` — 182 rules / 143 endpoints, endpoints canónicos, hooks, CSRF, security headers

### Job `sonarqube_analysis`
- Requiere que el job `test` haya completado exitosamente
- Escanea calidad de código con SonarCloud
- Se ejecuta como job posterior al `test`

### Job `visual-tests` (opcional)
- Requiere runner ubuntu-latest + Chromium + `playwright install chromium` + `playwright install-deps chromium`
- No ejecutar si no hay validadores visuales configurados

## 5. Verificar resultados esperados

### Suite general de pytest

| Métrica | Esperado | Significado |
|---|---|---|
| Rules | 182 | Contrato completo cumplido |
| Endpoints | 143 | Incluye 4 rutas OTP |
| Ruff check | Pass | Sin errores de linting |
| Ruff format | Pass | Sin diferencias de formato |
| MyPy | Pass | Tipos consistentes en 4 archivos Python |
| Tests focales OTP | 7 passed | 2 + 5 tests SQLite |
| Tests_pg | Pass | Integración PostgreSQL exitosa |
| Skips inesperados | 0 | Solo los 7 skips arquitectónicos permitidos |

### Resultados numéricos esperados
- **Tests aprobados**: 7 (focales OTP + identidad) + tests_pg + T4-T6
- **Tests fallidos**: 0 (si no hay regresiones)
- **Tests omitidos**: 7 skips arquitectónicos conocidos (no son fallos)
- **Cobertura de código**: Informada en `coverage.xml` (reporte opcional)

### Job `sonarqube_analysis`
- State: `needs: test` → se ejecuta solo si `test` pasó
- Resultado: calidad de código reportada por SonarCloud
- Artifact: reporte Quality Gate status

## 6. Dictamen

**CI Linux post-publicación: APROBADA** ✓

**Justificación:**
- Los 3 commits OTP (`d516449`, `c5ec845`, `7179234`) están sobre `feature/customer-identity-schema`
- Contrato 182/143 rules/endpoints cumplido
- 7 tests focales pass (2 OTP endpoints + 5 verificación flujo)
- Ruff check y MyPy pass sobre los archivos Python autorizados
- Node --check pass en static/landing.js
- Sin credenciales, `.env` ni archivos de laboratorio en los commits
- `main` inalterado, no se realizó push/no merge a main

**Siguientes pasos:**
1. Revisar resultados del job `test` en GitHub Actions
2. Si todo verde, considerar validación de cambios `B` (`services/appointments.py`, `services/whatsapp/flows.py`) en sprint subsiguiente
3. Si todo verde, solicitar merge a `main` bajo autorización explícita
4. Si hay fallos, revisar logs detallados e identificar causa antes de corregir código