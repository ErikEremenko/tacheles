import textwrap

from tacheles import config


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


def test_set_value_updates_in_place_and_preserves_other_keys(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text(
        '# a comment\n[audio]\nrate = 16000\nsilence_rms = 30\n\n[general]\nprofile = "coding"\n'
    )
    config.set_value("audio", "silence_rms", 47, path=p)
    out = p.read_text()
    assert "silence_rms = 47" in out
    assert "rate = 16000" in out  # sibling survives
    assert 'profile = "coding"' in out  # other section survives
    assert "# a comment" in out  # comments survive
    import tomllib

    assert tomllib.loads(out)["audio"]["silence_rms"] == 47


def test_set_value_appends_missing_key_to_existing_section(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[audio]\nrate = 16000\n")
    config.set_value("audio", "silence_rms", 99, path=p)
    import tomllib

    d = tomllib.loads(p.read_text())
    assert d["audio"] == {"rate": 16000, "silence_rms": 99}


def test_set_value_creates_a_missing_section(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[general]\nprofile = "coding"\n')
    config.set_value("audio", "silence_rms", 12, path=p)
    import tomllib

    d = tomllib.loads(p.read_text())
    assert d["audio"]["silence_rms"] == 12
    assert d["general"]["profile"] == "coding"


def test_set_value_on_a_nonexistent_file(tmp_path):
    p = tmp_path / "new.toml"
    config.set_value("audio", "silence_rms", 5, path=p)
    import tomllib

    assert tomllib.loads(p.read_text())["audio"]["silence_rms"] == 5


def test_shipped_coding_profile_knows_the_tool_name():
    """You end up dictating "tacheles" constantly while setting tacheles up.

    Without it in the vocabulary the model has nothing to anchor on and produces things like
    "tachyless", which then scores 0.82 and stalls in the suggested tier instead of being fixed.
    """
    assert "tacheles" in config.load_profile("coding").keywords
