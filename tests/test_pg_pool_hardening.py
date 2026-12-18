"""Tests de hardening de infraestructura PostgreSQL (pool, sesión, teardown).

Estos tests NO requieren un PostgreSQL real: los pools se crean con
``open=False`` y las conexiones se falsean con dobles explícitos. Complementan
la suite de integración real (`tests_pg/`), que es la que valida el
comportamiento efectivo contra el servidor.

Cubren:

- FASE 1/2 — fuente única de verdad del pool: ``app.extensions["pg_pool"]`` se
  resuelve desde el contexto de aplicación Flask, desde fuera de él y a través de
  ``get_connection()`` (regresión del RuntimeError en producción); sin pools
  duplicados; SQLite intacto.
- FASE 3/8 — configuración de sesión obligatoria (timezone=UTC, lock_timeout)
  aplicada a cada conexión nueva del pool.
- FASE 5/6 — teardown del pool ligado al ciclo de vida de Flask: cierra el pool,
  es idempotente, no afecta a otras instancias ni a SQLite.
"""

from __future__ import annotations

import atexit
import importlib
import sqlite3

import pytest
from flask import Flask
from psycopg_pool import PoolClosed

import database.database as dbmod
import database.pg_pool as pg_pool_mod
from database.pg_pool import (
    PG_LOCK_TIMEOUT,
    PG_SESSION_TIMEZONE,
    PG_STATEMENT_TIMEOUT,
    PgConnectionProxy,
    close_pg_pool,
    configure_pg_session,
    create_pg_pool,
    get_pg_pool,
    init_pg_pool,
    register_pg_pool_teardown,
)

pytestmark = pytest.mark.no_pg

_PG_URL = "postgresql://usr:pwd@localhost:5432/turnobot_test"
_SQLITE_URL = "sqlite:///database/appointments.db"


class _FakeConn:
    """Conexión psycopg mínima que registra la configuración de sesión aplicada."""

    def __init__(self) -> None:
        self.autocommit = False
        self.executed: list[tuple[str, object]] = []
        self.closed = False

    def execute(self, query, params=None):
        self.executed.append((query, params))

    def close(self) -> None:
        self.closed = True


class _FakePool:
    """Pool mínimo con la misma superficie que usa PgConnectionProxy."""

    def __init__(self, conninfo=None, **kwargs) -> None:
        self.conninfo = conninfo
        self.kwargs = kwargs
        self.closed = False
        self.close_timeouts: list[float] = []
        self.checkouts: list[_FakeConn] = []
        self.putbacks: list[_FakeConn] = []
        self._idle = [_FakeConn() for _ in range(4)]

    def getconn(self) -> _FakeConn:
        connection = self._idle.pop(0)
        self.checkouts.append(connection)
        return connection

    def putconn(self, connection) -> None:
        self.putbacks.append(connection)
        self._idle.append(connection)

    def close(self, timeout: float = 5.0) -> None:
        self.closed = True
        self.close_timeouts.append(timeout)


@pytest.fixture(autouse=True)
def _no_global_pool_leak():
    """Cada test arranca y termina sin pool global (evita fugas entre tests)."""
    close_pg_pool()
    yield
    close_pg_pool()


@pytest.fixture
def pg_app() -> Flask:
    """App Flask con backend PostgreSQL, sin pool todavía."""
    app = Flask("pg_hardening")
    app.config["DATABASE_URL"] = _PG_URL
    app.config["DB_BACKEND"] = "postgresql"
    return app


def _init_fake_pool(app: Flask) -> _FakePool:
    """Registra un pool falso como si lo hubiera creado init_pg_pool()."""
    fake = _FakePool(_PG_URL)
    app.extensions["pg_pool"] = fake
    pg_pool_mod._global_pool = fake
    return fake


# ============================================================
# FASE 1/2 — FUENTE ÚNICA DE VERDAD DEL POOL
# ============================================================


def test_get_pg_pool_resuelve_desde_el_contexto_de_aplicacion(pg_app):
    """Con contexto Flask activo, get_pg_pool() SIN argumentos devuelve el de la app."""
    fake = _init_fake_pool(pg_app)

    with pg_app.app_context():
        assert get_pg_pool() is fake
        assert get_pg_pool(pg_app) is fake


def test_get_pg_pool_fuera_del_contexto_usa_el_mismo_pool(pg_app):
    """Sin contexto Flask se resuelve el MISMO objeto, no una segunda copia del pool."""
    fake = _init_fake_pool(pg_app)

    assert get_pg_pool() is fake
    assert pg_pool_mod._global_pool is fake


