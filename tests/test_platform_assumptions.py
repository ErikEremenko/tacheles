"""A test about the tests: one that names a platform must also force it.

Three CI failures in one day were the same shape — a test that reads a platform-dependent value,
passes on Linux where it was written, and fails on the runner it was named after:

* `test_a_closed_port_is_distinguished_from_a_dropped_connection` — Windows drops where POSIX
  refuses.
* `test_setup_and_run_exist_only_on_windows` — on a Mac those commands exist too.
* `test_restart_on_linux_explains_rather_than_failing_silently` — on Windows and macOS there is
  an agent to restart, so it restarted it.

Each was found by CI rather than by running the suite, because on the machine they were written on
they were all perfectly green. Naming a test after a platform is not the same as putting it on that
platform, and this checks the difference.

A test is satisfied here if it takes the `on_windows` or `on_macos` fixture, sets `ACTIVE` itself,
skips by `sys.platform`, or lives in a file that only runs on one platform anyway.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent

#: A test naming one of these is making a claim about that platform.
PLATFORMS = ("windows", "macos", "linux", "darwin", "win32")

#: Files that only ever run on one platform; conftest.py excludes the others.
SINGLE_PLATFORM = ("test_windows_", "test_macos_")


def _forcing_names(*sources: str) -> set[str]:
    """Fixtures and helpers that force a platform, following them through each other.

    `fake_windows_home` takes `on_windows`; `_run` in test_install.py stubs `uname`. A test using
    either is as forced as one setting the flag itself, and without following that this check
    reports perfectly correct tests — which is worse than having no check, because a noisy one
    gets ignored.
    """
    forcing = {"on_windows", "on_macos"}
    trees = [(text, ast.parse(text)) for text in sources]
    for _ in range(6):  # until it settles: a helper may use a helper that uses a fixture
        before = len(forcing)
        for text, tree in trees:
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                body = ast.get_source_segment(text, node) or ""
                takes = {a.arg for a in node.args.args}
                calls = {
                    n.func.id
                    for n in ast.walk(node)
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                }
                if (takes | calls) & forcing or "uname" in body or '"ACTIVE"' in body:
                    forcing.add(node.name)
        if len(forcing) == before:
            break
    return forcing


#: Declared exemption. A test may name a platform while testing something that has no platform
#: behaviour at all -- writing a Windows-shaped *path string* into TOML is pure string handling and
#: identical everywhere. Renaming such a test to dodge this check would cost the name its meaning,
#: so the exemption is declared instead, where a reader can see it and disagree with it.
AGNOSTIC = "platform_agnostic"


def _forces_a_platform(source: str, args: set[str], forcing: set[str]) -> bool:
    if AGNOSTIC in source:
        return True
    if args & forcing:
        return True
    # `@pytest.mark.usefixtures("on_linux")` is the ordinary way to take a fixture a test does not
    # need the value of, and it counts exactly as much as naming it in the signature. Missing this
    # made the guard reject a test that was already pinned, which teaches people to work around
    # the guard rather than fix the test -- the worst thing a guard like this can do.
    if any(re.search(rf'usefixtures\([^)]*["\']{name}["\']', source) for name in forcing):
        return True
    tree = ast.parse(source) if source.strip().startswith("def ") else None
    if tree is not None:
        called = {
            n.func.id
            for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
        }
        if called & forcing:
            return True
    if '"ACTIVE"' in source or "'ACTIVE'" in source:
        return True
    # A test that stubs `uname` has chosen a platform as surely as one that sets a flag.
    if "uname" in source:
        return True
    # A skip on sys.platform means it only runs where the claim holds.
    return "sys.platform" in source


def _tests_naming_a_platform() -> list[tuple[str, str]]:
    conftest = (TESTS / "conftest.py").read_text(encoding="utf-8")
    found = []
    for path in sorted(TESTS.glob("test_*.py")):
        if path.name == Path(__file__).name or path.name.startswith(SINGLE_PLATFORM):
            continue
        text = path.read_text(encoding="utf-8")
        # A whole-module exemption, which is how a file of pure string handling declares itself.
        if f"pytestmark = pytest.mark.{AGNOSTIC}" in text:
            continue
        forcing = _forcing_names(conftest, text)
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef) or not node.name.startswith("test_"):
                continue
            if not any(re.search(rf"_{p}(_|$)", node.name) for p in PLATFORMS):
                continue
            source = ast.get_source_segment(text, node) or ""
            decorators = "\n".join(
                ast.get_source_segment(text, d) or "" for d in node.decorator_list
            )
            args = {a.arg for a in node.args.args}
            if not _forces_a_platform(source + "\n" + decorators, args, forcing):
                found.append((path.name, node.name))
    return found


def test_a_test_that_names_a_platform_forces_that_platform():
    offenders = _tests_naming_a_platform()
    assert not offenders, "these name a platform but run wherever the suite runs:\n" + "\n".join(
        f"  {name}::{test} — take on_windows/on_macos/on_linux, set ACTIVE, skip by sys.platform, "
        f"or declare pytest.mark.{AGNOSTIC} if it has no platform behaviour at all"
        for name, test in offenders
    )


@pytest.mark.parametrize("fixture", ["on_windows", "on_macos"])
def test_the_platform_fixtures_switch_the_other_one_off(fixture, request):
    """Both flags true at once is not a state any real machine is in, and host.active() would
    silently pick whichever it checks first. On a Mac both were true until this was fixed."""
    request.getfixturevalue(fixture)
    from tacheles import host, macos, windows

    assert [windows.ACTIVE, macos.ACTIVE].count(True) == 1
    assert host.active() == ("windows" if fixture == "on_windows" else "macos")
