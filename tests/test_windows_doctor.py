"""`tacheles doctor` on Windows, with every device and service faked."""

import sys

from tacheles.config import load_config
from tacheles.windows import agent as win_agent


def test_doctor_checks_every_part_without_crashing(
    fake_portaudio, fake_keyring, monkeypatch, capsys
):
    from winfakes import pynput_modules

    from tacheles import doctor
    from tacheles.windows import clipboard

    for name, module in pynput_modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(win_agent, "is_running", lambda: False)
    monkeypatch.setattr(clipboard, "can_open", lambda: True)
    assert doctor.run(load_config()) == 1  # no API key yet
    out = capsys.readouterr().out
    for expected in (
        "PortAudio V19.7.0-devel (fake)",
        f"microphone: {fake_portaudio.builtin}",
        "keyboard hook installs",
        "Ctrl+Alt+Space",
        "no API key",
        "run: tacheles setup",
        # Not the "no spell checker" warning: that now depends on whether a dictionary is
        # actually installed, which on Windows is almost never but is not guaranteed, and on the
        # Linux host these tests also run on is usually yes.
        "Vocabulary correction",
        "Notifications",
    ):
        assert expected in out, expected
