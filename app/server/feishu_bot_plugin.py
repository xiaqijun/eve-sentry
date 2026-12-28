"""Feishu group bot settings for the Sentry plugin registry."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from app.server.auth import AuthError
from app.server.feishu_notifications import CURSOR_KEY, WEBHOOK, FeishuNotifications, FeishuWebhook, event_outcomes
from app.server.intel_store import utc_now_iso
from app.server.seat_token_vault import EncryptedSettingVault

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Settings:
    enabled: bool = False
    revision: str = "unconfigured"
    webhook_url: str = field(default="", repr=False)
    signing_secret: str = field(default="", repr=False)


class FeishuBotPlugin:
    id = "feishu"

    def __init__(self, server, vault: EncryptedSettingVault | None) -> None:
        self.server = server
        self.vault = vault
        self.runtime: FeishuNotifications | None = None
        self.storage_error = False
        self._settings = _Settings()
        self._lock = threading.RLock()
        self._supported = all(callable(getattr(getattr(server, "store", None), name, None))
                              for name in ("list_intel_event_page", "read_active_event_snapshot"))
        if vault is not None:
            try:
                raw = vault.load()
                if raw:
                    values = _Settings(**json.loads(raw))
                    if type(values.enabled) is not bool or not isinstance(values.revision, str):
                        raise ValueError("invalid Feishu settings")
                    self._validate_fields(values.webhook_url, values.signing_secret, values.enabled)
                    self._settings = values
            except Exception:
                self.storage_error = True
                logger.error("Could not read encrypted Feishu bot configuration")

    @staticmethod
    def _validate_fields(url: str, secret: str, enabled: bool) -> None:
        if not isinstance(url, str) or ((url or enabled) and not WEBHOOK.fullmatch(url)):
            raise ValueError("请填写飞书开放平台的群机器人 Webhook")
        if (not isinstance(secret, str) or len(secret) > 512
                or any(not 33 <= ord(char) <= 126 for char in secret)):
            raise ValueError("飞书签名密钥格式无效")

    def start(self) -> None:
        with self._lock:
            values = self._settings
            if (not self.vault or self.storage_error or not self._supported or not values.enabled
                    or (self.runtime and self.runtime.running)):
                return
            self.runtime = FeishuNotifications(
                self.server, self.vault.repository, values.revision,
                FeishuWebhook(values.webhook_url, values.signing_secret),
            )
            self.runtime.start()

    def stop(self) -> None:
        with self._lock:
            if self.runtime is not None:
                self.runtime.stop()

    def snapshot(self) -> dict[str, Any]:
        stats = metrics = outcomes = None
        if self.vault is not None:
            try:
                stats = self.vault.repository.bot_delivery_stats(self.id)
                metrics = self.vault.repository.bot_delivery_metrics(self.id)
                outcomes = event_outcomes(self.vault.repository)
            except Exception:
                logger.warning("Could not read Feishu delivery counts")
        with self._lock:
            values = self._settings
            return {
                "id": self.id, "title": "飞书群机器人", "enabled": values.enabled,
                "credentials_configured": bool(values.webhook_url),
                "running": bool(self.runtime and self.runtime.running),
                "delivery_failed": bool(self.runtime and self.runtime.delivery_failed),
                "delivery_stats": stats,
                "event_delivery": {
                    **outcomes, "total": sum(outcomes.values()),
                    "oldest_pending_seconds": getattr(self.runtime, "oldest_pending_seconds", None),
                } if outcomes is not None else None,
                "delivery_metrics": metrics,
                "editable": self.vault is not None and self._supported and not self.storage_error,
                "configuration_error": self.storage_error, "revision": values.revision,
                "fields": [
                    {"key": "webhook_url", "label": "Webhook 地址", "secret": True,
                     "max_length": 256, "configured": bool(values.webhook_url)},
                    {"key": "signing_secret", "label": "签名密钥（可选）", "secret": True,
                     "max_length": 512, "clearable": True, "configured": bool(values.signing_secret)},
                ],
            }

    def update(self, payload: dict[str, Any]) -> None:
        enabled, fields = payload.get("enabled"), payload.get("fields")
        if (set(payload) - {"enabled", "revision", "fields"} or type(enabled) is not bool
                or not isinstance(payload.get("revision"), str) or not isinstance(fields, dict)
                or set(fields) - {"webhook_url", "signing_secret"}):
            raise ValueError("请提交启用状态、配置版本和飞书接入字段")
        with self._lock:
            if not self.vault or self.storage_error or not self._supported:
                raise AuthError("飞书通知配置暂不可用", 503, "bot_settings_unavailable")
            current = self._settings
            if payload["revision"] != current.revision:
                raise AuthError("配置已更新，请刷新后重试", 409, "settings_conflict")
            url = fields.get("webhook_url", "")
            secret = fields.get("signing_secret", "")
            if not isinstance(url, str) or (secret is not None and not isinstance(secret, str)):
                raise ValueError("飞书接入字段格式无效")
            url = url.strip() or current.webhook_url
            secret = "" if secret is None else secret.strip() or current.signing_secret
            self._validate_fields(url, secret, enabled)
            if (enabled, url, secret) == (current.enabled, current.webhook_url, current.signing_secret):
                self.start()
                return

            was_running = bool(self.runtime and self.runtime.running)
            self.stop()
            if self.runtime is not None and self.runtime.running:
                raise AuthError("飞书投递正在停止，请稍后重试", 503, "bot_stop_pending")
            revision = uuid4().hex
            try:
                cursor_setting: dict[str, str] = {}
                if enabled:
                    _, _, baseline = self.server.store.read_active_event_snapshot()
                    cursor_setting[CURSOR_KEY] = f"{revision}:{baseline}"
                self.vault.save(json.dumps({"enabled": enabled, "revision": revision, "webhook_url": url,
                                            "signing_secret": secret}), utc_now_iso(), settings=cursor_setting)
            except Exception:
                if was_running:
                    self.start()
                raise AuthError("飞书设置保存失败", 503, "bot_settings_storage_error") from None
            self._settings = _Settings(enabled, revision, url, secret)
            self.runtime = None
            self.start()
