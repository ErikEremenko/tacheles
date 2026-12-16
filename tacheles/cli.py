"""Command line interface."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import (
    __version__,
    audio,
    correct,
    doctor,
    history,
    host,
    keep,
    keys,
    network,
    output,
    session,
    transcribe,
)
from . import config as cfg_module
from .config import (
    DEFAULTS,
    Config,
    ConfigError,
    config_path,
    list_profiles,
    load_config,
    resolve_profile,
)


def _use_colour(stream=None) -> bool:
    """Colour only when a human is looking at it.

    Honours NO_COLOR (https://no-color.org) and never colours a pipe, so
    `tacheles check ... | pbcopy` gets clean text.
    """
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    return hasattr(stream, "isatty") and stream.isatty()


GREEN, AMBER, DIM, RESET = "\033[1;32m", "\033[1;33m", "\033[2m", "\033[0m"


def _highlight(text: str, applied, suggested, colour: bool) -> str:
    """Mark corrected words in the output so the change is visible at a glance."""
    if not colour:
        return text
    spans: list[tuple[str, str]] = [(c.after, GREEN) for c in applied]
    spans += [(c.before, AMBER) for c in suggested]
    # Longest first, so a term is not highlighted inside another highlight.
    for needle, colour_code in sorted(spans, key=lambda x: -len(x[0])):
        if not needle or f"{colour_code}{needle}{RESET}" in text:
            continue
        text = re.sub(
            rf"(?<!\w){re.escape(needle)}(?!\w)",
            lambda m, c=colour_code: f"{c}{m.group(0)}{RESET}",
            text,
            count=0,
        )
    return text


def _err(msg: str) -> int:
    print(f"tacheles: {msg}", file=sys.stderr)
    return 1


def launcher_command() -> str:
    """Absolute command line for hotkeys.

    A GNOME shortcut runs with the session's PATH, not a login shell's, so the path must be
    absolute and must not depend on a virtualenv being "activated".
    """
    candidate = Path(sys.executable).parent / "tacheles"
    if candidate.exists():
        return str(candidate)
    if found := shutil.which("tacheles"):
        return found
    return f"{sys.executable} -m tacheles"


# --------------------------------------------------------------------------- commands


def _self_argv(cfg: Config) -> list[str]:
    """How to run this same tacheles again, with the same config."""
    argv = [sys.executable, "-m", "tacheles"]
    if cfg.source_path:
        argv += ["--config", str(cfg.source_path)]
    return argv


def _fail(s: session.Session, cfg: Config, exc: Exception, prefix: str = "") -> int:
    """Report a failed dictation. When its recording was saved, say where and offer a retry."""
    msg = f"{prefix}{exc}"
    kept = session.kept_path(exc)
    if kept is None:
        s.notifier.error(msg)
        return _err(msg)
    s.notifier.error_with_retry(msg, [*_self_argv(cfg), "retry", str(kept)])
    return _err(f"{msg}\nThe recording is saved: {kept}\nTranscribe it with: tacheles retry")


#: `tacheles config edit` falls back to this when $EDITOR is unset. macOS gets `open -t`, which
#: hands the file to whatever is registered for plain text rather than assuming a terminal editor.
_DEFAULT_EDITOR = {"windows": ["notepad"], "macos": ["open", "-t"]}


def _ask_the_background_app(action: str, profile: str | None = None) -> int:
    """Hand one instruction to the running `tacheles run` and print what it says.

    On Windows and macOS the recording lives inside that one process, so these four commands used
    to refuse outright. That made them platform-specific for a reason the user has no interest in:
    a script or a Stream Deck button that worked on Linux failed on the other two. Now the
    instruction is forwarded over a local socket or named pipe, and the command behaves the same
    everywhere -- including printing the transcript, which is what the Linux one does.
    """
    from .desktop import control

    try:
        reply = control.request(action, profile)
    except control.ControlError as exc:
        icon = "menu-bar icon" if host.active() == "macos" else "tray icon"
        return _err(
            f"could not reach the background app ({exc}). Start it with `tacheles run`, or press "
            f"the hotkey (`tacheles hotkeys` lists them) or use its {icon}."
        )
    if not reply.ok:
        return _err(reply.detail or "the background app refused")
    if reply.text:
        print(reply.text)
        print(f"\n[{reply.detail}]", file=sys.stderr)
    else:
        print(reply.detail)
    return 0


def cmd_toggle(args, cfg: Config) -> int:
    if host.active() is not None:
        return _ask_the_background_app("toggle", args.profile)
    s = session.Session(cfg)
    try:
        result = s.toggle(args.profile)
    except (session.SessionError, transcribe.TranscribeError, audio.AudioError) as exc:
        return _fail(s, cfg, exc)
    if result is None:
        print("recording… press the hotkey again to transcribe")
        return 0
    res, delivery = result
    print(res.text)
    print(
        f"\n[{res.model} · {res.audio_seconds:.1f}s audio · {res.latency_s:.1f}s · {delivery.detail}]",
        file=sys.stderr,
    )
    return 0


def cmd_start(args, cfg: Config) -> int:
    if host.active() is not None:
        return _ask_the_background_app("start", args.profile)
    s = session.Session(cfg)
    try:
        st = s.start(args.profile)
    except (session.SessionError, audio.AudioError) as exc:
        return _err(str(exc))
    print(f"recording (profile: {st.profile})")
    return 0


def cmd_stop(args, cfg: Config) -> int:
    if host.active() is not None:
        return _ask_the_background_app("stop", args.profile)
    s = session.Session(cfg)
    try:
        res, delivery = s.stop(args.profile)
    except (session.SessionError, transcribe.TranscribeError, audio.AudioError) as exc:
        return _fail(s, cfg, exc)
    print(res.text)
    print(f"\n[{res.model} · {res.audio_seconds:.1f}s · {delivery.detail}]", file=sys.stderr)
    return 0


def cmd_cancel(args, cfg: Config) -> int:
    if host.active() is not None:
        return _ask_the_background_app("cancel")
    s = session.Session(cfg)
    print("cancelled" if s.cancel() else "nothing to cancel")
    return 0


def cmd_status(args, cfg: Config) -> int:
    st = session.Session(cfg).status()
    if args.json:
        print(json.dumps(st))
    else:
        print(
            f"{st['state']}"
            + (
                f" · {st['elapsed']:.1f}s · profile {st['profile']}"
                if st["state"] != "idle"
                else ""
            )
        )
    return 0


def cmd_reap(args, cfg: Config) -> int:
    """Hidden watchdog: auto-stop a recording that has run past the configured limit.

    Spawned detached when a recording starts. It re-checks the live state before acting, so it
    can never interfere with a later recording that happens to reuse the same PID.
    """
    deadline = time.monotonic() + args.after
    while time.monotonic() < deadline:
        time.sleep(1.0)
        st = session.read_state()
        if st.state != session.RECORDING or st.pid != args.pid:
            return 0  # finished normally, or a different recording — nothing to do
    st = session.read_state()
    if st.state != session.RECORDING or st.pid != args.pid:
        return 0

    action = cfg.audio.get("max_seconds_action", "transcribe")
    s = session.Session(cfg)
    limit_txt = f"{args.after // 60}m{args.after % 60:02d}s"
    if action == "discard":
        s.cancel()
        s.notifier.info("Recording auto-stopped", f"Hit the {limit_txt} safety limit; discarded.")
        return 0
    s.notifier.info("Recording auto-stopped", f"Hit the {limit_txt} safety limit; transcribing.")
    try:
        res, delivery = s.stop()
    except Exception as exc:  # noqa: BLE001
        _fail(s, cfg, exc, prefix="Auto-stop failed: ")
        return 1
    print(res.text)
    return 0


def cmd_calibrate(args, cfg: Config) -> int:
    """Measure the ambient noise floor and set a silence threshold that suits this room.

    A fixed default cannot work everywhere: the same microphone measured RMS 5 in a quiet room
    and RMS 126 with a fan running. The guard exists only to avoid paying to transcribe silence,
    so it is set conservatively above the measured floor - blocking real speech is far worse
    than an occasional wasted fraction of a cent.
    """
    seconds = args.seconds
    print(f"Stay quiet for {seconds} seconds while I measure the background noise…")
    wav = session.runtime_dir() / "calibrate.wav"
    pid = session.runtime_dir() / "calibrate.pid"
    # The same resolution a dictation uses. Without it, calibrating on the shipped default
    # recorded from a device literally named "builtin", which is to say from nothing.
    candidates = audio.recording_candidates(cfg.audio)
    rec = audio.Recorder(
        wav,
        pid,
        backend=cfg.audio.get("backend", "auto"),
        rate=int(cfg.audio.get("rate", 16000)),
        channels=int(cfg.audio.get("channels", 1)),
        source=(candidates[0] if candidates else None),
        warmup_ms=int(cfg.audio.get("warmup_ms", 150)),
        candidates=candidates,
    )
    try:
        rec.start()
        for remaining in range(seconds, 0, -1):
            print(f"  {remaining}… ", end="", flush=True)
            time.sleep(1)
        print()
        result = rec.stop()
    except audio.AudioError as exc:
        return _err(str(exc))
    finally:
        with contextlib.suppress(OSError):
            wav.unlink()

    floor = result.rms
    threshold = max(int(floor * 2.5), 25)
    print(f"\nambient noise floor : RMS {floor} (peak {result.peak})")
    print(f"silence threshold   : {threshold}")
    if args.dry_run:
        print("\n(dry run - nothing written)")
        return 0
    path = cfg_module.set_value("audio", "silence_rms", threshold)
    print(f"written to {path}")
    print("\nAnything quieter than this is treated as silence and never uploaded.")
    return 0


def cmd_transcribe(args, cfg: Config) -> int:
    path = Path(args.file).expanduser()
    if not path.exists():
        return _err(f"no such file: {path}")
    profile = resolve_profile(cfg, args.profile)
    try:
        client = transcribe.get_client(cfg)
        res = transcribe.transcribe_file(client, path, cfg, profile, model=args.model)
        text, _ = transcribe.postprocess_text(client, res.text, cfg, profile)
    except transcribe.TranscribeError as exc:
        return _err(str(exc))
    print(text)
    if res.dropped_params:
        print(f"[dropped unsupported params: {', '.join(res.dropped_params)}]", file=sys.stderr)
    print(f"[{res.model} · {res.latency_s:.1f}s]", file=sys.stderr)
    return 0


def cmd_recordings(args, cfg: Config) -> int:
    """List kept recordings, newest first, numbered for `tacheles retry N`."""
    rows = keep.entries()[: max(1, args.n)]
    if args.json:
        print(json.dumps([{**r, "path": str(r["path"])} for r in rows]))
        return 0
    if not rows:
        print(f"no recordings kept (they are saved in {keep.recordings_dir()})")
        return 0
    for i, r in enumerate(rows, 1):
        when = time.strftime("%d.%m %H:%M", time.localtime(r["mtime"]))
        dur = r.get("duration_s")
        dur_txt = f"{dur:6.1f}s" if isinstance(dur, (int, float)) else "      ?"
        level = r.get("rms")
        level_txt = f"level {level:<5}" if isinstance(level, int) else "level ?    "
        line = f"{i:3}  {when}  {dur_txt}  {level_txt}  {r.get('status', '?'):<9}"
        if r.get("error") and r.get("status") != "done":
            err = r["error"] if len(r["error"]) <= 70 else r["error"][:67] + "..."
            line += f"  {err}"
        print(line)
        if args.paths:
            print(f"     {r['path']}")
    print(f"\nin {keep.recordings_dir()} · kept {_keep_days(cfg)} days · tacheles retry [N]")
    return 0


def _keep_days(cfg: Config) -> str:
    return str(cfg.audio.get("keep_days", keep.DEFAULT_KEEP_DAYS))


def cmd_retry(args, cfg: Config) -> int:
    """Transcribe a kept recording again: the newest unfinished one, a number from
    `tacheles recordings`, or a path."""
    if args.which is None:
        entry = keep.latest_unfinished()
        if entry is None:
            return _err("no failed recording to retry; `tacheles recordings` lists them all")
        wav = entry["path"]
    elif args.which.isdigit():
        rows = keep.entries()
        n = int(args.which)
        if not 1 <= n <= len(rows):
            return _err(f"there is no recording {n}; `tacheles recordings` lists them")
        wav = rows[n - 1]["path"]
    else:
        wav = Path(args.which).expanduser()
    if not wav.exists():
        return _err(f"no such file: {wav}")
    s = session.Session(cfg)
    try:
        res, delivery = s.retry(wav, args.profile)
    except (session.SessionError, transcribe.TranscribeError, audio.AudioError) as exc:
        s.notifier.error(str(exc))
        return _err(f"{exc}\nThe recording is still saved: {wav}")
    print(res.text)
    print(
        f"\n[{res.model} · {res.audio_seconds:.1f}s audio · {res.latency_s:.1f}s · {delivery.detail}]",
        file=sys.stderr,
    )
    return 0


def cmd_fix(args, cfg: Config) -> int:
    """Teach a correction. This is how the tool learns what fuzzy matching cannot reach."""
    profile = resolve_profile(cfg, args.profile)
    review = correct.review_alias(args.wrong, args.right, profile.keywords, profile.languages)
    when = correct.ALWAYS if args.always else (correct.CAREFUL if args.careful else review.when)
    try:
        path = correct.save_alias(args.wrong, args.right, when)
    except ValueError as exc:
        return _err(str(exc))

    print(f'"{args.wrong}" will now be corrected to "{args.right}"')
    if when == correct.CAREFUL:
        print("  only where the words around it show it was a mistranscription, because:")
    for reason in review.reasons:
        print(f"    {reason}")
    if when == correct.CAREFUL:
        print(
            "  Apply it everywhere instead with: tacheles fix --always "
            f'"{args.wrong}" "{args.right}"'
        )
    if review.target_hint:
        print("")
        print(f'  Did you mean "{review.target_hint}"? Your vocabulary spells it that way.')
        print(f'  If so: tacheles fix "{args.wrong}" "{review.target_hint}"')
    print(f"stored in {path}")
    return 0


def cmd_aliases(args, cfg: Config) -> int:
    if args.check:
        return _check_aliases(cfg)
    if args.forget:
        if correct.forget_alias(args.forget):
            print(f"forgot {args.forget!r}")
            return 0
        return _err(f"no alias for {args.forget!r}")
    learned = correct.load_aliases(include_defaults=False)
    shipped = correct.default_aliases() if cfg.data["correct"].get("default_aliases", True) else {}
    if not learned and not shipped:
        print("nothing learned yet. Teach it with: tacheles fix <misheard> <correct>")
        return 0
    if learned:
        print("learned:")
        for wrong, right in sorted(learned.items()):
            print(f"  {wrong:28s} -> {right}")
    overridden = set(learned) & set(shipped)
    if shipped and not args.learned_only:
        print("\nbuilt in:" if learned else "built in:")
        for wrong, right in sorted(shipped.items()):
            if wrong in overridden:
                continue
            print(f"  {wrong:28s} -> {right}")
    print(f"\n{len(learned)} learned, {len(shipped) - len(overridden)} built in", file=sys.stderr)
    return 0


def _check_aliases(cfg: Config) -> int:
    """Audit the aliases already stored, and change nothing.

    Deliberately read-only. These are corrections somebody taught on purpose, and rewriting them
    because a heuristic disagrees would be a worse betrayal than the bug it is trying to fix. It
    reports, and every suggestion comes with the command that would apply it.
    """
    profile = resolve_profile(cfg, None)
    rules = correct.alias_rules(include_defaults=False)
    if not rules:
        print("nothing learned yet")
        return 0

    suspects: list[tuple[str, correct.Alias, correct.AliasReview]] = []
    for wrong, rule in sorted(rules.items()):
        review = correct.review_alias(wrong, rule.to, profile.keywords, profile.languages)
        # Only worth reporting where it disagrees with how the alias is actually stored, or where
        # the target itself looks wrong.
        if review.target_hint or (review.ordinary and not rule.careful):
            suspects.append((wrong, rule, review))

    print(f"{len(rules)} learned correction(s), {len(suspects)} worth a look\n")
    if not suspects:
        print("Nothing looks risky. A correction is flagged when the misheard form is ordinary")
        print("language, when it is a word already in your vocabulary, or when the replacement")
        print("itself looks misspelled.")
        return 0

    for wrong, rule, review in suspects:
        print(f'  "{wrong}" -> "{rule.to}"')
        for reason in review.reasons:
            print(f"      {reason}")
        if review.target_hint:
            print(f'      your vocabulary spells it "{review.target_hint}"')
            print(f'      fix it with:  tacheles fix "{wrong}" "{review.target_hint}"')
        elif review.ordinary and not rule.careful:
            print(f'      restrict it with:  tacheles fix --careful "{wrong}" "{rule.to}"')
        print("")
    print("Nothing has been changed. Each line above says the command that would change it.")
    return 0


def cmd_review(args, cfg: Config) -> int:
    """Confirm or reject the suggestions from the last dictation, and learn from the answer."""
    pending = correct.read_pending()
    suggested = pending.get("suggested") or []
    if not suggested:
        print("nothing to review")
        return 0

    print("Last transcript:")
    print(f"  {pending.get('text', '')[:400]}\n")
    if pending.get("applied"):
        print("Already corrected automatically:")
        for c in pending["applied"]:
            print(f"  {c['before']} -> {c['after']}  ({c['kind']})")
        print()

    print("These look like they might be mistranscribed. Each is a real English word, so it was")
    print("NOT changed automatically. Confirming one teaches it permanently.\n")
    learned = 0
    for c in suggested:
        prompt = (
            f"  '{c['before']}' -> '{c['after']}' ({c['ratio']:.0%} similar). Correct? [y/N/q] "
        )
        try:
            answer = input(prompt).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if answer == "q":
            break
        if answer.startswith("y"):
            correct.save_alias(c["before"], c["after"])
            learned += 1
            print(f"      learned: {c['before']} -> {c['after']}")
    correct.clear_pending()
    print(f"\n{learned} correction(s) learned. They apply automatically from now on.")
    return 0


def cmd_check(args, cfg: Config) -> int:
    """Run the corrector over arbitrary text, without dictating. Useful for tuning."""
    text = args.text or sys.stdin.read()
    profile = resolve_profile(cfg, args.profile)
    if not profile.keywords:
        return _err(f"profile {profile.name!r} has no vocabulary to check against")
    result = correct.correct(
        text,
        profile.keywords,
        languages=profile.languages or (profile.language or "en",),
    )
    colour = _use_colour() and not args.no_color
    # The before/after pair is for a human reading along. Piped output stays exactly the
    # corrected text, so `tacheles check ... | wl-copy` keeps working.
    if result.applied and colour:
        print(f"{DIM}heard:{RESET}")
        print(f"  {text}")
        print(f"{DIM}wrote:{RESET}")
        print(f"  {_highlight(result.text, result.applied, result.suggested, colour)}")
    else:
        print(_highlight(result.text, result.applied, result.suggested, colour))
    if result.applied:
        print("\napplied:", file=sys.stderr)
        for c in result.applied:
            print(f"  {c.before} -> {c.after} ({c.kind}, {c.ratio:.2f})", file=sys.stderr)
    if result.suggested:
        print("\nsuggested (run `tacheles review` to confirm):", file=sys.stderr)
        for c in result.suggested:
            print(f"  {c.before} -> {c.after} ({c.ratio:.2f})", file=sys.stderr)
    return 0


EXTENSION_UUID = "tacheles@erikeremenko.github.io"


def _extension_source() -> Path:
    """The bundled extension, whether running from a checkout or an installed package."""
    here = Path(__file__).resolve().parent
    for candidate in (
        here / "gnome-extension" / EXTENSION_UUID,
        here.parent / "gnome-extension" / EXTENSION_UUID,
    ):
        if (candidate / "metadata.json").exists():
            return candidate
    raise FileNotFoundError("bundled GNOME extension not found")


def _not_needed_here(what: str) -> int:
    where = "the menu bar" if host.active() == "macos" else "the notification area"
    print(f"{what} is not needed on {host.label()}: `tacheles run` listens for the hotkeys")
    print(f"itself and shows its state in {where}. `tacheles hotkeys` lists the keys.")
    return 0


def cmd_install_indicator(args, cfg: Config) -> int:
    """Install the top-bar indicator.

    A notification cannot show that a recording is in progress: GNOME hides banners after a few
    seconds whatever expire-timeout you ask for. A panel button can, and it also gives the
    transcripts somewhere to live that outlasts the clipboard.
    """
    import shutil as _shutil

    if host.active() is not None:
        return _not_needed_here("The GNOME indicator")
    if not keys.is_gnome():
        return _err("the indicator is a GNOME Shell extension; this is not a GNOME session")
    try:
        src = _extension_source()
    except FileNotFoundError as exc:
        return _err(str(exc))

    dest = Path.home() / ".local/share/gnome-shell/extensions" / EXTENSION_UUID
    if args.uninstall:
        subprocess.run(
            ["gnome-extensions", "disable", EXTENSION_UUID], capture_output=True, check=False
        )
        enabled = keys._parse_gvariant_list(keys._get("org.gnome.shell", "enabled-extensions"))
        if EXTENSION_UUID in enabled:
            enabled.remove(EXTENSION_UUID)
            keys._set("org.gnome.shell", "enabled-extensions", keys._to_gvariant_list(enabled))
        if dest.exists():
            _shutil.rmtree(dest)
            print(f"removed {dest}")
        else:
            print("not installed")
        return 0

    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        _shutil.rmtree(dest)
    _shutil.copytree(src, dest)
    print(f"installed to {dest}")

    r = subprocess.run(
        ["gnome-extensions", "enable", EXTENSION_UUID], capture_output=True, check=False
    )
    if r.returncode == 0:
        print(f"enabled {EXTENSION_UUID}")
    else:
        # A running Wayland shell only scans for extensions at startup, so it does not yet know
        # this one exists and `gnome-extensions enable` fails. Writing the UUID straight into
        # the enabled list means it comes up enabled at the next login with nothing more to do.
        # (org.gnome.Shell.Extensions.ReloadExtension exists but is deprecated and errors out.)
        enabled = keys._parse_gvariant_list(keys._get("org.gnome.shell", "enabled-extensions"))
        if EXTENSION_UUID not in enabled:
            enabled.append(EXTENSION_UUID)
            keys._set("org.gnome.shell", "enabled-extensions", keys._to_gvariant_list(enabled))
        print("queued to enable at next login")

    state = subprocess.run(
        ["gnome-extensions", "info", EXTENSION_UUID], capture_output=True, check=False
    )
    info = state.stdout.decode("utf-8", "replace")
    if "State: ACTIVE" in info:
        print("\nThe microphone icon is in your top bar now.")
    else:
        print("\nGNOME on Wayland only scans for new extensions when the shell starts, and")
        print("cannot be told to reload. Log out and back in — it will come up enabled.")
        print(f"Then check with: gnome-extensions info {EXTENSION_UUID}")
    return 0


def cmd_last(args, cfg: Config) -> int:
    """Print or re-copy the most recent transcript.

    Recovery path for the case where the clipboard lost it: wl-copy holds the selection in a
    child process, so a session restart empties the clipboard even though the transcript was
    produced correctly.
    """
    rows = history.tail(max(1, args.n))
    if not rows:
        return _err("no transcripts yet")
    if args.timings:
        # One line, meant to be copied into a message. "That took ten seconds" is impossible to
        # act on; "api 9.8s of 10.4s total" says which half of the world to look at.
        from . import timing

        row = rows[-1]
        line = timing.describe(row.get("timings"), row.get("audio_seconds"))
        if not line:
            print("that dictation was recorded before timings existed; the next one will have them")
            return 0
        print(f"{line}  [{row.get('model') or 'unknown model'}]")
        return 0
    if args.n > 1 and not args.copy:
        for r in rows:
            ts = time.strftime("%H:%M", time.localtime(r.get("ts", 0)))
            print(f"{ts}  {r.get('text', '')}")
        return 0
    text = rows[-1].get("text", "")
    if args.copy:
        if output.copy_to_clipboard(text) and output.copy_to_clipboard(text, primary=True):
            print(f"copied {len(text)} characters to the clipboard")
            return 0
        return _err("could not reach a clipboard tool")
    print(text)
    return 0


def cmd_sounds(args, cfg: Config) -> int:
    """Play each cue so you can tell them apart and pick different ones."""
    from . import notify as notify_mod

    order = [
        ("start", "recording started"),
        ("done", "transcript ready"),
        ("cancel", "recording cancelled"),
        ("error", "something failed"),
    ]
    for key, what in order:
        event = cfg.notify.get(f"sound_{key}", "")
        if not event:
            print(f"  {key:7s} disabled")
            continue
        print(f"  {key:7s} {event:22s} {what}")
        notify_mod.play(event)
        time.sleep(1.2)
    print("\nChange them with `tacheles config edit` under [notify].")
    if host.active() == "windows":
        print('A .wav file or a Windows sound such as SystemAsterisk also works; "" is silent.')
        return 0
    if host.active() == "macos":
        print('A sound file, or a macOS sound such as Ping or Glass, also works; "" is silent.')
        print("Available names: ls /System/Library/Sounds")
        return 0
    print("Available names: ls /usr/share/sounds/freedesktop/stereo/")
    return 0


def cmd_paste_target(args, cfg: Config) -> int:
    """Show which window the transcript would be pasted into, and the chord chosen for it."""
    if (plat := host.active()) is not None:
        if plat == "macos":
            print(f"paste chord: {cfg.output.get('paste_chord_macos', 'cmd+v')}")
            print("  into whichever window has focus when a dictation finishes")
            return 0
        clipboard = host.module("clipboard")
        target = clipboard.foreground_target()
        if target is None:
            print(f"paste chord: {cfg.output.get('paste_chord', 'ctrl+v')}")
            print("  no window has focus right now, so there is nothing to choose a chord for")
            return 0
        window_class, exe = target
        print(f"  window class : {window_class or 'unknown'}")
        print(f"  program      : {exe or 'could not be read'}")
        print(f"  paste chord  : {clipboard.chord_for_target(cfg)}")
        if unreachable := clipboard.target_is_unreachable():
            print("")
            print(f"  ! {unreachable}")
            print("  The transcript is left on the clipboard instead; press Ctrl+V yourself.")
        print("")
        print("A console or terminal gets output.terminal_paste_chord instead, because Ctrl+V")
        print("does nothing in some of them. Both are under [output] in: tacheles config edit")
        return 0
    target = output.focus_target()
    if target is None:
        print("no focus information recorded")
        print("  The GNOME extension writes this when a recording starts. Either it is not")
        print("  installed/enabled, or no recording has been started since it loaded.")
        print(f"  Falling back to: {cfg.output.get('paste_chord', 'ctrl+v')}")
        return 0
    wm, title = target
    chord, why = output.choose_chord(cfg)
    print(f"  window class : {wm}")
    if title:
        print(f"  title        : {title[:70]}")
    print(
        f"  treated as   : {'terminal' if output.is_terminal(wm, tuple(cfg.output.get('terminal_wm_classes', []) or ())) else 'regular app'}"
    )
    print(f"  paste chord  : {chord}   ({why})")
    print()
    print("  If that is wrong, add the window class to output.terminal_wm_classes:")
    print("      tacheles config edit")
    return 0


def cmd_doctor(args, cfg: Config) -> int:
    return doctor.run(cfg)


def cmd_models(args, cfg: Config) -> int:
    from . import local

    is_local = transcribe.using_local(cfg)
    try:
        client = transcribe.get_client(cfg)
        if is_local:
            chosen = transcribe.local_model(cfg)
            models = transcribe.list_available_models(client)
            # mlx-audio reports loaded models. Include downloaded models on a cold server.
            if transcribe.managed_local(cfg) and (root := local.managed_root(cfg)) is not None:
                installed = (
                    str(local.model_path(root, name)) for name in local.installed_models(root)
                )
                models = sorted(set(models).union(installed))
        else:
            models = transcribe.transcription_models(client)
            chosen = transcribe.resolve_model(
                client, cfg.openai.get("model"), list(cfg.openai.get("fallback_models", []))
            )
    except (transcribe.TranscribeError, transcribe.MissingCredentials) as exc:
        return _err(str(exc))
    for m in models:
        price = None if is_local else transcribe.PRICE_PER_MIN.get(m)
        cost = f"${price:.4f}/min" if price else ""
        print(f"{'*' if m == chosen else ' '} {m:38s} {cost}")
    print("\n* = selected", file=sys.stderr)
    return 0


def cmd_mics(args, cfg: Config) -> int:
    """List capture devices and, unless told not to, say which ones actually produce audio."""
    devices = audio.list_sources()
    configured = str(cfg.audio.get("source") or "builtin")

    if args.set:
        wanted = args.set
        if wanted not in ("builtin", "default"):
            names = {d.name for d in devices}
            if wanted not in names:
                matches = [d for d in devices if wanted.lower() in d.label.lower()]
                if len(matches) == 1:
                    wanted = matches[0].name
                elif not matches:
                    return _err(f"no capture device matching {args.set!r}; run `tacheles mics`")
                else:
                    print("that matches more than one device:", file=sys.stderr)
                    for d in matches:
                        print(f"  {d.label}", file=sys.stderr)
                    return 1
        path = cfg_module.set_value("audio", "source", wanted)
        print(f"microphone set to {wanted}")
        print(f"written to {path}")
        return 0

    if args.json:
        print(
            json.dumps(
                {
                    "configured": configured,
                    "resolved": audio.resolve_sources(configured),
                    "devices": [
                        {
                            "name": d.name,
                            "label": d.label,
                            "kind": d.kind,
                            "is_default": d.is_default,
                        }
                        for d in devices
                    ],
                }
            )
        )
        return 0

    if not devices:
        print("no capture devices found; recording will use the system default")
        return 0

    resolved = audio.resolve_sources(configured)
    in_use = resolved[0] if resolved else None
    for d in devices:
        marks = []
        if d.name == in_use:
            marks.append("in use")
        if d.is_default:
            marks.append("system default")
        status = ""
        if not args.no_probe:
            live, peak = audio.probe_source(d.name)
            status = f"  {'signal' if live else 'SILENT':6s} peak={peak:<5d}"
        print(f"{'*' if d.name == in_use else ' '} {d.label}")
        print(f"    {d.kind:9s}{status}  {', '.join(marks)}")
        print(f"    {d.name}")
    print(f"\nconfigured as: {configured}", file=sys.stderr)
    print("change it with: tacheles mics --set builtin|default|<name>", file=sys.stderr)
    return 0


def cmd_profiles(args, cfg: Config) -> int:
    default = cfg.general.get("profile")
    if getattr(args, "json", False):
        rows = []
        for name in sorted(list_profiles()):
            p = resolve_profile(cfg, name)
            rows.append(
                {
                    "name": name,
                    "description": p.description,
                    "keywords": len(p.keywords),
                    "languages": list(p.languages),
                    "default": name == default,
                }
            )
        print(json.dumps(rows))
        return 0
    for name, path in sorted(list_profiles().items()):
        p = resolve_profile(cfg, name)
        mark = "*" if name == default else " "
        print(f"{mark} {name:12s} {len(p.keywords):4d} keywords  {p.description}")
        if args.verbose:
            print(f"    {path}")
    return 0


def cmd_profile(args, cfg: Config) -> int:
    """Show or change the default profile (the one Super+Space uses)."""
    if not args.name:
        print(cfg.general.get("profile", "general"))
        return 0
    known = list_profiles()
    if args.name not in known:
        return _err(f"unknown profile {args.name!r}. Available: {', '.join(sorted(known))}")
    cfg_module.set_value("general", "profile", args.name)
    print(f"default profile is now {args.name}")
    return 0


def cmd_history(args, cfg: Config) -> int:
    if getattr(args, "window", False):
        from . import historyui

        try:
            return historyui.open_window(args.find or "")
        except historyui.Unavailable as exc:
            # Fall through to the list rather than failing: the transcripts are the point, the
            # window is how they are nicest to reach.
            print(f"tacheles: {exc}", file=sys.stderr)
            print("", file=sys.stderr)
    if args.find:
        from . import historyui

        rows = [
            {
                "ts": r.ts,
                "text": r.text,
                "audio_seconds": r.audio_seconds,
                "timings": None,
            }
            for r in historyui.rows(args.find)
        ][: args.n]
        if not rows:
            print(f"nothing matching {args.find!r}")
            return 0
        for r in reversed(rows):
            ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(r.get("ts", 0)))
            text = (r.get("text") or "").replace("\n", " ")
            if not args.full and len(text) > 100:
                text = text[:97] + "…"
            print(f"{ts}  {r.get('audio_seconds', 0):5.1f}s  {text}")
        return 0
    if args.totals:
        t = history.totals()
        mins = t["audio_seconds"] / 60
        print(f"{t['count']} dictations · {mins:.1f} minutes · ~${t['cost_usd']:.2f}")
        return 0
    rows = history.tail(args.n)
    if not rows:
        print("no history yet")
        return 0
    for r in rows:
        ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(r.get("ts", 0)))
        text = (r.get("text") or "").replace("\n", " ")
        if not args.full and len(text) > 100:
            text = text[:97] + "…"
        print(f"{ts}  {r.get('audio_seconds', 0):5.1f}s  {text}")
        if args.timings:
            from . import timing

            line = timing.describe(r.get("timings"), r.get("audio_seconds"))
            print(f"{'':18}{line or 'no timings recorded for this one'}")
    return 0


def cmd_auth(args, cfg: Config) -> int:
    if args.action == "login" and network.using_managed_relay(cfg):
        return _err("Select BYOK mode before logging in with a personal OpenAI key.")
    if args.action == "status":
        if network.using_managed_relay(cfg):
            if transcribe.using_local(cfg):
                print("The local backend needs no OpenAI key.")
                return 0
            if network.settings(cfg).relay_token:
                print(
                    "Managed relay token configured. Check the connection with `tacheles network`."
                )
                return 0
            print("No token configured for the managed relay. See `tacheles network --guide`.")
            return 1
        key, origin = transcribe.find_api_key(cfg)
        if not key:
            print("no API key found")
            print("  set one with: tacheles auth login")
            return 1
        print(f"key …{key[-4:]} from {origin}")
        return 0
    if host.active() is not None:
        return _auth_in_keychain(args, cfg)
    if args.action == "logout":
        removed = []
        if shutil.which("secret-tool"):
            subprocess.run(
                ["secret-tool", "clear", *transcribe._KEYRING_ATTRS],  # noqa: SLF001
                capture_output=True,
                check=False,
            )
            removed.append("keyring")
        if transcribe.env_file().exists():
            transcribe.env_file().unlink()
            removed.append(str(transcribe.env_file()))
        print("removed: " + (", ".join(removed) or "nothing"))
        return 0

    # login
    key = args.key
    if not key:
        import getpass

        try:
            key = getpass.getpass("OpenAI API key (input hidden): ").strip()
        except (EOFError, KeyboardInterrupt):
            return _err("cancelled")
    if not key:
        return _err("no key given")

    where = args.store
    if where == "auto":
        where = "keyring" if shutil.which("secret-tool") else "file"
    if where == "keyring" and transcribe.store_key_in_keyring(key):
        print("stored in the GNOME keyring")
        # An env file left behind would keep winning: find_api_key checks it before the
        # keyring, so the new key would be stored and the old one would still be used.
        if transcribe.env_file().exists():
            transcribe.env_file().unlink()
            print(f"removed the older key at {transcribe.env_file()}")
    else:
        p = transcribe.store_key_in_file(key)
        print(f"stored in {p} (mode 0600)")
        if transcribe._key_from_keyring():
            print("note: a key is also in the keyring; the file takes precedence")

    # Verify it actually works rather than reporting success blindly.
    try:
        os.environ.pop("OPENAI_API_KEY", None)
        client = transcribe.get_client(cfg)
        models = transcribe.transcription_models(client)
        print(f"verified — {len(models)} transcription models available")
    except Exception as exc:  # noqa: BLE001
        return _err(f"stored, but the key did not work: {exc}")
    return 0


def _auth_in_keychain(args, cfg: Config) -> int:
    """auth login / logout where a keychain holds the key, never a plain file."""
    credentials = host.module("credentials")
    plat_setup = host.module("setup")

    if args.action == "logout":
        removed = [credentials.LABEL] if credentials.delete_key() else []
        if transcribe.env_file().exists():
            transcribe.env_file().unlink()
            removed.append(str(transcribe.env_file()))
        print("removed: " + (", ".join(removed) or "nothing"))
        return 0
    if args.store == "file":
        return _err(f"on {host.label()} the key is kept in {credentials.LABEL}, never in a file")
    return plat_setup.run(cfg, replace=True, start=False, key=args.key)


def cmd_run(args, cfg: Config) -> int:
    agent = host.module("agent")
    if agent is None:
        return _err("`tacheles run` is for Windows and macOS; on Linux GNOME runs the hotkeys")
    return agent.run(cfg, foreground=args.foreground)


def cmd_setup(args, cfg: Config) -> int:
    plat_setup = host.module("setup")
    if plat_setup is None:
        return _err("`tacheles setup` is for Windows and macOS; on Linux use `tacheles auth login`")
    return plat_setup.run(cfg, replace=args.replace, start=not args.no_start)


def cmd_network(args, cfg: Config) -> int:
    """Check, layer by layer, whether this machine can reach the transcription API.

    Written for the case the layers matter: on a machine behind a corporate proxy, "Connection
    error" is the same message whether the name does not resolve, the port is blocked, the proxy
    refused, or the certificate was rejected — and each has a different answer.
    """
    if args.managed and args.set_relay is None:
        return _err("--managed requires --set-relay URL")
    if args.set_proxy is not None:
        value = args.set_proxy.strip()
        path = cfg_module.set_value("network", "proxy", value)
        print(f"{'set' if value else 'cleared'} [network] proxy in {path}")
        print("Restart the background app for it to take effect: tacheles run")
        return 0
    if args.set_relay is not None:
        return _set_relay(args.set_relay, cfg, args.config, managed=args.managed)
    if args.set_relay_token is not None:
        value = args.set_relay_token.strip()
        if network.using_managed_relay(cfg):
            origin = network.managed_relay_origin(str(cfg.openai.get("base_url") or ""))
            values = _managed_token_values(cfg, origin, value)
            path = cfg_module.set_values(values, args.config)
            _report_managed_token(origin, value, values, path)
        elif value and network.store_relay_token(value):
            print("stored the relay token in the OS keychain")
        else:
            path = cfg_module.set_value("network", "relay_token", value, args.config)
            print(f"{'set' if value else 'cleared'} [network] relay_token in {path}")
        if network.using_managed_relay(cfg):
            print(network.MANAGED_RELAY_NOTICE)
        else:
            print("BYOK mode uses your OpenAI key.")
        print("Restart the background app for it to take effect: tacheles run")
        return 0
    if args.set_ca is not None:
        value = args.set_ca.strip()
        if value and not Path(value).expanduser().is_file():
            return _err(f"no such file: {value}")
        path = cfg_module.set_value("network", "ca_bundle", value)
        print(f"{'set' if value else 'cleared'} [network] ca_bundle in {path}")
        print("Restart the background app for it to take effect: tacheles run")
        return 0

    if args.guide:
        if args.show:
            worked, detail = network.show_guide(cfg)
            print(detail if worked else f"tacheles: {detail}")
            return 0 if worked else 1
        return _network_guide(cfg)

    if network.using_managed_relay(cfg) and not transcribe.using_local(cfg):
        network.managed_base_url(
            str(cfg.openai.get("base_url") or ""), verify_tls=cfg.get("network", "verify_tls", True)
        )
    settings = network.settings(cfg)
    _network_guide(cfg, brief=True)
    host, port = network.api_host(cfg)
    print("Settings")
    if settings.configured:
        for line in settings.summary():
            print(f"  {doctor.OK} {line}")
    else:
        print(f"  {doctor.OK} none — a direct connection is expected")
    print(f"  {doctor.OK} talking to {host}:{port}")

    print("\nConnection")
    ok, detail = network.resolve_host(host)
    print(f"  {doctor.OK if ok else doctor.BAD} DNS {host}", f"— {detail}" if detail else "")
    if not ok:
        print(f"\n  {doctor.BAD} the name does not resolve, which is DNS rather than a firewall.")
        print("  On a VPN this usually means the VPN's DNS is not being used.")
        return 1

    # Through a proxy, the proxy is the only host this machine actually connects to.
    if settings.proxy:
        from urllib.parse import urlparse

        proxy = urlparse(settings.proxy)
        p_host = proxy.hostname or ""
        p_port = proxy.port or (443 if proxy.scheme == "https" else 8080)
        reached, detail = network.connect(p_host, p_port)
        print(f"  {doctor.OK if reached else doctor.BAD} TCP proxy {p_host}:{p_port} — {detail}")
        if not reached:
            if host == network.OPENAI_HOST:
                print(f"\n  {doctor.BAD} the proxy itself cannot be reached; check the address.")
            else:
                print(f"\n  {doctor.BAD} Could not reach {host} through the proxy at {p_host}.")
            return 1
    else:
        reached, detail = network.connect(host, port)
        print(f"  {doctor.OK if reached else doctor.BAD} TCP {host}:{port} — {detail}")
        if not reached:
            print(f"\n  {doctor.BAD} {host}:{port} is not reachable from this machine.")
            print("  If this network uses a proxy, set it and try again:")
            print("      tacheles network --set-proxy http://proxy.example.com:8080")
            print("  Your browser's proxy settings, or your IT department, will have the address.")
            print("  If there is no proxy, this network is blocking the API outright; see")
            print("  docs/NETWORK.md for what can be done about that.")
            return 1

    print("\nAPI")
    if transcribe.using_local(cfg):
        print(f"  {doctor.OK} the local backend is configured; no API call to make")
        return 0
    client = None
    try:
        client = transcribe.get_client(cfg)
        models = transcribe.transcription_models(client)
    except transcribe.MissingCredentials as exc:
        print(f"  {doctor.WARN} {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001 - the point is to explain whatever came back
        if detail := network.http_error(exc, cfg, client):
            print(f"  {doctor.BAD} {detail}")
        else:
            detail = network.redact_request_values(
                str(exc), getattr(exc, "request", None), client, resolved=settings
            )
            print(f"  {doctor.BAD} {detail[:160]}")
            print(f"\n  next step: {network.diagnose(exc, cfg)}")
        return 1
    print(f"  {doctor.OK} reached, {len(models)} transcription model(s) available")
    return 0


def _network_guide(cfg: Config, brief: bool = False) -> int:
    for line in network.guide_lines(cfg, brief=brief):
        print(line)
    return 0


def _managed_token_values(
    cfg: Config, origin: str, token: str
) -> dict[tuple[str, str], str | None]:
    stored = network.store_relay_token(token, origin=origin)
    values = {(network.MANAGED_TOKEN_SECTION, origin): None if stored else token}
    if cfg.get("network", "managed_relay_token_origin") == origin:
        values["network", "managed_relay_token_origin"] = None
        values["network", "managed_relay_token"] = None
    return values


def _report_managed_token(
    origin: str, token: str, values: dict[tuple[str, str], str | None], path: Path
) -> None:
    if not token:
        print("cleared the managed relay token")
    elif values[network.MANAGED_TOKEN_SECTION, origin]:
        print(f"no keychain available, so the token is in {path} (0600)")
    else:
        print("token stored in the OS keychain for this relay")


def _set_relay(url: str, cfg: Config, config_file: Path | None, *, managed: bool = False) -> int:
    """Configure the relay endpoint and prompt for its access token."""
    import getpass
    from urllib.parse import urlsplit

    if not url.strip():
        if managed:
            return _err("--managed requires a relay URL")
        values: dict[tuple[str, str], str | None] = {
            ("openai", "base_url"): "",
            ("network", "relay_mode"): "byok",
        }
        if network.using_managed_relay(cfg):
            try:
                origin = network.managed_relay_origin(str(cfg.openai.get("base_url") or ""))
            except ConfigError:
                pass
            else:
                values.update(_managed_token_values(cfg, origin, ""))
        else:
            values[("network", "relay_token")] = ""
            network.store_relay_token("")
        cfg_module.set_values(values, config_file)
        print("cleared the relay; tacheles will talk to api.openai.com directly")
        return 0
    if managed:
        url = network.managed_base_url(
            url.strip(), verify_tls=cfg.get("network", "verify_tls", True)
        )
    elif not url.startswith(("http://", "https://")):
        return _err("expected a URL such as https://relay.example.com/v1")
    else:
        try:
            path = urlsplit(url).path.rstrip("/")
        except ValueError:
            return _err("expected a URL such as https://relay.example.com/v1")
        if path.endswith("/v2"):
            print(
                "warning: keeping the supplied /v2 URL in BYOK mode. On a Tacheles relay, "
                "use --managed for /v2 or supply its /v1 URL for BYOK.",
                file=sys.stderr,
            )
        elif not path.endswith("/v1"):
            print("note: most BYOK endpoints live under /v1")

    origin = network.managed_relay_origin(url) if managed else ""
    values = {
        ("openai", "base_url"): url,
        ("network", "relay_mode"): "managed" if managed else "byok",
    }
    try:
        token = getpass.getpass("Relay access token (input hidden, blank to skip): ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        token = ""
    if origin and token:
        values.update(_managed_token_values(cfg, origin, token))
    path = cfg_module.set_values(values, config_file)
    print("relay URL saved")
    if origin and token:
        _report_managed_token(origin, token, values, path)
    elif token:
        if network.store_relay_token(token):
            print("token stored in the OS keychain")
        else:
            path = cfg_module.set_value("network", "relay_token", token, config_file)
            print(f"no keychain available, so the token is in {path} (0600)")
    elif managed and network.settings(cfg_module.load_config(config_file)).relay_token:
        print("using the token already stored for this relay")
    else:
        print("no token stored; set one later with: tacheles network --set-relay-token")
    if managed:
        print(f"\n{network.MANAGED_RELAY_NOTICE}")
    else:
        print("\nBYOK mode uses your OpenAI key.")
    print("Check it with: tacheles network")
    return 0


def cmd_uninstall(args, cfg: Config) -> int:
    """Remove an installed build: the binary, its shortcuts or login item, and its PATH entry.

    Only for the platforms that install one. On Linux tacheles comes from pip or a virtualenv, and
    `install.sh --uninstall` is not a thing anyone wrote, so say so rather than guess.
    """
    plat = host.module("uninstall")
    if plat is None:
        return _err(
            "there is no installed build to remove on Linux: uninstall it the way you installed "
            "it (pipx uninstall tacheles, or remove ~/.local/share/tacheles and the symlink in "
            "~/.local/bin). `tacheles uninstall-hotkeys` removes the GNOME shortcuts."
        )
    print("tacheles uninstall" + (" (dry run)" if args.dry_run else ""))
    return plat.run(keep_data=not args.all, dry_run=args.dry_run)


def cmd_update(args, cfg: Config) -> int:
    """Update to the newest release, however this copy was installed."""
    from . import update

    return update.run(check_only=args.check, restart_after=not args.no_restart, cfg=cfg)


def cmd_restart(args, cfg: Config) -> int:
    """Stop the background app and start it again."""
    from . import update

    worked, why = update.restart(cfg)
    print(f"tacheles: {why}")
    return 0 if worked else 1


def cmd_install_shims(args, cfg: Config) -> int:
    """Write the `.cmd` shims and the Start-menu shortcut, so `tacheles` is a command anywhere."""
    plat = host.module("shims")
    if plat is None:
        return _err(
            "shims are a Windows thing: a pip install there puts its console script somewhere "
            "that is not on PATH. On Linux, install.sh links tacheles into ~/.local/bin."
        )
    written, problems = plat.write_shims()
    for path in written:
        print(f"  wrote {path}")
    target, _, arguments = plat.launcher()[0].partition(" ")
    start_menu = plat.shortcut_paths()["start menu"]
    if problem := plat.write_shortcut(start_menu, target.strip('"'), f"{arguments} run".strip()):
        problems.append(problem)
    else:
        print(f"  wrote {start_menu}")
    for line in problems:
        print(f"  ! {line}", file=sys.stderr)
    if written:
        print("")
        print(f"{plat.shim_dir()} is already on your PATH, so `tacheles` works in this terminal.")
    return 1 if problems and not written else 0


def cmd_autostart(args, cfg: Config) -> int:
    """Turn starting at login on or off, and say where the shortcut is."""
    plat = host.module("shims")
    if plat is None:
        return _err(
            "starting at login is handled by GNOME on Linux: see `tacheles install-hotkeys`, "
            "or add `tacheles run` to your session's startup applications."
        )
    where = plat.shortcut_paths()["startup"]
    if args.action in (None, "status"):
        print(f"autostart is {'on' if plat.autostart_is_on() else 'off'}")
        print(f"  {where}")
        return 0
    if args.action == "off":
        removed = plat.autostart_off()
        print("autostart is off" + ("" if removed else " (it already was)"))
        return 0
    if problem := plat.autostart_on():
        return _err(problem)
    print("autostart is on — tacheles will start when you log in")
    print(f"  {where}")
    print("  turn it off with: tacheles autostart off")
    return 0


def cmd_selftest(args, cfg: Config) -> int:
    """Check that this build works, as distinct from whether it is configured."""
    from . import selftest

    return selftest.run(quiet=args.quiet)


def cmd_config(args, cfg: Config) -> int:
    if args.action == "path":
        print(config_path())
        return 0
    if args.action == "show":
        # Redacted: this printed [network] relay_token and the proxy password in full, while the
        # documentation says the token lives in the OS keychain. `tacheles config path` shows where
        # the real values are for anyone who needs them.
        print(json.dumps(network.redact_config(cfg.data), indent=2))
        return 0
    if args.action == "init":
        p = config_path()
        if p.exists() and not args.force:
            return _err(f"{p} already exists (use --force to overwrite)")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_default_config_toml(), encoding="utf-8")
        print(f"wrote {p}")
        return 0
    if args.action == "edit":
        p = config_path()
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(_default_config_toml(), encoding="utf-8")
        chosen = os.environ.get("EDITOR")
        editor = [chosen] if chosen else _DEFAULT_EDITOR.get(host.active() or "", ["nano"])
        subprocess.run([*editor, str(p)], check=False)
        return 0
    return _err("unknown config action")


def _default_config_toml() -> str:
    lines = [
        "# tacheles configuration — every key below is the built-in default.",
        "# Delete anything you do not want to override.",
        "",
    ]
    for section, values in DEFAULTS.items():
        lines.append(f"[{section}]")
        for k, v in values.items():
            if isinstance(v, str):
                lines.append(f'{k} = "{v}"')
            elif isinstance(v, bool):
                lines.append(f"{k} = {str(v).lower()}")
            elif isinstance(v, list):
                inner = ", ".join(f'"{x}"' for x in v)
                lines.append(f"{k} = [{inner}]")
            else:
                lines.append(f"{k} = {v}")
        lines.append("")
    return "\n".join(lines)


DEFAULT_HOTKEYS = [
    ("toggle", "<Super>space", "toggle", None, "Dictate (default profile)"),
    ("coding", "<Super><Alt>c", "toggle", "coding", "Dictate with coding vocabulary"),
    ("cancel", "<Super><Alt>Escape", "cancel", None, "Cancel the current recording"),
]


def cmd_install_hotkeys(args, cfg: Config) -> int:
    if host.active() is not None:
        return _not_needed_here("Installing hotkeys")
    cmd = launcher_command()
    available = set(list_profiles())
    bindings = []
    skipped = []
    for key, accel, sub, profile, label in DEFAULT_HOTKEYS:
        if args.only and key not in args.only:
            continue
        # Binding a key to a profile that is not installed gives the user an error the first
        # time they press it, which is a poor way to learn the profile is missing.
        if profile and profile not in available:
            skipped.append((accel, profile))
            continue
        line = f"{cmd} {sub}"
        if profile:
            line += f" --profile {profile}"
        bindings.append(keys.Binding(key=key, binding=accel, command=line, label=label))
    if not bindings:
        return _err("nothing to install")
    try:
        notes = keys.install(bindings, rebind_input_switch=not args.keep_input_switch)
    except keys.HotkeyError as exc:
        return _err(str(exc))
    for n in notes:
        print(f"  {n}")
    print()
    for b in bindings:
        print(f"  {b.binding:22s} {b.label}")
    for accel, profile in skipped:
        print(f"  {accel:22s} skipped, no {profile!r} profile installed")
    print("\nHotkeys are live immediately, with no logout needed.")
    return 0


def cmd_uninstall_hotkeys(args, cfg: Config) -> int:
    if host.active() is not None:
        return _not_needed_here("Removing hotkeys")
    try:
        for n in keys.uninstall():
            print(f"  {n}")
    except keys.HotkeyError as exc:
        return _err(str(exc))
    return 0


def cmd_hotkeys(args, cfg: Config) -> int:
    if (plat := host.active()) is not None:
        agent = host.module("agent")
        hotkeys = host.module("hotkeys")
        for name, text in hotkeys.configured(cfg).items():
            print(f"  {hotkeys.describe(text):22s} {hotkeys.meaning(name)}")
        menu = "menu-bar menu" if plat == "macos" else "tray menu"
        print("\nchange them with `tacheles config edit` under [hotkeys], then Reload settings")
        print(f"in the {menu}" + ("" if agent.is_running() else " (tacheles is not running)"))
        return 0
    try:
        rows = keys.status()
    except keys.HotkeyError as exc:
        return _err(str(exc))
    if not rows:
        print("no tacheles hotkeys installed — run: tacheles install-hotkeys")
        return 0
    for r in rows:
        print(f"  {r['binding']:22s} {r['command']}")
    return 0


def cmd_setup_paste(args, cfg: Config) -> int:
    """Explain (and optionally perform) the one-time setup for automatic pasting."""
    if (plat := host.active()) is not None:
        print(
            f"Pasting needs no setup on {host.label()}: it is on by default (general.output_mode)."
        )
        if plat == "macos":
            print("macOS does need Accessibility permission to send Cmd+V; `tacheles doctor`")
            print("says whether it has been granted.")
        return 0
    inj, reasons = output.detect_injector()
    if inj:
        print(f"Auto-paste already works via {inj.name}.")
        return 0
    safe, why = output.typing_is_layout_safe()
    print("Automatic pasting on GNOME Wayland needs ydotool, which injects through /dev/uinput.")
    print()
    print("Run these once:")
    print("    sudo dnf install -y ydotool")
    print("    systemctl --user enable --now ydotoold")
    print()
    print("Then set the mode:")
    print('    tacheles config edit      # general.output_mode = "paste"')
    print()
    if not safe:
        print(f"Note: {why}")
        print("      Pasting is still safe (only Ctrl+V travels through the keyboard);")
        print('      only output_mode = "type" would be affected.')
    return 0


# --------------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    from . import local

    p = argparse.ArgumentParser(
        prog="tacheles",
        description=(
            f"Push-to-talk dictation for {host.label()} that knows your technical vocabulary."
            if host.active()
            else "Push-to-talk dictation for Linux, powered by the OpenAI transcription API."
        ),
    )
    p.add_argument("--version", action="version", version=f"tacheles {__version__}")
    p.add_argument("--config", type=Path, help="use an alternate config file")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name, fn, help_, **kw):
        sp = sub.add_parser(name, help=help_, **kw)
        sp.set_defaults(func=fn)
        return sp

    if host.active() is not None:
        sp = add("setup", cmd_setup, "store your OpenAI key and start tacheles (run this first)")
        sp.add_argument("--replace", action="store_true", help="replace a stored key that works")
        sp.add_argument("--no-start", action="store_true", help="do not start tacheles afterwards")
        sp = add("run", cmd_run, "start tacheles in the background: hotkeys and tray icon")
        sp.add_argument(
            "--foreground", action="store_true", help="stay in this terminal and log here"
        )

    sp = add("toggle", cmd_toggle, "start recording, or stop and transcribe")
    sp.add_argument("-p", "--profile", help="vocabulary profile to use")

    sp = add("start", cmd_start, "start recording")
    sp.add_argument("-p", "--profile")

    sp = add("stop", cmd_stop, "stop recording and transcribe")
    sp.add_argument("-p", "--profile")

    add("cancel", cmd_cancel, "stop the current recording without transcribing (it stays saved)")

    sp = add("recordings", cmd_recordings, "list saved recordings, failed ones included")
    sp.add_argument("-n", type=int, default=20, help="how many to show")
    sp.add_argument("--paths", action="store_true", help="show each file's path")
    sp.add_argument("--json", action="store_true", help="machine-readable, for the indicator")

    sp = add(
        "retry", cmd_retry, "transcribe a saved recording again (default: the last failed one)"
    )
    sp.add_argument("which", nargs="?", help="a number from `tacheles recordings`, or a WAV path")
    sp.add_argument("-p", "--profile")

    sp = add("status", cmd_status, "show whether a recording is in progress")
    sp.add_argument("--json", action="store_true")

    sp = add("transcribe", cmd_transcribe, "transcribe an existing audio file")
    sp.add_argument("file")
    sp.add_argument("-p", "--profile")
    sp.add_argument("-m", "--model")

    sp = add("calibrate", cmd_calibrate, "measure room noise and set the silence threshold")
    sp.add_argument("-s", "--seconds", type=int, default=3)
    sp.add_argument("--dry-run", action="store_true", help="measure but do not write the config")

    sp = add("fix", cmd_fix, "teach a correction (tacheles fix Bosham Beauchamp)")
    sp.add_argument("wrong", help="what it heard")
    sp.add_argument("right", help="what you actually said")
    sp.add_argument(
        "--always",
        action="store_true",
        help="apply it everywhere, even where the misheard form is ordinary language",
    )
    sp.add_argument(
        "--careful",
        action="store_true",
        help="apply it only where the surrounding words show a mistranscription",
    )
    sp.add_argument("-p", "--profile", help="check it against this profile's vocabulary")

    sp = add("aliases", cmd_aliases, "list corrections, learned and built in")
    sp.add_argument("--forget", metavar="WRONG", help="remove one")
    sp.add_argument("--learned-only", action="store_true", help="hide the built-in ones")
    sp.add_argument(
        "--check",
        action="store_true",
        help="look for corrections that could corrupt ordinary text, and change nothing",
    )

    add("review", cmd_review, "confirm suggested corrections from the last dictation")

    sp = add("check", cmd_check, "run the corrector over text without dictating")
    sp.add_argument("text", nargs="?", help="text to check (default: stdin)")
    sp.add_argument("-p", "--profile")
    sp.add_argument("--no-color", action="store_true", help="never colourise")

    sp = add("last", cmd_last, "print or re-copy the most recent transcript")
    sp.add_argument("-n", type=int, default=1, help="how many to show")
    sp.add_argument("-c", "--copy", action="store_true", help="copy it to the clipboard")
    sp.add_argument(
        "--timings",
        action="store_true",
        help="one line saying where the time went, for sending to somebody",
    )

    sp = add(
        "install-indicator", cmd_install_indicator, "install the GNOME top-bar recording indicator"
    )
    sp.add_argument("--uninstall", action="store_true")

    add("sounds", cmd_sounds, "play each audio cue so you can tell them apart")

    add(
        "paste-target",
        cmd_paste_target,
        "show which window would be pasted into, and the chord chosen",
    )

    sp = add("selftest", cmd_selftest, "check that this build works, before configuring it")
    sp.add_argument(
        "-q", "--quiet", action="store_true", help="say nothing; the exit code is the answer"
    )

    add("install-shims", cmd_install_shims, "make `tacheles` a command in every terminal")
    sp = add("autostart", cmd_autostart, "start tacheles when you log in")
    sp.add_argument("action", choices=["on", "off", "status"], nargs="?", default="status")

    sp = add("update", cmd_update, "update to the newest release")
    sp.add_argument("--check", action="store_true", help="say whether one is available and stop")
    sp.add_argument(
        "--no-restart", action="store_true", help="do not restart the background app afterwards"
    )
    add("restart", cmd_restart, "stop the background app and start it again")
    local.add_commands(add("local", local.command, "manage local transcription on Apple Silicon"))

    sp = add("uninstall", cmd_uninstall, "remove the installed build and its shortcuts")
    sp.add_argument(
        "--all", action="store_true", help="also remove settings, history and recordings"
    )
    sp.add_argument(
        "--dry-run", action="store_true", help="list what would be removed, and remove nothing"
    )

    add("doctor", cmd_doctor, "check the whole setup and explain any problems")
    add("models", cmd_models, "list transcription models available to your key")

    sp = add("network", cmd_network, "check whether this machine can reach the API, step by step")
    sp.add_argument(
        "--set-proxy",
        metavar="URL",
        help='the proxy this network requires, e.g. http://proxy.example.com:8080 ("" clears it)',
    )
    sp.add_argument(
        "--set-ca",
        metavar="FILE",
        help='root certificate of a proxy that inspects HTTPS ("" clears it)',
    )
    sp.add_argument(
        "--guide",
        action="store_true",
        help="explain the three network settings and show what is set, without running the checks",
    )
    sp.add_argument(
        "--show",
        action="store_true",
        help="with --guide: write it to a file and open it, which is what the menu item does",
    )
    sp.add_argument(
        "--set-relay",
        metavar="URL",
        help='point at a self-hosted endpoint and store its token ("" clears both)',
    )
    sp.add_argument(
        "--managed",
        action="store_true",
        help="use the relay owner's OpenAI key at /v2 with --set-relay",
    )
    sp.add_argument(
        "--set-relay-token",
        metavar="TOKEN",
        help='access token for a self-hosted endpoint, if yours asks for one ("" clears it)',
    )

    sp = add("mics", cmd_mics, "list microphones and show which ones actually work")
    sp.add_argument("--set", metavar="DEVICE", help="builtin | default | a node name or label")
    sp.add_argument("--no-probe", action="store_true", help="skip the liveness test (faster)")
    sp.add_argument("--json", action="store_true", help="machine-readable, for the indicator")

    sp = add("profiles", cmd_profiles, "list vocabulary profiles")
    sp.add_argument("-v", "--verbose", action="store_true")
    sp.add_argument("--json", action="store_true", help="machine-readable, for the indicator")

    sp = add("profile", cmd_profile, "show or set the default profile")
    sp.add_argument("name", nargs="?")

    sp = add("history", cmd_history, "show recent transcripts")
    sp.add_argument("-n", type=int, default=20)
    sp.add_argument("--full", action="store_true", help="do not truncate")
    sp.add_argument("--totals", action="store_true", help="show usage and estimated spend")
    sp.add_argument(
        "--timings", action="store_true", help="show where the time went in each dictation"
    )
    sp.add_argument(
        "--window", action="store_true", help="open the transcripts in a window you can search"
    )
    sp.add_argument("--find", metavar="TEXT", help="only transcripts containing this text")

    sp = add("auth", cmd_auth, "store or check your OpenAI API key")
    sp.add_argument("action", choices=["login", "status", "logout"], nargs="?", default="status")
    sp.add_argument("--key", help="pass the key directly (otherwise prompted, hidden)")
    sp.add_argument("--store", choices=["auto", "keyring", "file"], default="auto")

    sp = add("config", cmd_config, "show or edit configuration")
    sp.add_argument("action", choices=["show", "path", "edit", "init"], nargs="?", default="show")
    sp.add_argument("--force", action="store_true")

    sp = add("install-hotkeys", cmd_install_hotkeys, "register the GNOME keyboard shortcuts")
    sp.add_argument("--only", nargs="*", help="install only these (toggle coding projects cancel)")
    sp.add_argument(
        "--keep-input-switch",
        action="store_true",
        help="do not move GNOME's input-source shortcut off Super+Space",
    )

    add("uninstall-hotkeys", cmd_uninstall_hotkeys, "remove the shortcuts and restore GNOME's")
    add("hotkeys", cmd_hotkeys, "show installed shortcuts")
    add("setup-paste", cmd_setup_paste, "explain how to enable automatic pasting")

    sp = add("_reap", cmd_reap, argparse.SUPPRESS)
    sp.add_argument("--pid", type=int, required=True)
    sp.add_argument("--after", type=int, required=True)

    return p


def _prepare_windows_console() -> None:
    """UTF-8 output whatever the console code page, and ANSI colours in the classic console.

    Printed to a pipe, Python would otherwise encode as cp1252 and fail on the ✓ doctor prints.
    """
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, OSError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace")
    with contextlib.suppress(AttributeError, OSError):
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetStdHandle.restype = ctypes.c_void_p
        kernel32.GetConsoleMode.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
        kernel32.SetConsoleMode.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        for std in (-11, -12):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
            handle = kernel32.GetStdHandle(std)
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # VT processing


def main(argv: list[str] | None = None) -> int:
    if host.active() == "windows":
        _prepare_windows_console()
    if host.active() is not None and not (sys.argv[1:] if argv is None else argv):
        # Double-clicking the binary, or typing just `tacheles`: start the background app.
        argv = ["run"]
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        return _err(str(exc))
    try:
        return args.func(args, cfg)
    except KeyboardInterrupt:
        return 130
    except transcribe.MissingCredentials as exc:
        return _err(str(exc))
    except ConfigError as exc:
        # A bad profile name or an unparseable config is a user mistake, not a crash.
        return _err(str(exc))
    except BrokenPipeError:
        with contextlib.suppress(OSError):
            sys.stdout.close()
        return 0
