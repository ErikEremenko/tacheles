"""Proxy and certificate settings: where they come from, and what they say when they fail."""

from argparse import Namespace
from contextlib import contextmanager

import httpx2
import openai
import pytest

from tacheles import cli, network, transcribe
from tacheles.config import load_config


@pytest.fixture
def clean_env(monkeypatch):
    for var in network.PROXY_VARS + network.CA_VARS:
        monkeypatch.delenv(var, raising=False)


def test_a_machine_that_needs_nothing_gets_nothing(clean_env):
    """The SDK's own client is left in place, which is what nearly every machine wants."""
    cfg = load_config()
    resolved = network.settings(cfg)
    assert not resolved.configured
    assert network.http_client(cfg, 10.0) is None
    assert transcribe._transport(cfg, 10.0) == {}


def test_the_config_is_read(clean_env):
    cfg = load_config()
    cfg.data["network"] = {"proxy": "http://proxy.corp:8080", "ca_bundle": "", "verify_tls": True}
    resolved = network.settings(cfg)
    assert resolved.proxy == "http://proxy.corp:8080"
    assert resolved.proxy_origin == "[network] proxy"
    assert network.http_client(cfg, 10.0) is not None


def test_the_environment_is_read_when_the_config_is_empty(clean_env, monkeypatch):
    """A machine already set up for a proxy should need no new configuration."""
    monkeypatch.setenv("HTTPS_PROXY", "http://from-env:3128")
    resolved = network.settings(load_config())
    assert resolved.proxy == "http://from-env:3128"
    assert resolved.proxy_origin == "$HTTPS_PROXY"


def test_the_config_wins_over_the_environment(clean_env, monkeypatch):
    """Because it is the only one the background app can rely on seeing."""
    monkeypatch.setenv("HTTPS_PROXY", "http://from-env:3128")
    cfg = load_config()
    cfg.data["network"] = {"proxy": "http://from-config:8080"}
    assert network.settings(cfg).proxy == "http://from-config:8080"


def test_a_ca_bundle_that_is_not_there_is_ignored(clean_env, tmp_path):
    """Handing httpx a path that does not exist fails every request, which is worse than none."""
    cfg = load_config()
    cfg.data["network"] = {"ca_bundle": str(tmp_path / "nope.pem")}
    assert network.settings(cfg).ca_bundle == ""

    real = tmp_path / "corp-root.pem"
    real.write_text("-----BEGIN CERTIFICATE-----\n")
    cfg.data["network"] = {"ca_bundle": str(real)}
    assert network.settings(cfg).ca_bundle == str(real)


def test_a_proxy_password_is_never_printed(clean_env):
    cfg = load_config()
    cfg.data["network"] = {"proxy": "http://erik:hunter2@proxy.corp:8080"}
    summary = " ".join(network.settings(cfg).summary())
    assert "hunter2" not in summary
    assert "erik:***@proxy.corp:8080" in summary


def test_export_only_passes_on_what_the_config_knows(clean_env, monkeypatch):
    """A variable already in the environment is inherited anyway; re-exporting it is noise."""
    cfg = load_config()
    cfg.data["network"] = {"proxy": "http://proxy.corp:8080"}
    exported = network.export(cfg)
    assert exported["HTTPS_PROXY"] == "http://proxy.corp:8080"
    assert exported["https_proxy"] == "http://proxy.corp:8080"
    # Loopback is excluded whatever else is: a local backend the agent starts inherits these.
    assert "127.0.0.1" in exported["NO_PROXY"]
    assert "localhost" in exported["no_proxy"]
    monkeypatch.setenv("HTTPS_PROXY", "http://from-env:3128")
    assert network.export(load_config()) == {}


def test_export_keeps_the_exclusions_the_machine_already_had(clean_env, monkeypatch):
    monkeypatch.setenv("NO_PROXY", ".internal.example,10.0.0.5")
    cfg = load_config()
    cfg.data["network"] = {"proxy": "http://proxy.corp:8080"}
    no_proxy = network.export(cfg)["NO_PROXY"].split(",")
    assert "internal.example" in no_proxy
    assert "10.0.0.5" in no_proxy
    assert "127.0.0.1" in no_proxy


def test_apply_puts_the_config_into_this_process(clean_env, monkeypatch):
    """What the agent does at startup, because launchd and Explorer hand it no proxy."""
    cfg = load_config()
    cfg.data["network"] = {"proxy": "http://proxy.corp:8080"}
    network.apply(cfg)
    import os

    assert os.environ["HTTPS_PROXY"] == "http://proxy.corp:8080"


def test_turning_verification_off_is_reported_as_such(clean_env):
    cfg = load_config()
    cfg.data["network"] = {"verify_tls": False}
    resolved = network.settings(cfg)
    assert resolved.configured and not resolved.verify
    assert "certificate checks are OFF" in " ".join(resolved.summary())


