"""Telegram Bot API: the second channel for reminders, and where backups are sent.

The bot token is a secret: it is never logged and never sent back to the page.
"""

import logging
import time

import requests

log = logging.getLogger(__name__)
API = "https://api.telegram.org/bot{token}/{method}"
ATTEMPTS = 3


class TelegramError(Exception):
    pass


def _json(res: requests.Response) -> dict:
    """The answer as a dict. A proxy or an outage page may send something else than JSON."""
    try:
        body = res.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _call(token: str, method: str, *, data: dict, files: dict | None = None) -> dict:
    """Call one Bot API method, retrying network errors, rate limits and server errors."""
    url = API.format(token=token, method=method)
    for attempt in range(1, ATTEMPTS + 1):
        try:
            res = requests.post(url, data=data, files=files, timeout=20)
        except requests.RequestException as exc:
            # The exception text can contain the URL (and so the token): log only its type.
            reason = type(exc).__name__
        else:
            if res.status_code == 429:
                wait = _json(res).get("parameters", {}).get("retry_after", 2)
                time.sleep(min(int(wait), 10))
                continue
            if res.status_code < 500:
                body = _json(res)
                if not body.get("ok"):
                    raise TelegramError(body.get("description", f"HTTP {res.status_code}"))
                return body["result"]
            reason = f"HTTP {res.status_code}"
        log.warning("Telegram %s failed (%s), attempt %d", method, reason, attempt)
        time.sleep(attempt)
    raise TelegramError("Telegram is not reachable")


def send_message(token: str, chat: str, text: str) -> None:
    _call(token, "sendMessage", data={"chat_id": chat, "text": text})


def send_document(token: str, chat: str, filename: str, content: bytes, caption: str) -> None:
    _call(
        token,
        "sendDocument",
        data={"chat_id": chat, "caption": caption},
        files={"document": (filename, content, "application/gzip")},
    )


def bot_name(token: str) -> str:
    """The bot's @username, to show which bot is connected."""
    return _call(token, "getMe", data={}).get("username", "")
