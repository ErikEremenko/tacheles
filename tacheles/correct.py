"""Post-transcription correction against the user's vocabulary.

Keywords bias the acoustic decode but cannot fix it: in testing, `Beauchamp` still came back as
"Bosham", `Supavisor` as "Supervisor" and `Dokploy` as "Dockploy" even with all of them in the
keyword list. Correcting afterwards against the same vocabulary is free, instant and catches
most of it.

Corrections are tiered by how safe they are, because silently rewriting a real English word is
much worse than leaving a rare one wrong:

* **alias**   - a mapping the user taught explicitly. Always applied. This is how "Bosham" becomes
                "Beauchamp": too phonetically distant for fuzzy matching, trivial once learned.
* **applied** - the token is not a real word in ANY language the speaker declared, and closely
                matches a vocabulary term ("Dockploy" -> "Dokploy"). Safe to apply unattended.
* **suggested** - the token IS a real word somewhere, or we could not check. Never applied
                automatically; surfaced for review, and confirming one stores an alias so it is
                automatic next time.

Multilingual dictation makes that distinction load-bearing. Judging a German word against an
English wordlist alone declares it "not a word" and silently rewrites it: "Gewerbeabmeldung"
(deregistering a business) became "Gewerbeanmeldung" (registering one) at 0.94 similarity, an
inversion of meaning in exactly the legal dictation this is used for. Auto-applying therefore
requires a dictionary for every declared language; without one, everything is suggest-only.

Inflection is the other multilingual trap. "адвокатам" is the dative plural of "адвокат" and
"Gewerbeanmeldungen" the plural of "Gewerbeanmeldung" - both correctly heard, and rewriting them
to the dictionary form would introduce a grammatical error rather than fix a transcription one.
"""

from __future__ import annotations

import contextlib
import difflib
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .config import data_dir, write_private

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


def _hunspell_dirs() -> tuple[str, ...]:
    """Where this system keeps hunspell dictionaries.

    Linux has two conventional directories. macOS has four: Homebrew installs under its own
    prefix, which differs between Apple silicon and Intel, and macOS itself keeps dictionaries in
    /Library/Spelling. Without those, `brew install hunspell` installed a spell checker that
    tacheles could not find, so every fuzzy correction stayed in the suggested tier for ever —
    which looked exactly like the Windows behaviour and was not supposed to be.
    """
    dirs = ["/usr/share/hunspell", "/usr/share/myspell"]
    if sys.platform == "darwin":
        dirs += [
            "/opt/homebrew/share/hunspell",  # Homebrew on Apple silicon
            "/usr/local/share/hunspell",  # Homebrew on Intel
            "/Library/Spelling",  # macOS's own
            str(Path.home() / "Library/Spelling"),
        ]
    return tuple(dirs)


HUNSPELL_DIRS = _hunspell_dirs()


@lru_cache(maxsize=1)
def available_dictionaries() -> dict[str, str]:
    """Map language code -> hunspell dictionary name, e.g. {"de": "de_DE", "ru": "ru_RU"}."""
    # Without this, sorted() hands "en" to en_AG (Antigua) rather than en_US.
    PREFERRED = {
        "en": "en_US",
        "de": "de_DE",
        "ru": "ru_RU",
        "fr": "fr_FR",
        "es": "es_ES",
        "it": "it_IT",
        "pt": "pt_PT",
        "nl": "nl_NL",
        "pl": "pl_PL",
    }
    by_lang: dict[str, list[str]] = {}
    for d in HUNSPELL_DIRS:
        base = Path(d)
        if not base.is_dir():
            continue
        for dic in sorted(base.glob("*.dic")):
            by_lang.setdefault(dic.stem.split("_")[0].lower(), []).append(dic.stem)

    found: dict[str, str] = {}
    for lang, names in by_lang.items():
        for candidate in (PREFERRED.get(lang), f"{lang}_{lang.upper()}"):
            if candidate and candidate in names:
                found[lang] = candidate
                break
        else:
            found[lang] = names[0]
    return found


def resolve_dictionaries(languages: tuple[str, ...]) -> tuple[list[str], tuple[str, ...]]:
    """Dictionary names for the declared languages, and the languages with no dictionary."""
    have = available_dictionaries()
    names: list[str] = []
    missing: list[str] = []
    for lang in languages:
        base = lang.split("-")[0].split("_")[0].lower()
        if base in have:
            if have[base] not in names:
                names.append(have[base])
        else:
            missing.append(base)
    return names, tuple(missing)


