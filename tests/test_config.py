import textwrap

from dictospeak import config


def test_defaults_load_without_a_file():
    cfg = config.load_config()
    assert cfg.source_path is None
    assert cfg.openai["model"] == "gpt-transcribe"
    assert cfg.audio["max_seconds"] == 300


def test_user_config_deep_merges_over_defaults(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text(
        textwrap.dedent("""
        [audio]
        max_seconds = 60
    """)
    )
    cfg = config.load_config(p)
    # overridden
    assert cfg.audio["max_seconds"] == 60
    # siblings in the same section survive
    assert cfg.audio["rate"] == 16000
    # untouched sections survive
    assert cfg.openai["model"] == "gpt-transcribe"


def test_malformed_config_raises_config_error(tmp_path):
    p = tmp_path / "bad.toml"
    p.write_text("this is not = = toml")
    try:
        config.load_config(p)
    except config.ConfigError:
        return
    raise AssertionError("expected ConfigError")


def _write_profile(dirpath, name, body):
    dirpath.mkdir(parents=True, exist_ok=True)
    (dirpath / f"{name}.toml").write_text(body)


def test_profile_inheritance_merges_and_dedupes(monkeypatch, tmp_path):
    d = tmp_path / "profiles"
    _write_profile(d, "base", 'name="base"\nkeywords=["Alpha","Beta"]\nprompt="base prompt"\n')
    _write_profile(d, "child", 'name="child"\ninherits="base"\nkeywords=["Beta","Gamma"]\n')
    monkeypatch.setattr(config, "user_profile_dir", lambda: d)
    monkeypatch.setattr(config, "bundled_profile_dir", lambda: d)

    child = config.load_profile("child")
    assert child.keywords == ("Alpha", "Beta", "Gamma")  # parent first, deduped
    assert child.prompt == "base prompt"  # inherited when the child has none


def test_profile_cycle_is_detected(monkeypatch, tmp_path):
    d = tmp_path / "profiles"
    _write_profile(d, "a", 'name="a"\ninherits="b"\n')
    _write_profile(d, "b", 'name="b"\ninherits="a"\n')
    monkeypatch.setattr(config, "user_profile_dir", lambda: d)
    monkeypatch.setattr(config, "bundled_profile_dir", lambda: d)
    try:
        config.load_profile("a")
    except config.ConfigError as exc:
        assert "cycle" in str(exc)
        return
    raise AssertionError("expected a cycle error")


def test_resolve_profile_falls_back_when_default_is_missing():
    cfg = config.load_config()
    cfg.general["profile"] = "does-not-exist"
    # A broken default must not stop a dictation.
    assert config.resolve_profile(cfg).name == "(none)"


def test_unknown_explicit_profile_still_raises():
    cfg = config.load_config()
    try:
        config.resolve_profile(cfg, "definitely-not-there")
    except config.ConfigError:
        return
    raise AssertionError("an explicitly requested profile must fail loudly")