def test_app_explicita_tiene_prioridad_sobre_el_contexto_actual():
    """La app pasada como argumento manda sobre la del contexto activo."""
    app_explicita = Flask("pg_explicita")
    app_contexto = Flask("pg_contexto")
    pool_explicito = _FakePool(_PG_URL)
    pool_contexto = _FakePool(_PG_URL)
    app_explicita.extensions["pg_pool"] = pool_explicito
    app_contexto.extensions["pg_pool"] = pool_contexto

    with app_contexto.app_context():
        assert get_pg_pool(app_explicita) is pool_explicito
        assert get_pg_pool() is pool_contexto


def test_init_pg_pool_crea_un_solo_pool_por_app(pg_app, monkeypatch):
    """Re-entradas de init_pg_pool() reutilizan el pool: nunca crean un segundo."""
    creados: list[_FakePool] = []

    def fake_create(conninfo, **kwargs):
        pool = _FakePool(conninfo, **kwargs)
        creados.append(pool)
        return pool

    monkeypatch.setattr(pg_pool_mod, "create_pg_pool", fake_create)

    primero = init_pg_pool(pg_app, open=False)
    segundo = init_pg_pool(pg_app, open=False)
    tercero = init_pg_pool(pg_app, open=False)

    assert primero is not None
    assert primero is segundo is tercero
    assert len(creados) == 1
    assert pg_app.extensions["pg_pool"] is primero
    assert pg_pool_mod._global_pool is primero


def test_init_pg_pool_reinicializa_despues_del_teardown(pg_app, monkeypatch):
    """Tras cerrar el pool, init_pg_pool() crea uno nuevo (el viejo sale de extensions)."""
    pools: list[_FakePool] = []
    monkeypatch.setattr(
        pg_pool_mod,
        "create_pg_pool",
        lambda conninfo, **kw: pools.append(_FakePool(conninfo)) or pools[-1],
    )

    primero = init_pg_pool(pg_app, open=False)
    close_pg_pool(app=pg_app)
    segundo = init_pg_pool(pg_app, open=False)

    assert primero is not None
    assert segundo is not None
    assert primero is not segundo
    assert len(pools) == 2
    assert pg_app.extensions["pg_pool"] is segundo


def _patch_pool_factory(monkeypatch):
    """Sustituye create_pg_pool() por dobles y devuelve la lista de pools creados."""
    creados: list[_FakePool] = []

    def fake_create(conninfo, **kwargs):
        pool = _FakePool(conninfo, **kwargs)
        creados.append(pool)
        return pool

    monkeypatch.setattr(pg_pool_mod, "create_pg_pool", fake_create)
    return creados


def test_init_pg_pool_sin_app_reutiliza_el_pool_global(monkeypatch):
    """Regresión PG-001: init_pg_pool(None, conninfo=...) repetido no crea pools huérfanos.

    Sin contexto Flask no hay `extensions` donde registrar el pool, así que el
    respaldo global ES el pool vigente. Cada llamada anterior creaba un pool nuevo
    que pisaba `_global_pool` sin cerrar el anterior: el pool viejo quedaba sin
    ninguna referencia que lo cerrara, con sus conexiones abiertas en el servidor.
    """
    creados = _patch_pool_factory(monkeypatch)

    primero = init_pg_pool(None, conninfo=_PG_URL, open=False)
    segundo = init_pg_pool(None, conninfo=_PG_URL, open=False)
    tercero = init_pg_pool(None, conninfo=_PG_URL, open=False)

    assert primero is not None
    assert primero is segundo is tercero
    assert len(creados) == 1, "la reentrada creó pools adicionales"
    assert pg_pool_mod._global_pool is primero
    assert primero.closed is False


def test_init_pg_pool_sin_app_cierra_el_pool_global_previo_si_cambia_el_conninfo(monkeypatch):
    """Un conninfo distinto sí necesita un pool nuevo, y el anterior se cierra."""
    creados = _patch_pool_factory(monkeypatch)
    otro_url = "postgresql://usr:pwd@localhost:5432/otra_base"

    primero = init_pg_pool(None, conninfo=_PG_URL, open=False)
    segundo = init_pg_pool(None, conninfo=otro_url, open=False)

    assert primero is not None
    assert segundo is not None
    assert primero is not segundo
    assert len(creados) == 2
    assert primero.closed is True, "el pool reemplazado quedó abierto (huérfano)"
    assert primero.close_timeouts, "el pool huérfano no llegó a cerrarse"
    assert segundo.closed is False
    assert pg_pool_mod._global_pool is segundo