def spell_unknown(tokens: list[str], dictionaries: list[str]) -> frozenset[str] | None:
    """Tokens hunspell does not recognise, or None if it could not be consulted.

    Shelling out to hunspell rather than parsing its .dic files is the only correct option.
    The files declare their own encoding (de_DE.dic is ISO-8859-1, so reading it as UTF-8
    silently turns "müssen" into "mssen"), and German validity depends on affix and compounding
    rules that live in the .aff file, not on a literal word list - hunspell accepts
    "Gewerbeabmeldung" as a legitimate compound even though it appears in no .dic entry.
    """
    if not tokens or not dictionaries or not shutil.which("hunspell"):
        return None
    payload = "\n".join(dict.fromkeys(tokens)) + "\n"
    try:
        r = subprocess.run(
            ["hunspell", "-d", ",".join(dictionaries), "-l"],
            input=payload.encode("utf-8"),
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode not in (0, 1):
        return None
    return frozenset(
        w.strip().lower() for w in r.stdout.decode("utf-8", "replace").splitlines() if w.strip()
    )


# --------------------------------------------------------------------------- spoken addresses

# Only these endings turn "dot X" into ".X". Without a fixed list, "meet me at noon dot the
# end" becomes an email address.
TLDS = frozenset(
    {
        "com",
        "org",
        "net",
        "io",
        "dev",
        "app",
        "sh",
        "co",
        "uk",
        "de",
        "ru",
        "fr",
        "es",
        "it",
        "nl",
        "pl",
        "eu",
        "ai",
        "me",
        "info",
        "biz",
        "edu",
        "gov",
        "cloud",
        "tech",
        "xyz",
        "online",
        "site",
        "store",
        "team",
        "live",
        "news",
        "blog",
    }
)

_SPOKEN_EMAIL = re.compile(
    r"(?<!\w)([\w.+-]+)\s+at\s+([\w-]+(?:\s+dot\s+[\w-]+)*)\s+dot\s+(\w+)(?!\w)", re.I
)
_SPOKEN_DOMAIN = re.compile(r"(?<!\w)([\w-]+(?:\s+dot\s+[\w-]+)+)\s+dot\s+(\w+)(?!\w)", re.I)

# The model often writes the domain correctly but leaves "at" as a word: "Erik at example.com".
# Converting that needs care, because "look at github.com" must not become "look@github.com".
# A cue word before the local part is what separates the two, and it is a strong signal: nobody
# writes "email X at Y" meaning the preposition.
_ADDRESS_CUES = r"to|email|e-mail|mail|contact|reach|write|writing|message|ping|cc|bcc|send"
_LISTED_EMAIL = re.compile(
    r"(?<!\w)(?P<sep>and|,|&)\s+(?P<local>[\w.+-]+)\s+at\s+"
    r"(?P<domain>[\w-]+(?:\.[\w-]+)*\.(?P<tld>[a-z]{2,}))(?!\w)",
    re.I,
)
_HALF_SPOKEN_EMAIL = re.compile(
    rf"(?<!\w)(?:(?P<cue>{_ADDRESS_CUES})\s+)(?P<local>[\w.+-]+)\s+at\s+"
    r"(?P<domain>[\w-]+(?:\.[\w-]+)*\.(?P<tld>[a-z]{2,}))(?!\w)",
    re.I,
)


def spoken_addresses(text: str) -> tuple[str, list[Correction]]:
    """Turn dictated email addresses and domains into written form.

    "erik at example dot com" is unambiguous once the ending is a real TLD, and no amount of
    vocabulary biasing makes a speech model write the @ for you. The TLD list is what keeps
    "meet me at noon dot the end" from becoming an address.
    """
    found: list[Correction] = []

    def _email(m: re.Match) -> str:
        if m.group(3).lower() not in TLDS:
            return m.group(0)
        domain = re.sub(r"\s+dot\s+", ".", m.group(2), flags=re.I)
        out = f"{m.group(1)}@{domain}.{m.group(3)}".lower()
        found.append(Correction(m.group(0), out, 1.0, "applied"))
        return out

    def _domain(m: re.Match) -> str:
        if m.group(2).lower() not in TLDS:
            return m.group(0)
        out = (re.sub(r"\s+dot\s+", ".", m.group(1), flags=re.I) + "." + m.group(2)).lower()
        found.append(Correction(m.group(0), out, 1.0, "applied"))
        return out

    def _half(m: re.Match) -> str:
        if m.group("tld").lower() not in TLDS:
            return m.group(0)
        addr = f"{m.group('local')}@{m.group('domain')}".lower()
        found.append(Correction(m.group(0), f"{m.group('cue')} {addr}", 1.0, "applied"))
        return f"{m.group('cue')} {addr}"

    text = _SPOKEN_EMAIL.sub(_email, text)
    text = _HALF_SPOKEN_EMAIL.sub(_half, text)
    if found:
        # "to Erik at example.com and Wexler at example.com": once one recipient has been
        # recognised, the rest of the list does not repeat the cue word.
        def _listed(m: re.Match) -> str:
            if m.group("tld").lower() not in TLDS:
                return m.group(0)
            addr = f"{m.group('local')}@{m.group('domain')}".lower()
            found.append(Correction(m.group(0), f"{m.group('sep')} {addr}", 1.0, "applied"))
            return f"{m.group('sep')} {addr}"

        text = _LISTED_EMAIL.sub(_listed, text)
    text = _SPOKEN_DOMAIN.sub(_domain, text)
    return text, found


# --------------------------------------------------------------------------- aliases


#: When an alias is allowed to fire.
ALWAYS, CAREFUL = "always", "careful"


@dataclass(frozen=True)
class Alias:
    """A learned correction, and how freely it may be applied.

    Aliases exist because the model hears something phonetically distant from the right word, and
    they are applied before every other tier with no spell check in front of them. That is right
    for "coobernetties" and wrong for "air france", and the difference is not something the code
    could tell until it was asked to.

    `always`   the misheard form is not ordinary language, so correcting it cannot destroy
               anything. "coobernetties", "P and PM", "takhiless".
    `careful`  the misheard form is also real text, so it is corrected only where the surrounding
               words show it was a mistranscription — at least one word of the match unrecognised
               by the spell checker. This is what stops "we flew Air France to Berlin" becoming
               "we flew Erfurt to Berlin", which it did.

    The shipped `default_aliases.toml` states this as rule 1 in a comment: "The misheard form must
    not be ordinary English." Nothing enforced it, and `tacheles fix` applied no such test to what
    a user taught, which is how the rule the project wrote for itself was broken only by the path
    that writes most of the aliases.
    """

    to: str
    when: str = ALWAYS

    @property
    def careful(self) -> bool:
        return self.when == CAREFUL


def alias_path() -> Path:
    return data_dir() / "aliases.json"


def default_alias_path() -> Path:
    return Path(__file__).resolve().parent / "data" / "default_aliases.toml"


@lru_cache(maxsize=1)
def default_aliases() -> dict[str, str]:
    """Corrections shipped with tacheles.

    These are manglings seen repeatedly that no amount of vocabulary biasing fixes, because what
    the model heard is phonetically distant from the right word. The bar for inclusion is high:
    the misheard form must not be ordinary English, which is why "my sequel" for MySQL and
    "colonel" for kernel are deliberately absent however common those mistakes are.
    """
    try:
        import tomllib

        raw = tomllib.loads(default_alias_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k).lower(): str(v) for k, v in (raw.get("aliases") or {}).items() if k and v}


