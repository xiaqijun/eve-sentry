"""Manage QQ settings and replace the embedded worker without restarting Sentry."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from app.server.auth import AuthError
from app.server.intel_store import utc_now_iso
from app.server.bot_metrics import delivery_metrics
from app.server.qq_bot_runtime import EmbeddedEventSource, QQBotRuntime, QQBotRuntimeConfig
from app.server.seat_token_vault import EncryptedSettingVault

logger = logging.getLogger(__name__)

FIELDS = (
    ("app_id", "App ID", False, 128),
    ("app_secret", "App Secret", True, 512),
    ("database_url", "数据库连接", True, 2048),
    ("redis_url", "Redis 连接", True, 2048),
)


class QQBotPlugin:
    id = "qq"

    def __init__(self, server, startup: QQBotRuntimeConfig, enabled: bool, vault: EncryptedSettingVault | None) -> None:
        self.server = server
        self.config = startup
        self.enabled = enabled
        self.vault = vault
        self.revision = "environment"
        self.storage_error = False
        self.runtime: QQBotRuntime | None = None
        self._lock = threading.RLock()
        self._allowed_hosts = {
            key: {"localhost", "127.0.0.1", "::1", self._hostname(getattr(startup, key))}
            for key in ("database_url", "redis_url")
        }
        if vault is not None:
            self._load()

    @staticmethod
    def _hostname(url: str) -> str:
        try:
            return urlsplit(url).hostname or ""
        except ValueError:
            return ""

    def _load(self) -> None:
        try:
            raw = self.vault.load()
            if not raw:
                return
            saved = json.loads(raw)
            fields = saved["fields"]
            if (type(saved["enabled"]) is not bool or not isinstance(saved["revision"], str)
                    or not saved["revision"] or saved["revision"] == "environment"
                    or not isinstance(fields, dict)
                    or any(not isinstance(value, str) for value in fields.values())):
                raise ValueError("invalid saved QQ settings")
            self.config = replace(self.config, **{key: fields[key] for key, *_ in FIELDS if key in fields})
            self.enabled = saved["enabled"]
            self.revision = saved["revision"]
        except Exception:
            self.storage_error = True
            logger.error("Could not read encrypted QQ bot configuration")

    def start(self) -> None:
        with self._lock:
            if not self.enabled or self.storage_error or (self.runtime and self.runtime.running):
                return
            self.runtime = QQBotRuntime(
                replace(self.config, events_url=f"{self.server.url}/api/v1/events"),
                event_source=EmbeddedEventSource(self.server),
            )
            self.runtime.start()

    def stop(self) -> None:
        with self._lock:
            if self.runtime is not None:
                self.runtime.stop()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            config = self.config
            runtime_error = getattr(self.runtime, "last_error", "") or ""
            status = {
                "id": self.id,
                "title": "QQ 机器人",
                "enabled": self.enabled and not self.storage_error,
                "credentials_configured": bool(self.config.app_id and self.config.app_secret),
                "running": bool(self.runtime and self.runtime.running),
                "runtime_error": (
                    "source_missing" if runtime_error.startswith("bot source directory not found:")
                    else "worker_stopped" if runtime_error else None
                ),
                "editable": self.vault is not None and not self.storage_error,
                "configuration_error": self.storage_error,
                "revision": self.revision,
                "fields": [
                    {
                        "key": key, "label": label, "secret": secret, "max_length": limit,
                        "configured": bool(getattr(self.config, key)),
                        **({"value": getattr(self.config, key)} if not secret else {}),
                    }
                    for key, label, secret, limit in FIELDS
                ],
            }
        # A broken saved configuration has no trustworthy application to look up.
        status["delivery_stats"] = None
        status["delivery_metrics"] = None
        if not status["configuration_error"] and config.app_id:
            try:
                from bot.src.eve_risk.delivery_stats import read_delivery_stats
            except ImportError:
                return status

            counts = read_delivery_stats(config.redis_url, config.app_id, include_metrics=True)
            if counts is not None:
                status["delivery_stats"] = {name: counts[name] for name in ("success", "failed")}
                if timing := counts.get("timing"):
                    try:
                        metrics = delivery_metrics(*timing)
                    except (ValueError, TypeError, KeyError):
                        metrics = None
                    status["delivery_metrics"] = metrics
                    status["delivery_failed"] = bool(metrics and metrics["consecutive_failures"])
        return status

    def _validate_connection(self, key: str, value: str, label: str) -> None:
        schemes = {"postgresql+asyncpg"} if key == "database_url" else {"redis", "rediss"}
        try:
            url = urlsplit(value)
            port = url.port
        except ValueError:
            raise ValueError(f"{label}地址无效") from None
        if (not url.hostname or url.scheme not in schemes or port == 0
                or "?" in value or "#" in value or "\\" in value):
            raise ValueError(f"{label}地址无效")
        if url.hostname not in self._allowed_hosts[key]:
            raise ValueError(f"{label}须使用本机或服务端已配置的主机")

    def update(self, payload: dict[str, Any]) -> None:
        if (set(payload) - {"enabled", "revision", "fields"} or type(payload.get("enabled")) is not bool
                or not isinstance(payload.get("revision"), str) or not isinstance(payload.get("fields"), dict)):
            raise ValueError("请提交启用状态、配置版本和接入字段")
        updates = payload["fields"]
        if set(updates) - {key for key, *_ in FIELDS}:
            raise ValueError("存在未知的 QQ 接入字段")

        with self._lock:
            if self.vault is None or self.storage_error:
                raise AuthError("BOT 配置存储暂不可用", 503, "bot_settings_unavailable")
            if payload["revision"] != self.revision:
                raise AuthError("配置已更新，请刷新后重试", 409, "settings_conflict")
            current = self.config
            fields = {}
            for key, label, secret, limit in FIELDS:
                previous = getattr(current, key)
                value = updates.get(key, previous)
                if not isinstance(value, str):
                    raise ValueError(f"{label}格式无效")
                value = value.strip()
                if secret and not value:
                    value = previous
                if value != previous:
                    if len(value) > limit or any(not 33 <= ord(char) <= 126 for char in value):
                        raise ValueError(f"{label}格式无效")
                    if key in self._allowed_hosts:
                        self._validate_connection(key, value, label)
                fields[key] = value
            candidate = replace(current, **fields)
            enabled = payload["enabled"]
            if enabled and not (candidate.app_id and candidate.app_secret):
                raise ValueError("启用 QQ 机器人需要填写 App ID 和 App Secret")
            if (candidate, enabled) == (current, self.enabled):
                self.start()
                return

            was_running = bool(self.runtime and self.runtime.running)
            self.stop()
            if self.runtime is not None and self.runtime.running:
                raise AuthError("QQ 机器人正在停止，请稍后重试", 503, "bot_stop_pending")
            revision = uuid4().hex
            try:
                self.vault.save(json.dumps({"fields": fields, "enabled": enabled, "revision": revision}), utc_now_iso())
            except Exception:
                if was_running:
                    self.start()
                raise AuthError("BOT 设置保存失败", 503, "bot_settings_storage_error") from None
            self.config, self.enabled, self.revision = candidate, enabled, revision
            self.runtime = None
            self.start()
