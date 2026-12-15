"""The release step that folds changes/*.md into CHANGELOG.md.

Worth testing because it runs once per release, by hand, against the one file nobody wants to
lose — and because the convention it implements exists to stop a class of merge conflict, so a
broken assembler would quietly bring those conflicts back.
"""

from __future__ import annotations

import sys
import os
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import assemble_changelog as assembler  # noqa: E402


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "changes").mkdir()
    (tmp_path / "CHANGELOG.md").write_text(
        "# Changelog\n\n## 0.3.3 (2026-12-15)\n\n- something earlier\n", encoding="utf-8"
    )
    monkeypatch.setattr(assembler, "ROOT", tmp_path)
    monkeypatch.setattr(assembler, "CHANGELOG", tmp_path / "CHANGELOG.md")
    monkeypatch.setattr(assembler, "FRAGMENTS", tmp_path / "changes")
    return tmp_path


def write(repo: Path, name: str, body: str) -> Path:
    path = repo / "changes" / name
    path.write_text(body, encoding="utf-8")
    return path


def test_fragments_are_folded_in_pull_request_order(repo):
    write(repo, "9-early.md", "- the ninth\n")
    write(repo, "11-later.md", "- the eleventh\n")
    write(repo, "10-middle.md", "- the tenth\n")
    assembler.assemble("0.3.4", today="2026-12-16")
    text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    # Numeric order, not lexicographic: 9 before 10, which a plain sort would get wrong.
    assert text.index("the ninth") < text.index("the tenth") < text.index("the eleventh")


def test_the_new_version_goes_above_the_old_ones(repo):
    write(repo, "12-thing.md", "- a new thing\n")
    assembler.assemble("0.3.4", today="2026-12-16")
    text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert text.startswith("# Changelog\n\n## 0.3.4 (2026-12-16)\n")
    assert text.index("## 0.3.4") < text.index("## 0.3.3")
    assert "something earlier" in text, "the history is kept"


def test_fragments_are_removed_so_they_cannot_ship_twice(repo):
    path = write(repo, "12-thing.md", "- a new thing\n")
    assembler.assemble("0.3.4", today="2026-12-16")
    assert not path.exists()


def test_the_readme_is_not_a_fragment(repo):
    write(repo, "README.md", "- how this works, not a change\n")
    write(repo, "12-thing.md", "- a new thing\n")
    assembler.assemble("0.3.4", today="2026-12-16")
    text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "not a change" not in text
    assert (repo / "changes" / "README.md").exists()


def test_releasing_with_nothing_to_release_is_refused(repo):
    with pytest.raises(SystemExit, match="no fragments"):
        assembler.assemble("0.3.4")


def test_a_changelog_without_its_heading_is_refused(repo):
    write(repo, "12-thing.md", "- a new thing\n")
    (repo / "CHANGELOG.md").write_text("not a changelog\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="does not start with"):
        assembler.assemble("0.3.4")


def test_a_fragment_without_a_number_still_ships_last(repo):
    write(repo, "12-numbered.md", "- numbered\n")
    write(repo, "hotfix.md", "- unnumbered\n")
    assembler.assemble("0.3.4", today="2026-12-16")
    text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert text.index("numbered") < text.index("unnumbered")


def test_the_repo_has_a_fragment_for_this_change():
    """The convention only works if it is used: a pull request must carry a fragment.

    Only checked on pull requests. A release commit folds every fragment into CHANGELOG.md on
    purpose, so main and release tags legitimately have none.
    """
    if os.environ.get("GITHUB_EVENT_NAME") != "pull_request":
        pytest.skip("fragments are required on pull requests only")
    here = Path(__file__).resolve().parent.parent / "changes"
    fragments = [p for p in here.glob("*.md") if p.name != "README.md"]
    assert fragments, "changes/ holds no fragment, so this PR has no changelog entry"
