from dictospeak import config, output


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
    monkeypatch.setattr(output, "detect_injector", lambda: (Inj(), []))
    r = output.deliver("hello", cfg)
    assert seen["chord"] == "ctrl+v"
    assert r.mode == "paste" and r.injected is True


def test_trailing_space_is_appended_once(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        output, "copy_to_clipboard", lambda t, primary=False: captured.setdefault("text", t) or True
    )
    monkeypatch.setattr(output, "detect_injector", lambda: (None, []))
    output.deliver("hello", config.load_config())
    assert captured["text"] == "hello "
