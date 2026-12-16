"""Who can actually reach the control token on Windows, measured rather than reasoned.

The token is what stands between another account on the machine and starting a recording. Until now
the claim that it was private rested on an inference: `%TEMP%` is `%LOCALAPPDATA%\\Temp`, inside the
user's own profile, whose inherited ACL grants that user and nobody else. That is almost certainly
true and it is still an inference -- the POSIX mode bits Python reports on Windows are fiction, so
nothing was being measured.

This asks Windows directly, through GetNamedSecurityInfo, and reads the file's DACL. Not by parsing
`icacls`, whose output is localised: on a German Windows the account names come back in German and
a grep for "Everyone" finds nothing while everyone has access.

The decision -- which SIDs are acceptable -- is a pure function, so it is tested everywhere. The
Win32 plumbing can only run on Windows, so those tests skip elsewhere and the Windows job is what
proves them.
"""

from __future__ import annotations

import os

import pytest

from tacheles.windows import acl

#: The three that may appear in the DACL of a file in the user's own profile.
SYSTEM = "S-1-5-18"
ADMINISTRATORS = "S-1-5-32-544"
ME = "S-1-5-21-1111111111-2222222222-3333333333-1001"
SOMEBODY_ELSE = "S-1-5-21-1111111111-2222222222-3333333333-1002"
EVERYONE = "S-1-1-0"
AUTHENTICATED_USERS = "S-1-5-11"


# --------------------------------------------------------------------------- the decision


def test_the_user_system_and_administrators_are_acceptable():
    """Administrators and SYSTEM can read anything on the machine regardless; excluding them would
    fail every file in the profile and teach the user to ignore the check."""
    ok, detail = acl.verdict([ME, SYSTEM, ADMINISTRATORS], me=ME)
    assert ok, detail


def test_just_the_user_is_acceptable():
    assert acl.verdict([ME], me=ME)[0]


def test_another_user_is_not_acceptable():
    ok, detail = acl.verdict([ME, SOMEBODY_ELSE], me=ME)
    assert not ok
    assert SOMEBODY_ELSE in detail


@pytest.mark.parametrize("group", [EVERYONE, AUTHENTICATED_USERS, "S-1-5-32-545"])
def test_a_broad_group_is_not_acceptable(group):
    """Everyone, Authenticated Users and the local Users group each include accounts that are not
    this one, which is the whole question."""
    ok, detail = acl.verdict([ME, group], me=ME)
    assert not ok
    assert group in detail


def test_an_empty_dacl_is_not_called_private():
    """An empty DACL denies everyone, but a DACL that could not be read comes back the same way
    here, and "I could not tell" must never be reported as "it is safe"."""
    ok, detail = acl.verdict([], me=ME)
    assert not ok
    assert "no access-control entries" in detail


def test_access_through_a_group_is_still_private():
    """The user's own SID need not appear. The Windows runner signs in as the built-in
    Administrator, whose access to its own profile arrives through S-1-5-32-544 rather than an ACE
    naming the account -- a perfectly private file that the stricter rule rejected.

    Exclusivity is the question. Whether *this* user can reach the file is already answered by
    having read it."""
    ok, detail = acl.verdict([SYSTEM, ADMINISTRATORS], me=ME)
    assert ok, detail


# --------------------------------------------------------------------------- the Win32 part

windows_only = pytest.mark.skipif(os.name != "nt", reason="the Win32 security API")


@windows_only
def test_the_current_user_sid_can_be_read():
    sid = acl.current_user_sid()
    assert sid.startswith("S-1-5-21-"), sid


@windows_only
def test_a_file_in_the_profile_is_private(tmp_path):
    """tmp_path is under %TEMP%, which is inside %LOCALAPPDATA%: the real case."""
    path = tmp_path / "token"
    path.write_text("x", encoding="utf-8")
    ok, detail = acl.only_the_user_can_reach(path)
    assert ok, detail


