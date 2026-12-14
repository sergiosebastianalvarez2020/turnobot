# Arquitectura de TurnoBot

## Resumen

TurnoBot es una aplicación SaaS multi-tenant para gestión de turnos y reservas, construida con **Flask 3.1** y **PostgreSQL 18.7**, desplegada en **AWS EC2 (us-east-2)** con **Waitress** como servidor WSGI.

## Componentes Principales

### 1. Flask Application Factory (`application/__init__.py`, `app.py`)
- Patrón **Application Factory** para configuración multi-entorno.
- Registro de Blueprints: `public`, `admin`, `api`, `business`, `auth`.
- Middleware: `ProxyFix` para cabeceras detrás de Nginx, CORS configurado.

### 2. Multi-Tenancy (`application/tenant.py`)
- Resolución de negocio/tenant por **subdominio** o **header personalizado**.
- Aislamiento de datos a nivel de **aplicación** (`business_id` en consultas scoped).
- Contexto de negocio propagado via `g.business_id` en cada request.

### 3. Base de Datos (`database/pg_pool.py`, `database/pg_migrator.py`)
- **Connection pool** con `psycopg-pool` (configurable: min/max connections).
- **Migraciones versionadas** (`migrations_pg/`) aplicadas automáticamente al arranque.
- Índices compuestos para consultas frecuentes (`business_id + fecha`, `business_id + estado`).

### 4. Sistema de IA (`services/ai/`)
- **Router multi-provider** (`AIProviderRouter`) con fallback automático:
  - **Gemini** (Google) — primario.
  - **Groq** — secundario.
  - **OpenAI-compatible** — genérico.
- **Cifrado AES-256-GCM + HKDF-SHA256** para credenciales de proveedores.
- **Rate limiting** y **circuit breaker** por proveedor.
- **Fallback graceful** con logging de degradación.

### 5. Panel Administrativo (`routes/admin.py`, `templates/admin/`)
- Gestión de tenants, usuarios, configuración global.
- Auditoría de acciones críticas (log inmutable).
- Métricas de uso por tenant.

### 6. Panel de Negocios (`routes/business.py`)
- Gestión de servicios, horarios, recursos, reservas.
- Notificaciones automáticas (email/SMS via proveedores configurables).

### 7. Sistema de Backups (`scripts/`)
- **Backup automático diario** (03:30 UTC) via `turnobot-backup.timer` → `backup_postgresql.py`.
- **Subida a S3** asíncrona via `turnobot-backup-s3@<run_id>.service` → `upload_s3_backup.py`.
- **Verificación semanal** (domingos 04:30) → `verify_backup_postgresql.py`.
- **Política de retención 3/2/2** (`backup_retention.py`): 3 diarios + 2 semanales ISO + 2 mensuales = máx. 7 puntos de recuperación.
- **Recuperación S3** (`s3_backup_recovery.py`) para re-subida de gaps.

### 8. Autenticación y Sesiones (`extensions.py`, `routes/auth.py`)
- **Sesiones propias** de Flask (`extensions.py`, cookie de sesión del lado del servidor).
- **CSRF** protección global (implementación propia: `extensions.csrf_token` / `valid_csrf_token` con `secrets.compare_digest`).
- **Rate limiting** propio (`application/rate_limit.py`, estado en memoria con `deque`).
- **Password hashing**: `werkzeug.security` (`generate_password_hash` / `check_password_hash`, pbkdf2/scrypt).

### 9. Infraestructura y Despliegue
- **AWS EC2** (us-east-2), Ubuntu 26.04 LTS.
- **Nginx** reverse proxy (TLS via Certbot/Let's Encrypt).
- **Systemd**: `turnobot.service`, timers backup/verify/health.
- **Health checks**: `/health` (DB + app) cada 5 min (`turnobot-healthcheck.timer`).
- **S3**: bucket `turnobot-backups-528120377808-us-east-2-an` (instance profile, sin claves estáticas).
- **PostgreSQL 18.7** local en EC2 (datos + WAL en mismo disco).

## Flujos Críticos

### 1. Reserva de Turno
```
Cliente → /business/<slug>/reservar → Validación horario + disponibilidad
      → Creación reserva (aislamiento por business_id) → Notificación async (email/SMS)
      → Confirmación cliente
```

### 2. Backup Automático
```
Timer 03:30 → backup_postgresql.py → pg_dump custom → backups_pg/
      → Puntero en /run/turnobot-backup/ → Handoff → turnobot-backup-s3@<run_id>
      → upload_s3_backup.py → S3 (dump + sidecar) → Marker .uploaded
      → Verificación remota (streaming SHA256)
```

### 3. Retención 3/2/2
```
Daily (03:30) → backup_retention.py --dry-run
      → Identifica KEEP (3 diarios, 2 semanales, 2 mensuales)
      → Genera manifiesto HMAC → --apply con manifiesto firmado
```

---

## Diagramas (texto)

### Estructura de Directorios (producción)
```
/home/ubuntu/turnobot/
├── application/          # Código Flask
├── scripts/              # Backup, IA, migraciones, admin
├── backups_pg/           # Dumps PostgreSQL (local)
├── backups_local/        # Backups históricos (legacy)
├── state/                # Marcadores .uploaded
├── config_backups_phase1/# Configs históricas
├── deploy/               # Systemd, nginx, scripts deploy
├── docs/                 # Documentación
├── tests/                # Tests unitarios/integración
├── tests_pg/             # Tests PostgreSQL
└── .venv312/             # Venv producción
```

### Flujo de Backup
```
pg_dump → backups_pg/ → /run/turnobot-backup/pointer → systemctl start turnobot-backup-s3@<run_id>
  → upload_s3_backup.py → S3 (dump + .sha256) → state/s3_backup_uploads/<dump>.uploaded
```

---

## Decisiones de Arquitectura (ADR)

- **ADR-0004**: `except Exception` auditado manualmente → `BLE001`/`B009` ignorados en Ruff.
- **ADR-0005**: MyPy incremental solo en 12 módulos críticos; resto sin tipado hasta cobertura.

---

## Puntos de Extensión

1. **Nuevo proveedor IA**: Implementar `AIProvider` interface + registrar en `AIProviderRouter`.
2. **Nuevo canal notificaciones**: Implementar `NotificationChannel` + registrar en `NotificationService`.
3. **Nueva migración**: Añadir archivo en `migrations_pg/` con número secuencial.
5. **Nuevo tenant onboarding**: Script `scripts/provision_business.py`.

---

*Última actualización: 2026-11-30 — Basado en commit `c1a2597`*