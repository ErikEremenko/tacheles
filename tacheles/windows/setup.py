"""`tacheles setup` on Windows: the shared flow, with Credential Manager behind it."""

from __future__ import annotations

import getpass

from ..config import Config
from ..desktop import setup as shared
from ..desktop.setup import BAD, OK, WARN, verify_key
from . import agent, credentials, hotkeys

__all__ = ["BAD", "OK", "WARN", "run", "verify_key"]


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
        env_hint="Credential Manager",
    )
