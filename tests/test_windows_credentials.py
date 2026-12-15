"""The API key on Windows: Credential Manager only, the environment first, never a file."""

import sys
import uuid

import pytest

from tacheles import cli, transcribe
from tacheles.config import load_config
from tacheles.windows import credentials
from tacheles.windows import setup as win_setup

KEY = "sk-proj-THISISNOTAREALKEYbutitislongenough1234"


def test_store_get_delete(fake_keyring):
    credentials.store_key(KEY)
    assert credentials.get_key() == KEY
    assert fake_keyring.store == {("tacheles", "openai"): KEY}
    assert credentials.delete_key() is True
    assert credentials.get_key() is None
    assert credentials.delete_key() is False


def test_replacing_leaves_exactly_one_key(fake_keyring):
    credentials.store_key("sk-old-key-000000000000000000000")
    credentials.store_key(KEY)
    assert list(fake_keyring.store.values()) == [KEY]


def test_the_key_stays_on_this_machine(fake_keyring, monkeypatch):
    seen = []
    real_init = fake_keyring.__init__

    def spy(self):
        real_init(self)
        seen.append(self)

    monkeypatch.setattr(fake_keyring, "__init__", spy)
    credentials.store_key(KEY)
    assert seen[-1].persist == "local machine"


def test_environment_wins_over_credential_manager(fake_keyring, monkeypatch):
    credentials.store_key(KEY)
    assert transcribe.find_api_key(load_config()) == (KEY, "Windows Credential Manager")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-the-environment-000000000")
    assert transcribe.find_api_key(load_config())[1] == "environment"


def test_missing_key_points_at_setup(fake_keyring):
    with pytest.raises(transcribe.MissingCredentials, match="tacheles setup"):
        transcribe.get_client(load_config())


def _answers(*values):
    it = iter(values)
    return lambda prompt="": next(it)


def test_setup_checks_then_stores_and_never_prints_the_key(fake_keyring, capsys):
    checked = []

    def verify(cfg, key):
        checked.append(key)
        return "ok", "works, 4 transcription models available"

    rc = win_setup.run(load_config(), start=False, ask=_answers(f"  {KEY}  "), verify=verify)
    assert rc == 0
    assert checked == [KEY] and credentials.get_key() == KEY
    out = capsys.readouterr()
    assert KEY not in out.out + out.err
    assert "Ctrl+Alt+Space" in out.out
    assert not transcribe.env_file().exists()  # never a plain file


def test_a_rejected_key_is_not_stored(fake_keyring):
    rc = win_setup.run(
        load_config(),
        start=False,
        ask=_answers("sk-bad-1", "sk-bad-2", "sk-bad-3"),
        verify=lambda cfg, key: ("rejected", "OpenAI rejected this key."),
    )
    assert rc == 1 and credentials.get_key() is None


def test_offline_the_key_is_stored_only_when_asked(fake_keyring):
    offline = lambda cfg, key: ("unreachable", "Could not reach api.openai.com.")  # noqa: E731
    rc = win_setup.run(
        load_config(), start=False, ask=_answers(KEY), confirm=_answers("n"), verify=offline
    )
    assert rc == 1 and credentials.get_key() is None
    rc = win_setup.run(
        load_config(), start=False, ask=_answers(KEY), confirm=_answers("y"), verify=offline
    )
    assert rc == 0 and credentials.get_key() == KEY


def test_a_working_stored_key_is_not_asked_for_again(fake_keyring):
    credentials.store_key(KEY)

    def never(prompt=""):
        raise AssertionError("must not prompt")

    rc = win_setup.run(load_config(), start=False, ask=never, verify=lambda c, k: ("ok", "works"))
    assert rc == 0


def test_with_the_environment_set_nothing_is_stored(fake_keyring, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)

    def never(prompt=""):
        raise AssertionError("must not prompt")

    rc = win_setup.run(load_config(), start=False, ask=never, verify=lambda c, k: ("ok", "works"))
    assert rc == 0 and fake_keyring.store == {}


def test_setup_starts_the_background_app(fake_keyring, monkeypatch):
    from tacheles.windows import agent

    started = []
    monkeypatch.setattr(agent, "run", lambda cfg, foreground=False: started.append(foreground) or 0)
    credentials.store_key(KEY)
    assert win_setup.run(load_config(), verify=lambda c, k: ("ok", "works")) == 0
    assert started == [False]


def test_verify_tells_a_rejected_key_from_a_restricted_one(monkeypatch):
    import openai

    def fails_with(cls):
        # The SDK's errors want an HTTP response to build; the check only looks at the class.
        def models(client):
            raise transcribe.TranscribeError("Could not list models") from cls.__new__(cls)

        return models

    monkeypatch.setattr(transcribe, "transcription_models", fails_with(openai.AuthenticationError))
    assert win_setup.verify_key(load_config(), KEY)[0] == "rejected"
    monkeypatch.setattr(
        transcribe, "transcription_models", fails_with(openai.PermissionDeniedError)
    )
    assert win_setup.verify_key(load_config(), KEY)[0] == "ok"
    monkeypatch.setattr(transcribe, "transcription_models", fails_with(openai.APIConnectionError))
    status, detail = win_setup.verify_key(load_config(), KEY)
    assert status == "unreachable" and "HTTPS_PROXY" in detail


def test_auth_never_writes_a_file_on_windows(fake_keyring):
    assert cli.main(["auth", "login", "--store", "file", "--key", KEY]) == 1
    assert not transcribe.env_file().exists()


def test_auth_logout_clears_credential_manager(fake_keyring, capsys):
    credentials.store_key(KEY)
    assert cli.main(["auth", "logout"]) == 0
    assert credentials.get_key() is None
    assert "Windows Credential Manager" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform != "win32", reason="the real Windows Credential Manager")
def test_real_credential_manager_round_trip(monkeypatch):
    monkeypatch.setattr(credentials, "SERVICE", f"tacheles-test-{uuid.uuid4().hex[:8]}")
    try:
        credentials.store_key(KEY)
        assert credentials.get_key() == KEY
    finally:
        assert credentials.delete_key() is True
    assert credentials.get_key() is None
