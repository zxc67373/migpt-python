"""HTTP 接口：面板数据、手动 TTS、待确认记录、passToken 热更新。"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

import xiaomi

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent
TZ = ZoneInfo("Asia/Shanghai")

router = APIRouter()


def _ctx(request: Request):
    return request.app.state.ctx


def _require_admin(request: Request) -> None:
    ctx = _ctx(request)
    expected = ctx.settings.admin_token
    if expected and request.headers.get("X-Admin-Token", "") != expected:
        raise HTTPException(status_code=401, detail="管理员令牌无效")


class SayBody(BaseModel):
    text: str


class SayMiotBody(BaseModel):
    text: str
    method: str = "play-text"


class TokenBody(BaseModel):
    passToken: str


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, TZ).isoformat(timespec="milliseconds")


@router.get("/api/healthz")
async def healthz():
    return {"ok": True}


@router.get("/api/history")
async def history(request: Request):
    ctx = _ctx(request)
    log_map = ctx.stages.log_map()

    history_items = []
    for d in ctx.dialogs.dialogues[-500:]:
        msg_id = str(int(d["time"]))
        entries = log_map.get(msg_id, [])
        ai_entries = [e for e in entries if e["stage"] == "ai" and e["status"] != "skipped"]
        ai_ok = next((e for e in ai_entries if e["status"] == "ok"), None)
        history_items.append(
            {
                "id": msg_id,
                "text": d.get("query") or "",
                "sender": "user",
                "time": _iso(int(d["time"])),
                "aiHandled": bool(ai_entries),
                "aiText": (ai_ok or {}).get("detail", {}).get("text") if ai_ok else None,
            }
        )

    return {
        "history": history_items,
        "stages": ctx.stages.snapshot(500),
        "logMap": log_map,
        "total": len(ctx.dialogs.dialogues),
        "session": ctx.manager.health,
    }


@router.post("/api/say")
async def say(request: Request, body: SayBody):
    _require_admin(request)
    ctx = _ctx(request)
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="缺少 text 参数")
    ok = await ctx.tts.play(text=body.text, msg_id="manual")
    return {"success": ok, "method": "miot", "text": body.text}


@router.post("/api/say-miot")
async def say_miot(request: Request, body: SayMiotBody):
    _require_admin(request)
    ctx = _ctx(request)
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="缺少 text 参数")
    ok = await ctx.tts.one_shot_miot(body.text, body.method)
    return {"success": ok, "method": body.method, "text": body.text}


@router.post("/api/token")
async def update_token(request: Request, body: TokenBody):
    _require_admin(request)
    ctx = _ctx(request)
    token = body.passToken.strip()
    if not token.startswith("V1:"):
        return JSONResponse({"ok": False, "error": "passToken 格式不正确（应以 V1: 开头）"})
    ok, err = await ctx.manager.hot_update_token(token)
    return JSONResponse({"ok": ok, "error": err or None})


@router.get("/api/debug")
async def debug(request: Request):
    ctx = _ctx(request)
    bundle = ctx.manager.bundle
    result = {
        "miNA": bool(bundle),
        "miOT": bool(bundle),
        "session": ctx.manager.health,
        "dryRun": ctx.settings.dry_run,
    }
    if bundle:
        result["device"] = {
            "name": bundle.device_name,
            "hardware": bundle.hardware,
            "miotDid": bundle.miot_did,
            "minaDeviceId": bundle.mina_device_id,
        }
        try:
            result["volume"] = await xiaomi.get_volume(bundle)
        except Exception as e:  # noqa: BLE001
            result["volumeError"] = str(e)
    return result


@router.get("/")
async def panel():
    return FileResponse(
        BASE_DIR / "panel.html",
        media_type="text/html",
        headers={"Cache-Control": "no-store"},
    )
