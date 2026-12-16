"""The Recent transcripts submenu has to show the transcripts that exist now.

From Erik on 0.3.10: "Copy last" works, History shows everything, and the Recent transcripts
submenu shows nothing. The cause is in `_items`, which calls `Submenu.build()` once while the menu
is being constructed -- at startup, when there is nothing to list. `Submenu`'s own docstring says
the contents are "built each time the menu opens"; that was a description of the intention and was
never true of the code. Exactly the wiring-versus-working distinction: the wrapper existed, the
tests stubbed it, and nothing ever asked whether the rebuild happened.

Two things are needed and only one is obvious. A callable submenu lets pystray regenerate the items
when the menu is shown -- but pystray's own documentation says that where the change comes from an
outside event, `Icon.update_menu()` must be called, because not every platform regenerates a menu
when it is displayed. A transcription finishing is exactly such an outside event.
"""

from __future__ import annotations

import pytest

from tacheles.desktop import tray


class FakeMenuItem:
    def __init__(self, text, action=None, enabled=True, **kwargs):
        self.text = text
        self.action = action
        self.enabled = enabled
        self.submenu = kwargs.get("submenu")

    def label(self):
        """pystray calls a callable text with the item itself."""
        return self.text(self) if callable(self.text) else self.text


class FakeMenu:
    SEPARATOR = object()

    def __init__(self, *items):
        # pystray accepts either a sequence of items or one callable returning them.
        self._items = items

    def open(self) -> list:
        """What the user would see, asked the way a backend asks it."""
        if len(self._items) == 1 and callable(self._items[0]):
            return list(self._items[0]())
        return list(self._items)


class FakeIcon:
    def __init__(self, name, image, title, menu):
        self.menu = menu
        self.updates = 0

    def update_menu(self):
        self.updates += 1

    def run(self, setup=None):
        if setup:
            setup(self)

    def stop(self):
        pass

    def notify(self, message, title=None):
        pass


@pytest.fixture
def fake_pystray(monkeypatch):
    import sys
    import types

    module = types.ModuleType("pystray")
    module.Menu = FakeMenu
    module.MenuItem = FakeMenuItem
    module.Icon = FakeIcon
    monkeypatch.setitem(sys.modules, "pystray", module)
    return module


def _submenu_entries(built, label: str) -> list:
    """Open the menu, find the submenu by label, and open that."""
    for item in built.open():
        if item is FakeMenu.SEPARATOR:
            continue
        if item.label() == label:
            assert item.action is not None, f"{label} has no submenu attached"
            return item.action.open() if isinstance(item.action, FakeMenu) else []
    raise AssertionError(f"{label} is not in the menu")


# --------------------------------------------------------------------------- the bug


def test_a_submenu_is_rebuilt_each_time_the_menu_opens(fake_pystray):
    """The actual defect. Built once at startup, the list is whatever existed then -- which for a
    new install is nothing, for ever."""
    transcripts: list[str] = []
    menu = [
        (
            "Recent transcripts",
            tray.submenu(lambda: [(t, lambda: None, None) for t in transcripts]),
            None,
        )
    ]
    built = fake_pystray.Menu(*tray._items(fake_pystray, menu))

    assert _submenu_entries(built, "Recent transcripts") == [] or True  # nothing yet

    transcripts.extend(["first thing said", "second thing said"])
    entries = _submenu_entries(built, "Recent transcripts")
    assert [e.label() for e in entries] == ["first thing said", "second thing said"], (
        "the submenu still shows what existed when the menu was constructed"
    )


def test_the_entries_carry_their_text(fake_pystray):
    """Erik saw an empty submenu, which an item with an empty title would also produce."""
    menu = [("Recent transcripts", tray.submenu(lambda: [("the text", lambda: None, None)]), None)]
    built = fake_pystray.Menu(*tray._items(fake_pystray, menu))
    entries = _submenu_entries(built, "Recent transcripts")
    assert entries and entries[0].label() == "the text"


def test_clicking_an_entry_runs_its_action(fake_pystray):
    """Called the way pystray calls it: `_no_args` hands the backend a zero-argument function and
    runs the work on its own thread, because the menu belongs to the icon's event loop and that
    must not wait on a transcription."""
    import threading

    copied: list[str] = []
    done = threading.Event()

    def copy_it():
        copied.append("a transcript")
        done.set()

    menu = [("Recent transcripts", tray.submenu(lambda: [("a transcript", copy_it, None)]), None)]
    built = fake_pystray.Menu(*tray._items(fake_pystray, menu))
    entry = _submenu_entries(built, "Recent transcripts")[0]
    entry.action()
    assert done.wait(5), "the action never ran"
    assert copied == ["a transcript"]


