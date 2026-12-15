"""`tacheles setup` on Windows: the shared flow, with Credential Manager behind it."""

from __future__ import annotations

import getpass

from ..config import Config
from ..desktop import setup as shared
from ..desktop.setup import BAD, OK, WARN, verify_key
from . import agent, credentials, hotkeys, shims

__all__ = ["BAD", "OK", "WARN", "run", "verify_key"]


def shims_and_autostart(cfg: Config) -> None:
    """Make `tacheles` a command, and start it at login.

    Both are what somebody means by "install", and neither is a surprise worth hiding: the one
    line below names the shortcut it created and the command that removes it, because autostart
    that cannot be found is autostart that cannot be turned off.
    """
    print()
    written, problems = shims.write_shims()
    if written:
        print(f"  {OK} `tacheles` works in any terminal ({shims.shim_dir()})")
    for line in problems:
        print(f"  {WARN} {line}")

    target, _, arguments = shims.launcher()[0].partition(" ")
    start_menu = shims.shortcut_paths()["start menu"]
    if shims.write_shortcut(start_menu, target.strip('"'), f"{arguments} run".strip()) is None:
        print(f"  {OK} added to the Start menu")

    if problem := shims.autostart_on():
        print(f"  {WARN} could not set it to start at login: {problem}")
        print("    turn it on later with: tacheles autostart on")
    else:
        print(
            f"  {OK} starts when you log in — {shims.shortcut_paths()['startup']} — "
            "turn that off with: tacheles autostart off"
        )


def run(
    cfg: Config,
    *,
    replace: bool = False,
    start: bool = True,
    key: str | None = None,
    ask=getpass.getpass,
    confirm=input,
    verify=verify_key,
) -> int:
    return shared.run(
        cfg,
        credentials,
        hotkeys,
        agent,
        replace=replace,
        start=start,
        key=key,
        ask=ask,
        confirm=confirm,
        verify=verify,
        extra_steps=shims_and_autostart,
        env_hint="Credential Manager",
    )
