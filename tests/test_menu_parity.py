"""The tray and the menu bar must offer the same things.

"Start dictation" was added to macOS and not to Windows, and "Network setup" existed on neither,
which is how a feature goes missing: somebody adds it where they are working and nothing notices
the other platform. This walks one table so a platform cannot quietly lose an item again.

It reads the menus as source, not by constructing an agent: building one wants pystray, a
microphone and a keyboard hook, none of which belong in a unit test, and the thing being checked is
whether somebody wrote the entry at all.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

AGENTS = {
    "windows": Path(__file__).resolve().parent.parent / "tacheles" / "windows" / "agent.py",
    "macos": Path(__file__).resolve().parent.parent / "tacheles" / "macos" / "agent.py",
}

#: Every item both desktop agents must carry. Linux is the GNOME extension and has its own menu in
#: JavaScript, checked separately; these two share `_menu` in shape and should share it in content.
#:
#: Each entry is (label fragment, why it has to be everywhere).
REQUIRED = [
    ("dictate_label", "dictation has to be startable with no working hotkey at all"),
    ("Cancel recording", "a recording in progress must be abandonable from the icon"),
    ("Copy last transcript", "the clipboard may have moved on since the transcript landed"),
    ("Recent transcripts", "the last ten, where clicking one copies it"),
    ("Open history", "the full searchable history"),
    ("Transcribe the failed recording", "a recording kept after a failure is recoverable"),
    ("Open saved recordings", "where the kept audio is"),
    ("Edit settings", "the config file"),
    ("Network setup", "the one place that explains proxy, certificate and relay"),
    ("Reload settings", "picking up an edit without a manual restart"),
    ("Quit tacheles", "leaving"),
]


def menu_source(platform: str) -> str:
    """The text of that agent's `_menu`, which is where the items are declared."""
    tree = ast.parse(AGENTS[platform].read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_menu":
            return ast.get_source_segment(AGENTS[platform].read_text(encoding="utf-8"), node) or ""
    raise AssertionError(f"{platform} has no _menu at all")


@pytest.mark.parametrize("platform", sorted(AGENTS))
@pytest.mark.parametrize(("item", "why"), REQUIRED, ids=[i for i, _ in REQUIRED])
def test_every_desktop_menu_carries_every_item(platform, item, why):
    assert item in menu_source(platform), f"{platform} is missing {item!r}: {why}"


@pytest.mark.parametrize("platform", sorted(AGENTS))
def test_dictation_is_the_first_item(platform):
    """On a managed Mac, or anywhere a hotkey is taken by another application, this may be the only
    way in; it should not be below ten other things."""
    source = menu_source(platform)
    first = source.index("dictate_label")
    for other, _why in REQUIRED[1:]:
        assert first < source.index(other), f"{platform} puts {other!r} above dictation"


@pytest.mark.parametrize("platform", sorted(AGENTS))
def test_the_dictation_label_switches_with_the_state(platform):
    """One item that is whichever half comes next, so the menu reads as an instruction. A fixed
    "Toggle dictation" would make the user work out which half they were about to get."""
    source = AGENTS[platform].read_text(encoding="utf-8")
    assert "def _dictate_label" in source, f"{platform} has no switching label"
    start = source.index("def _dictate_label")
    body = source[start : start + 600]
    assert "Stop and transcribe" in body
    assert "Start dictation" in body


@pytest.mark.parametrize("platform", sorted(AGENTS))
def test_every_menu_action_exists(platform):
    """A label pointing at a method nobody wrote is a menu entry that raises when clicked, and
    pystray swallows the traceback."""
    source = AGENTS[platform].read_text(encoding="utf-8")
    tree = ast.parse(source)
    defined = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    menu = menu_source(platform)
    called = {
        node.attr
        for node in ast.walk(ast.parse(menu.strip()))
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    }
    missing = sorted(name for name in called if name not in defined)
    assert not missing, f"{platform} menu names methods that do not exist: {missing}"
