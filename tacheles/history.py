"""Append-only transcript log.

Useful for three things: recovering a transcript when injection failed, auditing what was sent to
the API, and tallying spend. One JSON object per line so it stays greppable and never needs
rewriting. Timestamps are stamped by the caller-facing helper, not by the writer, so tests can
inject their own.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from .config import data_dir, secure_dir

MAX_LINES = 5000


def history_path() -> Path:
    return data_dir() / "history.jsonl"


@dataclass(frozen=True)
class Entry:
    ts: float
    text: str
    model: str
    profile: str
    audio_seconds: float
    latency_s: float
    mode: str
    cost_usd: float | None = None
    #: Seconds per stage, from tacheles.timing. Absent on entries written before 0.3.3.
    timings: dict[str, float] | None = None

    def as_dict(self) -> dict:
        return {
            "ts": self.ts,
            "text": self.text,
            "model": self.model,
            "profile": self.profile,
            "audio_seconds": round(self.audio_seconds, 2),
            "latency_s": round(self.latency_s, 2),
            "mode": self.mode,
            "cost_usd": self.cost_usd,
            "timings": self.timings,
        }


def append(entry: Entry) -> None:
    """Append one entry. Never raises — losing a log line must not fail a dictation."""
    p = history_path()
    with contextlib.suppress(OSError):
        secure_dir(p.parent)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry.as_dict(), ensure_ascii=False) + "\n")
        p.chmod(0o600)
        _trim(p)


def _trim(p: Path, limit: int = MAX_LINES) -> None:
    with contextlib.suppress(OSError):
        if p.stat().st_size < 2_000_000:
            return
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(lines) <= limit:
            return
        tmp = p.with_suffix(".jsonl.tmp")
        tmp.write_text("\n".join(lines[-limit:]) + "\n", encoding="utf-8")
        tmp.chmod(0o600)
        os.replace(tmp, p)


def tail(n: int = 20) -> list[dict]:
    p = history_path()
    if not p.exists():
        return []
    out: list[dict] = []
    with contextlib.suppress(OSError):
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]:
            with contextlib.suppress(json.JSONDecodeError):
                out.append(json.loads(line))
    return out


def totals() -> dict:
    """Aggregate spend and airtime across the whole log."""
    p = history_path()
    n = 0
    secs = 0.0
    cost = 0.0
    if not p.exists():
        return {"count": 0, "audio_seconds": 0.0, "cost_usd": 0.0}
    with contextlib.suppress(OSError):
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            with contextlib.suppress(json.JSONDecodeError):
                d = json.loads(line)
                n += 1
                secs += float(d.get("audio_seconds") or 0)
                cost += float(d.get("cost_usd") or 0)
    return {"count": n, "audio_seconds": secs, "cost_usd": cost}


def now() -> float:
    return time.time()
