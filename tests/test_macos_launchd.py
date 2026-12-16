"""The LaunchAgent that brings tacheles back at login, with launchctl faked."""

import plistlib
from unittest.mock import Mock

import pytest

from tacheles.macos import launchd


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(launchd.Path, "home", staticmethod(lambda: tmp_path))
    return tmp_path


@pytest.fixture
def launchctl(monkeypatch):
    """Record every launchctl call; by default they all succeed."""
    calls = []
    results = {}

    def fake(*args):
        calls.append(args)
        return results.get(args[0], (True, ""))

    monkeypatch.setattr(launchd, "_launchctl", fake)
    fake.calls = calls
    fake.results = results
    return fake


def test_the_plist_says_run_at_login_and_restart_only_on_a_crash():
    data = launchd.plist(["/bin/tacheles", "run", "--foreground"])
    assert data["Label"] == launchd.LABEL
    assert data["RunAtLoad"] is True
    # "Quit tacheles" from the menu is a clean exit and must stay quit until the next login.
    assert data["KeepAlive"] == {"SuccessfulExit": False}
    assert data["ProcessType"] == "Interactive"


def test_the_plist_is_real_plist(home):
    """plistlib writes it, so launchd can read it; a hand-rolled XML string could not promise."""
    launchd.plist_path().parent.mkdir(parents=True, exist_ok=True)
    with launchd.plist_path().open("wb") as fh:
        plistlib.dump(launchd.plist(["/bin/tacheles", "run", "--foreground"]), fh)
    loaded = plistlib.loads(launchd.plist_path().read_bytes())
    assert loaded["ProgramArguments"] == ["/bin/tacheles", "run", "--foreground"]


def test_program_arguments_pass_foreground(monkeypatch):
    """Without it launchd would watch a process that detaches and exits straight away."""
    assert launchd.program_arguments()[-1] == "--foreground"
    monkeypatch.setattr(launchd.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launchd.sys, "executable", "/Applications/tacheles")
    assert launchd.program_arguments() == ["/Applications/tacheles", "run", "--foreground"]


def test_job_lookup_uses_system_launchctl(monkeypatch):
    run = Mock()
    run.return_value.returncode = 0
    run.return_value.stdout = b"pid = 123"
    run.return_value.stderr = b""
    monkeypatch.setattr(launchd.subprocess, "run", run)
    target = f"gui/501/{launchd.LABEL}"
    assert launchd._launchctl("print", target) == (True, "pid = 123")
    assert run.call_args.args[0] == ["/bin/launchctl", "print", target]


def test_install_writes_the_plist_and_registers_it(home, launchctl):
    worked, detail = launchd.install(["/bin/tacheles", "run", "--foreground"])
    assert worked, detail
    assert launchd.installed()
    verbs = [call[0] for call in launchctl.calls]
    # An already-loaded label makes bootstrap fail, so the old one goes out first.
    assert verbs == ["bootout", "bootstrap"]


def test_install_falls_back_to_the_legacy_verb(home, launchctl):
    launchctl.results["bootstrap"] = (False, "Bootstrap failed: 5: Input/output error")
    worked, _ = launchd.install(["/bin/tacheles", "run", "--foreground"])
    assert worked
    assert [call[0] for call in launchctl.calls] == ["bootout", "bootstrap", "load"]


def test_a_plist_launchctl_refuses_is_reported_as_a_failure(home, launchctl):
    launchctl.results["bootstrap"] = (False, "Load failed: 5")
    launchctl.results["load"] = (False, "nope")
    worked, detail = launchd.install(["/bin/tacheles", "run", "--foreground"])
    assert not worked
    # The file is still there, and the message says so rather than pretending nothing happened.
    assert launchd.plist_path().exists()
    assert "Load failed" in detail


def test_an_unwritable_location_is_reported_not_raised(home, launchctl, monkeypatch):
    monkeypatch.setattr(
        launchd.Path, "mkdir", lambda *a, **k: (_ for _ in ()).throw(OSError("read-only"))
    )
    worked, detail = launchd.install()
    assert not worked and "read-only" in detail


def test_uninstall_removes_both_the_registration_and_the_file(home, launchctl):
    launchd.install(["/bin/tacheles", "run", "--foreground"])
    assert launchd.uninstall() is True
    assert not launchd.plist_path().exists()
    assert launchd.uninstall() is False  # nothing left to do


def test_installed_is_false_before_anything_is_written(home):
    assert launchd.installed() is False