# --------------------------------------------------------------------------- diagnosis


def test_a_certificate_error_points_at_the_ca_bundle(clean_env):
    cfg = load_config()
    advice = network.diagnose(
        Exception("certificate verify failed: unable to get local issuer"), cfg
    )
    assert "ca_bundle" in advice and "inspects HTTPS" in advice


def test_a_certificate_error_with_a_bundle_already_set_says_so(clean_env, tmp_path):
    real = tmp_path / "corp.pem"
    real.write_text("x")
    cfg = load_config()
    cfg.data["network"] = {"ca_bundle": str(real)}
    advice = network.diagnose(Exception("SSL: CERTIFICATE_VERIFY_FAILED"), cfg)
    assert "right root certificate" in advice


def test_a_connection_error_behind_a_proxy_blames_the_proxy(clean_env):
    cfg = load_config()
    cfg.data["network"] = {"proxy": "http://erik:hunter2@proxy.corp:8080"}
    advice = network.diagnose(Exception("Connection error"), cfg)
    assert "proxy at" in advice
    assert "hunter2" not in advice


def test_a_connection_error_with_no_proxy_suggests_setting_one(clean_env):
    advice = network.diagnose(Exception("Connection error"), load_config())
    assert "[network] proxy" in advice
    # And says why the obvious thing people try does not work for the hotkey.
    assert "does not reach the background" in advice


# --------------------------------------------------------------------------- layers


def test_the_host_comes_from_base_url_when_one_is_set():
    cfg = load_config()
    assert network.api_host(cfg) == ("api.openai.com", 443)
    cfg.data["openai"] = {**cfg.openai, "base_url": "https://relay.example.com:8443/v1"}
    assert network.api_host(cfg) == ("relay.example.com", 8443)
    cfg.data["openai"] = {**cfg.openai, "base_url": "http://192.168.1.5/v1"}
    assert network.api_host(cfg) == ("192.168.1.5", 80)


def test_a_name_that_does_not_resolve_is_reported_not_raised(monkeypatch):
    import socket

    def missing(*_args):
        raise socket.gaierror(socket.EAI_NONAME, "name does not resolve")

    monkeypatch.setattr(socket, "getaddrinfo", missing)
    ok, detail = network.resolve_host("tacheles-does-not-exist.invalid")
    assert ok is False and detail


def test_localhost_resolves():
    ok, detail = network.resolve_host("localhost")
    assert ok is True and detail


def test_a_port_that_is_not_listening_is_not_reachable():
    """Only that, deliberately: whether a closed local port is refused or silently dropped is
    the operating system's choice, and Windows drops where Linux and macOS refuse."""
    ok, detail = network.connect("127.0.0.1", 9, timeout=1.0)
    assert ok is False and detail


@pytest.fixture
def relay_check(clean_env, no_keyring, monkeypatch):
    cfg = load_config()
    cfg.openai["base_url"] = "https://relay.example.com/v1"
    cfg.data["network"]["relay_token"] = "mock-relay-token"
    monkeypatch.delenv("TACHELES_RELAY_TOKEN", raising=False)
    monkeypatch.setattr(network, "resolve_host", lambda host: (True, "192.0.2.1"))
    monkeypatch.setattr(network, "connect", lambda host, port: (True, "1 ms"))
    return cfg, Namespace(
        set_proxy=None, set_ca=None, set_relay=None, set_relay_token=None, guide=False
    )


@contextmanager
def mock_api(cfg, monkeypatch, reply):
    with openai.OpenAI(
        api_key="mock-key",
        default_headers=network.relay_headers(cfg),
        max_retries=0,
        base_url=cfg.openai["base_url"],
        http_client=httpx2.Client(transport=httpx2.MockTransport(reply)),
    ) as client:
        monkeypatch.setattr(transcribe, "get_client", lambda cfg: client)
        yield client