@windows_only
def test_a_file_everyone_can_read_is_caught(tmp_path):
    """The check has to be able to fail against a real file, or it is decoration."""
    import subprocess

    path = tmp_path / "loose"
    path.write_text("x", encoding="utf-8")
    # *S-1-1-0 is Everyone by SID, so this grant does not depend on the display language either.
    subprocess.run(
        ["icacls", str(path), "/grant", "*S-1-1-0:(R)"],
        capture_output=True,
        check=True,
    )
    ok, detail = acl.only_the_user_can_reach(path)
    assert not ok, "a file readable by Everyone was reported as private"
    assert "S-1-1-0" in detail


@windows_only
def test_a_missing_file_is_reported_not_guessed(tmp_path):
    ok, detail = acl.only_the_user_can_reach(tmp_path / "nothing-here")
    assert not ok
    assert "could not" in detail.lower() or "not exist" in detail.lower()


# --------------------------------------------------------------------------- wired up


def test_the_token_check_uses_the_acl_on_windows(tmp_path, monkeypatch):
    """Exercised on any platform by taking the Windows branch deliberately: the point is that
    `token_is_private` asks the ACL rather than falling back to reasoning about the location."""
    from tacheles.desktop import control

    monkeypatch.setattr(control, "runtime_dir", lambda: tmp_path)
    control.issue_token()

    asked: list = []
    monkeypatch.setattr(
        acl, "only_the_user_can_reach", lambda path: asked.append(path) or (True, "measured")
    )
    monkeypatch.setattr(os, "name", "nt")

    private, how = control.token_is_private()
    assert private and how == "measured"
    assert asked and asked[0].name == "control.token"


def test_a_refused_measurement_is_not_a_pass(tmp_path, monkeypatch):
    """The direction that matters. A check that cannot run must report that, not success."""
    from tacheles.desktop import control

    monkeypatch.setattr(control, "runtime_dir", lambda: tmp_path)
    control.issue_token()
    monkeypatch.setattr(
        acl, "only_the_user_can_reach", lambda path: (False, "the permissions could not be read")
    )
    monkeypatch.setattr(os, "name", "nt")

    private, how = control.token_is_private()
    assert not private
    assert "could not be read" in how


def test_a_null_dacl_counts_as_everyone(monkeypatch):
    """A NULL DACL grants everyone everything. Reading it as "no entries, so nothing to worry
    about" would invert the answer on the worst case there is."""
    assert acl.verdict(["S-1-1-0"], me=ME)[0] is False


def test_deny_entries_are_not_mistaken_for_grants():
    """A deny ACE takes access away, so counting one as a grant would report a file as worse than
    it is -- and a check that cries wolf is one the user learns to skip."""
    assert 0x1 not in acl._GRANTING_ACE_TYPES  # ACCESS_DENIED_ACE_TYPE
    assert 0x0 in acl._GRANTING_ACE_TYPES  # ACCESS_ALLOWED_ACE_TYPE


# --------------------------------------------------------------------------- declared signatures


#: Every Win32 function this module calls. ctypes assumes a 32-bit `int` return for anything it is
#: not told about, which on 64-bit Windows truncates a handle: GetCurrentProcess returns
#: (HANDLE)-1, ctypes passed on 0x00000000FFFFFFFF, and OpenProcessToken answered
#: ERROR_INVALID_HANDLE. The code read correctly and was wrong.
WIN32_CALLS = (
    "OpenProcessToken",
    "GetTokenInformation",
    "ConvertSidToStringSidW",
    "GetNamedSecurityInfoW",
    "GetAclInformation",
    "GetAce",
    "GetCurrentProcess",
    "CloseHandle",
    "LocalFree",
)


@pytest.mark.parametrize("function", WIN32_CALLS)
def test_every_win32_call_has_its_signature_declared(function):
    """A source check, deliberately: the mistake is an omission, and an omission is visible in the
    text on any machine. It does not claim the declaration is *right* -- only Windows can say that,
    and the job there does."""
    source = __import__("pathlib").Path(acl.__file__).read_text(encoding="utf-8")
    assert f"{function}.argtypes" in source, (
        f"{function} is called without declared argtypes; ctypes will guess, and on 64-bit Windows "
        "it guesses a 32-bit int and truncates every handle"
    )
    assert f"{function}.restype" in source, f"{function} has no declared restype"


