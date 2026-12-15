from tacheles import correct

# Public product names, ordinary German, and invented names. Nothing project-specific:
# a test fixture is published, and other people's vocabulary should not be.
VOCAB = (
    "Dokploy",
    "Supavisor",
    "Steuerberater",
    "Wexler",
    "Beauchamp",
    "session_id",
    "Montevideo",
    "disputer",
    "ExampleCo",
    "connection pool timeout",
)


def test_casing_only_fix_is_applied():
    r = correct.correct("the exampleco job", VOCAB, aliases={})
    assert "ExampleCo" in r.text
    assert any(c.before == "exampleco" for c in r.applied)


def test_non_english_near_miss_is_auto_applied(needs_english_dictionary):
    r = correct.correct("redeploy through Dockploy now", VOCAB, aliases={})
    assert "Dokploy" in r.text
    assert any(c.after == "Dokploy" and c.kind == "applied" for c in r.applied)


def test_real_english_word_is_only_suggested_never_applied(needs_english_dictionary):
    r = correct.correct("check it in Supervisor before deploy", VOCAB, aliases={})
    # must NOT be rewritten unattended - "supervisor" is a legitimate English word
    assert "Supervisor" in r.text
    assert "Supavisor" not in r.text
    assert any(c.after == "Supavisor" and c.kind == "suggested" for c in r.suggested)


def test_alias_is_always_applied_even_when_phonetically_distant():
    r = correct.correct("Bosham called", VOCAB, aliases={"bosham": "Beauchamp"})
    assert r.text == "Beauchamp called"
    assert any(c.kind == "alias" for c in r.applied)


def test_alias_matching_is_case_insensitive():
    r = correct.correct("BOSHAM and bosham", VOCAB, aliases={"bosham": "Beauchamp"})
    assert r.text == "Beauchamp and Beauchamp"


def test_mere_extension_is_not_suggested():
    """'dispute' -> 'disputer' scores 0.93 but is a correctly-heard English word."""
    r = correct.correct("the dispute was resolved", VOCAB, aliases={})
    assert "disputer" not in r.text
    assert not any(c.after == "disputer" for c in r.suggested)


def test_short_tokens_are_left_alone():
    r = correct.correct("the job is on", VOCAB, aliases={})
    assert r.text == "the job is on"


def test_correct_word_is_untouched():
    text = "Dokploy deployed ExampleCo to Montevideo"
    r = correct.correct(text, VOCAB, aliases={})
    assert r.text == text
    assert not r.applied


def test_empty_input_is_safe():
    assert correct.correct("", VOCAB, aliases={}).text == ""
    assert correct.correct("   ", VOCAB, aliases={}).applied == []


def test_no_vocabulary_changes_nothing():
    r = correct.correct("anything at all here", (), aliases={})
    assert r.text == "anything at all here"


def test_is_mere_extension():
    assert correct._is_mere_extension("dispute", "disputer") is True
    assert correct._is_mere_extension("session", "session_id") is True
    assert correct._is_mere_extension("Vexler", "Wexler") is False


def test_alias_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(correct, "data_dir", lambda: tmp_path)
    correct.save_alias("Bosham", "Beauchamp")
    assert correct.load_aliases(include_defaults=False) == {"bosham": "Beauchamp"}
    assert correct.forget_alias("BOSHAM") is True
    assert correct.load_aliases(include_defaults=False) == {}
    assert correct.forget_alias("nothing") is False


def test_save_alias_rejects_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(correct, "data_dir", lambda: tmp_path)
    for wrong, right in (("", "x"), ("x", ""), ("  ", "y")):
        try:
            correct.save_alias(wrong, right)
        except ValueError:
            continue
        raise AssertionError("expected ValueError")


def test_pending_review_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(correct, "data_dir", lambda: tmp_path)
    result = correct.CorrectionResult(
        "final text",
        applied=[correct.Correction("a", "b", 1.0, "applied")],
        suggested=[correct.Correction("Supervisor", "Supavisor", 0.84, "suggested")],
    )
    correct.write_pending(result, "final text")
    got = correct.read_pending()
    assert got["text"] == "final text"
    assert got["suggested"][0]["after"] == "Supavisor"
    correct.clear_pending()
    assert correct.read_pending() == {}