@pytest.mark.parametrize(
    ("status", "reply", "headers", "origin", "message"),
    [
        (
            401,
            {"error": {"type": "relay_error", "message": "Unknown relay token."}},
            {"server": "cloudflare", "openai-processing-ms": "25"},
            " from your relay",
            "Unknown relay token.",
        ),
        (
            401,
            {"error": {"type": "invalid_request_error", "message": "Incorrect API key."}},
            {"x-request-id": "req_0123456789abcdef0123456789abcdef"},
            " from OpenAI",
            "Incorrect API key.",
        ),
        (
            429,
            {"error": {"type": "rate_limit_error", "message": "Rate limit reached."}},
            {"openai-processing-ms": "25"},
            " from OpenAI",
            "Rate limit reached.",
        ),
        (
            401,
            {"error": {"type": "invalid_request_error", "message": "Incorrect API key."}},
            {"x-request-id": "some-endpoint-id"},
            " — something between",
            "Incorrect API key.",
        ),
        (
            422,
            {"detail": [{"loc": ["body", "model"], "msg": "Field required."}]},
            {},
            " — something between",
            "Field required.",
        ),
        (
            403,
            "Access denied. Sent mock-key, mock-relay-token and mock-proxy-secret.",
            {"server": "some-proxy", "openai-processing-ms": "25"},
            " — something between",
            "Access denied. Sent ***, *** and ***.",
        ),
    ],
)
def test_network_reports_who_answered(
    relay_check, monkeypatch, capsys, status, reply, headers, origin, message
):
    cfg, args = relay_check
    cfg.data["network"]["proxy"] = "http://user:mock-proxy-secret@proxy.example.com"
    body = {"text": reply} if isinstance(reply, str) else {"json": reply}

    def reject(request):
        return httpx2.Response(status, headers=headers, **body)

    with mock_api(cfg, monkeypatch, reject):
        assert cli.cmd_network(args, cfg) == 1
    out = capsys.readouterr().out
    assert f"HTTP {status}{origin}" in out and message in out
    if origin == " — something between":
        assert (
            "something between this machine and relay.example.com answered "
            "(could be a company proxy or filter, or the endpoint itself)"
        ) in out
    if server := headers.get("server"):
        assert server in out
    assert all(value not in out for value in ("mock-key", "mock-relay-token", "mock-proxy-secret"))


@pytest.mark.parametrize(
    "base_url",
    [
        "https://compatible.example.com:8443/v1",
        "https://api.openai.com/v1",
    ],
)
def test_network_requires_response_evidence_for_openai(relay_check, monkeypatch, capsys, base_url):
    cfg, args = relay_check
    cfg.openai["base_url"] = base_url
    cfg.data["network"]["relay_token"] = ""

    def reject(request):
        return httpx2.Response(
            401, json={"error": {"type": "invalid_request_error", "message": "Invalid API key."}}
        )

    with mock_api(cfg, monkeypatch, reject):
        assert cli.cmd_network(args, cfg) == 1
    out = capsys.readouterr().out
    host, _ = network.api_host(cfg)
    assert f"HTTP 401 — something between this machine and {host} answered" in out
    assert 'Response said "Invalid API key."' in out


def test_network_redacts_credentials_echoed_in_a_response(relay_check, monkeypatch, capsys):
    cfg, args = relay_check
    body = {"error": {"type": "relay_error", "message": "Rejected mock-key and mock-relay-token."}}

    def reject(request):
        return httpx2.Response(401, headers={"server": "relay mock-relay-token"}, json=body)

    with mock_api(cfg, monkeypatch, reject):
        assert cli.cmd_network(args, cfg) == 1
    out = capsys.readouterr().out
    assert "Rejected *** and ***." in out
    assert "mock-key" not in out and "mock-relay-token" not in out


@pytest.mark.parametrize(
    ("relay", "proxy", "warns"),
    [
        ("https://relay.example.com/v1", "https://RELAY.example.com:8443", False),
        ("https://relay.example.com/v1", "https://RELAY.example.com:443", True),
        ("https://relay.example.com:8443/v1", "https://relay.example.com:8443", True),
        ("http://relay.example.com:80/v1", "http://relay.example.com", True),
        ("https://relay.example.com/v1", "http://relay.example.com", False),
    ],
)
def test_network_proxy_hint_compares_host_and_effective_port(
    relay_check, monkeypatch, capsys, relay, proxy, warns
):
    cfg, args = relay_check
    cfg.openai["base_url"] = relay
    cfg.data["network"]["proxy"] = proxy
    monkeypatch.setattr(network, "resolve_host", lambda host: (False, "no DNS"))
    assert cli.cmd_network(args, cfg) == 1
    out = capsys.readouterr().out
    assert ("possible misconfiguration" in out) == warns
    assert ('tacheles network --set-proxy ""' in out) == warns


def test_network_and_desktop_doctor_name_the_endpoint_on_connection_error(
    relay_check, monkeypatch, capsys
):
    from tacheles.desktop import doctor

    cfg, args = relay_check

    def offline(request):
        raise httpx2.ConnectError("mock connection error", request=request)

    with mock_api(cfg, monkeypatch, offline):
        assert cli.cmd_network(args, cfg) == 1
        lines, problems, _ = doctor.transcription_section(cfg, "mock-key")
    assert problems == 1
    for report in (capsys.readouterr().out, "\n".join(lines)):
        assert "could not reach relay.example.com" in report.lower()
        assert "api.openai.com" not in report


