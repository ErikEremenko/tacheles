"""The `.cmd` shims and the autostart shortcut.

A pip install on Windows puts its console script in `%APPDATA%\\Python\\PythonXYZ\\Scripts`, which
is not on PATH — pip says so itself — so `tacheles` is not a command anywhere until something is
done about it. Three times in one day the answer was a `.cmd` file written by hand for one
machine. These tests cover the thing that replaces that.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest


@pytest.fixture
def windows_dirs(tmp_path, monkeypatch, on_windows):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    from tacheles.windows import shims

    return shims


# --------------------------------------------------------------------------- where


def test_the_shims_go_where_windows_already_looks(windows_dirs):
    """WindowsApps is on PATH for every user, put there by Windows itself. A shim written there
    answers in the terminal that is already open — no PATH edit, no logout."""
    # Compared against the constant, not a reconstructed path: SHIM_DIR holds a Windows
    # separator, and on the Linux box these tests also run on, Path() would use a forward slash.
    assert windows_dirs.SHIM_DIR == "Microsoft\\WindowsApps"
    assert str(windows_dirs.shim_dir()).endswith("WindowsApps")


def test_every_command_somebody_types_has_a_shim(windows_dirs):
    names = {p.name for p in windows_dirs.shim_paths()}
    assert names == {"tacheles.cmd", "tacheles-restart.cmd", "tacheles-update.cmd"}


# --------------------------------------------------------------------------- what they contain


def test_a_shim_passes_its_arguments_through(windows_dirs):
    text = windows_dirs.shim_text(windows_dirs.SHIMS[0], "py -m tacheles")
    assert text.endswith("py -m tacheles %*\r\n")
    assert text.startswith("@echo off\r\n")


def test_a_shim_says_what_wrote_it_and_what_removes_it(windows_dirs):
    """Somebody finding a stray .cmd in WindowsApps in a year should not have to guess."""
    text = windows_dirs.shim_text(windows_dirs.SHIMS[0], "py -m tacheles")
    assert "install-shims" in text and "uninstall" in text


def test_shims_use_crlf_because_cmd_is_fussy(windows_dirs):
    text = windows_dirs.shim_text(windows_dirs.SHIMS[1], "py -m tacheles")
    assert "\r\n" in text
    assert "\n" not in text.replace("\r\n", "")


def test_the_restart_and_update_shims_call_the_subcommands(windows_dirs):
    bodies = {
        shim.name: windows_dirs.shim_text(shim, "py -m tacheles") for shim in windows_dirs.SHIMS
    }
    assert bodies["tacheles-restart.cmd"].rstrip().endswith("restart")
    assert bodies["tacheles-update.cmd"].rstrip().endswith("update %*")


# --------------------------------------------------------------------------- which interpreter


def test_a_frozen_build_points_at_itself(windows_dirs, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Tacheles\tacheles.exe")
    console, quiet = windows_dirs.launcher()
    assert console == r"C:\Tacheles\tacheles.exe"
    assert quiet == console, "a frozen build has no separate windowless twin"


def test_a_python_install_prefers_the_py_launcher(windows_dirs, monkeypatch, tmp_path):
    """`py` keeps working when the interpreter is upgraded or moved; a hard path does not."""
    monkeypatch.delattr(sys, "frozen", raising=False)
    (tmp_path / "py.exe").write_text("")
    monkeypatch.setenv("SYSTEMROOT", str(tmp_path))
    console, quiet = windows_dirs.launcher()
    assert console == "py -m tacheles"
    assert quiet == "pyw -m tacheles", "pythonw so no console flashes up at login"


def test_without_the_launcher_it_falls_back_to_this_interpreter(
    windows_dirs, monkeypatch, tmp_path
):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setenv("SYSTEMROOT", str(tmp_path / "nothing-here"))
    console, _quiet = windows_dirs.launcher()
    assert sys.executable in console
    assert console.startswith('"'), "quoted, because Program Files has a space in it"


# --------------------------------------------------------------------------- writing them


def test_writing_creates_every_shim(windows_dirs):
    written, problems = windows_dirs.write_shims()
    assert problems == []
    assert len(written) == len(windows_dirs.SHIMS)
    for path in written:
        assert path.exists() and path.read_text(encoding="ascii").startswith("@echo off")


def test_writing_twice_replaces_rather_than_duplicates(windows_dirs):
    windows_dirs.write_shims()
    first = (windows_dirs.shim_dir() / "tacheles.cmd").read_text(encoding="ascii")
    written, _ = windows_dirs.write_shims()
    assert len(written) == len(windows_dirs.SHIMS)
    assert (windows_dirs.shim_dir() / "tacheles.cmd").read_text(encoding="ascii") == first


def test_a_directory_that_cannot_be_made_is_reported_not_raised(windows_dirs, monkeypatch):
    monkeypatch.setattr(
        Path, "mkdir", lambda *a, **k: (_ for _ in ()).throw(OSError("access denied"))
    )
    written, problems = windows_dirs.write_shims()
    assert written == []
    assert problems and "access denied" in problems[0]


def test_removing_takes_back_exactly_what_writing_made(windows_dirs):
    written, _ = windows_dirs.write_shims()
    removed = windows_dirs.remove_shims()
    assert sorted(removed) == sorted(written)
    assert not any(p.exists() for p in written)


def test_removing_when_there_is_nothing_is_not_an_error(windows_dirs):
    assert windows_dirs.remove_shims() == []


def test_uninstall_removes_the_same_list_shims_writes(windows_dirs):
    """One definition of what an install consists of. Two lists would drift."""
    from tacheles.windows import uninstall

    assert {p.name for p in uninstall.shim_paths()} == {p.name for p in windows_dirs.shim_paths()}


# --------------------------------------------------------------------------- autostart


def test_autostart_is_a_visible_shortcut_not_a_registry_key(windows_dirs):
    """Erik's rule is that nothing should look suspicious on a work machine. A .lnk in a folder
    he can open is inspectable; a Run key or a scheduled task is not."""
    path = windows_dirs.shortcut_paths()["startup"]
    assert path.suffix == ".lnk"
    assert "Startup" in str(path)


def test_autostart_reports_whether_it_is_on(windows_dirs):
    assert windows_dirs.autostart_is_on() is False
    path = windows_dirs.shortcut_paths()["startup"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    assert windows_dirs.autostart_is_on() is True
    assert windows_dirs.autostart_off() is True
    assert windows_dirs.autostart_is_on() is False
    assert windows_dirs.autostart_off() is False, "already off, and says so"


# --------------------------------------------------------------------------- macOS


def test_autostart_means_the_same_thing_on_macos(tmp_path, monkeypatch, on_macos):
    """One command, not two that share a spelling: macOS needs no shims but does need a login
    item, and launchd.py already knows how to write one."""
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    from tacheles import host
    from tacheles.macos import launchd

    plat = host.module("shims")
    assert plat.shortcut_paths()["startup"] == launchd.plist_path()
    assert plat.write_shims() == ([], []), "nothing to write, and not an error"

    monkeypatch.setattr(launchd, "install", lambda arguments=None: (True, "ok"))
    monkeypatch.setattr(launchd, "installed", lambda: True)
    assert plat.autostart_on() is None
    assert plat.autostart_is_on() is True
