"""The in-app explanation of the three network settings.

Erik configured a relay once and could not remember how the second time, which is a fair complaint:
`--set-proxy`, `--set-ca` and `--set-relay` sound alike, do entirely different things, and nothing
in the tool said which was which or what was currently set.

The one hard rule here is that the relay token is never printed. Whether a token is stored is
useful; the value is not, and a token on a terminal ends up in a scrollback buffer and in any screen
recording made of it.
"""

from __future__ import annotations

import pytest

from tacheles import cli, network
from tacheles.config import Config

SECRET = "relay-token-that-must-never-be-printed"


def cfg(**sections) -> Config:
    return Config({"network": sections.pop("net", {}), **sections}, None)


def guide(config: Config) -> str:
    """The guide as one whitespace-normalised string.

    Collapsed because a phrase that wraps across two lines is still the same phrase, and a test
    that breaks when a sentence is rewrapped is testing the line width rather than the words.
    """
    return " ".join(" ".join(network.guide_lines(config)).split())


# --------------------------------------------------------------------------- the secret


def test_the_relay_token_is_never_printed(monkeypatch):
    """The rule this file exists for."""
    monkeypatch.setattr(network, "relay_token_from_keyring", lambda: SECRET)
    text = guide(cfg(net={}, openai={"base_url": "https://relay.example.com/v1"}))
    assert SECRET not in text
    assert "a token is stored" in text


def test_a_token_in_the_config_file_is_not_printed_either():
    text = guide(cfg(net={"relay_token": SECRET}, openai={"base_url": "https://r.example/v1"}))
    assert SECRET not in text


def test_a_token_in_the_environment_is_not_printed_either(monkeypatch):
    monkeypatch.setenv("TACHELES_RELAY_TOKEN", SECRET)
    text = guide(cfg(net={}, openai={"base_url": "https://r.example/v1"}))
    assert SECRET not in text


def test_environment_endpoint_credentials_are_omitted_from_both_guides(
    monkeypatch, tmp_path, capsys
):
    endpoint = "https://[2001:db8::1]:8443"
    monkeypatch.setenv(
        "OPENAI_BASE_URL",
        "https://mock-user:mock-password@[2001:db8::1]:8443/mock-path?key=mock-query#mock-fragment",
    )
    guide_file = tmp_path / "network-setup.txt"
    monkeypatch.setattr(network, "guide_path", lambda _: guide_file)
    monkeypatch.setattr(network, "open_with_text_handler", lambda _: None)
    monkeypatch.setattr(network, "relay_token_from_keyring", lambda: None)
    monkeypatch.delenv("TACHELES_RELAY_TOKEN", raising=False)

    assert cli.main(["network", "--guide"]) == 0
    terminal = capsys.readouterr().out
    assert cli.main(["network", "--guide", "--show"]) == 0

    for output in (terminal, guide_file.read_text(encoding="utf-8")):
        assert f"now: {endpoint} (no token stored)" in output
        for component in ("mock-user", "mock-password", "mock-path", "mock-query", "mock-fragment"):
            assert component not in output


def test_no_token_says_so_plainly(monkeypatch):
    monkeypatch.setattr(network, "relay_token_from_keyring", lambda: "")
    monkeypatch.delenv("TACHELES_RELAY_TOKEN", raising=False)
    text = guide(cfg(net={}, openai={"base_url": "https://relay.example.com/v1"}))
    assert "no token stored" in text


# --------------------------------------------------------------------------- what it explains


@pytest.mark.parametrize("command", ["--set-proxy", "--set-ca", "--set-relay"])
def test_every_setting_has_its_command(command):
    """Somebody reading this has a symptom, not a vocabulary. Each option has to arrive with the
    line they can paste."""
    assert command in guide(cfg(net={}))


@pytest.mark.parametrize(
    "symptom",
    [
        "certificate verify failed",
        "name does not resolve",
        "connection refused",
        "403",
    ],
)
def test_the_errors_people_actually_see_are_named(symptom):
    assert symptom in guide(cfg(net={}))


def test_the_relay_is_explained_as_holding_no_key():
    """The question anyone sensibly asks before pointing a dictation tool at a third endpoint."""
    text = guide(cfg(net={}))
    assert "holds no key of its own" in text
    assert "billing stay yours" in text


# --------------------------------------------------------------------------- current state


def test_an_unset_setting_says_not_set():
    text = guide(cfg(net={}))
    assert text.count("now: not set") >= 2


def test_a_configured_proxy_is_shown_with_where_it_came_from():
    text = guide(cfg(net={"proxy": "http://proxy.corp:8080"}))
    assert "http://proxy.corp:8080" in text
    assert "[network] proxy" in text


@pytest.mark.parametrize("port", ["not-a-port", "65536"])
def test_an_invalid_proxy_port_does_not_break_the_guide(port, monkeypatch, capsys):
    proxy = f"https://relay.example.com:{port}"
    monkeypatch.setenv("OPENAI_BASE_URL", "https://relay.example.com:8443/v1")
    assert cli.main(["network", "--set-proxy", proxy]) == 0
    capsys.readouterr()

    assert cli.main(["network", "--guide"]) == 0
    out = capsys.readouterr().out
    assert f"now: {proxy} (from [network] proxy)" in out
    assert "possible misconfiguration" not in out
    assert "now: https://relay.example.com:8443 (" in out


def test_a_proxy_from_the_environment_is_shown_as_such(monkeypatch):
    """Worth distinguishing: an environment proxy is inherited by a terminal and not by a
    LaunchAgent, which is the trap that started the whole network story."""
    monkeypatch.setenv("HTTPS_PROXY", "http://env.proxy:3128")
    text = guide(cfg(net={}))
    assert "http://env.proxy:3128" in text
    assert "HTTPS_PROXY" in text


def test_a_configured_ca_bundle_is_shown(tmp_path):
    bundle = tmp_path / "corp.pem"
    bundle.write_text("-----BEGIN CERTIFICATE-----\n", encoding="utf-8")
    assert str(bundle) in guide(cfg(net={"ca_bundle": str(bundle)}))


def test_no_relay_says_it_talks_to_openai_directly():
    assert "api.openai.com directly" in guide(cfg(net={}))


def test_the_brief_form_leaves_out_the_troubleshooting():
    """Printed above the live checks, where the error list would repeat what the checks are about
    to say for real."""
    full = network.guide_lines(cfg(net={}), brief=False)
    brief = network.guide_lines(cfg(net={}), brief=True)
    assert len(brief) < len(full)
    assert "--set-relay" in "\n".join(brief), "the commands must survive the short form"
    assert "certificate verify failed" not in "\n".join(brief)
