"""Tests de cobertura para database.migrator y database.pg_pool.

Cubre funciones sin pruebas previas para elevar la cobertura de New Code
en SonarCloud, especialmente:
- database.migrator._validate_self_fk_source
- database.migrator._migrate_self_fks
- database.pg_pool.split_sql_statements

Todos los tests usan dobles de prueba: sin PostgreSQL real, sin SQLite real
para las funciones que no lo necesitan, y conexiones SQLite en memoria para
las que sí.
"""

from __future__ import annotations

import sqlite3

import pytest

import database.migrator as migrator
import database.pg_pool as pg_pool

# ============================================================
# Helpers para _validate_self_fk_source y _migrate_self_fks
# ============================================================


class _FakePGCursor:
    """Cursor simulado para _migrate_self_fks.

    Tiene referencia a la conexión para que ejecutemany() también registre
    en conn.executed.
    """

    def __init__(self, rows=None, conn=None):
        self._rows = list(rows or [])
        self.executed: list[str] = []
        self._conn = conn

    def execute(self, sql: str, params=None):
        self.executed.append(sql)

    def executemany(self, sql: str, params=None):
        self.executed.append(sql)
        if self._conn is not None:
            self._conn.executed.append(sql)

    def fetchall(self):
        return self._rows

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakePGConnection:
    """Conexión PostgreSQL simulada mínima para _migrate_self_fks.

    Simula information_schema.columns para devolver las columnas
    que existen en cada tabla de PostgreSQL.
    """

    def __init__(self, pg_columns=None):
        self.executed: list[str] = []
        self.committed = False
        self._pg_columns = pg_columns or {}  # table_name -> [col1, col2, ...]

    def cursor(self):
        return _FakePGCursor([], conn=self)

    def execute(self, sql: str, params=None):
        self.executed.append(sql)
        # information_schema.columns query: devolver columnas de la tabla
        if "INFORMATION_SCHEMA.COLUMNS" in sql.upper():
            table_name = params[0] if params else None
            cols = self._pg_columns.get(table_name, [])
            return _FakePGCursor([(c,) for c in cols], conn=self)
        return _FakePGCursor([], conn=self)

    def commit(self):
        self.committed = True


def _make_sqlite_conn() -> sqlite3.Connection:
    """Crea una conexión SQLite en memoria limpia."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    return conn


def _create_customers_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            status TEXT,
            merged_into_id INTEGER
        )
        """
    )


