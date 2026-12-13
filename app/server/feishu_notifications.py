"""Deliver durable Sentry alerts to one Feishu group custom bot."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import threading
import time
from datetime import UTC, datetime
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from app.server.intel_store import utc_now_iso

logger = logging.getLogger(__name__)

WEBHOOK = re.compile(r"https://open\.feishu\.cn/open-apis/bot/v2/hook/[A-Za-z0-9_-]{1,128}\Z")
CURSOR_KEY = "bot_plugin.feishu.cursor"
EVENT_LABELS = {"alert.entered": "来敌", "alert.updated": "敌对事件", "alert.cleared": "清空"}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _RetryDelivery(Exception):
    def __init__(self, delay: float = 0) -> None:
        self.delay = delay


class _RateLimited(_RetryDelivery):
    """The platform explicitly reported a rate limit."""


def _plain_label(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit].replace("<", "＜").replace(">", "＞")


def alert_text(event: dict) -> str:
    label = EVENT_LABELS.get(event.get("event_type"))
    payload = event.get("payload") or {}
    system = _plain_label(payload.get("system_name") or event.get("entity_key"), 32)
    if not label or not system:
        return ""
    lines = [f"EVE Sentry｜{system} {label}"]
    if event["event_type"] == "alert.cleared":
        return lines[0]
    try:
        count = max(0, int(payload.get("hostile_count") or 0))
    except (ValueError, TypeError):
        count = 0
    if count:
        lines.append(f"敌对人数｜{count}")
    people = payload.get("hostile_personnel")
    if isinstance(people, list):
        names = dict.fromkeys(
            _plain_label(person.get("name"), 64) for person in people if isinstance(person, dict)
        )
        names.pop("", None)
        if names:
            lines.append("人员｜" + "、".join(list(names)[:8]))
    return "\n".join(lines)


class FeishuWebhook:
    def __init__(self, url: str, signing_secret: str) -> None:
        if not WEBHOOK.fullmatch(url):
            raise ValueError("请填写飞书开放平台的群机器人 Webhook")
        self._url = url
        self._signing_secret = signing_secret
        self._open = build_opener(ProxyHandler({}), _NoRedirect()).open

    def send(self, text: str) -> bool:
        data = {"msg_type": "text", "content": {"text": text}}
        if self._signing_secret:
            timestamp = str(int(time.time()))
            key = f"{timestamp}\n{self._signing_secret}".encode()
            signature = base64.b64encode(hmac.digest(key, b"", hashlib.sha256)).decode("ascii")
            data.update(timestamp=timestamp, sign=signature)
        request = Request(self._url, json.dumps(data, ensure_ascii=False).encode(),
                          headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
        try:
            with self._open(request, timeout=4) as response:
                reply = json.loads(response.read(8193))
        except HTTPError as exc:
            if exc.code == 429 or 500 <= exc.code < 600:
                delay = 5 if exc.code == 429 else 0
                try:
                    delay = max(delay, min(60, int(exc.headers.get("Retry-After", "0"))))
                except (TypeError, ValueError):
                    pass
                if exc.code == 429:
                    raise _RateLimited(delay) from None
                raise _RetryDelivery(delay) from None
            return False
        except (OSError, URLError, ValueError):
            raise _RetryDelivery() from None
        if not isinstance(reply, dict):
            return False
        code = reply.get("code", reply.get("StatusCode"))
        if code == 11232:
            raise _RateLimited(5)
        return type(code) is int and code == 0


class FeishuNotifications:
    """Consume a separate cursor and retry recent events in sequence."""

    def __init__(self, server, repository, revision: str, webhook: FeishuWebhook) -> None:
        self.server = server
        self.repository = repository
        self.revision = revision
        self.webhook = webhook
        self.delivery_failed = False
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._run, name="eve-sentry-feishu-bot", daemon=True)

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self.running:
            self._thread.join(timeout=5)

    def _read_cursor(self) -> int:
        raw = self.repository.setting(CURSOR_KEY) or ""
        revision, _, cursor = raw.partition(":")
        if revision == self.revision and cursor.isdecimal():
            return int(cursor)
        _, _, seq = self.server.store.read_active_event_snapshot()
        return seq

    def _save_cursor(self, cursor: int) -> None:
        self.repository.set_setting(CURSOR_KEY, f"{self.revision}:{cursor}", utc_now_iso())

    def _send(self, text: str, *, retry: bool = False) -> None:
        started = time.monotonic()
        success = False
        error = "rejected"
        try:
            success = self.webhook.send(text)
        except _RetryDelivery as exc:
            error = "rate_limited" if isinstance(exc, _RateLimited) else "transport"
            raise
        except Exception:
            error = "send_failed"
            raise
        finally:
            self.delivery_failed = not success
            try:
                self.repository.record_bot_delivery(
                    "feishu", success, retry=retry, error=error,
                    elapsed_ms=round((time.monotonic() - started) * 1000),
                )
            except Exception:
                logger.warning("Could not record Feishu delivery count")

    @staticmethod
    def _fresh(event: dict) -> bool:
        try:
            created = datetime.fromisoformat(str(event.get("created_at", "")).replace("Z", "+00:00"))
            return 0 <= (datetime.now(UTC) - created).total_seconds() <= 60
        except (TypeError, ValueError, OverflowError):
            return False

    def _run(self) -> None:
        cursor = saved = None
        earliest_attempt = 0.0
        last_attempt_seq = None
        backoff = 1
        unregister = self.server.register_embedded_listener(self._wake.set)
        try:
            while not self._stop.is_set():
                self._wake.clear()
                try:
                    if cursor is None:
                        cursor = self._read_cursor()
                    if cursor != saved:
                        self._save_cursor(cursor)
                        saved = cursor
                    events = self.server.store.list_intel_event_page(after_seq=cursor, limit=50)
                    for event in events:
                        if self._stop.is_set():
                            return
                        text = alert_text(event)
                        if text and self._fresh(event):
                            if self._stop.wait(max(0, earliest_attempt - time.monotonic())):
                                return
                            if self._fresh(event):
                                earliest_attempt = time.monotonic() + 0.7
                                retry = last_attempt_seq == event["seq"]
                                last_attempt_seq = event["seq"]
                                self._send(text, retry=retry)
                        cursor = event["seq"]
                        self._save_cursor(cursor)
                        saved = cursor
                    backoff = 1
                    if len(events) < 50:
                        self._wake.wait(1)
                except _RetryDelivery as exc:
                    self.delivery_failed = True
                    self._stop.wait(max(backoff, exc.delay))
                    backoff = min(30, backoff * 2)
                except Exception:
                    self.delivery_failed = True
                    logger.warning("Feishu notification cursor or event read failed")
                    self._stop.wait(backoff)
                    backoff = min(30, backoff * 2)
        finally:
            unregister()
