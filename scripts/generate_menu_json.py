#!/usr/bin/env python3
"""Write the GNOME extension's menu from the one table in tacheles/menu.py.

Generated rather than written twice. The extension declares its menu in JavaScript, so without
this there would be a second list to keep in step -- and a second list is exactly what let "Start
dictation" exist on macOS and not on Windows.

Run with --check to verify the committed file matches the table, which is what CI does.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "gnome-extension" / "tacheles@erikeremenko.github.io" / "menu.json"

HEADER = {
    "_generated": "by scripts/generate_menu_json.py from tacheles/menu.py — do not edit by hand",
}


def rendered() -> str:
    sys.path.insert(0, str(ROOT))
    from tacheles import menu

    return json.dumps({**HEADER, "items": menu.as_json()}, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    text = rendered()
    if "--check" in argv:
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current != text:
            print(f"{TARGET} is out of date; run scripts/generate_menu_json.py", file=sys.stderr)
            return 1
        print(f"{TARGET} matches tacheles/menu.py")
        return 0
    TARGET.write_text(text, encoding="utf-8")
    print(f"wrote {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
