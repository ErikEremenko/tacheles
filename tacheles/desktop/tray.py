"""The status icon: what tacheles is doing, and a short menu.

Optional by design. When pystray or Pillow cannot be loaded, `NullTray` stands in and the hotkeys
and tones work exactly the same, so a missing icon costs a cue and not a feature.

Windows 11 puts a new tray icon in the overflow behind the ^ arrow; drag it onto the taskbar to
see the recording state at a glance. macOS puts it in the menu bar, and hides it when the bar runs
out of room, which an app with a long title will do before this one does.

`run()` must be called from the main thread: AppKit refuses a status item created anywhere else,
and pystray's Windows backend wants its message loop on the thread that made the icon. Everything
else here is safe from any thread.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable
from dataclasses import dataclass

# Background colour of the icon per state; the microphone on it is white.
COLOURS = {
    "idle": (95, 99, 104),
    "recording": (217, 48, 37),
    "transcribing": (242, 153, 0),
    "done": (30, 142, 62),
    "error": (165, 14, 14),
}
LABELS = {
    "idle": "Ready",
    "recording": "Recording",
    "transcribing": "Transcribing",
    "done": "Done",
    "error": "Failed",
}
# Done and failed fall back to idle after this long.
SETTLE_S = 4.0
TIP_MAX = 120  # Windows truncates tray tooltips at 127 characters


def icon_image(colour: tuple[int, int, int], size: int = 64):
    """A white microphone on a coloured disc."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 64
    d.ellipse((0, 0, size - 1, size - 1), fill=(*colour, 255))
    white = (255, 255, 255, 255)
    d.rounded_rectangle((24 * s, 12 * s, 40 * s, 38 * s), radius=8 * s, fill=white)
    d.arc((18 * s, 20 * s, 46 * s, 46 * s), start=0, end=180, fill=white, width=max(1, int(3 * s)))
    d.line((32 * s, 46 * s, 32 * s, 52 * s), fill=white, width=max(1, int(3 * s)))
    d.line((25 * s, 52 * s, 39 * s, 52 * s), fill=white, width=max(1, int(3 * s)))
    return img


class NullTray:
    """No icon: the same calls, doing nothing, and run() simply waits for stop()."""

    def __init__(self) -> None:
        self.state = "idle"
        self.text = ""
        self.idle_text = ""  # what the tooltip says when nothing is happening
        self._stopped = threading.Event()

    def show(self, state: str, text: str = "") -> None:
        self.state, self.text = state, text

    def toast(self, title: str, message: str) -> None:
        pass

    def run(self, on_ready: Callable[[], None]) -> None:
        on_ready()
        self._stopped.wait()

    def refresh_menu(self) -> None:
        """Nothing to refresh without a tray, and the agent should not have to know that."""

    def stop(self) -> None:
        self._stopped.set()


@dataclass(frozen=True)
class Submenu:
    """A menu entry whose contents are built each time the menu opens.

    A wrapper rather than an attribute on the callable, because the callable is usually a bound
    method and those take no attributes.
    """

    build: Callable[[], list]


def submenu(build: Callable[[], list]) -> Submenu:
    """Mark a callable as producing a submenu's entries, rebuilt whenever the menu opens."""
    return Submenu(build)


def _items(pystray, menu):
    """Build pystray items from (label, action, enabled) triples.

    An action that is a list, or a Submenu, becomes a submenu whose own entries are built the
    same way. Recent transcripts is a Submenu because it has to be rebuilt as the history grows.
    """
    out = []
    for label, action, enabled in menu:
        # A callable label is re-read each time the menu opens, so one item can be whichever half
        # of a toggle comes next. pystray passes the item to it; ours take no arguments.
        text = (lambda item, fn=label: str(fn())) if callable(label) else label
        if label == "-":
            out.append(pystray.Menu.SEPARATOR)
            continue
        if isinstance(action, (Submenu, list, tuple)):
            if isinstance(action, Submenu):
                # A callable, so pystray regenerates the entries when the menu is shown. Calling
                # build() here instead -- which is what this did -- fixes the list at the moment the
                # menu is constructed, which is startup: on a new install that is an empty Recent
                # transcripts submenu for ever, while History and "Copy last" read the file at click
                # time and work. The docstring said "built each time the menu opens" and the code
                # never did it.
                submenu_items = pystray.Menu(
                    lambda build=action.build: tuple(_items(pystray, build()))
                )
            else:
                submenu_items = pystray.Menu(*_items(pystray, action))
            out.append(pystray.MenuItem(text, submenu_items))
            continue
        out.append(
            pystray.MenuItem(
                text,
                _no_args(action),
                enabled=(lambda item, e=enabled: bool(e())) if enabled else True,
            )
        )
    return out


