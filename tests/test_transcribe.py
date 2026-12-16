from types import SimpleNamespace
from unittest.mock import Mock

import httpx2
import openai
import pytest

from tacheles import config, network, transcribe


def _keyring_label() -> str:
    """What find_api_key calls the keychain it read from, on whichever platform this is."""
    from tacheles import host

    credentials = host.module("credentials")
    return credentials.LABEL if credentials is not None else "gnome-keyring"


@pytest.mark.parametrize(
    ("base_url", "endpoint", "error"),
    [
        ("", "api.openai.com", openai.APIConnectionError),
        ("https://relay.example.com/v1", "relay.example.com", openai.APIConnectionError),
        ("https://custom.example.com/v1", "custom.example.com", openai.APITimeoutError),
        (
            "https://api.openai.com.relay.example.com/v1",
            "api.openai.com.relay.example.com",
            openai.APIConnectionError,
        ),
    ],
)
def test_dictation_connection_error_names_the_endpoint(tmp_path, base_url, endpoint, error):
    cfg = config.load_config()
    cfg.openai["base_url"] = base_url
    wav = tmp_path / "recording.wav"
    wav.write_bytes(b"audio")

    def offline(**_):
        raise error(request=httpx2.Request("POST", base_url or "https://api.openai.com"))

    client = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=offline)))
    with pytest.raises(transcribe.TranscribeError) as failed:
        transcribe.transcribe_file(client, wav, cfg, _profile())
    assert str(failed.value) == f"Could not reach {endpoint} — check your network."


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


def test_bundled_profiles_do_not_pin_postprocess_off():
    """A profile that hard-codes enabled=false silently beats the user's global setting.

    Regression: config postprocess.enabled=true had no effect because every bundled profile
    shipped `[postprocess] enabled = false`, and profile keys merge on top of config keys.
    """
    for name in ("general", "coding"):
        prof = config.load_profile(name)
        assert "enabled" not in prof.postprocess, (
            f"bundled profile {name!r} pins postprocess.enabled, overriding the user's config"
        )


def test_profile_can_still_override_postprocess_explicitly(monkeypatch, tmp_path):
    d = tmp_path / "profiles"
    d.mkdir(parents=True, exist_ok=True)
    (d / "loud.toml").write_text('name="loud"\n[postprocess]\nenabled = true\n')
    monkeypatch.setattr(config, "user_profile_dir", lambda: d)
    monkeypatch.setattr(config, "bundled_profile_dir", lambda: d)
    prof = config.load_profile("loud")
    cfg = config.load_config()
    merged = {**cfg.postprocess, **(prof.postprocess or {})}
    assert merged["enabled"] is True  # explicit opt-in still wins, by design


def test_languages_array_preferred_for_gpt_transcribe():
    cfg = config.load_config()
    prof = _profile(languages=("en", "de"))
    params = transcribe._build_params(cfg, prof, "gpt-transcribe")
    assert params["languages"] == ["en", "de"]
    assert "language" not in params


def test_languages_falls_back_to_single_language_string_on_whisper():
    cfg = config.load_config()
    prof = _profile(languages=("en", "de"), language="en")
    params = transcribe._build_params(cfg, prof, "whisper-1")
    assert params["language"] == "en"
    assert "languages" not in params


def test_key_from_command_reads_stdout():
    key = "sk-" + "x" * 40
    assert transcribe._key_from_command(f"echo {key}") == key


def test_key_from_command_rejects_a_failing_command():
    assert transcribe._key_from_command("exit 1") is None


def test_key_from_command_rejects_multiline_output():
    """A secret manager printing a prompt or JSON must not be mistaken for a key."""
    assert transcribe._key_from_command("printf 'line one\\nline two\\n'") is None


def test_key_from_command_rejects_something_too_short_to_be_a_key():
    assert transcribe._key_from_command("echo nope") is None


def test_key_from_command_ignores_an_empty_setting():
    assert transcribe._key_from_command("") is None
    assert transcribe._key_from_command("   ") is None


def test_find_api_key_prefers_the_command_over_stored_files(monkeypatch):
    key = "sk-" + "c" * 40
    cfg = config.load_config()
    cfg.openai["api_key_command"] = f"echo {key}"
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(transcribe, "_key_from_env_file", lambda: "sk-fromfile")
    monkeypatch.setattr(transcribe, "_key_from_keyring", lambda: "sk-fromkeyring")
    got, origin = transcribe.find_api_key(cfg)
    assert got == key
    assert "api_key_command" in origin


def test_find_api_key_falls_back_when_the_command_fails(monkeypatch):
    from tacheles import windows

    monkeypatch.setattr(windows, "ACTIVE", False)  # the GNOME label; Windows has its own test
    cfg = config.load_config()
    cfg.openai["api_key_command"] = "exit 1"
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(transcribe, "_key_from_env_file", lambda: None)
    monkeypatch.setattr(transcribe, "_key_from_keyring", lambda: "sk-fromkeyring")
    got, origin = transcribe.find_api_key(cfg)
    assert got == "sk-fromkeyring"
    assert origin == _keyring_label()


