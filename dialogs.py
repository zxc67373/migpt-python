"""对话记录轮询：初拉多页、增量、按时间戳去重。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, List, Optional, Set

from storage import append_jsonl, read_jsonl

logger = logging.getLogger(__name__)

PAGE_SIZE = 20
INITIAL_MAX_PAGES = 30
MEMORY_CAP = 5000


class DialogueStore:
    def __init__(self, path: Path):
        self.path = path
        self.dialogues: List[dict] = read_jsonl(path)
        if len(self.dialogues) > MEMORY_CAP:
            self.dialogues = self.dialogues[-MEMORY_CAP:]
        self.seen: Set[int] = {
            int(d["time"]) for d in self.dialogues if isinstance(d.get("time"), (int, float))
        }

    def add_records(self, records: List[dict]) -> None:
        for r in records:
            t = int(r["time"])
            if t in self.seen:
                continue
            item = {"time": t, "query": r.get("query") or ""}
            self.seen.add(t)
            self.dialogues.append(item)
            append_jsonl(self.path, item)
        if len(self.dialogues) > MEMORY_CAP:
            del self.dialogues[:-MEMORY_CAP]


def is_ai_eligible(record: dict) -> bool:
    """只处理小爱已用 TTS/LLM 单独回答过的消息（排除放音乐等混合回复）。"""
    answers = record.get("answers")
    if answers is None:
        return True
    if not isinstance(answers, list) or len(answers) != 1:
        return False
    first = answers[0] if answers else {}
    return isinstance(first, dict) and first.get("type") in {"TTS", "LLM"}


async def poll_once(
    get_conversations: Any,
    store: DialogueStore,
    *,
    initial: bool = False,
) -> tuple[List[dict], bool]:
    """拉取新对话并写入 store。

    返回 (新记录, 是否成功)。initial=True 时最多 30 页，用于建立基线；
    这些记录只入库，不触发 AI。
    """
    pages = INITIAL_MAX_PAGES if initial else 1
    cursor: Optional[int] = None
    fresh: List[dict] = []
    ok = True

    for _ in range(pages):
        try:
            records = await get_conversations(limit=PAGE_SIZE, timestamp=cursor)
        except Exception as e:  # noqa: BLE001
            logger.warning("拉取对话异常: %s", e)
            ok = False
            break
        if not records:
            break

        all_dup = True
        for r in records:
            t = r.get("time")
            if not isinstance(t, (int, float)):
                continue
            if int(t) in store.seen:
                continue
            all_dup = False
            fresh.append(r)
        if all_dup:
            break
        cursor = int(records[-1]["time"])

    if not fresh:
        return [], ok

    fresh.sort(key=lambda r: int(r["time"]))
    store.add_records(fresh)
    return fresh, ok
