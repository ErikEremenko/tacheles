"""The OpenAI API key in Windows Credential Manager, through `keyring`.

The Windows counterpart of the GNOME keyring on Linux: encrypted at rest with the user's login,
readable by this user's processes only, and never in a file. `OPENAI_API_KEY` in the environment
still wins over it, as on Linux (transcribe.find_api_key decides the order).

It is stored as a generic credential named "tacheles" (user "openai"), visible in Control Panel >
Credential Manager > Windows Credentials, with "local machine" persistence: keyring's default,
"enterprise", would copy the key to every machine a roaming domain profile reaches.
"""

from __future__ import annotations

import contextlib

SERVICE = "tacheles"
USERNAME = "openai"
LABEL = "Windows Credential Manager"


class CredentialError(RuntimeError):
    """Credential Manager could not be read or written."""


def _vault():
    """keyring's Windows backend, used directly rather than through keyring's backend discovery:
    that reads package entry points, which a PyInstaller build does not always carry."""
    try:
        from keyring.backends.Windows import WinVaultKeyring

        vault = WinVaultKeyring()
        vault.priority  # noqa: B018 - raises RuntimeError when win32ctypes is missing
        vault.persist = "local machine"
    except Exception as exc:  # noqa: BLE001
        raise CredentialError(f"{LABEL} is not available: {exc}") from exc
    return vault


def available() -> bool:
    try:
        _vault()
    except CredentialError:
        return False
    return True


def get_key() -> str | None:
    try:
        return _vault().get_password(SERVICE, USERNAME) or None
    except Exception:  # noqa: BLE001 - an unreadable vault is "no key here", as on Linux
        return None


def store_key(key: str) -> None:
    vault = _vault()
    # keyring parks an existing entry under a second name ("openai@tacheles") before writing a
    # new one, which would leave the old key behind. Deleting first leaves exactly one.
    with contextlib.suppress(Exception):  # nothing stored yet
        vault.delete_password(SERVICE, USERNAME)
    try:
        vault.set_password(SERVICE, USERNAME, key)
    except Exception as exc:  # noqa: BLE001
        raise CredentialError(f"could not write to {LABEL}: {exc}") from exc


def delete_key() -> bool:
    try:
        _vault().delete_password(SERVICE, USERNAME)
    except Exception:  # noqa: BLE001
        return False
    return True
