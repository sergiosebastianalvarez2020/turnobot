# Guía de Desarrollo Local

## Prerrequisitos

- **Python 3.12+**
- **PostgreSQL 16** (local o Docker)
- **Git** + **Make** (opcional)
- **Node.js 20+** (solo si se modifican assets estáticos)

## Configuración Inicial

```bash
# Clonar repositorio
git clone https://github.com/sergiosebastianalvarez2020/turnobot.git
cd turnobot

# Crear entorno virtual
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

# Instalar dependencias
pip install -r requirements.txt
pip install -r requirements-dev.txt

# Configurar variables de entorno
# No existe .env.example: crear .env manualmente con las variables mínimas (ver abajo)
```

### Variables de Entorno Mínimas (`.env`)

```bash
DATABASE_URL=postgresql://user:pass@localhost:5432/turnobot_dev
FLASK_ENV=development
SECRET_KEY=dev-secret-change-in-production
COOKIE_SECURE=False
PUBLIC_BASE_URL=http://localhost:5000
TRUSTED_PROXY_COUNT=0
ADMIN_PASSWORD_HASH=<werkzeug-hash>
GEMINI_API_KEY=<opcional>
GROQ_API_KEY=<opcional>
```

## Base de Datos Local

### Opción A: PostgreSQL nativo
```bash
createdb turnobot_dev
psql -d turnobot_dev -f migrations_pg/001_initial_schema.sql
# Aplicar migraciones posteriores en orden numérico
```

### Opción B: Docker (recomendado)
```bash
docker run -d --name turnobot-pg \
  -e POSTGRES_DB=turnobot_dev \
  -e POSTGRES_USER=turnobot \
  -e POSTGRES_PASSWORD=turnobot \
  -p 5432:5432 \
  postgres:16
```

## Ejecutar la Aplicación

```bash
# Modo desarrollo (auto-reload)
flask run --debug

# O con Waitress (producción local)
python -m waitress --host=127.0.0.1 --port=5000 wsgi:app
```

Acceder a: `http://localhost:5000/health` → `{"database":"ok","status":"ok"}`

## Tests

```bash
# Suite completa (requiere PostgreSQL local)
pytest tests/ tests_pg/ -v --tb=short

# Solo tests sin PostgreSQL (rápido)
pytest tests/ -m "no_pg" -v

# Solo tests de backup/retención
pytest tests/test_backup_retention.py -v

# Cobertura
pytest --cov=. --cov-report=term-missing
```

### Marcadores de Tests
- `@pytest.mark.pg` — requiere PostgreSQL
- `@pytest.mark.pg_live` — integración real con PostgreSQL
- `@pytest.mark.no_pg` — independiente de BD

## Calidad de Código

```bash
# Linting
ruff check .

# Formateo
ruff format .

# Type checking (solo módulos configurados en pyproject.toml)
mypy

# Pre-commit (si configurado)
pre-commit run --all-files
```

## Scripts Útiles

| Script | Propósito |
|--------|-----------|
| `scripts/backup_postgresql.py` | Backup manual PostgreSQL |
| `scripts/backup_retention.py --mode dry-run` | Ver plan de retención |
| `scripts/verify_backup_postgresql.py` | Verificar dump local |
| `scripts/upload_s3_backup.py --mode new --pointer ...` | Subida manual S3 |
| `scripts/migrate_pg.py` | Aplicar migraciones |
| `scripts/create_superadmin.py` | Crear superadmin local |

## Debugging Común

| Problema | Solución |
|----------|----------|
| `psycopg.OperationalError` | Verificar `DATABASE_URL` y que PostgreSQL esté corriendo |
| `ModuleNotFoundError` | `pip install -r requirements-dev.txt` |
| `mypy` errors en módulos no tipados | Normal: mypy solo cubre módulos en `pyproject.toml [tool.mypy].files` |
| Tests fallan por DB | `pytest tests/ -m "no_pg"` o levantar PostgreSQL local |

## Estructura de Commits

```bash
# Formato convencional
git commit -m "tipo(alcance): descripción breve

Cuerpo explicativo si es necesario.

Refs: #issue-number"
```

**Tipos**: `feat`, `fix`, `refactor`, `chore`, `docs`, `test`, `ci`, `security`

## Variables de Entorno Sensibles

**NUNCA** commitear:
- `.env` (en `.gitignore`)
- `credenciales-turnobot.txt`
- Archivos `*.pem`, `*.key`
- `.coverage*`, `coverage.xml`

---

## Recursos

- [Flask 3.x Docs](https://flask.palletsprojects.com/)
- [PostgreSQL 16 Docs](https://www.postgresql.org/docs/16/)
- [psycopg 3 Docs](https://www.psycopg.org/psycopg3/docs/)
- [Ruff](https://docs.astral.sh/ruff/)
- [MyPy](https://mypy.readthedocs.io/)

---

*Última actualización: 2026-11-30*