# --------------------------------------------------------------------------- both questions


def test_an_admin_reaching_it_through_the_group_is_private():
    """The case that broke the first rule. The Windows runner signs in as the built-in
    Administrator (RID 500), whose access to its own profile arrives through S-1-5-32-544 rather
    than an ACE naming the account."""
    ok, detail = acl.verdict([SYSTEM, ADMINISTRATORS], me=ME, reachable=True)
    assert ok, detail


def test_a_file_the_user_cannot_read_is_not_private_either():
    """A DACL nobody but SYSTEM can use is exclusive and still wrong; the name of this check is
    `only_the_user_can_reach`, and it should verify both halves of its own name."""
    ok, detail = acl.verdict([SYSTEM], me=ME, reachable=False)
    assert not ok
    assert "cannot read it" in detail


def test_every_problem_is_reported_not_just_the_first():
    """A message naming one problem when there are two sends somebody to fix half of it."""
    ok, detail = acl.verdict([EVERYONE, SOMEBODY_ELSE], me=ME, reachable=False)
    assert not ok
    assert EVERYONE in detail
    assert SOMEBODY_ELSE in detail
    assert "cannot read it" in detail


def test_reachability_is_measured_by_opening_the_file(tmp_path):
    """Not derived from the DACL, and not from token groups: opening the file is the thing group
    membership would grant, so it cannot be wrong about it."""
    readable = tmp_path / "readable"
    readable.write_text("x", encoding="utf-8")
    assert acl._can_read(readable) is True
    assert acl._can_read(tmp_path / "not-there") is False


# --------------------------------------------------------------------------- owner rights


OWNER_RIGHTS = "S-1-3-4"


def test_owner_rights_is_fine_when_the_owner_is_this_user():
    """S-1-3-4 is not an account or a group: it says what the file's owner may do *as* owner, so it
    hands access to nobody who is not already the owner. The first version reported it as a
    stranger, which names a SID that grants nothing and sends somebody hunting an intruder that is
    not there."""
    ok, detail = acl.verdict([ME, OWNER_RIGHTS], me=ME, owner=ME)
    assert ok, detail


def test_owner_rights_is_fine_when_administrators_own_the_file():
    """The Windows runner's case: files created by an administrator are owned by the group."""
    ok, detail = acl.verdict([SYSTEM, ADMINISTRATORS, OWNER_RIGHTS], me=ME, owner=ADMINISTRATORS)
    assert ok, detail


def test_owner_rights_is_not_fine_when_somebody_else_owns_the_file():
    """Then it is a real grant to a real other person."""
    ok, detail = acl.verdict([ME, OWNER_RIGHTS], me=ME, owner=SOMEBODY_ELSE)
    assert not ok
    assert SOMEBODY_ELSE in detail
    assert "owner rights" in detail


def test_owner_rights_with_an_unknown_owner_is_not_called_private():
    """Fails closed: if the owner could not be read, what S-1-3-4 grants is unknown."""
    ok, detail = acl.verdict([ME, OWNER_RIGHTS], me=ME, owner="")
    assert not ok
    assert "could not be read" in detail


def test_owner_rights_does_not_excuse_a_real_stranger():
    """It is removed from the comparison, not treated as a pass for everything else."""
    ok, detail = acl.verdict([ME, OWNER_RIGHTS, EVERYONE], me=ME, owner=ME)
    assert not ok
    assert EVERYONE in detail


@windows_only
def test_the_owner_of_a_file_can_be_read(tmp_path):
    path = tmp_path / "owned"
    path.write_text("x", encoding="utf-8")
    assert acl.file_owner(path).startswith("S-1-"), acl.file_owner(path)
