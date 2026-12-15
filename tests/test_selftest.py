"""`tacheles selftest`: does this build work, as distinct from whether it is configured.

It exists because of a specific failure. The exe installed, the hotkey registered, the tray icon
appeared, and every dictation then failed because PortAudio could not load the DLL the onefile
build had extracted into %TEMP%. Nothing before the first dictation revealed it: `--version`
printed happily, and `doctor` exits non-zero for a missing API key, so its exit code said nothing
about the DLL.

So the thing worth testing here is the separation: a broken build must fail, an unconfigured one
must not.
"""

from __future__ import annotations

import pytest

from tacheles import selftest


def test_a_working_build_passes_with_no_configuration_at_all(monkeypatch):
    """No API key, no microphone, no desktop session — exactly a fresh install, and exactly a CI
    runner. If those made selftest fail it could not be the installer's decision procedure."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert selftest.run(quiet=True) == 0


def test_a_build_that_cannot_load_portaudio_fails(monkeypatch, on_windows):
    """The actual failure. A list of greps for "PortAudio V" in the smoke test would catch it;
    an exit code lets the installer act on it."""
    from tacheles import audio
    from tacheles.desktop import capture

    def refuse():
        raise audio.AudioError("cannot load library 'libportaudio64bit.dll': error 0x7e")

    monkeypatch.setattr(capture, "sounddevice", refuse)
    check = selftest._audio()
    assert check.ok is False
    assert check.required is True
    assert "0x7e" in check.detail
    assert selftest.run(quiet=True) == 1


def test_a_library_that_loads_but_will_not_answer_is_still_broken(monkeypatch, on_windows):
    from tacheles.desktop import capture

    class Mute:
        @staticmethod
        def get_portaudio_version():
            raise OSError("the dll is there and says nothing")

    monkeypatch.setattr(capture, "sounddevice", lambda: Mute)
    assert selftest._audio().ok is False


def test_a_build_missing_its_vocabulary_fails(monkeypatch):
    """PyInstaller can leave the bundled data behind and produce an exe that starts fine."""
    from tacheles import config as config_module
    from tacheles import correct

    monkeypatch.setattr(config_module, "list_profiles", lambda: {})
    monkeypatch.setattr(correct, "default_aliases", lambda: {})
    check = selftest._vocabulary()
    assert check.ok is False and check.required


def test_a_build_without_the_openai_package_fails(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "openai", None)
    check = selftest._client()
    assert check.ok is False and check.required


def test_an_unreachable_keychain_is_a_warning_not_a_failure(monkeypatch, on_windows):
    """A keychain that cannot be reached is a setup problem, not a broken build: the key can
    still come from the environment, and `doctor` is where that belongs."""
    from tacheles.windows import credentials

    # Patched on the module, not on STORE. `windows/credentials.py` binds `available =
    # STORE.available` at import, so patching the Store leaves the name selftest actually calls
    # pointing at the original. On Linux the test passed anyway — not because the stub worked,
    # but because the keyring backend genuinely is not importable there, which is the sort of
    # accident that only shows up on the runner where it matters.
    monkeypatch.setattr(credentials, "available", lambda: False)
    check = selftest._keychain()
    assert check.ok is False
    assert check.required is False

    # The audio check is stubbed because pretending to be Windows on this machine has no
    # PortAudio, which would fail for a reason this test is not about.
    monkeypatch.setattr(selftest, "_audio", lambda: selftest.Check("PortAudio", True, "faked"))
    assert selftest.run(quiet=True) == 0, "a warning must not fail the build check"


def test_a_broken_hotkey_in_the_config_fails(monkeypatch, on_windows):
    from tacheles import config as config_module

    cfg = config_module.load_config()
    cfg.data["hotkeys"] = {"toggle": "ctrl+alt+banana"}
    monkeypatch.setattr(config_module, "load_config", lambda path=None: cfg)
    check = selftest._hotkeys()
    assert check.ok is False
    assert "banana" in check.detail


def test_the_report_names_each_part(capsys):
    assert selftest.run() == 0
    out = capsys.readouterr().out
    for name in ("openai package", "vocabulary", "hotkeys"):
        assert name in out


def test_it_says_which_question_it_is_not_answering(monkeypatch, capsys, on_windows):
    """Conflating "this build is broken" with "you have not set it up" is what made the original
    failure invisible, so the output has to keep them apart."""
    from tacheles import audio
    from tacheles.desktop import capture

    monkeypatch.setattr(
        capture, "sounddevice", lambda: (_ for _ in ()).throw(audio.AudioError("nope"))
    )
    assert selftest.run() == 1
    out = capsys.readouterr().out
    assert "not a configuration" in out
    assert "doctor" in out


def test_quiet_says_nothing_and_answers_with_the_exit_code(capsys):
    assert selftest.run(quiet=True) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("platform_fixture", ["on_windows", "on_macos"])
def test_it_runs_on_every_platform(platform_fixture, request):
    """The installer runs it on Windows; CI runs it on all three. It must never raise."""
    request.getfixturevalue(platform_fixture)
    results = selftest.checks()
    assert results and all(isinstance(c.detail, str) for c in results)
