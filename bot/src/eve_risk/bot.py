from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import botpy
import httpx
import uvicorn
from botpy.message import GroupMessage
from redis.asyncio import Redis

from eve_risk.admission import AdmissionController, AdmissionResult
from eve_risk.alerts import (
    EveSentryAlertRelay,
    alert_subscription_action,
    startup_subscription_action,
)
from eve_risk.clients.qq import QQOpenAPIClient
from eve_risk.config import Settings, get_settings
from eve_risk.domain import AnalysisRequest
from eve_risk.health import app as health_app
from eve_risk.parser import (
    RosterParseError,
    is_analysis_command,
    is_help_command,
    parse_roster,
)
from eve_risk.query_history import recall_query, remember_query
from eve_risk.query_presets import (
    PRESET_HELP,
    PresetCommand,
    PresetError,
    QueryPreset,
    QueryPresetStore,
    parse_preset_command,
)
from eve_risk.queueing import AnalysisQueue
from eve_risk.sentry_status import (
    EmbeddedSentryStatusSource,
    EveSentryStatusClient,
    SentryStatusError,
    format_ocr_query,
    format_query_menu,
    parse_sentry_query,
)
from eve_risk.sentry_watch import (
    WATCH_TYPE_LABELS,
    SentryWatchMonitor,
    SentryWatchRepository,
    format_watch_help,
    format_watch_list,
    parse_watch_command,
    watch_short_id,
)
from eve_risk.server_status import EveServerStartupMonitor
from eve_risk.storage import create_session_factory

logger = logging.getLogger(__name__)

HELP_TEXT = (
    "EVE 敌对舰队分析（Tranquility）\n"
    "用法：@机器人 分析可分析当前预警中的已确认人员；也可在分析后输入角色名。\n"
    "多人会分别生成报告，角色名支持换行、逗号或分号分隔。\n"
    "一次最多 30 人，默认分析近 90 天公开战报。\n"
    "预警：@机器人 开启预警 / 关闭预警 / 预警状态。\n"
    "开服通知：服务器开服时按群发送普通消息，不再单独 @ 成员。\n"
    "查询菜单：@机器人 查询。\n"
    "快捷查询：@机器人 敌情 / 节点（无需先打开菜单，不触发 OCR）。\n"
    "本次名单：查星系 S-KSWL / 查人 Alice / 查军团 Blue Corp / 查联盟 Example Alliance。\n"
    "查名单：请求所有在线监控节点的本次 OCR 名单；原查询命令仍可用。\n"
    "再查：复用你在本群最近 10 分钟的文字查询条件，重新查询，不复用旧结果。\n"
    "快捷预设：预设 监控 Alice / 预设 监控 星系 S-KSWL；预设列表；删除预设 编号。\n"
    "上线监测：上线监测 人员/军团/联盟 名称 间隔（最低 30 秒）。"
)

ADMISSION_MESSAGES = {
    AdmissionResult.MEMBER_RATE: "请求过于频繁，同一成员 60 秒内只能提交一次。",
    AdmissionResult.GROUP_BUSY: "本群已有分析任务，请等待当前任务完成。",
    AdmissionResult.GLOBAL_BUSY: "机器人当前任务较多，请稍后重试。",
}


def query_keyboard_content(presets: list[QueryPreset] | None = None) -> dict[str, object]:
    def button(
        button_id: str,
        label: str,
        data: str,
        *,
        action_type: int,
    ) -> dict[str, object]:
        action: dict[str, object] = {
            "type": action_type,
            "permission": {
                "type": 2,
                "specify_role_ids": [],
                "specify_user_ids": [],
            },
            "click_limit": 0,
            "data": data,
        }
        if action_type == 2:
            action.update(
                {
                    "at_bot_show_channel_list": False,
                    "reply": True,
                    "enter": False,
                }
            )
        return {
            "id": button_id,
            "render_data": {
                "label": label,
                "visited_label": label,
                "style": 1,
            },
            "action": action,
        }

    definitions = (
        ("query_hostiles", "节点敌情", "查询节点敌情", 1),
        ("query_all_nodes", "所有节点名单", "查询所有节点", 1),
        ("query_monitoring_nodes", "在线监控节点", "查询预警节点", 1),
    )
    buttons = [
        button(button_id, label, data, action_type=action_type)
        for button_id, label, data, action_type in definitions
    ]
    buttons.extend(
        button(f"preset_{item.preset_id}", item.label, f"preset:{item.preset_id}", action_type=1)
        for item in (presets or [])
    )
    return {
        "rows": [
            {"buttons": buttons[index:index + 2]}
            for index in range(0, len(buttons), 2)
        ]
    }