def test_environment_still_wins(monkeypatch):
    cfg = config.load_config()
    cfg.openai["api_key_command"] = "echo sk-" + "z" * 40
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fromenv")
    got, origin = transcribe.find_api_key(cfg)
    assert got == "sk-fromenv" and origin == "environment"


def test_local_backend_is_detected():
    cfg = config.load_config()
    assert transcribe.using_local(cfg) is False
    cfg.data["transcription"]["backend"] = "local"
    assert transcribe.using_local(cfg) is True


def test_local_backend_omits_parameters_no_local_server_implements():
    """whisper.cpp and friends accept prompt/language and 400 on the rest."""
    cfg = config.load_config()
    cfg.data["transcription"]["backend"] = "local"
    params = transcribe._build_params(cfg, _profile(languages=("en", "de")), "whisper-1")
    assert "keywords" not in params
    assert "languages" not in params
    assert params["language"] == "en"


def test_openai_backend_still_gets_the_full_parameter_set():
    cfg = config.load_config()
    params = transcribe._build_params(cfg, _profile(), "gpt-transcribe")
    assert "keywords" in params


def test_local_client_points_at_the_configured_server(monkeypatch):
    cfg = config.load_config()
    cfg.data["transcription"]["backend"] = "local"
    cfg.data["local"]["base_url"] = "http://127.0.0.1:9999/v1"
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = transcribe.get_client(cfg)  # must not raise MissingCredentials
    assert "9999" in str(client.base_url)


@pytest.mark.parametrize(
    ("backend", "relay_mode", "cloud_url", "endpoint", "authorization", "relay_token"),
    [
        ("local", "managed", "", "https://local.example.com/v1", "Bearer fixture-local", None),
        ("openai", "byok", "", "https://api.openai.com/v1", "Bearer fixture-personal", None),
        (
            "openai",
            "byok",
            "https://relay.example.com/v1",
            "https://relay.example.com/v1",
            "Bearer fixture-personal",
            "fixture-byok",
        ),
        (
            "openai",
            "managed",
            "https://relay.example.com/v1",
            "https://relay.example.com/v2",
            None,
            "fixture-managed",
        ),
    ],
    ids=["plain-local", "direct", "relay-byok", "relay-managed"],
)
def test_backend_precedence(
    monkeypatch, tmp_path, backend, relay_mode, cloud_url, endpoint, authorization, relay_token
):
    cfg = config.load_config()
    cfg.data["transcription"]["backend"] = backend
    cfg.data["local"].update(base_url="https://local.example.com/v1", api_key="fixture-local")
    cfg.data["network"].update(
        relay_mode=relay_mode,
        relay_token="fixture-byok" if relay_mode == "byok" and cloud_url else "",
        managed_relay_token_origin="https://relay.example.com",
        managed_relay_token="fixture-managed",
    )
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    if relay_mode == "byok" and cloud_url:
        monkeypatch.setenv("OPENAI_BASE_URL", cloud_url)
    else:
        cfg.openai["base_url"] = cloud_url
    monkeypatch.delenv("TACHELES_RELAY_TOKEN", raising=False)
    monkeypatch.setattr(network, "relay_token_from_keyring", lambda **kwargs: None)
    lookup = Mock(return_value=("fixture-personal", "test"))
    monkeypatch.setattr(transcribe, "find_api_key", lookup)
    monkeypatch.setattr(transcribe, "_CLIENT_CACHE", {})
    requests = []

    def respond(request):
        requests.append(request)
        return httpx2.Response(200, json={"text": "hello"})

    monkeypatch.setattr(
        network,
        "http_client",
        lambda cfg, timeout: httpx2.Client(transport=httpx2.MockTransport(respond)),
    )
    wav = tmp_path / "clip.wav"
    wav.write_bytes(b"audio")
    with transcribe.get_client(cfg) as client:
        assert transcribe.transcribe_file(client, wav, cfg, _profile()).text == "hello"

    (request,) = requests
    assert str(request.url) == f"{endpoint}/audio/transcriptions"
    assert request.headers.get("authorization") == authorization
    assert request.headers.get(network.RELAY_HEADER) == relay_token
    assert lookup.called is (backend == "openai" and relay_mode == "byok")


def test_loopback_client_never_routes_audio_through_proxy_or_redirect(monkeypatch):
    cfg = config.load_config()
    cfg.data["transcription"]["backend"] = "local"
    cfg.data["network"]["proxy"] = "http://proxy.example.org:8080"
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example.org:8080")
    with transcribe._build_client(cfg) as client:
        assert not client._client.trust_env
        assert not client._client.follow_redirects


