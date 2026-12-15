"""The OpenAI API key in Windows Credential Manager, through `keyring`.

Stored as a generic credential named "tacheles" (user "openai"), visible in Control Panel >
Credential Manager > Windows Credentials, with "local machine" persistence: keyring's default,
"enterprise", would copy the key to every machine a roaming domain profile reaches.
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

LABEL = "Windows Credential Manager"


def _backend():
    """keyring's Windows backend, used directly rather than through keyring's backend discovery:
    that reads package entry points, which a PyInstaller build does not always carry."""
    from keyring.backends.Windows import WinVaultKeyring

    vault = WinVaultKeyring()
    vault.priority  # noqa: B018 - raises RuntimeError when win32ctypes is missing
    vault.persist = "local machine"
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
