"""Web Push: store the phone's subscription and send notifications to it.

Stage 1 keeps subscriptions in a small JSON file. Stage 2 moves them to PostgreSQL.
Payloads use the Declarative Web Push format, so iOS 18.4+ can show them
even when the service worker is not running. Other browsers read the same JSON
in the service worker (see static/sw.js).
"""

import json
import logging
import threading

from pywebpush import WebPushException, webpush

from app.config import settings

log = logging.getLogger(__name__)
_lock = threading.Lock()


def _store_path():
    return settings.data_dir / "push_subscriptions.json"


def load_subscriptions() -> list[dict]:
    path = _store_path()
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _save_subscriptions(subs: list[dict]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(subs, indent=2), encoding="utf-8")


def add_subscription(sub: dict) -> None:
    with _lock:
        subs = [s for s in load_subscriptions() if s["endpoint"] != sub["endpoint"]]
        subs.append(sub)
        _save_subscriptions(subs)


def remove_subscription(endpoint: str) -> None:
    with _lock:
        subs = [s for s in load_subscriptions() if s["endpoint"] != endpoint]
        _save_subscriptions(subs)


def build_payload(title: str, body: str, path: str = "/app/") -> str:
    url = settings.public_url + path
    return json.dumps(
        {
            "web_push": 8030,
            "notification": {"title": title, "body": body, "navigate": url, "lang": "fa", "dir": "rtl"},
        },
        ensure_ascii=False,
    )


def send_to_all(title: str, body: str, path: str = "/app/") -> int:
    """Send one notification to every saved subscription. Returns how many were sent.

    Blocking (it makes HTTP calls), so call it from a thread, not directly in async code.
    """
    payload = build_payload(title, body, path)
    sent = 0
    for sub in load_subscriptions():
        try:
            webpush(
                subscription_info=sub,
                data=payload,
                vapid_private_key=settings.vapid_private_key,
                vapid_claims={"sub": settings.vapid_subject},
                ttl=60 * 60,
                headers={"Urgency": "high"},
                timeout=10,
            )
            sent += 1
        except WebPushException as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (404, 410):
                # The phone dropped this subscription (app removed or permission revoked).
                remove_subscription(sub["endpoint"])
                log.info("Removed expired push subscription")
            else:
                log.warning("Push failed with status %s: %s", status, exc)
    return sent
