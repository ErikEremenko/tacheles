"""Past transcripts in the UI: the data behind the window, and the tray submenu.

The window itself is not opened here — that needs a display, which no runner has. What is tested
is everything the window is made of: which rows it shows, in what order, how they are labelled,
and that copying goes through the platform clipboard rather than Tk's, which on X11 would vanish
the moment the window closed.
"""

from __future__ import annotations

import json
import time

import pytest

from tacheles import history, historyui


@pytest.fixture
def log(tmp_path, monkeypatch):
    """A history log with known contents, newest last as the real file is written."""
    path = tmp_path / "history.jsonl"
    monkeypatch.setattr(history, "history_path", lambda: path)
    now = time.time()
    entries = [
        {"ts": now - 86400 * 3, "text": "the oldest one, about Kubernetes", "audio_seconds": 4.0},
        {"ts": now - 86400, "text": "yesterday, about the clipboard", "audio_seconds": 12.0},
        {"ts": now - 60, "text": "the newest one, about Kubernetes again", "audio_seconds": 2.0},
        {"ts": now - 30, "text": "   ", "audio_seconds": 1.0},  # a blank one, never shown
    ]
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    return path


def test_newest_first_because_that_is_how_people_read_them(log):
    rows = historyui.rows()
    assert [r.text.split(",")[0] for r in rows] == ["the newest one", "yesterday", "the oldest one"]


def test_a_blank_transcript_is_never_offered(log):
    """There is nothing to copy, and it would take a slot in a ten-item menu."""
    assert all(r.text.strip() for r in historyui.rows())
    assert len(historyui.rows()) == 3


def test_search_matches_the_transcript_only(log):
    found = historyui.rows("kubernetes")
    assert len(found) == 2
    assert all("Kubernetes" in r.text for r in found)
    assert historyui.rows("KUBERNETES") == found, "case should not matter"
    assert historyui.rows("nothing like this") == []


def test_an_empty_search_is_everything(log):
    assert historyui.rows("") == historyui.rows()
    assert historyui.rows("   ") == historyui.rows()


def test_dates_read_the_way_people_say_them(log):
    rows = historyui.rows()
    assert rows[0].day == "today"
    assert rows[1].day == "yesterday"
    assert rows[2].day not in ("today", "yesterday")
    assert ":" in rows[0].clock


def test_a_long_transcript_is_shortened_for_the_list_but_not_for_the_clipboard(log, monkeypatch):
    long_text = "word " * 200
    monkeypatch.setattr(
        history,
        "search",
        lambda term="", limit=0: [{"ts": 0, "text": long_text, "audio_seconds": 1}],
    )
    row = historyui.rows()[0]
    assert len(row.preview) <= historyui.PREVIEW
    assert row.preview.endswith("…")
    assert row.text == long_text, "the full text is what gets copied"


def test_a_multiline_transcript_is_one_line_in_the_list(log, monkeypatch):
    monkeypatch.setattr(
        history,
        "search",
        lambda term="", limit=0: [
            {"ts": 0, "text": "first line\n\nsecond line", "audio_seconds": 1}
        ],
    )
    assert "\n" not in historyui.rows()[0].preview


def test_recent_is_capped(log, monkeypatch):
    many = [{"ts": i, "text": f"entry {i}", "audio_seconds": 1.0} for i in range(50)]
    monkeypatch.setattr(history, "search", lambda term="", limit=0: list(reversed(many)))
    assert len(historyui.recent()) == historyui.RECENT


def test_copying_goes_through_the_platform_clipboard(log, monkeypatch):
    """Not Tk's own: on X11 that is discarded when the process exits, which for a window
    somebody closes right after copying is exactly the wrong moment."""
    copied = []
    monkeypatch.setattr(
        historyui.output, "copy_to_clipboard", lambda text: copied.append(text) or True
    )
    row = historyui.rows()[0]
    assert historyui.copy(row) is True
    assert copied == [row.text]


def test_a_clipboard_that_refuses_is_reported_not_swallowed(log, monkeypatch):
    monkeypatch.setattr(historyui.output, "copy_to_clipboard", lambda text: False)
    assert historyui.copy(historyui.rows()[0]) is False


def test_no_history_at_all_is_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "history_path", lambda: tmp_path / "nothing.jsonl")
    assert historyui.rows() == []
    assert historyui.recent() == []