def test_write_pending_clears_when_nothing_suggested(tmp_path, monkeypatch):
    monkeypatch.setattr(correct, "data_dir", lambda: tmp_path)
    correct.write_pending(correct.CorrectionResult("x", [], []), "x")
    assert correct.read_pending() == {}


def test_unicode_tokeniser_sees_cyrillic():
    toks = correct.TOKEN_RE.findall("надо поехать в München и решить")
    assert "надо" in toks and "München" in toks


def test_inflected_forms_are_not_corrected(needs_dictionaries):
    vocab = ("адвокат", "Gewerbeanmeldung")
    r = correct.correct(
        "с адвокатам und die Gewerbeanmeldungen", vocab, aliases={}, languages=("en", "de", "ru")
    )
    assert not r.applied
    assert not r.suggested


def test_is_inflection():
    assert correct._is_inflection("адвокатам", "адвокат") is True
    assert correct._is_inflection("Gewerbeanmeldungen", "Gewerbeanmeldung") is True
    assert correct._is_inflection("Dockploy", "Dokploy") is False
    # a long tail is a different word, not an ending
    assert correct._is_inflection("Supervisorenverband", "Supervisor") is False


def test_resolve_dictionaries_prefers_the_canonical_variant():
    have = correct.available_dictionaries()
    if "en" in have:
        assert have["en"] == "en_US"  # not en_AG, which sorts first alphabetically
    if "de" in have:
        assert have["de"] == "de_DE"


def test_resolve_dictionaries_reports_languages_with_no_dictionary():
    _, missing = correct.resolve_dictionaries(("en", "zz"))
    assert "zz" in missing


def test_unverifiable_language_downgrades_to_suggestion(monkeypatch):
    """With a language we cannot spell-check, nothing may be rewritten unattended."""
    monkeypatch.setattr(correct, "resolve_dictionaries", lambda langs: ([], ("de",)))
    r = correct.correct(
        "Wir müssen die Gewerbeabmeldung einreichen",
        ("Gewerbeanmeldung",),
        aliases={},
        languages=("en", "de"),
    )
    assert "Gewerbeabmeldung" in r.text
    assert not r.applied


def test_hunspell_recognised_compound_is_never_auto_rewritten(needs_dictionaries):
    """Gewerbeabmeldung is a valid German compound formed by affix rules.

    It appears in no .dic entry, so only hunspell itself can tell us it is a real word.
    Getting this wrong turned "deregister a business" into "register a business".
    """
    if "de" not in correct.available_dictionaries():
        return  # no German dictionary here; the monkeypatched test above covers the logic
    r = correct.correct(
        "Wir müssen die Gewerbeabmeldung einreichen",
        ("Gewerbeanmeldung",),
        aliases={},
        languages=("en", "de"),
    )
    assert "Gewerbeabmeldung" in r.text
    assert not r.applied
    assert any(c.after == "Gewerbeanmeldung" for c in r.suggested)


def test_genuine_error_still_auto_corrects_with_dictionaries_present(needs_dictionaries):
    r = correct.correct(
        "redeploy through Dockploy", ("Dokploy",), aliases={}, languages=("en", "de", "ru")
    )
    assert "Dokploy" in r.text


def test_vocabulary_term_containing_a_backreference_is_literal():
    """re.sub parses its replacement as a template unless you pass a callable.

    A vocabulary term or alias containing \\1 or \\g<0> would otherwise be read as a
    backreference and silently produce the wrong text, or raise.
    """
    r = correct.correct("call Bosham now", (), aliases={"bosham": r"Beau\g<0>champ"})
    assert r.text == r"call Beau\g<0>champ now"


def test_alias_replacement_with_backslashes_is_literal():
    r = correct.correct("path here", (), aliases={"path": r"C:\1\2\new"})
    assert r.text == r"C:\1\2\new here"


def test_casing_fix_with_an_odd_canonical_form():
    vocab = (r"Foo\1Bar",)
    r = correct.correct(r"foo\1bar x", vocab, aliases={}, languages=("en",))
    assert "\\1" in r.text or r.text.startswith("foo")  # never raises, never mangles


COMPOUND_VOCAB = ("FastAPI", "PostgreSQL", "WebSocket", "Redis", "Kubernetes", "pnpm", "Grafana")


def test_rejoins_a_compound_the_model_split_apart():
    """The commonest technical mistranscription: one word heard as two."""
    r = correct.correct(
        "deploy the fast API service", COMPOUND_VOCAB, aliases={}, languages=("en",)
    )
    assert "FastAPI" in r.text
    assert "fast API" not in r.text


