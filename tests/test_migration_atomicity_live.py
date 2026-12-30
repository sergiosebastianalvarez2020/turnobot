"""Migración por lotes contra PostgreSQL descartable, con rollback verificable."""

import sqlite3
from contextlib import closing
from datetime import date

import psycopg
import pytest

from database.migrator import (
    MigrationError,
    MigrationTargetNotEmptyError,
    migrate_sqlite_to_postgres,
)
from database.pg_pool import adapt_query_for_postgres


def test_dry_run_rollback_and_sequence_on_real_postgres(pg_test_database, tmp_path):
    source = tmp_path / "source.sqlite"
    with closing(sqlite3.connect(source)) as db:
        db.execute(
            "CREATE TABLE s05_entries(id INTEGER PRIMARY KEY, enabled INTEGER, "
            "day TEXT, amount INTEGER)"
        )
        db.executemany(
            "INSERT INTO s05_entries VALUES (?, ?, ?, ?)",
            [(4, 1, "2027-01-01", 100), (9, 0, "2027-01-02", -1)],
        )
        db.commit()
    with psycopg.connect(pg_test_database, autocommit=True) as pg:
        pg.execute(
            "CREATE TABLE s05_entries(id SERIAL PRIMARY KEY, enabled BOOLEAN, "
            "day DATE, amount INTEGER CHECK (amount > 0))"
        )
        dry = migrate_sqlite_to_postgres(
            source, pg_test_database, dry_run=True, table_order=["s05_entries"]
        )
        assert dry.total_rows_read == 2
        assert pg.execute("SELECT count(*) FROM s05_entries").fetchone()[0] == 0
        with pytest.raises(MigrationError, match="revertida"):
            migrate_sqlite_to_postgres(
                source, pg_test_database, batch_size=1, table_order=["s05_entries"]
            )
        assert pg.execute("SELECT count(*) FROM s05_entries").fetchone()[0] == 0
        with closing(sqlite3.connect(source)) as db:
            db.execute("UPDATE s05_entries SET amount=200 WHERE id=9")
            db.commit()
        report = migrate_sqlite_to_postgres(
            source, pg_test_database, batch_size=1, table_order=["s05_entries"]
        )
        assert report.total_rows_inserted == 2
        assert pg.execute(
            "SELECT enabled, day, amount FROM s05_entries ORDER BY id"
        ).fetchall() == [(True, date(2027, 1, 1), 100), (False, date(2027, 1, 2), 200)]
        assert (
            pg.execute(
                "INSERT INTO s05_entries(enabled, day, amount) VALUES (true, '2027-01-03', 1) RETURNING id"
            ).fetchone()[0]
            > 9
        )
        with pytest.raises(MigrationTargetNotEmptyError):
            migrate_sqlite_to_postgres(source, pg_test_database, table_order=["s05_entries"])


def test_postgres_executes_placeholders_outside_dollar_quotes_and_comments(pg_test_database):
    sql = "SELECT $tag$literal ?$tag$, ?::int /* outer /* ? */ end */"
    adapted, params = adapt_query_for_postgres(sql, (42,))
    with psycopg.connect(pg_test_database) as connection:
        assert connection.execute(adapted, params).fetchone() == ("literal ?", 42)
