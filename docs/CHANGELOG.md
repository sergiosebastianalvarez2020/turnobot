# Changelog — TurnoBot

Todas las versiones notables documentadas aquí. Formato basado en [Keep a Changelog](https://keepachangelog.com/), versionado semántico.

## [No Publicado] — Desarrollo Actual

### Añadido
- Documentación: `docs/ARCHITECTURE.md`, `DEVELOPMENT.md`, `BACKUPS.md`, `SECURITY.md`, `OPERATIONS.md`, `CHANGELOG.md`
- `.gitignore`: añadidos `backups_pg/`, `backups_local/`, `state/`, `*.coverage*`, `coverage.xml`
- Script de conciliación backups (`scripts/backup_retention.py` mejoras dry-run)

### Corregido
- Corrección handoff S3: prefijo `+` en `ExecStartPost` de `s3-upload.conf` (resuelve polkit auth)
- Eliminación 28 dumps históricos (26/10–16/11) según política
- Eliminación 4 dumps vacíos (0 bytes)
- Eliminación 3 scripts sospechosos (`check_cols.py`, `.sql`, `check_db.py`)
- Eliminación 6 duplicados en `backups_local/`

### Seguridad
- Eliminado `check_cols.py` (extracción credenciales ofuscada)
- Verificación SHA256 streaming S3 para 6 dumps críticos (11/24, 11/27, 11/28, 11/29, 11/30×2)

---

## [1.5.0] — 2026-11-24 (PR #43)

### Añadido
- **Política de retención 3/2/2** (`scripts/backup_retention.py`):
  - 3 diarios + 2 semanales ISO + 2 mensuales = máx. 7 puntos de recuperación
  - Dry-run, plan, apply con manifiesto HMAC-SHA256
  - Verificación remota S3 obligatoria para apply
  - Lock file (`/run/lock/turnobot-backup-retention.lock`)
  - Sidecars `.sha256` y marcadores `.uploaded` obligatorios
- Tests: `tests/test_backup_retention.py` (129 tests)
- Configuración mypy/ruff/pytest para nuevos módulos

### Mejorado
- `upload_s3_backup.py`: verificación remota streaming SHA256 + sidecar S3
- `backup_postgresql.py`: handoff robusto con validación UUID

---

## [1.4.0] — 2026-11-18 (PR #42)

### Añadido
- **Automatización S3 completa**:
  - `upload_s3_backup.py`: subida streaming + sidecar `.sha256` + verificación remota
  - `s3_backup_recovery.py`: re-subida gaps S3
  - `turnobot-backup-s3@.service` + `turnobot-backup-s3-recovery.service`
  - Handoff desde `backup_postgresql.py` via `ExecStartPost`
- Marcadores `.uploaded` en `state/s3_backup_uploads/`
- Sidecars `.sha256` locales + remotos (S3)

### Corregido
- Handshake S3: prefijo `+` en `ExecStartPost` (resuelto en 1.5.1)

---

## [1.3.0] — 2026-11-11 (PR #41)

### Añadido
- **Migraciones PostgreSQL** (`migrations_pg/`, `pg_migrator.py`)
- Pool de conexiones `psycopg-pool` con health checks
- Migraciones automáticas al arranque (`scripts/migrate_pg.py`)

### Mejorado
- Pool PostgreSQL: `min_connections=2`, `max_connections=10`, health check 30s
- Transacciones con `SAVEPOINT` para multi-tenant

---

## [1.2.0] — 2026-10-28 (PR #40)

### Añadido
- **Sistema IA Multi-Provider** (`services/ai/`):
  - `AIProviderRouter` con fallback: Gemini → Groq → OpenAI-compatible
  - Cifrado AES-256-GCM + HKDF-SHA256 para credenciales por tenant
  - Rate limiting + circuit breaker por proveedor
- Cifrado AES-256-GCM + HKDF-SHA256 para credenciales IA

### Seguridad
- Cifrado credenciales IA: AES-256-GCM + HKDF-SHA256 (clave maestra `AI_ENCRYPTION_KEY`)
- Rate limiting por proveedor IA
- Circuit breaker automático

---

## [1.1.0] — 2026-10-15 (PR #39)

### Añadido
- **Multi-tenancy completo**:
  - Resolución tenant por subdominio/header
  - Row-Level Security (RLS) en PostgreSQL
  - Middleware `tenant_resolver` + contexto `g.tenant_id`
- Panel administrativo (`routes/admin.py`)
- Panel de negocios (`routes/business.py`)

### Mejorado
- RLS en todas las tablas multi-tenant
- Índices compuestos `tenant_id + fecha`, `tenant_id + estado`

---

## [1.0.0] — 2026-09-30 (PR #38)

### Añadido
- **Core Flask Application Factory**:
  - Blueprints: `public`, `auth`, `business`, `admin`, `api`
  - Middleware: `ProxyFix`, CORS, tenant resolution
  - Health checks: `/health` (DB + app)
- **Autenticación**:
- Werkzeug security (`generate_password_hash` / `check_password_hash`, pbkdf2/scrypt)
- Sesiones propias de Flask (cookie de sesión)
- CSRF global (implementación propia, `extensions.valid_csrf_token`)
- Rate limiting propio (`application/rate_limit.py`)
- **Base de Datos**:
  - PostgreSQL 16 + `psycopg[binary]` + `psycopg-pool`
  - Migraciones versionadas (`migrations_pg/`)
- **Infraestructura**:
  - AWS EC2 (us-east-2) + Nginx + Certbot TLS
  - Systemd: `turnobot.service`, timers backup/health
  - Health checks: `/health` local y público

---

## Convenciones de Versionado

- **MAJOR**: Cambios incompatibles en API/DB/arquitectura
- **MINOR**: Funcionalidades nuevas compatibles
- **PATCH**: Correcciones de bugs, seguridad, docs

## Referencias

- Commits: ver `git log --oneline --graph`
- PRs: GitHub `sergiosebastianalvarez2020/turnobot/pulls`
- ADR: `docs/adr/ADR-0004.md`, `ADR-0005.md`

---

*Última actualización: 2026-11-30*