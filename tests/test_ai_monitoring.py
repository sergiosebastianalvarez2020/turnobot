"""Superadmin gates, persisted controls and incident delivery without real mail."""

from __future__ import annotations

import time
from email.utils import formatdate
from unittest.mock import Mock

import pytest

import app as application
from services import ai_adaptive_admin as admin
from services import ai_adaptive_alerts as alerts
from services import ai_adaptive_store as store
from services.ai_provider_feedback import feedback
from services.ai_providers.base import ProviderError

pytestmark = pytest.mark.no_pg


@pytest.fixture
def monitor(sqlite_temp_db, monkeypatch):
    from flask import redirect

    import routes.ai_monitoring as routes

    monkeypatch.setattr(routes, "_superadmin_gate", lambda: redirect("/superadmin/login"))
    return application.app.test_client(), routes


@pytest.mark.parametrize("method", ["get", "post"])
def test_monitoring_rejects_non_superadmin(monitor, method):
    client, routes = monitor
    result = getattr(client, method)("/superadmin/ia/monitoreo")
    assert result.status_code == 302
    assert "/superadmin/login" in result.location


def authorize(routes, monkeypatch):
    monkeypatch.setattr(routes, "_superadmin_gate", lambda: None)
    monkeypatch.setattr(
        routes, "_platform_current_user", lambda: ({"id": 1, "email": "operator@example.com"}, None)
    )
    monkeypatch.setattr(routes, "_check_ia_rate_limit", lambda *args: True)
    monkeypatch.setattr(routes.platform_service, "log_platform_action", Mock())


def test_monitoring_requires_csrf_even_when_authenticated(monitor, monkeypatch):
    client, routes = monitor
    authorize(routes, monkeypatch)
    assert (
        client.post(
            "/superadmin/ia/monitoreo", data={"action": "defaults", "confirm": "1"}
        ).status_code
        == 400
    )


def test_monitoring_post_obeys_platform_rate_limit(monitor, monkeypatch):
    client, routes = monitor
    authorize(routes, monkeypatch)
    monkeypatch.setattr(routes, "valid_csrf_token", lambda _: True)
    monkeypatch.setattr(routes, "_check_ia_rate_limit", lambda *args: False)
    result = client.post("/superadmin/ia/monitoreo", data={"action": "defaults", "confirm": "1"})
    assert result.status_code == 429
    assert result.text == "Esperá unos minutos"


def test_monitoring_render_and_json_have_no_credentials(monitor, monkeypatch):
    client, routes = monitor
    authorize(routes, monkeypatch)
    page = client.get("/superadmin/ia/monitoreo")
    assert page.status_code == 200
    assert "Monitoreo y rendimiento IA" in page.text
    data = client.get("/superadmin/ia/monitoreo?format=json").json
    assert data["config"]["individual_timeout"] == 7
    assert not {"api_key", "api_key_encrypted"} & set(data)


def test_configuration_persists_and_audits(monitor, monkeypatch):
    client, routes = monitor
    authorize(routes, monkeypatch)
    monkeypatch.setattr(routes, "valid_csrf_token", lambda _: True)
    result = client.post("/superadmin/ia/monitoreo", data={"action": "defaults", "confirm": "1"})
    assert result.status_code == 303
    assert store.load_config()["mode"] == "auto"
    routes.platform_service.log_platform_action.assert_called_once()


