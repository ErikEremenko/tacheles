"""Post-transcription correction against the user's vocabulary.

Keywords bias the acoustic decode but cannot fix it: in testing, `Beauchamp` still came back as
"Bosham", `Supavisor` as "Supervisor" and `Dokploy` as "Dockploy" even with all of them in the
keyword list. Correcting afterwards against the same vocabulary is free, instant and catches
most of it.

Corrections are tiered by how safe they are, because silently rewriting a real English word is
much worse than leaving a rare one wrong:

* **alias**   - a mapping the user taught explicitly. Always applied. This is how "Bosham" becomes
                "Beauchamp": too phonetically distant for fuzzy matching, trivial once learned.
* **applied** - the transcript token is not a real English word and closely matches a vocabulary
                term ("Dockploy" -> "Dokploy"). Safe to apply unattended.
* **suggested** - the token IS a real English word that also closely matches a vocabulary term
                ("supervisor" -> "Supavisor", "blob" -> "CLOB"). Never applied automatically;
                surfaced for review, and confirming one stores an alias so it is automatic next
                time.
"""

from __future__ import annotations

import contextlib
import difflib
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .config import data_dir

WORDLIST_PATHS = ("/usr/share/dict/words", "/usr/share/dict/linux.words")

# Below this similarity we do not consider two strings the same term at all.
MIN_RATIO = 0.80
# Applying unattended demands more confidence than merely suggesting.
AUTO_RATIO = 0.84
# Never touch tokens shorter than this; too many false positives.
MIN_LEN = 4


@dataclass
class Correction:
    before: str
    after: str
    ratio: float
    kind: str  # alias | applied | suggested

    def as_dict(self) -> dict:
        return {
            "before": self.before,
            "after": self.after,
            "ratio": round(self.ratio, 3),
            "kind": self.kind,
        }


@dataclass
class CorrectionResult:
    text: str
    applied: list[Correction] = field(default_factory=list)
    suggested: list[Correction] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.applied)


# --------------------------------------------------------------------------- wordlist


@lru_cache(maxsize=1)
def english_words() -> frozenset[str]:
    """Lowercased system wordlist, used only to decide whether a correction is safe."""
    for p in WORDLIST_PATHS:
        path = Path(p)
        if not path.exists():
            continue
        try:
            return frozenset(
                w.strip().lower()
                for w in path.read_text(encoding="utf-8", errors="ignore").splitlines()
                if w.strip() and w.strip().isalpha()
            )
        except OSError:
            continue
    return frozenset()


# --------------------------------------------------------------------------- aliases


def alias_path() -> Path:
    return data_dir() / "aliases.json"


def load_aliases() -> dict[str, str]:
    try:
        raw = json.loads(alias_path().read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return {str(k).lower(): str(v) for k, v in raw.items() if k and v}


def save_alias(wrong: str, right: str) -> Path:
    wrong = wrong.strip()
    right = right.strip()
    if not wrong or not right:
        raise ValueError("both the misheard text and the correction are required")
    aliases = load_aliases()
    aliases[wrong.lower()] = right
    p = alias_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(dict(sorted(aliases.items())), indent=1, ensure_ascii=False))
    return p


def forget_alias(wrong: str) -> bool:
    aliases = load_aliases()
    if wrong.lower() not in aliases:
        return False
    aliases.pop(wrong.lower())
    alias_path().write_text(json.dumps(dict(sorted(aliases.items())), indent=1, ensure_ascii=False))
    return True


# --------------------------------------------------------------------------- matching


def _index(vocab: tuple[str, ...]) -> tuple[dict[str, str], list[str], dict[int, list[str]]]:
    """Map lowercase -> canonical, plus the single-word and n-word candidate pools."""
    canon: dict[str, str] = {}
    singles: list[str] = []
    multi: dict[int, list[str]] = {}
    for term in vocab:
        low = term.lower()
        canon.setdefault(low, term)
        n = len(term.split())
        if n == 1:
            singles.append(low)
        else:
            multi.setdefault(n, []).append(low)
    return canon, singles, multi


