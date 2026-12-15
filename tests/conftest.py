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
    """Take the Windows code paths, whatever this machine is.

    config.DEFAULTS gets the Windows table merged in too, for the reason on_macos explains:
    ACTIVE is flipped after config.py has already chosen a platform's defaults.
    """
    from tacheles import config as config_module
    from tacheles import windows
    from tacheles.desktop import capture

    monkeypatch.setattr(windows, "ACTIVE", True)
    monkeypatch.setattr(
        config_module,
        "DEFAULTS",
        config_module._deep_merge(config_module.DEFAULTS, config_module.WINDOWS_DEFAULTS),
    )
    monkeypatch.setattr(capture, "_last_refresh", 0.0)
    capture._ACTIVE.clear()
    yield
    for cap in list(capture._ACTIVE.values()):
        cap.close()
    capture._ACTIVE.clear()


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
def on_macos(monkeypatch):
    """Take the macOS code paths, whatever this machine is.

    config.DEFAULTS gets the macOS table merged in as well. On a Mac that happens at import,
    because macos.ACTIVE is already true then; here ACTIVE is flipped afterwards, so without
    this a test would read Linux's defaults and quietly assert the wrong platform's behaviour.
    """
    from tacheles import config as config_module
    from tacheles import macos
    from tacheles.desktop import capture

    monkeypatch.setattr(macos, "ACTIVE", True)
    monkeypatch.setattr(
        config_module,
        "DEFAULTS",
        config_module._deep_merge(config_module.DEFAULTS, config_module.MACOS_DEFAULTS),
    )
    monkeypatch.setattr(capture, "_last_refresh", 0.0)
    capture._ACTIVE.clear()
    yield
    for cap in list(capture._ACTIVE.values()):
        cap.close()
    capture._ACTIVE.clear()


@pytest.fixture
def fake_coreaudio(monkeypatch, on_macos):
    """A MacBook: its own microphone, AirPods that are the system default and deliver only
    zeros because they are playing audio, and a BlackHole virtual device."""
    from macfakes import FakeCoreAudio

    builtin = "MacBook Pro Microphone"
    airpods = "Erik's AirPods Pro"
    pa = FakeCoreAudio(
        inputs=[airpods, builtin, "BlackHole 2ch"],
        default=airpods,
        levels={airpods: 0, builtin: 1200, "BlackHole 2ch": 900},
    )
    pa.builtin = builtin
    pa.airpods = airpods
    monkeypatch.setitem(sys.modules, "sounddevice", pa)
    return pa


@pytest.fixture
def fake_keychain(monkeypatch, on_macos):
    from macfakes import FakeKeychain, keyring_modules

    for name, module in keyring_modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    FakeKeychain.store = {}
    return FakeKeychain


@pytest.fixture
def fake_keyring(monkeypatch, on_windows):
    from winfakes import FakeVault, keyring_modules

    for name, module in keyring_modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    FakeVault.store = {}
    return FakeVault
