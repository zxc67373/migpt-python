"""自定义消息钩子（移植 Node 版 config.js 的测试能力）。"""

from __future__ import annotations

import logging
from typing import Optional

from service import ServiceManager
from tts import TTSPlayer
from xiaomi import miot_action_ok, mina_set_volume

logger = logging.getLogger(__name__)

TEST_MUSIC_URL = "https://example.com/hello.mp3"


async def on_message(
    manager: ServiceManager, tts: TTSPlayer, text: str, msg_id: str
) -> Optional[dict]:
    if text == "测试播放文字":
        return {"text": "你好，很高兴认识你！"}

    if text == "测试播放音乐":
        return {"url": TEST_MUSIC_URL}

    if text == "测试其他能力":
        await tts.play(text="你好", msg_id=msg_id)
        await tts.play(url=TEST_MUSIC_URL, msg_id=msg_id)
        bundle = manager.bundle
        if bundle:
            await mina_set_volume(bundle, 50)
            await miot_action_ok(bundle, 2, 1, [50])
        return {"handled": True}

    return None
