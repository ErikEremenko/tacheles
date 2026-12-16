"""Writing a setting must not destroy the file it is written into.

`tacheles config --set-ca-bundle C:\\Users\\erik\\certs\\corp-root.pem` is the documented remedy for
a corporate proxy that inspects HTTPS -- the single reason `[network] ca_bundle` exists -- on the
one platform where paths contain backslashes. All three of these were verified against the
previous code:

* The value went into a TOML basic string unescaped, where `\\U` begins a unicode escape, so the
  whole config file stopped parsing. Not only the new setting: the API key's location, the hotkeys
  and every profile stopped loading too, after a command that printed success.
* `C:\\temp\\ca.pem` was worse than a parse error, because `\\t` is a valid escape. It parsed, as a
  path with a tab in it, and the only symptom was a certificate that could not be found.
* When the key was already present the rendered value was handed to `re.sub` as a replacement
  template, so the same command died with `PatternError: bad escape \\U` from inside the regex
  engine, before writing anything at all.
"""

from __future__ import annotations

import stat
import sys
import tomllib

import pytest

from tacheles import config
from tacheles.config import ConfigError, load_config, render_toml_value, set_value, set_values

#: Every test here is pure string handling: a Windows-shaped path is just text containing
#: backslashes, and TOML renders it the same on every platform. Declared rather than renamed around
#: -- see tests/test_platform_assumptions.py.
pytestmark = pytest.mark.platform_agnostic

#: Paths of the kind an IT department hands out, plus the ones that broke in a quieter way.
WINDOWS_PATHS = [
    r"C:\Users\alex\certs\corp-root.pem",
    r"C:\temp\ca.pem",  # \t is a valid escape: this one parsed, wrongly
    r"C:\new\root.pem",  # \n likewise
    r"\\fileserver\share\ca.pem",  # a UNC path
    "C:\\it's\\ca.pem",  # an apostrophe, so a literal string will not do
    r"C:\Program Files\Corp\ca.pem",
]

OTHER_VALUES = [
    "/etc/ssl/certs/ca-bundle.crt",
    "http://proxy.corp:8080",
    'http://a"b/',  # a quote, which used to break straight out of the string
    "",
]


def _round_trip(tmp_path, value, *, existing: bool) -> str:
    path = tmp_path / "config.toml"
    path.write_text(
        '[network]\nca_bundle = "previous.pem"\n' if existing else '[network]\nproxy = ""\n',
        encoding="utf-8",
    )
    set_value("network", "ca_bundle", value, path=path)
    return tomllib.loads(path.read_text(encoding="utf-8"))["network"]["ca_bundle"]


@pytest.mark.parametrize("value", WINDOWS_PATHS + OTHER_VALUES)
@pytest.mark.parametrize("existing", [False, True], ids=["appended", "replaced"])
def test_a_value_survives_being_written_and_read_back(tmp_path, value, existing):
    """The whole point: what comes back out is what went in, by both code paths."""
    assert _round_trip(tmp_path, value, existing=existing) == value


@pytest.mark.parametrize("value", WINDOWS_PATHS)
def test_a_windows_path_does_not_break_the_rest_of_the_file(tmp_path, value):
    """The damage was never limited to the setting being written."""
    path = tmp_path / "config.toml"
    path.write_text(
        '[audio]\nrate = 16000\n\n[network]\nproxy = "http://proxy:8080"\n', encoding="utf-8"
    )
    set_value("network", "ca_bundle", value, path=path)
    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed["audio"]["rate"] == 16000
    assert parsed["network"]["proxy"] == "http://proxy:8080"
    assert parsed["network"]["ca_bundle"] == value


def test_a_windows_path_is_written_as_a_literal_string(tmp_path):
    """Not just parseable -- readable. A literal string is the idiomatic TOML form for a Windows
    path, and someone opening config.toml should see the path they typed."""
    path = tmp_path / "config.toml"
    path.write_text('[network]\nproxy = ""\n', encoding="utf-8")
    set_value("network", "ca_bundle", r"C:\Users\alex\ca.pem", path=path)
    line = next(ln for ln in path.read_text(encoding="utf-8").splitlines() if "ca_bundle" in ln)
    assert line.strip() == r"ca_bundle = 'C:\Users\alex\ca.pem'"


def test_config_updates_without_tomlkit_preserve_toml_values(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "tomlkit", None)
    path = tmp_path / "config.toml"
    original = (
        'name = "dictation"\n'
        'network.relay_mode = "byok"\n'
        'network.proxy = ""\n'
        '["custom.settings"]\n'
        'words = """first\nsecond"""\n'
        "started = 2026-01-02T03:04:05Z\n"
        'values = [true, 2, {"quoted.key" = "keep"}]\n'
        '[[rules]]\nmatch = "first"\n'
        '[[rules]]\nmatch = "second"\n'
    )
    path.write_text(original, encoding="utf-8")
    origin = "https://relay.example.com:8443"
    set_values(
        {
            ("network", "relay_mode"): "managed",
            ("network", "proxy"): None,
            ("managed_relay_tokens", origin): "fixture-access",
        },
        path,
    )

    expected = tomllib.loads(original)
    expected["network"] = {"relay_mode": "managed"}
    expected["managed_relay_tokens"] = {origin: "fixture-access"}
    assert tomllib.loads(path.read_text(encoding="utf-8")) == expected


