"""Managed relay setup and requests through the app's normal entry points."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tacheles import cli, doctor, host, macos, network, transcribe, windows
from tacheles.config import ConfigError, load_config
from tacheles.desktop import doctor as desktop_doctor
from tacheles.desktop import setup

RELAY = "https://relay.example.com"
MODE_NOTICE = "managed relay: the relay owner's key is used"


@pytest.fixture
def managed_cfg(monkeypatch):
    cfg = load_config()
    cfg.data["openai"]["base_url"] = f"{RELAY}/v1"
    cfg.data["network"].update(
        relay_mode="managed", managed_relay_token_origin=RELAY, managed_relay_token="fixture-access"
    )
    monkeypatch.delenv("TACHELES_RELAY_TOKEN", raising=False)
    monkeypatch.setattr(network, "relay_token_from_keyring", lambda **kwargs: None)
    lookup = Mock(side_effect=AssertionError("managed mode looked up a personal key"))
    monkeypatch.setattr(transcribe, "find_api_key", lookup)
    transcribe.reset_client()
    yield cfg
    transcribe.reset_client()


def test_relay_mode_defaults_to_byok():
    assert load_config().data["network"]["relay_mode"] == "byok"


def test_setting_relay_mode_preserves_commented_toml(tmp_path, monkeypatch):
    pytest.importorskip("tomlkit")
    monkeypatch.setattr("getpass.getpass", lambda prompt: "")
    path = tmp_path / "relay.toml"
    original = (
        "# user settings\n"
        "[network] # proxy settings\n"
        'proxy = "http://proxy.example.com:8080" # corporate proxy\n'
        'relay_mode = "byok" # billing mode\n'
        "verify_tls = true\n\n"
        "[audio]\nrate = 16000\n"
    )
    path.write_text(original, encoding="utf-8")

    assert cli.main(["--config", str(path), "network", "--set-relay", RELAY, "--managed"]) == 0

    cfg = load_config(path)
    assert cfg.openai["base_url"] == f"{RELAY}/v2"
    assert cfg.get("network", "relay_mode") == "managed"
    assert cfg.get("network", "proxy") == "http://proxy.example.com:8080"
    assert cfg.get("network", "verify_tls") is True
    assert cfg.get("audio", "rate") == 16000
    assert original.replace('"byok"', '"managed"') in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("alternate_config", [False, True])
def test_network_command_sets_managed_mode_and_can_restore_byok(
    monkeypatch, capsys, tmp_path, alternate_config
):
    monkeypatch.setattr("getpass.getpass", lambda prompt: "")
    path = tmp_path / "relay.toml" if alternate_config else None
    flags = ["--config", str(path)] if path else []
    assert cli.main([*flags, "network", "--set-relay", RELAY, "--managed"]) == 0
    cfg = load_config(path)
    assert cfg.openai["base_url"] == f"{RELAY}/v2"
    assert cfg.data["network"]["relay_mode"] == "managed"
    assert MODE_NOTICE in capsys.readouterr().out

    assert cli.main([*flags, "network", "--set-relay", f"{RELAY}/v1"]) == 0
    cfg = load_config(path)
    assert cfg.openai["base_url"] == f"{RELAY}/v1"
    assert cfg.data["network"]["relay_mode"] == "byok"


@pytest.mark.parametrize("path", ["/api/", "/v1/", "/custom/v2/"])
def test_set_relay_preserves_the_exact_byok_url(path, monkeypatch, capsys):
    monkeypatch.setattr("getpass.getpass", lambda prompt: "")
    url = RELAY + path

    assert cli.main(["network", "--set-relay", url]) == 0

    assert load_config().openai["base_url"] == url
    warning = capsys.readouterr().err
    if path == "/custom/v2/":
        assert "keeping the supplied /v2 URL in BYOK mode" in warning
        assert "--managed" in warning
    else:
        assert not warning


@pytest.mark.parametrize(
    "host", ["relay.example.com", "127.0.0.2", "localhost.example.com", "[::1]"]
)
def test_remote_managed_http_is_refused_before_saving_or_connecting(
    host, monkeypatch, managed_cfg, capsys
):
    unexpected = Mock(side_effect=AssertionError("tried to prompt or connect"))
    monkeypatch.setattr("getpass.getpass", unexpected)
    monkeypatch.setattr(network, "http_client", unexpected)
    url = f"http://{host}/v2"
    assert cli.main(["network", "--set-relay", url, "--managed"]) == 1
    assert "Managed relays require HTTPS" in capsys.readouterr().err
    assert load_config().source_path is None

    managed_cfg.data["openai"]["base_url"] = url
    with pytest.raises(ConfigError, match="Managed relays require HTTPS"):
        transcribe.get_client(managed_cfg)
    unexpected.assert_not_called()


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
def test_managed_http_is_allowed_on_local_development_hosts(host):
    assert network.managed_base_url(f"http://{host}:8080/v1") == f"http://{host}:8080/v2"


def test_remote_managed_relay_requires_certificate_verification(
    managed_cfg, monkeypatch, tmp_path, capsys
):
    unexpected = Mock(side_effect=AssertionError("tried to prompt or connect"))
    monkeypatch.setattr("getpass.getpass", unexpected)
    monkeypatch.setattr(network, "resolve_host", unexpected)
    monkeypatch.setattr(network, "http_client", unexpected)
    path = tmp_path / "relay.toml"
    url = "https://user:fixture-password@relay.example.com/v1"
    original = f'[openai]\nbase_url = "{url}"\n[network]\nverify_tls = false\n'
    path.write_text(original, encoding="utf-8")
    args = ["--config", str(path), "network"]

    assert cli.main([*args, "--set-relay", RELAY, "--managed"]) == 1
    assert "ca_bundle" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == original
    assert cli.main([*args, "--guide"]) == 0
    assert "fixture-password" not in capsys.readouterr().out

    managed_cfg.data["network"]["verify_tls"] = False
    monkeypatch.setattr(cli, "load_config", lambda *args: managed_cfg)
    assert cli.main(["network"]) == 1
    assert "ca_bundle" in capsys.readouterr().err
    with pytest.raises(ConfigError, match="require certificate verification"):
        transcribe.get_client(managed_cfg)
    unexpected.assert_not_called()


def test_clearing_relay_restores_byok(monkeypatch):
    monkeypatch.setattr("getpass.getpass", lambda prompt: "")
    monkeypatch.setattr(network, "store_relay_token", lambda token, **kwargs: True)
    assert cli.main(["network", "--set-relay", RELAY, "--managed"]) == 0
    assert cli.main(["network", "--set-relay", ""]) == 0
    cfg = load_config()
    assert not cfg.openai["base_url"]
    assert cfg.data["network"]["relay_mode"] == "byok"


def _mock_models(monkeypatch, *, models=("whisper-1",)):
    import httpx2 as httpx

    monkeypatch.setattr(transcribe, "_CLIENT_CACHE", {})
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"data": [{"id": model} for model in models]})

    monkeypatch.setattr(
        network,
        "http_client",
        lambda cfg, timeout: httpx.Client(transport=httpx.MockTransport(respond)),
    )
    return requests


def test_managed_client_uses_only_the_relay_token_for_auth(managed_cfg, monkeypatch):
    requests = _mock_models(monkeypatch)
    monkeypatch.setenv("OPENAI_ORG_ID", "fixture-org")
    monkeypatch.setenv("OPENAI_PROJECT_ID", "fixture-project")
    client = transcribe.get_client(managed_cfg)
    assert str(client.base_url).rstrip("/") == f"{RELAY}/v2"
    assert transcribe.transcription_models(client) == ["whisper-1"]
    (request,) = requests
    assert request.headers[network.RELAY_HEADER] == "fixture-access"
    for header in ("authorization", "openai-organization", "openai-project"):
        assert header not in request.headers


def test_missing_managed_token_points_to_relay_configuration(managed_cfg):
    managed_cfg.data["network"]["managed_relay_token"] = ""
    with pytest.raises(transcribe.MissingCredentials, match="--set-relay-token"):
        transcribe.get_client(managed_cfg)


def test_managed_keychain_tokens_are_swapped_by_origin(fake_keychain, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-personal")
    monkeypatch.delenv("TACHELES_RELAY_TOKEN", raising=False)
    answers = iter(("fixture-first", "", "fixture-second", "", ""))
    monkeypatch.setattr("getpass.getpass", lambda prompt: next(answers))
    requests = _mock_models(monkeypatch)
    path = tmp_path / "relay.toml"
    cli_args = ["--config", str(path), "network"]
    other_port = f"{RELAY}:8443"

    def use(url):
        assert cli.main([*cli_args, "--set-relay", url, "--managed"]) == 0

    def probe(cfg):
        transcribe.transcription_models(transcribe.get_client(cfg))
        return requests[-1]

    use(RELAY)
    assert probe(load_config(path)).headers[network.RELAY_HEADER] == "fixture-first"
    assert network.RELAY_HEADER not in probe(load_config()).headers  # direct OpenAI
    byok = load_config()
    byok.openai["base_url"] = f"{RELAY}/v1"
    assert network.RELAY_HEADER not in probe(byok).headers
    local = load_config(path)
    local.data["transcription"]["backend"] = "local"
    local.data["local"]["base_url"] = "https://local.example.com/v1"
    assert network.RELAY_HEADER not in probe(local).headers

    use(other_port)
    with pytest.raises(transcribe.MissingCredentials):
        probe(load_config(path))
    use(other_port)
    assert probe(load_config(path)).headers[network.RELAY_HEADER] == "fixture-second"
    use("https://RELAY.example.com:443/custom/v2")
    assert probe(load_config(path)).headers[network.RELAY_HEADER] == "fixture-first"
    assert cli.main([*cli_args, "--set-relay", ""]) == 0
    use(RELAY)
    with pytest.raises(transcribe.MissingCredentials):
        probe(load_config(path))
    assert network.relay_token_from_keyring(origin=other_port) == "fixture-second"


def test_managed_file_token_is_bound_to_origin_and_can_be_cleared(monkeypatch):
    monkeypatch.setattr(network, "store_relay_token", lambda *args, **kwargs: False)
    monkeypatch.setattr(network, "relay_token_from_keyring", lambda **kwargs: None)
    monkeypatch.setenv("TACHELES_RELAY_TOKEN", "fixture-unscoped")
    monkeypatch.setattr("getpass.getpass", lambda prompt: "")
    cli_args = ["network"]
    assert cli.main([*cli_args, "--set-relay", RELAY, "--managed"]) == 0
    assert cli.main([*cli_args, "--set-relay-token", "fixture-managed"]) == 0
    cfg = load_config()
    assert network.relay_headers(cfg) == {network.RELAY_HEADER: "fixture-managed"}
    assert network.redact_config(cfg.data)["managed_relay_tokens"] == "***"

    for other in ("https://another.example.com", f"{RELAY}:8080"):
        assert cli.main([*cli_args, "--set-relay", other, "--managed"]) == 0
        assert network.relay_headers(load_config()) == {}
    assert cli.main([*cli_args, "--set-relay", RELAY, "--managed"]) == 0
    assert network.relay_headers(load_config()) == {network.RELAY_HEADER: "fixture-managed"}
    assert cli.main([*cli_args, "--set-relay-token", ""]) == 0
    assert network.relay_headers(load_config()) == {}


def test_file_tokens_and_clear_markers_survive_switching_managed_relays(monkeypatch, tmp_path):
    other = "https://another.example.com"
    monkeypatch.setattr(network, "store_relay_token", lambda *args, **kwargs: False)
    monkeypatch.setattr(
        network,
        "relay_token_from_keyring",
        lambda *, origin: "fixture-stale" if origin == other else None,
    )
    answers = iter(("fixture-second", "", "", "", ""))
    monkeypatch.setattr("getpass.getpass", lambda prompt: next(answers))
    path = tmp_path / "relay.toml"
    path.write_text(
        f'[openai]\nbase_url = "{RELAY}/v2"\n[network]\nrelay_mode = "managed"\n'
        f'managed_relay_token_origin = "{RELAY}"\nmanaged_relay_token = "fixture-legacy"\n',
        encoding="utf-8",
    )
    args = ["--config", str(path), "network"]

    def use(url, expected):
        assert cli.main([*args, "--set-relay", url, "--managed"]) == 0
        assert network.settings(load_config(path)).relay_token == expected

    use(other, "fixture-second")
    use(RELAY, "fixture-legacy")
    assert cli.main([*args, "--set-relay-token", "fixture-first"]) == 0
    assert "managed_relay_token" not in load_config(path).data["network"]
    use(other, "fixture-second")
    assert cli.main([*args, "--set-relay", ""]) == 0
    use(RELAY, "fixture-first")
    use(other, "")


def test_managed_token_cannot_be_sent_to_an_absolute_url_on_another_origin(
    managed_cfg, monkeypatch
):
    requests = _mock_models(monkeypatch)
    client = transcribe.get_client(managed_cfg)
    with pytest.raises(transcribe.TranscribeError, match="stay on the configured origin"):
        client.get("https://another.example.com/v2/models", cast_to=dict)
    assert requests == []


def test_network_checks_managed_models(managed_cfg, monkeypatch, capsys):
    requests = _mock_models(monkeypatch)
    monkeypatch.setattr(cli, "load_config", lambda *args: managed_cfg)
    monkeypatch.setattr(network, "resolve_host", lambda host: (True, "fixture"))
    monkeypatch.setattr(network, "connect", lambda host, port: (True, "fixture"))
    assert cli.main(["network"]) == 0
    (request,) = requests
    assert str(request.url) == f"{RELAY}/v2/models"
    assert MODE_NOTICE in capsys.readouterr().out


@pytest.mark.parametrize(
    ("status", "error_type", "message", "headers", "origin", "advice"),
    [
        (401, "relay_error", "Unknown relay token.", {}, "your relay", "--set-relay-token"),
        (
            403,
            "relay_error",
            "This relay token is not enabled for managed mode.",
            {},
            "your relay",
            "managed token",
        ),
        (
            503,
            "relay_error",
            "This relay has no managed key.",
            {},
            "your relay",
            "check its configuration",
        ),
        (
            401,
            "relay_error",
            "OpenAI rejected the managed key.",
            {},
            "your relay",
            "check the owner's OpenAI key",
        ),
        (
            429,
            "relay_error",
            "This relay has used its daily allowance.",
            {},
            "your relay",
            "request allowance to reset",
        ),
        (
            429,
            "rate_limit_error",
            "Rate limited.",
            {"openai-version": "fixture"},
            "OpenAI",
            "check the owner's OpenAI key and limits",
        ),
        (401, "invalid_request_error", "Unknown relay token.", {}, "something between", ""),
        (
            429,
            "rate_limit_error",
            "Rate limited.",
            {"x-request-id": "unverified"},
            "something between",
            "",
        ),
    ],
)
def test_managed_error_origin_and_advice_use_response_evidence(
    managed_cfg, monkeypatch, capsys, tmp_path, status, error_type, message, headers, origin, advice
):
    import httpx2 as httpx

    def reject(request):
        assert request.url.path.startswith("/v2/")
        token = request.headers[network.RELAY_HEADER]
        return httpx.Response(
            status,
            headers=headers,
            json={"error": {"type": error_type, "message": f"{message} Echoed {token}."}},
        )

    managed_cfg.openai["max_retries"] = 0
    monkeypatch.setattr(cli, "load_config", lambda *args: managed_cfg)
    monkeypatch.setattr(network, "resolve_host", lambda host: (True, "fixture"))
    monkeypatch.setattr(network, "connect", lambda host, port: (True, "fixture"))
    monkeypatch.setattr(
        network,
        "http_client",
        lambda cfg, timeout: httpx.Client(transport=httpx.MockTransport(reject)),
    )
    assert cli.main(["network"]) == 1
    network_output = capsys.readouterr().out
    lines, problems, _ = desktop_doctor.transcription_section(managed_cfg, "")
    assert problems == 1
    path = tmp_path / "audio.wav"
    path.write_bytes(b"fixture")
    client = transcribe.get_client(managed_cfg)
    with pytest.raises(transcribe.TranscribeError) as failed:
        transcribe.transcribe_file(client, path, managed_cfg, transcribe.Profile(name="test"))

    for output in (network_output, "\n".join(lines), str(failed.value)):
        assert f"HTTP {status}" in output and origin in output
        assert "Echoed ***." in output and "fixture-access" not in output
        if advice:
            assert advice in output
        else:
            assert "relay operator" not in output
            assert "from OpenAI" not in output and "from your relay" not in output


def test_setup_does_not_prompt_or_verify_a_personal_key(managed_cfg, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-personal")
    unexpected = Mock(side_effect=AssertionError("setup used a personal key"))
    credentials = SimpleNamespace(get_key=unexpected, store_key=unexpected)
    assert (
        setup.run(
            managed_cfg,
            credentials,
            SimpleNamespace(configured=lambda cfg: {}),
            None,
            ask=unexpected,
            verify=unexpected,
            replace=True,
            start=False,
        )
        == 0
    )
    unexpected.assert_not_called()
    assert MODE_NOTICE in capsys.readouterr().out


@pytest.mark.parametrize("platform_fixture", ["on_linux", "fake_keyring", "fake_keychain"])
def test_managed_login_preserves_personal_key_for_byok(
    platform_fixture, request, monkeypatch, capsys
):
    request.getfixturevalue(platform_fixture)
    if credentials := host.module("credentials"):
        credentials.store_key("fixture-original")
    else:
        transcribe.store_key_in_file("fixture-original")
    monkeypatch.setattr("getpass.getpass", lambda prompt: "")
    monkeypatch.setattr(network, "relay_token_from_keyring", lambda **kwargs: None)
    requests = _mock_models(monkeypatch)

    assert cli.main(["network", "--set-relay", RELAY, "--managed"]) == 0
    assert cli.main(["auth", "login", "--key", "fixture-replacement"]) == 1
    assert "Select BYOK mode before logging in" in capsys.readouterr().err
    assert requests == []

    assert cli.main(["network", "--set-relay", f"{RELAY}/v1"]) == 0
    client = transcribe.get_client(load_config())
    transcribe.transcription_models(client)
    (sent,) = requests
    assert sent.headers["authorization"] == "Bearer fixture-original"


def test_managed_auth_status_reports_token_configuration(managed_cfg, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_config", lambda *args: managed_cfg)

    assert cli.main(["auth", "status"]) == 0
    output = capsys.readouterr().out
    assert "Managed relay token configured" in output
    assert "tacheles network" in output
    assert "fixture-access" not in output

    managed_cfg.data["network"]["managed_relay_token"] = ""
    assert cli.main(["auth", "status"]) == 1
    output = capsys.readouterr().out
    assert "No token configured for the managed relay" in output
    assert "tacheles network --guide" in output


def test_desktop_doctor_checks_managed_models_without_a_personal_key(managed_cfg, monkeypatch):
    managed_cfg.openai.update(model="unavailable", fallback_models=["custom-fallback"])
    requests = _mock_models(monkeypatch, models=("custom-fallback", "whisper-1"))
    credentials, problems, _, key = desktop_doctor.credentials_section(
        managed_cfg, SimpleNamespace(available=lambda: True), "keychain"
    )
    transcription, api_problems, _ = desktop_doctor.transcription_section(managed_cfg, key)
    assert problems == api_problems == 0
    assert MODE_NOTICE in "\n".join(credentials)
    assert "1 transcription models visible" in "\n".join(transcription)
    assert "will use custom-fallback" in "\n".join(transcription)
    assert len(requests) == 1


def test_linux_doctor_checks_managed_models_without_a_personal_key(
    managed_cfg, monkeypatch, capsys
):
    managed_cfg.openai.update(model="unavailable", fallback_models=["custom-fallback"])
    requests = _mock_models(monkeypatch, models=("custom-fallback", "whisper-1"))
    monkeypatch.setattr(macos, "ACTIVE", False)
    monkeypatch.setattr(windows, "ACTIVE", False)
    monkeypatch.setattr(doctor.audio, "resolve_sources", lambda source: [])
    doctor.run(managed_cfg)
    output = capsys.readouterr().out
    assert MODE_NOTICE in output
    assert "1 transcription models visible" in output
    assert "will use custom-fallback" in output
    assert "no API key" not in output
    assert len(requests) == 1
