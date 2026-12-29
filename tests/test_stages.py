import json

from stages import StageStore


def test_add_and_log_map(tmp_path):
    store = StageStore(tmp_path / "history.jsonl")
    store.add("1712345678901", "received", "ok", {"text": "你好"})
    store.add("1712345678901", "ai", "ok", {"text": "回复"})
    store.add("manual", "tts", "ok", {"text": "测试"})

    log_map = store.log_map()
    assert set(log_map) == {"1712345678901", "manual"}
    assert len(log_map["1712345678901"]) == 2
    assert log_map["1712345678901"][0]["stage"] == "received"


def test_ids_resume_from_persisted(tmp_path):
    path = tmp_path / "history.jsonl"
    store = StageStore(path)
    first = store.add("1", "received", "ok", {})
    assert first["id"] == 1

    store2 = StageStore(path)
    second = store2.add("2", "received", "ok", {})
    assert second["id"] == 2


def test_persist_format(tmp_path):
    path = tmp_path / "history.jsonl"
    store = StageStore(path)
    store.add("123", "tts", "error", {"method": "miot"})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["msgId"] == "123"
    assert entry["stage"] == "tts"
    assert entry["status"] == "error"


def test_trim_keeps_recent(tmp_path):
    store = StageStore(tmp_path / "history.jsonl")
    for i in range(5100):
        store.add(str(i), "received", "ok", {})
    assert len(store.entries) == 4600  # 5000 上限后裁掉最旧 500
    assert store.entries[-1]["msgId"] == "5099"
