"""Aliases that correct what was misheard without corrupting what was said.

Every name in here is invented. The first version of this file used values copied straight out of a
real alias file, which put a consulting client's name and the name of an engagement for them into a
public repository -- in the tests, in a docstring and in the changelog. Nothing about these tests
needed real data: what they need is an acronym no dictionary contains, a proper noun, and a
plausible mishearing of it, all of which can be made up. Use invented fixtures.


Learned aliases are applied before every other tier with no spell check in front of them. That is
right for "coobernetties" and wrong for "air france", and on 15.12.2026 three aliases in one real
file were verified to be corrupting ordinary text:

    "we flew Air France to Berlin"  ->  "we flew Erfurt to Berlin"
    "Pyotr Tchaikovsky said"           ->  "Pjotr Tschaikowsky said"
    "the VX metric"                ->  "the Vexley metric"

plus one whose replacement was itself a typo — `carromeer -> Carromere`, where the vocabulary
spells it Carrowmere — which had been silently corrupting transcripts since the day it was taught.

The shipped alias file states the rule in a comment: "The misheard form must not be ordinary
English." Nothing enforced it, and `tacheles fix` applied no such test, so the rule bound the file
the project maintains and not the path that writes most of the aliases.
"""

from __future__ import annotations

import json

import pytest

from tacheles import correct
from tacheles.correct import ALWAYS, CAREFUL, Alias

VOCAB = ("Erfurt", "Kubernetes", "Vexley", "VX", "Claude Code", "Carrowmere", "pnpm")
pytestmark = pytest.mark.usefixtures("needs_english_dictionary")


def _apply(text: str, wrong: str, right: str, when: str = ALWAYS) -> correct.CorrectionResult:
    return correct.correct(text, VOCAB, aliases={wrong: Alias(right, when)}, languages=("en",))


# --------------------------------------------------------------------------- the guard


def test_a_careful_alias_leaves_ordinary_text_alone():
    """The case that started this. "Air France" is a real thing to say."""
    result = _apply("we flew Air France to Berlin", "air france", "Erfurt", CAREFUL)
    assert result.text == "we flew Air France to Berlin"
    assert not result.applied


def test_a_held_back_correction_is_offered_rather_than_dropped():
    """It may well have been right this time, so it should be one `tacheles review` away."""
    result = _apply("we flew Air France to Berlin", "air france", "Erfurt", CAREFUL)
    assert [c.after for c in result.suggested] == ["Erfurt"]


def test_a_careful_alias_still_fires_on_a_real_mistranscription():
    result = _apply("the train to Erfrut was late", "erfrut", "Erfurt", CAREFUL)
    assert result.text == "the train to Erfurt was late"


def test_an_always_alias_fires_on_nonsense_as_before():
    result = _apply("install coobernetties now", "coobernetties", "Kubernetes")
    assert result.text == "install Kubernetes now"


def test_no_alias_corrects_away_a_word_in_the_vocabulary():
    """No dictionary contains VX, pnpm or Dokploy, so the spell check cannot defend them. The
    profile is the list of words this person says on purpose."""
    result = _apply("the VX metric improved", "vx", "Vexley", CAREFUL)
    assert result.text == "the VX metric improved"


def test_an_ordinary_phrase_that_is_always_a_mishearing_still_works():
    """The reason "ordinary language" does not downgrade on its own: "cloud code" is made of
    ordinary words and is never anything but a mishearing of a product name. Careful would stop
    it firing at all, and nobody would notice until the corrections quietly stopped working."""
    result = _apply("open cloud code and look", "cloud code", "Claude Code")
    assert result.text == "open Claude Code and look"


def test_without_a_spell_checker_a_careful_alias_holds_back(monkeypatch):
    """Unverifiable counts as ordinary. Needing evidence is the point, and the safe direction is
    that the text survives and the correction is offered.

    Simulated by making a declared dictionary missing, which is the condition that actually sets
    `unverified` — patching spell_unknown alone falls through to the bundled word list and claims
    every word is unknown, which is the opposite of what a missing checker means.
    """
    monkeypatch.setattr(correct, "resolve_dictionaries", lambda langs: ([], ["en"]))
    result = _apply("we flew Air France to Berlin", "air france", "Erfurt", CAREFUL)
    assert result.text == "we flew Air France to Berlin"
    assert result.suggested, "and offered, so it is not simply lost"


# --------------------------------------------------------------------------- storage


@pytest.fixture
def alias_file(tmp_path, monkeypatch):
    path = tmp_path / "aliases.json"
    monkeypatch.setattr(correct, "alias_path", lambda: path)
    return path


