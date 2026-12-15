"""The one list of what every platform's menu offers.

"Start dictation" existed on macOS and not on Windows; "Network setup" existed on neither. That is
how a feature goes missing -- somebody adds it where they are working, and nothing notices the other
two platforms. The fix is not a second list to check the first against, because then there are two
lists to forget: it is one table that the test walks and the GNOME extension is generated from.

The desktop agents still write their own `_menu`, because each needs its own callables and its own
enabled-when predicates, and a table that could express those would be a worse program than the two
it replaced. What the table owns is *which items exist, with what label, on which platform* -- and
that is exactly what went wrong.
"""

from __future__ import annotations

from dataclasses import dataclass, field

LINUX, WINDOWS, MACOS = "linux", "windows", "macos"
EVERYWHERE = frozenset({LINUX, WINDOWS, MACOS})
DESKTOP = frozenset({WINDOWS, MACOS})


@dataclass(frozen=True)
class Item:
    """One menu entry.

    `command` is what the GNOME extension spawns, because there the menu talks to the CLI. The
    desktop agents call a method instead, named by `method`, which the parity test checks exists.
    """

    key: str
    label: str
    why: str
    platforms: frozenset = EVERYWHERE
    command: tuple = ()
    method: str = ""
    #: The other half of a toggle, where the label changes with the state.
    alternate: str = ""
    #: Shown greyed rather than hidden when it does not apply, so it still explains itself.
    enabled_when: str = ""
    note: dict = field(default_factory=dict)


ITEMS: tuple = (
    Item(
        key="dictate",
        label="Start dictation",
        alternate="Stop and transcribe",
        why="dictation has to be startable with no working hotkey at all",
        command=("toggle",),
        method="handle",
    ),
    Item(
        key="cancel",
        label="Cancel recording",
        why="a recording in progress must be abandonable from the icon",
        command=("cancel",),
        method="handle",
        enabled_when="recording",
    ),
    Item(
        key="copy_last",
        label="Copy last transcript",
        why="the clipboard may have moved on since the transcript landed",
        command=("last", "-c"),
        method="copy_last",
    ),
    Item(
        key="recent",
        label="Recent transcripts",
        why="the last ten, where clicking one copies it",
        method="_recent_items",
    ),
    Item(
        key="history",
        label="Open history…",
        why="the full searchable history, which outlives the clipboard",
        command=("history", "--window"),
        method="open_history",
    ),
    Item(
        key="retry_failed",
        label="Transcribe the failed recording",
        why="a recording kept after a failure must be recoverable without the terminal",
        command=("retry",),
        method="retry_failed",
        enabled_when="has_failed",
    ),
    Item(
        key="recordings",
        label="Open saved recordings",
        why="where the kept audio is",
        command=("recordings",),
        method="open_recordings",
    ),
    Item(
        key="profiles",
        label="Choose profile",
        why="dictating with the coding vocabulary without learning a second hotkey",
        platforms=frozenset({LINUX}),
        note={"desktop": "each profile has its own hotkey on Windows and macOS"},
    ),
    Item(
        key="mics",
        label="Test microphones…",
        why="finding out which microphone actually produces sound",
        platforms=frozenset({LINUX}),
        note={"desktop": "`tacheles mics` and `tacheles doctor` cover this"},
    ),
    Item(
        key="settings",
        label="Edit settings",
        why="the config file, in whatever edits plain text",
        command=("config", "edit"),
        method="edit_settings",
    ),
    Item(
        key="network",
        label="Network setup…",
        why="the one place that explains proxy, certificate and relay, and what is set now",
        command=("network", "--guide", "--show"),
        method="network_setup",
    ),
    Item(
        key="reload",
        label="Reload settings",
        why="picking up an edit without a manual restart",
        platforms=DESKTOP,
        note={
            "linux": "not needed: each hotkey press is a new process that reads the config, "
            "so an edit is already in effect"
        },
    ),
    Item(
        key="quit",
        label="Quit tacheles",
        why="leaving",
        platforms=DESKTOP,
        note={"linux": "disable the extension; there is no process to quit"},
    ),
)


def for_platform(platform: str) -> tuple:
    return tuple(item for item in ITEMS if platform in item.platforms)


def as_json() -> list:
    """The Linux menu, for the GNOME extension to build itself from.

    Generated rather than written twice. `scripts/generate_menu_json.py` writes it and a test
    fails when the committed file and this table disagree, so the extension cannot drift.
    """
    return [
        {
            "key": item.key,
            "label": item.label,
            "alternate": item.alternate,
            "command": list(item.command),
            "enabled_when": item.enabled_when,
        }
        for item in for_platform(LINUX)
        if item.command
    ]