def test_init_pg_pool_sin_app_no_cierra_el_pool_de_una_app(pg_app, monkeypatch):
    """El pool de una app viva no se cierra al reemplazarlo como respaldo global.

    Ese pool sigue registrado en `app.extensions` y lo cierra el teardown de la app;
    cerrarlo desde `init_pg_pool()` le rompería el servicio en caliente.
    """
    creados = _patch_pool_factory(monkeypatch)
    otro_url = "postgresql://usr:pwd@localhost:5432/otra_base"

    pool_de_app = init_pg_pool(pg_app, open=False)
    reemplazo = init_pg_pool(None, conninfo=otro_url, open=False)

    assert pool_de_app is not None
    assert reemplazo is not None
    assert pool_de_app is not reemplazo
    assert pool_de_app.closed is False, "se cerró un pool que sigue en uso por la app"
    assert pg_app.extensions["pg_pool"] is pool_de_app
    assert pg_pool_mod._global_pool is reemplazo
    assert len(creados) == 2


def test_init_pg_pool_sin_app_no_cede_el_pool_de_una_app(pg_app, monkeypatch):
    """Regresión PG-001: un caller sin app NO recibe el pool de una app.

    El contrato de este path es que el caller cierra lo que recibe
    (`close_pg_pool(pool)`). Si `init_pg_pool(None, conninfo=...)` devolviera el pool
    de una app —aun con el mismo conninfo—, ese cierre dejaría a la app apuntando a un
    pool cerrado y sus siguientes consultas morirían con `PoolClosed`.
    """
    creados = _patch_pool_factory(monkeypatch)

    pool_de_app = init_pg_pool(pg_app, open=False)
    entregado = init_pg_pool(None, conninfo=_PG_URL, open=False)

    assert pool_de_app is not None
    assert entregado is not None
    assert entregado is not pool_de_app, "un caller sin app recibió el pool de la app"
    assert pool_de_app.closed is False
    assert pg_app.extensions["pg_pool"] is pool_de_app
    assert len(creados) == 2


def test_init_pg_pool_no_crea_pool_con_sqlite():
    """Con backend SQLite no hay pool, ni en extensions ni en el respaldo global."""
    app = Flask("sqlite_app")
    app.config["DATABASE_URL"] = _SQLITE_URL
    app.config["DB_BACKEND"] = "sqlite"

    assert init_pg_pool(app, open=False) is None
    assert "pg_pool" not in app.extensions
    assert get_pg_pool(app) is None
    assert get_pg_pool() is None


def test_get_connection_devuelve_conexion_del_pool_registrado(pg_app, monkeypatch):
    """get_connection() en contexto de app entrega una conexión del pool de la app."""
    fake = _init_fake_pool(pg_app)
    monkeypatch.setenv("DATABASE_URL", _PG_URL)

    with pg_app.app_context():
        connection = dbmod.get_connection()

        assert isinstance(connection, PgConnectionProxy)
        assert connection._pool is fake
        assert fake.checkouts == [connection._conn]

        connection.close()
        assert fake.putbacks == [connection._conn]


def test_get_connection_fuera_de_contexto_no_levanta_runtime_error(pg_app, monkeypatch):
    """Regresión del bug app.extensions/_global_pool: get_connection() sin contexto
    Flask debe encontrar el pool de create_app() y noraising RuntimeError."""
    fake = _init_fake_pool(pg_app)
    monkeypatch.setattr(dbmod, "get_backend", lambda: "postgresql")
    monkeypatch.setenv("DATABASE_URL", _PG_URL)
    monkeypatch.setenv("FLASK_ENV", "development")

    connection = dbmod.get_connection()
    try:
        assert isinstance(connection, PgConnectionProxy)
        assert connection._pool is fake
    finally:
        connection.close()


def test_get_connection_sin_pool_sigue_levantando_runtime_error(monkeypatch):
    """Sin pool no hay conexión: el contrato de error se mantiene."""
    monkeypatch.setenv("DATABASE_URL", _PG_URL)
    monkeypatch.setenv("FLASK_ENV", "development")
    monkeypatch.setattr(dbmod, "get_backend", lambda: "postgresql")

    with pytest.raises(RuntimeError, match="no está inicializado"):
        dbmod.get_connection()


