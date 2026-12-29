from dialogs import DialogueStore, is_ai_eligible, poll_once


def test_dedupe_by_time(tmp_path):
    store = DialogueStore(tmp_path / "d.jsonl")
    store.add_records([{"time": 100, "query": "a"}, {"time": 100, "query": "b"}])
    store.add_records([{"time": 100, "query": "c"}, {"time": 200, "query": "d"}])
    assert [d["time"] for d in store.dialogues] == [100, 200]
    assert store.dialogues[0]["query"] == "a"


async def test_poll_once_initial_pagination(tmp_path):
    pages = {
        None: [{"time": 300, "query": "c"}, {"time": 200, "query": "b"}],
        200: [{"time": 100, "query": "a"}],
    }

    async def fake_get(limit, timestamp):
        return pages.get(timestamp, [])

    store = DialogueStore(tmp_path / "d.jsonl")
    fresh, ok = await poll_once(fake_get, store, initial=True)
    assert ok is True
    assert [r["time"] for r in fresh] == [100, 200, 300]

    fresh2, ok2 = await poll_once(fake_get, store, initial=False)
    assert fresh2 == []


async def test_poll_failure_flag(tmp_path):
    async def boom(limit, timestamp):
        raise RuntimeError("network")

    store = DialogueStore(tmp_path / "d.jsonl")
    fresh, ok = await poll_once(boom, store, initial=True)
    assert fresh == []
    assert ok is False


def test_ai_eligible_filter():
    assert is_ai_eligible({"answers": [{"type": "TTS"}]})
    assert is_ai_eligible({"answers": [{"type": "LLM"}]})
    assert not is_ai_eligible({"answers": [{"type": "TTS"}, {"type": "Audio"}]})
    assert not is_ai_eligible({"answers": [{"type": "Audio"}]})
    assert is_ai_eligible({})
