"""`tacheles setup` on macOS: the shared flow, plus the two things only a Mac needs.

After the key is stored, it registers the LaunchAgent so tacheles comes back at login, and then
says which of the three TCC permissions macOS has not granted. That ordering matters: the
permission prompts only appear once something actually asks for the microphone or the event tap,
which is when the agent starts at the end of setup, so the explanation needs to come first.
"""

from __future__ import annotations

import getpass

from ..config import Config
from ..desktop import setup as shared
from ..desktop.setup import BAD, OK, WARN, verify_key
from . import agent, credentials, hotkeys, launchd, permissions

__all__ = ["BAD", "OK", "WARN", "login_item_and_permissions", "run", "verify_key"]


def login_item_and_permissions(cfg: Config) -> None:
    print()
    if launchd.installed():
        print(f"  {OK} already starts at login")
    else:
        worked, detail = launchd.install()
        print(f"  {OK if worked else WARN} {detail}")

    gaps = [p for p in permissions.missing() if p.status != permissions.UNKNOWN]
    print()
    if not gaps:
        print(f"  {OK} macOS has granted the microphone, input monitoring and accessibility")
        return
    print("  macOS will ask for permission the first time tacheles uses each of these.")
    print("  If you miss a prompt, or have said no before, switch tacheles on by hand:")
    for gap in gaps:
        print(f"    {WARN} {gap.name.replace('_', ' '):17s} System Settings > {gap.settings}")
        print(f"      needed for {permissions.NEEDED_FOR[gap.name]}")
    print("  Then run `tacheles doctor` to check.")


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
        extra_steps=login_item_and_permissions,
        env_hint="the Keychain",
    )
