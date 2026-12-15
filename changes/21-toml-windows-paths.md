- **Fixed: setting a Windows certificate path destroyed the config file.**
  `tacheles config --set-ca-bundle C:\Users\erik\certs\corp-root.pem` is the documented remedy for
  a corporate proxy that inspects HTTPS — the single reason `[network] ca_bundle` exists — on the
  one platform where paths contain backslashes. Three separate defects:
  - The value went into a TOML basic string unescaped, where `\U` begins a unicode escape, so the
    **whole file stopped parsing**. Not only the new setting: the API key's location, the hotkeys
    and every profile stopped loading too, after a command that printed success.
  - `C:\temp\ca.pem` was worse than a parse error where it parsed at all, because `\t` is a valid
    escape — a path with a tab in it, whose only symptom is a certificate that cannot be found.
  - When the key was already present the rendered value was handed to `re.sub` as a replacement
    *template*, so the command died with `PatternError: bad escape \U` before writing anything.
- A Windows path is now written as a TOML literal string (`ca_bundle = 'C:\Users\…'`), which is the
  idiomatic form and stays readable to whoever opens the file next. Values a literal string cannot
  hold — an apostrophe, a control character — fall back to a properly escaped basic string.
- **A config that does not parse now explains itself.** It takes down every command, `doctor`
  included, so there is no later place to explain it: the message shows the offending line and, for
  the usual cause, the exact corrected line to paste.
