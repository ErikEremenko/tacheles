# relay — an optional self-hosted transcription endpoint

Entirely optional, and most people should ignore it. tacheles talks to OpenAI directly by default,
which is the right setup almost always.

This Cloudflare Worker forwards transcription requests to OpenAI. In the default bring-your-own-key
(BYOK) mode, the relay forwards the caller's `Authorization` header. In optional managed mode, it
uses the operator's OpenAI key for devices the operator invites.

The API routes are `POST /v1/audio/transcriptions` and `GET /v1/models` for BYOK, with matching
`/v2` routes for managed mode. **You deploy and run your own relay.**

> The relay is provided as is, without warranty. Audio and transcripts stream through the Worker
> without being stored. The operator is not responsible for content passed through it or for the
> caller's use of OpenAI. All users, including managed invitees, are responsible for complying
> with OpenAI's terms and with the rules of the network and device they use.

## What it is, and what it is not

Access is gated by a separate `X-Relay-Token` header with one revocable token per machine.

In BYOK mode, the OpenAI key passes through the relay in transit. Use a relay whose operator you
trust with that key.

It also does not change where your audio goes: it still reaches OpenAI, exactly as it would
without the relay. If that is the concern, the answer is [docs/LOCAL.md](../docs/LOCAL.md), where
the audio never leaves your machine.

**It is not for getting around a network policy on a machine someone else manages.** If your work
machine needs a proxy or inspects TLS, tacheles has `[network] proxy` and `[network] ca_bundle`
for exactly that — see [docs/NETWORK.md](../docs/NETWORK.md). Those are the right answers there,
and this is not. If something is blocked on a managed machine, the person who blocked it is the
person to ask.

## What it does with your audio

Audio and transcripts pass through as a stream. The Worker never reads the body, never buffers it,
never stores it, and logs none of it. One line per request:

```
transcription label=macbook status=200 size=91234B 812ms
```

Endpoint, device label, status, byte count, latency. Enough to see that it works, and nothing
else. No key, no audio, no text, no caller IP — `cf-connecting-ip` and the `x-forwarded-*` headers
are stripped before the request goes upstream, as is `X-Relay-Token`, which means nothing to
OpenAI. Managed request logs also include `mode=managed`.

## Deploying your own

You need a Cloudflare account with Workers, and a zone whose DNS it manages.

```bash
cd relay
npm install

# 1. The namespace that holds device tokens and their counters.
npx wrangler kv namespace create DEVICE_TOKENS
#    Paste the id it prints into wrangler.toml.

# 2. Put your own hostname in wrangler.toml (the `routes` line — there is no default), then:
npx wrangler deploy
```

For a BYOK-only deployment, leave `OPENAI_API_KEY` unset.

If your Cloudflare API token cannot create zone routes, use the `custom_domain` form of the route
rather than `zone_name`; both are shown in `wrangler.toml`.

Then one token per machine:

```bash
./scripts/relay-keys add my-laptop
```

It prints the token once. Only its SHA-256 is stored, so there is no way to read it back; mint a
new one if it is lost.

Access requires a token by default. A relay with no token is a 401, not an open endpoint — see
*Leaving it open* below for the deliberate exception.

## Pointing tacheles at it

On that machine:

```bash
tacheles network --set-relay https://<your-relay-host>/v1
```

It stores the address, then asks for the access token with the input hidden and puts it in the OS
keychain — Windows Credential Manager, the macOS login Keychain, or the GNOME keyring.

The machine keeps using its own OpenAI key, exactly as before — `tacheles auth login` and the OS
keyring are unchanged. The relay token is a second, much weaker credential: it opens your relay
and nothing else. `tacheles doctor` and `tacheles network` both work against a relay as they do
against OpenAI directly.

## Managed mode

The relay owner pays for every managed user's OpenAI usage. The Worker uses the owner's key for
`POST /v2/audio/transcriptions` and `GET /v2/models`. Both require an enabled managed token.
A BYOK token gets a 403 on these routes. A Worker without the managed secret returns 503.