def _create_customer_sessions_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE customer_sessions (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER,
            rotated_from_id INTEGER
        )
        """
    )


def _create_plain_table(conn: sqlite3.Connection, name: str) -> None:
    conn.execute(f"CREATE TABLE {name} (id INTEGER PRIMARY KEY, value TEXT)")


# ============================================================
# Pruebas para _validate_self_fk_source
# ============================================================


class TestValidateSelfFkSource:
    def test_customers_table_does_not_exist_no_error(self):
        conn = _make_sqlite_conn()
        migrator._validate_self_fk_source(conn)

    def test_customers_table_valid_no_merged_no_error(self):
        conn = _make_sqlite_conn()
        _create_customers_table(conn)
        conn.execute("INSERT INTO customers (id, status) VALUES (1, 'active')")
        conn.commit()
        migrator._validate_self_fk_source(conn)

    def test_customers_merged_without_merged_into_id_raises(self):
        conn = _make_sqlite_conn()
        _create_customers_table(conn)
        conn.execute(
            "INSERT INTO customers (id, status, merged_into_id) VALUES (1, 'merged', NULL)"
        )
        conn.commit()
        with pytest.raises(migrator.MigrationError, match="merged_into_id"):
            migrator._validate_self_fk_source(conn)

    def test_customers_merged_into_id_present_not_merged_raises(self):
        conn = _make_sqlite_conn()
        _create_customers_table(conn)
        conn.execute("INSERT INTO customers (id, status, merged_into_id) VALUES (1, 'active', 2)")
        conn.commit()
        with pytest.raises(migrator.MigrationError, match="merged_into_id"):
            migrator._validate_self_fk_source(conn)

    def test_customers_self_reference_raises(self):
        conn = _make_sqlite_conn()
        _create_customers_table(conn)
        conn.execute("INSERT INTO customers (id, status, merged_into_id) VALUES (1, 'merged', 1)")
        conn.commit()
        with pytest.raises(migrator.MigrationError, match="autorreferencia"):
            migrator._validate_self_fk_source(conn)

    def test_customers_merged_valid_merged_into_id_no_error(self):
        conn = _make_sqlite_conn()
        _create_customers_table(conn)
        conn.execute("INSERT INTO customers (id, status, merged_into_id) VALUES (1, 'merged', 2)")
        conn.commit()
        migrator._validate_self_fk_source(conn)

    def test_customer_sessions_table_does_not_exist_no_error(self):
        conn = _make_sqlite_conn()
        _create_customers_table(conn)
        migrator._validate_self_fk_source(conn)

    def test_customer_sessions_self_reference_raises(self):
        conn = _make_sqlite_conn()
        _create_customers_table(conn)
        _create_customer_sessions_table(conn)
        conn.execute("INSERT INTO customer_sessions (id, rotated_from_id) VALUES (1, 1)")
        conn.commit()
        with pytest.raises(migrator.MigrationError, match="autorreferencia"):
            migrator._validate_self_fk_source(conn)

    def test_customer_sessions_without_rotated_from_id_column_no_error(self):
        conn = _make_sqlite_conn()
        _create_customers_table(conn)
        conn.execute("CREATE TABLE customer_sessions (id INTEGER PRIMARY KEY, customer_id INTEGER)")
        conn.execute("INSERT INTO customer_sessions (id, customer_id) VALUES (1, 100)")
        conn.commit()
        migrator._validate_self_fk_source(conn)

    def test_customer_sessions_valid_rotated_from_id_no_error(self):
        conn = _make_sqlite_conn()
        _create_customers_table(conn)
        _create_customer_sessions_table(conn)
        conn.execute("INSERT INTO customer_sessions (id, rotated_from_id) VALUES (1, 2)")
        conn.commit()
        migrator._validate_self_fk_source(conn)

    def test_table_not_in_self_fk_columns_ignored(self):
        conn = _make_sqlite_conn()
        _create_plain_table(conn, "other_table")
        conn.execute("INSERT INTO other_table (id, value) VALUES (1, 'x')")
        conn.commit()
        migrator._validate_self_fk_source(conn)

    def test_empty_database_no_error(self):
        conn = _make_sqlite_conn()
        migrator._validate_self_fk_source(conn)


# ============================================================
# Pruebas para _migrate_self_fks
# ============================================================


class TestMigrateSelfFks:
    def test_table_not_in_self_fk_columns_skipped(self):
        conn_sqlite = _make_sqlite_conn()
        _create_plain_table(conn_sqlite, "other_table")
        conn_sqlite.execute("INSERT INTO other_table (id, value) VALUES (1, 'x')")
        conn_sqlite.commit()
        conn_pg = _FakePGConnection()
        migrator._migrate_self_fks(conn_sqlite, conn_pg, ["other_table"])
        update_calls = [s for s in conn_pg.executed if "UPDATE" in s.upper()]
        assert update_calls == []

    def test_sqlite_table_does_not_exist_skipped(self):
        conn_sqlite = _make_sqlite_conn()
        conn_pg = _FakePGConnection()
        migrator._migrate_self_fks(conn_sqlite, conn_pg, ["customers"])
        update_calls = [s for s in conn_pg.executed if "UPDATE" in s.upper()]
        assert update_calls == []

    def test_sqlite_column_missing_raises(self):
        conn_sqlite = _make_sqlite_conn()
        _create_customers_table(conn_sqlite)
        conn_sqlite.execute("ALTER TABLE customers DROP COLUMN merged_into_id")
        conn_sqlite.commit()
        conn_pg = _FakePGConnection(pg_columns={"customers": ["id", "status", "merged_into_id"]})
        with pytest.raises(migrator.MigrationError, match="merged_into_id"):
            migrator._migrate_self_fks(conn_sqlite, conn_pg, ["customers"])

    def test_customers_no_rows_no_updates(self):
        conn_sqlite = _make_sqlite_conn()
        _create_customers_table(conn_sqlite)
        conn_sqlite.execute("INSERT INTO customers (id, status) VALUES (1, 'active')")
        conn_sqlite.commit()
        conn_pg = _FakePGConnection(pg_columns={"customers": ["id", "status", "merged_into_id"]})
        migrator._migrate_self_fks(conn_sqlite, conn_pg, ["customers"])
        update_calls = [s for s in conn_pg.executed if "UPDATE" in s.upper()]
        assert update_calls == []

    def test_customers_merge_rows_updated(self):
        conn_sqlite = _make_sqlite_conn()
        _create_customers_table(conn_sqlite)
        conn_sqlite.execute(
            "INSERT INTO customers (id, status, merged_into_id) VALUES (1, 'merged', 2)"
        )
        conn_sqlite.execute(
            "INSERT INTO customers (id, status, merged_into_id) VALUES (2, 'merged', 3)"
        )
        conn_sqlite.commit()
        conn_pg = _FakePGConnection(pg_columns={"customers": ["id", "status", "merged_into_id"]})
        migrator._migrate_self_fks(conn_sqlite, conn_pg, ["customers"])
        update_calls = [s for s in conn_pg.executed if "UPDATE" in s.upper()]
        assert len(update_calls) == 1
        sql = update_calls[0]
        assert '"merged_into_id" = %s' in sql
        assert '"status" = %s' in sql
        assert 'WHERE "id" = %s' in sql

    def test_customer_sessions_no_rows_no_updates(self):
        conn_sqlite = _make_sqlite_conn()
        _create_customer_sessions_table(conn_sqlite)
        conn_sqlite.execute("INSERT INTO customer_sessions (id, customer_id) VALUES (1, 100)")
        conn_sqlite.commit()
        conn_pg = _FakePGConnection(
            pg_columns={"customer_sessions": ["id", "customer_id", "rotated_from_id"]}
        )
        migrator._migrate_self_fks(conn_sqlite, conn_pg, ["customer_sessions"])
        update_calls = [s for s in conn_pg.executed if "UPDATE" in s.upper()]
        assert update_calls == []

    def test_customer_sessions_rows_updated(self):
        conn_sqlite = _make_sqlite_conn()
        _create_customer_sessions_table(conn_sqlite)
        conn_sqlite.execute(
            "INSERT INTO customer_sessions (id, customer_id, rotated_from_id) VALUES (1, 100, 200)"
        )
        conn_sqlite.commit()
        conn_pg = _FakePGConnection(
            pg_columns={"customer_sessions": ["id", "customer_id", "rotated_from_id"]}
        )
        migrator._migrate_self_fks(conn_sqlite, conn_pg, ["customer_sessions"])
        update_calls = [s for s in conn_pg.executed if "UPDATE" in s.upper()]
        assert len(update_calls) == 1
        sql = update_calls[0]
        assert 'UPDATE "customer_sessions" SET "rotated_from_id" = %s WHERE "id" = %s' in sql

    def test_customer_sessions_column_missing_in_pg_raises(self):
        conn_sqlite = _make_sqlite_conn()
        _create_customer_sessions_table(conn_sqlite)
        conn_sqlite.execute(
            "INSERT INTO customer_sessions (id, customer_id, rotated_from_id) VALUES (1, 100, 200)"
        )
        conn_sqlite.commit()
        # PG tiene la tabla pero SIN la columna rotated_from_id
        conn_pg = _FakePGConnection(pg_columns={"customer_sessions": ["id", "customer_id"]})
        with pytest.raises(migrator.MigrationError, match="rotated_from_id"):
            migrator._migrate_self_fks(conn_sqlite, conn_pg, ["customer_sessions"])


# ============================================================
# Pruebas para split_sql_statements
# ============================================================


class TestSplitSqlStatements:
    def test_empty_sql_returns_empty(self):
        assert pg_pool.split_sql_statements("") == []

    def test_whitespace_only_sql_returns_empty(self):
        assert pg_pool.split_sql_statements("   \n\t  ") == []

    def test_single_statement_no_semicolon(self):
        result = pg_pool.split_sql_statements("SELECT 1")
        assert result == ["SELECT 1"]

    def test_single_statement_with_semicolon(self):
        result = pg_pool.split_sql_statements("SELECT 1;")
        assert result == ["SELECT 1"]

    def test_multiple_statements(self):
        result = pg_pool.split_sql_statements("SELECT 1; SELECT 2; SELECT 3")
        assert result == ["SELECT 1", "SELECT 2", "SELECT 3"]

    def test_semicolon_inside_single_quoted_literal_not_split(self):
        result = pg_pool.split_sql_statements("SELECT 'a;b'; SELECT 2")
        assert result == ["SELECT 'a;b'", "SELECT 2"]

    def test_dollar_quoted_block_no_tag(self):
        sql = "CREATE FUNCTION f() RETURNS void AS $$ SELECT 1; $$ LANGUAGE sql;"
        result = pg_pool.split_sql_statements(sql)
        assert len(result) == 1
        assert "$$" in result[0]

    def test_dollar_quoted_block_with_tag(self):
        sql = "CREATE FUNCTION f() RETURNS void AS $function$ SELECT 1; $function$ LANGUAGE sql;"
        result = pg_pool.split_sql_statements(sql)
        assert len(result) == 1
        assert "$function$" in result[0]

    def test_invalid_dollar_tag_not_recognized(self):
        sql = "SELECT $invalid-tag$; SELECT 2"
        result = pg_pool.split_sql_statements(sql)
        assert len(result) == 2
        assert result[0] == "SELECT $invalid-tag$"

    def test_single_line_comment_consumed_not_separate(self):
        """Comentarios de línea se consumen como parte de la sentencia anterior,
        no generan sentencia separada."""
        result = pg_pool.split_sql_statements("SELECT 1; -- comentario\nSELECT 2;")
        assert result == ["SELECT 1", "SELECT 2"]

    def test_block_comment_consumed_not_separate(self):
        """Comentarios de bloque se consumen como parte de la sentencia anterior."""
        result = pg_pool.split_sql_statements("SELECT 1; /* comentario de bloque */ SELECT 2;")
        assert result == ["SELECT 1", "SELECT 2"]

    def test_dollar_quote_inside_single_quoted_literal(self):
        result = pg_pool.split_sql_statements("SELECT '$$'; SELECT 2")
        assert result == ["SELECT '$$'", "SELECT 2"]

    def test_unclosed_dollar_quoted_block(self):
        """Bloque dólar sin cierre se toma hasta el final como una sentencia."""
        sql = "SELECT $$unterminated"
        result = pg_pool.split_sql_statements(sql)
        assert len(result) == 1
        assert result[0] == sql

    def test_multiple_statements_with_dollar_blocks_and_comments(self):
        sql = (
            "SELECT 1;\n"
            "-- comentario de línea\n"
            "SELECT 2;\n"
            "CREATE FUNCTION f() RETURNS void AS $$ SELECT 3; $$ LANGUAGE sql;\n"
            "/* comentario de bloque */\n"
            "SELECT 4;"
        )
        result = pg_pool.split_sql_statements(sql)
        assert len(result) == 4
        assert result[0] == "SELECT 1"
        assert result[1] == "SELECT 2"
        assert "$$ SELECT 3; $$" in result[2]
        assert result[3] == "SELECT 4"

    def test_dollar_quoted_block_with_empty_tag(self):
        """$$ sin cierre se toma hasta el final como una sentencia."""
        sql = "SELECT $$; SELECT 2"
        result = pg_pool.split_sql_statements(sql)
        assert len(result) == 1
        assert result[0] == sql

    def test_consecutive_semicolons(self):
        result = pg_pool.split_sql_statements("SELECT 1;;SELECT 2")
        assert result == ["SELECT 1", "SELECT 2"]
