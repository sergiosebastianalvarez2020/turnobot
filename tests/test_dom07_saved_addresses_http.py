"""Real customer routes enforce consent, CSRF and tenant ownership."""

from contextlib import closing

import pytest

from services.identity import sessions
from tests.test_google_calendar_hybrid import db_connect  # noqa: F401
from tests.test_persistent_identity import ORIGIN, identity_env, login, post  # noqa: F401


@pytest.mark.no_pg
def test_customer_saved_address_lifecycle(identity_env, monkeypatch):  # noqa: F811
    import routes.domicilio_saved_addresses as routes

    env = identity_env
    monkeypatch.setattr(routes, "get_connection", env.connect)
    monkeypatch.setenv("TURNOBOT_DOMICILIO_ENABLED", "1")
    monkeypatch.setenv("DOMICILIO_LOCATION_KEY", "synthetic-location-secret-at-least-32-characters")
    with closing(env.connect()) as db:
        db.execute(
            "INSERT INTO domicilio_settings(business_id,authorized,module_active,mode) "
            "VALUES(?,1,1,'ambas')",
            (env.bid,),
        )
        db.execute(
            "INSERT INTO domicilio_saved_address_settings(business_id,enabled) "
            "VALUES(?,TRUE) RETURNING business_id",
            (env.bid,),
        )
        db.commit()
    path = "/b/identity/cliente/domicilios"
    location = {"locality": "Catamarca", "zone": "Centro", "street": "Secreto 123"}
    payload = {"label": "Casa", "location": location, "consent_to_save": True}
    assert post(env, path, payload).status_code == 401
    login(env)
    assert post(env, path, payload).status_code == 403
    assert (
        post(env, path, {**payload, "consent_to_save": False}, customer_csrf=True).status_code
        == 400
    )
    assert post(env, path, payload, customer_csrf=True).status_code == 200
    listing = env.client.get(path, base_url=ORIGIN)
    assert listing.status_code == 200
    address = listing.json["addresses"][0]
    assert address["location"]["street"] == "Secreto 123"
    item = path + "/" + str(address["id"])
    csrf = env.client.get_cookie(sessions.CSRF_COOKIE, domain="turnobot.test").value
    headers = {"X-Customer-CSRF": csrf}
    assert (
        env.client.put(
            item, json={"make_default": True}, headers=headers, base_url=ORIGIN
        ).status_code
        == 200
    )
    assert env.client.get(path, base_url=ORIGIN).json["addresses"][0]["is_default"]
    changed = {
        "label": "Casa editada",
        "location": {**location, "street": "Nueva 456"},
        "consent_to_save": True,
    }
    assert env.client.put(item, json=changed, headers=headers, base_url=ORIGIN).status_code == 200
    assert (
        env.client.get(path, base_url=ORIGIN).json["addresses"][0]["location"]["street"]
        == "Nueva 456"
    )
    foreign = "/b/other-identity/cliente/domicilios/" + str(address["id"])
    assert env.client.delete(foreign, headers=headers, base_url=ORIGIN).status_code in {403, 404}
    assert env.client.delete(item, headers=headers, base_url=ORIGIN).status_code == 200
    assert env.client.get(path, base_url=ORIGIN).json["addresses"] == []
    with closing(env.connect()) as db:
        db.execute(
            "UPDATE domicilio_saved_address_settings SET enabled=FALSE WHERE business_id=?",
            (env.bid,),
        )
        db.commit()
    assert env.client.get(path, base_url=ORIGIN).status_code == 403