@pytest.mark.parametrize(
    "value,accepted",
    [
        ("9.999", False),
        ("10", True),
        ("30", True),
        ("30.001", False),
        ("nan", False),
        ("inf", False),
    ],
)
def test_timeout_form_enforces_backend_bounds_and_preserves_config(
    monitor, monkeypatch, value, accepted
):
    client, routes = monitor
    authorize(routes, monkeypatch)
    monkeypatch.setattr(routes, "valid_csrf_token", lambda _: True)
    cfg = store.load_config()
    cfg.update(hysteresis=8, mode="manual")
    admin.save_config(cfg)
    fields = {
        "action": "config",
        "enabled": "1",
        "mode": "manual",
        "alert_email": cfg["alert_email"],
        "timeout_gemini": value,
        "individual_timeout": "8.5",
        "minimum_samples": "3",
        "window_seconds": "300",
        "half_life_seconds": "60",
        "failures_to_open": "3",
        "cooldown_seconds": "60",
        "max_cooldown_seconds": "300",
        "retention_days": "30",
    }
    fields.update({"weight_" + name: str(weight) for name, weight in cfg["weights"].items()})
    fields.update({"alert_" + level: "1" for level in cfg["alerts"]})
    result = client.post("/superadmin/ia/monitoreo", data=fields)
    saved = store.load_config()
    assert saved["hysteresis"] == 8
    assert saved["mode"] == "manual"
    assert saved["provider_timeouts"]["groq"] == 7
    assert saved["alerts"] == cfg["alerts"]
    if accepted:
        assert result.status_code == 303
        assert saved["provider_timeouts"]["gemini"] == float(value)
        assert saved["individual_timeout"] == 8.5
        assert saved["minimum_samples"] == 3
        assert saved["window_seconds"] == 300
        assert saved["half_life_seconds"] == 60
        assert saved["failures_to_open"] == 3
        assert saved["cooldown_seconds"] == 60
        assert saved["max_cooldown_seconds"] == 300
        assert saved["retention_days"] == 30
    else:
        assert result.status_code == 200
        assert 'role="alert"' in result.text
        assert saved["provider_timeouts"]["gemini"] == 10


def test_model_action_persists_validated_options_and_audits(monitor, monkeypatch):
    client, routes = monitor
    authorize(routes, monkeypatch)
    monkeypatch.setattr(routes, "valid_csrf_token", lambda _: True)
    result = client.post(
        "/superadmin/ia/monitoreo",
        data={
            "action": "model",
            "provider": "groq",
            "model": "openai/gpt-oss-120b",
            "enabled": "1",
            "authorized": "1",
            "approved": "1",
            "tools": "1",
            "priority": "2",
            "rpm": "60",
            "tpm": "12000",
            "rpd": "500",
            "input_price": "0.2",
            "output_price": "0.4",
            "timezone": "UTC",
            "quota_group": "shared-groq",
        },
    )
    assert result.status_code == 303
    model = next(row for row in admin.snapshot()["models"] if row["model"] == "openai/gpt-oss-120b")
    assert model["provider"] == "groq"
    assert model["options"]["enabled"]
    assert model["options"]["authorized"]
    assert model["options"]["approved"]
    assert model["options"]["tools"]
    assert model["options"]["priority"] == 2
    assert model["options"]["rpm"] == 60
    assert model["options"]["tpm"] == 12000
    assert model["options"]["rpd"] == 500
    assert model["options"]["input_price"] == 0.2
    assert model["options"]["output_price"] == 0.4
    assert model["options"]["quota_group"] == "shared-groq"
    routes.platform_service.log_platform_action.assert_called_once()


def test_probe_action_is_audited_and_redirects(monitor, monkeypatch):
    client, routes = monitor
    authorize(routes, monkeypatch)
    monkeypatch.setattr(routes, "valid_csrf_token", lambda _: True)
    probe = Mock(return_value=False)
    monkeypatch.setattr(admin, "probe", probe)
    result = client.post(
        "/superadmin/ia/monitoreo", data={"action": "probe", "confirm": "1", "model_id": "42"}
    )
    assert result.status_code == 303
    assert result.location.endswith("probe=unavailable")
    probe.assert_called_once_with(42)
    routes.platform_service.log_platform_action.assert_called_once()
    assert routes.platform_service.log_platform_action.call_args.args[3] == "adaptive_ai_probe"


