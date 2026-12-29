"""阶段日志：received / hook / ai / tts。"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Dict, List, Optional

from storage import append_jsonl, read_jsonl

VALID_STAGES = {"received", "hook", "ai", "tts"}
MAX_ENTRIES = 5000
TRIM_COUNT = 500


def now_ms() -> int:
    return int(time.time() * 1000)


class StageStore:
    def __init__(self, path: Path):
        self.path = path
        self.entries: List[dict] = read_jsonl(path, limit=MAX_ENTRIES)
        self._seq = max((int(e.get("id", 0)) for e in self.entries), default=0)

    def add(self, msg_id: str, stage: str, status: str, detail: Optional[dict] = None) -> dict:
        if stage not in VALID_STAGES:
            raise ValueError(f"unknown stage: {stage}")
        self._seq += 1
        entry = {
            "id": self._seq,
            "msgId": str(msg_id),
            "stage": stage,
            "status": status,
            "detail": detail or {},
            "time": now_ms(),
        }
        self.entries.append(entry)
        if len(self.entries) > MAX_ENTRIES:
            del self.entries[:TRIM_COUNT]
        append_jsonl(self.path, entry)
        return entry

    def snapshot(self, limit: int = 500) -> List[dict]:
        return self.entries[-limit:]

    def log_map(self) -> Dict[str, List[dict]]:
        grouped: Dict[str, List[dict]] = {}
        for entry in self.entries:
            grouped.setdefault(entry["msgId"], []).append(entry)
        return grouped