def test_the_module_imports_without_tkinter(monkeypatch):
    """tkinter is imported inside open_window, so a machine without it can still use the rest —
    the tray submenu, `history --find`, and the fallback to printing."""
    import importlib
    import sys

    monkeypatch.setitem(sys.modules, "tkinter", None)
    importlib.reload(historyui)
    assert historyui.rows is not None
    with pytest.raises(historyui.Unavailable, match="tkinter is not installed"):
        historyui.open_window()
    monkeypatch.undo()
    importlib.reload(historyui)


# --------------------------------------------------------------------------- the tray submenu


def _menu_of(plat: str, cfg):
    from tacheles.desktop.tray import NullTray

    agent = __import__(f"tacheles.{plat}.agent", fromlist=["agent"])
    return agent.Agent(cfg, tray_factory=lambda menu: NullTray())


@pytest.mark.parametrize("plat", ["windows", "macos"])
def test_the_tray_offers_recent_transcripts_and_the_window(plat, monkeypatch, request):
    request.getfixturevalue("on_windows" if plat == "windows" else "on_macos")
    from tacheles.config import load_config

    labels = [entry[0] for entry in _menu_of(plat, load_config())._menu()]
    assert "Recent transcripts" in labels
    assert "Open history…" in labels


@pytest.mark.parametrize("plat", ["windows", "macos"])
def test_the_submenu_is_rebuilt_each_time_so_it_is_never_stale(plat, monkeypatch, request):
    request.getfixturevalue("on_windows" if plat == "windows" else "on_macos")
    from tacheles.config import load_config
    from tacheles.desktop.tray import Submenu

    rows = [historyui.Row(ts=0, text="one", audio_seconds=1.0, model="m")]
    monkeypatch.setattr(historyui, "recent", lambda n=10: list(rows))

    agent = _menu_of(plat, load_config())
    entry = next(e for e in agent._menu() if e[0] == "Recent transcripts")[1]
    assert isinstance(entry, Submenu), "a plain list would freeze at the first open"
    assert [item[0] for item in entry.build()] == [rows[0].label]

    rows.append(historyui.Row(ts=0, text="two", audio_seconds=1.0, model="m"))
    assert len(entry.build()) == 2, "the menu must see transcripts made since it was built"


@pytest.mark.parametrize("plat", ["windows", "macos"])
def test_an_empty_history_says_so_rather_than_showing_nothing(plat, monkeypatch, request):
    request.getfixturevalue("on_windows" if plat == "windows" else "on_macos")
    from tacheles.config import load_config

    monkeypatch.setattr(historyui, "recent", lambda n=10: [])
    agent = _menu_of(plat, load_config())
    entry = next(e for e in agent._menu() if e[0] == "Recent transcripts")[1]
    items = entry.build()
    assert len(items) == 1
    assert "no transcripts yet" in items[0][0]
    assert items[0][2]() is False, "and it is not clickable"


@pytest.mark.parametrize("plat", ["windows", "macos"])
def test_clicking_a_recent_transcript_copies_it(plat, monkeypatch, request):
    request.getfixturevalue("on_windows" if plat == "windows" else "on_macos")
    from tacheles.config import load_config

    row = historyui.Row(ts=0, text="the whole transcript", audio_seconds=1.0, model="m")
    monkeypatch.setattr(historyui, "recent", lambda n=10: [row])
    copied = []
    monkeypatch.setattr(historyui, "copy", lambda r: copied.append(r.text) or True)

    agent = _menu_of(plat, load_config())
    entry = next(e for e in agent._menu() if e[0] == "Recent transcripts")[1]
    entry.build()[0][1]()
    assert copied == ["the whole transcript"]
    assert agent.tray.state == "done"


@pytest.mark.parametrize("plat", ["windows", "macos"])
def test_open_history_launches_a_separate_process(plat, monkeypatch, request):
    """tkinter wants the main thread and the tray icon already has it — on macOS AppKit insists.
    Running it as a command also means the window behaves the same however it was opened."""
    request.getfixturevalue("on_windows" if plat == "windows" else "on_macos")
    from tacheles.config import load_config

    agent_module = __import__(f"tacheles.{plat}.agent", fromlist=["agent"])
    launched = []

    class FakePopen:
        def __init__(self, argv, **kwargs):
            launched.append(argv)

    monkeypatch.setattr(agent_module.subprocess, "Popen", FakePopen)
    _menu_of(plat, load_config()).open_history()
    assert launched, "nothing was started"
    assert launched[0][-2:] == ["history", "--window"]
