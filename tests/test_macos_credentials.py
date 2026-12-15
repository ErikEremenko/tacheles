"""The API key in the login Keychain, with keyring faked."""

from tacheles import transcribe
from tacheles.config import load_config
from tacheles.macos import credentials


def test_store_read_and_delete(fake_keychain):
    assert credentials.available() is True
    assert credentials.get_key() is None
    credentials.store_key("sk-test-abcd")
    assert credentials.get_key() == "sk-test-abcd"
    assert credentials.delete_key() is True
    assert credentials.get_key() is None
    assert credentials.delete_key() is False


def test_replacing_a_key_leaves_exactly_one(fake_keychain):
    """keyring parks the old entry under a second name before writing, which would strand it."""
    credentials.store_key("sk-old")
    credentials.store_key("sk-new")
    assert credentials.get_key() == "sk-new"
    assert len(fake_keychain.store) == 1


def test_transcribe_finds_the_key_and_names_the_keychain(fake_keychain):
    credentials.store_key("sk-from-keychain")
    key, origin = transcribe.find_api_key(load_config())
    assert key == "sk-from-keychain"
    assert origin == credentials.LABEL


def test_the_environment_still_wins(fake_keychain, monkeypatch):
    credentials.store_key("sk-stored")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-env")
    key, origin = transcribe.find_api_key(load_config())
    assert key == "sk-from-env" and origin == "environment"


def test_store_key_in_keyring_goes_to_the_keychain(fake_keychain):
    assert transcribe.store_key_in_keyring("sk-via-seam") is True
    assert credentials.get_key() == "sk-via-seam"


def test_a_keychain_that_cannot_be_reached_is_not_a_crash(on_macos, monkeypatch):
    """No keyring installed at all: "no key here", exactly as on Linux without secret-tool."""
    import sys

    monkeypatch.setitem(sys.modules, "keyring.backends.macOS", None)
    assert credentials.get_key() is None
    assert credentials.available() is False
    assert credentials.delete_key() is False


def test_the_error_names_the_keychain_so_it_can_be_found(on_macos, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "keyring.backends.macOS", None)
    try:
        credentials.store_key("sk-x")
    except credentials.CredentialError as exc:
        assert "Keychain" in str(exc)
    else:
        raise AssertionError("storing into a missing keychain should have raised")
