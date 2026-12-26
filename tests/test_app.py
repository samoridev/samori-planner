import json

import pytest
from fastapi.testclient import TestClient

from app import push
from app.auth import hash_password, verify_password
from app.config import settings
from app.dates import fa_digits, gregorian_label, jalali_label

PASSWORD = "correct horse battery staple"


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Settings are frozen, so swap in a copy with a test password and a temp data dir.
    from dataclasses import replace

    import app.auth
    import app.main
    import app.push

    test_settings = replace(settings, password_hash=hash_password(PASSWORD), data_dir=tmp_path)
    monkeypatch.setattr(app.main, "settings", test_settings)
    monkeypatch.setattr(app.push, "settings", test_settings)
    with TestClient(app.main.app, base_url="http://testserver") as c:
        yield c


def login(client):
    return client.post("/app/login", data={"password": PASSWORD}, follow_redirects=False)


# ---------- Password hashing ----------


def test_password_hash_roundtrip():
    stored = hash_password("s3cret-password")
    assert verify_password("s3cret-password", stored)
    assert not verify_password("wrong", stored)
    assert not verify_password("anything", "not-a-hash")


# ---------- Dates ----------


def test_dates_use_persian_digits_and_names():
    from datetime import datetime

    moment = datetime(2026, 12, 26)
    assert jalali_label(moment) == "شنبه ۵ دی ۱۴۰۵"
    assert gregorian_label(moment) == "۲۶ دسامبر ۲۰۲۶"
    assert fa_digits(2026) == "۲۰۲۶"


# ---------- Pages and login ----------


def test_health(client):
    res = client.get("/app/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_home_redirects_to_login_when_logged_out(client):
    res = client.get("/app/", follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"] == "/app/login"


def test_wrong_password_is_rejected(client):
    res = client.post("/app/login", data={"password": "nope"}, follow_redirects=False)
    assert res.status_code == 401
    assert "رمز درست نیست" in res.text


def test_login_then_home(client):
    res = login(client)
    assert res.status_code == 303
    home = client.get("/app/")
    assert home.status_code == 200
    assert 'dir="rtl"' in home.text


def test_logout(client):
    login(client)
    client.post("/app/logout")
    assert client.get("/app/", follow_redirects=False).status_code == 303


def test_security_headers_allow_pyodide_only_from_jsdelivr(client):
    csp = client.get("/app/login").headers["content-security-policy"]
    assert "'wasm-unsafe-eval'" in csp
    assert "https://cdn.jsdelivr.net" in csp
    assert "'unsafe-eval'" not in csp.replace("'wasm-unsafe-eval'", "")


def test_pwa_files(client):
    manifest = client.get("/app/manifest.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    data = manifest.json()
    assert data["scope"] == "/app/" and data["start_url"] == "/app/"
    sw = client.get("/app/sw.js")
    assert sw.status_code == 200
    assert sw.headers["cache-control"] == "no-cache"


# ---------- Push ----------

SUB = {
    "endpoint": "https://web.push.apple.com/abc",
    "keys": {"p256dh": "key", "auth": "secret"},
}


def test_push_endpoints_need_login(client):
    assert client.post("/app/push/subscribe", json=SUB).status_code == 401
    assert client.post("/app/push/test", json={}).status_code == 401


def test_push_subscribe_saves_once(client):
    login(client)
    assert client.post("/app/push/subscribe", json=SUB).json() == {"saved": True}
    assert client.post("/app/push/subscribe", json=SUB).json() == {"saved": True}
    assert len(push.load_subscriptions()) == 1


def test_push_rejects_non_https_endpoint(client):
    login(client)
    bad = {**SUB, "endpoint": "http://evil.example/x"}
    assert client.post("/app/push/subscribe", json=bad).status_code == 422


def test_push_test_without_subscription(client):
    login(client)
    assert client.post("/app/push/test", json={"delay_seconds": 0}).json()["scheduled"] is False


def test_payload_is_declarative_web_push():
    payload = json.loads(push.build_payload("عنوان", "متن"))
    assert payload["web_push"] == 8030
    assert payload["notification"]["title"] == "عنوان"
    assert payload["notification"]["navigate"].endswith("/app/")
