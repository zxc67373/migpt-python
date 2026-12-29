#!/usr/bin/env python3
"""冒烟测试：登录 / 拉对话 / 音量 / AI / TTS（需 --yes 才发声）。"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import aiohttp

import xiaomi
from ai import AIChat, with_prefix
from config import get_settings


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["login", "conversations", "volume", "ai", "tts"])
    parser.add_argument("text", nargs="?", default="你好，这是测试。")
    parser.add_argument("--yes", action="store_true", help="TTS 必须显式确认才会发声")
    args = parser.parse_args()

    settings = get_settings()
    timeout = aiohttp.ClientTimeout(total=30, connect=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        bundle = await xiaomi.login(
            session,
            user_id=settings.user_id,
            password=settings.password,
            pass_token=settings.pass_token,
            speaker_did=settings.speaker_did,
            token_store=str(settings.data_path / ".mi.token"),
        )
        print(
            f"登录成功：{bundle.device_name} hardware={bundle.hardware} "
            f"miot={bundle.miot_did} mina={bundle.mina_device_id}"
        )

        if args.command == "conversations":
            records = await xiaomi.get_conversations(session, bundle, limit=5)
            print(f"拉取到 {len(records)} 条")
            for r in records:
                print(" ", r.get("time"), (r.get("query") or "")[:60])

        elif args.command == "volume":
            print("当前音量:", await xiaomi.get_volume(bundle))

        elif args.command == "ai":
            async with aiohttp.ClientSession(timeout=timeout) as _:
                import httpx

                async with httpx.AsyncClient() as client:
                    answer = await AIChat(settings).chat(client, args.text)
            print("AI 回复（不发声）:", with_prefix(answer, settings.ai_prefix))

        elif args.command == "tts":
            if not args.yes:
                print("未加 --yes，跳过发声。")
                return 0
            ok = await xiaomi.miot_action_ok(bundle, 5, 3, [args.text])
            print("MIoT play-text:", "成功" if ok else "失败")

    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
