"""`tacheles run`: the background process that makes the hotkeys work on Windows.

On Linux a GNOME shortcut runs `tacheles toggle`, one process per press, and the state machine in
session.py hands a recording from one process to the next through files. Windows has no such
shortcut runner, so this one process does it: a low-level keyboard hook (pynput, which needs no
administrator rights) matches the configured chords, and each match runs the very same
`Session.toggle` / `Session.cancel` on its own thread, as a separate process would on Linux. The
lock, the state file, the kept recordings and the silence guard therefore behave identically,
including the errors: pressing the hotkey while a clip is still being transcribed says so.

The hook callback only matches and queues. Windows silently removes a low-level hook whose
callback is slow, so nothing that can block (a recording starting, a transcription) runs on it.

`tacheles run` without --foreground starts a copy of itself with no console window and returns,
which is what the Start-menu and Startup shortcuts do. A named mutex keeps it to one per user.
"""

from __future__ import annotations

import contextlib
import logging
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

from .. import config as cfg_module
from .. import history, historyui, keep, network, output, session, transcribe, windows
from ..config import Config, data_dir, secure_dir
from ..desktop import control, instance, startup
from . import hotkeys, notify, tray

log = logging.getLogger("tacheles.agent")

MUTEX_NAME = "Local\\tacheles-agent"
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
LLKHF_INJECTED, LLKHF_LOWER_IL_INJECTED = 0x10, 0x02
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
ERROR_ALREADY_EXISTS = 183
SYNCHRONIZE = 0x00100000

_mutex = None  # held for the life of the agent; Windows frees it when the process ends


# --------------------------------------------------------------------------- one per user


def _kernel32():
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    k.CreateMutexW.restype = wintypes.HANDLE
    k.OpenMutexW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    k.OpenMutexW.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    return k


def is_running() -> bool:
    """Whether a `tacheles run` is already up for this user."""
    try:
        k = _kernel32()
    except (AttributeError, OSError):
        return False
    handle = k.OpenMutexW(SYNCHRONIZE, False, MUTEX_NAME)
    if not handle:
        return False
    k.CloseHandle(handle)
    return True


def _claim() -> bool:
    """Take the one-per-user mutex. False when another agent holds it."""
    global _mutex
    import ctypes

    k = _kernel32()
    handle = k.CreateMutexW(None, False, MUTEX_NAME)
    if handle and ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        k.CloseHandle(handle)
        return False
    _mutex = handle
    instance.claim(secure_dir(data_dir()))
    return True


def _release() -> None:
    global _mutex
    instance.release(secure_dir(data_dir()))
    if _mutex:
        with contextlib.suppress(Exception):
            _kernel32().CloseHandle(_mutex)
        _mutex = None


# --------------------------------------------------------------------------- starting


def self_command(cfg: Config) -> list[str]:
    """How to run this same tacheles again: the exe when frozen, else this Python."""
    argv = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "tacheles"]
    if cfg.source_path:
        argv += ["--config", str(cfg.source_path)]
    return argv


def launch(cfg: Config) -> bool:
    """Start `tacheles run --foreground` with no console window, detached from this one."""
    argv = [*self_command(cfg), "run", "--foreground"]
    flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    # Leave the terminal's job object if it allows that, so closing the terminal does not end
    # tacheles with it; some jobs forbid it, and then plain is fine.
    for extra in (CREATE_BREAKAWAY_FROM_JOB, 0):
        try:
            subprocess.Popen(
                argv,
                creationflags=flags | extra,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                cwd=str(Path.home()),
            )
            return True
        except OSError:
            continue
    return False


def run(cfg: Config, foreground: bool = False) -> int:
    hint = hotkeys.describe(hotkeys.configured(cfg).get("toggle", ""))
    if is_running():
        _report_other_instance()
        return 0
    if not foreground:
        if not launch(cfg):
            print("tacheles: could not start the background app", file=sys.stderr)
            return 1
        if not startup.confirm_started(is_running):
            return startup.report_failure(secure_dir(data_dir()) / "agent.log")
        print("tacheles is running in the background, with an icon in the notification area.")
        if hint:
            print(f"Press {hint} to dictate, and again to transcribe and paste.")
        return 0
    if not _claim():
        _report_other_instance()
        return 0
    _setup_logging(echo=sys.stderr is not None and sys.stderr.isatty())
    # This process was started by the Startup shortcut or a LaunchAgent, so it inherited no
    # proxy a shell may have exported. Put what the config says into its own environment before
    # anything makes a request.
    if applied := network.apply(cfg):
        log.info("network: %s", ", ".join(sorted(applied)))
    try:
        return Agent(cfg).serve()
    finally:
        _release()