@pytest.mark.parametrize("action", ["reevaluate", "test_email"])
def test_confirmed_internal_actions_are_audited(monitor, monkeypatch, action):
    client, routes = monitor
    authorize(routes, monkeypatch)
    monkeypatch.setattr(routes, "valid_csrf_token", lambda _: True)
    with store.transaction() as db:
        store.save_state(db, "selection", {"provider": "old"})
    result = client.post("/superadmin/ia/monitoreo", data={"action": action, "confirm": "1"})
    assert result.status_code == 303
    routes.platform_service.log_platform_action.assert_called_once()
    with store.transaction() as db:
        if action == "reevaluate":
            assert store.state(db, "selection") == {}
        else:
            row = db.execute("SELECT severity,reason FROM ai_router_incidents").fetchone()
            assert row[0] == "IMPORTANTE"
            assert row[1] == "manual_test"


def test_invalid_action_renders_safe_validation_error(monitor, monkeypatch):
    client, routes = monitor
    authorize(routes, monkeypatch)
    monkeypatch.setattr(routes, "valid_csrf_token", lambda _: True)
    result = client.post("/superadmin/ia/monitoreo", data={"action": "unknown"})
    assert result.status_code == 200
    assert 'role="alert"' in result.text
    routes.platform_service.log_platform_action.assert_not_called()


def test_monitoring_period_parses_dates_and_rejects_invalid_days(monitor, monkeypatch):
    client, routes = monitor
    authorize(routes, monkeypatch)
    result = client.get(
        "/superadmin/ia/monitoreo?format=json&days=7&start=2026-12-25T00%3A00%3A00%2B00%3A00&end=2026-12-29"
    )
    assert result.status_code == 200
    invalid = client.get("/superadmin/ia/monitoreo?days=2")
    assert invalid.status_code == 400


@pytest.mark.parametrize("scenario", ["configured", "insufficient", "configuration", "late"])
def test_admin_probe_respects_provider_cap_budget_and_neutral_errors(
    sqlite_temp_db, monkeypatch, scenario
):
    from services import ai_config
    from services.ai_providers.openai_compatible import _GeminiCompatibleResponse
    from services.ai_request_budget import deadline
    from services.ai_router import AIProviderRouter

    cfg = store.load_config()
    cfg["provider_timeouts"]["gemini"] = 12.5
    admin.save_config(cfg)
    with store.transaction() as db:
        db.execute(
            "INSERT INTO ai_router_models(id,provider,model,credential_id,document) VALUES (1,'gemini','lite',1,'{}')"
        )
    monkeypatch.setattr(
        ai_config, "get_decrypted_api_key", lambda identifier: "synthetic-probe-key"
    )
    clock = [100.0]
    monkeypatch.setattr(admin.time, "monotonic", lambda: clock[0])
    calls = []

    def generate(*args, **kwargs):
        calls.append(kwargs)
        if scenario == "configuration":
            return (
                None,
                0,
                ProviderError("configuration", "InvalidTimeout", fallback_next_provider=True),
            )
        if scenario == "late":
            clock[0] += 12.501
        return _GeminiCompatibleResponse("OK", [], {}), 1, None

    provider = Mock()
    provider.generate = generate
    monkeypatch.setattr(AIProviderRouter, "_PROVIDER_CLASSES", {"gemini": lambda: provider})
    token = deadline.set(109.999 if scenario == "insufficient" else 130.0)
    try:
        assert admin.probe(1) is (scenario == "configured")
        if scenario == "insufficient":
            assert calls == []
            assert store.samples() == []
        else:
            assert calls[0]["timeout_s"] == 12.5
            assert calls[0]["deadline_s"] == 130.0
            if scenario == "configuration":
                assert store.samples() == []
            elif scenario == "late":
                sample = store.samples()[0]
                assert not sample["success"]
                assert sample["error"] == "timeout"
    finally:
        deadline.reset(token)


@pytest.mark.parametrize(
    "provider,model",
    [("unknown", "model"), ("gemini", "https://evil.invalid"), ("gemini", ""), ("groq", "x" * 129)],
)
def test_model_identifiers_cannot_supply_endpoints(sqlite_temp_db, provider, model):
    with pytest.raises(ValueError):
        admin.save_model(provider, model, {})


