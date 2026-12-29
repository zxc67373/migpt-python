"""大模型对话。"""

from __future__ import annotations

import logging
from typing import List

import httpx

from config import Settings

logger = logging.getLogger(__name__)


class AIChat:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.history: List[dict] = []

    @property
    def _endpoint(self) -> str:
        return self.settings.openai_base_url.rstrip("/") + "/chat/completions"

    @property
    def _headers(self) -> dict:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.settings.openai_api_key}",
        }

    async def chat(self, client: httpx.AsyncClient, text: str) -> str:
        max_len = max(1, self.settings.history_max_length)
        messages = [{"role": "system", "content": self.settings.effective_system_prompt}]
        messages.extend(self.history[-(max_len - 1):] if max_len > 1 else [])
        messages.append({"role": "user", "content": text})

        resp = await client.post(
            self._endpoint,
            headers=self._headers,
            json={"model": self.settings.openai_model, "messages": messages, "stream": False},
            timeout=httpx.Timeout(60.0, connect=10.0),
        )
        resp.raise_for_status()
        data = resp.json()
        answer = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""

        self.history.extend(
            [
                {"role": "user", "content": text},
                {"role": "assistant", "content": answer},
            ]
        )
        if len(self.history) > max_len:
            del self.history[:-max_len]
        return answer



def with_prefix(text: str, prefix: str = "") -> str:
    return (prefix or "") + (text or "")


__all__ = ["AIChat", "with_prefix"]
