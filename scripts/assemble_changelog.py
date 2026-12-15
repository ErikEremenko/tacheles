#!/usr/bin/env python3
"""Fold changes/*.md into CHANGELOG.md under a new version heading.

Run once, in the release commit:

    python scripts/assemble_changelog.py 0.3.4

Every pull request writes its entry to changes/<number>-<slug>.md instead of to the top of
CHANGELOG.md, so two pull requests can never conflict on it. See changes/README.md for why.
"""

from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "CHANGELOG.md"
FRAGMENTS = ROOT / "changes"


def fragments() -> list[Path]:
    """Fragment files, in pull-request order so the oldest work reads first."""

    def order(path: Path) -> tuple[int, str]:
        match = re.match(r"(\d+)", path.stem)
        return (int(match.group(1)) if match else 1 << 30, path.stem)

    return sorted((p for p in FRAGMENTS.glob("*.md") if p.name != "README.md"), key=order)


def assemble(version: str, today: str | None = None, delete: bool = True) -> str:
    found = fragments()
    if not found:
        raise SystemExit("no fragments in changes/ — nothing to release")
    date = today or dt.date.today().isoformat()
    body = "\n\n".join(p.read_text(encoding="utf-8").strip() for p in found)
    text = CHANGELOG.read_text(encoding="utf-8")
    marker = "# Changelog\n"
    if marker not in text:
        raise SystemExit("CHANGELOG.md does not start with '# Changelog'")
    head, _, rest = text.partition(marker)
    updated = f"{head}{marker}\n## {version} ({date})\n\n{body}\n{rest.lstrip(chr(10))}"
    CHANGELOG.write_text(updated, encoding="utf-8")
    if delete:
        for p in found:
            p.unlink()
    return ", ".join(p.name for p in found)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(f"folded into CHANGELOG.md under {sys.argv[1]}: {assemble(sys.argv[1])}")