def test_email_only_uses_sanitized_metadata_and_once(sqlite_temp_db, monkeypatch):
    now = time.time()
    with store.transaction() as db:
        store.incident(db, "scope", "CRITICO", "auth", now)
        store.incident(db, "scope", "CRITICO", "auth", now)
    send = Mock(return_value=(True, None))
    monkeypatch.setattr("services.notifications._send_email", send)
    assert alerts.process_one() is True
    assert alerts.process_one() is False
    assert send.call_count == 1
    args = send.call_args.args
    assert args[0] == "turnobot.sistema@gmail.com"
    assert "[TurnoBot] CRITICO" in args[1]
    assert "requiere autenticación" in args[3]
    with store.transaction() as db:
        store.recover(db, "scope", time.time())
    assert alerts.process_one() is True
    assert alerts.process_one() is False
    assert send.call_count == 2
    assert "RECUPERACION" in send.call_args.args[1]


def test_smtp_failure_is_durable_and_non_recursive(sqlite_temp_db, monkeypatch):
    with store.transaction() as db:
        store.incident(db, "scope", "IMPORTANTE", "server", time.time())
    send = Mock(return_value=(False, "SMTP unavailable"))
    monkeypatch.setattr("services.notifications._send_email", send)
    assert alerts.process_one()
    assert not alerts.process_one()
    with store.transaction() as db:
        assert db.execute("SELECT count(*) FROM ai_router_incidents").fetchone()[0] == 1
        assert (
            db.execute("SELECT status,attempts FROM ai_router_alerts").fetchone()["status"]
            == "queued"
        )


def test_alert_delivery_fails_after_final_attempt(sqlite_temp_db):
    with store.transaction() as db:
        store.incident(db, "scope", "IMPORTANTE", "server", time.time())
        task = db.execute("SELECT id,incident_id FROM ai_router_alerts").fetchone()
        db.execute(
            "UPDATE ai_router_alerts SET status='processing',attempts=4 WHERE id=?", (task["id"],)
        )

    alerts._finish_delivery(
        {"id": task["id"], "incident_id": task["incident_id"], "attempts": 4}, "IMPORTANTE", False
    )

    with store.transaction() as db:
        row = db.execute("SELECT status FROM ai_router_alerts WHERE id=?", (task["id"],)).fetchone()
    assert row["status"] == "failed"


def test_minor_events_never_enqueue_mail(sqlite_temp_db):
    for _ in range(2):
        sid = store.reserve("scope", "groq", "model", 1, False, {}, "test")
        assert sid
        store.finish(sid, False, 6.0, "server")
    with store.transaction() as db:
        assert db.execute("SELECT count(*) FROM ai_router_alerts").fetchone()[0] == 0


def test_daily_quota_feedback_ignores_unstructured_provider_text():
    error = feedback(
        ProviderError("quota", "429"),
        {
            "error": {
                "message": "customer private data",
                "details": [
                    {
                        "violations": [
                            {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}
                        ]
                    },
                    {"retryDelay": "600s"},
                ],
            }
        },
        "60",
    )
    assert error.daily_quota
    assert error.retry_after == 600
    assert "customer" not in str(error)


def test_provider_feedback_parses_http_retry_date(monkeypatch):
    from services import ai_provider_feedback

    monkeypatch.setattr(ai_provider_feedback.time, "time", lambda: 1_000)
    error = feedback(ProviderError("rate_limit", "429"), retry_after=formatdate(1_030, usegmt=True))
    assert error.retry_after == 30
    assert not error.daily_quota


def test_provider_feedback_ignores_malformed_details_and_keeps_valid_delay():
    error = feedback(
        ProviderError("quota", "429"),
        {
            "error": {
                "details": [
                    None,
                    {"violations": [None, {"quotaId": "RequestsPerDay"}]},
                    {"retryDelay": "not-a-number"},
                    {"retryDelay": "30s"},
                ]
            }
        },
    )
    assert error.daily_quota
    assert error.retry_after == 30


