"""Persistence and Shanghai reporting windows for delivery diagnostics."""

from types import SimpleNamespace

from app.server import bot_metrics
from app.server.auth_store import AuthRepository
from app.server.bot_metrics import HOUR, delivery_metrics
from tests.auth_test_store import AuthTestStore


def test_day_boundary_partial_window_and_weighted_average():
    # UTC 16:00 starts a new day in Shanghai.
    midnight = (20200 * 24 + 16) * HOUR
    hour = midnight // HOUR
    state = {
        "started_at": midnight - 7200,
        "last_attempt_at": midnight + 12,
        "consecutive_failures": 0,
    }
    buckets = {
        hour - 24: {"failed": 100},
        hour - 2: {"success": 3, "elapsed_ms": 300, "retries": 1},
        hour: {"failed": 1, "elapsed_ms": 700},
    }
    data = delivery_metrics(state, buckets, now=midnight + 55)
    assert data["today"] == 1 and data["sample_count"] == 4
    assert data["avg_latency_ms"] == 250 and data["retries"] == 1
    assert len(data["hourly"]) == 24
    assert data["hourly"][-4]["failed"] is None
    assert data["hourly"][-2]["success"] == 0
    assert data["hourly"][-1] == {"at": midnight, "success": 0, "failed": 1}
    assert not delivery_metrics({}, buckets, now=midnight)
    idle = delivery_metrics(state, buckets, now=midnight + 24 * HOUR)
    assert idle["avg_latency_ms"] is None and idle["today"] == 0


def test_hourly_retention_recovery_and_legacy_counters(tmp_path, monkeypatch):
    store = AuthTestStore(tmp_path / "metrics.json")
    repo = AuthRepository(store._connect)
    instant = 1_800_000_000
    monkeypatch.setattr(bot_metrics, "time", SimpleNamespace(time=lambda: instant))
    try:
        repo.record_bot_delivery("feishu", True)
        assert repo.bot_delivery_metrics("feishu") is None
        for _ in range(26):
            repo.record_bot_delivery(
                "feishu", False, elapsed_ms=130, error="never expose raw details"
            )
            instant += HOUR
        status = repo.bot_delivery_metrics("feishu")
        assert status["last_error"] == "send_failed"
        assert status["consecutive_failures"] == 26
        assert status["sample_count"] == 23
        repo.record_bot_delivery("feishu", True, elapsed_ms=10, retry=True)
        data = repo.bot_delivery_metrics("feishu")
        assert data["avg_latency_ms"] == 125
        assert data["last_failure_at"] == instant - HOUR
        assert data["last_attempt_at"] == instant
        assert data["consecutive_failures"] == 0 and data["retries"] == 1
        assert len(repo._all("SELECT * FROM bot_delivery_hours")) == 24
        assert repo.bot_delivery_stats("feishu") == {"success": 2, "failed": 26}
    finally:
        store.close()


def test_feishu_counts_only_retried_event_and_classifies_limits(tmp_path, monkeypatch):
    from datetime import UTC, datetime
    from urllib.error import HTTPError

    from app.server.feishu_notifications import (
        CURSOR_KEY,
        FeishuNotifications,
        FeishuWebhook,
    )

    store = AuthTestStore(tmp_path / "events.json")
    repo = AuthRepository(store._connect)
    repo.set_setting(CURSOR_KEY, "test:0", datetime.now(UTC).isoformat())
    current = datetime.now(UTC).isoformat()
    records = [
        {
            "seq": i,
            "event_type": "alert.entered",
            "created_at": current,
            "payload": {"system_name": "private-system", "hostile_count": 1},
        }
        for i in (1, 2)
    ]

    def page(*, after_seq, limit):
        if after_seq == 2:
            worker._stop.set()
        return records[after_seq:]

    server = SimpleNamespace(
        store=SimpleNamespace(list_intel_event_page=page),
        register_embedded_listener=lambda _: lambda: None,
    )
    calls = []
    hook = FeishuWebhook("https://open.feishu.cn/open-apis/bot/v2/hook/test", "")

    def request(*args, **kwargs):
        import io

        calls.append(1)
        if len(calls) == 1:
            raise HTTPError("private-url", 429, "private-detail", {}, None)
        if len(calls) > 3:
            worker._stop.set()
        return io.BytesIO(b'{"code":0}')

    monkeypatch.setattr(hook, "_open", request)
    worker = FeishuNotifications(server, repo, "test", hook)
    monkeypatch.setattr(worker._stop, "wait", lambda _delay: False)
    monkeypatch.setattr(worker._wake, "wait", lambda _delay: None)
    try:
        worker.start()
        worker._thread.join(3)
        assert not worker.running
        metrics = repo.bot_delivery_metrics("feishu")
        assert len(calls) == 3 and metrics["retries"] == 1
        assert metrics["last_error"] == "rate_limited"
        assert metrics["consecutive_failures"] == 0
        assert "private" not in str(metrics)
    finally:
        worker.stop()
        store.close()


def test_qq_runtime_details_are_redacted_and_counter_shape_is_preserved(
    tmp_path, monkeypatch
):
    from app.server.qq_bot_plugin import QQBotPlugin
    from app.server.qq_bot_runtime import QQBotRuntimeConfig

    config = QQBotRuntimeConfig(
        tmp_path, "", "app", "private-secret", "", "redis://private-redis/0"
    )
    plugin = QQBotPlugin(SimpleNamespace(), config, True, None)
    plugin.runtime = SimpleNamespace(
        last_error="bot source directory not found: private-path", running=False
    )
    state = {
        "started_at": 1_800_000_000,
        "last_attempt_at": 1_800_000_000,
        "consecutive_failures": 1,
        "last_failure_at": 1_800_000_000,
        "last_error": "private-error",
    }
    monkeypatch.setattr(
        "bot.src.eve_risk.delivery_stats.read_delivery_stats",
        lambda *args, **kwargs: {
            "success": 3,
            "failed": 1,
            "timing": (state, {}),
        },
    )
    result = plugin.snapshot()
    assert result["delivery_stats"] == {"success": 3, "failed": 1}
    assert result["delivery_failed"] and result["runtime_error"] == "source_missing"
    assert result["delivery_metrics"]["last_error"] is None
    assert "private" not in str(result)
