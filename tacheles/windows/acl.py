"""Who can reach a file on Windows, asked of Windows rather than inferred.

The POSIX mode bits Python reports here are fiction: `stat()` says 0666 for a file no other account
can touch. So a mode check proves nothing, and the alternative -- "it is inside the user's profile,
whose inherited ACL is correct" -- is an inference. For the control token, which is what stands
between another account on the machine and starting a recording, measuring beats reasoning.

Through `GetNamedSecurityInfoW`, not by parsing `icacls`. That command's output is localised: on a
German Windows the account names come back in German, and a grep for "Everyone" finds nothing while
everyone has access. SIDs are the same everywhere.

Only the DACL is read, and nothing is ever changed.
"""

from __future__ import annotations

import ctypes
import logging
from pathlib import Path

log = logging.getLogger("tacheles.windows.acl")

#: Local System, and the local Administrators group. Both can read anything on the machine whatever
#: a file says, so excluding them would fail every file in the profile and teach the user to ignore
#: the answer.
SYSTEM_SID = "S-1-5-18"
ADMINISTRATORS_SID = "S-1-5-32-544"
ALWAYS_ALLOWED = frozenset({SYSTEM_SID, ADMINISTRATORS_SID})

#: OWNER RIGHTS. Not an account and not a group: it defines what the file's owner may do by virtue
#: of being the owner, so it grants nobody who is not already the owner. Whether it is acceptable
#: therefore depends entirely on who the owner is, which is why it is handled apart from the rest.
OWNER_RIGHTS_SID = "S-1-3-4"

#: SE_FILE_OBJECT, DACL_SECURITY_INFORMATION.
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x00000004
_OWNER_SECURITY_INFORMATION = 0x00000001
#: ACCESS_ALLOWED_ACE_TYPE and the two callback variants that also grant.
_GRANTING_ACE_TYPES = (0x0, 0x9, 0x5)
#: TokenUser.
_TOKEN_USER = 1
_TOKEN_QUERY = 0x0008


def _advapi32():
    """advapi32 with every signature declared.

    Declared rather than left to ctypes' defaults, which assume a 32-bit `int` return. On 64-bit
    Windows that truncates a handle: GetCurrentProcess returns (HANDLE)-1, ctypes handed on
    0x00000000FFFFFFFF, and OpenProcessToken answered ERROR_INVALID_HANDLE. The code read correctly
    and was wrong, which is the whole argument for declaring these.
    """
    lib = ctypes.WinDLL("advapi32", use_last_error=True)
    lib.OpenProcessToken.argtypes = (
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_void_p),
    )
    lib.OpenProcessToken.restype = ctypes.c_int
    lib.GetTokenInformation.argtypes = (
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
    )
    lib.GetTokenInformation.restype = ctypes.c_int
    lib.ConvertSidToStringSidW.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p))
    lib.ConvertSidToStringSidW.restype = ctypes.c_int
    # All four of ppsidOwner, ppsidGroup, ppDacl and ppSacl are pointers to a pointer. Declaring
    # the first two as plain c_void_p worked only while None was passed for them; file_owner passes
    # a byref, and an argtype that happens to accept it today is the same class of mistake as the
    # undeclared restype that truncated a handle earlier. ctypes accepts None for a POINTER argtype,
    # so the calls that want nothing there still read the same.
    lib.GetNamedSecurityInfoW.argtypes = (
        ctypes.c_wchar_p,
        ctypes.c_int,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    )
    lib.GetNamedSecurityInfoW.restype = ctypes.c_ulong
    lib.GetAclInformation.argtypes = (
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
    )
    lib.GetAclInformation.restype = ctypes.c_int
    lib.GetAce.argtypes = (ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p))
    lib.GetAce.restype = ctypes.c_int
    return lib


