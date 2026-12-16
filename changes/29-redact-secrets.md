- **Fixed: a proxy password and the relay token were printed in full.** `docs/NETWORK.md` promises
  the password is never printed. Three paths printed it anyway:
  - `tacheles network` and `tacheles network --guide` showed the proxy verbatim — and the
    **Network setup** menu item writes that text to `network-setup.txt`, so it landed on disk as
    well as on a terminal.
  - **`tacheles config show` dumped the whole configuration**, including `[network] relay_token` in
    full, which the documentation says is kept in the OS keychain.
  - All of this while `Settings.summary()` had been masking the same value correctly since it was
    written. The redaction existed; the paths added after it did not use it.
- There is now one `redact_url`, called by every display path, and `redact_config` for whole-config
  output. Credentials are matched **by the shape of their name** rather than by a list, so a setting
  added later is covered by default — a list has to be remembered, and this bug is what forgetting
  looks like. The host and port survive, because "proxy \*\*\*" tells nobody whether the address is
  the one their IT department gave them.
- A test walks every display path with a proxy that has a password and a token that looks like one,
  and fails if either appears in what comes out.
