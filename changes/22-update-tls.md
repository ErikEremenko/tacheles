- **Fixed: `tacheles update` could not reach GitHub from a frozen build.** PyInstaller bundles the
  `ssl` module but not OpenSSL's compiled-in certificate path, so `create_default_context()` came
  back with an empty store and every HTTPS request failed with `CERTIFICATE_VERIFY_FAILED` — the
  same gap python.org ships *Install Certificates.command* to close. The API path never showed it
  because httpx verifies against certifi; only the updater used a bare urllib opener. The result
  was a machine where `tacheles network` was entirely green and `tacheles update` could not fetch
  the version number from a site the user had downloaded the binary from an hour earlier.
- The updater now verifies against the same certificates as the API client — a configured
  `[network] ca_bundle` first, then the system store, then certifi — and uses a configured
  `[network] proxy`, which it previously ignored.
- **It also says what actually failed.** "That is usually the network" is equally true of a blocked
  port, an expired certificate and a typo, and tells nobody which to go and fix. A certificate
  failure now names itself and prints the `--set-ca` line; a name that does not resolve is called
  DNS; a timeout suggests `--set-proxy`; an HTTP error reports its status.
