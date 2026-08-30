import pytest


@pytest.fixture(autouse=True)
def isolated_xdg(tmp_path, monkeypatch):
    """Point every XDG directory at a tmpdir so tests never touch the real config."""
    for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
        d = tmp_path / var.lower()
        d.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(var, str(d))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    yield tmp_path


def _has_english_dictionary() -> bool:
    """Whether this machine can tell a real English word from a mistranscription."""
    import shutil

    from tacheles import correct

    return bool(shutil.which("hunspell") and "en" in correct.available_dictionaries()) or bool(
        correct.english_words()
    )


@pytest.fixture
def needs_english_dictionary():
    """Skip tests whose outcome depends on a spell checker being installed.

    Without one, every word looks unrecognised, so a correction that should only be suggested
    is applied instead. That is correct behaviour for an unverifiable environment, but it means
    these assertions describe the host as much as the code.
    """
    if not _has_english_dictionary():
        pytest.skip("no English dictionary on this machine")


@pytest.fixture
def needs_dictionaries():
    """Skip when German or Russian dictionaries are missing.

    The corrector will not auto-apply anything if a declared language cannot be verified, which
    is deliberate, so a multilingual assertion on a machine with English only is testing the
    machine rather than the code.
    """
    from tacheles import correct

    have = correct.available_dictionaries()
    missing = [lang for lang in ("en", "de", "ru") if lang not in have]
    if missing:
        pytest.skip(f"no dictionary for: {', '.join(missing)}")
