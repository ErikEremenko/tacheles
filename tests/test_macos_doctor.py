"""`tacheles doctor` on macOS, with every device and service faked."""

import sys

from tacheles.config import load_config


def test_doctor_checks_every_part_without_crashing(
    fake_coreaudio, fake_keychain, monkeypatch, capsys
):
    from winfakes import pynput_modules

    from tacheles import doctor
    from tacheles.macos import agent as mac_agent
    from tacheles.macos import clipboard

    for name, module in pynput_modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(mac_agent, "is_running", lambda: False)
    monkeypatch.setattr(clipboard, "can_open", lambda: True)
    assert doctor.run(load_config()) == 1  # no API key yet
    out = capsys.readouterr().out
    for expected in (
        "PortAudio V19.7.0-devel (fake)",
        f"microphone: {fake_coreaudio.builtin}",
        # The permissions section is the macOS-specific one, and must be there even when every
        # check came back "unknown", which is what happens off a Mac.
        "Permissions",
        "input monitoring",
        "Ctrl+Shift+Space",
        "no API key",
        "run: tacheles setup",
        "Vocabulary correction",
        "Notifications",
    ):
        assert expected in out, expected


def test_doctor_says_the_clipboard_restore_only_keeps_text(
    fake_coreaudio, fake_keychain, monkeypatch, capsys
):
    """pbcopy cannot put an image back, and the report must not imply that it can."""
    from winfakes import pynput_modules

    from tacheles import doctor
    from tacheles.macos import agent as mac_agent
    from tacheles.macos import clipboard

    for name, module in pynput_modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(mac_agent, "is_running", lambda: False)
    monkeypatch.setattr(clipboard, "can_open", lambda: True)
    cfg = load_config()
    cfg.data["general"] = {**cfg.general, "output_mode": "paste"}
    # The caveat only applies when a restore is actually configured, which is no longer the
    # default: the transcript now stays on the clipboard so it can be pasted again by hand.
    cfg.data["output"] = {**cfg.output, "restore_clipboard": True}
    doctor.run(cfg)
    out = capsys.readouterr().out
    assert "Cmd+V" in out
    assert "restore keeps text only" in out
