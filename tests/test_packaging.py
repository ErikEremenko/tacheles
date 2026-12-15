"""The version resource and icon the frozen builds carry.

They exist because an unsigned binary that identifies itself as nothing at all scores worse with
reputation systems than one that says what it is. Generated rather than committed, from
`tacheles.__version__` and from the same drawing as the tray icon, so neither can drift — which
is the thing worth testing.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packaging"))

import version_info  # noqa: E402

from tacheles import __version__  # noqa: E402


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0.3.1", (0, 3, 1)),
        ("1.0.0", (1, 0, 0)),
        ("0.4", (0, 4, 0)),
        ("2", (2, 0, 0)),
        # A pre-release keeps its numeric head: Windows VERSIONINFO has nowhere to put "rc1".
        ("0.4.0rc1", (0, 4, 0)),
        ("0.4.0.dev3", (0, 4, 0)),
    ],
)
def test_a_version_becomes_the_four_numbers_a_versioninfo_resource_needs(text, expected):
    assert version_info.version_tuple(text) == expected


def test_the_resource_carries_the_real_version(tmp_path):
    path = version_info.write_version_file(tmp_path / "version.txt")
    text = path.read_text(encoding="utf-8")
    major, minor, patch = version_info.version_tuple(__version__)
    assert f"filevers=({major}, {minor}, {patch}, 0)" in text
    assert __version__ in text


def test_the_resource_names_the_project(tmp_path):
    """The fields a reputation system and a properties dialog actually read."""
    text = version_info.write_version_file(tmp_path / "version.txt").read_text(encoding="utf-8")
    for field in ("CompanyName", "FileDescription", "ProductName", "LegalCopyright"):
        assert field in text, field
    assert "tacheles" in text
    assert "Erik Eremenko" in text


def test_the_resource_is_valid_python(tmp_path):
    """PyInstaller reads it with eval, so a syntax error there fails the build, not the test."""
    text = version_info.write_version_file(tmp_path / "version.txt").read_text(encoding="utf-8")
    compile(text, "version.txt", "eval")


def test_the_icon_is_drawn_from_the_tray_icon(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image

    path = version_info.write_icon(tmp_path / "tacheles.ico")
    with Image.open(path) as img:
        assert img.format == "ICO"
        # Windows scales one large icon badly; the small sizes have to be in there.
        assert (16, 16) in img.info["sizes"]
        assert (256, 256) in img.info["sizes"]
