"""Deterministic policy and durable circuit tests; no provider/SMTP traffic."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from services import ai_adaptive_policy as policy
from services import ai_adaptive_store as store
from services.ai_adaptive import valid_response

pytestmark = pytest.mark.no_pg


def test_neutral_score_and_configurable_weights():
    assert policy.score(policy.Metrics(), policy.DEFAULTS) == 50
    cfg = {
        **policy.DEFAULTS,
        "weights": {"success": 100, "latency": 0, "tools": 0, "quota": 0, "cost": 0},
    }
    assert policy.score(policy.Metrics(10, 0.9, 0.5, 2, 1, 3), cfg) == 90


@pytest.mark.parametrize(
    "date", ["2026-03-07T23:00:00", "2026-03-08T23:00:00", "2026-11-01T23:00:00"]
)
def test_daily_reset_uses_los_angeles_dst(date):
    value = datetime.fromisoformat(date).replace(tzinfo=ZoneInfo("America/Los_Angeles"))
    reset = datetime.fromtimestamp(policy.next_daily_reset(value.timestamp()), value.tzinfo)
    assert reset.hour == 0
    assert reset.date() > value.date()


@pytest.mark.parametrize(
    "changes",
    [
        {"individual_timeout": 31},
        {"weights": {"success": 100}},
        {"mode": "ai"},
        {"alerts": ["WARNING"]},
        {"alert_email": "bad"},
        {"individual_timeout": float("nan")},
    ],
)
def test_invalid_config_is_rejected(changes):
    with pytest.raises(ValueError):
        policy.validate_config(changes)


def test_recent_samples_and_percentiles():
    samples = [
        dict(started=100, finished=101, success=1, tools=1, latency=1),
        dict(started=600, finished=607, success=0, tools=1, latency=7),
    ]
    m = policy.metrics(samples, 610, policy.DEFAULTS)
    assert m.success < 0.5
    assert m.p50 == 1
    assert m.p95 == 7


def test_circuit_persists_and_half_open_is_exclusive(sqlite_temp_db):
    for t in [100, 101, 102]:
        sample = store.reserve("scope", "groq", "model", 1, False, {}, "test", now=t)
        assert sample
        store.finish(sample, False, 1, "server", now=t + 1)
    assert store.reserve("scope", "groq", "model", 1, False, {}, "test", now=200) is None
    with ThreadPoolExecutor(max_workers=2) as workers:
        claims = list(
            workers.map(
                lambda _: store.reserve("scope", "groq", "model", 1, False, {}, "test", now=500),
                range(2),
            )
        )
    assert sum(x is not None for x in claims) == 1
    winner = next(x for x in claims if x)
    store.finish(winner, True, 0.2, now=501)
    assert store.reserve("scope", "groq", "model", 1, False, {}, "test", now=502)


def test_quota_reservations_are_atomic(sqlite_temp_db):
    assert store.reserve("quota", "gemini", "lite", 1, False, {"rpd": 1}, "test", now=100)
    assert store.reserve("quota", "gemini", "lite", 2, False, {"rpd": 1}, "test", now=101) is None
    assert store.reserve("other", "gemini", "other", 2, False, {"rpd": 1}, "test", now=101)


def test_alerts_deduplicate_and_only_recover_previously_sent(sqlite_temp_db):
    with store.transaction() as db:
        for _ in range(3):
            store.incident(db, "service", "CRITICO", "all_unavailable", 100)
        assert db.execute("SELECT count(*) FROM ai_router_alerts").fetchone()[0] == 1
        store.recover(db, "service", 200)
        assert (
            db.execute(
                "SELECT count(*) FROM ai_router_alerts WHERE severity='RECUPERACION'"
            ).fetchone()[0]
            == 0
        )
        store.incident(db, "service", "CRITICO", "all_unavailable", 300)
        db.execute("UPDATE ai_router_alerts SET status='sent' WHERE status='queued'")
        store.recover(db, "service", 400)
        store.recover(db, "service", 401)
        assert (
            db.execute(
                "SELECT count(*) FROM ai_router_alerts WHERE severity='RECUPERACION'"
            ).fetchone()[0]
            == 1
        )


def test_business_rejections_do_not_open_circuit(sqlite_temp_db):
    for t in range(10):
        sid = store.reserve("badrequest", "groq", "model", 1, False, {}, "test", now=100 + t)
        assert sid
        store.finish(sid, False, 0.1, "invalid_request", now=101 + t)
    with store.transaction() as db:
        assert store.state(db, "badrequest")["status"] == "CLOSED"


def test_http_success_requires_valid_protocol():
    cfg = SimpleNamespace(tools=[])

    def response(part):
        return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))])

    assert valid_response(response(SimpleNamespace(text="answer")), cfg)
    assert not valid_response(response(SimpleNamespace(text="")), cfg)
    assert not valid_response(
        response(SimpleNamespace(function_call=SimpleNamespace(name="unexpected", args={}))), cfg
    )
    thought = response(SimpleNamespace(text="reasoning", thought=True))
    thought.text = "reasoning"
    assert not valid_response(thought, cfg)


def test_quota_recovers_at_local_day_boundary_and_keys_share_project(sqlite_temp_db):
    now = datetime(2026, 3, 8, 23, 59, tzinfo=ZoneInfo("America/Los_Angeles")).timestamp()
    first = store.scope_for("gemini", "lite", "key-one", "project")
    second = store.scope_for("gemini", "lite", "key-two", "project")
    assert first == second
    sid = store.reserve(first, "gemini", "lite", 1, False, {"rpd": 1}, "test", now=now)
    assert sid
    store.finish(sid, False, 0.2, "rate_limit", daily_quota=True, now=now)
    assert (
        store.reserve(second, "gemini", "lite", 2, False, {"rpd": 1}, "test", now=now + 1) is None
    )
    assert store.reserve(
        second, "gemini", "lite", 2, False, {"rpd": 1}, "test", now=policy.next_daily_reset(now) + 1
    )
