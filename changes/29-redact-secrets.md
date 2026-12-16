- **Fixed: `tacheles config show` printed credentials stored in the config file, in every release
  up to 0.3.10.** It dumped the configuration verbatim, so anything kept there appeared in full.
  `docs/NETWORK.md` promises a proxy password is never printed back; this printed it.
  - **A proxy password is affected in every version.** `[network] proxy` has no keychain path —
    credentials live in the URL in `config.toml` — so `http://user:password@proxy:8080` has always
    been shown complete.
  - **A relay token is affected only where it is in the config file**, which happens when the OS
    keychain was unavailable. `tacheles network --set-relay-token` says which of the two it did at
    the time: "stored the relay token in the OS keychain" means it was never in the file and was
    never printed. Where it fell back to the file, `config show` printed it.
  - **If you have shared `config show` output, rotate whatever appeared in it** — the proxy
    credentials with whoever issued them, and the relay token by setting a new one.
- The network guide (`tacheles network --guide`) had the same defect, but it was written for 0.3.11
  and **0.3.11 was never released**, so no published version printed the proxy there.
- There is now one `redact_url`, called by every display path, and `redact_config` for whole-config
  output. Credentials are matched **by the shape of their name** rather than by a list, so a
  setting added later is covered by default. The host and port survive, because "proxy \*\*\*" tells
  nobody whether the address is the one their IT department gave them.
- A test walks every display path with a proxy that has a password and a token that looks like one
  and fails if either appears, including in the file the **Network setup** menu item writes to disk.
