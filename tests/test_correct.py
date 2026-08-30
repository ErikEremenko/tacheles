from dictospeak import correct

VOCAB = (
    "Dokploy",
    "Supavisor",
    "ExampleCo",
    "Steuerberater",
    "Wexler",
    "Beauchamp",
    "session_id",
    "Montevideo",
    "CLOB",
    "disputer",
    "PolySimulator",
    "order book snapshot",
)


def test_casing_only_fix_is_applied():
    r = correct.correct("the polysetter job", VOCAB, aliases={})
    assert "ExampleCo" in r.text
    assert any(c.before == "polysetter" for c in r.applied)


def test_non_english_near_miss_is_auto_applied():
    r = correct.correct("redeploy through Dockploy now", VOCAB, aliases={})
    assert "Dokploy" in r.text
    assert any(c.after == "Dokploy" and c.kind == "applied" for c in r.applied)


def test_real_english_word_is_only_suggested_never_applied():
    r = correct.correct("check it in Supervisor before deploy", VOCAB, aliases={})
    # must NOT be rewritten unattended - "supervisor" is a legitimate English word
    assert "Supervisor" in r.text
    assert "Supavisor" not in r.text
    assert any(c.after == "Supavisor" and c.kind == "suggested" for c in r.suggested)


def test_alias_is_always_applied_even_when_phonetically_distant():
    r = correct.correct("Bosham called", VOCAB, aliases={"tibo": "Beauchamp"})
    assert r.text == "Beauchamp called"
    assert any(c.kind == "alias" for c in r.applied)


def test_alias_matching_is_case_insensitive():
    r = correct.correct("TIBO and tibo", VOCAB, aliases={"tibo": "Beauchamp"})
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
    assert correct._is_mere_extension("condition", "session_id") is True
    assert correct._is_mere_extension("Vexler", "Wexler") is False


def test_alias_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(correct, "data_dir", lambda: tmp_path)
    correct.save_alias("Bosham", "Beauchamp")
    assert correct.load_aliases() == {"tibo": "Beauchamp"}
    assert correct.forget_alias("TIBO") is True
    assert correct.load_aliases() == {}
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


def test_unverifiable_language_downgrades_auto_apply_to_suggestion():
    """Judging German against an English wordlist inverted a legal term. Never again."""
    vocab = ("Gewerbeanmeldung",)
    spoken = "Wir müssen die Gewerbeabmeldung einreichen"
    # German declared but no de dictionary installed -> must NOT rewrite
    r = correct.correct(spoken, vocab, aliases={}, languages=("en", "de"))
    assert "Gewerbeabmeldung" in r.text
    assert not r.applied
    assert any(c.after == "Gewerbeanmeldung" for c in r.suggested)


def test_inflected_forms_are_not_corrected():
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


def test_language_support_reports_missing_dictionaries():
    _, missing = correct.language_support(("en", "de", "ru"))
    assert "de" in missing and "ru" in missing  # not installed on a stock Fedora
    _, none_missing = correct.language_support(("en",))
    assert none_missing == ()
