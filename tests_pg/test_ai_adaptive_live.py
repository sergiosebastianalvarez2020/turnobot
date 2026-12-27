"""Real PostgreSQL proxy, atomic quota admissions and recovery leases."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from services import ai_adaptive_store as store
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
