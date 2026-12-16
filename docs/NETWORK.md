# When tacheles cannot reach the API

`tacheles setup` says the key works, and then every dictation fails. Or setup itself cannot check
the key. Both mean the machine cannot get to `api.openai.com`, and there are four quite different
reasons for that with four different answers.

Start here, because it tells you which one you have:

```
tacheles network
```

It checks the name, the port, the proxy and the certificate separately, and names the step that
failed.

## 1. The network requires a proxy

By far the most common on a work machine. Your browser works because it was configured with the
proxy; tacheles was not.

```
tacheles network --set-proxy http://proxy.example.com:8080
tacheles run          # restart the background app so it picks the setting up
```

**Set it here rather than exporting `HTTPS_PROXY`.** On Windows the background app is started by
the Startup shortcut and on macOS by a LaunchAgent, and neither inherits a variable you exported
in a shell. A proxy set that way makes `tacheles setup` succeed in a terminal and leaves every
hotkey press failing, which is the most confusing possible outcome. `HTTPS_PROXY` is still read
when `[network] proxy` is empty, so a machine where it is already set system-wide needs nothing.

Where to find the address: Windows *Settings > Network & internet > Proxy*, macOS *System
Settings > Network > your connection > Details > Proxies*, or ask whoever runs the network. A
proxy configured by a PAC script does not expose one address and tacheles cannot read the script;
the address is usually still in there if you open it.

If the proxy needs credentials, they go in the URL: `http://user:password@proxy.example.com:8080`.
tacheles never prints the password back, but it is stored in plain text in the config file, so
prefer a proxy that authenticates by machine where you have the choice.

## 2. The network inspects HTTPS

Your organisation's proxy opens TLS and re-signs it with its own root certificate. Python does not
trust that certificate, so every request fails with a certificate error, however correct the proxy
setting is.

```
tacheles network --set-ca /path/to/your-organisation-root.pem
```

The certificate is almost certainly already on the machine — it has to be, or no browser would
work. On macOS, export it from Keychain Access (System > Certificates). On Windows, `certmgr.msc`
> Trusted Root Certification Authorities, export as Base-64 X.509.

There is a `[network] verify_tls = false` and you should not use it. It makes the connection
encrypted but unauthenticated, which on exactly the network that made you reach for it is the
worst place to be.

## 3. `api.openai.com` is blocked outright

Neither setting helps: the proxy works and refuses this destination, or the name resolves and the
port is dropped. `tacheles network` reports this as a connection that times out rather than one
that is refused.

**If this is a work machine, the honest answer is to ask.** Someone chose to block it. Routing
around that is a conversation with your IT or security team, not a configuration change — and
tacheles is a small enough ask that the conversation often just works, since what it needs is one
HTTPS domain. Going around it instead is a policy decision with consequences that no README can
scope for you, and running something that tunnels out of a managed network is exactly the shape of
thing security monitoring is built to catch.

What you can do without asking anyone:

- **Run the model locally.** `docs/LOCAL.md`. The audio never leaves the machine, so there is no
  domain to unblock and no third party to clear with anyone. On a work machine this is a better
  answer than a proxy even when a proxy would work, because the confidentiality question goes away
  with it. The trade-off is accuracy on rare technical terms, which is the part tacheles's
  vocabulary and correction layers exist to cover.
- **Dictate on a machine you own** and let the text travel rather than the audio.

## 4. The name does not resolve

`tacheles network` says DNS failed. This is not a firewall. On a VPN it usually means the VPN's
own DNS is not being used; off one, it usually means the machine has no working resolver at all,
in which case nothing else works either.

## Self-hosted relay

The self-hosted [tacheles relay](../relay/README.md) is a Cloudflare Worker with a revocable
access token per device. By default, the client uses its own OpenAI key.

```bash
tacheles network --set-relay https://your-endpoint.example.com/v1
```

It is provided as is and without warranty, and it is not a way past anybody's block; its README
says both.

If the relay operator has issued you a managed token, use this command and enter the token when
prompted. The relay owner's OpenAI key serves your requests.

```bash
tacheles network --set-relay https://your-endpoint.example.com/v2 --managed
tacheles network
```

The mode is stored as `[network] relay_mode` and defaults to `"byok"`. Choose `"managed"`
to use the relay's `/v2` API. The URL is stored in `[openai] base_url`.

Managed relays require HTTPS, with HTTP allowed for `localhost` and `127.0.0.1` during
local development. A managed token is stored for the relay's scheme, host, and port in the
OS keychain or, if unavailable, in the private config file. To upgrade from an earlier
managed relay build, re-enter the token at the hidden prompt. The unscoped
`TACHELES_RELAY_TOKEN` variable is for BYOK.

```toml
[openai]
base_url = "https://your-endpoint.example.com/v1"
```

Any server implementing `POST /v1/audio/transcriptions` and `GET /v1/models` works, which includes
every local backend in `docs/LOCAL.md`.

## What the settings look like

```toml
[network]
proxy = ""          # http://proxy.example.com:8080
ca_bundle = ""      # /path/to/root.pem
verify_tls = true   # leave this alone
relay_mode = "byok"  # use "managed" for a relay that supplies the owner's key
```

`tacheles config edit` opens the file; `tacheles doctor` shows which of these is in use and where
it came from, so a setting that is being overridden by the environment is visible rather than
mysterious.
