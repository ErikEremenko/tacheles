- **The control token's privacy on Windows is now measured rather than inferred.** The claim that
  only the user could read it rested on reasoning — `%TEMP%` is `%LOCALAPPDATA%\Temp`, inside the
  profile, whose inherited ACL is correct — which is almost certainly true and was not checked. The
  POSIX mode bits Python reports on Windows are fiction (`stat()` says 0666 for a file no other
  account can touch), so nothing was being verified at all. The file's DACL is now read through
  `GetNamedSecurityInfo` and must grant nobody but this user, SYSTEM and Administrators.
- Through the Win32 API rather than by parsing `icacls`, whose output is localised: on a German
  Windows the account names come back in German, and a grep for "Everyone" finds nothing while
  everyone has access. SIDs are the same in every language.
- **A measurement that cannot be taken is reported as a failure, never as a pass** — an unreadable
  ACL, a missing file and an empty DACL all answer "not verified" rather than "fine".
