"""A window of past transcripts: search them, and copy one back to the clipboard.

Erik asked for this in plain terms — "I would like to be able to access the past transcripts in
the UI as well" — and the reasoning holds generally. A dictation tool whose output you can only
reach through the clipboard loses everything the moment you copy something else, and `tacheles
history` in a terminal is no use to someone who is dictating into a browser.

Built as a command rather than a tray feature, for two reasons. It works from a plain `pip
install` with no tray at all, which is how at least one person is running tacheles today. And the
tray icon fails silently when pystray or Pillow cannot load, so anything reachable only from the
tray is reachable only sometimes.

tkinter rather than a web view or a Qt dependency: it ships with CPython, it is in the frozen
builds already, and it uses the platform's own widgets through ttk. Where it is genuinely absent —
a Linux distribution that packages it separately — `open_window` says so and the caller falls
back to printing, rather than failing.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from . import history, output

#: How much of a transcript the list shows. The full text goes to the clipboard.
PREVIEW = 90
#: Rows in the tray's Recent submenu.
RECENT = 10


class Unavailable(RuntimeError):
    """tkinter is not installed, so there is no window to open."""


@dataclass(frozen=True)
class Row:
    """One history entry, formatted for a list."""

    ts: float
    text: str
    audio_seconds: float
    model: str

    @property
    def when(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.ts))

    @property
    def day(self) -> str:
        """Today and yesterday by name, because that is how people say it."""
        now = time.localtime()
        then = time.localtime(self.ts)
        if (now.tm_year, now.tm_yday) == (then.tm_year, then.tm_yday):
            return "today"
        if (now.tm_year, now.tm_yday - 1) == (then.tm_year, then.tm_yday):
            return "yesterday"
        return time.strftime("%d %b", then)

    @property
    def clock(self) -> str:
        return time.strftime("%H:%M", time.localtime(self.ts))

    @property
    def preview(self) -> str:
        one_line = " ".join((self.text or "").split())
        return one_line if len(one_line) <= PREVIEW else one_line[: PREVIEW - 1] + "…"

    @property
    def label(self) -> str:
        """For a menu item: when, then the first words."""
        return f"{self.clock}  {self.preview[:60]}"


def rows(term: str = "", limit: int = history.WINDOW_LIMIT) -> list[Row]:
    """Matching entries, newest first, as Rows."""
    return [
        Row(
            ts=float(r.get("ts") or 0),
            text=str(r.get("text") or ""),
            audio_seconds=float(r.get("audio_seconds") or 0),
            model=str(r.get("model") or ""),
        )
        for r in history.search(term, limit)
        if (r.get("text") or "").strip()
    ]


def recent(n: int = RECENT) -> list[Row]:
    return rows()[:n]


def copy(row: Row) -> bool:
    """Put a transcript back on the clipboard.

    Through output.copy_to_clipboard rather than Tk's own clipboard: on X11 Tk's contents vanish
    when the process exits, which for a window someone closes straight after copying is exactly
    the wrong moment.
    """
    return output.copy_to_clipboard(row.text)


# --------------------------------------------------------------------------- the window


def open_window(term: str = "") -> int:
    """Show the window and return when it is closed. Raises Unavailable without tkinter."""
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError as exc:  # pragma: no cover - depends on the Python build
        raise Unavailable(
            "tkinter is not installed, so the window cannot be opened. "
            "On Fedora: sudo dnf install python3-tkinter. `tacheles history` lists them instead."
        ) from exc

    window = tk.Tk()
    window.title("tacheles — transcripts")
    window.geometry("900x520")
    window.minsize(560, 320)

    style = ttk.Style(window)
    # The platform's own look where there is one; ttk's default elsewhere.
    for theme in ("vista", "aqua", "clam"):
        if theme in style.theme_names():
            style.theme_use(theme)
            break

    state: dict[str, list[Row]] = {"rows": []}

    frame = ttk.Frame(window, padding=8)
    frame.pack(fill="both", expand=True)

    top = ttk.Frame(frame)
    top.pack(fill="x", pady=(0, 8))
    ttk.Label(top, text="Search").pack(side="left", padx=(0, 6))
    query = tk.StringVar(value=term)
    entry = ttk.Entry(top, textvariable=query)
    entry.pack(side="left", fill="x", expand=True)
    count = ttk.Label(top, text="")
    count.pack(side="left", padx=(8, 0))

    columns = ("day", "clock", "length", "text")
    tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
    for name, title, width, anchor in (
        ("day", "Date", 90, "w"),
        ("clock", "Time", 60, "w"),
        ("length", "Audio", 70, "e"),
        ("text", "Transcript", 640, "w"),
    ):
        tree.heading(name, text=title)
        tree.column(name, width=width, anchor=anchor, stretch=(name == "text"))
    scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(side="left", fill="both", expand=True)
    scroll.pack(side="left", fill="y")

    bottom = ttk.Frame(window, padding=(8, 0, 8, 8))
    bottom.pack(fill="x")
    told = ttk.Label(bottom, text="")
    told.pack(side="left")

    def selected() -> Row | None:
        picked = tree.selection()
        if not picked:
            return None
        index = int(picked[0])
        return state["rows"][index] if 0 <= index < len(state["rows"]) else None

    def do_copy(_event=None) -> None:
        row = selected()
        if row is None:
            told.configure(text="Select a transcript first")
            return
        if copy(row):
            told.configure(text=f"Copied {len(row.text)} characters — paste anywhere")
        else:
            told.configure(text="Could not reach the clipboard")

    copy_button = ttk.Button(bottom, text="Copy", command=do_copy)
    copy_button.pack(side="right")
    ttk.Button(bottom, text="Close", command=window.destroy).pack(side="right", padx=(0, 6))

    def refresh(*_args) -> None:
        found = rows(query.get())
        state["rows"] = found
        tree.delete(*tree.get_children())
        for i, row in enumerate(found):
            tree.insert(
                "",
                "end",
                iid=str(i),
                values=(row.day, row.clock, f"{row.audio_seconds:.0f}s", row.preview),
            )
        count.configure(text=f"{len(found)} of {len(rows())}" if query.get() else f"{len(found)}")
        told.configure(text="")
        if found:
            tree.selection_set("0")

    query.trace_add("write", refresh)
    tree.bind("<Double-1>", do_copy)
    tree.bind("<Return>", do_copy)
    window.bind("<Escape>", lambda _e: window.destroy())
    # Ctrl+C on the list copies the selected transcript, which is what the key is for.
    tree.bind("<Control-c>", do_copy)

    refresh()
    entry.focus_set()
    window.mainloop()
    return 0
