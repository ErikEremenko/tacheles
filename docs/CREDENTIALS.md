# Your API key

tacheles needs an OpenAI API key to transcribe anything. This page explains where that key goes,
who can read it, and the four ways to supply it.

## Where the key goes, and who sees it

**The key never leaves your machine except in the `Authorization` header of requests to OpenAI.**
Nobody involved in this project receives it, sees it, or could receive it. There is no account to
create, no server to sign into, and no component of tacheles that we operate.

That is not a promise you have to take on trust. It is checkable, and here is how:

```bash
# Every URL in the source. Expect exactly the destinations listed below, and no others.
grep -rnE "https?://" tacheles/

# Any telemetry, analytics or crash reporting. There is none.
grep -rniE "telemetry|analytics|sentry|posthog|track\(" tacheles/ gnome-extension/

# The GNOME extension contains no network code whatsoever.
grep -nE "https?://|Soup|fetch" gnome-extension/*/extension.js
```

The second and third come back empty. The first does not, and here is everything it finds:

| Destination | When | What is sent |
|---|---|---|
| `api.openai.com` | each dictation | the audio, your profile's `prompt` and `keywords`, and your key in the `Authorization` header |
| `github.com/.../releases/latest` | `tacheles update`, and the menu's update check | nothing of yours — one request whose redirect names the newest version. No key, no identifier, no transcript |
| `raw.githubusercontent.com` | never | it appears only in the install command tacheles *prints* for a self-contained build; tacheles does not fetch it |

The OpenAI destination is redirectable with `openai.base_url` if you run a compatible endpoint of
your own. The update check talks to GitHub, which like any web server sees the IP address the
request came from — that is the one outbound thing this project does not operate and cannot speak
for. `tacheles update --check` is the only way it happens on Linux; on Windows and macOS the
background app also checks at most once a day.

**What stays on your machine:** every recording, in
`~/.local/share/tacheles/recordings`, successful ones included and deleted after 14 days
(`[audio] keep_days`); and every transcript in `~/.local/share/tacheles/history.jsonl`, mode
`0600`, trimmed to the newest 5000 entries once it passes 2 MB.

**What is sent to OpenAI on each dictation:** the recorded audio, your profile's `prompt` text,
and your profile's `keywords` list. That last one matters. If your vocabulary contains names of
colleagues or clients, those names are transmitted with every request. Treat the vocabulary as
something you are choosing to disclose, and see [LOCAL.md](LOCAL.md) if you would rather nothing
left the machine at all.

**What is stored locally:** the key (see below), a transcript history at
`~/.local/share/tacheles/history.jsonl`, and learned corrections at `aliases.json`. All are
created `0600` inside `0700` directories, from the instant they exist.

## Getting a key

