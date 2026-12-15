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

available = STORE.available
get_key = STORE.get_key
store_key = STORE.store_key
delete_key = STORE.delete_key
