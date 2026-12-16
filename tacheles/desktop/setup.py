"""`tacheles setup`: everything a new machine needs, asked once.

It asks for the OpenAI API key with the input hidden, checks it with a single free call (the model
list), stores it in the OS keychain, and starts the background app. A key in `OPENAI_API_KEY` wins
over a stored one, as on Linux, so with that set nothing is stored. The key is never printed
beyond its last four characters, never logged and never written to a file.

The platform supplies its own keychain, hotkeys and agent modules, and may add steps of its own
afterwards — macOS registers a login item and explains its permissions there.
"""

from __future__ import annotations

import getpass
import os
import sys
from collections.abc import Callable

from .. import network, transcribe
from ..config import Config

OK, WARN, BAD = "✓", "!", "✗"
_MARK = {"ok": OK, "unreachable": WARN, "rejected": BAD}


def verify_key(cfg: Config, key: str) -> tuple[str, str]:
    """One request with this key. Returns (ok | rejected | unreachable, what to tell the user)."""
    import openai

    kwargs = {"api_key": key, "timeout": 20.0, "max_retries": 1}
    if base := cfg.openai.get("base_url"):
        kwargs["base_url"] = base
    try:
        models = transcribe.transcription_models(openai.OpenAI(**kwargs))
    except transcribe.TranscribeError as exc:
        cause = exc.__cause__
        if isinstance(cause, openai.AuthenticationError):
            return "rejected", "OpenAI rejected this key. Check it was copied whole."
        if isinstance(cause, openai.PermissionDeniedError):
            # A restricted key may be allowed to transcribe without being allowed to list
            # models; resolve_model copes with that, so it is not a reason to refuse it.
            return "ok", "accepted (a restricted key: it may not list models, which is fine)"
        if isinstance(cause, openai.APIConnectionError):
            endpoint, _ = network.api_host(cfg)
            return "unreachable", (
                f"Could not reach {endpoint} from this machine. Run `tacheles network` — it "
                "checks DNS, the port and the certificate separately and says which one is the "
                "problem. Do not just export HTTPS_PROXY: the background app does not inherit it."
            )
        return "unreachable", str(exc)
    return "ok", f"works, {len(models)} transcription models available"


def _ask_for_key(cfg: Config, ask, confirm, verify) -> str | None:
    print("Paste your OpenAI API key. Create one at platform.openai.com/api-keys")
    print("(API billing is separate from a ChatGPT subscription).")
    for _attempt in range(3):
        try:
            key = ask("OpenAI API key (input hidden): ").strip().strip('"').strip("'")
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if not key:
            print("  nothing was entered")
            continue
        if any(ch.isspace() for ch in key):
            print(f"  {BAD} that has spaces in it; an API key has none")
            continue
        status, detail = verify(cfg, key)
        if status == "ok":
            print(f"  {OK} {detail}")
            return key
        if status == "rejected":
            print(f"  {BAD} {detail}")
            continue
        print(f"  {WARN} {detail}")
        # Storing a key that could not be checked is usually right: the key is probably fine and
        # the network is not, and storing it means the hotkeys and the icon still come up, so
        # there is something to fix the network *with*. Hence [Y/n] rather than [y/N].
        try:
            answer = confirm("  Store it anyway and sort the connection out after? [Y/n] ")
        except (EOFError, KeyboardInterrupt):
            return None
        return None if answer.strip().lower().startswith("n") else key
    return None


def run(
    cfg: Config,
    credentials,
    hotkeys,
    agent,
    *,
    replace: bool = False,
    start: bool = True,
    key: str | None = None,
    ask=getpass.getpass,
    confirm=input,
    verify=verify_key,
    extra_steps: Callable[[Config], None] | None = None,
    env_hint: str = "the keychain",
) -> int:
    print("tacheles setup\n")
    if transcribe.using_local(cfg):
        print(f"  {OK} the local backend is configured, so no OpenAI key is needed")
    elif network.using_managed_relay(cfg):
        print(f"  {OK} {network.MANAGED_RELAY_NOTICE}")
    elif env := os.environ.get("OPENAI_API_KEY"):
        print(f"  {OK} OPENAI_API_KEY is set in your environment and is used before any stored")
        print(f"    key, so nothing is stored. Unset it to use {env_hint} instead.")
        status, detail = verify(cfg, env)
        print(f"  {_MARK[status]} {detail}")
        if status == "rejected":
            return 1
    else:
        stored = None if (replace or key) else credentials.get_key()
        if stored:
            status, detail = verify(cfg, stored)
            if status == "rejected":
                print(f"  {BAD} the stored key (…{stored[-4:]}) did not work: {detail}")
                stored = None
            else:
                mark = OK if status == "ok" else WARN
                print(f"  {mark} a key is stored in {credentials.LABEL} (…{stored[-4:]}): {detail}")
                print("    To replace it: tacheles setup --replace")
        if not stored:
            if key:
                status, detail = verify(cfg, key)
                print(f"  {_MARK[status]} {detail}")
                if status == "rejected":
                    return 1
            else:
                key = _ask_for_key(cfg, ask, confirm, verify)
                if key is None:
                    print("tacheles: no key stored; run `tacheles setup` again", file=sys.stderr)
                    return 1
            try:
                credentials.store_key(key)
            except credentials.CredentialError as exc:
                print(f"tacheles: {exc}", file=sys.stderr)
                return 1
            print(f"  {OK} stored in {credentials.LABEL}")

    print()
    for name, text in hotkeys.configured(cfg).items():
        print(f"  {hotkeys.describe(text):18s} {hotkeys.meaning(name)}")
    print("  (change them with `tacheles config edit`, under [hotkeys])")
    if extra_steps is not None:
        extra_steps(cfg)
    if not start:
        return 0
    print()
    return agent.run(cfg, foreground=False)
