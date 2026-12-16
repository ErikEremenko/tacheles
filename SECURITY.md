# Security

## Reporting

Open a [GitHub security advisory](https://github.com/ErikEremenko/tacheles/security/advisories/new),
or email the address on the author's GitHub profile. Please do not open a public issue for
anything exploitable.

This is a personal project maintained in spare time. You will get an acknowledgement within a few
days and an honest estimate rather than a promise.

## What this software touches

Worth knowing before you audit it, and before you trust it:

- **Your microphone**, on a hotkey. Recording is explicit; there is no always-on listening.
- **An API key**, in the GNOME keyring, or fetched from your own secret manager, or in a `0600`
  file. It is never passed as a command-line argument by any code path the tool controls, because
  `/proc/<pid>/cmdline` is world-readable. `tacheles auth login --key VALUE` exists for scripting
  and is documented as the unsafe option.
- **Your transcripts**, appended to `~/.local/share/tacheles/history.jsonl`. Plain text, `0600`,
  inside a `0700` directory, capped at 5000 entries. They contain whatever you dictated.
- **Your clipboard**, both CLIPBOARD and PRIMARY selections.
- **The network**, to two destinations and no others: `api.openai.com` through the official SDK
  (or a local server or relay you configure in its place), and `github.com` when it checks for a
  newer release — a single request that sends nothing of yours and returns a version number. There
  is no telemetry. `docs/CREDENTIALS.md` names what each request carries and gives you the commands
  to verify it rather than take it on trust.
- **Your GNOME settings**, when you run `install-hotkeys`. It appends to your shortcuts and
  records what it changed so uninstall can restore it.
- **On Windows, every key press**, through a low-level keyboard hook in `tacheles run`. Each event
  is compared with the configured chords and dropped; nothing is stored or logged, and only the
  last key of a matching chord is kept from the application in front. The API key is in Windows
  Credential Manager with "local machine" persistence, so a roaming profile does not copy it to
  other machines. The previous clipboard is held in memory for about a second to put it back
  after a paste.

## Known trade-offs, chosen deliberately

- **Your vocabulary is sent to the transcription backend with every request.** If a profile names
  colleagues or clients, those names go with it. Use the local backend if that matters.
- **Automatic pasting needs `ydotool`**, which writes to `/dev/uinput`. That is a real privilege
  grant. It is opt-in, off by default, and the tool works fully without it.
- **The GNOME extension runs inside `gnome-shell`**, so a fault there affects your session. It is
  optional; nothing else depends on it.
- **Transcript history is not encrypted.** File permissions are the only protection. Set
  `history = false` if that is not enough for you.

## Scope

In scope: anything letting another local user or a remote party read your key, your audio or your
transcripts; anything executing code you did not ask for; correction logic that silently changes
meaning.

Out of scope: the OpenAI API itself, the security of a local model server you chose to run, and
attacks requiring an account that already has your privileges.
