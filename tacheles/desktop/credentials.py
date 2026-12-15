"""The OpenAI API key in the operating system's own keychain, through `keyring`.

The counterpart of the GNOME keyring on Linux: encrypted at rest with the user's login, readable
by this user's processes only, and never written to a file. `OPENAI_API_KEY` in the environment
still wins over it, as on Linux — transcribe.find_api_key decides that order, not this module.

The backend class is imported directly rather than through keyring's own discovery, which reads
package entry points that a PyInstaller build does not always carry: a frozen tacheles would
otherwise report no keychain at all on a machine that has one.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable

SERVICE = "tacheles"
USERNAME = "openai"
#: A relay's access token, kept apart from the OpenAI key because it is a different credential
#: with a different lifetime: revoking one must not disturb the other.
RELAY_USERNAME = "relay"


class CredentialError(RuntimeError):
    """The keychain could not be read or written."""


class Store:
    """One keychain, named for the user's benefit in errors.

    `backend()` returns a keyring backend instance and may raise anything; what it raises is
    reported as a CredentialError naming `label`, because "Windows Credential Manager is not
    available: ..." tells someone what to go and look at and "RuntimeError" does not.
    """

    def __init__(self, label: str, backend: Callable[[], object]) -> None:
        self.label = label
        self._backend = backend

    def vault(self):
        try:
            return self._backend()
        except Exception as exc:  # noqa: BLE001 - keyring raises whatever its backend raises
            raise CredentialError(f"{self.label} is not available: {exc}") from exc

    def available(self) -> bool:
        try:
            self.vault()
        except CredentialError:
            return False
        return True

    def get_key(self, account: str = USERNAME) -> str | None:
        try:
            return self.vault().get_password(SERVICE, account) or None
        except Exception:  # noqa: BLE001 - an unreadable keychain is "no key here", as on Linux
            return None

    def store_key(self, key: str, account: str = USERNAME) -> None:
        vault = self.vault()
        # keyring parks an existing entry under a second name ("openai@tacheles") before writing
        # a new one, which would leave the old key behind. Deleting first leaves exactly one.
        with contextlib.suppress(Exception):  # nothing stored yet
            vault.delete_password(SERVICE, account)
        try:
            vault.set_password(SERVICE, account, key)
        except Exception as exc:  # noqa: BLE001
            raise CredentialError(f"could not write to {self.label}: {exc}") from exc

    def delete_key(self, account: str = USERNAME) -> bool:
        try:
            self.vault().delete_password(SERVICE, account)
        except Exception:  # noqa: BLE001
            return False
        return True
