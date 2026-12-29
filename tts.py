"""TTS：分句 + MIoT play-text 优先 + 回退链路。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, List, Optional

from config import SENTENCE_ENDINGS, Settings
from stages import StageStore
from xiaomi import miot_action_ok, mina_play_url, mina_tts

logger = logging.getLogger(__name__)


def split_sentences(text: str, max_len: int = 120, min_len: int = 8) -> List[str]:
    if not text or not text.strip():
        return []
    chunks: List[str] = []
    current = ""
    for ch in text:
        current += ch
        if ch in SENTENCE_ENDINGS and len(current) >= min_len:
            chunks.append(current.strip())
            current = ""
        elif len(current) >= max_len:
            chunks.append(current.strip())
            current = ""
    if current.strip():
        chunks.append(current.strip())
    return [c for c in chunks if c] or [text.strip()]


class TTSPlayer:
    def __init__(self, settings: Settings, stages: StageStore, bundle_getter):
        self.settings = settings
        self.stages = stages
        self.get_bundle = bundle_getter
        self.lock = asyncio.Lock()

    async def play(
        self,
        *,
        text: Optional[str] = None,
        url: Optional[str] = None,
        msg_id: str = "manual",
    ) -> bool:
        async with self.lock:
            detail: dict = {"text": text}
            result = False
            try:
                bundle = self.get_bundle()
                if not bundle:
                    detail["error"] = "小米服务未就绪"
                elif self.settings.dry_run:
                    detail["method"] = "dry_run"
                    result = True
                    logger.info("[DRY_RUN] TTS: %s", text or url)
                elif url:
                    result = await mina_play_url(bundle, url)
                    detail["method"] = "mina_url"
                elif text:
                    result, detail = await self._play_chunks(bundle, text, detail)
            except Exception as e:  # noqa: BLE001
                logger.warning("TTS 异常: %s", e)
                detail["error"] = str(e)
                result = False

            self.stages.add(msg_id, "tts", "ok" if result else "error", detail)
            return result

    async def _play_chunks(self, bundle: Any, text: str, detail: dict) -> tuple[bool, dict]:
        chunks = split_sentences(
            text,
            max_len=self.settings.tts_max_chunk,
            min_len=self.settings.tts_min_chunk,
        )
        if len(chunks) > 1:
            detail["chunks"] = len(chunks)

        sent_ok = 0
        errors: List[dict] = []
        chunk_method = ""
        for i, chunk in enumerate(chunks):
            ok = await miot_action_ok(bundle, 5, 3, [chunk])
            method = "miot_play_text"
            if not ok:
                errors.append({"chunk": chunk[:30], "stage": "miot_5_3"})
                ok = await miot_action_ok(bundle, 5, 4, [chunk, False])
                method = "miot_directive"
            if not ok:
                errors.append({"chunk": chunk[:30], "stage": "miot_5_4"})
                ok = await mina_tts(bundle, chunk, save=0)
                method = "mina_tts"
            if ok:
                sent_ok += 1
                chunk_method = method
            else:
                errors.append({"chunk": chunk[:30], "stage": "all_failed"})
            if i < len(chunks) - 1:
                await asyncio.sleep(len(chunk) * self.settings.tts_char_delay_ms / 1000)

        detail["method"] = "miot_chunked" if len(chunks) > 1 else chunk_method
        detail["sentOk"] = sent_ok
        detail["sentTotal"] = len(chunks)
        if errors:
            detail["errors"] = errors[:3]
        return sent_ok > 0, detail

    async def one_shot_miot(self, text: str, method: str = "play-text") -> bool:
        """手动调试：单发不分块。"""
        bundle = self.get_bundle()
        if not bundle:
            return False
        if self.settings.dry_run:
            logger.info("[DRY_RUN] MIoT one-shot: %s", text)
            return True
        if method == "directive":
            return await miot_action_ok(bundle, 5, 4, [text, False])
        return await miot_action_ok(bundle, 5, 3, [text])
