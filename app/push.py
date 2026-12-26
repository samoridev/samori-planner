"""Web Push: store the phone's subscription and send notifications to it.

Payloads use the Declarative Web Push format, so iOS 18.4+ can show them
even when the service worker is not running. Other browsers read the same JSON
in the service worker (see static/sw.js).
"""

import json
import logging
from pathlib import Path

from pywebpush import WebPushException, webpush
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import config
from app.db import utcnow
from app.models import PushSubscription

log = logging.getLogger(__name__)


def save_subscription(db: Session, endpoint: str, p256dh: str, auth: str) -> None:
    row = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == endpoint))
    if row is None:
        db.add(PushSubscription(endpoint=endpoint, p256dh=p256dh, auth=auth))
    else:
        row.p256dh, row.auth = p256dh, auth
    db.commit()


def count(db: Session) -> int:
    return db.scalar(select(func.count(PushSubscription.id))) or 0


def import_legacy_file(db: Session, data_dir: Path) -> int:
    """Stage 1 kept subscriptions in a JSON file. Move them into the database once."""
    path = data_dir / "push_subscriptions.json"
    if not path.exists():
        return 0
    subs = json.loads(path.read_text(encoding="utf-8"))
    for sub in subs:
        save_subscription(db, sub["endpoint"], sub["keys"]["p256dh"], sub["keys"]["auth"])
    path.rename(path.with_suffix(".json.imported"))
    log.info("Imported %d push subscription(s) from the stage 1 file", len(subs))
    return len(subs)


def build_payload(title: str, body: str, path: str = "/app/", badge: int | None = None) -> str:
    notification = {
        "title": title,
        "body": body,
        "navigate": config.settings.public_url + path,
        "lang": "fa",
        "dir": "rtl",
    }
    if badge is not None:
        notification["app_badge"] = str(max(int(badge), 0))
    return json.dumps({"web_push": 8030, "notification": notification}, ensure_ascii=False)


def send_to_all(
    db: Session, title: str, body: str, path: str = "/app/", badge: int | None = None
) -> int:
    """Send one notification to every saved subscription. Returns how many were sent.

    Blocking (it makes HTTP calls), so call it from a thread, not directly in async code.
    """
    settings = config.settings
    if not settings.vapid_private_key:
        return 0
    payload = build_payload(title, body, path, badge)
    sent = 0
    for sub in db.scalars(select(PushSubscription)).all():
        try:
            webpush(
                subscription_info={"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
                data=payload,
                vapid_private_key=settings.vapid_private_key,
                vapid_claims={"sub": settings.vapid_subject},
                ttl=60 * 60,
                headers={"Urgency": "high"},
                timeout=10,
            )
            sub.last_ok_at = utcnow()
            sent += 1
        except WebPushException as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (404, 410):
                # The phone dropped this subscription (app removed or permission revoked).
                db.delete(sub)
                log.info("Removed expired push subscription")
            else:
                log.warning("Push failed with status %s", status)
    db.commit()
    return sent