def _report_other_instance() -> None:
    """Say which copy holds the hotkey, not merely that one does.

    "already running" sent someone chasing a broken install for an afternoon when what was
    actually holding the hotkey was an exe from an earlier version, started by a Startup shortcut
    nobody remembered, failing on every press.
    """
    running = instance.read(secure_dir(data_dir()))
    if running is not None and running.is_same_install:
        print(f"tacheles is running (pid {running.pid}).")
        return
    print("tacheles is already running.")
    print(f"  {instance.stale_shortcut_hint(running, secure_dir(data_dir()))}")


def _setup_logging(echo: bool) -> None:
    """agent.log next to the history. It records what happened, never what was said or the key."""
    from logging.handlers import RotatingFileHandler

    path = secure_dir(data_dir()) / "agent.log"
    handler = RotatingFileHandler(path, maxBytes=512_000, backupCount=1, encoding="utf-8")
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handler.setFormatter(fmt)
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.WARNING)
    logging.getLogger("tacheles").setLevel(logging.INFO)
    if echo:
        console = logging.StreamHandler()
        console.setFormatter(fmt)
        root.addHandler(console)

    def log_thread_crash(args) -> None:
        log.error("thread %s died", args.thread, exc_info=(args.exc_type, args.exc_value, None))

    threading.excepthook = log_thread_crash


# --------------------------------------------------------------------------- the agent


