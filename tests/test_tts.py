from tts import split_sentences


def test_short_text_not_split():
    assert split_sentences("你好。") == ["你好。"]


def test_split_on_sentence_end_after_min_len():
    text = "这是一句超过八个字的句子。这是第二句。"
    chunks = split_sentences(text)
    assert chunks == ["这是一句超过八个字的句子。", "这是第二句。"]


def test_ascii_endings():
    chunks = split_sentences("This is a test! Another sentence?")
    assert len(chunks) == 2


def test_newline_ending():
    chunks = split_sentences("这是第一段内容啊\n这是第二段内容啊")
    assert chunks == ["这是第一段内容啊", "这是第二段内容啊"]


def test_max_length_without_punctuation():
    text = "啊" * 250
    chunks = split_sentences(text, max_len=120)
    assert [len(c) for c in chunks] == [120, 120, 10]


def test_empty():
    assert split_sentences("") == []


def test_whitespace_only():
    assert split_sentences("   ") == []
