"""No display path may print a password or a token.

`docs/NETWORK.md` promises a proxy password is never printed. Three paths printed it anyway:

* `network.guide_lines` showed the proxy verbatim -- and the menu item writes that to
  `network-setup.txt`, so it landed on disk as well as on the terminal.
* `tacheles config show` dumped the whole config, including `[network] relay_token` in full.
* Both of those while `Settings.summary()` had redacted the same value correctly since it was
  written, which is the shape of this bug: the redaction existed and the newer paths did not use it.

So the rule is enforced here rather than remembered: every function that renders settings for a
person to read is walked with a proxy that has a password and a token that looks like one, and
neither may appear in what comes out.
"""

from __future__ import annotations

import json

import pytest

from tacheles import network
from tacheles.config import Config

PASSWORD = "hunter2-should-never-appear"
TOKEN = "tok-should-never-appear"
PROXY = f"http://erik:{PASSWORD}@proxy.corp:8080"


def cfg() -> Config:
    return Config(
        {
            "network": {"proxy": PROXY, "relay_token": TOKEN, "ca_bundle": ""},
            "openai": {"base_url": "https://relay.example.com/v1", "api_key": "sk-also-secret"},
            "audio": {"rate": 16000},
        },
        None,
    )


def _no_secrets(text: str, where: str) -> None:
    for secret in (PASSWORD, TOKEN, "sk-also-secret"):
        assert secret not in text, f"{where} printed {secret!r}"


# --------------------------------------------------------------------------- every display path


def test_the_network_guide_prints_no_password():
    _no_secrets("\n".join(network.guide_lines(cfg())), "guide_lines")


def test_the_brief_guide_prints_no_password():
    _no_secrets("\n".join(network.guide_lines(cfg(), brief=True)), "guide_lines(brief=True)")


def test_the_settings_summary_prints_no_password():
    _no_secrets("\n".join(network.settings(cfg()).summary()), "Settings.summary")


def test_the_file_the_menu_writes_has_no_password(tmp_path, monkeypatch):
    """The menu item writes the guide to disk and opens it, so a leak there outlives the terminal."""
    monkeypatch.setattr(network, "guide_path", lambda c: tmp_path / "network-setup.txt")
    # Only the opening step is replaced; patching subprocess for the whole process breaks anything
    # else that spawns something.
    monkeypatch.setattr(network, "open_with_text_handler", lambda path: None)
    worked, _detail = network.show_guide(cfg())
    assert worked
    _no_secrets((tmp_path / "network-setup.txt").read_text(encoding="utf-8"), "network-setup.txt")


def test_config_show_prints_no_secrets(capsys):
    """The worst of the three: it printed the relay token in full, which the documentation says is
    kept in the OS keychain."""
    from tacheles import cli

    args = type("Args", (), {"action": "show", "force": False})()
    cli.cmd_config(args, cfg())
    _no_secrets(capsys.readouterr().out, "tacheles config show")


# --------------------------------------------------------------------------- the redaction itself


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://user:pw@host:8080", "http://user:***@host:8080"),
        ("https://user:pw@host", "https://user:***@host"),
        ("http://host:8080", "http://host:8080"),
        ("http://user@host:8080", "http://user@host:8080"),
        ("", ""),
        ("not a url at all", "not a url at all"),
    ],
)
def test_the_userinfo_is_masked_and_the_rest_is_kept(url, expected):
    """The host and port have to survive: somebody reading this needs to recognise their proxy."""
    assert network.redact_url(url) == expected


def test_a_password_with_awkward_characters_is_still_masked():
    masked = network.redact_url("http://u:p%40ss:word@host:3128")
    assert "p%40ss" not in masked
    assert "host:3128" in masked


def test_redacting_a_config_keeps_everything_that_is_not_secret():
    """A redacted dump is only useful if it is still a dump."""
    redacted = network.redact_config(cfg().data)
    assert redacted["audio"]["rate"] == 16000
    assert redacted["network"]["ca_bundle"] == ""
    assert "proxy.corp:8080" in redacted["network"]["proxy"]
    _no_secrets(json.dumps(redacted), "redact_config")


def test_redacting_a_config_does_not_alter_the_original():
    """The same dict is handed to the rest of the program; masking it in place would send a
    redacted proxy to the proxy."""
    original = cfg().data
    network.redact_config(original)
    assert original["network"]["relay_token"] == TOKEN
    assert original["network"]["proxy"] == PROXY


@pytest.mark.parametrize("key", ["relay_token", "api_key", "password", "client_secret", "token"])
def test_anything_that_looks_like_a_credential_is_masked(key):
    """Named by shape rather than by list, so a setting added later is covered by default -- the
    alternative is remembering to add it, and this bug is what forgetting looks like."""
    redacted = network.redact_config({"section": {key: "the-value-itself"}})
    assert "the-value-itself" not in json.dumps(redacted)
