"""Login, security headers, PWA files and push notifications."""

import json

from app import push
from app.auth import hash_password, verify_password
from app.dates import fa_digits, gregorian_label, jalali_label
from tests.conftest import HX, PASSWORD


def test_password_hash_roundtrip():
    stored = hash_password("s3cret-password")
    assert verify_password("s3cret-password", stored)
    assert not verify_password("wrong", stored)
    assert not verify_password("anything", "not-a-hash")


def test_dates_use_persian_digits_and_names():
    from datetime import datetime

    moment = datetime(2026, 12, 26)
    assert jalali_label(moment) == "شنبه ۵ دی ۱۴۰۵"
    assert gregorian_label(moment) == "۲۶ دسامبر ۲۰۲۶"
    assert fa_digits(2026) == "۲۰۲۶"


def test_health(client):
    res = client.get("/app/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_pages_redirect_to_login_when_logged_out(client):
    for path in ("/app/", "/app/practice", "/app/progress", "/app/settings"):
        res = client.get(path, follow_redirects=False)
        assert res.status_code == 303, path
        assert res.headers["location"] == "/app/login"


def test_htmx_request_when_logged_out_redirects_whole_page(client):
    res = client.post("/app/tasks/1/toggle", headers=HX, follow_redirects=False)
    assert res.status_code == 401
    assert res.headers["hx-redirect"] == "/app/login"


def test_wrong_password_is_rejected(client):
    res = client.post("/app/login", data={"password": "nope"}, follow_redirects=False)
    assert res.status_code == 401
    assert "رمز درست نیست" in res.text


def test_login_then_logout(client):
    client.post("/app/login", data={"password": PASSWORD})
    assert client.get("/app/", follow_redirects=False).status_code == 200
    client.post("/app/logout")
    assert client.get("/app/", follow_redirects=False).status_code == 303


def test_security_headers_allow_pyodide_only_from_jsdelivr(client):
    csp = client.get("/app/login").headers["content-security-policy"]
    assert "'wasm-unsafe-eval'" in csp
    assert "https://cdn.jsdelivr.net" in csp
    assert "'unsafe-eval'" not in csp.replace("'wasm-unsafe-eval'", "")
    assert "'unsafe-inline'" not in csp


def test_posts_from_other_sites_are_refused(auth):
    res = auth.post("/app/day/2030-01-07/rest", data={"rest": "1"}, headers={"Origin": "https://evil.example"})
    assert res.status_code == 403
    ok = auth.post(
        "/app/day/2030-01-07/rest",
        data={"rest": "1"},
        headers={"Origin": "https://samori.tech"},
        follow_redirects=False,
    )
    assert ok.status_code == 303


def test_pages_have_no_inline_styles(auth):
    # The page's security rules block inline styles, so none may appear.
    for path in ("/app/", "/app/day/2030-01-07", "/app/practice", "/app/progress", "/app/settings",
                 "/app/practice/topic/variables", "/app/practice/x/variables-code"):
        html = auth.get(path).text
        assert "style=" not in html, path
        assert "<style" not in html, path


def test_pwa_files(client):
    manifest = client.get("/app/manifest.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    data = manifest.json()
    assert data["scope"] == "/app/" and data["start_url"] == "/app/"
    sw = client.get("/app/sw.js")
    assert sw.status_code == 200
    assert sw.headers["cache-control"] == "private, no-cache"


SUB = {"endpoint": "https://web.push.apple.com/abc", "keys": {"p256dh": "key", "auth": "secret"}}


def test_push_endpoints_need_login(client):
    assert client.post("/app/push/subscribe", json=SUB).status_code == 401
    assert client.post("/app/push/test", json={}).status_code == 401
    assert client.post("/app/push/seen", json={"endpoint": SUB["endpoint"]}).status_code == 401


def test_push_subscribe_saves_once(auth, db):
    assert auth.post("/app/push/subscribe", json=SUB).json() == {"saved": True}
    assert auth.post("/app/push/subscribe", json=SUB).json() == {"saved": True}
    assert push.count(db) == 1


def test_push_rejects_non_https_endpoint(auth):
    bad = {**SUB, "endpoint": "http://evil.example/x"}
    assert auth.post("/app/push/subscribe", json=bad).status_code == 422


def test_push_test_without_subscription(auth):
    assert auth.post("/app/push/test", json={"delay_seconds": 0}).json()["scheduled"] is False


def test_payload_is_declarative_web_push(settings):
    payload = json.loads(push.build_payload("عنوان", "متن", badge=3))
    assert payload["web_push"] == 8030
    assert payload["notification"]["title"] == "عنوان"
    assert payload["notification"]["navigate"] == "https://samori.tech/app/"
    assert payload["notification"]["app_badge"] == "3"


def test_badge_counts_notifications_until_the_app_is_opened(auth, db, settings, monkeypatch):
    from dataclasses import replace

    from pywebpush import WebPushException

    from app import config

    monkeypatch.setattr(config, "settings", replace(settings, vapid_private_key="key"))
    badges, fail = [], {"now": False}

    def fake_webpush(data, **_):
        if fail["now"]:
            raise WebPushException("down", response=None)
        badges.append(json.loads(data)["notification"]["app_badge"])

    monkeypatch.setattr(push, "webpush", fake_webpush)
    auth.post("/app/push/subscribe", json=SUB)

    assert push.send_to_all(db, "یک", "") == 1
    assert push.send_to_all(db, "دو", "") == 1
    fail["now"] = True
    assert push.send_to_all(db, "نرسید", "") == 0  # a notification that never arrived is not counted
    fail["now"] = False
    assert push.send_to_all(db, "سه", "") == 1
    assert badges == ["1", "2", "3"]

    assert auth.post("/app/push/seen", json={"endpoint": SUB["endpoint"]}).json() == {"cleared": True}
    push.send_to_all(db, "بعد از باز کردن اپ", "")
    assert badges[-1] == "1"


def test_push_seen_for_an_unknown_phone(auth):
    assert auth.post("/app/push/seen", json={"endpoint": "https://web.push.apple.com/other"}).json() == {
        "cleared": False
    }
    assert auth.post("/app/push/seen", json={"endpoint": "http://evil.example/x"}).status_code == 422


def test_stage1_subscription_file_is_imported(settings):
    from fastapi.testclient import TestClient

    from app.db import SessionLocal
    from app.main import app as fastapi_app

    (settings.data_dir / "push_subscriptions.json").write_text(json.dumps([SUB]), encoding="utf-8")
    with TestClient(fastapi_app):
        with SessionLocal() as session:
            assert push.count(session) == 1
    assert not (settings.data_dir / "push_subscriptions.json").exists()