def _best(candidate: str, pool: list[str]) -> tuple[str | None, float]:
    if not pool:
        return None, 0.0
    hits = difflib.get_close_matches(candidate, pool, n=1, cutoff=MIN_RATIO)
    if not hits:
        return None, 0.0
    return hits[0], difflib.SequenceMatcher(None, candidate, hits[0]).ratio()


def _is_mere_extension(token: str, target: str) -> bool:
    """True when the vocabulary term is just the token plus a suffix.

    "dispute" -> "disputer" and "condition" -> "session_id" score very highly but are almost
    always a correctly-heard English word next to a longer vocabulary entry, not a mishearing.
    """
    t, g = token.lower(), target.lower()
    return g.startswith(t) and len(g) > len(t)


def _classify(token: str, target: str, ratio: float) -> str | None:
    """Decide whether a match is safe to apply, only worth suggesting, or neither."""
    if token.lower() == target.lower():
        return None  # already correct apart from case handled by the caller
    if _is_mere_extension(token, target):
        return None
    is_english = token.lower() in english_words()
    if is_english:
        # Real word. Rewriting it unattended would corrupt ordinary dictation.
        return "suggested" if ratio >= AUTO_RATIO else None
    return "applied" if ratio >= AUTO_RATIO else "suggested"


TOKEN_RE = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'_-]*")


def correct(
    text: str, vocab: tuple[str, ...], aliases: dict[str, str] | None = None
) -> CorrectionResult:
    """Correct a transcript against the vocabulary. Never raises on odd input."""
    if not text.strip():
        return CorrectionResult(text)
    aliases = load_aliases() if aliases is None else aliases
    canon, singles, multi = _index(vocab)
    applied: list[Correction] = []
    suggested: list[Correction] = []
    out = text

    # 1. Learned aliases, longest first so multi-word aliases win over their parts.
    for wrong in sorted(aliases, key=len, reverse=True):
        right = aliases[wrong]
        pattern = re.compile(rf"(?<!\w){re.escape(wrong)}(?!\w)", re.I)
        if pattern.search(out):
            out, n = pattern.subn(right.replace("\\", r"\\"), out)
            if n:
                applied.append(Correction(wrong, right, 1.0, "alias"))

    # 2. Multi-word vocabulary terms, longest n-gram first.
    for n in sorted(multi, reverse=True):
        for match in list(re.finditer(rf"(?<!\w)((?:[\w'-]+\s+){{{n - 1}}}[\w'-]+)(?!\w)", out)):
            phrase = match.group(1)
            target, ratio = _best(phrase.lower(), multi[n])
            if not target:
                continue
            kind = _classify(phrase, canon[target], ratio)
            if kind is None:
                continue
            corr = Correction(phrase, canon[target], ratio, kind)
            if kind == "applied":
                out = out[: match.start(1)] + canon[target] + out[match.end(1) :]
                applied.append(corr)
            else:
                suggested.append(corr)

    # 3. Single tokens.
    seen: set[str] = set()
    for match in list(TOKEN_RE.finditer(out)):
        token = match.group(0)
        if len(token) < MIN_LEN or token.lower() in seen:
            continue
        low = token.lower()
        if low in canon:
            # Known term — fix only the casing, which is what keywords are for.
            if token != canon[low]:
                out = re.sub(rf"(?<!\w){re.escape(token)}(?!\w)", canon[low], out)
                applied.append(Correction(token, canon[low], 1.0, "applied"))
            seen.add(low)
            continue
        target, ratio = _best(low, singles)
        if not target:
            continue
        kind = _classify(token, canon[target], ratio)
        if kind is None:
            continue
        corr = Correction(token, canon[target], ratio, kind)
        if kind == "applied":
            out = re.sub(rf"(?<!\w){re.escape(token)}(?!\w)", canon[target], out)
            applied.append(corr)
            seen.add(low)
        else:
            suggested.append(corr)

    # De-duplicate suggestions on the same token.
    uniq: dict[str, Correction] = {}
    for c in suggested:
        uniq.setdefault(c.before.lower(), c)
    return CorrectionResult(out, applied, list(uniq.values()))


