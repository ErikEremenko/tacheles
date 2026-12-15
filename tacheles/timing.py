"""Where the time went in one dictation.

Written because "a two-second recording took ten or fifteen seconds" is impossible to act on
without knowing which part took them. The same pipeline measured from Linux took 1.4 s, so the
difference is somewhere between the two machines and no amount of reading the code finds it.

Each stage is recorded as it finishes and the result goes into the history log beside the
transcript, so the answer is already there the next time someone asks — including on a machine
nobody can reach.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

#: The stages, in the order they happen, with what each one actually covers.
STAGES = {
    "encode": "turning the WAV into what gets uploaded",
    "api": "the request to the transcription API, including its queue",
    "correct": "the vocabulary and correction layer",
    "deliver": "clipboard and paste",
    "keep": "saving the recording and writing the log",
}


@dataclass
class Stopwatch:
    """Marks stages as they finish. Never raises and never changes behaviour."""

    started: float = field(default_factory=time.monotonic)
    _last: float = field(default_factory=time.monotonic)
    stages: dict[str, float] = field(default_factory=dict)

    def mark(self, name: str) -> float:
        """Record the time since the previous mark against `name`. Returns that duration."""
        now = time.monotonic()
        taken = max(0.0, now - self._last)
        self._last = now
        # Added rather than replaced: a stage that happens twice, such as a retried upload, should
        # read as the time it actually cost.
        self.stages[name] = round(self.stages.get(name, 0.0) + taken, 3)
        return taken

    def skip(self) -> None:
        """Move the cursor without recording anything, for time that belongs to nobody."""
        self._last = time.monotonic()

    @property
    def total(self) -> float:
        return round(time.monotonic() - self.started, 3)

    def as_dict(self) -> dict[str, float]:
        return {**self.stages, "total": self.total}


def describe(timings: dict | None, audio_seconds: float | None = None) -> str:
    """One line for a person: the stages that took real time, biggest first.

    Stages under 50 ms are folded away. On a healthy dictation that leaves the API call alone,
    which is the point: the line should be boring until something is wrong.
    """
    if not timings:
        return ""
    total = float(timings.get("total") or 0.0)
    parts = [
        (name, float(value))
        for name, value in timings.items()
        if name != "total" and float(value or 0) >= 0.05
    ]
    parts.sort(key=lambda kv: -kv[1])
    shown = ", ".join(f"{name} {value:.1f}s" for name, value in parts)
    head = f"{total:.1f}s total"
    if audio_seconds:
        head += f" for {audio_seconds:.1f}s of audio"
    return f"{head}" + (f" — {shown}" if shown else "")


def slowest(timings: dict | None) -> tuple[str, float] | None:
    """The stage that took longest, for a report that needs to name one thing."""
    if not timings:
        return None
    parts = [(k, float(v or 0)) for k, v in timings.items() if k != "total"]
    return max(parts, key=lambda kv: kv[1]) if parts else None