Create one at [platform.openai.com/api-keys](https://platform.openai.com/api-keys). API billing is
separate from a ChatGPT subscription, and a Plus or Pro plan does not cover API usage. At
$0.0045/minute, ten minutes of dictation a day costs about **$1.40/month**.

## Where the key can live, and which one wins

Four places. tacheles tries them **in this order** and uses the first that answers:

| | Source | Stored in | Set with |
|---|---|---|---|
| 1 | Environment variable | your shell or service unit | `OPENAI_API_KEY=...` |
| 2 | Secret manager | your vault | `[openai] api_key_command` |
| 3 | File | `~/.config/tacheles/.env`, mode `0600` | editing it |
| 4 | OS keystore | GNOME keyring · the login Keychain on macOS · Windows Credential Manager | `tacheles auth login` |

`tacheles doctor` prints which one supplied the key it is using.

The order matters if you set more than one. A secret-manager command wins over the keystore, so
`api_key_command` plus `tacheles auth login` gives you the vault as the key of record and the
keystore as a fallback when the vault is unreachable.

The sections below are in the same order.

### 1. Environment variable

```bash
export OPENAI_API_KEY="sk-..."
```

Fine for trying it out in a terminal. **It will not work with the hotkey**: a GNOME shortcut runs
without your shell profile, so it never sees your exports. Use one of the others for real use.

### 2. A secret manager, if you already use one

Set `api_key_command` in `~/.config/tacheles/config.toml`. Its stdout is used as the key, so any
secret manager works without tacheles knowing anything about it:

```toml
[openai]
# Bitwarden Secrets Manager
api_key_command = "bws secret get <secret-id> -o json | jq -r .value"

# pass
api_key_command = "pass show openai/api-key"

# 1Password
api_key_command = "op read op://Private/OpenAI/credential"

# gopass
api_key_command = "gopass show -o openai/api-key"
```

Nothing is written to disk, and rotating the secret in your manager rotates it here with no
further action. The cost is one subprocess per dictation.

The command runs through your shell, so it can only be set by editing the config file, never by a
command-line flag. That file is `0600` and owned by you, which makes it exactly as privileged as
your shell profile.

### 3. A plain file

```bash
tacheles auth login --store file      # writes ~/.config/tacheles/env
```

The fallback when there is no keyring: a headless box, or a desktop without gnome-keyring. The
file is created `0600` before it contains anything, so the key is never briefly world-readable.

Least secure of the four: anything running as you can read it. Prefer 2 or 3 where possible.

### 4. The OS keystore, and the recommended default

```bash
tacheles auth login
```

Prompts without echoing, stores the key in the login keyring via `secret-tool`, and immediately
verifies it against the API. This is what `install.sh` offers. The key is encrypted at rest and
unlocked with your login password.

Lookup takes about 23 ms, so it costs nothing noticeable per dictation.

On Windows the same place is Windows Credential Manager. `tacheles setup`, which the installer
runs, prompts without echoing, checks the key with one call to the API, and stores it as a
generic credential named `tacheles` (Control Panel > Credential Manager > Windows Credentials),
kept on that machine rather than roaming with a domain profile. There is no plain-file option on
Windows. The environment variable and `api_key_command` (in `%APPDATA%\tacheles\config.toml`) work
there as described here, and the environment variable still wins.

## Bitwarden Secrets Manager in detail

This is how the author runs it, so it is written out fully.

**One-time setup.** In the Bitwarden web vault, open Secrets Manager, create a project, add a
secret named `OPENAI_API_KEY` holding the key, then create a machine account, give it read access
to that project, and generate an access token.

**On the machine**, install the CLI and give it the token:

```bash
# Fedora
curl -Lo bws.zip https://github.com/bitwarden/sdk-sm/releases/latest/download/bws-x86_64-unknown-linux-gnu.zip
unzip bws.zip -d ~/.local/bin && chmod +x ~/.local/bin/bws

export BWS_ACCESS_TOKEN="0.xxxxxxxx..."
# European vaults need this. Without it the CLI silently queries the US region and finds nothing.
export BWS_SERVER_URL="https://vault.bitwarden.eu"

bws secret list          # find your secret's UUID here
```

Put both variables somewhere a **non-login** process can see them, because the hotkey does not run
your shell profile. A systemd user environment is the reliable place:

```bash
systemctl --user set-environment BWS_ACCESS_TOKEN="0.xxxxxxxx..."
systemctl --user set-environment BWS_SERVER_URL="https://vault.bitwarden.eu"
```

Then point tacheles at the secret:

```toml
[openai]
api_key_command = "bws secret get 00000000-1111-2222-3333-444444444444 -o json | jq -r .value"
```

Confirm it resolves:

```bash
tacheles auth status     # → key …abcd from api_key_command (bws)
tacheles doctor
```

**Note the trade-off.** This never writes the key to disk and rotation is centralised, but it
makes every dictation depend on the `bws` binary, a network round trip to your vault, and a valid
access token. If Bitwarden is unreachable, dictation stops. The keyring has no such dependency. A
reasonable belt-and-braces arrangement is `api_key_command` for the key of record plus
`tacheles auth login` once, since the keyring is consulted if the command fails.

## Checking and removing

```bash
tacheles auth status     # which source answered, and the last four characters
tacheles doctor          # the same, plus which models that key can reach
tacheles auth logout     # clears the keyring entry and deletes the file
```

`auth logout` does not touch a secret manager. Remove `api_key_command` from your config for
that.

## If you are reviewing this before trusting it

The credential code is one file, [`tacheles/transcribe.py`](../tacheles/transcribe.py). Look at
`find_api_key`, `store_key_in_keyring`, `store_key_in_file` and `_key_from_command`. Roughly 80
lines in total.

Two details that were deliberate:

- `secret-tool` receives the key on **stdin**, never as an argument. Command-line arguments are
  world-readable through `/proc/<pid>/cmdline`.
- `tacheles auth login --key VALUE` exists for scripting but puts the key in argv and is therefore
  visible to other users for the lifetime of the process. Prefer the interactive prompt.