def test_a_refusal_and_a_drop_are_reported_differently(monkeypatch):
    """The distinction is what makes the report useful: a refusal is usually a proxy expecting
    to be used, a silent drop is usually a filter deciding you may not go there. Tested against
    the two exceptions rather than a real socket, which answers differently per platform."""
    import socket

    def refuse(*args, **kwargs):
        raise OSError(111, "Connection refused")

    monkeypatch.setattr(socket, "create_connection", refuse)
    ok, detail = network.connect("example.invalid", 443, timeout=1.0)
    assert ok is False
    assert "Connection refused" in detail
    assert "dropped" not in detail

    def drop(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(socket, "create_connection", drop)
    ok, detail = network.connect("example.invalid", 443, timeout=1.0)
    assert ok is False
    assert "dropped" in detail


# --------------------------------------------------------------------------- a relay


@pytest.fixture
def no_keyring(monkeypatch):
    """No OS keychain, so the config file is the only place a relay token can come from."""
    monkeypatch.setattr(network, "relay_token_from_keyring", lambda: None)


def test_a_relay_token_is_sent_as_its_own_header(clean_env, no_keyring):
    """Never in Authorization: that carries the user's own OpenAI key, which a relay forwards."""
    cfg = load_config()
    cfg.data["network"] = {"relay_token": "tacheles_abc"}
    assert network.relay_headers(cfg) == {"X-Relay-Token": "tacheles_abc"}
    assert transcribe._transport(cfg, 10.0)["default_headers"] == {"X-Relay-Token": "tacheles_abc"}


def test_no_relay_token_means_no_extra_header(clean_env, no_keyring):
    assert network.relay_headers(load_config()) == {}
    assert "default_headers" not in transcribe._transport(load_config(), 10.0)


def test_the_keychain_is_preferred_over_the_config_file(clean_env, monkeypatch):
    cfg = load_config()
    cfg.data["network"] = {"relay_token": "from-config"}
    monkeypatch.setattr(network, "relay_token_from_keyring", lambda: "from-keychain")
    resolved = network.settings(cfg)
    assert resolved.relay_token == "from-keychain"
    assert resolved.relay_origin == "the OS keychain"


def test_the_environment_beats_even_the_keychain(clean_env, monkeypatch):
    monkeypatch.setattr(network, "relay_token_from_keyring", lambda: "from-keychain")
    monkeypatch.setenv("TACHELES_RELAY_TOKEN", "from-env")
    assert network.settings(load_config()).relay_token == "from-env"


def test_the_relay_token_is_never_printed(clean_env, no_keyring):
    cfg = load_config()
    cfg.data["network"] = {"relay_token": "tacheles_secret_value"}
    summary = " ".join(network.settings(cfg).summary())
    assert "tacheles_secret_value" not in summary
    assert "relay token set" in summary


def test_using_relay_is_about_where_requests_go(clean_env, no_keyring):
    cfg = load_config()
    assert network.using_relay(cfg) is False
    cfg.data["openai"] = {**cfg.openai, "base_url": "https://relay.example.com/v1"}
    assert network.using_relay(cfg) is True
    # A base_url that is still OpenAI is not a relay, however it is spelled.
    cfg.data["openai"] = {**cfg.openai, "base_url": "https://api.openai.com/v1"}
    assert network.using_relay(cfg) is False


def test_the_endpoint_line_says_whether_a_token_is_set(clean_env, no_keyring):
    cfg = load_config()
    assert "OpenAI directly" in network.endpoint_line(cfg)
    cfg.data["openai"] = {**cfg.openai, "base_url": "https://relay.example.com/v1"}
    assert "no access token set" in network.endpoint_line(cfg)
    cfg.data["network"] = {"relay_token": "t"}
    assert "with an access token" in network.endpoint_line(cfg)


def test_a_401_from_a_relay_is_diagnosed_differently_from_one_from_openai(clean_env, no_keyring):
    """The same status means two different fixes depending on which one answered."""
    cfg = load_config()
    cfg.data["openai"] = {**cfg.openai, "base_url": "https://relay.example.com/v1"}

    # No token set: the relay is the thing refusing.
    advice = network.diagnose(Exception("Error code: 401 - unauthorized"), cfg)
    assert "--set-relay-token" in advice

    # A token is set, so what was refused is the key behind it.
    cfg.data["network"] = {"relay_token": "tacheles_abc"}
    advice = network.diagnose(Exception("Error code: 401 - unauthorized"), cfg)
    assert "auth status" in advice
    assert "forwards yours" in advice


def test_a_401_without_a_relay_is_left_to_the_normal_path(clean_env, no_keyring):
    advice = network.diagnose(Exception("Error code: 401"), load_config())
    assert "--set-relay-token" not in advice
