from dictospeak import config, transcribe


def _profile(**kw):
    base = dict(
        name="t",
        description="",
        language="en",
        prompt="P",
        keywords=("Alpha", "Beta"),
        postprocess={},
    )
    base.update(kw)
    return config.Profile(**base)


def test_gpt_transcribe_gets_keywords_and_languages_array():
    cfg = config.load_config()
    params = transcribe._build_params(cfg, _profile(), "gpt-transcribe")
    assert params["keywords"] == ["Alpha", "Beta"]
    assert params["languages"] == ["en"]
    # `language` and `languages` must never both be sent
    assert "language" not in params


def test_gpt4o_transcribe_gets_language_string_and_no_keywords():
    cfg = config.load_config()
    params = transcribe._build_params(cfg, _profile(), "gpt-4o-transcribe")
    assert params["language"] == "en"
    assert "languages" not in params
    assert "keywords" not in params  # not supported by this model


def test_whisper_gets_neither_keywords_nor_languages():
    cfg = config.load_config()
    params = transcribe._build_params(cfg, _profile(), "whisper-1")
    assert "keywords" not in params
    assert "languages" not in params
    assert params["language"] == "en"


def test_diarize_model_gets_no_prompt():
    cfg = config.load_config()
    params = transcribe._build_params(cfg, _profile(), "gpt-4o-transcribe-diarize")
    assert "prompt" not in params


def test_unknown_model_uses_conservative_params():
    cfg = config.load_config()
    params = transcribe._build_params(cfg, _profile(), "some-future-model")
    assert "keywords" not in params
    assert params["language"] == "en"


def test_response_format_is_always_json():
    cfg = config.load_config()
    for model in ("gpt-transcribe", "whisper-1", "gpt-4o-transcribe"):
        assert transcribe._build_params(cfg, _profile(), model)["response_format"] == "json"


def test_sanitise_keywords_strips_newlines_and_brackets_and_dupes():
    out = transcribe.sanitise_keywords(["a\nb", "<script>", " c ", "c", ""])
    assert out == ["a b", "script", "c"]


def test_usage_seconds_reads_duration_union():
    class U:
        type = "duration"
        seconds = 12.5

    class R:
        usage = U()

    assert transcribe._usage_seconds(R()) == 12.5


def test_usage_seconds_returns_none_for_token_billed_models():
    class U:
        type = "tokens"
        input_tokens = 10

    class R:
        usage = U()

    # Must not raise even though there is no `.seconds`
    assert transcribe._usage_seconds(R()) is None


def test_usage_seconds_handles_missing_usage():
    class R:
        pass

    assert transcribe._usage_seconds(R()) is None


def test_offending_param_finds_the_named_parameter():
    msg = "Unknown parameter: 'keywords' is not supported with this model."
    assert transcribe._offending_param(msg, transcribe.OPTIONAL_PARAMS) == "keywords"


def test_estimated_cost_uses_per_minute_price():
    r = transcribe.TranscriptResult(
        text="x", model="gpt-transcribe", audio_seconds=60, latency_s=1.0
    )
    assert abs(r.estimated_cost_usd - 0.0045) < 1e-9


def test_estimated_cost_is_none_for_unknown_model():
    r = transcribe.TranscriptResult(text="x", model="mystery", audio_seconds=60, latency_s=1.0)
    assert r.estimated_cost_usd is None
