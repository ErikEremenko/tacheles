"""The OpenAI API key in the login Keychain, through `keyring`.

Stored as a generic password named "tacheles" (account "openai"), which Keychain Access shows
under login > Passwords. Encrypted with the login keychain, readable by this user only, and never
written to a file.

The first read after a restart may put up the system's "tacheles wants to use your confidential
information" prompt. Answering "Always Allow" stops it coming back; answering "Allow" means it
returns at every login, which for a tool started by a LaunchAgent is a prompt nobody is there to
see, so `setup` says so plainly.
"""

from __future__ import annotations

from ..desktop.credentials import (
    RELAY_USERNAME,
    SERVICE,
    USERNAME,
    CredentialError,
    Store,
)

__all__ = [
    "LABEL",
    "RELAY_USERNAME",
    "SERVICE",
    "USERNAME",
    "CredentialError",
    "available",
    "delete_key",
    "get_key",
    "store_key",
]

LABEL = "the login Keychain"


def _backend():
    """keyring's macOS backend, used directly rather than through keyring's backend discovery:
    that reads package entry points, which a PyInstaller build does not always carry."""
    from keyring.backends.macOS import Keyring

    vault = Keyring()
    vault.priority  # noqa: B018 - raises RuntimeError where the Security framework is missing
    return vault


STORE = Store(LABEL, _backend)

# Thin functions rather than `available = STORE.available`. An alias binds the Store's bound
# method at import, so patching the module name and patching the Store give different results —
# which cost a red CI job when a test stubbed one and selftest called the other, and passed
# locally for an unrelated reason. One name, one thing.


def available() -> bool:
    return STORE.available()


def get_key(account: str = USERNAME) -> str | None:
    return STORE.get_key(account)


def store_key(key: str, account: str = USERNAME) -> None:
    STORE.store_key(key, account)


def delete_key(account: str = USERNAME) -> bool:
    return STORE.delete_key(account)