def _kernel32():
    lib = ctypes.WinDLL("kernel32", use_last_error=True)
    lib.GetCurrentProcess.argtypes = ()
    lib.GetCurrentProcess.restype = ctypes.c_void_p
    lib.CloseHandle.argtypes = (ctypes.c_void_p,)
    lib.CloseHandle.restype = ctypes.c_int
    lib.LocalFree.argtypes = (ctypes.c_void_p,)
    lib.LocalFree.restype = ctypes.c_void_p
    return lib


def verdict(
    grantees: list[str], me: str, reachable: bool = True, owner: str = ""
) -> tuple[bool, str]:
    """Whether a DACL granting these SIDs describes a file only this user can reach.

    Two questions, and the answer names every way either one fails rather than stopping at the
    first. A message that reports one problem when there are two sends somebody to fix half of it.

    **Exclusivity.** Nothing outside {this user, SYSTEM, Administrators} may be granted anything.
    Administrators stays acceptable because an administrator can take ownership of any file on the
    machine whatever its DACL says; excluding the group would fail every file in every profile and
    teach the user to ignore the answer.

    **Reachability.** The user must be able to read it. This is *not* answered by looking for their
    SID in the DACL: the Windows runner signs in as the built-in Administrator, whose access to its
    own profile arrives through S-1-5-32-544 and not through an ACE naming the account. A rule
    requiring the account's own SID rejected a perfectly private file. So reachability is measured
    by opening the file, which is the thing group membership would grant and therefore cannot be
    wrong about it -- no token-group enumeration required, and nothing to get subtly wrong in
    ctypes.
    """
    problems: list[str] = []
    # OWNER RIGHTS says what the owner may do as owner; it hands access to nobody else. So it is
    # acceptable exactly when the owner is, and reporting it as a stranger -- which is what the
    # first version did on the Windows runner -- names a SID that grants nothing and sends somebody
    # looking for an intruder that is not there.
    remaining = list(grantees)
    if OWNER_RIGHTS_SID in remaining:
        remaining = [sid for sid in remaining if sid != OWNER_RIGHTS_SID]
        if owner and owner not in ({me} | ALWAYS_ALLOWED):
            problems.append(f"the file is owned by {owner}, who therefore has owner rights to it")
        elif not owner:
            problems.append("the file grants owner rights and its owner could not be read")

    if not grantees:
        # An empty DACL denies everyone, but a DACL that could not be read arrives here the same
        # way, and "I could not tell" must never be reported as "it is safe".
        problems.append("the file has no access-control entries, so nothing could be verified")
    strangers = sorted(set(remaining) - {me} - ALWAYS_ALLOWED)
    if strangers:
        problems.append("these can also reach it: " + ", ".join(strangers))
    if not reachable:
        problems.append("this user cannot read it, so the permissions are wrong in both directions")
    if problems:
        return False, "; ".join(problems)
    return True, f"only this user, SYSTEM and Administrators ({len(grantees)} entries)"


def _can_read(path: Path) -> bool:
    """Whether this process can actually read the file.

    Measured rather than derived. Access may come through any group in the user's token, and asking
    Windows to enumerate those is a second ctypes surface to get wrong when opening the file settles
    it directly.
    """
    try:
        with open(path, "rb"):
            return True
    except OSError:
        return False


def current_user_sid() -> str:
    """This process's user, as a string SID."""
    advapi32 = _advapi32()
    kernel32 = _kernel32()

    token = ctypes.c_void_p()
    if not advapi32.OpenProcessToken(
        ctypes.c_void_p(kernel32.GetCurrentProcess()), _TOKEN_QUERY, ctypes.byref(token)
    ):
        raise OSError(f"OpenProcessToken failed: {ctypes.get_last_error()}")
    try:
        size = ctypes.c_ulong(0)
        advapi32.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, _TOKEN_USER, buffer, size, ctypes.byref(size)):
            raise OSError(f"GetTokenInformation failed: {ctypes.get_last_error()}")
        # TOKEN_USER is a SID_AND_ATTRIBUTES: the SID pointer comes first.
        sid_pointer = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        return _sid_to_string(sid_pointer)
    finally:
        kernel32.CloseHandle(token)