class Tray(NullTray):
    """pystray icon. `menu` is a list of (label, action, enabled) with enabled a callable or None.

    An entry whose action is a list, or a callable marked with `submenu`, becomes a submenu.

    `toaster` sends a banner. The default asks pystray, which on Windows raises a real toast;
    pass one in where the platform has something better, or where pystray's own would fail.
    """

    def __init__(
        self,
        menu: list[tuple[str, Callable[[], None], Callable[[], bool] | None]],
        toaster: Callable[[str, str], None] | None = None,
    ):
        super().__init__()
        import pystray

        self._images = {state: icon_image(colour) for state, colour in COLOURS.items()}
        self._toaster = toaster
        items = [
            pystray.MenuItem(lambda item: self._status(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            *_items(pystray, menu),
        ]
        self.icon = pystray.Icon("tacheles", self._images["idle"], "tacheles", pystray.Menu(*items))
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    def refresh_menu(self) -> None:
        """Tell the backend the menu is out of date.

        pystray's documentation is explicit that where a dynamic value changes because of an outside
        event, this has to be called, because not every platform regenerates a menu when it is
        displayed. A finished transcription is exactly such an event, so a callable submenu alone is
        not enough on macOS.
        """
        with contextlib.suppress(Exception):
            self.icon.update_menu()

    def _status(self) -> str:
        text = f"{LABELS.get(self.state, self.state)}: {self.text}" if self.text else "Ready"
        return text if len(text) <= 60 else text[:57] + "..."

    def show(self, state: str, text: str = "") -> None:
        with self._lock:
            super().show(state, text)
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if state in ("done", "error"):
                self._timer = threading.Timer(SETTLE_S, self._settle, args=(state,))
                self._timer.daemon = True
                self._timer.start()
        tip = f"tacheles · {text}" if text else "tacheles"
        with contextlib.suppress(Exception):
            self.icon.icon = self._images.get(state, self._images["idle"])
            self.icon.title = tip if len(tip) <= TIP_MAX else tip[: TIP_MAX - 3] + "..."
            self.icon.update_menu()

    def _settle(self, state: str) -> None:
        if self.state == state:
            self.show("idle", self.idle_text)

    def toast(self, title: str, message: str) -> None:
        with contextlib.suppress(Exception):
            if self._toaster is not None:
                self._toaster(title, message)
            else:
                self.icon.notify(message[:250], title[:60])

    def run(self, on_ready: Callable[[], None]) -> None:
        def setup(icon) -> None:
            icon.visible = True
            on_ready()

        self.icon.run(setup=setup)

    def stop(self) -> None:
        with contextlib.suppress(Exception):
            self.icon.stop()
        super().stop()


def _no_args(action: Callable[[], None]) -> Callable[[], None]:
    """pystray picks the call shape from the action's argument count, so hand it exactly none,
    and run the action on its own thread: the menu belongs to the icon's event loop, which
    must not wait on a transcription."""

    def run() -> None:
        threading.Thread(target=action, name="tacheles-menu", daemon=True).start()

    return run


def make(menu, toaster: Callable[[str, str], None] | None = None) -> NullTray:
    """A Tray when pystray and Pillow load, else a NullTray."""
    try:
        return Tray(menu, toaster=toaster)
    except Exception:  # noqa: BLE001 - ImportError, or Pillow/pystray failing to start
        return NullTray()
