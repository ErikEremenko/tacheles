import sys

import pytest

# These exercise the Linux recorder, clipboard tools and POSIX file modes. On Windows the same
# seams are covered by test_windows_*.py, which run on both systems with the devices faked.
if sys.platform == "win32":
    collect_ignore = [
        "test_audio.py",
        "test_keep.py",
        "test_output.py",
        "test_session_history.py",
    ]


@pytest.fixture(autouse=True)
def isolated_xdg(tmp_path, monkeypatch):
    """Point every XDG directory at a tmpdir so tests never touch the real config."""
    for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
        d = tmp_path / var.lower()
        d.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(var, str(d))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    yield tmp_path


def _has_english_dictionary() -> bool:
    """Whether this machine can tell a real English word from a mistranscription."""
    import shutil

    from tacheles import correct

    return bool(shutil.which("hunspell") and "en" in correct.available_dictionaries()) or bool(
        correct.english_words()
    )


@pytest.fixture
def needs_english_dictionary():
    """Skip tests whose outcome depends on a spell checker being installed.

    Without one, every word looks unrecognised, so a correction that should only be suggested
    is applied instead. That is correct behaviour for an unverifiable environment, but it means
    these assertions describe the host as much as the code.
    """
    if not _has_english_dictionary():
        pytest.skip("no English dictionary on this machine")


@pytest.fixture
def needs_dictionaries():
    """Skip when German or Russian dictionaries are missing.

    The corrector will not auto-apply anything if a declared language cannot be verified, which
    is deliberate, so a multilingual assertion on a machine with English only is testing the
    machine rather than the code.
    """
    from tacheles import correct

    have = correct.available_dictionaries()
    missing = [lang for lang in ("en", "de", "ru") if lang not in have]
    if missing:
        pytest.skip(f"no dictionary for: {', '.join(missing)}")


@pytest.fixture
def on_windows(monkeypatch):
    """Take the Windows code paths, whatever this machine is."""
    from tacheles import windows
    from tacheles.windows import audio as win_audio

    monkeypatch.setattr(windows, "ACTIVE", True)
    monkeypatch.setattr(win_audio, "_last_refresh", 0.0)
    win_audio._ACTIVE.clear()
    yield
    for cap in list(win_audio._ACTIVE.values()):
        cap.close()
    win_audio._ACTIVE.clear()


@pytest.fixture
def fake_portaudio(monkeypatch, on_windows):
    """A laptop: a built-in microphone array, Bluetooth earbuds that are the system default and
    deliver only zeros, and a Stereo Mix loopback. MME names cut at 31 characters, as Windows
    does, with the full names on WASAPI."""
    from winfakes import FakePortAudio

    builtin_full = "Microphone Array (Intel® Smart Sound Technology for Digital Microphones)"
    earbuds = "Headset (FreeBuds Hands-Free)"
    pa = FakePortAudio(
        mme_inputs=[earbuds, builtin_full[:31], "Stereo Mix (Realtek(R) Audio)"],
        wasapi_inputs=[earbuds, builtin_full],
        wasapi_default=earbuds,
        levels={earbuds: 0, builtin_full[:31]: 1200, "Stereo Mix (Realtek(R) Audio)": 900},
    )
    pa.builtin = builtin_full[:31]
    pa.earbuds = earbuds
    monkeypatch.setitem(sys.modules, "sounddevice", pa)
    return pa


@pytest.fixture
def fake_keyring(monkeypatch, on_windows):
    from winfakes import FakeVault, keyring_modules

    for name, module in keyring_modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    FakeVault.store = {}
    return FakeVault