@pytest.mark.parametrize(
    ("backend", "local_setting", "override", "expected"),
    [
        ("local", 'model = "local-model"', None, "local-model"),
        ("local", "", None, "legacy-model"),
        ("local", 'model = ""', None, "legacy-model"),
        ("openai", 'model = "local-model"', None, "legacy-model"),
        ("local", 'model = "local-model"', "explicit-model", "explicit-model"),
    ],
)
def test_transcription_model_precedence(tmp_path, backend, local_setting, override, expected):
    settings = tmp_path / "config.toml"
    settings.write_text(
        f'[transcription]\nbackend = "{backend}"\n'
        f'[openai]\nmodel = "legacy-model"\n[local]\n{local_setting}\n'
    )
    cfg = config.load_config(settings)
    recording = tmp_path / "clip.wav"
    recording.touch()
    requests = []

    def create(**kwargs):
        requests.append(kwargs)
        return SimpleNamespace(text="hello")

    client = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=create)))
    result = transcribe.transcribe_file(client, recording, cfg, _profile(), override)
    assert result.model == requests[0]["model"] == expected
    assert cfg.get("local", "base_url") == "http://127.0.0.1:8080/v1"


@pytest.mark.parametrize("rejected", [False, True])
def test_legacy_generated_config_keeps_using_openai_model(tmp_path, rejected):
    settings = tmp_path / "config.toml"
    # From pre-upgrade config init output, with the local backend and server model selected.
    settings.write_text(
        "# tacheles configuration — every key below is the built-in default.\n"
        "# Delete anything you do not want to override.\n\n"
        '[openai]\nmodel = "server-model"\n'
        'fallback_models = ["gpt-4o-transcribe", "gpt-4o-mini-transcribe", "whisper-1"]\n\n'
        '[transcription]\nbackend = "local"\n\n'
        '[local]\nbase_url = "http://127.0.0.1:8080/v1"\n'
        'model = "whisper-1"\napi_key = "local"\ntimeout = 300.0\n',
        encoding="utf-8",
    )
    cfg = config.load_config(settings)
    recording = tmp_path / "clip.wav"
    recording.touch()
    client = Mock()
    client.models.list.return_value = [SimpleNamespace(id="whisper-1")]
    create = client.audio.transcriptions.create
    result = SimpleNamespace(text="hello")
    if rejected:
        request = httpx2.Request("POST", "http://127.0.0.1:8080/v1/audio/transcriptions")
        create.side_effect = [
            openai.NotFoundError(
                "model not found", response=httpx2.Response(404, request=request), body=None
            ),
            result,
        ]
    else:
        create.return_value = result

    transcript = transcribe.transcribe_file(client, recording, cfg, _profile())
    assert transcribe.local_model(cfg) == "server-model"
    expected = ["server-model", "whisper-1"] if rejected else ["server-model"]
    assert [call.kwargs["model"] for call in create.call_args_list] == expected
    assert transcript.model == expected[-1]
    assert client.models.list.call_count == int(rejected)


@pytest.mark.parametrize("configured", [True, False])
def test_models_lists_local_ids_and_marks_the_actual_selection(monkeypatch, capsys, configured):
    from tacheles import cli

    cfg = config.load_config()
    cfg.data["transcription"]["backend"] = "local"
    cfg.data["openai"]["model"] = "whisper-1"
    if configured:
        cfg.data["local"]["model"] = "/local/models/qwen3"
    available = ["/local/models/parakeet", "/local/models/qwen3", "whisper-1"]
    client = SimpleNamespace(
        models=SimpleNamespace(list=lambda: [SimpleNamespace(id=model) for model in available])
    )
    monkeypatch.setattr(transcribe, "get_client", lambda cfg: client)
    assert cli.cmd_models(None, cfg) == 0
    printed = [line.rstrip() for line in capsys.readouterr().out.splitlines()]
    selected = "/local/models/qwen3" if configured else "whisper-1"
    assert printed == [f"{'*' if model == selected else ' '} {model}" for model in available]


def test_models_lists_installed_managed_models_before_first_request(monkeypatch, tmp_path, capsys):
    from tacheles import cli, local

    root = tmp_path / "local"
    local._save_activation(root, config.config_path(), "parakeet", 8001)
    for name, model in local.MODELS.items():
        directory = local.model_path(root, name)
        directory.mkdir(parents=True)
        for file in ("config.json", "model.safetensors", model.tokenizer):
            (directory / file).touch()
    client = SimpleNamespace(models=SimpleNamespace(list=lambda: []))
    monkeypatch.setattr(transcribe, "get_client", lambda cfg: client)
    assert cli.main(["models"]) == 0
    printed = [line.rstrip() for line in capsys.readouterr().out.splitlines()]
    assert printed == [f"* {root / 'models/parakeet'}", f"  {root / 'models/qwen3'}"]


def test_env_file_is_checked_before_the_keyring():
    """Documents the precedence the auth command has to respect when it stores a new key."""
    import inspect

    src = inspect.getsource(transcribe.find_api_key)
    assert src.index("_key_from_env_file") < src.index("_key_from_keyring")