def test_sqlite_sigue_funcionando_exactamente_igual(monkeypatch, tmp_path):
    """SQLite no se ve afectado: sqlite3.Row, PRAGMAs y ausencia de pool."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DB_BACKEND", "sqlite")
    monkeypatch.setenv("FLASK_ENV", "development")
    monkeypatch.setattr(dbmod, "DATABASE_PATH", tmp_path / "appointments.db")

    connection = dbmod.get_connection()
    try:
        assert isinstance(connection, sqlite3.Connection)
        assert connection.row_factory is sqlite3.Row
        assert get_pg_pool() is None
        assert pg_pool_mod._global_pool is None
    finally:
        connection.close()


# ============================================================
# FASE 3/8 — CONFIGURACIÓN DE SESIÓN (timezone + lock_timeout)
# ============================================================


def test_configure_pg_session_fija_timezone_utc_y_lock_timeout():
    """Cada conexión nueva recibe timezone=UTC, lock_timeout y statement_timeout con valores fijos."""
    connection = _FakeConn()

    configure_pg_session(connection)

    assert connection.executed == [
        ("SELECT set_config('TimeZone', %s, false)", ("UTC",)),
        ("SELECT set_config('lock_timeout', %s, false)", ("5s",)),
        ("SELECT set_config('statement_timeout', %s, false)", ("30s",)),
    ]
    # Los set_config(.., false) son de SESIÓN: se aplican en autocommit y no
    # pueden quedar pendientes de un COMMIT posterior de la aplicación.
    assert connection.autocommit is False


def test_constantes_de_sesion_documentan_los_valores_esperados():
    """Los valores por defecto son los que los tests de integración verifican."""
    assert PG_SESSION_TIMEZONE == "UTC"
    assert PG_LOCK_TIMEOUT == "5s"
    assert PG_STATEMENT_TIMEOUT == "30s"


def test_create_pg_pool_registra_el_configurador_de_sesion(monkeypatch):
    """El pool recibe `configure`: psycopg lo aplica a cada conexión nueva."""
    captured: dict = {}

    def fake_pool_class(**kwargs):
        captured.update(kwargs)
        return _FakePool(kwargs.get("conninfo"))

    monkeypatch.setattr(pg_pool_mod.psycopg_pool, "ConnectionPool", fake_pool_class)

    create_pg_pool(_PG_URL, open=False)

    assert captured["configure"] is configure_pg_session


def test_create_pg_pool_respeta_un_configurador_propio(monkeypatch):
    """Un caller puede sustituir el configurador (mismo punto de extensión)."""
    captured: dict = {}

    def custom(conn):
        return None

    def fake_pool_class(**kwargs):
        captured.update(kwargs)
        return _FakePool(kwargs.get("conninfo"))

    monkeypatch.setattr(pg_pool_mod.psycopg_pool, "ConnectionPool", fake_pool_class)

    create_pg_pool(_PG_URL, open=False, configure=custom)

    assert captured["configure"] is custom


# ============================================================
# FASE 5/6 — TEARDOWN DEL POOL
# ============================================================


def test_teardown_cierra_el_pool_y_limpia_la_app(pg_app):
    """El teardown cierra el pool y lo retira de la app (no queda pool muerto)."""
    fake = _init_fake_pool(pg_app)

    shutdown = register_pg_pool_teardown(pg_app)
    try:
        assert fake.closed is False

        shutdown()

        assert fake.closed is True
        assert fake.close_timeouts == [5.0]
        assert "pg_pool" not in pg_app.extensions
        assert get_pg_pool(pg_app) is None
        assert pg_pool_mod._global_pool is None
    finally:
        atexit.unregister(shutdown)


def test_teardown_es_idempotente(pg_app):
    """Ejecutar el teardown dos veces no rompe ni intenta cerrar de nuevo."""
    fake = _init_fake_pool(pg_app)

    shutdown = register_pg_pool_teardown(pg_app)
    try:
        shutdown()
        shutdown()
        shutdown()

        assert fake.closed is True
        assert fake.close_timeouts == [5.0]
    finally:
        atexit.unregister(shutdown)


def test_teardown_no_cierra_el_pool_de_otra_app(pg_app):
    """El teardown de una app jamás toca el pool de otra instancia."""
    otra = Flask("pg_otra")
    otra.config["DATABASE_URL"] = _PG_URL
    pool_otra = _init_fake_pool(otra)
    fake_esta = _init_fake_pool(pg_app)
    assert pool_otra is not fake_esta

    shutdown = register_pg_pool_teardown(pg_app)
    try:
        shutdown()

        assert fake_esta.closed is True
        assert pool_otra.closed is False
        assert get_pg_pool(otra) is pool_otra
    finally:
        atexit.unregister(shutdown)
        close_pg_pool(app=otra)


def test_teardown_queda_registrado_en_atexit(pg_app, monkeypatch):
    """El cierre se engancha al hook de fin de proceso (waitress + systemd/SIGTERM)."""
    registrados: list = []
    monkeypatch.setattr(atexit, "register", registrados.append)

    shutdown = register_pg_pool_teardown(pg_app)

    assert registrados == [shutdown]

    # El callable registrado es el que cierra el pool, no un simple registro.
    fake = _init_fake_pool(pg_app)
    registrados[0]()
    assert fake.closed is True


def test_teardown_no_se_engancha_a_teardown_appcontext(pg_app):
    """No se usa teardown_appcontext: cerraría el pool al final de cada request."""
    assert not pg_app.teardown_appcontext_funcs


# ============================================================
# FASE 5/6 — create_app() CONECTA INIT Y TEARDOWN
# ============================================================

# Guardas de create_app()/build_config() que dependen del entorno: se aíslan para
# que un FLASK_ENV=production filtrado por otro test no dispare sus RuntimeError.
_ENV_KEYS = (
    "FLASK_ENV",
    "DB_BACKEND",
    "SECRET_KEY",
    "ADMIN_PASSWORD",
    "ADMIN_PASSWORD_HASH",
    "COOKIE_SECURE",
    "TRUSTED_PROXY_COUNT",
    "SESSION_LIFETIME_SECONDS",
)


def _isolate_env(monkeypatch) -> None:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("FLASK_ENV", "development")
    monkeypatch.setenv("DB_BACKEND", "sqlite")


@pytest.fixture
def fake_create_app(monkeypatch, tmp_path):
    """Prepara create_app() con backend PostgreSQL sin tocar la red ni SQLite."""
    _isolate_env(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setattr(dbmod, "DATABASE_PATH", tmp_path / "appointments.db")
    importlib.import_module("app")  # create_app() requiere la fachada importada

    pools: list[_FakePool] = []
    monkeypatch.setattr(
        pg_pool_mod,
        "create_pg_pool",
        lambda conninfo, **kw: pools.append(_FakePool(conninfo, **kw)) or pools[-1],
    )
    monkeypatch.setattr(dbmod, "init_database", lambda backend=None: None)

    registrados: list = []
    monkeypatch.setattr(atexit, "register", registrados.append)
    monkeypatch.setenv("DATABASE_URL", _PG_URL)
    monkeypatch.setenv("DB_BACKEND", "postgresql")
    return pools, registrados


def test_create_app_registra_pool_y_teardown(fake_create_app):
    """create_app() deja el pool en extensions y su teardown registrado."""
    pools, registrados = fake_create_app
    from application import create_app

    app = create_app()

    assert app.config["DB_BACKEND"] == "postgresql"
    assert len(pools) == 1
    assert app.extensions["pg_pool"] is pools[0]
    assert get_pg_pool(app) is pools[0]

    # El teardown registrado por create_app() cierra ese mismo pool.
    assert len(registrados) == 1
    registrados[0]()
    assert pools[0].closed is True
    assert "pg_pool" not in app.extensions


def test_create_app_con_sqlite_no_registra_teardown(monkeypatch, tmp_path):
    """SQLite no abre pool ni registra ningún teardown."""
    _isolate_env(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("DB_BACKEND", "sqlite")
    monkeypatch.setattr(dbmod, "DATABASE_PATH", tmp_path / "appointments.db")
    monkeypatch.setattr(dbmod, "init_database", lambda backend=None: None)
    registrados: list = []
    monkeypatch.setattr(atexit, "register", registrados.append)

    importlib.import_module("app")
    from application import create_app

    app = create_app()

    assert app.config["DB_BACKEND"] == "sqlite"
    assert "pg_pool" not in app.extensions
    assert get_pg_pool(app) is None
    assert registrados == []


# ============================================================
# ETAPA 14I — SEMÁNTICA DE get_pg_pool() PARA CLI, APPS MÚLTIPLES Y open=False
# ============================================================


def test_scripts_cli_conservan_el_acceso_al_pool_global(monkeypatch):
    """Sin contexto Flask (scripts CLI) el respaldo global sigue siendo el pool vigente."""
    creados = _patch_pool_factory(monkeypatch)

    pool = init_pg_pool(None, conninfo=_PG_URL, open=False)

    assert pool is not None
    assert len(creados) == 1
    assert get_pg_pool() is pool, "el script CLI perdió el acceso al pool global"
    assert pg_pool_mod._global_pool is pool

    close_pg_pool()
    assert get_pg_pool() is None
    assert pool.closed is True


def test_dos_aplicaciones_postgresql_conservan_pools_independientes(monkeypatch):
    """Cada app PostgreSQL usa SU pool; una app sin pool nunca cae a otro residual."""
    app_a = Flask("pg_app_a")
    app_a.config["DATABASE_URL"] = _PG_URL
    app_a.config["DB_BACKEND"] = "postgresql"
    pool_a = _FakePool(_PG_URL)
    app_a.extensions["pg_pool"] = pool_a

    app_b = Flask("pg_app_b")
    app_b.config["DATABASE_URL"] = _PG_URL
    app_b.config["DB_BACKEND"] = "postgresql"
    pool_b = _FakePool(_PG_URL)
    app_b.extensions["pg_pool"] = pool_b

    with app_a.app_context():
        assert get_pg_pool() is pool_a
    with app_b.app_context():
        assert get_pg_pool() is pool_b
    assert get_pg_pool(app_a) is pool_a
    assert get_pg_pool(app_b) is pool_b

    residual = _FakePool(_PG_URL)
    monkeypatch.setattr(pg_pool_mod, "_global_pool", residual)
    app_sin_pool = Flask("pg_app_sin_pool")
    app_sin_pool.config["DATABASE_URL"] = _PG_URL
    app_sin_pool.config["DB_BACKEND"] = "postgresql"
    with app_sin_pool.app_context():
        assert get_pg_pool() is None, "una app sin pool recibió un pool residual"


def test_pool_creado_con_open_false_conserva_su_contrato(monkeypatch):
    """Los pools open=False siguen siendo vigentes: se crean, reutilizan y cierran."""
    pool = init_pg_pool(None, conninfo=_PG_URL, open=False)

    assert pool is not None
    assert get_pg_pool() is pool
    assert init_pg_pool(None, conninfo=_PG_URL, open=False) is pool
    assert pg_pool_mod._global_pool is pool

    with pytest.raises(PoolClosed):
        pool.getconn()

    close_pg_pool(pool)
    assert get_pg_pool() is None
    close_pg_pool(pool)


class TestSplitSqlDollarTags:
    """S6353: el tag de dollar-quoting se restringe a identificadores ASCII.

    La expresión vigente es ``[A-Za-z_]\\w*`` con ``re.ASCII``; sin el flag,
    ``\\w`` aceptaría letras Unicode (p. ej. la ``ñ``) que antes se rechazaban.
    Si el tag no es un delimitador válido, el ``;`` interno sí separa sentencias.
    """

    def test_tag_with_letter_start_is_a_delimiter(self):
        stmts = pg_pool_mod.split_sql_statements("SELECT $abc$1;2$abc$; SELECT 3")
        assert stmts == ["SELECT $abc$1;2$abc$", "SELECT 3"]

    def test_tag_with_underscore_and_digits_is_a_delimiter(self):
        stmts = pg_pool_mod.split_sql_statements("SELECT $_a1$1;2$_a1$; SELECT 3")
        assert stmts == ["SELECT $_a1$1;2$_a1$", "SELECT 3"]

    def test_empty_tag_is_a_delimiter(self):
        stmts = pg_pool_mod.split_sql_statements("SELECT $$1;2$$; SELECT 3")
        assert stmts == ["SELECT $$1;2$$", "SELECT 3"]

    def test_tag_starting_with_digit_is_not_a_delimiter(self):
        stmts = pg_pool_mod.split_sql_statements("SELECT $1abc$1;2$1abc$; SELECT 3")
        assert len(stmts) == 3
        assert stmts[0] == "SELECT $1abc$1"

    def test_tag_with_hyphen_is_not_a_delimiter(self):
        stmts = pg_pool_mod.split_sql_statements("SELECT $a-b$1;2$a-b$; SELECT 3")
        assert len(stmts) == 3
        assert stmts[0] == "SELECT $a-b$1"

    def test_tag_with_unicode_letter_is_not_a_delimiter(self):
        stmts = pg_pool_mod.split_sql_statements("SELECT $añadir$1;2$añadir$; SELECT 3")
        assert len(stmts) == 3
        assert stmts[0] == "SELECT $añadir$1"
