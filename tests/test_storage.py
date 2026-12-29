from storage import update_env_value


def test_update_env_preserves_comments_and_other_keys(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "# 注释保留\nOTHER=1\nMIGPT_PASS_TOKEN=\"old\"\n# 尾部注释\nLAST=2\n",
        encoding="utf-8",
    )
    update_env_value(env, "MIGPT_PASS_TOKEN", "V1:abc+def/ghi==")
    text = env.read_text(encoding="utf-8")
    assert "# 注释保留" in text
    assert "OTHER=1" in text
    assert "LAST=2" in text
    assert "# 尾部注释" in text
    assert 'MIGPT_PASS_TOKEN="V1:abc+def/ghi=="' in text
    assert text.count("MIGPT_PASS_TOKEN") == 1


def test_update_env_appends_missing_key(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1\n", encoding="utf-8")
    update_env_value(env, "B", "2")
    lines = env.read_text(encoding="utf-8").splitlines()
    assert "A=1" in lines
    assert 'B="2"' in lines
