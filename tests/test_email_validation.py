"""Tests de la validación de email compartida y de sus tres puntos de uso."""

from unittest import mock

import pytest

import database.database as database_module
import email_validation
import routes.auth_public as auth_public_module
import services.appointments as appointments_module
from email_validation import EMAIL_PATTERN, MAX_EMAIL_LENGTH, is_valid_email

pytestmark = pytest.mark.no_pg

VALID_EMAILS = [
    "ana@example.com",
    "ana.fase2b@example.com",
    "usuario+etiqueta@sub.example.co",
    "a@b.c",
    "UPPER@Example.COM",
    "user_name@example-domain.com",
    "ñandú@ejemplo.com",
]

INVALID_EMAILS = [
    "",
    "sin-arroba.com",
    "a@@b.com",
    "a@b@c.com",
    "a@b",
    "a@.com",
    "a@b.",
    "a@b..com",
    "@b.com",
    "a@",
    "a b@c.com",
    "a@b c.com",
    "a\n@b.com",
    "a@b.com\n",
    "a@b.com ",
    " a@b.com",
]


@pytest.mark.parametrize("email", VALID_EMAILS)
def test_valid_emails_are_accepted(email):
    assert is_valid_email(email) is True


@pytest.mark.parametrize("email", INVALID_EMAILS)
def test_invalid_emails_are_rejected(email):
    assert is_valid_email(email) is False


def test_non_string_values_are_rejected():
    for value in (None, 123, b"a@b.com", ["a@b.com"]):
        assert is_valid_email(value) is False


def test_length_limit_boundary():
    suffix = "@example.com"
    at_limit = "a" * (MAX_EMAIL_LENGTH - len(suffix)) + suffix
    assert len(at_limit) == MAX_EMAIL_LENGTH
    assert is_valid_email(at_limit) is True
    assert is_valid_email(at_limit + "a") is False


def test_length_is_checked_before_regex():
    with mock.patch.object(email_validation, "_EMAIL_RE") as regex:
        assert is_valid_email("a" * (MAX_EMAIL_LENGTH + 1)) is False
    regex.fullmatch.assert_not_called()


@pytest.mark.parametrize(
    ("email", "expected"),
    [
        ("a@" + "b." * 120 + " ", False),
        ("a@" + "b." * 120 + ".", False),
        ("a@" + "b" * 200 + ".." + "c", False),
        ("a" * 200 + "@b.com", True),
        ("a@" + ".".join(["b"] * 100), True),
    ],
)
def test_adversarial_dot_heavy_inputs(email, expected):
    assert is_valid_email(email) is expected


def test_pattern_keeps_explicit_domain_separators():
    """Guard de regresión: las etiquetas no pueden consumir el punto separador."""
    assert EMAIL_PATTERN == r"[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+"


def test_entry_points_use_the_shared_validator():
    assert database_module.is_valid_email is is_valid_email
    assert auth_public_module.is_valid_email is is_valid_email
    assert appointments_module.is_valid_email is is_valid_email


def test_reservation_validate_email_keeps_optional_semantics():
    assert appointments_module.validate_email(None) is True
    assert appointments_module.validate_email("") is True
    assert appointments_module.validate_email("   ") is True
    assert appointments_module.validate_email("  ana@example.com  ") is True
    for email in INVALID_EMAILS:
        cleaned = email.strip()
        expected = is_valid_email(cleaned) if cleaned else True
        assert appointments_module.validate_email(email) is expected
