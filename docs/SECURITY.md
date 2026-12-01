# Seguridad — TurnoBot

## Resumen

TurnoBot implementa defensa en profundidad: cifrado en reposo/transito, multi-tenancy con aislamiento por aplicación, autenticación robusta, y gestión segura de secretos.

## Gestión de Secretos

| Secreto | Almacenamiento | Rotación |
|---------|----------------|----------|
| `DATABASE_URL` | `/etc/turnobot.env` (solo root) | Manual |
| `SECRET_KEY` | `/etc/turnobot.env` | Anual |
| `GEMINI_API_KEY` | `/etc/turnobot.env` | Según proveedor |
| `GROQ_API_KEY` | `/etc/turnobot.env` | Según proveedor |
| Credenciales IA (tenant) | Cifrado AES-256-GCM + HKDF-SHA256 en BD | Por tenant |
| `SMTP_PASSWORD` | `/etc/turnobot-monitoring.env` | Manual |
| Claves SSH deploy | `~/.ssh/turnobot-aws-new` (ed25519) | Anual |

**NUNCA** en repo, logs, variables de entorno de procesos, ni código.

## Cifrado de Credenciales IA (Multi-Tenant)

- **Algoritmo**: AES-256-GCM + HKDF-SHA256 (derivación clave maestra → clave por tenant).
- **Clave maestra**: `AI_ENCRYPTION_KEY` en `/etc/turnobot.env` (32 bytes base64).
- **Nonce**: 12 bytes aleatorios por cifrado (prepended al ciphertext).
- **AAD**: `tenant_id` + `provider` (binding contextual).
- **Biblioteca**: `cryptography.hazmat.primitives.ciphers.aead.AESGCM`.

## Multi-Tenancy y Aislamiento

- **Aislamiento por aplicación**: filtrado por `business_id` en cada consulta (consultas scoped vía `application/tenant.py`).
- **Contexto de negocio**: `g.business_id` establecido por middleware `tenant_resolver` (subdominio/header).
- **Aislamiento cross-tenant**: validación de `business_id` en cada query a nivel de aplicación.
- **Superadmin**: acceso a todos los negocios (no requiere bypass de RLS porque no existe RLS en PostgreSQL).

## Autenticación y Sesiones

| Mecanismo | Configuración |
|-----------|---------------|
| Password hashing | `werkzeug.security` (`generate_password_hash` / `check_password_hash`, pbkdf2/scrypt) |
| Session | Sesiones propias de Flask (`extensions.py`, cookie de sesión del lado del servidor) |
| CSRF | Implementación propia (`extensions.valid_csrf_token` con `secrets.compare_digest`) |
| Rate limit login | Rate limiting propio (`application/rate_limit.py`), 10 req/min por IP y negocio |
| Session timeout | 30 min inactividad, 12h absoluto |
| Secure cookies | `SESSION_COOKIE_SECURE=True` (HTTPS), `HTTPOnly`, `SameSite=Lax` |

## Protección de Red y Entrada

| Amenaza | Mitigación |
|---------|------------|
| SSRF | `services/media.py`: allowlist dominios, bloqueo IPs privadas, timeout 5s |
| SQL Injection | psycopg con parámetros vinculados; sin SQL dinámico |
| XSS | Jinja2 autoescape + `Markup` solo donde necesario |
| CSRF | Token en formularios + `SameSite=Lax` cookies |
| Path traversal | Validación `secure_filename` + `Path.resolve()` + `is_relative_to()` |
| File upload | Validación MIME + extensión + tamaño máx (5MB) |

## CORS y Cabeceras

```python
# Configuración Flask-CORS
CORS(app, origins=["https://turnobot.net.ar", "https://*.turnobot.net.ar"],
     supports_credentials=True, max_age=3600)

# Security headers (Talisman o manual)
Strict-Transport-Security: max-age=31536000; includeSubDomains
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Content-Security-Policy: default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'
Referrer-Policy: strict-origin-when-cross-origin
Permissions-Policy: geolocation=(), microphone=()
```

## Logging y Auditoría

- **Nivel**: `INFO` en producción, `DEBUG` en desarrollo.
- **Formato**: JSON estructurado (`application/logging_config.py`, registro propio con `business_id` y `request_id`).
- **Campos obligatorios**: `timestamp`, `level`, `tenant_id`, `user_id`, `action`, `ip`, `request_id`.
- **Eventos auditados**: login/logout, cambios de rol, cambios de config, accesos admin, fallos de auth, operaciones sensibles (backup, restore, tenant CRUD).
- **Retención logs**: 90 días (rotación daily, compresión gzip).
- **No loguear**: passwords, tokens, API keys, PII sensible.

## Rate Limiting y DDoS

| Endpoint | Límite |
|----------|--------|
| `/login` | 5 req/min/IP |
| `/api/*` | 100 req/min/tenant |
| `/health` | 60 req/min/IP |
| Subida archivos | 10 req/min/tenant |

Implementado con `flask-limiter` + Redis (o memoria en dev).

## Seguridad de Backups

| Aspecto | Implementación |
|---------|----------------|
| Cifrado en tránsito | TLS 1.3 (S3 HTTPS) |
| Cifrado en reposo | S3 SSE-S3 (AES-256) |
| Integridad | SHA256 local + sidecar + verificación streaming S3 |
| Acceso S3 | Instance Profile IAM (solo `PutObject`/`GetObject` en bucket) |
| Retención | Política 3/2/2 con manifiesto HMAC-SHA256 |
| Restauración | Solo en entorno aislado, nunca producción |

## Vulnerabilidades Conocidas y Mitigadas

| CVE / Hallazgo | Estado | Mitigación |
|----------------|--------|------------|
| `check_cols.py` (extracción credenciales) | **Eliminado** | Archivo eliminado 2026-11-30 |
| SSRF en media proxy | **Mitigado** | Allowlist + bloqueo RFC1918 |
| `except Exception` genérico | **Auditado** | ADR-0004: revisado manualmente, `BLE001` ignorado en Ruff |
| MyPy untyped code | **Controlado** | Incremental: solo 12 módulos críticos tipados |

## Checklist de Hardening (Pre-Deploy)

- [ ] `FLASK_ENV=production`
- [ ] `COOKIE_SECURE=True`
- [ ] `SECRET_KEY` rotada y ≥32 bytes
- [ ] `DATABASE_URL` con SSL (`sslmode=require`)
- [ ] `ADMIN_PASSWORD_HASH` actualizado
- [ ] Certificados TLS válidos (Certbot auto-renew)
- [ ] IAM instance profile mínimo (solo S3 Put/Get en bucket)
- [ ] Security groups: solo 22 (SSH), 80/443 (Nginx), 5432 (PG local)
- [ ] Backups automáticos verificados (últimos 7 días)
- [ ] Logs JSON enviados a agregador (si aplica)

---

## Referencias

- [OWASP Top 10](https://owasp.org/www-project-top-ten/)
- [Flask Security Best Practices](https://flask.palletsprojects.com/en/stable/security/)
- [PostgreSQL Row Level Security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)
- [Argon2 Password Hashing](https://argon2.online/)

---

*Última actualización: 2026-11-30 — Basado en auditoría de seguridad y commit `c1a2597`*