# --------------------------------------------------------------------------- review queue


def pending_path() -> Path:
    return data_dir() / "pending-review.json"


def write_pending(result: CorrectionResult, final_text: str) -> None:
    """Record suggestions from the last dictation so `dictospeak review` can act on them."""
    if not result.suggested:
        clear_pending()
        return
    payload = {
        "text": final_text,
        "applied": [c.as_dict() for c in result.applied],
        "suggested": [c.as_dict() for c in result.suggested],
    }
    try:
        p = pending_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(payload, indent=1, ensure_ascii=False))
    except OSError:
        pass


def read_pending() -> dict:
    try:
        return json.loads(pending_path().read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def clear_pending() -> None:
    with contextlib.suppress(OSError):
        pending_path().unlink()


# --------------------------------------------------------------------------- model review

REVIEW_SYSTEM = (
    "You proofread speech-to-text transcripts for a specific speaker. You are given the "
    "transcript and the speaker's domain vocabulary. Find words or short spans that look "
    "MISTRANSCRIBED - acoustically plausible but wrong in context, especially names and "
    "technical terms that resemble a vocabulary entry.\n"
    "Rules:\n"
    "- Only flag genuine suspicions. An ordinary English word used correctly is NOT a finding.\n"
    "- `suggestion` must be a vocabulary entry, or omitted if you cannot name a better word.\n"
    "- `confidence` is 0.0-1.0: how sure you are that the span is wrong.\n"
    "- Return at most 6 findings, highest confidence first. Return an empty list if the "
    "transcript looks correct."
)

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "span": {"type": "string"},
                    "suggestion": {"type": "string"},
                    "confidence": {"type": "number"},
                    "why": {"type": "string"},
                },
                "required": ["span", "suggestion", "confidence", "why"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["findings"],
    "additionalProperties": False,
}


def model_review(
    client, text: str, vocab: tuple[str, ...], model: str = "gpt-4o-mini", max_terms: int = 400
) -> list[Correction]:
    """Ask a cheap model which spans look mistranscribed. Never fatal; returns [] on failure.

    This catches what fuzzy matching cannot: a span that is phonetically distant from the right
    word but obviously wrong in context. Costs a fraction of a cent per dictation.
    """
    if not text.strip() or not vocab:
        return []
    terms = ", ".join(vocab[:max_terms])
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": REVIEW_SYSTEM},
                {"role": "user", "content": f"Vocabulary:\n{terms}\n\nTranscript:\n{text}"},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "review", "schema": REVIEW_SCHEMA, "strict": True},
            },
            temperature=0,
            timeout=20,
        )
        data = json.loads(resp.choices[0].message.content or "{}")
    except Exception:  # noqa: BLE001 - a failed review must never lose the transcript
        return []

    # The model is told to suggest a vocabulary entry, but it will occasionally invent one
    # ("dispute_liveness"). Anything not actually in the vocabulary is dropped.
    known = {v.lower() for v in vocab}
    out: list[Correction] = []
    for f in (data.get("findings") or [])[:6]:
        span = str(f.get("span", "")).strip()
        sugg = str(f.get("suggestion", "")).strip()
        try:
            conf = float(f.get("confidence", 0))
        except (TypeError, ValueError):
            conf = 0.0
        if not (span and sugg and span.lower() != sugg.lower() and conf > 0):
            continue
        # Accept the suggestion if it is a vocabulary entry, or if every word of a multi-word
        # suggestion that looks like a term is known (e.g. "session_id dedup").
        parts = [w for w in sugg.split() if len(w) > 2]
        if sugg.lower() in known or (parts and all(w.lower() in known for w in parts)):
            out.append(Correction(span, sugg, conf, "model"))
    return out
