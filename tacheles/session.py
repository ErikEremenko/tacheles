"""The dictation state machine.

The hard constraint shaping this module: a press-toggle-press hotkey means the recording is
*started by one process and stopped by a different one*. Nothing can live in memory. All shared
state goes through a small JSON file in the runtime directory, guarded by an flock so that a
double-tap of the hotkey cannot start two recorders or transcribe the same clip twice.

States: idle -> recording -> transcribing -> idle
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from . import audio, history
from . import correct as correct_mod
from .config import Config, resolve_profile, runtime_dir
from .notify import Notifier

IDLE, RECORDING, TRANSCRIBING = "idle", "recording", "transcribing"

# A "transcribing" marker older than this is assumed to be from a crashed run.
STALE_TRANSCRIBE_S = 300.0


class SessionError(RuntimeError):
    pass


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


def read_state() -> State:
    """Read state, self-healing when it disagrees with reality."""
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
            profile = resolve_profile(self.cfg, profile_name)
            rec = audio.Recorder(
                wav_path(),
                pid_path(),
                backend=self.cfg.audio.get("backend", "auto"),
                rate=int(self.cfg.audio.get("rate", 16000)),
                channels=int(self.cfg.audio.get("channels", 1)),
                source=(self.cfg.audio.get("source") or None),
                warmup_ms=int(self.cfg.audio.get("warmup_ms", 250)),
                liveness_ms=int(self.cfg.audio.get("liveness_ms", 400)),
                candidates=(
                    audio.resolve_sources(self.cfg.audio.get("source"))
                    if self.cfg.audio.get("fallback", True)
                    else None
                ),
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

    def stop(self, profile_name: str | None = None):
        """Finish a recording and return (TranscriptResult, DeliveryResult).

        The lock is released before the network call so the UI stays responsive.
        """
        from . import output, transcribe

        with exclusive_lock():
            st = read_state()
            if st.state == IDLE:
                raise SessionError("Not recording")
            if st.state == TRANSCRIBING:
                raise SessionError("Already transcribing")
            write_state(State(state=TRANSCRIBING, profile=st.profile, started_at=time.time()))

        try:
            rec_obj = audio.Recorder(
                wav_path(), pid_path(), backend=st.backend or self.cfg.audio.get("backend", "auto")
            )
            rec_obj._proc = None  # noqa: SLF001 - stopping a recorder from another process
            recording = rec_obj.stop()

            if recording.duration_s < 0.25:
                raise SessionError("Recording was too short — nothing to transcribe.")
            threshold = int(self.cfg.audio.get("silence_rms", audio.DEFAULT_SILENCE_RMS))
            if recording.rms < threshold:
                raise SessionError(
                    f"Only silence captured (level {recording.rms} < {threshold}). "
                    "Is the microphone muted or the wrong input selected?"
                )

            self.notifier.transcribing(recording.duration_s)

            profile = resolve_profile(self.cfg, profile_name or st.profile or None)
            upload, encoded = audio.encode_for_upload(
                recording.path,
                self.cfg.audio.get("encode", "auto"),
                int(self.cfg.audio.get("opus_bitrate", 32)),
            )
            client = transcribe.get_client(self.cfg)
            result = transcribe.transcribe_file(client, upload, self.cfg, profile)
            text, was_pp = transcribe.postprocess_text(client, result.text, self.cfg, profile)
            result = transcribe.TranscriptResult(
                # Token-billed models report no duration; fall back to the measured WAV length.
                text=text,
                model=result.model,
                audio_seconds=result.audio_seconds or recording.duration_s,
                latency_s=result.latency_s,
                dropped_params=result.dropped_params,
                postprocessed=was_pp,
            )
            if encoded:
                with contextlib.suppress(OSError):
                    upload.unlink()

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

            delivery = output.deliver(result.text, self.cfg)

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
                    )
                )
            self.notifier.done(result.text, result.audio_seconds, delivery.mode)
            return result, delivery
        finally:
            with exclusive_lock():
                clear_state()
            with contextlib.suppress(OSError):
                wav_path().unlink()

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
            wav_path().unlink()
        with contextlib.suppress(OSError):
            pid_path().unlink()
        self.notifier.cancelled()
        return True

    def toggle(self, profile_name: str | None = None):
        """One hotkey, two meanings. Returns None when it started a recording."""
        st = read_state()
        if st.state == RECORDING:
            return self.stop(profile_name)
        if st.state == TRANSCRIBING:
            raise SessionError("Still transcribing the previous clip")
        self.start(profile_name)
        return None

    def status(self) -> dict:
        st = read_state()
        return {**st.as_dict(), "elapsed": round(st.elapsed, 2)}