class RiskBotClient(botpy.Client):
    def __init__(
        self,
        *args: object,
        sentry_status_source: EmbeddedSentryStatusSource | None = None,
        settings: Settings | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)
        settings = settings if settings is not None else get_settings()
        self.settings = settings
        self._group_bot_members: dict[str, tuple[str, float]] = {}
        self._group_bot_member_lock = asyncio.Lock()
        self.redis = Redis.from_url(settings.redis_url)
        self.http_client = httpx.AsyncClient(headers={"Accept": "application/json"})
        self.qq = QQOpenAPIClient(
            self.http_client,
            self.redis,
            settings.qq_app_id,
            settings.qq_app_secret,
            settings.qq_token_url,
            settings.qq_api_base_url,
        )
        self.admission = AdmissionController(
            self.redis,
            context_ttl=settings.qq_context_ttl_seconds,
            member_ttl=settings.member_rate_limit_seconds,
            group_ttl=settings.group_job_ttl_seconds,
            max_jobs=settings.global_max_jobs,
        )
        self.queue = AnalysisQueue(settings.redis_url)
        self.sentry_status = EveSentryStatusClient(
            self.http_client,
            settings.eve_sentry_events_url,
            settings.eve_sentry_api_key,
            embedded_source=sentry_status_source,
        )
        self.watch_engine, watch_sessions = create_session_factory(settings.database_url)
        self.watch_repository = SentryWatchRepository(watch_sessions)
        self.watch_monitor = SentryWatchMonitor(
            self.watch_repository,
            self.sentry_status,
            self.qq,
            self.redis,
            poll_seconds=settings.eve_sentry_watch_poll_seconds,
            query_timeout_seconds=settings.eve_sentry_query_soft_timeout_seconds,
            snapshot_reuse_seconds=(
                settings.eve_sentry_watch_snapshot_reuse_seconds
            ),
        )
        self.watch_task: asyncio.Task[None] | None = None
        self.query_tasks: set[asyncio.Task[None]] = set()
        self.alert_relay = EveSentryAlertRelay(
            self.http_client,
            self.redis,
            self.qq,
            settings.eve_sentry_events_url,
            api_key=settings.eve_sentry_api_key,
            min_level=settings.eve_sentry_alert_min_level,
            public_url=settings.eve_sentry_public_url,
            personnel_push_interval_seconds=(
                settings.eve_sentry_personnel_push_interval_seconds
            ),
        )
        self.alert_task: asyncio.Task[None] | None = None
        status_url = settings.eve_server_status_url if settings.eve_server_status_enabled else ""
        self.server_status_monitor = EveServerStartupMonitor(
            self.http_client,
            self.redis,
            self.qq,
            status_url,
            poll_interval_seconds=settings.eve_server_status_poll_seconds,
            online_poll_interval_seconds=settings.eve_server_status_online_poll_seconds,
            offline_threshold=settings.eve_server_offline_threshold,
        )
        self.server_status_task: asyncio.Task[None] | None = None

    async def close(self) -> None:
        if self.is_closed():
            return
        tasks = {*self.query_tasks, self.alert_task, self.watch_task, self.server_status_task}
        tasks.discard(None)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await super().close()
        finally:
            await asyncio.gather(
                self.http_client.aclose(), self.redis.aclose(), self.queue.close(),
                self.watch_engine.dispose(), return_exceptions=True,
            )

    async def _bot_login(self, token: object) -> None:
        await super()._bot_login(token)
        state = self._connection.state

        def parse_full_group_message(payload: dict[str, object]) -> None:
            data = payload.get("d")
            if isinstance(data, dict):
                state._dispatch("group_full_message_create", data)

        # botpy 1.2 does not register the full-group message event. Keep the
        # raw payload because the SDK drops group-scoped mention identities.
        state.parsers["group_message_create"] = parse_full_group_message

    async def _group_bot_member_openid(self, group_openid: str) -> str:
        async with self._group_bot_member_lock:
            cached = self._group_bot_members.get(group_openid)
            if cached and cached[1] > time.monotonic():
                return cached[0]
            token = await self.qq._access_token()
            response = await self.http_client.get(
                f"{self.qq.api_base_url}/v2/groups/{group_openid}/bot_state",
                headers=self.qq._headers(token),
                timeout=5.0,
            )
            response.raise_for_status()
            payload = response.json()
            member = payload.get("member_openid") if isinstance(payload, dict) else None
            if not isinstance(member, str) or not member.strip():
                raise ValueError("QQ group bot state has no member identity")
            member = member.strip()
            self._group_bot_members[group_openid] = (member, time.monotonic() + 300)
            return member

    async def on_group_full_message_create(self, data: dict[str, object]) -> None:
        group_openid = str(data.get("group_openid") or "").strip()
        content = str(data.get("content") or "")
        mention = re.match(r"^\s*<@!?([^>\s]+)>", content)
        if not group_openid or mention is None or mention.group(1).lower() == "all":
            return
        try:
            bot_member = await self._group_bot_member_openid(group_openid)
        except Exception:
            logger.warning("QQ full group message bot identity lookup failed")
            return
        if mention.group(1) != bot_member:
            return
        await self.on_group_at_message_create(GroupMessage(self.api, None, data))

    async def on_ready(self) -> None:
        if not self.alert_relay.enabled:
            logger.info("EVE Sentry proactive alerts are disabled")
        elif getattr(self, "embedded_event_bridge", None) is not None:
            self.alert_task = asyncio.create_task(
                self.embedded_event_bridge.run(
                    self.embedded_event_bridge_source,
                    self.alert_relay,
                ),
                name="eve-sentry-embedded-alert-relay",
            )
            logger.info("EVE Sentry embedded proactive alert relay started")
        elif self.alert_task is None or self.alert_task.done():
            self.alert_task = asyncio.create_task(
                self.alert_relay.run_forever(),
                name="eve-sentry-alert-relay",
            )
            logger.info("EVE Sentry proactive alert relay started")
        if self.server_status_monitor.enabled and (
            self.server_status_task is None or self.server_status_task.done()
        ):
            self.server_status_task = asyncio.create_task(
                self.server_status_monitor.run_forever(),
                name="eve-server-startup-monitor",
            )
            logger.info("EVE server startup monitor started")
        if self.sentry_status.enabled and (
            self.watch_task is None or self.watch_task.done()
        ):
            self.watch_task = asyncio.create_task(
                self.watch_monitor.run_forever(),
                name="eve-sentry-online-watch",
            )
            logger.info("EVE Sentry online watch monitor started")

    async def on_group_at_message_create(self, message: object) -> None:
        msg_id = str(getattr(message, "id", ""))
        group_openid = str(getattr(message, "group_openid", ""))
        content = str(getattr(message, "content", ""))
        author = getattr(message, "author", None)
        member_openid = str(
            getattr(author, "member_openid", "")
            or (author.get("member_openid", "") if isinstance(author, dict) else "")
        )
        if not all((msg_id, group_openid, member_openid)):
            logger.warning("Ignored malformed QQ group event")
            return
        first_delivery = await self.redis.set(
            f"qq:event:{msg_id}", "1", ex=self.settings.qq_context_ttl_seconds, nx=True
        )
        if not first_delivery:
            return

        subscription_action = alert_subscription_action(content)
        if subscription_action:
            if not self.alert_relay.enabled:
                await self.qq.send_text(
                    group_openid,
                    msg_id,
                    "主动预警尚未配置，请联系机器人管理员。",
                    msg_seq=1,
                )
                return
            if subscription_action == "enable":
                await self.alert_relay.subscribe(group_openid)
                reply = "已开启 EVE Sentry 主动预警，新敌对告警会推送到本群。"
            elif subscription_action == "disable":
                await self.alert_relay.unsubscribe(group_openid)
                reply = "已关闭本群的 EVE Sentry 主动预警。"
            else:
                subscribed = await self.alert_relay.is_subscribed(group_openid)
                reply = f"本群主动预警：{'已开启' if subscribed else '未开启'}。"
            await self.qq.send_text(group_openid, msg_id, reply, msg_seq=1)
            return

        startup_action = startup_subscription_action(content)
        if startup_action:
            reply = "开服通知目前按群发送普通消息，不再支持单独 @ 成员；无需订阅。"
            await self.qq.send_text(group_openid, msg_id, reply, msg_seq=1)
            return

        if is_help_command(content):
            await self.qq.send_text(group_openid, msg_id, HELP_TEXT, msg_seq=1)
            return
        preset_command = parse_preset_command(content)
        if preset_command is not None:
            await self._handle_preset_command(
                preset_command, group_openid=group_openid,
                member_openid=member_openid, msg_id=msg_id,
            )
            return
        watch_command = parse_watch_command(
            content,
            default_interval=self.settings.eve_sentry_watch_default_interval_seconds,
            minimum_interval=max(
                30,
                self.settings.eve_sentry_watch_min_interval_seconds,
            ),
        )
        if watch_command is not None:
            await self._handle_watch_command(
                watch_command,
                group_openid=group_openid,
                member_openid=member_openid,
                msg_id=msg_id,
            )
            return
        sentry_query = parse_sentry_query(content)
        if sentry_query is not None:
            if sentry_query.get("mode") == "repeat":
                sentry_query = await recall_query(self.redis, group_openid, member_openid)
                if sentry_query is None:
                    await self.qq.send_text(
                        group_openid, msg_id,
                        "你在本群没有最近 10 分钟的查询记录。直接发送：查星系 S-KSWL 或 查人 Alice。",
                        msg_seq=1,
                    )
                    return
            if sentry_query.get("mode") == "menu":
                await self._send_query_markdown(
                    group_openid,
                    format_query_menu(),
                    msg_id=msg_id,
                    include_keyboard=True,
                )
                return
            if sentry_query.get("mode") in {"system_roster", "filtered", "all_nodes"}:
                started = await self._start_sentry_ocr_query(
                    sentry_query,
                    group_openid=group_openid,
                    msg_id=msg_id,
                )
                if started:
                    await remember_query(self.redis, group_openid, member_openid, sentry_query)
                return
            try:
                reply = await self.sentry_status.query(sentry_query)
            except SentryStatusError as exc:
                await self.qq.send_text(
                    group_openid, msg_id, str(exc), msg_seq=1
                )
                return
            await remember_query(self.redis, group_openid, member_openid, sentry_query)
            try:
                await self.qq.send_proactive_markdown(group_openid, reply)
            except Exception:
                logger.warning(
                    "QQ sentry query markdown delivery failed; falling back to text"
                )
                await self.qq.send_text(group_openid, msg_id, reply, msg_seq=1)
            return
        if is_analysis_command(content):
            names = await self.alert_relay.current_analysis_names(
                self.settings.max_characters
            )
            if not names:
                await self.qq.send_text(
                    group_openid,
                    msg_id,
                    "当前没有已确认的敌对人员可供分析。",
                    msg_seq=1,
                )
                return
        else:
            try:
                names = parse_roster(content, self.settings.max_characters)
            except RosterParseError as exc:
                await self.qq.send_text(group_openid, msg_id, str(exc), msg_seq=1)
                return

        batch_id = f"message:{msg_id}" if len(names) > 1 else None
        admitted = 0
        first_failure: AdmissionResult | None = None
        enqueue_failed = False
        for index, name in enumerate(names):
            now = datetime.now(UTC)
            request_id = str(uuid.uuid4())
            request = AnalysisRequest(
                request_id=request_id,
                msg_id=msg_id,
                group_openid=group_openid,
                member_openid=member_openid,
                character_names=[name],
                received_at=now,
                fetch_deadline_at=now
                + timedelta(seconds=self.settings.analysis_fetch_deadline_seconds),
                reply_deadline_at=now
                + timedelta(seconds=self.settings.analysis_reply_deadline_seconds),
                reply_seq=index + 1,
                admission_batch_id=batch_id,
            )
            if batch_id is None:
                result = await self.admission.admit(
                    job_id=request_id,
                    msg_id=msg_id,
                    member_openid=member_openid,
                    group_openid=group_openid,
                    now_epoch=int(now.timestamp()),
                    deadline_epoch=int(request.reply_deadline_at.timestamp()),
                )
            else:
                result = await self.admission.admit_batch(
                    job_id=request_id,
                    msg_id=f"{msg_id}:{index}",
                    member_openid=member_openid,
                    group_openid=group_openid,
                    batch_id=batch_id,
                    now_epoch=int(now.timestamp()),
                    deadline_epoch=int(request.reply_deadline_at.timestamp()),
                )
            if result == AdmissionResult.DUPLICATE:
                continue
            if result != AdmissionResult.OK:
                first_failure = first_failure or result
                break

            try:
                await self.queue.enqueue(request)
            except Exception:
                enqueue_failed = True
                if request.admission_batch_id:
                    await self.admission.release(
                        request_id, group_openid, request.admission_batch_id
                    )
                else:
                    await self.admission.release(request_id, group_openid)
                logger.exception("request_id=%s enqueue_failed", request_id)
                break
            admitted += 1
            logger.info(
                "request_id=%s admitted character=%s batch=%s",
                request_id,
                name,
                batch_id or "none",
            )

        if admitted:
            if first_failure is not None or enqueue_failed:
                logger.warning(
                    "analysis batch partially admitted group=%s admitted=%d total=%d",
                    group_openid,
                    admitted,
                    len(names),
                )
            return
        if first_failure is not None:
            await self.qq.send_text(
                group_openid,
                msg_id,
                ADMISSION_MESSAGES[first_failure],
                msg_seq=1,
            )
            return
        if enqueue_failed:
            await self.qq.send_text(
                group_openid,
                msg_id,
                "任务创建失败，请稍后重试。",
                msg_seq=1,
            )

    async def _handle_preset_command(
        self, command: PresetCommand, *, group_openid: str, member_openid: str, msg_id: str,
    ) -> None:
        store = QueryPresetStore(self.redis, group_openid)
        try:
            if command.action == "error":
                raise PresetError(command.error)
            if command.action == "add":
                preset, created = await store.add(member_openid, command.kind, command.target)
                reply = (
                    f"{'已添加' if created else '已存在'}快捷预设：{preset.kind} {preset.target}\n"
                    f"编号：{preset.preset_id}。点击下方按钮查询一次，不开启周期监测。"
                )
            elif command.action == "delete":
                await store.delete(member_openid, command.preset_id)
                reply = "已删除预设，旧消息中的对应按钮已失效。"
            else:
                presets = await store.list()
                lines = [f"{item.preset_id}｜{item.kind} {item.target}" for item in presets]
                reply = "本群快捷预设：\n" + ("\n".join(lines) or "暂无预设") + "\n\n" + PRESET_HELP
        except PresetError as exc:
            await self.qq.send_text(group_openid, msg_id, str(exc), msg_seq=1)
            return
        except Exception:
            logger.warning("Could not update query presets")
            await self.qq.send_text(group_openid, msg_id, "预设存储暂不可用，请稍后重试。", msg_seq=1)
            return
        await self._send_query_markdown(
            group_openid, reply + "\n\n" + format_query_menu(),
            msg_id=msg_id, include_keyboard=True,
        )

    async def _send_query_markdown(
        self,
        group_openid: str,
        content: str,
        *,
        msg_id: str = "",
        include_keyboard: bool = False,
    ) -> None:
        # The query menu must not resurrect parameter-entry buttons from an
        # older platform template. Keep callbacks versioned in code.
        keyboard_id = ""
        keyboard_content = None
        if include_keyboard:
            try:
                presets = await QueryPresetStore(self.redis, group_openid).list()
            except Exception:
                logger.warning("Could not load query menu presets")
                presets = []
                content += "\n预设暂不可用，以下仅显示基础查询按钮。"
            keyboard_content = query_keyboard_content(presets)
        try:
            if msg_id:
                await self.qq.send_markdown(
                    group_openid,
                    msg_id,
                    content,
                    1,
                    keyboard_id=keyboard_id,
                    keyboard_content=keyboard_content,
                )
            else:
                await self.qq.send_proactive_markdown(
                    group_openid,
                    content,
                    keyboard_id=keyboard_id,
                    keyboard_content=keyboard_content,
                )
        except Exception:
            logger.warning("QQ query markdown delivery failed; falling back to text")
            if msg_id:
                await self.qq.send_text(group_openid, msg_id, content, msg_seq=1)
            else:
                await self.qq.send_proactive_text(group_openid, content)

    async def on_interaction_create(self, interaction: object) -> None:
        interaction_id = str(getattr(interaction, "id", "") or "").strip()
        if not interaction_id:
            logger.warning("Ignored QQ interaction without an ID")
            return
        try:
            await self.api.on_interaction_result(interaction_id, 0)
        except Exception:
            logger.exception("QQ interaction acknowledgement failed")
            return

        first_delivery = await self.redis.set(
            f"qq:interaction:{interaction_id}",
            "1",
            ex=self.settings.qq_context_ttl_seconds,
            nx=True,
        )
        if not first_delivery:
            return
        data = getattr(interaction, "data", None)
        resolved = getattr(data, "resolved", None)
        command_text = str(
            getattr(resolved, "button_data", "") or ""
        ).strip()
        group_openid = str(
            getattr(interaction, "group_openid", "") or ""
        ).strip()
        if not group_openid:
            logger.warning("Ignored QQ query interaction without a group")
            return
        if command_text.startswith("preset:"):
            try:
                preset = await QueryPresetStore(self.redis, group_openid).get(command_text[7:])
            except Exception:
                logger.warning("Could not resolve query preset callback")
                await self.qq.send_proactive_text(group_openid, "预设暂不可用，请稍后重试。")
                return
            if preset is None:
                await self.qq.send_proactive_text(group_openid, "预设已失效，请重新发送查询打开菜单。")
                return
            query = preset.query
        else:
            query = parse_sentry_query(command_text)
            if query is None or query.get("mode") not in {
                "node_hostiles", "monitoring_nodes", "all_nodes",
            }:
                return
        if query.get("mode") in {"all_nodes", "filtered", "system_roster"}:
            await self._start_sentry_ocr_query(
                query,
                group_openid=group_openid,
                msg_id="",
            )
            return
        try:
            reply = await self.sentry_status.query(query)
        except SentryStatusError as exc:
            await self.qq.send_proactive_text(group_openid, str(exc))
            return
        await self._send_query_markdown(group_openid, reply)

    async def _start_sentry_ocr_query(
        self,
        query: dict[str, str],
        *,
        group_openid: str,
        msg_id: str,
    ) -> bool:
        async def send_ack(content: str) -> None:
            if msg_id:
                await self.qq.send_text(
                    group_openid,
                    msg_id,
                    content,
                    msg_seq=1,
                )
            else:
                await self.qq.send_proactive_text(group_openid, content)

        group_hash = hashlib.sha256(group_openid.encode("utf-8")).hexdigest()[:16]
        lock_key = f"qq:ocr-query:group:{group_hash}"
        token = uuid.uuid4().hex
        locked = await self.redis.set(
            lock_key,
            token,
            ex=self.settings.eve_sentry_query_lock_seconds,
            nx=True,
        )
        if not locked:
            await send_ack("本群已有 OCR 查询正在进行，请等待当前结果。")
            return False
        try:
            created = await self.sentry_status.create_ocr_query(query)
        except SentryStatusError as exc:
            await self.redis.delete(lock_key)
            await send_ack(str(exc))
            return False
        requested = created.get("requested_clients")
        requested_count = len(requested) if isinstance(requested, list) else 0
        await send_ack(f"OCR 查询任务已下发｜目标节点 {requested_count}")
        task = asyncio.create_task(
            self._finish_sentry_ocr_query(
                query,
                created,
                group_openid=group_openid,
                lock_key=lock_key,
                lock_token=token,
            ),
            name=f"eve-sentry-ocr-query-{created.get('query_id', 'unknown')}",
        )
        self.query_tasks.add(task)
        task.add_done_callback(self.query_tasks.discard)
        return True

    async def _finish_sentry_ocr_query(
        self,
        query: dict[str, str],
        created: dict[str, object],
        *,
        group_openid: str,
        lock_key: str,
        lock_token: str,
    ) -> None:
        query_id = str(created.get("query_id") or "").strip()
        try:
            payload = await self.sentry_status.wait_ocr_query_payload(
                created,
                timeout_seconds=self.settings.eve_sentry_query_soft_timeout_seconds,
            )
            if query.get("mode") != "system_roster":
                payload = await self.sentry_status.wait_ocr_query_enrichment(created, payload)
            delivered_key = f"qq:ocr-query:delivered:{query_id}"
            first_delivery = await self.redis.set(
                delivered_key,
                "1",
                ex=self.settings.qq_context_ttl_seconds,
                nx=True,
            )
            if first_delivery:
                await self._send_query_markdown(
                    group_openid,
                    format_ocr_query(payload, query),
                )
        except SentryStatusError as exc:
            await self.qq.send_proactive_text(group_openid, str(exc))
        except Exception:
            logger.exception("QQ OCR query completion failed query_id=%s", query_id)
            await self.qq.send_proactive_text(
                group_openid,
                "OCR 查询结果发送失败，请稍后重试。",
            )
        finally:
            current = await self.redis.get(lock_key)
            if current in {lock_token, lock_token.encode()}:
                await self.redis.delete(lock_key)

    async def _handle_watch_command(
        self,
        command: object,
        *,
        group_openid: str,
        member_openid: str,
        msg_id: str,
    ) -> None:
        action = str(getattr(command, "action", ""))
        if action in {"help", "delete_help"}:
            await self._send_query_markdown(
                group_openid,
                format_watch_help(self.settings.eve_sentry_watch_min_interval_seconds),
                msg_id=msg_id,
            )
            return
        if action == "interval_too_short":
            await self.qq.send_text(
                group_openid,
                msg_id,
                f"监测间隔不能小于 {self.settings.eve_sentry_watch_min_interval_seconds} 秒。",
                msg_seq=1,
            )
            return
        if action == "list":
            records = await self.watch_repository.list_group(group_openid)
            await self._send_query_markdown(
                group_openid,
                format_watch_list(records),
                msg_id=msg_id,
            )
            return
        if action == "delete_all":
            deleted = await self.watch_repository.delete_all(group_openid)
            await self.qq.send_text(
                group_openid,
                msg_id,
                f"已取消本群全部上线监测｜{deleted} 条",
                msg_seq=1,
            )
            return
        if action == "delete":
            deleted = await self.watch_repository.delete_one(
                group_openid,
                watch_id=str(getattr(command, "watch_id", "")),
                target_type=str(getattr(command, "target_type", "")),
                target_value=str(getattr(command, "target_value", "")),
            )
            if deleted is None:
                reply = "没有找到对应的上线监测任务。"
            else:
                reply = (
                    f"已取消上线监测｜{watch_short_id(deleted.watch_id)}｜"
                    f"{WATCH_TYPE_LABELS.get(deleted.target_type, deleted.target_type)} "
                    f"{deleted.target_value}"
                )
            await self.qq.send_text(group_openid, msg_id, reply, msg_seq=1)
            return
        record = await self.watch_repository.add(
            group_openid,
            member_openid,
            str(getattr(command, "target_type", "")),
            str(getattr(command, "target_value", "")),
            int(getattr(command, "interval_seconds", 0)),
            datetime.now(UTC),
        )
        await self.qq.send_text(
            group_openid,
            msg_id,
            f"已添加上线监测｜{watch_short_id(record.watch_id)}｜"
            f"{WATCH_TYPE_LABELS.get(record.target_type, record.target_type)} "
            f"{record.target_value}｜每 {record.interval_seconds} 秒",
            msg_seq=1,
        )


def _start_health_server() -> None:
    settings = get_settings()
    uvicorn.run(
        health_app,
        host=settings.health_host,
        port=settings.health_port,
        log_level=settings.log_level.lower(),
    )


def main() -> None:
    settings = get_settings()
    settings.require_qq()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("botpy").setLevel(logging.WARNING)
    threading.Thread(target=_start_health_server, daemon=True).start()
    intents = botpy.Intents(public_messages=True, interaction=True)
    client = RiskBotClient(intents=intents, bot_log=False)
    client.run(appid=settings.qq_app_id, secret=settings.qq_app_secret)


if __name__ == "__main__":
    main()
