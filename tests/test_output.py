from tacheles import config, correct, output


def test_parse_chord_maps_to_evdev_codes():
    assert output._parse_chord("ctrl+v") == [29, 47]
    assert output._parse_chord("ctrl+shift+v") == [29, 42, 47]
    assert output._parse_chord("nonsense+v") is None


def test_layout_safety_flags_multiple_layouts(monkeypatch):
    monkeypatch.setattr(output, "active_layouts", lambda: ["de+nodeadkeys", "us", "ru"])
    safe, why = output.typing_is_layout_safe()
    assert safe is False and "de+nodeadkeys" in why


def test_layout_safety_allows_us_only(monkeypatch):
    monkeypatch.setattr(output, "active_layouts", lambda: ["us"])
    assert output.typing_is_layout_safe()[0] is True


def test_deliver_reports_failure_when_no_clipboard_tool(monkeypatch):
    monkeypatch.setattr(output, "clipboard_tool", lambda: None)
    monkeypatch.setattr(output, "copy_to_clipboard", lambda *a, **k: False)
    r = output.deliver("hello", config.load_config())
    assert r.injected is False and "clipboard" in r.detail.lower()


def test_deliver_falls_back_to_clipboard_with_no_injector(monkeypatch):
    monkeypatch.setattr(output, "copy_to_clipboard", lambda *a, **k: True)
    monkeypatch.setattr(output, "clipboard_contains", lambda *a, **k: True)
    monkeypatch.setattr(output, "detect_injector", lambda: (None, [("ydotool", "unavailable: x")]))
    r = output.deliver("hello", config.load_config())
    assert r.mode == "clipboard" and r.injected is False


def test_type_mode_refuses_on_unsafe_layout(monkeypatch):
    cfg = config.load_config()
    cfg.general["output_mode"] = "type"

    class Inj:
        name = "ydotool"

        def type_text(self, *a, **k):
            raise AssertionError("must not type on an unsafe layout")

    monkeypatch.setattr(output, "copy_to_clipboard", lambda *a, **k: True)
    monkeypatch.setattr(output, "clipboard_contains", lambda *a, **k: True)
    monkeypatch.setattr(output, "detect_injector", lambda: (Inj(), []))
    monkeypatch.setattr(output, "typing_is_layout_safe", lambda: (False, "de configured"))
    r = output.deliver("hello", cfg)
    assert r.mode == "clipboard" and "refused" in r.detail


def test_paste_mode_uses_the_configured_chord(monkeypatch):
    cfg = config.load_config()
    cfg.general["output_mode"] = "paste"
    seen = {}

    class Inj:
        name = "ydotool"

        def key_chord(self, chord):
            seen["chord"] = chord
            return True

    monkeypatch.setattr(output, "copy_to_clipboard", lambda *a, **k: True)
    monkeypatch.setattr(output, "clipboard_contains", lambda *a, **k: True)
    monkeypatch.setattr(output, "detect_injector", lambda: (Inj(), []))
    r = output.deliver("hello", cfg)
    assert seen["chord"] == "ctrl+v"
    assert r.mode == "paste" and r.injected is True


def test_trailing_space_is_appended_once(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        output, "copy_to_clipboard", lambda t, primary=False: captured.setdefault("text", t) or True
    )
    monkeypatch.setattr(output, "clipboard_contains", lambda *a, **k: True)
    monkeypatch.setattr(output, "detect_injector", lambda: (None, []))
    output.deliver("hello", config.load_config())
    assert captured["text"] == "hello "


def test_copy_to_clipboard_waits_for_the_selection_to_be_claimed(monkeypatch):
    """Regression: not waiting made a fast Ctrl+V paste the PREVIOUS transcript.

    wl-copy forks an internal server, but its parent exits only once the selection has been
    claimed, so the parent must be waited on. Returning early let `deliver()` report success
    and fire the "copied" notification while the clipboard still held the old text.
    """
    waited = {}

    class FakeProc:
        def __init__(self):
            import io

            self.stdin = io.BytesIO()

        def wait(self, timeout=None):
            waited["called"] = True
            return 0

    monkeypatch.setattr(output, "clipboard_tool", lambda: ["wl-copy"])
    monkeypatch.setattr(output.subprocess, "Popen", lambda *a, **k: FakeProc())
    assert output.copy_to_clipboard("hello") is True
    assert waited.get("called") is True, "must wait for wl-copy before reporting success"


def test_copy_to_clipboard_does_not_wait_on_xclip(monkeypatch):
    """xclip keeps its parent alive to serve the selection; waiting there would hang."""
    waited = {}

    class FakeProc:
        def __init__(self):
            import io

            self.stdin = io.BytesIO()

        def wait(self, timeout=None):
            waited["called"] = True
            return 0

    monkeypatch.setattr(output, "clipboard_tool", lambda: ["xclip", "-selection", "clipboard"])
    monkeypatch.setattr(output.subprocess, "Popen", lambda *a, **k: FakeProc())
    assert output.copy_to_clipboard("hello") is True
    assert "called" not in waited


def test_deliver_reports_failure_when_the_clipboard_did_not_take_it(monkeypatch):
    monkeypatch.setattr(output, "copy_to_clipboard", lambda *a, **k: True)
    monkeypatch.setattr(output, "clipboard_contains", lambda *a, **k: True)
    monkeypatch.setattr(output, "clipboard_contains", lambda *a, **k: False)
    monkeypatch.setattr(output, "detect_injector", lambda: (None, []))
    r = output.deliver("hello", config.load_config())
    assert r.injected is False
    assert "tacheles last -c" in r.detail


def test_highlight_is_a_noop_without_colour():
    from tacheles import cli

    c = correct.Correction("fast API", "FastAPI", 1.0, "applied")
    assert cli._highlight("the FastAPI service", [c], [], colour=False) == "the FastAPI service"


def test_highlight_wraps_applied_corrections():
    from tacheles import cli

    c = correct.Correction("fast API", "FastAPI", 1.0, "applied")
    out = cli._highlight("the FastAPI service", [c], [], colour=True)
    assert "\033[1;32mFastAPI\033[0m" in out


def test_no_color_env_disables_colour(monkeypatch):
    from tacheles import cli

    monkeypatch.setenv("NO_COLOR", "1")
    assert cli._use_colour() is False
