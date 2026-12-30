"""Real PostgreSQL proxy, atomic quota admissions and recovery leases."""

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from services import ai_adaptive as adaptive
from services import ai_adaptive_admin as admin
from services import ai_adaptive_store as store
from services.ai_providers.openai_compatible import _GeminiCompatibleResponse
from services.ai_request_budget import deadline
from services.ai_router import AIProviderRouter
from tests_pg._helpers import make_pg_proxy


@pytest.fixture
def adaptive_pg(pg_pool, pg_seed, monkeypatch):
    monkeypatch.setattr(store, "get_connection", lambda: make_pg_proxy(pg_pool))
    monkeypatch.setattr(store, "get_backend", lambda: "postgresql")
    return pg_seed["business_id"]


def test_atomic_rpd_across_connections(adaptive_pg):
    def claim(_):
        return store.reserve(
            "quota", "gemini", "lite", adaptive_pg, False, {"rpd": 1}, "test", now=100
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(claim, range(2)))
    assert sum(s is not None for s in ids) == 1


def test_pg_state_returning_and_lease_are_proxy_compatible(adaptive_pg):
    for now in [100, 101, 102]:
        sample = store.reserve("circuit", "groq", "model", adaptive_pg, True, {}, "test", now=now)
        assert sample
        store.finish(sample, False, 1.0, "server", now=now + 1)
    assert store.reserve("circuit", "groq", "model", adaptive_pg, True, {}, "test", now=200) is None

    def probe(_):
        return store.reserve("circuit", "groq", "model", adaptive_pg, True, {}, "test", now=500)

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(probe, range(2)))
    assert sum(s is not None for s in ids) == 1
    sample = next(s for s in ids if s)
    store.finish(sample, True, 0.2, input_tokens=10, output_tokens=5, now=501)
    with store.transaction() as db:
        assert store.state(db, "circuit")["status"] == "CLOSED"
        assert db.execute("SELECT SUM(requests) FROM ai_router_daily").fetchone()[0] == 4


def test_incident_outbox_conflicts_are_idempotent(adaptive_pg):
    with store.transaction() as db:
        store.incident(db, "service", "CRITICO", "all_unavailable", 100)
        store.incident(db, "service", "CRITICO", "all_unavailable", 101)
        assert db.execute("SELECT COUNT(*) FROM ai_router_alerts").fetchone()[0] == 1


def test_pg_legacy_config_and_provider_caps_preserve_settings(adaptive_pg):
    original = json.dumps({"individual_timeout": 5, "mode": "manual", "alerts": ["CRITICO"]})
    with store.transaction() as db:
        db.execute("INSERT INTO ai_router_config(id,document) VALUES (1,?)", (original,))
    cfg = store.load_config()
    assert cfg["provider_timeouts"] == {"groq": 5, "gemini": 10, "openrouter": 5, "cerebras": 5}
    with store.transaction() as db:
        assert (
            db.execute("SELECT document FROM ai_router_config WHERE id=1").fetchone()[0] == original
        )
    cfg["provider_timeouts"]["gemini"] = 12.5
    admin.save_config(cfg)
    saved = store.load_config()
    assert saved["provider_timeouts"]["gemini"] == 12.5
    assert saved["mode"] == "manual"
    assert saved["alerts"] == ["CRITICO"]


def test_pg_discard_releases_own_lease_and_quota_idempotently(adaptive_pg):
    with store.transaction() as db:
        value = store.state(db, "unsent")
        value.update(status="OPEN", until=0, failures=3)
        store.save_state(db, "unsent", value)
    sample = store.reserve(
        "unsent", "gemini", "lite", adaptive_pg, False, {"rpm": 1}, "test", now=100
    )
    assert sample
    store.discard(sample)
    store.discard(sample)
    with store.transaction() as db:
        value = store.state(db, "unsent")
        assert value["failures"] == 3
        assert not value["lease"]
        assert value["lease_until"] == 0
        assert db.execute("SELECT COUNT(*) FROM ai_router_samples").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM ai_router_daily").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM ai_router_alerts").fetchone()[0] == 0
    replacement = store.reserve(
        "unsent", "gemini", "lite", adaptive_pg, False, {"rpm": 1}, "test", now=101
    )
    assert replacement
    store.discard(sample)
    with store.transaction() as db:
        assert store.state(db, "unsent")["lease"] == replacement


@pytest.mark.parametrize("remaining", [9.999, 10.0])
def test_pg_adaptive_budget_skips_only_ineligible_gemini(
    adaptive_pg, pg_pool, monkeypatch, remaining
):
    monkeypatch.setattr(adaptive, "get_connection", lambda: make_pg_proxy(pg_pool))
    entries = [
        {
            "provider": name,
            "model": name + "-test",
            "options": {"priority": priority, "tools": True},
        }
        for priority, name in enumerate(["gemini", "openrouter"], 1)
    ]
    monkeypatch.setattr(adaptive, "entries", lambda router: entries)
    router = AIProviderRouter()
    monkeypatch.setattr(router, "_resolve_entry_api_key", lambda item: "synthetic-pg-key")
    clock = 30 - remaining
    monkeypatch.setattr(adaptive.time, "monotonic", lambda: clock)
    calls = []

    def provider(name):
        def generate(*args, **kwargs):
            calls.append((name, kwargs))
            return _GeminiCompatibleResponse("OK", [], {}), 1, None

        return SimpleNamespace(generate=generate)

    monkeypatch.setattr(router, "_instantiate_provider", provider)
    token = deadline.set(30.0)
    try:
        result, attempts, error = adaptive.generate(
            router, [], None, adaptive_pg, None, "pg-operation", None
        )
        assert result.text == "OK"
        assert attempts == 1
        assert error is None
        expected = "gemini" if remaining >= 10 else "openrouter"
        assert calls[0][0] == expected
        assert calls[0][1]["timeout_s"] == (10 if expected == "gemini" else 7)
        assert calls[0][1]["idempotency_key"] == "pg-operation"
        assert [s["provider"] for s in store.samples()] == [expected]
    finally:
        deadline.reset(token)
