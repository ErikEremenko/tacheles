"""A config file naming a setting that no longer exists must still load.

Settings get removed. Somebody's `config.toml` keeps the old key, because nobody edits a config file
to delete a line they were told to add, and a tool that refuses to start over an unknown key turns a
tidy-up into an outage.

`model_review` was removed on 16.12.2026: a flag and a function that nothing ever called. These
tests exist so the removal is safe for anyone who had set it, and as the pattern for the next one.
"""

from __future__ import annotations

import pytest

from tacheles.config import ConfigError, load_config

#: Removed, with the release that removed each. A config naming any of these still has to load.
REMOVED_SETTINGS = [
    ("corrections", "model_review", "0.3.13"),
    ("corrections", "review_model", "0.3.13"),
]


@pytest.mark.parametrize(("section", "key", "removed_in"), REMOVED_SETTINGS, ids=lambda v: str(v))
def test_a_config_naming_a_removed_setting_still_loads(tmp_path, section, key, removed_in):
    path = tmp_path / "config.toml"
    path.write_text(f"[{section}]\n{key} = true\n", encoding="utf-8")
    cfg = load_config(path)  # must not raise
    assert cfg.data[section][key] is True, "the value is kept in the data, simply unused"


def test_the_removed_setting_changes_nothing(tmp_path):
    """Kept in `cfg.data` and read by nothing: the point is that setting it has no effect, not that
    it disappears from the file."""
    plain = tmp_path / "plain.toml"
    plain.write_text("[corrections]\nsuggest = true\n", encoding="utf-8")
    with_old = tmp_path / "old.toml"
    with_old.write_text("[corrections]\nsuggest = true\nmodel_review = true\n", encoding="utf-8")

    a = load_config(plain).data["corrections"]
    b = load_config(with_old).data["corrections"]
    assert {k: v for k, v in b.items() if k != "model_review"} == a


def test_a_genuinely_broken_config_is_still_refused(tmp_path):
    """Tolerating an unknown key must not become tolerating anything. A file that does not parse is
    still an error, with the line and the fix."""
    path = tmp_path / "config.toml"
    path.write_text("[corrections]\nsuggest = \n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_nothing_in_the_tree_still_references_the_removed_names():
    """The other half of a removal: a setting gone from the defaults but still read somewhere is
    worse than one that was left alone, because it then reads as False for everybody."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    offenders = []
    for path in (
        list(root.glob("tacheles/**/*.py")) + list(root.glob("*.md")) + list(root.glob("docs/*.md"))
    ):
        text = path.read_text(encoding="utf-8")
        for name in ("model_review", "review_model", "REVIEW_SYSTEM", "REVIEW_SCHEMA"):
            if name in text:
                offenders.append(f"{path.relative_to(root)}: {name}")
    assert not offenders, "removed names are still referenced: " + ", ".join(offenders)