def test_an_alias_taught_before_tiers_existed_keeps_working(alias_file):
    """Changing what somebody's existing corrections do without being asked would be worse than
    the problem. A bare string means always, as it always did."""
    alias_file.write_text(json.dumps({"coobernetties": "Kubernetes"}), encoding="utf-8")
    rules = correct.alias_rules(include_defaults=False)
    assert rules["coobernetties"] == Alias("Kubernetes", ALWAYS)


def test_an_always_alias_is_still_stored_as_a_bare_string(alias_file):
    """So the file keeps reading the way it always has for anyone who opens it."""
    correct.save_alias("coobernetties", "Kubernetes", ALWAYS)
    assert json.loads(alias_file.read_text(encoding="utf-8")) == {"coobernetties": "Kubernetes"}


def test_a_careful_alias_records_its_tier(alias_file):
    correct.save_alias("air france", "Erfurt", CAREFUL)
    stored = json.loads(alias_file.read_text(encoding="utf-8"))
    assert stored == {"air france": {"to": "Erfurt", "when": CAREFUL}}
    assert correct.alias_rules(include_defaults=False)["air france"].careful


def test_load_aliases_still_returns_plain_text(alias_file):
    """Every listing and count wants {wrong: right}; only the corrector wants the tier."""
    correct.save_alias("air france", "Erfurt", CAREFUL)
    assert correct.load_aliases(include_defaults=False) == {"air france": "Erfurt"}


def test_a_corrupt_alias_file_is_not_fatal(alias_file):
    alias_file.write_text("{not json", encoding="utf-8")
    assert correct.alias_rules(include_defaults=False) == {}


# --------------------------------------------------------------------------- the review


def test_a_vocabulary_word_is_downgraded_automatically():
    """The only automatic downgrade: a vocabulary entry is an explicit statement of intent."""
    review = correct.review_alias("vx", "Vexley", VOCAB)
    assert review.careful
    assert any("vocabulary" in reason for reason in review.reasons)


def test_ordinary_language_is_reported_but_not_downgraded():
    review = correct.review_alias("air france", "Erfurt", VOCAB)
    assert review.ordinary is True
    assert review.when == ALWAYS, "judgement about 'wrong in every context' belongs to the person"
    assert any("ordinary language" in reason for reason in review.reasons)


def test_a_proper_noun_is_recognised_despite_being_stored_lower_case():
    """Alias keys are stored lower-cased and hunspell knows "France" but not "france". Asking
    only about the stored form made every proper noun look like a mistranscription — which let
    the two aliases that caused this escape the check entirely."""
    assert correct.review_alias("air france", "Erfurt", VOCAB).ordinary is True
    assert correct.review_alias("pyotr tchaikovsky", "Pjotr Tschaikowsky", VOCAB).ordinary is True


def test_nonsense_is_not_reported_as_ordinary():
    assert correct.review_alias("coobernetties", "Kubernetes", VOCAB).ordinary is False


def test_a_misspelled_replacement_is_caught_against_the_vocabulary():
    """The carromeer case. A typo in a replacement corrupts every future transcript silently."""
    review = correct.review_alias("carromeer", "Carromere", VOCAB)
    assert review.target_hint == "Carrowmere"


def test_a_replacement_close_to_a_vocabulary_word_gets_the_word_itself():
    """Better than a warning: name the spelling the vocabulary uses."""
    assert correct.review_alias("summthing", "Kubernertes", VOCAB).target_hint == "Kubernetes"


def test_a_replacement_nobody_recognises_at_all_is_questioned():
    """Nothing to suggest, so all it can do is say so — which is still better than silence, since
    a typo in a replacement corrupts every future transcript."""
    review = correct.review_alias("summthing", "Zorblax", VOCAB)
    assert review.target_hint is None
    assert any("check the spelling" in reason for reason in review.reasons)


def test_a_plausible_multi_word_replacement_is_left_alone():
    """ "Claude Code" is not a misspelling of anything, and questioning it would be noise."""
    review = correct.review_alias("cloud code", "Claude Code", VOCAB)
    assert review.target_hint is None
    assert not any("spelling" in reason for reason in review.reasons)


def test_a_replacement_already_in_the_vocabulary_is_not_questioned():
    review = correct.review_alias("coobernetties", "Kubernetes", VOCAB)
    assert review.target_hint is None
    assert not any("spelling" in reason for reason in review.reasons)


def test_review_says_so_when_it_could_not_check(monkeypatch):
    monkeypatch.setattr(correct, "spell_unknown", lambda tokens, dicts: None)
    review = correct.review_alias("whatever", "Something", ())
    assert any("no spell checker" in reason for reason in review.reasons)
