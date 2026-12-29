"""FastAPI 应用：后台任务（轮询/健康检查/自动记录/AI-TTS 串行 worker）。"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI

import xiaomi
from ai import AIChat, with_prefix
from api import router
from config import Settings, get_settings
from dialogs import DialogueStore, is_ai_eligible, poll_once
from hooks import on_message
from service import ServiceManager
from stages import StageStore
from tts import TTSPlayer

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent


@dataclass
class AppCtx:
    settings: Settings
    manager: ServiceManager
    stages: StageStore
    dialogs: DialogueStore
    ai: AIChat
    tts: TTSPlayer
    client: httpx.AsyncClient
    queue: "asyncio.Queue[dict]" = field(default_factory=lambda: asyncio.Queue(maxsize=100))
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    tasks: list[asyncio.Task] = field(default_factory=list)


async def _process_record(ctx: AppCtx, record: dict) -> None:
    text = (record.get("query") or "").strip()
    if not text:
        return
    msg_id = str(int(record["time"]))
    ctx.stages.add(msg_id, "received", "ok", {"text": text})

    reply = await on_message(ctx.manager, ctx.tts, text, msg_id)
    if reply:
        ctx.stages.add(
            msg_id,
            "hook",
            "ok",
            {
                "handled": bool(reply.get("handled")),
                "hasText": bool(reply.get("text")),
                "hasUrl": bool(reply.get("url")),
            },
        )
        if reply.get("handled"):
            ctx.stages.add(msg_id, "ai", "skipped", {"reason": "handled_by_hook"})
            return
        if reply.get("text"):
            await ctx.tts.play(text=reply["text"], msg_id=msg_id)
            return
        if reply.get("url"):
            await ctx.tts.play(url=reply["url"], msg_id=msg_id)
            return

    if not any(text.startswith(k) for k in ctx.settings.keywords):
        return

    ctx.stages.add(msg_id, "ai", "calling", {})
    try:
        answer = await ctx.ai.chat(ctx.client, text)
    except Exception as e:  # noqa: BLE001
        logger.warning("AI 调用失败: %s", e)
        ctx.stages.add(msg_id, "ai", "error", {"error": str(e)})
        return

    if not (answer or "").strip():
        ctx.stages.add(msg_id, "ai", "error", {"reason": "empty_response"})
        return

    final = with_prefix(answer, ctx.settings.ai_prefix)
    ctx.stages.add(msg_id, "ai", "ok", {"text": final[:200]})
    await ctx.tts.play(text=final, msg_id=msg_id)


async def _poll_loop(ctx: AppCtx) -> None:
    initial_done = False
    while not ctx.stop.is_set():
        bundle = ctx.manager.bundle
        if bundle:
            try:
                fresh, ok = await poll_once(
                    lambda **kw: xiaomi.get_conversations(ctx.manager.session, bundle, **kw),
                    ctx.dialogs,
                    initial=not initial_done,
                )
            except Exception as e:  # noqa: BLE001
                logger.warning("轮询异常: %s", e)
                fresh, ok = [], False

            if not initial_done:
                if ok:
                    initial_done = True
                    logger.info("对话基线已建立（%s 条历史）", len(fresh))
            elif fresh:
                for record in fresh:
                    if not is_ai_eligible(record):
                        continue
                    try:
                        ctx.queue.put_nowait(record)
                    except asyncio.QueueFull:
                        logger.warning("消息队列已满，丢弃最旧消息")
                        try:
                            ctx.queue.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                        ctx.queue.put_nowait(record)

        try:
            await asyncio.wait_for(ctx.stop.wait(), timeout=ctx.settings.poll_interval_seconds)
        except asyncio.TimeoutError:
            pass


async def _worker_loop(ctx: AppCtx) -> None:
    while not ctx.stop.is_set():
        try:
            record = await asyncio.wait_for(ctx.queue.get(), timeout=1.0)
        except asyncio.TimeoutError:
            continue
        try:
            await _process_record(ctx, record)
        except Exception:  # noqa: BLE001
            logger.exception("处理消息失败")
        finally:
            ctx.queue.task_done()


async def _health_loop(ctx: AppCtx) -> None:
    try:
        await asyncio.wait_for(ctx.stop.wait(), timeout=8)
        return
    except asyncio.TimeoutError:
        pass
    while not ctx.stop.is_set():
        try:
            await ctx.manager.check_health()
        except Exception:  # noqa: BLE001
            logger.exception("健康检查失败")
        try:
            await asyncio.wait_for(ctx.stop.wait(), timeout=ctx.settings.session_check_seconds)
        except asyncio.TimeoutError:
            pass


def _build_ctx(settings: Settings) -> AppCtx:
    settings.data_path.mkdir(parents=True, exist_ok=True)
    settings.log_path.mkdir(parents=True, exist_ok=True)

    manager = ServiceManager(settings)
    stages = StageStore(settings.data_path / ".history.jsonl")
    dialogs = DialogueStore(settings.data_path / ".dialogues.jsonl")
    ai = AIChat(settings)
    tts = TTSPlayer(settings, stages, lambda: manager.bundle)
    client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0))
    return AppCtx(
        settings=settings,
        manager=manager,
        stages=stages,
        dialogs=dialogs,
        ai=ai,
        tts=tts,
        client=client,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    ctx = _build_ctx(settings)
    app.state.ctx = ctx

    await ctx.manager.open()
    ctx.tasks = [
        asyncio.create_task(ctx.manager.supervisor(ctx.stop), name="login-supervisor"),
        asyncio.create_task(_poll_loop(ctx), name="dialogue-poll"),
        asyncio.create_task(_worker_loop(ctx), name="ai-tts-worker"),
        asyncio.create_task(_health_loop(ctx), name="session-health"),
    ]
    logger.info("服务启动：http://%s:%s", settings.host, settings.port)

    yield

    ctx.stop.set()
    for task in ctx.tasks:
        task.cancel()
    await asyncio.gather(*ctx.tasks, return_exceptions=True)
    await ctx.client.aclose()
    await ctx.manager.close()
    logger.info("服务已停止")


def create_app() -> FastAPI:
    app = FastAPI(title="MiGPT Python", lifespan=lifespan)
    app.include_router(router)
    return app


app = create_app()