Deploy the Worker using the steps above. Keep the existing `DEVICE_TOKENS` namespace if you
already run a relay. The Wrangler configuration deploys a SQLite Durable Object that reserves
managed request allowances before forwarding them. Put the key in a Worker secret, then issue
one invitation token per device.

```bash
npx wrangler secret put OPENAI_API_KEY
./scripts/relay-keys add --managed invited-laptop
```

The issuing command prints the token once and stores its SHA-256 hash in KV with
`"managed": true`. Give the token to the invitee, who runs this command and pastes it when
prompted.

```bash
tacheles network --set-relay https://<your-relay-host>/v2 --managed
tacheles network
```

Run `./scripts/relay-keys list` to see the mode and status. Revoke a device with
`./scripts/relay-keys disable invited-laptop` or remove its record with
`./scripts/relay-keys delete invited-laptop`. Revocation follows Cloudflare KV propagation.

Managed requests have four ceilings. The defaults are 60 per device each UTC hour, 200 per
device each UTC day, 500 total each UTC day, and 1,500 per device each UTC calendar month. Both
API routes count, including requests OpenAI rejects. A request over a ceiling gets a 429 with
`Retry-After` in seconds. BYOK requests count against the existing v1 limits.

To override the managed daily total or per-device monthly ceiling, set these Wrangler variables
and redeploy. A value of `0` pauses managed forwarding.

```toml
[vars]
MANAGED_DAILY_MAX = "500"
MANAGED_MONTHLY_MAX = "1500"
```

## Checking it

```bash
./scripts/smoke.sh https://<your-relay-host> <relay-token> some-recording.wav
```

Or by hand, with both headers:

```bash
curl -s https://<your-relay-host>/v1/models \
  -H "X-Relay-Token: <relay-token>" \
  -H "Authorization: Bearer <your-openai-key>"
```

`200` with a model list means the gate, the forwarding and your key all work. `401` means either
the relay token is not registered or you sent no OpenAI key — the message says which. `502` means
the relay cannot reach OpenAI.

## Managing the tokens

```bash
./scripts/relay-keys list              # mode, status, timestamps and v1 requests today
./scripts/relay-keys disable my-laptop  # stop it, keep the record
./scripts/relay-keys enable my-laptop
./scripts/relay-keys delete my-laptop   # remove it entirely
```

`list` displays token metadata. Disabling takes effect once the KV update propagates.

Revoking the relay token stops that device from using the relay. If a lost device also carried
its own OpenAI key for BYOK, rotate that key at OpenAI.

## Rate limits

BYOK allows 60 requests an hour and 200 a day per device token. The caller pays for OpenAI usage.

KV is eventually consistent, so the counters can run slightly low under a burst. That is an
accepted trade: the limit is an abuse guard, not a billing boundary.

## Leaving it open

`ALLOW_OPEN=true` removes the v1 access gate. Requests then need only an OpenAI key, which is the
caller's own, so it costs you nothing directly — but your hostname becomes a public proxy to
OpenAI's transcription endpoint, which is a thing people will find and use, and the traffic is
attributable to you. Open mode still applies the rate limit, keyed on a digest of whichever key
was presented, so it is bounded rather than unlimited. Leave it off.

## Tests

```bash
cd relay && npm test
```

CI runs the tests with Node 22. Upstream requests are stubbed. Tests cover token checks, forwarding,
header handling and quota enforcement for both modes.

## Layout

```
src/relay.js    routing, tokens, limits, headers — plain functions, all tested
src/index.js    the request handler: checks the gate and moves bytes
src/managed.js  v2 request handling and the managed quota Durable Object
wrangler.toml   KV and Durable Object bindings, managed ceilings and your hostname
scripts/        relay-keys (add, list, disable, enable, delete), smoke
```
