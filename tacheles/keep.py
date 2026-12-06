"""Kept recordings: every capture is saved to disk so a failed dictation can be transcribed again.

The recorder writes to $XDG_RUNTIME_DIR, which is RAM and is wiped at logout. Session.stop moves
the WAV here as soon as the recorder has stopped, before any check that can reject it, and records
what happened to it in a small JSON file next to it. `tacheles recordings` lists them and
`tacheles retry` transcribes one again. Files older than `audio.keep_days` are deleted.

Statuses: recorded (moved here, outcome not written yet: the process died mid-transcription),
failed, done, cancelled, orphaned (left behind by a recorder that never got stopped).
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import time
from pathlib import Path

from .config import data_dir, secure_dir, write_private

DEFAULT_KEEP_DAYS = 14
UNFINISHED = ("failed", "recorded", "orphaned")


def recordings_dir() -> Path:
    return secure_dir(data_dir() / "recordings")


def _meta_path(wav: Path) -> Path:
    return wav.with_suffix(".json")


def keep(src: Path, status: str, **meta) -> Path:
    """Move `src` into the recordings directory and return its new path.

    The name is the time the recording stopped, which sorts and reads as a time.
    """
    dest_dir = recordings_dir()
    stem = time.strftime("%Y%m%d-%H%M%S")
    dest = dest_dir / f"{stem}.wav"
    n = 2
    while dest.exists():
        dest = dest_dir / f"{stem}-{n}.wav"
        n += 1
    # The runtime dir is tmpfs and the data dir is not, so this is a copy and a delete.
    shutil.move(str(src), str(dest))
    with contextlib.suppress(OSError):
        os.chmod(dest, 0o600)
    if "duration_s" not in meta:
        from . import audio

        with contextlib.suppress(Exception):
            duration, rms, peak, _rate = audio.analyse_wav(dest)
            meta.update(duration_s=round(duration, 2), rms=rms, peak=peak)
    mark(dest, status, **meta)
    return dest


def mark(wav: Path, status: str, **meta) -> None:
    """Record what happened to a kept recording. Never raises: losing a note must not lose audio."""
    p = _meta_path(wav)
    try:
        data = json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        data = {}
    data.update({k: v for k, v in meta.items() if v is not None})
    data["status"] = status
    data["updated"] = time.time()
    with contextlib.suppress(OSError):
        write_private(p, json.dumps(data))


def read_meta(wav: Path) -> dict:
    try:
        return json.loads(_meta_path(wav).read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def entries() -> list[dict]:
    """Kept recordings, newest first, each with its path and whatever is known about it."""
    d = data_dir() / "recordings"
    if not d.is_dir():
        return []
    out = []
    for wav in d.glob("*.wav"):
        if wav.name.endswith(".boosted.wav"):  # a temporary upload copy, not a recording
            continue
        try:
            mtime = wav.stat().st_mtime
        except OSError:
            continue
        out.append({"status": "recorded", **read_meta(wav), "path": wav, "mtime": mtime})
    out.sort(key=lambda e: e["mtime"], reverse=True)
    return out


def latest_unfinished() -> dict | None:
    return next((e for e in entries() if e.get("status") in UNFINISHED), None)


def prune(days: float) -> int:
    """Delete kept recordings older than `days`. 0 or less keeps everything. Returns the count."""
    if days <= 0:
        return 0
    cutoff = time.time() - days * 86400
    removed = 0
    for e in entries():
        if e["mtime"] >= cutoff:
            continue
        with contextlib.suppress(OSError):
            e["path"].unlink()
            removed += 1
        with contextlib.suppress(OSError):
            _meta_path(e["path"]).unlink()
    return removed
