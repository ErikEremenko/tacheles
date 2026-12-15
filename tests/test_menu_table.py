"""One table of menu items, walked across all three platforms.

"Start dictation" existed on macOS and not on Windows; "Network setup" existed on neither. That is
how a feature goes missing: somebody adds it where they are working and nothing notices the others.

The obvious fix -- a checklist in a test -- would be a second list to forget. So `tacheles/menu.py`
is the only list: this walks it, and the GNOME extension's `menu.json` is generated from it. The
desktop agents still write their own `_menu`, because each needs its own callables and its own
enabled-when predicates; what the table owns is which items exist, with what label, on which
platform, which is exactly what went wrong.
"""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tacheles import menu

ROOT = Path(__file__).resolve().parent.parent
EXTENSION = ROOT / "gnome-extension" / "tacheles@erikeremenko.github.io"
AGENTS = {
    "windows": ROOT / "tacheles" / "windows" / "agent.py",
    "macos": ROOT / "tacheles" / "macos" / "agent.py",
}


def menu_source(platform: str) -> str:
    text = AGENTS[platform].read_text(encoding="utf-8")
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_menu":
            return ast.get_source_segment(text, node) or ""
    raise AssertionError(f"{platform} has no _menu at all")


# --------------------------------------------------------------------------- the desktop agents


@pytest.mark.parametrize("platform", sorted(AGENTS))
@pytest.mark.parametrize("item", menu.ITEMS, ids=lambda i: i.key)
def test_each_agent_carries_the_items_its_platform_should(platform, item):
    source = menu_source(platform)
    label = item.alternate or item.label
    present = item.label.rstrip("…") in source or (label and label.rstrip("…") in source)
    if item.key == "dictate":
        present = "_dictate_label" in source
    if item.key == "recent":
        present = "_recent_items" in source
    if platform in item.platforms:
        assert present, f"{platform} is missing {item.label!r}: {item.why}"
    elif not present:
        # Absent on purpose. The table has to say why, so nobody "fixes" it later.
        assert item.note, f"{item.label!r} is absent from {platform} with no reason recorded"


@pytest.mark.parametrize("platform", sorted(AGENTS))
def test_every_method_the_table_names_exists(platform):
    """A label pointing at a method nobody wrote raises on click, and pystray swallows it."""
    text = AGENTS[platform].read_text(encoding="utf-8")
    defined = {
        node.name
        for node in ast.walk(ast.parse(text))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for item in menu.for_platform(platform):
        if item.method:
            assert item.method in defined, f"{platform}.{item.method} does not exist"


# --------------------------------------------------------------------------- the GNOME extension


def test_the_generated_menu_is_in_step_with_the_table():
    """Run scripts/generate_menu_json.py when this fails -- never edit menu.json by hand."""
    result = subprocess.run(
        ["python3", str(ROOT / "scripts" / "generate_menu_json.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_the_extension_reads_the_generated_file_rather_than_listing_items():
    """The whole point. A hand-written list here is the bug coming back."""
    source = (EXTENSION / "extension.js").read_text(encoding="utf-8")
    assert "menu.json" in source
    assert "menuItems(" in source


@pytest.mark.parametrize(
    "item", [i for i in menu.ITEMS if "linux" in i.platforms], ids=lambda i: i.key
)
def test_every_item_the_gnome_menu_should_have_is_reachable(item):
    """Either it is in the generated table with a command, or the extension builds it specially --
    a submenu, or something with its own behaviour. Not simply absent."""
    generated = {
        entry["key"] for entry in json.loads((EXTENSION / "menu.json").read_text())["items"]
    }
    source = (EXTENSION / "extension.js").read_text(encoding="utf-8")
    special = {
        "recent": "_buildHistory",
        "recordings": "_buildRecordings",
        "profiles": "_buildProfiles",
        "mics": "_buildMics",
    }
    if item.key in special:
        assert special[item.key] in source, f"{item.label!r}: {item.why}"
    else:
        assert item.key in generated, f"{item.label!r} is not in menu.json: {item.why}"


def test_every_command_in_the_table_is_a_real_command():
    """A menu entry spawning `tacheles something-that-does-not-exist` fails silently in a
    subprocess: the extension never sees the exit code."""
    from tacheles.cli import build_parser

    parser = build_parser()
    known = set(parser._subparsers._group_actions[0].choices) if parser._subparsers else set()
    for item in menu.ITEMS:
        if item.command:
            assert item.command[0] in known, f"{item.label!r} runs unknown `{item.command[0]}`"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_extension_still_parses():
    """Cheap, and the alternative is finding out from a user whose panel has no icon."""
    stripped = "\n".join(
        "/* import */" if line.startswith("import ") else line
        for line in (EXTENSION / "extension.js").read_text(encoding="utf-8").splitlines()
    )
    result = subprocess.run(
        ["node", "--input-type=module", "-e", stripped], capture_output=True, text=True, check=False
    )
    assert "SyntaxError" not in result.stderr, result.stderr[:800]


# --------------------------------------------------------------------------- freshness


@pytest.mark.parametrize("platform", sorted(AGENTS))
def test_recent_transcripts_is_rebuilt_rather_than_fixed_at_startup(platform):
    """ "Exists" was not enough. On 0.3.10 the submenu existed on all three platforms and showed
    nothing on macOS, because it was built once while the menu was being constructed -- at startup,
    when a new install has no transcripts. It has to be declared as a rebuilt submenu, and the agent
    has to tell the backend when a transcript arrives, because pystray's documentation says a
    platform need not regenerate a menu when it is shown."""
    source = AGENTS[platform].read_text(encoding="utf-8")
    assert "tray.submenu(self._recent_items)" in source, (
        "Recent transcripts is not declared as a rebuilt submenu"
    )
    assert "refresh_menu" in source, "nothing tells the tray that a transcript arrived"


def test_the_gnome_menu_rebuilds_its_lists_when_it_opens():
    """Linux never had this bug -- the extension rebuilds on open-state-changed -- and a test is
    what keeps that true rather than lucky."""
    source = (EXTENSION / "extension.js").read_text(encoding="utf-8")
    assert "open-state-changed" in source
    start = source.index("open-state-changed")
    handler = source[start : start + 400]
    assert "_buildHistory" in handler, "the transcript list is not rebuilt when the menu opens"