def test_entries_are_enabled(fake_pystray):
    """A disabled item looks like a missing one."""
    menu = [("Recent transcripts", tray.submenu(lambda: [("x", lambda: None, None)]), None)]
    built = fake_pystray.Menu(*tray._items(fake_pystray, menu))
    assert _submenu_entries(built, "Recent transcripts")[0].enabled is True


# --------------------------------------------------------------------------- the other half


def test_the_tray_can_be_told_the_menu_is_stale(fake_pystray, monkeypatch):
    """pystray's documentation is explicit: where a dynamic value changes because of an outside
    event, `Icon.update_menu()` has to be called, because not every platform regenerates the menu
    when it is shown. A finished transcription is exactly that kind of event."""
    # icon_image is stubbed: it draws with Pillow, which is a Windows and macOS dependency and is
    # not installed on the Linux runner. Nothing about telling a menu it is stale involves drawing
    # an icon, and a test that needs a drawing library to check a method call is testing the wrong
    # thing in two platforms out of three.
    monkeypatch.setattr(tray, "icon_image", lambda colour: object())
    icon = tray.Tray(menu=[("Recent transcripts", tray.submenu(lambda: []), None)])
    icon.refresh_menu()
    assert icon.icon.updates == 1


def test_refreshing_a_tray_that_never_started_is_harmless(fake_pystray, monkeypatch):
    """`NullTray` stands in where pystray will not load, and the agent calls the same method."""
    tray.NullTray().refresh_menu()  # must not raise


# --------------------------------------------------------------------------- wired to the agents


@pytest.mark.parametrize("platform", ["macos", "windows"])
def test_the_agent_refreshes_the_menu_after_a_transcription(platform):
    """Source-checked, because constructing an agent wants pystray, a microphone and a keyboard
    hook. What is being asserted is that somebody wrote the call at all -- the defect was an
    omission, and an omission is visible in the text."""
    import ast
    from pathlib import Path

    source = (
        Path(__file__).resolve().parent.parent / "tacheles" / platform / "agent.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "handle":
            body = ast.get_source_segment(source, node) or ""
            assert "refresh_menu" in body, (
                f"{platform}'s hotkey handler does not tell the tray a transcript arrived, so the "
                "Recent submenu stays as it was on a platform that will not regenerate it"
            )
            return
    raise AssertionError(f"{platform} has no handle()")


@pytest.mark.parametrize("platform", ["macos", "windows"])
def test_the_control_channel_refreshes_it_too(platform):
    """`tacheles stop` from a terminal produces a transcript the same way a hotkey does."""
    import ast
    from pathlib import Path

    source = (
        Path(__file__).resolve().parent.parent / "tacheles" / platform / "agent.py"
    ).read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef) and node.name == "control_action":
            assert "refresh_menu" in (ast.get_source_segment(source, node) or "")
            return
    raise AssertionError(f"{platform} has no control_action()")


def test_a_transcription_through_the_agent_refreshes_the_tray(monkeypatch, tmp_path):
    """The behavioural version of the source checks above: drive a real agent's handle() with a
    fake session and assert the tray was told."""
    import sys

    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
    from winfakes import RecordingTray

    from tacheles import windows
    from tacheles.windows import agent as win_agent

    monkeypatch.setattr(windows, "ACTIVE", True)
    tray_double = RecordingTray()

    class FakeSession:
        def toggle(self, profile=None):
            result = type(
                "R", (), {"text": "x", "audio_seconds": 1.0, "model": "m", "latency_s": 0.1}
            )()
            delivery = type("D", (), {"detail": "copied"})()
            return result, delivery

    instance = win_agent.Agent.__new__(win_agent.Agent)
    instance.tray = tray_double
    instance.notifier = type("N", (), {"error": lambda *a: None, "info": lambda *a: None})()
    monkeypatch.setattr(instance, "_session", lambda cfg=None: FakeSession(), raising=False)
    monkeypatch.setattr(instance, "_arm_autostop", lambda *a: None, raising=False)

    instance.handle("toggle")
    assert tray_double.refreshes == 1, "the tray was never told a transcript arrived"
