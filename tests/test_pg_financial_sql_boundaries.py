"""El adaptador SQL debe preservar datos y convertir booleanos por columna."""

import sqlite3

import psycopg
import pytest

from database.pg_pool import adapt_query_for_postgres, translate_pg_error

pytestmark = pytest.mark.no_pg


@pytest.mark.parametrize(
    "literal",
    [
        "'active = 1 ?'",
        "'it''s active = 1 ?'",
        "$tag$active = 1 ?$tag$",
        "$$active = 1 ?$$",
        "/* outer /* active = 1 ? */ inner */",
        "-- active = 1 ?\n",
    ],
)
def test_sql_adapter_preserves_literals_and_comments(literal):
    query = f"SELECT {literal} 1 FROM businesses WHERE active = 1 AND id = ?"
    adapted, params = adapt_query_for_postgres(query, (7,))
    assert literal in adapted
    assert "active IS TRUE" in adapted
    assert "id = %s" in adapted
    assert params == (7,)


def test_multirow_insert_converts_only_boolean_parameters():
    query = 'INSERT INTO "businesses" ("active", name, "enabled") VALUES (?, ?, 0), (?, ?, 1)'
    adapted, params = adapt_query_for_postgres(query, (1, "Uno", 0, "Dos"))
    assert params == (True, "Uno", False, "Dos")
    assert "false" in adapted
    assert "true" in adapted


def test_nested_values_and_quoted_columns_preserve_parameter_positions():
    query = (
        'INSERT INTO "billing"."businesses" ("active", name, "enabled") '
        "VALUES (?, COALESCE(?, 'a,b)'), ?), (?, ?, ?)"
    )
    adapted, params = adapt_query_for_postgres(query, (1, "Uno", 0, 0, "Dos", 1))
    assert params == (True, "Uno", False, False, "Dos", True)
    assert "COALESCE(%s, 'a,b)')" in adapted


def test_update_converts_boolean_parameters_after_nested_expression():
    query = 'UPDATE businesses SET name = COALESCE(?, ?), "active" = ?, "enabled" = ? WHERE id = ?'
    _, params = adapt_query_for_postgres(query, ("Uno", "Dos", 1, 0, 7))
    assert params == ("Uno", "Dos", True, False, 7)


@pytest.mark.parametrize(
    "error,expected",
    [
        (psycopg.errors.UniqueViolation, sqlite3.IntegrityError),
        (psycopg.errors.UndefinedTable, sqlite3.ProgrammingError),
        (psycopg.errors.ConnectionFailure, sqlite3.OperationalError),
    ],
)
def test_database_errors_keep_sqlite_contract(error, expected):
    translated = translate_pg_error(error("failure"))
    assert isinstance(translated, expected)