def load_aliases(include_defaults: bool = True) -> dict[str, str]:
    """Learned aliases as plain text, layered over the shipped ones so the user's always win.

    Kept returning `{wrong: right}` because that is what every listing and count wants. The tier
    lives in alias_rules().
    """
    return {wrong: rule.to for wrong, rule in alias_rules(include_defaults).items()}


def alias_rules(include_defaults: bool = True) -> dict[str, Alias]:
    """Learned aliases with their tier.

    A stored value may be a bare string, which is every alias taught before tiers existed. Those
    keep their old behaviour — `always` — rather than being reinterpreted: changing what somebody's
    existing corrections do without being asked would be worse than the problem.
    """
    merged: dict[str, Alias] = (
        {wrong: Alias(right, ALWAYS) for wrong, right in default_aliases().items()}
        if include_defaults
        else {}
    )
    try:
        raw = json.loads(alias_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return merged
    for key, value in raw.items():
        if not key:
            continue
        if isinstance(value, dict):
            to = str(value.get("to") or "")
            when = str(value.get("when") or ALWAYS)
            if to:
                merged[str(key).lower()] = Alias(to, CAREFUL if when == CAREFUL else ALWAYS)
        elif value:
            merged[str(key).lower()] = Alias(str(value), ALWAYS)
    return merged


@dataclass(frozen=True)
class AliasReview:
    """What is worth knowing before an alias is stored."""

    when: str
    reasons: tuple[str, ...] = ()
    target_hint: str | None = None
    #: True when the misheard form is ordinary language, whether or not the tier was changed.
    #: Reported rather than acted on: see review_alias for why that is not sufficient grounds.
    ordinary: bool = False

    @property
    def careful(self) -> bool:
        return self.when == CAREFUL


def _unrecognised(words: list[str], dicts: list[str]) -> frozenset[str] | None:
    """Words no dictionary knows, in any capitalisation.

    An alias key is stored lower-cased, and hunspell knows "France" but not "france". Asking only
    about the stored form makes every proper noun look like a mistranscription — which let
    `air france` and `pyotr tchaikovsky`, the two aliases that started this, escape the careful tier
    entirely. Both forms are asked, and a word counts as unknown only if neither is recognised.
    """
    if not words:
        return frozenset()
    # Asked about the title-case form only. spell_unknown lower-cases what it returns, so asking
    # about "france" and "France" in one call collapses both answers into the same key and the
    # recognised one is lost. Title case is the generous question: a word hunspell knows in any
    # capitalisation is known in that one, and a genuine mistranscription is unknown either way.
    unknown = spell_unknown([w.title() for w in words], dicts)
    if unknown is None:
        return None
    # Lower-cased, like everything spell_unknown returns, so every caller can compare one way.
    return frozenset(w.lower() for w in words if w.title().lower() in unknown)


def review_alias(
    wrong: str, right: str, vocab: tuple[str, ...] = (), languages: tuple[str, ...] = ("en",)
) -> AliasReview:
    """Decide how freely an alias may be applied, and what to warn about.

    This is the check that was missing. The shipped alias file states the rule in a comment —
    "The misheard form must not be ordinary English" — and lists what was rejected under it, but
    `tacheles fix` applied no such test, so the rule bound the file the project maintains and not
    the path that writes most of the aliases. That is how `air france -> Erfurt` and
    `VX -> Vexley` came to exist.

    Nothing here refuses. The user heard what they heard, and a tool that argues with a correction
    somebody is certain of is a tool they stop using. It picks the tier and says why.
    """
    wrong, right = wrong.strip(), right.strip()
    reasons: list[str] = []
    when = ALWAYS

    dicts, _missing = resolve_dictionaries(languages or ("en",))
    known = frozenset(term.strip().lower() for term in vocab if term.strip())

    # 1. Is the misheard form ordinary text? Then correcting it everywhere destroys real writing.
    source_words = [w for w in TOKEN_RE.findall(wrong) if w]
    unknown = _unrecognised(source_words, dicts)
    if wrong.lower() in known:
        # The only automatic downgrade. A vocabulary entry is an explicit statement that this is
        # a word you say on purpose, which no heuristic needs to second-guess.
        when = CAREFUL
        reasons.append(
            f"{wrong!r} is already in your vocabulary, so it will be corrected only where the "
            "surrounding words show a mistranscription"
        )
    elif unknown is not None and source_words and not unknown:
        # Warned about, not downgraded. Being ordinary language is not sufficient grounds: the
        # shipped aliases include "cloud code" for "Claude Code", which is made entirely of
        # ordinary words and is nonetheless always a mishearing. Downgrading that would stop it
        # firing at all, and nobody would notice until the corrections quietly stopped working.
        # Whether a phrase is "wrong in every context" is judgement, and judgement belongs to the
        # person, so this says what it sees and leaves the decision to them.
        reasons.append(
            f"{wrong!r} is ordinary language, so this will also change it where you meant it"
        )
    elif unknown is None:
        reasons.append("no spell checker here, so this could not be checked against a dictionary")

    # 2. Is the correction itself right? A target nobody recognises is usually a typo, and a typo
    #    in a target corrupts every future transcript silently.
    target_hint = None
    target_words = [w for w in TOKEN_RE.findall(right) if w]
    if target_words and known:
        close = difflib.get_close_matches(right.lower(), sorted(known), n=1, cutoff=0.82)
        if close and close[0] != right.lower():
            match = next((t for t in vocab if t.strip().lower() == close[0]), close[0])
            if match != right:
                target_hint = match
    if target_hint is None and target_words:
        unknown_target = _unrecognised(target_words, dicts)
        if (
            unknown_target
            and right.lower() not in known
            and all(w.lower() in unknown_target for w in target_words)
        ):
            reasons.append(
                f"{right!r} is in neither your vocabulary nor a dictionary — check the spelling"
            )

    ordinary = bool(unknown is not None and source_words and not unknown)
    return AliasReview(when, tuple(reasons), target_hint, ordinary)


def save_alias(wrong: str, right: str, when: str = ALWAYS) -> Path:
    wrong = wrong.strip()
    right = right.strip()
    if not wrong or not right:
        raise ValueError("both the misheard text and the correction are required")
    raw: dict = {}
    with contextlib.suppress(OSError, json.JSONDecodeError):
        raw = json.loads(alias_path().read_text(encoding="utf-8"))
    # Stored as an object only when it needs to be. An always-alias stays a bare string, so the
    # file keeps reading the way it always has for anyone who opens it.
    raw[wrong.lower()] = {"to": right, "when": CAREFUL} if when == CAREFUL else right
    return write_private(
        alias_path(), json.dumps(dict(sorted(raw.items())), indent=1, ensure_ascii=False)
    )


def forget_alias(wrong: str) -> bool:
    aliases = load_aliases(include_defaults=False)
    if wrong.lower() not in aliases:
        return False
    aliases.pop(wrong.lower())
    write_private(
        alias_path(), json.dumps(dict(sorted(aliases.items())), indent=1, ensure_ascii=False)
    )
    return True


# --------------------------------------------------------------------------- matching


def _index(
    vocab: tuple[str, ...],
) -> tuple[dict[str, str], list[str], dict[int, list[str]], dict[str, str]]:
    """Map lowercase -> canonical, plus the single-word, n-word and despaced pools.

    The despaced pool exists because the commonest technical mistranscription is a compound
    term split into ordinary words: "fast API" for FastAPI, "postgres SQL" for PostgreSQL,
    "web socket" for WebSocket, "P and PM" for pnpm. None of those match anything by n-gram
    similarity — "fast api" against "fastapi" scores well only once the space is gone.
    """
    canon: dict[str, str] = {}
    singles: list[str] = []
    multi: dict[int, list[str]] = {}
    despaced: dict[str, str] = {}
    for term in vocab:
        low = term.lower()
        canon.setdefault(low, term)
        n = len(term.split())
        if n == 1:
            singles.append(low)
            # Only worth it for terms that are actually compounds.
            if len(low) >= 5:
                despaced.setdefault(low.replace("-", "").replace("_", ""), term)
        else:
            multi.setdefault(n, []).append(low)
    return canon, singles, multi, despaced


def _best(candidate: str, pool: list[str]) -> tuple[str | None, float]:
    if not pool:
        return None, 0.0
    hits = difflib.get_close_matches(candidate, pool, n=1, cutoff=MIN_RATIO)
    if not hits:
        return None, 0.0
    return hits[0], difflib.SequenceMatcher(None, candidate, hits[0]).ratio()


def _is_mere_extension(token: str, target: str) -> bool:
    """True when the vocabulary term is just the token plus a suffix.

    "dispute" -> "disputer" and "session" -> "session_id" score very highly but are almost
    always a correctly-heard English word next to a longer vocabulary entry, not a mishearing.
    """
    t, g = token.lower(), target.lower()
    return g.startswith(t) and len(g) > len(t)


def _is_prefixed(token: str, target: str) -> bool:
    """True when the vocabulary term is the token with something stuck on the front.

    "group" scores 0.91 against "cgroup", but a real English word next to a longer technical
    term is not a mishearing, it is just a word.
    """
    t, g = token.lower(), target.lower()
    return g.endswith(t) and len(g) > len(t) and len(g) - len(t) <= 3


def _is_inflection(token: str, target: str) -> bool:
    """True when the token is the vocabulary term carrying an inflectional ending.

    German and Russian inflect heavily: "адвокатам" is the dative plural of "адвокат" and
    "Gewerbeanmeldungen" the plural of "Gewerbeanmeldung". Both are correctly heard, and
    rewriting them to the dictionary form would be a grammatical error, not a correction.
    """
    t, g = token.lower(), target.lower()
    return t.startswith(g) and len(t) > len(g) and len(t) - len(g) <= 4


def _is_ordinary(
    text: str, unknown: frozenset[str], unverified: bool, vocab: frozenset[str] = frozenset()
) -> bool:
    """Whether this looks like something somebody meant to say.

    Two ways for it to count, because a dictionary alone is not enough:

    * Every word is recognised by the spell checker. That covers "air france" and "Tchaikovsky
      Putin" — real text an alias must not quietly rewrite.
    * It is in the vocabulary. No dictionary contains "VX", "pnpm" or "Dokploy", so the spell
      check cannot defend them; the profile is the list of words this person says on purpose, and
      correcting one of those away is wrong whatever tier the alias is.

    Unverifiable counts as ordinary: without a dictionary for a declared language there is no
    evidence the text was wrong, and needing evidence is the whole point of the careful tier. That
    makes a careful alias inert where there is no spell checker, which is the safe direction — the
    text survives and the correction is offered for review instead.
    """
    if text.strip().lower() in vocab:
        return True
    if unverified:
        return True
    words = [w for w in re.findall(r"[^\W\d_][\w'-]*", text) if w]
    if not words:
        return False
    return all(w.lower() not in unknown for w in words)


def _classify(
    token: str, target: str, ratio: float, unknown: frozenset[str], unverified: bool
) -> str | None:
    """Decide whether a match is safe to apply, only worth suggesting, or neither.

    Auto-applying requires positive evidence that the token is not a legitimate word in any
    language the speaker declared. Without a dictionary for one of those languages we have no
    such evidence, so we only suggest. Losing an automatic fix is trivial; silently turning
    "Gewerbeabmeldung" into "Gewerbeanmeldung" - opposite legal acts - is not.
    """
    if token.lower() == target.lower():
        return None  # already correct apart from case, handled by the caller
    if (
        _is_mere_extension(token, target)
        or _is_inflection(token, target)
        or _is_prefixed(token, target)
    ):
        return None
    if unverified:
        # We could not check every declared language, so we have no grounds to rewrite.
        return "suggested" if ratio >= AUTO_RATIO else None
    # For a phrase, ask whether ANY constituent word is unrecognised. Testing the whole phrase
    # against a set built from single tokens can never match, which silently made every
    # multi-word correction unapprovable.
    parts = token.split()
    recognised = (
        all(w.lower() not in unknown for w in parts)
        if len(parts) > 1
        else (token.lower() not in unknown)
    )
    if recognised:
        # The spell checker recognises it: a real word in one of the speaker's languages.
        return "suggested" if ratio >= AUTO_RATIO else None
    return "applied" if ratio >= AUTO_RATIO else "suggested"


# Unicode letters, so Cyrillic and other scripts are visible. `[^\W\d_]` is "word
# character that is not a digit or underscore", i.e. any letter in any script.
TOKEN_RE = re.compile(r"[^\W\d_]+(?:['’_-][^\W\d_]+)*", re.UNICODE)


def _rejoin_compounds(
    text: str, despaced: dict[str, str], known: frozenset[str] = frozenset()
) -> tuple[str, list[Correction], list[Correction]]:
    """Rejoin compound terms the model split into separate words.

    "fast API" for FastAPI, "postgres SQL" for PostgreSQL, "web socket" for WebSocket. None of
    these are reachable by ordinary similarity — "fast api" scores against "fastapi" only once
    the space is gone.

    Candidate spans must be found with an OVERLAPPING window over word positions. A regex
    alternation matches non-overlapping pairs, which silently aligns to the wrong boundary and
    misses "web socket" in "check the web socket in Grafana". Replacements are then applied from
    the end backwards, because rewriting left to right invalidates every later offset.
    """
    words = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"[^\W\d_][\w'-]*", text)]
    applied: list[Correction] = []
    suggested: list[Correction] = []
    chosen: list[tuple[int, int, str, Correction]] = []
    taken: set[int] = set()

    # Longer spans first so a three-word compound wins over its own first two words.
    for n in (3, 2):
        for i in range(len(words) - n + 1):
            if any(j in taken for j in range(i, i + n)):
                continue
            if _spans_address_punctuation(text, words[i][1], words[i + n - 1][2]):
                continue
            phrase = text[words[i][1] : words[i + n - 1][2]]
            joined = re.sub(r"[\s_-]+", "", phrase.lower())
            if len(joined) < 5:
                continue
            target = despaced.get(joined)
            ratio = 1.0
            if target is None:
                # Three-word spans may match fuzzily, but only at very high confidence:
                # a loose threshold there reliably eats the word after the real term.
                threshold = 0.93 if n > 2 else 0.90
                # If one word of the span is already a vocabulary term on its own, the span is
                # that term plus a neighbour ("to kubernetes"), not a split compound.
                if any(w[0].lower() in known for w in words[i : i + n]):
                    continue
                hit, ratio = _best(joined, list(despaced))
                if hit is None or ratio < threshold:
                    continue
                target = despaced[hit]
            if phrase == target:
                continue
            # The individual words are real English ("fast", "api"), so the usual real-word
            # guard would veto this. Rejoining is a different operation, and the words had to
            # be adjacent in exactly this order.
            # 0.90 separates "Antioch ia" (0.900) from "Antioch opened" (0.818). The words had
            # to be adjacent in exactly this order for the despaced form to match at all.
            kind = "applied" if ratio >= 0.90 else "suggested"
            corr = Correction(phrase, target, ratio, kind)
            if kind == "applied":
                chosen.append((words[i][1], words[i + n - 1][2], target, corr))
                taken.update(range(i, i + n))
                applied.append(corr)
            else:
                suggested.append(corr)

    for start, end, target, _corr in sorted(chosen, reverse=True):
        text = text[:start] + target + text[end:]
    return text, applied, suggested


