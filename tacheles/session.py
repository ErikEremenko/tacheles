"""The dictation state machine.

The hard constraint shaping this module: a press-toggle-press hotkey means the recording is
*started by one process and stopped by a different one*. Nothing can live in memory. All shared
state goes through a small JSON file in the runtime directory, guarded by an flock so that a
double-tap of the hotkey cannot start two recorders or transcribe the same clip twice.

States: idle -> recording -> transcribing -> idle
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import subprocess
import sys
import time
import wave
from dataclasses import dataclass
from pathlib import Path

from . import audio, history, host, keep, timing
from . import correct as correct_mod
from .config import Config, data_dir, resolve_profile, runtime_dir
from .notify import Notifier

try:
    import fcntl
except ImportError:  # Windows: msvcrt's byte-range lock does the same job, see _windows_lock
    fcntl = None

IDLE, RECORDING, TRANSCRIBING = "idle", "recording", "transcribing"

# A "transcribing" marker older than this is assumed to be from a crashed run.
STALE_TRANSCRIBE_S = 300.0


class SessionError(RuntimeError):
    pass


def kept_path(exc: BaseException) -> Path | None:
    """Where the recording behind a failed dictation was saved, if it was."""
    return getattr(exc, "kept", None)


def state_path() -> Path:
    return runtime_dir() / "state.json"


def lock_path() -> Path:
    return runtime_dir() / "lock"


def wav_path() -> Path:
    return runtime_dir() / "capture.wav"


def pid_path() -> Path:
    return runtime_dir() / "recorder.pid"


@contextlib.contextmanager
def exclusive_lock(timeout: float = 10.0):
    """Serialise toggles across processes.

    Held only around state transitions, never across the network call, so a long transcription
    does not block `tacheles status`.
    """
    p = lock_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    if fcntl is None:
        with _windows_lock(p, timeout):
            yield
        return
    fh = p.open("w")
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise SessionError("Timed out waiting for the tacheles lock") from None
                time.sleep(0.02)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


@contextlib.contextmanager
def _windows_lock(p: Path, timeout: float):
    """exclusive_lock on Windows, where there is no flock.

    On Windows the recordings are started and stopped by threads of one process, `tacheles run`,
    rather than by separate processes, but each thread opens its own handle and a byte-range lock
    excludes other handles whatever process holds them, so the guarantee is the same. Opened
    for append because truncating a file another handle has locked can fail.
    """
    import msvcrt

    fh = p.open("a+")
    deadline = time.monotonic() + timeout
    locked = False
    try:
        while True:
            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                locked = True
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise SessionError("Timed out waiting for the tacheles lock") from None
                time.sleep(0.02)
        yield
    finally:
        if locked:
            with contextlib.suppress(OSError):
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        fh.close()


@dataclass
class State:
    state: str = IDLE
    profile: str = ""
    started_at: float = 0.0
    pid: int = 0
    backend: str = ""

    def as_dict(self) -> dict:
        return {
            "state": self.state,
            "profile": self.profile,
            "started_at": self.started_at,
            "pid": self.pid,
            "backend": self.backend,
        }

    @property
    def elapsed(self) -> float:
        return max(0.0, time.time() - self.started_at) if self.started_at else 0.0


def read_state(raw: bool = False) -> State:
    """Read state, self-healing when it disagrees with reality (unless `raw`)."""
    try:
        d = json.loads(state_path().read_text())
    except (OSError, json.JSONDecodeError):
        return State()
    st = State(
        state=d.get("state", IDLE),
        profile=d.get("profile", ""),
        started_at=float(d.get("started_at") or 0),
        pid=int(d.get("pid") or 0),
        backend=d.get("backend", ""),
    )
    if raw:
        return st
    # A recorder that died (OOM, logout, crash) must not leave us stuck in "recording".
    if st.state == RECORDING and st.pid and not audio.is_running(st.pid):
        return State()
    if st.state == TRANSCRIBING and st.elapsed > STALE_TRANSCRIBE_S:
        return State()
    return st


def write_state(st: State) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(st.as_dict()))
    os.replace(tmp, p)


def clear_state() -> None:
    with contextlib.suppress(OSError):
        state_path().unlink()


# --------------------------------------------------------------------------- operations


class Session:
    def __init__(self, cfg: Config, notifier: Notifier | None = None) -> None:
        self.cfg = cfg
        self.notifier = notifier or Notifier(
            enabled=cfg.notify.get("enabled", True),
            sound=cfg.notify.get("sound", True),
            show_text=cfg.notify.get("show_text", True),
            sounds={
                k: cfg.notify.get(f"sound_{k}", "")
                for k in ("start", "done", "error", "cancel")
                if f"sound_{k}" in cfg.notify
            },
        )

    # ------------------------------------------------------------------ start

    def start(self, profile_name: str | None = None) -> State:
        with exclusive_lock():
            st = read_state()
            if st.state != IDLE:
                raise SessionError(f"Already {st.state}")
            self._rescue_leftover()
            profile = resolve_profile(self.cfg, profile_name)
            # Resolved here, not inside the recorder: `source` is a selector, and `fallback`
            # decides how many of the devices it resolves to are kept.
            candidates = audio.recording_candidates(self.cfg.audio)
            rec = audio.Recorder(
                wav_path(),
                pid_path(),
                backend=self.cfg.audio.get("backend", "auto"),
                rate=int(self.cfg.audio.get("rate", 16000)),
                channels=int(self.cfg.audio.get("channels", 1)),
                source=(candidates[0] if candidates else None),
                warmup_ms=int(self.cfg.audio.get("warmup_ms", 250)),
                liveness_ms=int(self.cfg.audio.get("liveness_ms", 400)),
                candidates=candidates,
            )
            pid = rec.start()
            new = State(
                state=RECORDING,
                profile=profile.name,
                started_at=time.time(),
                pid=pid,
                backend=rec.backend,
            )
            write_state(new)
        self.notifier.recording(profile.name)
        self._spawn_reaper(pid)
        return new

    def _spawn_reaper(self, pid: int) -> None:
        """Detached watchdog so a forgotten recording cannot run forever."""
        if host.active() is not None:
            # The recording lives inside `tacheles run`, which a second process cannot stop, so
            # the agent runs this watchdog itself (its _arm_autostop).
            return
        limit = int(self.cfg.audio.get("max_seconds", 600) or 0)
        if limit <= 0:
            return
        cmd = [sys.executable, "-m", "tacheles"]
        # --config is a top-level flag, so it must precede the subcommand. Passing it through
        # keeps the watchdog on the same settings as the recording it is guarding.
        if self.cfg.source_path:
            cmd += ["--config", str(self.cfg.source_path)]
        cmd += ["_reap", "--pid", str(pid), "--after", str(limit)]
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
            )

    # ------------------------------------------------------------------ stop

    def _rescue_leftover(self) -> None:
        """Save a capture that no stop ever collected, before a new recording overwrites it."""
        wav = wav_path()
        if not wav.exists():
            return
        raw = read_state(raw=True)
        with contextlib.suppress(OSError, wave.Error, EOFError):
            audio.repair_wav_header(wav)
        try:
            keep.keep(
                wav, "orphaned", profile=raw.profile or None, started_at=raw.started_at or None
            )
        except OSError:
            # The data dir is unwritable (disk full?): at least move it out of the recorder's way.
            with contextlib.suppress(OSError):
                wav.rename(wav.with_name(f"orphan-{int(time.time())}.wav"))

    def _keep_days(self) -> float:
        try:
            return float(self.cfg.audio.get("keep_days", keep.DEFAULT_KEEP_DAYS))
        except (TypeError, ValueError):
            return float(keep.DEFAULT_KEEP_DAYS)

    def stop(self, profile_name: str | None = None):
        """Finish a recording and return (TranscriptResult, DeliveryResult).

        The WAV is moved to the kept recordings before anything can reject it, and is never
        deleted here: a failure leaves it there for `tacheles retry`, with the exception's
        `kept` attribute pointing at it. The lock is released before the network call so the UI
        stays responsive.
        """
        with exclusive_lock():
            st = read_state()
            if st.state == TRANSCRIBING:
                raise SessionError("Already transcribing")
            if st.state == IDLE:
                raw = read_state(raw=True)
                if not (raw.state == RECORDING and wav_path().exists()):
                    raise SessionError("Not recording")
                # The recorder exited on its own (its device went away, or it crashed). What it
                # captured is still on disk, so transcribe that. Its PID is dead and may since
                # have been reused, so forget it rather than signal it.
                st = raw
                with contextlib.suppress(OSError):
                    pid_path().unlink()
            write_state(State(state=TRANSCRIBING, profile=st.profile, started_at=time.time()))

        kept: Path | None = None
        try:
            rec_obj = audio.Recorder(
                wav_path(), pid_path(), backend=st.backend or self.cfg.audio.get("backend", "auto")
            )
            rec_obj._proc = None  # noqa: SLF001 - stopping a recorder from another process
            recording = rec_obj.stop()
            kept = keep.keep(
                recording.path,
                "recorded",
                profile=st.profile or None,
                started_at=st.started_at or None,
                duration_s=round(recording.duration_s, 2),
                rms=recording.rms,
                peak=recording.peak,
            )
            recording = dataclasses.replace(recording, path=kept)

            if recording.duration_s < 0.25:
                raise SessionError("Recording was too short — nothing to transcribe.")
            threshold = int(self.cfg.audio.get("silence_rms", audio.DEFAULT_SILENCE_RMS))
            if recording.rms < threshold:
                speech, floor = audio.speech_and_floor(recording.path)
                keep.mark(kept, "recorded", speech=speech, floor=floor)
                if not audio.has_speech(speech, floor, threshold):
                    raise SessionError(
                        f"Only silence captured (loudest parts {speech}, background {floor}). "
                        "Is the microphone muted, too quiet, or the wrong input selected?"
                    )

            result, delivery = self._transcribe(
                recording.path, recording.duration_s, profile_name or st.profile or None
            )
            keep.mark(kept, "done", model=result.model)
            return result, delivery
        except Exception as exc:
            if kept is None and wav_path().exists():
                with contextlib.suppress(Exception):
                    kept = keep.keep(
                        wav_path(),
                        "failed",
                        profile=st.profile or None,
                        started_at=st.started_at or None,
                    )
            if kept is not None:
                keep.mark(kept, "failed", error=str(exc))
                with contextlib.suppress(AttributeError):
                    exc.kept = kept
            raise
        finally:
            with exclusive_lock():
                clear_state()
            with contextlib.suppress(Exception):
                keep.prune(self._keep_days())

    def retry(self, wav: Path, profile_name: str | None = None):
        """Transcribe a kept recording again. There is no silence gate: asking is the override."""
        meta = keep.read_meta(wav)
        try:
            duration, _rms, _peak, _rate = audio.analyse_wav(wav)
        except (OSError, wave.Error, EOFError) as exc:
            raise audio.AudioError(f"{wav} is not a readable WAV: {exc}") from exc
        try:
            result, delivery = self._transcribe(
                wav, duration, profile_name or meta.get("profile") or None
            )
        except Exception as exc:
            keep.mark(wav, "done" if meta.get("status") == "done" else "failed", error=str(exc))
            with contextlib.suppress(AttributeError):
                exc.kept = wav
            raise
        keep.mark(wav, "done", model=result.model, error="")
        return result, delivery

    def _transcribe(self, path: Path, duration_s: float, profile_name: str | None):
        """Upload, correct, deliver and log one WAV. Returns (TranscriptResult, DeliveryResult)."""
        from . import local, output, transcribe

        self.notifier.transcribing(duration_s)

        profile = resolve_profile(self.cfg, profile_name)
        source, gain = path, 1.0
        if self.cfg.audio.get("boost_quiet", True):
            with contextlib.suppress(OSError, wave.Error, EOFError, audio.AudioError):
                source, gain = audio.boost_quiet(path)
        watch = timing.Stopwatch()
        if local.managed_model(self.cfg, data_dir().absolute() / "local"):
            # A LaunchAgent may lack the ffmpeg that mlx-audio needs to decode Opus.
            upload, encoded = source, False
        else:
            upload, encoded = audio.encode_for_upload(
                source,
                self.cfg.audio.get("encode", "auto"),
                int(self.cfg.audio.get("opus_bitrate", 32)),
            )
        watch.mark("encode")
        try:
            client = transcribe.get_client(self.cfg)
            result = transcribe.transcribe_file(client, upload, self.cfg, profile)
            text, was_pp = transcribe.postprocess_text(client, result.text, self.cfg, profile)
            watch.mark("api")
        finally:
            if encoded:
                with contextlib.suppress(OSError):
                    upload.unlink()
            if source != path:
                with contextlib.suppress(OSError):
                    source.unlink()
        result = transcribe.TranscriptResult(
            # Token-billed models report no duration; fall back to the measured WAV length.
            text=text,
            model=result.model,
            audio_seconds=result.audio_seconds or duration_s,
            latency_s=result.latency_s,
            dropped_params=result.dropped_params,
            postprocessed=was_pp,
        )

        if not result.text.strip():
            raise SessionError("The model returned an empty transcript.")

        # Correct against the vocabulary. Keywords bias the decode but cannot fix it, so
        # this is where "Dockploy" becomes "Dokploy" and learned aliases are applied.
        corrections = None
        if self.cfg.data.get("correct", {}).get("enabled", True) and profile.keywords:
            corrections = correct_mod.correct(
                result.text,
                profile.keywords,
                languages=profile.languages or (profile.language or "en",),
            )
            if self.cfg.data["correct"].get("auto_apply", True) and corrections.applied:
                result = transcribe.TranscriptResult(
                    text=corrections.text,
                    model=result.model,
                    audio_seconds=result.audio_seconds,
                    latency_s=result.latency_s,
                    dropped_params=result.dropped_params,
                    postprocessed=result.postprocessed,
                )
            if self.cfg.data["correct"].get("suggest", True):
                correct_mod.write_pending(corrections, result.text)

        watch.mark("correct")
        delivery = output.deliver(result.text, self.cfg)
        watch.mark("deliver")

        if self.cfg.general.get("history", True):
            history.append(
                history.Entry(
                    ts=history.now(),
                    text=result.text,
                    model=result.model,
                    profile=profile.name,
                    audio_seconds=result.audio_seconds,
                    latency_s=result.latency_s,
                    mode=delivery.mode,
                    cost_usd=result.estimated_cost_usd,
                    timings=watch.as_dict(),
                )
            )
        self.notifier.done(result.text, result.audio_seconds, delivery.mode)
        return result, delivery

    # ------------------------------------------------------------------ cancel / toggle

    def cancel(self) -> bool:
        with exclusive_lock():
            st = read_state()
            if st.state == IDLE:
                return False
            if st.pid:
                audio.stop_pid(st.pid)
            clear_state()
        with contextlib.suppress(OSError):
            pid_path().unlink()
        # Cancelled is not deleted: a slipped finger on the cancel key must not cost a dictation.
        if wav_path().exists():
            with contextlib.suppress(OSError, wave.Error, EOFError):
                audio.repair_wav_header(wav_path())
            with contextlib.suppress(OSError):
                keep.keep(
                    wav_path(),
                    "cancelled",
                    profile=st.profile or None,
                    started_at=st.started_at or None,
                )
        self.notifier.cancelled()
        return True

    def toggle(self, profile_name: str | None = None):
        """One hotkey, two meanings. Returns None when it started a recording."""
        st = read_state()
        if st.state == RECORDING:
            return self.stop(profile_name)
        if st.state == TRANSCRIBING:
            raise SessionError("Still transcribing the previous clip")
        raw = read_state(raw=True)
        limit = float(self.cfg.audio.get("max_seconds", 600) or 600)
        if raw.state == RECORDING and wav_path().exists() and raw.elapsed <= limit + 60:
            # The recorder stopped by itself mid-dictation (a headset disconnecting does this).
            # This press was meant as "stop", so transcribe what was captured.
            return self.stop(profile_name)
        self.start(profile_name)
        return None

    def status(self) -> dict:
        st = read_state()
        return {**st.as_dict(), "elapsed": round(st.elapsed, 2)}