class Agent:
    def __init__(self, cfg: Config, tray_factory=tray.make) -> None:
        self.cfg = cfg
        self.bindings = hotkeys.configured(cfg)
        self.matcher = hotkeys.ChordMatcher(
            self.bindings, key_state=hotkeys.async_key_state if windows.ACTIVE else None
        )
        self.hint = hotkeys.describe(self.bindings.get("toggle", ""))
        self.tray = tray_factory(self._menu())
        self.tray.idle_text = f"{self.hint} to dictate" if self.hint else "no dictation hotkey set"
        self.notifier = notify.TrayNotifier(cfg, self.tray, hint=self.hint)
        self.listener = None
        self._actions: queue.Queue[str | None] = queue.Queue()
        self.control = control.Server(self.control_action)

    # ------------------------------------------------------------------ the hook

    def on_key(self, msg: int, data) -> bool:
        """pynput's win32_event_filter. Returns False so pynput does no work of its own on the
        event: its key translation calls ToUnicode, which upsets dead keys (^ ´ `) on a German
        layout."""
        swallow = False
        try:
            if data.flags & (LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED):
                return False  # our own Ctrl+V, or another program's synthetic input
            if msg in (WM_KEYDOWN, WM_SYSKEYDOWN):
                down = True
            elif msg in (WM_KEYUP, WM_SYSKEYUP):
                down = False
            else:
                return False
            name, swallow = self.matcher.feed(int(data.vkCode), down)
            if name:
                self._actions.put(name)
        except Exception:  # noqa: BLE001 - an exception here would stop pynput's listener
            log.exception("key handler failed")
            swallow = False
        if swallow and self.listener is not None:
            self.listener.suppress_event()  # raises; pynput catches it and drops the key
        return False

    def _dispatch(self) -> None:
        while (name := self._actions.get()) is not None:
            threading.Thread(target=self.handle, args=(name,), name=f"tacheles-{name}").start()

    # ------------------------------------------------------------------ actions

    def _session(self, cfg: Config | None = None) -> session.Session:
        return session.Session(cfg or self.cfg, notifier=self.notifier)

    def handle(self, name: str) -> None:
        """One hotkey press. The same calls `tacheles toggle` and `tacheles cancel` make."""
        if name == "cancel":
            try:
                self._session().cancel()
            except Exception as exc:  # noqa: BLE001
                self._failed(exc)
            return
        profile = None if name == "toggle" else name
        try:
            result = self._session().toggle(profile)
        except Exception as exc:  # noqa: BLE001 - every failure is reported, none kills the agent
            self._failed(exc)
            return
        if result is None:
            log.info("recording (%s)", profile or "default profile")
            self._arm_autostop(session.read_state().started_at)
            return
        res, delivery = result
        log.info(
            "transcribed %.1fs with %s in %.1fs: %s",
            res.audio_seconds,
            res.model,
            res.latency_s,
            delivery.detail,
        )

    def _failed(self, exc: BaseException) -> None:
        message = str(exc) or type(exc).__name__
        kept = session.kept_path(exc)
        log.warning("dictation failed: %s%s", message, f" (kept {kept})" if kept else "")
        self.notifier.failed(message, kept)

    def _arm_autostop(self, started_at: float) -> None:
        """The Linux `_reap` watchdog, as a timer: a forgotten recording stops itself."""
        limit = int(self.cfg.audio.get("max_seconds", 600) or 0)
        if limit <= 0 or not started_at:
            return
        timer = threading.Timer(limit, self._autostop, args=(started_at, limit))
        timer.daemon = True
        timer.start()

    def _autostop(self, started_at: float, limit: int) -> None:
        st = session.read_state()
        if st.state != session.RECORDING or st.started_at != started_at:
            return  # finished normally, or a later recording
        limit_txt = f"{limit // 60}m{limit % 60:02d}s"
        s = self._session()
        if self.cfg.audio.get("max_seconds_action", "transcribe") == "discard":
            s.cancel()
            self.notifier.info(
                "Recording auto-stopped", f"Hit the {limit_txt} safety limit; discarded."
            )
            return
        self.notifier.info(
            "Recording auto-stopped", f"Hit the {limit_txt} safety limit; transcribing."
        )
        try:
            s.stop()
        except Exception as exc:  # noqa: BLE001
            self._failed(exc)

    # ------------------------------------------------------------------ tray menu

    def _menu(self):
        return [
            # First, as on macOS: when a hotkey is taken by another application this is the way in.
            (self._dictate_label, lambda: self.handle("toggle"), None),
            ("-", None, None),
            ("Cancel recording", lambda: self.handle("cancel"), self._recording),
            ("Copy last transcript", self.copy_last, None),
            ("Recent transcripts", tray.submenu(self._recent_items), None),
            ("Open history…", self.open_history, None),
            ("Transcribe the failed recording", self.retry_failed, self._has_failed),
            ("-", None, None),
            ("Open saved recordings", self.open_recordings, None),
            ("Edit settings", self.edit_settings, None),
            ("Network setup…", self.network_setup, None),
            ("Reload settings", self.reload, None),
            ("-", None, None),
            ("Quit tacheles", self.quit, None),
        ]

    def _dictate_label(self) -> str:
        """Whichever half of the toggle comes next, so the menu reads as an instruction rather
        than as a state to decode."""
        return "Stop and transcribe" if self._recording() else "Start dictation"

    def _recent_items(self):
        """The last ten transcripts, rebuilt each time the menu opens so it is never stale."""
        rows = historyui.recent()
        if not rows:
            return [("no transcripts yet", lambda: None, lambda: False)]
        return [(row.label, self._copier(row), None) for row in rows]

    def _copier(self, row):
        def copy_it() -> None:
            if historyui.copy(row):
                self.tray.show("done", f"Copied: {row.preview[:50]}")
            else:
                self.tray.show("error", "Could not reach the clipboard")

        return copy_it

    def open_history(self) -> None:
        """Open the transcripts window as its own process.

        Its own process because tkinter wants the main thread and the tray icon already has it —
        on macOS AppKit insists. Running it as `tacheles history --window` also means the window
        is identical however it was opened, and keeps working when the tray does not load at all.
        """
        argv = [*self_command(self.cfg), "history", "--window"]
        flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        with contextlib.suppress(OSError):
            subprocess.Popen(
                argv,
                creationflags=flags,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )

    def _recording(self) -> bool:
        return session.read_state().state == session.RECORDING

    def _has_failed(self) -> bool:
        return keep.latest_unfinished() is not None

    def copy_last(self) -> None:
        rows = history.tail(1)
        if rows and output.copy_to_clipboard(rows[-1].get("text", "")):
            self.tray.show("done", "Last transcript copied")
        else:
            self.tray.show("error", "No transcript to copy yet")

    def retry_failed(self) -> None:
        """Transcribe the newest failed recording onto the clipboard.

        Clipboard only: a click on the tray takes the focus away from the window you were in, so
        a paste would land on the taskbar.
        """
        entry = keep.latest_unfinished()
        if entry is None:
            self.tray.show("idle", "No failed recording")
            return
        quiet = Config(dict(self.cfg.data), self.cfg.source_path)
        quiet.data["general"] = {**self.cfg.general, "output_mode": "clipboard"}
        try:
            self._session(quiet).retry(entry["path"])
        except Exception as exc:  # noqa: BLE001
            self._failed(exc)

    def open_recordings(self) -> None:
        with contextlib.suppress(OSError):
            os.startfile(keep.recordings_dir())  # noqa: S606 - opens Explorer on our own folder

    def edit_settings(self) -> None:
        path = cfg_module.config_path()
        if not path.exists():
            from ..cli import _default_config_toml

            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_default_config_toml(), encoding="utf-8")
        with contextlib.suppress(OSError):
            subprocess.Popen(["notepad.exe", str(path)])

    def network_setup(self) -> None:
        """Show the network guide.

        Written to a text file and opened with whatever handles plain text, rather than spawning a
        terminal. The commands are still there to copy, it needs no shell, and on a managed machine
        a dictation tool opening a terminal window is one more thing somebody has to explain.
        """
        path = secure_dir(data_dir()) / "network-setup.txt"
        try:
            lines = network.guide_lines(self.cfg)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            self.tray.show("error", f"Could not write the guide: {exc}")
            return
        self._open_text(path)

    def _open_text(self, path) -> None:
        with contextlib.suppress(Exception):
            os.startfile(str(path))  # noqa: S606 - a text file this process just wrote

    def reload(self) -> None:
        """Start a fresh agent with the edited settings, then leave."""
        self._stop_hook()
        _release()
        if launch(self.cfg):
            self.quit()
        else:
            self.notifier.error("Could not restart tacheles; start it from the Start menu")

    def quit(self, cancel: bool = True) -> None:
        if cancel and self._recording():
            with contextlib.suppress(Exception):
                self._session().cancel()  # a recording in progress is kept, not lost
        self._stop_hook()
        self._actions.put(None)
        self.tray.stop()

    def _stop_hook(self) -> None:
        with contextlib.suppress(Exception):
            self.control.stop()
        if self.listener is not None:
            with contextlib.suppress(Exception):
                self.listener.stop()

    # ------------------------------------------------------------------ control channel

    def control_action(self, action: str, profile: str | None) -> control.Reply:
        """An instruction from `tacheles toggle` and friends in another process.

        Routed through the same Session the hotkey uses, and arming the same auto-stop, so a
        recording started this way is not a different kind of recording.
        """
        return control.perform(
            action,
            profile,
            self._session,
            on_recording=lambda: self._arm_autostop(session.read_state().started_at),
        )

    # ------------------------------------------------------------------ main loop

    def serve(self) -> int:
        try:
            from pynput import keyboard

            self.listener = keyboard.Listener(win32_event_filter=self.on_key)
            self.listener.start()
            self.listener.wait()
        except Exception as exc:  # noqa: BLE001
            log.exception("keyboard hook could not be installed")
            self.notifier.error(f"The keyboard hook could not be installed: {exc}")
            return 1
        threading.Thread(target=self._dispatch, name="tacheles-dispatch", daemon=True).start()
        if not self.control.start():
            log.warning("`tacheles toggle` from another terminal will not reach this app")

        for name, problem in self.matcher.errors.items():
            self.notifier.info(f"Hotkey {name} ignored", problem)
        log.info(
            "started; hotkeys: %s",
            ", ".join(f"{n}={hotkeys.describe(t)}" for n, t in self.matcher_texts().items()),
        )
        if not transcribe.using_local(self.cfg) and not transcribe.find_api_key(self.cfg)[0]:
            self.notifier.info("No OpenAI API key", "Run `tacheles setup` in a terminal.")

        self.tray.run(on_ready=lambda: self.tray.show("idle", self.tray.idle_text))
        self._stop_hook()
        log.info("stopped")
        return 0

    def matcher_texts(self) -> dict[str, str]:
        return {name: chord.text for name, chord in self.matcher.chords.items()}