def test_global_outage_groups_related_unsent_alerts(sqlite_temp_db):
    with store.transaction() as db:
        store.incident(db, "one", "IMPORTANTE", "server", 100)
        store.incident(db, "service", "CRITICO", "all_unavailable", 100)
        store.incident(db, "two", "IMPORTANTE", "server", 100)
        rows = db.execute("SELECT severity FROM ai_router_alerts WHERE status='queued'").fetchall()
        assert [r[0] for r in rows] == ["CRITICO"]


def test_severity_escalation_and_flapping_never_duplicate_or_downgrade(sqlite_temp_db):
    with store.transaction() as db:
        store.incident(db, "scope", "IMPORTANTE", "server", 100)
        store.incident(db, "scope", "CRITICO", "auth", 101)
        assert db.execute("SELECT reason FROM ai_router_incidents").fetchone()[0] == "auth"
        db.execute("UPDATE ai_router_alerts SET status='sent'")
        store.recover(db, "scope", 102)
        store.incident(db, "scope", "IMPORTANTE", "server", 103)
        assert db.execute("SELECT severity FROM ai_router_incidents").fetchone()[0] == "CRITICO"
        rows = db.execute("SELECT severity,status FROM ai_router_alerts").fetchall()
        assert sorted(tuple(r) for r in rows) == [
            ("CRITICO", "sent"),
            ("IMPORTANTE", "sent"),
            ("RECUPERACION", "cancelled"),
        ]


def test_expired_smtp_claim_is_uncertain_and_never_replayed(sqlite_temp_db, monkeypatch):
    with store.transaction() as db:
        store.incident(db, "scope", "CRITICO", "auth", time.time())
        db.execute("UPDATE ai_router_alerts SET status='processing',lease_until=0")
    send = Mock()
    monkeypatch.setattr("services.notifications._send_email", send)
    assert alerts.process_one() is False
    send.assert_not_called()
    with store.transaction() as db:
        assert db.execute("SELECT status FROM ai_router_alerts").fetchone()[0] == "uncertain"


def test_new_models_are_inactive_without_explicit_approval(sqlite_temp_db):
    admin.save_model("gemini", "gemini-helium", {})
    data = admin.snapshot()
    options = data["models"][0]["options"]
    assert not any(options[k] for k in ["enabled", "authorized", "approved", "tools"])


def test_rollup_monitoring_reports_latency_distribution_and_switches(sqlite_temp_db):
    now = time.time()
    for provider, reason in [("groq", "cold_start"), ("gemini", "fallback")]:
        sid = store.reserve(provider, provider, "m", 1, False, {}, reason, now=now)
        assert sid
        store.finish(sid, True, 0.2, input_tokens=10, output_tokens=5, cost=0.00001, now=now + 1)
    data = admin.snapshot()
    assert data["requests"] == 2
    assert data["tokens"] == 30
    assert data["switches"] == 1
    assert data["average_latency"] == 0.2
    assert data["distribution"]["groq"]["requests"] == 1


def test_internal_tool_failures_alert_without_penalizing_provider(sqlite_temp_db):
    for _ in range(3):
        store.record_tool_outcome(False)
    with store.transaction() as db:
        assert (
            db.execute("SELECT reason,severity FROM ai_router_incidents").fetchone()["reason"]
            == "tool_runtime"
        )
        assert db.execute("SELECT count(*) FROM ai_router_samples").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM ai_router_alerts").fetchone()[0] == 1
        db.execute("UPDATE ai_router_alerts SET status='sent'")
    store.record_tool_outcome(True)
    with store.transaction() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM ai_router_alerts WHERE severity='RECUPERACION'"
            ).fetchone()[0]
            == 1
        )


@pytest.mark.parametrize(
    "session_data", [{}, {"admin_authenticated": True, "business_id": 1}, {"user_id": 1}]
)
def test_real_platform_gate_rejects_business_and_customer_sessions(sqlite_temp_db, session_data):
    client = application.app.test_client()
    with client.session_transaction() as session:
        session.update(session_data)
    for method in [client.get, client.post]:
        result = method("/superadmin/ia/monitoreo")
        assert result.status_code == 302
        assert "/superadmin/login" in result.location
