"""`tacheles run`: the background process that makes the hotkeys work on macOS.

On Linux a GNOME shortcut runs `tacheles toggle`, one process per press, and the state machine in
session.py hands a recording from one process to the next through files. macOS has no such
shortcut runner, so this one process does it: a CGEvent tap through pynput matches the configured
chords, and each match runs the very same `Session.toggle` / `Session.cancel` on its own thread,
as a separate process would on Linux. The lock, the state file, the kept recordings and the
silence guard therefore behave identically, including the errors.

The tap callback only matches and queues. macOS disables an event tap whose callback is slow —
and unlike Windows it does not always re-enable it — so nothing that can block (a recording
starting, a transcription) runs on it.

Two things differ from the Windows agent beyond the API names:

* The tap needs Input Monitoring, and nothing can grant it from here. If it is missing, the
  listener starts and simply never sees a key, which looks exactly like a broken hotkey, so the
  permissions are checked first and said out loud.
* One instance per user is a flock on a file rather than a named mutex, which also means a stale
  lock cannot outlive the process that held it.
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
from .. import history, historyui, keep, network, output, session, transcribe
from ..config import Config, data_dir, secure_dir
from ..desktop import control, instance, startup
from . import carbonkeys, hotkeys, notify, permissions, tray

try:
    import fcntl
except ImportError:  # Windows, where this module is only ever imported by its own tests
    fcntl = None

log = logging.getLogger("tacheles.agent")

# Quartz event types: kCGEventKeyDown, kCGEventKeyUp, kCGEventFlagsChanged.
KEY_DOWN, KEY_UP, FLAGS_CHANGED = 10, 11, 12

_lock_handle = None  # held for the life of the agent; the kernel frees it when the process ends


# --------------------------------------------------------------------------- one per user


def lock_path() -> Path:
    return secure_dir(data_dir()) / "agent.lock"


def _read_pid() -> int | None:
    with contextlib.suppress(OSError, ValueError):
        return int(lock_path().read_text().strip() or 0) or None
    return None


def is_running() -> bool:
    """Whether a `tacheles run` is already up for this user.

    Asked by taking the lock and giving it straight back: a lock file whose holder has died is
    free again immediately, so this cannot be fooled by a stale file the way a pid check can.
    """
    path = lock_path()
    if not path.exists():
        return False
    try:
        fh = path.open("a+")
    except OSError:
        return False
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True  # somebody holds it
    else:
        fcntl.flock(fh, fcntl.LOCK_UN)
        return False
    finally:
        fh.close()


def _claim() -> bool:
    """Take the one-per-user lock. False when another agent holds it."""
    global _lock_handle

    path = lock_path()
    try:
        fh = path.open("a+")
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    with contextlib.suppress(OSError):
        fh.seek(0)
        fh.truncate()
        fh.write(f"{os.getpid()}\n")
        fh.flush()
    _lock_handle = fh
    instance.claim(secure_dir(data_dir()))
    return True


def _release() -> None:
    global _lock_handle

    instance.release(secure_dir(data_dir()))
    if _lock_handle is not None:
        with contextlib.suppress(OSError):
            fcntl.flock(_lock_handle, fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            _lock_handle.close()
        _lock_handle = None


# --------------------------------------------------------------------------- starting


def self_command(cfg: Config) -> list[str]:
    """How to run this same tacheles again: the frozen binary, else this Python."""
    argv = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "tacheles"]
    if cfg.source_path:
        argv += ["--config", str(cfg.source_path)]
    return argv


def launch(cfg: Config) -> bool:
    """Start `tacheles run --foreground` detached, so closing the terminal does not end it."""
    argv = [*self_command(cfg), "run", "--foreground"]
    try:
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,  # its own session, so no SIGHUP when the terminal closes
            cwd=str(Path.home()),
        )
    except OSError:
        return False
    return True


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
        print("tacheles is running in the background, with an icon in the menu bar.")
        if hint:
            print(f"Press {hint} to dictate, and again to transcribe and paste.")
        _warn_about_permissions()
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
    """Say which copy holds the hotkey, not merely that one does."""
    running = instance.read(secure_dir(data_dir()))
    if running is not None and running.is_same_install:
        print(f"tacheles is running (pid {running.pid}).")
        return
    print("tacheles is already running.")
    print(f"  {instance.stale_shortcut_hint(running, secure_dir(data_dir()))}")


def _warn_about_permissions() -> None:
    """Say what macOS has not allowed yet, while there is still a terminal to say it in."""
    gaps = [p for p in permissions.missing() if p.status != permissions.UNKNOWN]
    if not gaps:
        return
    print("")
    print("macOS has not granted everything tacheles needs:")
    for gap in gaps:
        print(f"  {gap.name.replace('_', ' ')}: {gap.how_to_fix()}")
    print("  `tacheles doctor` checks these again once you have.")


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
        self.matcher = hotkeys.ChordMatcher(self.bindings)
        self.hint = hotkeys.describe(self.bindings.get("toggle", ""))
        self.tray = tray_factory(self._menu())
        self.tray.idle_text = f"{self.hint} to dictate" if self.hint else "no dictation hotkey set"
        self.notifier = notify.TrayNotifier(cfg, self.tray, hint=self.hint)
        self.listener = None
        self._actions: queue.Queue[str | None] = queue.Queue()
        self._quartz = None
        self.registrar = None
        self._registered: set[str] = set()
        self.control = control.Server(self.control_action)

    # ------------------------------------------------------------------ the tap

    def on_key(self, event_type: int, event):
        """pynput's darwin_intercept. Return the event to pass it on, None to swallow it.

        The keycode and the modifier flags both come off the CGEvent, so the modifier state is
        the one macOS itself recorded for this keystroke rather than one counted from earlier
        events. pynput's own key translation is bypassed for the same reason the Windows half
        bypasses it: it resolves a character, and a chord is about a physical key.
        """
        try:
            if event_type == FLAGS_CHANGED:
                return event  # modifiers come with every event; nothing to track
            if event_type == KEY_DOWN:
                down = True
            elif event_type == KEY_UP:
                down = False
            else:
                return event
            quartz = self._load_quartz()
            if quartz is None:
                return event
            code = int(quartz.CGEventGetIntegerValueField(event, quartz.kCGKeyboardEventKeycode))
            held = hotkeys.held_from_flags(int(quartz.CGEventGetFlags(event)))
            name, swallow = self.matcher.feed(code, down, held=held)
            if name:
                self._actions.put(name)
        except Exception:  # noqa: BLE001 - an exception here would stop the tap for good
            log.exception("key handler failed")
            return event
        return None if swallow else event

    def _load_quartz(self):
        if self._quartz is None:
            with contextlib.suppress(ImportError):
                import Quartz

                self._quartz = Quartz
        return self._quartz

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

    # ------------------------------------------------------------------ menu

    def _menu(self):
        return [
            # First, and before the hotkey-shaped items, because on a managed Mac this may be the
            # only way in: a registered hotkey can be refused by whatever already owns the chord,
            # and the keyboard tap needs a permission an administrator has to grant.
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
        """One item that is whichever half of the toggle comes next, so the menu reads as an
        instruction rather than as a state to decode."""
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
        with contextlib.suppress(OSError):
            subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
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

        Clipboard only: clicking the menu bar takes the focus away from the window you were in,
        so a paste would land somewhere you did not mean.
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

    def _open(self, *args: str) -> None:
        with contextlib.suppress(OSError):
            subprocess.Popen(
                ["open", *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def open_recordings(self) -> None:
        self._open(str(keep.recordings_dir()))

    def edit_settings(self) -> None:
        path = cfg_module.config_path()
        if not path.exists():
            from ..cli import _default_config_toml

            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_default_config_toml(), encoding="utf-8")
        self._open("-t", str(path))  # -t: the default editor for plain text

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
        self._open("-t", str(path))  # -t: the default editor for plain text

    def reload(self) -> None:
        """Start a fresh agent with the edited settings, then leave."""
        self._stop_hook()
        _release()
        if launch(self.cfg):
            self.quit()
        else:
            self.notifier.error("Could not restart tacheles; run `tacheles run` again")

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
        if self.registrar is not None:
            with contextlib.suppress(Exception):
                self.registrar.stop()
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

    # ------------------------------------------------------------------ hotkeys

    def _register_hotkeys(self) -> set[str]:
        """Register what Carbon can take. Returns the names it could not, for the tap to cover."""
        self._registered = set()
        chords = dict(self.matcher.chords)
        if not chords:
            return set()
        registrar = carbonkeys.Registrar(on_fire=self._actions.put)
        if not registrar.start():
            log.info("registered hotkeys unavailable; the keyboard tap will be used")
            return set(chords)
        self.registrar = registrar
        for name, chord in chords.items():
            if registrar.register(name, chord):
                self._registered.add(name)
                log.info("registered %s = %s without a keyboard tap", name, chord.text)
        for problem in registrar.errors.values():
            log.info("not registered: %s", problem)
        return set(chords) - self._registered

    def _install_tap(self) -> bool:
        """Install the CGEvent tap, for chords Carbon could not register. False if it cannot be."""
        if permissions.input_monitoring().status == permissions.DENIED:
            log.info("Input Monitoring is denied; not attempting the keyboard tap")
            return False
        try:
            from pynput import keyboard

            self.listener = keyboard.Listener(darwin_intercept=self.on_key, suppress=False)
            self.listener.start()
            self.listener.wait()
        except Exception as exc:  # noqa: BLE001
            log.exception("the keyboard tap could not be installed")
            self.notifier.info("The keyboard tap could not be installed", str(exc))
            return False
        return True

    # ------------------------------------------------------------------ main loop

    def serve(self) -> int:
        # Registered hotkeys first, and the tap only for what is left. A registered hotkey needs no
        # Input Monitoring, which on a managed Mac is a permission nobody without an administrator
        # password can grant -- so on such a machine this is the difference between a working
        # dictation tool and a menu-bar icon that cannot hear its own shortcut.
        unregistered = self._register_hotkeys()
        if unregistered and not self._install_tap():
            if not self._registered:
                self.notifier.error(
                    "No hotkey could be set up",
                    "Use the menu-bar icon to start and stop dictation.",
                )
            else:
                missed = ", ".join(sorted(unregistered))
                self.notifier.info(f"Hotkey {missed} needs Input Monitoring", "The others work.")
        threading.Thread(target=self._dispatch, name="tacheles-dispatch", daemon=True).start()
        if not self.control.start():
            log.warning("`tacheles toggle` from another terminal will not reach this app")

        for name, problem in self.matcher.errors.items():
            self.notifier.info(f"Hotkey {name} ignored", problem)
        log.info(
            "started; hotkeys: %s",
            ", ".join(f"{n}={hotkeys.describe(t)}" for n, t in self.matcher.texts().items()),
        )
        self._report_permissions()
        if not transcribe.using_local(self.cfg) and not transcribe.find_api_key(self.cfg)[0]:
            self.notifier.info("No OpenAI API key", "Run `tacheles setup` in a terminal.")

        self.tray.run(on_ready=lambda: self.tray.show("idle", self.tray.idle_text))
        self._stop_hook()
        log.info("stopped")
        return 0

    def _report_permissions(self) -> None:
        """Say which permissions are missing, once, as a banner that can be read later.

        Only the definite answers: UNKNOWN means the check itself could not run, and nagging
        about a permission that may well be granted is how a user learns to ignore banners.
        """
        for gap in permissions.missing():
            if gap.status == permissions.UNKNOWN:
                continue
            log.warning("permission %s: %s", gap.name, gap.status)
            self.notifier.info(
                f"macOS has not allowed {gap.name.replace('_', ' ')}",
                f"{gap.how_to_fix()}. Needed for {permissions.NEEDED_FOR[gap.name]}.",
            )
