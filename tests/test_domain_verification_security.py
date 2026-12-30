"""Verificación de dominios con DNS y TLS simulados, sin conexiones externas."""

import hashlib
import socket
from unittest.mock import MagicMock

import dns.exception
import dns.resolver
import pytest
from dns.rdtypes.ANY.TXT import TXT

from application import business_domains as domains

pytestmark = pytest.mark.no_pg


@pytest.fixture
def resolver(monkeypatch):
    result = MagicMock()
    monkeypatch.setattr(dns.resolver, "Resolver", lambda: result)
    return result


def test_txt_verification_requires_exact_token_and_ignores_invalid_records(resolver):
    token = "synthetic-domain-token"
    digest = hashlib.sha256(token.encode()).hexdigest()
    resolver.resolve.return_value = [
        object(),
        TXT(1, 16, [b"\xff"]),
        TXT(1, 16, [b"synthetic-", b"domain-token"]),
    ]
    domains.check_dns_txt_verification("shop.example.com", digest)
    resolver.resolve.assert_called_once_with(
        "_turnobot-verification.shop.example.com.", "TXT", lifetime=5.0, search=False
    )
    resolver.resolve.return_value = [TXT(1, 16, [b"other-token"])]
    with pytest.raises(domains.DomainVerificationError, match="no coincide"):
        domains.check_dns_txt_verification("shop.example.com", digest)


@pytest.mark.parametrize(
    "failure,message",
    [
        (dns.resolver.NXDOMAIN, "No se encontró"),
        (dns.resolver.NoAnswer, "todavía no publica"),
        (dns.exception.Timeout, "no respondió"),
        (dns.resolver.NoNameservers, "no respondió"),
        (dns.exception.DNSException, "No se pudo consultar"),
    ],
)
def test_dns_failures_are_safe_and_retryable(resolver, failure, message):
    resolver.resolve.side_effect = failure()
    with pytest.raises(domains.DomainVerificationError, match=message):
        domains.check_dns_txt_verification("shop.example.com", "hash")


def _address(ip):
    return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 443))


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.1", "169.254.169.254"])
def test_tls_rejects_private_dns_before_connecting(monkeypatch, ip):
    connect = MagicMock()
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [_address(ip)])
    monkeypatch.setattr(socket, "create_connection", connect)
    with pytest.raises(domains.DomainVerificationError, match="direcciones públicas"):
        domains.check_public_tls("shop.example.com")
    connect.assert_not_called()


def test_tls_checks_each_resolved_address_with_hostname(monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [_address("8.8.8.8"), _address("1.1.1.1")]
    )
    connect = MagicMock()
    context = MagicMock()
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(domains.ssl, "create_default_context", lambda: context)
    domains.check_public_tls("shop.example.com")
    assert connect.call_count == 2
    assert context.wrap_socket.call_count == 2
    assert all(
        call.kwargs["server_hostname"] == "shop.example.com"
        for call in context.wrap_socket.call_args_list
    )


def test_tls_rejects_dns_and_certificate_errors(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", MagicMock(side_effect=OSError))
    with pytest.raises(domains.DomainVerificationError, match="resolver"):
        domains.check_public_tls("shop.example.com")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [])
    with pytest.raises(domains.DomainVerificationError, match="no tiene direcciones"):
        domains.check_public_tls("shop.example.com")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [_address("8.8.8.8")])
    monkeypatch.setattr(socket, "create_connection", MagicMock(side_effect=OSError))
    with pytest.raises(domains.DomainVerificationError, match="certificado HTTPS"):
        domains.check_public_tls("shop.example.com")


@pytest.mark.parametrize(
    "authority",
    [
        "user@shop.example.com",
        "shop.example.com/path",
        "shop.example.com?x=1",
        "shop.example.com:bad",
        "shop.example.com:8443",
        "",
    ],
)
def test_request_host_rejects_ambiguous_authorities(authority):
    with pytest.raises(domains.InvalidHostname):
        domains.normalize_request_host(authority, "https")


def test_request_host_accepts_only_expected_ports_and_local_development():
    assert domains.normalize_request_host("SHOP.example.com:443", "https") == "shop.example.com"
    assert (
        domains.normalize_request_host("localhost:5000", "http", allow_dev_ports=True)
        == "localhost"
    )
    with pytest.raises(domains.InvalidHostname):
        domains.normalize_request_host("shop.example.com:5000", "http", allow_dev_ports=True)


@pytest.mark.parametrize(
    "hostname",
    [
        None,
        "",
        "a..example.com",
        "bad host.com",
        "https://example.com",
        "127.0.0.1",
        "a.local",
        "-bad.example.com",
        "a.c",
        "a" * 64 + ".com",
    ],
)
def test_domain_registration_rejects_unsafe_hostnames(hostname):
    with pytest.raises(domains.InvalidHostname):
        domains.normalize_hostname(hostname)


def test_verification_token_is_hashed_and_hostname_is_canonical():
    token, digest = domains.new_verification_token()
    assert digest == hashlib.sha256(token.encode("ascii")).hexdigest()
    assert (
        domains.verification_record_name("shop.example.com")
        == "_turnobot-verification.shop.example.com."
    )
    assert domains.normalize_hostname("  CAFÉ.example.com. ") == "xn--caf-dma.example.com"