@pytest.mark.skipif(sys.platform == "win32", reason="requires permission to create symlinks")
def test_config_updates_keep_the_config_symlink(tmp_path):
    shared = tmp_path / "dotfiles"
    shared.mkdir()
    shared.chmod(0o755)
    target = shared / "settings.toml"
    target.write_text('[transcription]\nbackend = "openai"\n', encoding="utf-8")
    target.chmod(0o644)
    settings = tmp_path / "settings"
    settings.mkdir()
    settings.chmod(0o755)
    path = settings / "config.toml"
    path.symlink_to("../dotfiles/settings.toml")

    assert set_value("transcription", "backend", "local", path) == path
    assert path.is_symlink()
    assert load_config(target).get("transcription", "backend") == "local"
    assert stat.S_IMODE(shared.stat().st_mode) == 0o755
    assert stat.S_IMODE(settings.stat().st_mode) == 0o700
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_failed_config_replacement_leaves_the_previous_settings(tmp_path, monkeypatch):
    directory = tmp_path / "settings"
    directory.mkdir()
    path = directory / "config.toml"
    original = '[transcription]\nbackend = "openai"\n'
    path.write_text(original, encoding="utf-8")

    def fail(source, destination):
        raise OSError("replacement failed")

    monkeypatch.setattr(config.os, "replace", fail)
    with pytest.raises(OSError, match="replacement failed"):
        set_values({("transcription", "backend"): "local", ("local", "managed"): True}, path)

    assert path.read_text(encoding="utf-8") == original
    assert list(directory.iterdir()) == [path]


# --------------------------------------------------------------------------- the renderer alone


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (True, "true"),
        (False, "false"),
        (16000, "16000"),
        (1.5, "1.5"),
        ("plain", '"plain"'),
        (r"C:\x\y", r"'C:\x\y'"),
        ('say "hi"', '"say \\"hi\\""'),
        ("line\nbreak", '"line\\nbreak"'),
    ],
)
def test_the_renderer_produces_what_toml_expects(value, expected):
    assert render_toml_value(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "C:\\has'quote\\and\\backslash",
        "tab\there",
        "null\x00byte",
        "del\x7fchar",
        'both"\\kinds',
    ],
)
def test_awkward_values_still_round_trip_through_toml(value):
    """A literal string cannot hold an apostrophe and neither kind may hold a control character,
    so these have to fall back to an escaped basic string and still come back intact."""
    rendered = render_toml_value(value)
    assert tomllib.loads(f"v = {rendered}")["v"] == value


# --------------------------------------------------------------------------- one per defect
#
# Named individually because each failed in its own way on main, and a parametrized sweep reports
# them as one number. Each of these three fails against the previous code.


def test_defect_one_a_certificate_path_no_longer_destroys_the_config(tmp_path):
    """`"C:\\Users\\..."` -- `\\U` begins a unicode escape, so the file stopped parsing entirely."""
    path = tmp_path / "config.toml"
    path.write_text('[network]\nproxy = ""\n', encoding="utf-8")
    set_value("network", "ca_bundle", r"C:\Users\alex\certs\corp-root.pem", path=path)
    tomllib.loads(path.read_text(encoding="utf-8"))  # raised TOMLDecodeError before


def test_defect_two_a_tab_in_a_path_is_not_silently_swallowed(tmp_path):
    """`C:\\temp` parsed, as a path with a tab in it. The config loaded and the certificate simply
    could not be found, which is the hardest kind of wrong to trace."""
    assert _round_trip(tmp_path, r"C:\temp\ca.pem", existing=False) == r"C:\temp\ca.pem"


def test_defect_three_replacing_an_existing_key_does_not_crash(tmp_path):
    """The rendered value was a replacement template, so re.sub read `\\U` as an escape and raised
    `PatternError: bad escape \\U` before anything was written."""
    path = tmp_path / "config.toml"
    path.write_text('[network]\nca_bundle = "previous.pem"\n', encoding="utf-8")
    set_value("network", "ca_bundle", r"C:\Users\alex\ca.pem", path=path)
    assert tomllib.loads(path.read_text(encoding="utf-8"))["network"]["ca_bundle"] == (
        r"C:\Users\alex\ca.pem"
    )


# --------------------------------------------------------------------------- the broken file


def test_an_unparseable_config_names_the_line_and_the_fix(tmp_path):
    """A config that does not parse takes down every command, `doctor` included, so this message is
    the only thing the user gets. It named the file and the line number already; it did not show
    the line or say what to do with it."""
    path = tmp_path / "config.toml"
    path.write_text('[network]\nca_bundle = "C:\\Users\\erik\\ca.pem"\n', encoding="utf-8")
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    message = str(caught.value)
    assert str(path) in message
    assert 'line 2: ca_bundle = "C:\\Users\\erik\\ca.pem"' in message
    assert "ca_bundle = 'C:\\Users\\erik\\ca.pem'" in message, "the fix is not shown"


def test_an_unparseable_config_for_another_reason_still_reports_cleanly(tmp_path):
    """No Windows path, so no advice about quoting -- but still the file, the line and the text."""
    path = tmp_path / "config.toml"
    path.write_text("[network]\nproxy = \n", encoding="utf-8")
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    message = str(caught.value)
    assert "line 2" in message
    assert "single quotes" not in message


def test_the_advice_is_not_offered_where_it_would_not_help(tmp_path):
    """A value already containing an apostrophe cannot become a literal string, so suggesting one
    would hand the user a second broken line."""
    path = tmp_path / "config.toml"
    path.write_text('[network]\nca_bundle = "C:\\it\'s\\ca.pem"\n', encoding="utf-8")
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert "single quotes" not in str(caught.value)
