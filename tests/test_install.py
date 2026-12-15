"""install.sh serves Linux and macOS from one file, and both branches still exist.

This file exists because install.sh once lost its entire Linux half: the macOS installer was
written over it, the README kept telling Linux users to run `./install.sh`, and nothing in the
test suite or CI noticed. A content check would have caught that; these run the script instead,
with TACHELES_INSTALL_DRY_RUN=1, so a branch that is present but unreachable also fails.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

INSTALLER = Path(__file__).resolve().parent.parent / "install.sh"
pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not shutil.which("bash"), reason="needs bash"
)


def _run(fake_uname: tuple[str, str] | None, tmp_path: Path) -> subprocess.CompletedProcess:
    """Run the installer in dry-run mode, optionally lying about the platform."""
    env = {**os.environ, "TACHELES_INSTALL_DRY_RUN": "1"}
    if fake_uname is not None:
        system, machine = fake_uname
        stub = tmp_path / "uname"
        stub.write_text(f'#!/bin/sh\ncase "$1" in -m) echo {machine};; *) echo {system};; esac\n')
        stub.chmod(0o755)
        env["PATH"] = f"{tmp_path}{os.pathsep}{env['PATH']}"
    return subprocess.run(
        ["bash", str(INSTALLER)], capture_output=True, text=True, timeout=60, env=env, check=False
    )


def test_the_installer_is_valid_shell():
    done = subprocess.run(
        ["bash", "-n", str(INSTALLER)], capture_output=True, text=True, timeout=30, check=False
    )
    assert done.returncode == 0, done.stderr


def test_linux_gets_the_virtualenv_installer(tmp_path):
    """The path README:135 and llms.txt point at. Losing it is the regression this file guards."""
    done = _run(("Linux", "x86_64"), tmp_path)
    assert done.returncode == 0, done.stderr
    assert "Linux virtualenv" in done.stdout


@pytest.mark.parametrize("machine", ["arm64", "x86_64"])
def test_macos_gets_the_binary_installer(tmp_path, machine):
    done = _run(("Darwin", machine), tmp_path)
    assert done.returncode == 0, done.stderr
    assert "macOS binary" in done.stdout


def test_the_two_branches_are_different(tmp_path):
    """A dispatcher that sends both platforms the same way would pass every test above."""
    for name in ("l", "m"):
        (tmp_path / name).mkdir()
    linux = _run(("Linux", "x86_64"), tmp_path / "l")
    mac = _run(("Darwin", "arm64"), tmp_path / "m")
    assert linux.stdout.strip() != mac.stdout.strip()


def test_the_readme_still_documents_both_entry_points():
    """Both docs point at this one file; if it is ever split, these have to change together."""
    readme = (INSTALLER.parent / "README.md").read_text()
    assert "./install.sh" in readme, "the Linux instructions"
    assert "install.sh | bash" in readme, "the macOS one-liner"