def test_rejoins_across_a_near_miss():
    r = correct.correct(
        "run it against postgres SQL now", COMPOUND_VOCAB, aliases={}, languages=("en",)
    )
    assert "PostgreSQL" in r.text


def test_rejoin_finds_spans_that_do_not_align_to_word_pairs():
    """A non-overlapping regex silently misses this; the window must overlap."""
    r = correct.correct(
        "check the web socket in Grafana", COMPOUND_VOCAB, aliases={}, languages=("en",)
    )
    assert "WebSocket" in r.text


def test_rejoin_does_not_corrupt_surrounding_text():
    """Replacing while iterating stale offsets produced 'pPostgreSQLand'."""
    r = correct.correct(
        "run pytest against postgres SQL and check the web socket in Grafana",
        COMPOUND_VOCAB,
        aliases={},
        languages=("en",),
    )
    assert "against PostgreSQL and check" in r.text
    assert "pPostgreSQL" not in r.text


def test_rejoin_leaves_ordinary_english_alone():
    r = correct.correct(
        "the fast car and the web page load slowly", COMPOUND_VOCAB, aliases={}, languages=("en",)
    )
    assert r.text == "the fast car and the web page load slowly"


def test_rejoin_does_not_suggest_a_term_plus_its_neighbour():
    """'to kubernetes' is Kubernetes plus a preposition, not a split compound."""
    r = correct.correct("deploy to Kubernetes now", COMPOUND_VOCAB, aliases={}, languages=("en",))
    assert not any(c.before.lower().startswith("to ") for c in r.suggested)


def test_shipped_defaults_load():
    d = correct.default_aliases()
    assert d, "the shipped alias file should not be empty"
    assert d["p and pm"] == "pnpm"
    assert d["cloud code"] == "Claude Code"


def test_known_dangerous_phrases_are_not_shipped():
    """An alias fires unconditionally, so a phrase that occurs in ordinary speech must not ship.

    Mechanically testing "is this English" produces false positives: "pie pi" and "engine x" are
    made of English words but never occur as phrases. What matters is whether the phrase turns up
    in normal speech, which is a judgement call, so the rejected candidates are pinned here.
    """
    shipped = correct.default_aliases()
    for phrase in (
        "my sequel",
        "colonel",
        "tackle us",
        "co pilot",
        "boiler plate",
        "back end",
        "front end",
        "the cloud",
        "sequel",
    ):
        assert phrase not in shipped, (
            f"{phrase!r} occurs in ordinary English and must not be a shipped alias"
        )


def test_user_aliases_override_the_shipped_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(correct, "data_dir", lambda: tmp_path)
    correct.save_alias("P and PM", "something else")
    assert correct.load_aliases()["p and pm"] == "something else"


def test_saving_does_not_copy_defaults_into_the_user_file(tmp_path, monkeypatch):
    monkeypatch.setattr(correct, "data_dir", lambda: tmp_path)
    correct.save_alias("Foo", "Bar")
    import json

    on_disk = json.loads(correct.alias_path().read_text())
    assert on_disk == {"foo": "Bar"}


def test_case_only_alias_does_not_report_a_no_op():
    """'PNPM' -> 'pnpm' matched already-correct text and reported pnpm -> pnpm."""
    r = correct.correct("run pnpm install", (), aliases={"pnpm": "pnpm"})
    assert r.text == "run pnpm install"
    assert not r.applied


def test_case_only_alias_still_fixes_the_wrong_case():
    r = correct.correct("run PNPM install", (), aliases={"pnpm": "pnpm"})
    assert r.text == "run pnpm install"


def test_multiword_vocabulary_term_is_matched_across_word_boundaries(needs_english_dictionary):
    """A non-overlapping n-gram scan tested "ask Eric" and "Eramenko about", never the name.

    Combined with a classifier that could never approve a phrase, this made every multi-word
    vocabulary correction silently dead.
    """
    r = correct.correct(
        "ask Eric Eramenko about it", ("Erik Eremenko",), aliases={}, languages=("en",)
    )
    assert "Erik Eremenko" in r.text


def test_multiword_phrase_is_approvable_when_a_word_is_unrecognised(needs_english_dictionary):
    r = correct.correct(
        "the Eric Eramenko report", ("Erik Eremenko",), aliases={}, languages=("en",)
    )
    assert r.applied, "a phrase containing an unknown word must be correctable"