# A span may not reach across these: they join the parts of an address, and "example.com" is a
# literal string rather than two words that happen to be adjacent.
_ADDRESS_JOINERS = re.compile(r"[@./\\]")


def _spans_address_punctuation(text: str, start: int, end: int) -> bool:
    return bool(_ADDRESS_JOINERS.search(text[start:end]))


def _inside_address(text: str, start: int, end: int) -> bool:
    """Is this token part of an email address, domain or path?

    Vocabulary casing must not reach inside one: "you@example.com" is a literal string,
    and rewriting it to "you@Example.com" produces an address that does not work.
    """
    before = text[start - 1] if start > 0 else " "
    after = text[end] if end < len(text) else " "
    if before in "@/" or after == "@":
        return True
    # A dot only counts as address-like when it joins two word characters, so a sentence
    # ending in the term is untouched.
    if before == "." and start > 1 and (text[start - 2].isalnum() or text[start - 2] == "-"):
        return True
    return after == "." and end + 1 < len(text) and text[end + 1].isalnum()


def correct(
    text: str,
    vocab: tuple[str, ...],
    aliases: dict[str, str] | dict[str, Alias] | None = None,
    languages: tuple[str, ...] = ("en",),
    cfg_spoken: bool = True,
) -> CorrectionResult:
    """Correct a transcript against the vocabulary. Never raises on odd input.

    `aliases` accepts either shape: a plain mapping, where every entry is treated as `always`,
    which is what a caller passing its own corrections means; or the tiered mapping from
    alias_rules(), which is what a dictation uses.
    """
    if not text.strip():
        return CorrectionResult(text)
    if aliases is None:
        rules = alias_rules()
    else:
        rules = {
            wrong: value if isinstance(value, Alias) else Alias(str(value), ALWAYS)
            for wrong, value in aliases.items()
        }
    langs = languages or ("en",)
    dicts, missing = resolve_dictionaries(langs)
    tokens = TOKEN_RE.findall(text)
    unknown = spell_unknown(tokens, dicts)
    if unknown is None:
        # No hunspell. The English wordlist still works, but it can only speak for English,
        # so anything multilingual drops to suggest-only.
        ew = english_words()
        unknown = frozenset(t.lower() for t in tokens if t.lower() not in ew)
        unverified = bool(missing) or {x.split("-")[0].lower() for x in langs} != {"en"}
    else:
        unverified = bool(missing)
    canon, singles, multi, despaced = _index(vocab)
    # The words this person says on purpose. An alias must not correct one of them away.
    known = frozenset(term.strip().lower() for term in vocab if term.strip())
    applied: list[Correction] = []
    suggested: list[Correction] = []
    out = text

    # 0. Dictated addresses become written ones before anything else looks at them.
    if cfg_spoken:
        out, addr = spoken_addresses(out)
        applied.extend(addr)

    # Every substitution below uses the CALLABLE form of re.sub. The string form parses its
    # replacement as a template, so a vocabulary term or alias containing \1 or \g<0> would be
    # read as a backreference instead of literal text. A callable is never parsed.
    # 1. Learned aliases, longest first so multi-word aliases win over their parts.
    for wrong in sorted(rules, key=len, reverse=True):
        rule = rules[wrong]
        right = rule.to
        pattern = re.compile(rf"(?<!\w){re.escape(wrong)}(?!\w)", re.I)
        changed = 0
        held_back = 0

        def _apply(match, _right=right, _rule=rule):
            nonlocal changed, held_back
            # Text that is already the replacement is not a correction. Without this, a
            # case-only alias ("PNPM" -> "pnpm") matched correct text and reported pnpm -> pnpm.
            if match.group(0) == _right:
                return match.group(0)
            # A careful alias fires only where the match is not ordinary language. "air france"
            # is a real thing to say, and correcting it unconditionally destroyed the sentence.
            if _rule.careful and _is_ordinary(match.group(0), unknown, unverified, known):
                held_back += 1
                return match.group(0)
            changed += 1
            return _right

        out = pattern.sub(_apply, out)
        if changed:
            applied.append(Correction(wrong, right, 1.0, "alias"))
        if held_back and not changed:
            # Offered rather than applied, so a correction that was right this time is one
            # `tacheles review` away instead of lost.
            suggested.append(Correction(wrong, right, 1.0, "suggested"))

    # 2. Compound terms that the model split into separate words.
    if despaced:
        out, _rejoined_applied, _rejoined_suggested = _rejoin_compounds(
            out, despaced, frozenset(canon)
        )
        applied.extend(_rejoined_applied)
        suggested.extend(_rejoined_suggested)

    # 3. Multi-word vocabulary terms.
    if multi:
        words = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"[^\W\d_][\w'-]*", out)]
        chosen: list[tuple[int, int, str]] = []
        taken: set[int] = set()
        for n in sorted(multi, reverse=True):
            pool = multi[n]
            for i in range(len(words) - n + 1):
                if any(j in taken for j in range(i, i + n)):
                    continue
                if _spans_address_punctuation(out, words[i][1], words[i + n - 1][2]):
                    continue
                phrase = out[words[i][1] : words[i + n - 1][2]]
                target, ratio = _best(phrase.lower(), pool)
                if not target:
                    continue
                kind = _classify(phrase, canon[target], ratio, unknown, unverified)
                if kind is None:
                    continue
                corr = Correction(phrase, canon[target], ratio, kind)
                if kind == "applied":
                    chosen.append((words[i][1], words[i + n - 1][2], canon[target]))
                    taken.update(range(i, i + n))
                    applied.append(corr)
                else:
                    suggested.append(corr)
        # Apply from the end so earlier offsets stay valid.
        for start, end, target in sorted(chosen, reverse=True):
            out = out[:start] + target + out[end:]

    # 3. Single tokens.
    seen: set[str] = set()
    for match in list(TOKEN_RE.finditer(out)):
        token = match.group(0)
        if len(token) < MIN_LEN or token.lower() in seen:
            continue
        if _inside_address(out, match.start(), match.end()):
            continue
        low = token.lower()
        if low in canon:
            # Known term — fix only the casing, which is what keywords are for.
            if token != canon[low]:
                # Per-occurrence, because a global substitution triggered by a standalone
                # "example" also rewrote the one inside you@example.com.
                changed = 0

                def _case(m, _r=canon[low], _text=out):
                    nonlocal changed
                    if _inside_address(_text, m.start(), m.end()):
                        return m.group(0)
                    changed += 1
                    return _r

                out = re.sub(rf"(?<!\w){re.escape(token)}(?!\w)", _case, out)
                if changed:
                    applied.append(Correction(token, canon[low], 1.0, "applied"))
            seen.add(low)
            continue
        target, ratio = _best(low, singles)
        if not target:
            continue
        kind = _classify(token, canon[target], ratio, unknown, unverified)
        if kind is None:
            continue
        corr = Correction(token, canon[target], ratio, kind)
        if kind == "applied":
            out = re.sub(rf"(?<!\w){re.escape(token)}(?!\w)", lambda _m, r=canon[target]: r, out)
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
    """Record suggestions from the last dictation so `tacheles review` can act on them."""
    if not result.suggested:
        clear_pending()
        return
    payload = {
        "text": final_text,
        "applied": [c.as_dict() for c in result.applied],
        "suggested": [c.as_dict() for c in result.suggested],
    }
    with contextlib.suppress(OSError):
        write_private(pending_path(), json.dumps(payload, indent=1, ensure_ascii=False))


def read_pending() -> dict:
    try:
        return json.loads(pending_path().read_text(encoding="utf-8"))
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
        # suggestion that looks like a term is known (e.g. "session_id lookup").
        parts = [w for w in sugg.split() if len(w) > 2]
        if sugg.lower() in known or (parts and all(w.lower() in known for w in parts)):
            out.append(Correction(span, sugg, conf, "model"))
    return out
