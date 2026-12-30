"""Adaptive routing contract with real SQLite persistence and synthetic transports."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services import ai_adaptive as adaptive
from services import ai_adaptive_store as store
from services.ai_providers.base import ProviderError, classify_status_code
from services.ai_providers.openai_compatible import _GeminiCompatibleResponse
from services.ai_request_budget import deadline, single_attempt
from services.ai_router import AIProviderRouter

pytestmark = pytest.mark.no_pg


def response():
    return _GeminiCompatibleResponse(
        "Respuesta sintética", [], {"prompt_tokens": 10, "completion_tokens": 5}
    )


@pytest.fixture
def router_env(sqlite_temp_db, monkeypatch):
    entries = [
        {
            "provider": name,
            "model": name + "-test",
            "id": i,
            "options": {"priority": i, "enabled": True, "tools": True, "authorized": True},
        }
        for i, name in enumerate(["groq", "gemini", "openrouter"], 1)
    ]
    monkeypatch.setattr(
        adaptive, "entries", lambda router: [{**e, "options": dict(e["options"])} for e in entries]
    )
    router = AIProviderRouter()
    monkeypatch.setattr(router, "_resolve_entry_api_key", lambda item: "synthetic-key")
    calls = []

    def make(name):
        def generate(*args, **kwargs):
            calls.append((name, kwargs))
            assert single_attempt.get() is True
            return response(), 1, None

        return SimpleNamespace(generate=generate)

    providers = {name: make(name) for name in ["groq", "gemini", "openrouter"]}
    monkeypatch.setattr(router, "_instantiate_provider", lambda name: providers[name])
    return router, providers, calls


def invoke(router):
    return adaptive.generate(
        router,
        [],
        SimpleNamespace(tools=[], max_output_tokens=1024),
        1,
        "request",
        "operation",
        None,
    )


def test_cold_start_uses_initial_priority(router_env):
    router, providers, calls = router_env
    answer, attempts, error = invoke(router)
    assert answer.text == "Respuesta sintética"
    assert attempts == 1
    assert error is None
    assert [p for p, _ in calls] == ["groq"]


@pytest.mark.parametrize("status", [400, 401, 403, 429, 503, 504])
def test_fallback_classification_and_persisted_outcome(router_env, status):
    router, providers, calls = router_env
    providers["groq"].generate = Mock(return_value=(None, 1, classify_status_code(status)))
    answer, attempts, error = invoke(router)
    assert answer
    assert attempts == 2
    assert error is None
    assert calls[0][0] == "gemini"
    first = next(s for s in store.samples() if s["provider"] == "groq")
    with store.transaction() as db:
        state = store.state(db, first["scope"])
    if status in [401, 403, 429]:
        assert state["status"] in {"OPEN", "SUSPENDED"}
    else:
        assert state["status"] == "CLOSED"


def test_shared_deadline_bounds_all_provider_passes(router_env, monkeypatch):
    router, providers, calls = router_env
    clock = [0.0]
    monkeypatch.setattr(adaptive.time, "monotonic", lambda: clock[0])

    def fail(*args, **kwargs):
        calls.append(("timeout", kwargs))
        assert kwargs["deadline_s"] == 30
        assert 0 < kwargs["timeout_s"] <= 10
        clock[0] += kwargs["timeout_s"]
        return (
            None,
            1,
            ProviderError(
                "timeout", "TestTimeout", retry_same_provider=True, fallback_next_provider=True
            ),
        )

    for provider in providers.values():
        provider.generate = fail
    result, attempts, error = invoke(router)
    assert result is None
    assert clock[0] == 30
    assert attempts == 4
    assert [kw["timeout_s"] for _, kw in calls] == [7, 10, 7, 6]
    assert deadline.get() is None
    assert single_attempt.get() is False


def test_remaining_budget_skips_gemini_without_sample_or_penalty(router_env, monkeypatch):
    router, providers, calls = router_env
    monkeypatch.setattr(adaptive.time, "monotonic", lambda: 22.0)
    token = deadline.set(30.0)
    providers["groq"].generate = Mock(
        return_value=(None, 1, ProviderError("server", "503", fallback_next_provider=True))
    )
    providers["gemini"].generate = Mock(side_effect=AssertionError("Gemini cannot fit"))
    try:
        answer, attempts, error = invoke(router)
        assert answer
        assert attempts == 2
        assert error is None
        assert calls[0][0] == "openrouter"
        assert calls[0][1]["deadline_s"] == 30
        assert calls[0][1]["idempotency_key"] == "operation"
        assert not any(s["provider"] == "gemini" for s in store.samples())
        providers["gemini"].generate.assert_not_called()
    finally:
        deadline.reset(token)


def test_budget_crosses_minimum_while_reserving_releases_quota(router_env, monkeypatch):
    router, providers, calls = router_env
    clock = [0.0]
    monkeypatch.setattr(adaptive.time, "monotonic", lambda: clock[0])
    providers["groq"].generate = Mock(
        return_value=(None, 1, ProviderError("server", "503", fallback_next_provider=True))
    )
    providers["gemini"].generate = Mock(side_effect=AssertionError("No eligible budget"))
    reserve = store.reserve

    def delayed(*args, **kwargs):
        sample = reserve(*args, **kwargs)
        if args[1] == "gemini":
            clock[0] = 20.001
        return sample

    monkeypatch.setattr(store, "reserve", delayed)
    assert invoke(router)[0]
    assert sorted(s["provider"] for s in store.samples()) == ["groq", "openrouter"]
    providers["gemini"].generate.assert_not_called()


def test_internal_timeout_configuration_does_not_consume_quota_or_open_circuit(router_env):
    router, providers, calls = router_env
    providers["groq"].generate = Mock(
        return_value=(
            None,
            0,
            ProviderError("configuration", "InvalidTimeout", fallback_next_provider=True),
        )
    )
    assert invoke(router)[0]
    assert [s["provider"] for s in store.samples()] == ["gemini"]
    scope = store.scope_for("groq", "groq-test", "synthetic-key")
    with store.transaction() as db:
        state = store.state(db, scope)
        assert state["status"] == "CLOSED"
        assert state["failures"] == 0
        assert not db.execute(
            "SELECT 1 FROM ai_router_incidents WHERE scope=?", (scope,)
        ).fetchone()


@pytest.mark.parametrize("elapsed", [7.001, 30.001])
def test_late_success_rejected_before_fallback_and_selection(router_env, monkeypatch, elapsed):
    router, providers, calls = router_env
    clock = [0.0]
    monkeypatch.setattr(adaptive.time, "monotonic", lambda: clock[0])

    def late(*args, **kwargs):
        clock[0] = elapsed
        return response(), 1, None

    providers["groq"].generate = late
    answer, attempts, error = invoke(router)
    first = next(s for s in store.samples() if s["provider"] == "groq")
    assert not first["success"]
    assert first["error"] == "timeout"
    if elapsed < 30:
        assert answer
        assert attempts == 2
        assert calls[0][0] == "gemini"
    else:
        assert answer is None
        assert attempts == 1
        assert calls == []


def test_no_nested_attempts_and_preserves_operation_on_fallback(router_env):
    router, providers, calls = router_env
    failed = Mock(
        return_value=(
            None,
            1,
            ProviderError("server", "503", retry_same_provider=True, fallback_next_provider=True),
        )
    )
    providers["groq"].generate = failed
    answer, attempts, _ = invoke(router)
    assert answer
    assert attempts == 2
    assert failed.call_count == 1
    assert calls[0][1]["idempotency_key"] == "operation"


def test_metrics_failure_does_not_repeat_successful_generation(router_env, monkeypatch):
    router, providers, calls = router_env
    monkeypatch.setattr(store, "finish", Mock(side_effect=RuntimeError("monitor unavailable")))
    assert invoke(router)[0]
    assert len(calls) == 1


def test_empty_http_success_is_not_credited(router_env):
    router, providers, calls = router_env
    providers["groq"].generate = Mock(return_value=(_GeminiCompatibleResponse("", [], {}), 1, None))
    assert invoke(router)[0]
    assert next(r for r in store.samples() if r["provider"] == "groq")["success"] == 0


def test_store_records_no_prompts_keys_or_response_text(router_env):
    router, providers, calls = router_env
    invoke(router)
    import json

    data = json.dumps(store.samples())
    assert "synthetic-key" not in data
    assert "Respuesta sint" not in data


def test_rollups_are_idempotent_and_survive_sample_retention(sqlite_temp_db):
    sid = store.reserve("s", "groq", "m", 1, False, {}, "test", now=100)
    assert sid
    store.finish(sid, True, 0.2, input_tokens=10, output_tokens=5, now=101)
    store.finish(sid, True, 0.2, input_tokens=10, output_tokens=5, now=102)
    with store.transaction() as db:
        row = db.execute(
            "SELECT requests,input_tokens,output_tokens FROM ai_router_daily"
        ).fetchone()
        assert tuple(row) == (1, 10, 5)
    store.maintain(now=100 * 86400)
    assert store.samples() == []
    with store.transaction() as db:
        assert db.execute("SELECT count(*) FROM ai_router_daily").fetchone()[0] == 1


def test_scoring_degradation_hysteresis_and_manual_order(sqlite_temp_db, monkeypatch):
    from services.ai_adaptive_policy import DEFAULTS

    def samples(scope, since):
        return [
            dict(
                started=100,
                finished=101,
                success=int(scope == "fast"),
                tools=1,
                latency=0.2 if scope == "fast" else 6.5,
            )
            for _ in range(5)
        ]

    monkeypatch.setattr(store, "samples", samples)

    def candidates():
        return [
            dict(scope=scope, provider=scope, model="m", options={"priority": i})
            for i, scope in enumerate(["slow", "fast"], 1)
        ]

    assert adaptive.ranking(candidates(), DEFAULTS, 102, "slow")[0]["scope"] == "fast"
    assert (
        adaptive.ranking(candidates(), {**DEFAULTS, "hysteresis": 100}, 102, "slow")[0]["scope"]
        == "slow"
    )
    assert (
        adaptive.ranking(candidates(), {**DEFAULTS, "mode": "manual"}, 102, None)[0]["scope"]
        == "slow"
    )


def test_exploration_is_paced_and_only_reorders_normal_traffic(sqlite_temp_db):
    from services.ai_adaptive_policy import DEFAULTS

    def candidates():
        return [
            dict(scope=scope, metrics={"count": 5}, options={"priority": i})
            for i, scope in enumerate(["current", "alternative"], 1)
        ]

    first = candidates()
    adaptive.reevaluate(first, DEFAULTS)
    assert first[0]["scope"] == "alternative"
    assert first[0]["reevaluation"]
    second = candidates()
    adaptive.reevaluate(second, DEFAULTS)
    assert second[0]["scope"] == "current"


def test_tools_incompatible_candidate_is_excluded(router_env, monkeypatch):
    router, providers, calls = router_env
    original = adaptive.entries

    def entries(router):
        result = original(router)
        result[0]["options"]["tools"] = False
        return result

    monkeypatch.setattr(adaptive, "entries", entries)
    config = SimpleNamespace(
        tools=[SimpleNamespace(function_declarations=[])], max_output_tokens=100
    )
    answer, _, _ = adaptive.generate(router, [], config, 1, None, None, None)
    assert answer
    assert [name for name, _ in calls] == ["gemini"]


def test_fallback_switch_is_aggregated_once(router_env):
    router, providers, calls = router_env
    providers["groq"].generate = Mock(return_value=(None, 1, classify_status_code(503)))
    assert invoke(router)[0]
    with store.transaction() as db:
        assert db.execute("SELECT SUM(switches) FROM ai_router_daily").fetchone()[0] == 1


def test_late_answer_is_not_executed_or_credited(router_env, monkeypatch):
    router, providers, calls = router_env
    clock = [0.0]
    monkeypatch.setattr(adaptive.time, "monotonic", lambda: clock[0])

    def late(*args, **kwargs):
        clock[0] = 31.0
        return response(), 1, None

    providers["groq"].generate = late
    answer, attempts, error = invoke(router)
    assert answer is None
    assert attempts == 1
    assert error.category == "timeout"
    assert store.samples()[0]["success"] == 0


def test_tool_iteration_inherits_deadline_and_never_starts_expired_mutation(monkeypatch):
    from services import ai
    from services.ai_request_budget import request_budget

    clock = [100.0]
    monkeypatch.setattr(adaptive.time, "monotonic", lambda: clock[0])
    execute = Mock()
    monkeypatch.setattr(ai, "execute_tool", execute)
    with request_budget() as outer:
        clock[0] = 129.0
        with request_budget() as inner:
            assert outer == inner == 130.0
        clock[0] = 130.0
        result = ai._execute_function_call(
            SimpleNamespace(name="reservar_turno", args={}), 1, None, "operation", None, set()
        )
    execute.assert_not_called()
    assert "Mis turnos" in result["return"][0]