def test_multiword_match_does_not_corrupt_surrounding_text(needs_english_dictionary):
    r = correct.correct(
        "please ask Eric Eramenko about it now", ("Erik Eremenko",), aliases={}, languages=("en",)
    )
    assert r.text == "please ask Erik Eremenko about it now"


def test_spoken_email_becomes_an_address():
    out, found = correct.spoken_addresses("erik at example dot com")
    assert out == "erik@example.com"
    assert found


def test_spoken_domain_becomes_a_domain():
    out, _ = correct.spoken_addresses("see docs dot example dot org")
    assert "docs.example.org" in out


def test_spoken_address_needs_a_real_tld():
    """Without a TLD list, 'meet me at noon dot the end' becomes an email address."""
    for phrase in ("meet me at noon dot the end", "look at that dot on the screen"):
        out, found = correct.spoken_addresses(phrase)
        assert out == phrase and not found


def test_vocabulary_casing_does_not_reach_inside_an_email_address():
    """Rewriting you@example.com to you@Example.com breaks the address."""
    r = correct.correct("mail you@example.com now", ("Example",), aliases={}, languages=("en",))
    assert "you@example.com" in r.text


def test_vocabulary_casing_does_not_reach_inside_a_domain():
    r = correct.correct(
        "see docs.example.com for more", ("Example",), aliases={}, languages=("en",)
    )
    assert "docs.example.com" in r.text


def test_a_sentence_ending_in_a_vocabulary_term_is_still_corrected():
    r = correct.correct("we use exampleco.", ("ExampleCo",), aliases={}, languages=("en",))
    assert "ExampleCo." in r.text


def test_prefixed_technical_term_is_not_suggested_for_a_plain_word(needs_english_dictionary):
    """'group' scores 0.91 against 'cgroup'; suggesting that is noise, not a correction."""
    r = correct.correct("the group met at noon", ("cgroup",), aliases={}, languages=("en",))
    assert not r.suggested
    assert not r.applied


def test_is_prefixed():
    assert correct._is_prefixed("group", "cgroup") is True
    assert correct._is_prefixed("port", "export") is True
    assert correct._is_prefixed("Monte", "Montevideo") is False  # too long a prefix to be one


def test_split_proper_noun_is_rejoined():
    r = correct.correct(
        "Monte Video is the capital", ("Montevideo",), aliases={}, languages=("en",)
    )
    assert "Montevideo" in r.text


def test_a_sentence_that_merely_sounds_similar_is_left_alone():
    r = correct.correct("Monte opened the door", ("Montevideo",), aliases={}, languages=("en",))
    assert r.text == "Monte opened the door"


def test_a_phrase_match_never_spans_an_email_address():
    """'mail you@example.com now' became 'mail you@ExampleCo now'.

    The multi-word matcher walks word positions, so it happily spanned the dot and treated
    "example.com" as two adjacent words rather than one literal string.
    """
    r = correct.correct("mail you@example.com now", ("ExampleCo",), aliases={}, languages=("en",))
    assert r.text == "mail you@example.com now"


def test_a_phrase_match_never_spans_a_domain():
    r = correct.correct("see docs.example.com today", ("ExampleCo",), aliases={}, languages=("en",))
    assert "docs.example.com" in r.text


def test_a_phrase_match_never_spans_a_path():
    r = correct.correct(
        "open src/example/main.py now", ("ExampleCo",), aliases={}, languages=("en",)
    )
    assert "src/example/main.py" in r.text


def test_half_spoken_email_needs_a_cue_word():
    """The model often writes the domain but leaves "at" as a word."""
    out, _ = correct.spoken_addresses("email Erik at example.com")
    assert "erik@example.com" in out


def test_a_preposition_before_a_url_is_not_an_email():
    """'look at github.com' must not become 'look@github.com'."""
    for phrase in (
        "look at github.com for the source",
        "we host it at example.com",
        "point your browser at docs.example.com",
    ):
        out, found = correct.spoken_addresses(phrase)
        assert out == phrase and not found


def test_a_list_of_recipients_converts_all_of_them():
    out, _ = correct.spoken_addresses("send it to Erik at example.com and Wexler at example.com")
    assert "erik@example.com" in out
    assert "wexler@example.com" in out
