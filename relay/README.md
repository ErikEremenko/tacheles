# relay — an optional self-hosted transcription endpoint

Entirely optional, and most people should ignore it. tacheles talks to OpenAI directly by default,
which is the right setup almost always.

This is a small Cloudflare Worker that forwards transcription requests to OpenAI. **Every user
brings their own OpenAI key, and the relay stores no key at all** — your key is sent in the
`Authorization` header as usual and passed straight through. What the relay provides is an
address: one hostname of yours that your machines can reach, rather than OpenAI's.

It serves exactly `POST /v1/audio/transcriptions` and `GET /v1/models`. Anything else gets a 404,
including the rest of the OpenAI API. **You deploy and run your own** — there is no relay to sign
up for, and no hostname in this directory.

> **No warranty, and no data kept.** A relay forwards transcription requests to OpenAI using the
> caller's own API key. It does not store audio, transcripts or keys; only status, size and timing
> are logged. Provided as is, without warranty — the operator is not responsible for content
> passed through it, or for the caller's use of OpenAI. Users are responsible for complying with
> OpenAI's terms and with the rules of the network and device they use.

## What it is, and what it is not

It holds no credential, so there is nothing on a deployed relay worth stealing — that is the
point of the pass-through design, and the reason there is no setting for a shared key. Access is
gated by a separate `X-Relay-Token` header, one revocable token per machine, so your hostname is
not an open path to OpenAI for whoever finds it.

Be clear about the one thing it does not give you: **a relay can see the OpenAI key of anyone who
uses it, in transit.** This one does not read, store or log it, and you can read the hundred lines
that do the forwarding. But that is a promise made by code, and trusting someone else's relay
means trusting whoever runs it with your key. Run your own. That is why there is no shared one and
no default hostname.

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
OpenAI.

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

There is no step for a key. `wrangler secret list` should stay empty; if it is not, something is
holding a credential that this design says it should not.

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
./scripts/relay-keys list               # label, created, last used, requests today, status
./scripts/relay-keys disable my-laptop  # stop it, keep the record
./scripts/relay-keys enable my-laptop
./scripts/relay-keys delete my-laptop   # remove it entirely
```

`list` can never show a token, because only the hash was ever stored. Disabling takes effect from
the next request.

Note what revoking does and does not do: it stops that machine using your relay. It does not touch
the OpenAI key on it, because the relay never had it. If a machine is lost, rotate the key at
OpenAI as well.

## Rate limits

60 requests an hour and 200 a day per device token. Since the relay holds no key, this is not
protecting your bill — it is what stops a deployed relay being used as a free path to OpenAI by
anyone who gets hold of a token.

KV is eventually consistent, so the counters can run slightly low under a burst. That is an
accepted trade: the limit is an abuse guard, not a billing boundary.

## Leaving it open

`ALLOW_OPEN=true` removes the access gate. Requests then need only an OpenAI key, which is the
caller's own, so it costs you nothing directly — but your hostname becomes a public proxy to
OpenAI's transcription endpoint, which is a thing people will find and use, and the traffic is
attributable to you. Open mode still applies the rate limit, keyed on a digest of whichever key
was presented, so it is bounded rather than unlimited. Leave it off.

## Tests

```bash
cd relay && npm test
```

30 tests, no dependencies beyond Node's own test runner, and they run in tacheles's CI. They
cover the refusals in particular: an unknown or disabled token never reaches OpenAI, a request
with no OpenAI key of its own is refused rather than forwarded, a path outside the two is rejected
before the token is even read, the relay token is never passed upstream, an oversize upload is
refused before any bytes move, and an unreachable upstream becomes a 502 rather than a crash.

## Layout

```
src/relay.js    routing, tokens, limits, headers — plain functions, all tested
src/index.js    the request handler: checks the gate and moves bytes
wrangler.toml   KV binding and your hostname; no account id, no secrets, no default host
scripts/        relay-keys (add, list, disable, enable, delete), smoke
```