def _sid_to_string(sid_pointer) -> str:
    advapi32 = _advapi32()
    kernel32 = _kernel32()
    out = ctypes.c_wchar_p()
    if not advapi32.ConvertSidToStringSidW(sid_pointer, ctypes.byref(out)):
        raise OSError(f"ConvertSidToStringSidW failed: {ctypes.get_last_error()}")
    try:
        return str(out.value)
    finally:
        kernel32.LocalFree(out)


def file_owner(path: Path) -> str:
    """The file's owner, as a string SID.

    Needed because OWNER RIGHTS in a DACL is only as safe as whoever owns the file.
    """
    advapi32 = _advapi32()
    kernel32 = _kernel32()
    owner = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    status = advapi32.GetNamedSecurityInfoW(
        ctypes.c_wchar_p(str(path)),
        _SE_FILE_OBJECT,
        _OWNER_SECURITY_INFORMATION,
        ctypes.byref(owner),
        None,
        None,
        None,
        ctypes.byref(descriptor),
    )
    if status != 0:
        raise OSError(f"the owner of {path} could not be read: {status}")
    try:
        return _sid_to_string(owner) if owner else ""
    finally:
        if descriptor:
            kernel32.LocalFree(descriptor)


def file_grantees(path: Path) -> list[str]:
    """Every SID the file's DACL grants any access to, as string SIDs.

    Deny entries are not collected: a deny ACE takes access away, so it cannot make a file reachable
    by somebody who is not granted it elsewhere, and treating one as a grant would report a file as
    worse than it is.
    """
    advapi32 = _advapi32()
    kernel32 = _kernel32()

    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    status = advapi32.GetNamedSecurityInfoW(
        ctypes.c_wchar_p(str(path)),
        _SE_FILE_OBJECT,
        _DACL_SECURITY_INFORMATION,
        None,
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(descriptor),
    )
    if status != 0:
        raise OSError(f"GetNamedSecurityInfoW failed with {status} for {path}")
    try:
        if not dacl:
            # A NULL DACL grants everyone everything, which is the opposite of private.
            return ["S-1-1-0"]

        class _AclSizeInformation(ctypes.Structure):
            _fields_ = [
                ("AceCount", ctypes.c_ulong),
                ("AclBytesInUse", ctypes.c_ulong),
                ("AclBytesFree", ctypes.c_ulong),
            ]

        info = _AclSizeInformation()
        if not advapi32.GetAclInformation(
            dacl,
            ctypes.byref(info),
            ctypes.sizeof(info),
            2,  # AclSizeInformation
        ):
            raise OSError(f"GetAclInformation failed: {ctypes.get_last_error()}")

        found: list[str] = []
        for index in range(info.AceCount):
            ace = ctypes.c_void_p()
            if not advapi32.GetAce(dacl, index, ctypes.byref(ace)):
                raise OSError(f"GetAce({index}) failed: {ctypes.get_last_error()}")
            # ACE_HEADER: AceType, AceFlags, AceSize. Then the access mask, then the SID.
            ace_type = ctypes.cast(ace, ctypes.POINTER(ctypes.c_ubyte))[0]
            if ace_type not in _GRANTING_ACE_TYPES:
                continue
            sid_pointer = ctypes.c_void_p(ace.value + 8)
            found.append(_sid_to_string(sid_pointer))
        return found
    finally:
        if descriptor:
            kernel32.LocalFree(descriptor)


def only_the_user_can_reach(path: Path) -> tuple[bool, str]:
    """Measure, then judge. Any failure to measure is reported as a failure, never as a pass."""
    if not Path(path).exists():
        return False, f"{path} does not exist, so its permissions could not be read"
    try:
        return verdict(
            file_grantees(Path(path)),
            me=current_user_sid(),
            reachable=_can_read(Path(path)),
            owner=file_owner(Path(path)),
        )
    except OSError as exc:
        log.debug("the ACL of %s could not be read: %s", path, exc)
        return False, f"the permissions could not be read: {exc}"
