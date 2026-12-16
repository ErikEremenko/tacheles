"""`tacheles update` and `tacheles restart`.

Erik asked for update three times in one day and got a hand-written .cmd file each time. The
things worth testing are therefore the two that make a shim unnecessary: that the install kind is
worked out rather than remembered, and that finding the newest version does not depend on an
endpoint a corporate NAT will have already exhausted.
"""

from __future__ import annotations

import ctypes
import errno
import gzip
import io
import os
import platform
import ssl
import subprocess
import sys
import tarfile
from http.client import IncompleteRead
from pathlib import Path
from types import SimpleNamespace

import pytest

from tacheles import update
from tacheles.config import Config

# --------------------------------------------------------------------------- which install


def test_a_frozen_build_is_recognised(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        sys, "executable", r"C:\Users\x\AppData\Local\Programs\Tacheles\tacheles.exe"
    )
    assert update.detect().kind == update.FROZEN


def test_a_pipx_install_is_recognised(monkeypatch):
    monkeypatch.setattr(
        update, "__file__", "/home/x/.local/pipx/venvs/tacheles/lib/tacheles/update.py"
    )
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert update.detect().kind == update.PIPX


def test_an_ordinary_pip_install_is_the_default(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert update.detect().kind == update.PIP


def test_nothing_is_remembered_so_an_existing_install_works(monkeypatch):
    """The reason detection beats a recorded mode: today every install predates the record."""
    monkeypatch.delattr(sys, "frozen", raising=False)
    install = update.detect()
    assert install.kind in (update.PIP, update.PIPX)
    assert install.describes


# --------------------------------------------------------------------------- which version


class FakeResponse:
    def __init__(self, url):
        self._url = url

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_the_version_comes_from_the_redirect_not_the_api(monkeypatch):
    """api.github.com allows 60 unauthenticated requests an hour per IP, shared by everyone
    behind a corporate NAT — so an update check is exactly what finds it already spent."""
    asked = []

    def fake_open(url, timeout=0):
        asked.append(url)
        return FakeResponse("https://github.com/ErikEremenko/tacheles/releases/tag/v0.4.1")

    monkeypatch.setattr(
        update.urllib.request,
        "build_opener",
        lambda *a: type("O", (), {"open": staticmethod(fake_open)})(),
    )
    assert update.latest_version() == "0.4.1"
    assert asked and "api.github.com" not in asked[0]
    assert asked[0].endswith("/releases/latest")


def test_a_redirect_without_a_tag_is_not_guessed_at(monkeypatch):
    monkeypatch.setattr(
        update.urllib.request,
        "build_opener",
        lambda *a: type(
            "O",
            (),
            {
                "open": staticmethod(
                    lambda u, timeout=0: FakeResponse("https://github.com/x/y/releases")
                )
            },
        )(),
    )
    assert update.latest_version() is None


def test_a_network_failure_returns_none_rather_than_raising(monkeypatch):
    def boom(url, timeout=0):
        raise OSError("no route to host")

    monkeypatch.setattr(
        update.urllib.request,
        "build_opener",
        lambda *a: type("O", (), {"open": staticmethod(boom)})(),
    )
    assert update.latest_version() is None


@pytest.mark.parametrize(
    ("candidate", "current", "newer"),
    [
        ("0.3.6", "0.3.5", True),
        ("0.4.0", "0.3.5", True),
        ("1.0.0", "0.9.9", True),
        ("0.3.5", "0.3.5", False),
        ("0.3.4", "0.3.5", False),
        ("0.10.0", "0.9.0", True),  # not a string comparison
        ("0.3.6rc1", "0.3.5", True),
        ("0.3.6", "0.3.6rc1", True),  # a release beats its own pre-release
        ("0.3.6rc1", "0.3.6", False),
    ],
)
def test_version_comparison(candidate, current, newer):
    assert update.is_newer(candidate, current) is newer


# --------------------------------------------------------------------------- doing it


def test_pip_upgrades_from_the_tag(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    argv = update.upgrade_command(update.Install(update.PIP, sys.executable), "0.4.0")
    assert argv[:4] == [sys.executable, "-m", "pip", "install"]
    assert argv[-1].endswith("@v0.4.0")
    assert "--upgrade" in argv


def test_pipx_uses_pipx(monkeypatch):
    argv = update.upgrade_command(update.Install(update.PIPX, sys.executable), "0.4.0")
    assert argv == ["pipx", "upgrade", "tacheles"]


def test_user_is_not_passed_inside_a_virtualenv(monkeypatch):
    """pip refuses --user in a venv, where it is also pointless."""
    monkeypatch.setattr(sys, "prefix", "/venv")
    monkeypatch.setattr(sys, "base_prefix", "/usr")
    assert "--user" not in update.upgrade_command(update.Install(update.PIP, "py"), "0.4.0")
    monkeypatch.setattr(sys, "base_prefix", "/venv")
    assert "--user" in update.upgrade_command(update.Install(update.PIP, "py"), "0.4.0")


def test_up_to_date_does_nothing_and_says_so(monkeypatch, capsys):
    monkeypatch.setattr(update, "latest_release", lambda **_: update.Release(update.__version__))
    ran = []
    monkeypatch.setattr(update, "_run", lambda argv, timeout=0: ran.append(argv) or (True, ""))
    assert update.run() == 0
    assert ran == []
    assert "already up to date" in capsys.readouterr().out


def test_an_unknown_newest_version_is_reported_not_assumed(monkeypatch, capsys):
    monkeypatch.setattr(update, "latest_release", lambda **_: None)
    assert update.run() == 1
    assert "could not find out" in capsys.readouterr().out


@pytest.fixture
def frozen_update(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    parent = tmp_path / "xdg_data_home" / "tacheles"
    app = parent / "app"
    (app / "_internal").mkdir(parents=True)
    (app / "tacheles").write_text("old executable")
    (app / "tacheles").chmod(0o755)
    (app / "_internal" / "library").write_text("old library")
    (parent / "settings.toml").write_text("keep me")
    launcher = Path.home() / ".local/bin/tacheles"
    launcher.parent.mkdir(parents=True)
    launcher.symlink_to(app / "tacheles")
    staging = tmp_path / "release"
    (staging / "_internal").mkdir(parents=True)
    (staging / "tacheles").write_text("new executable")
    (staging / "_internal" / "library").write_text("new library")
    archive = tmp_path / "release.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        bundle.add(staging, arcname=".")

    monkeypatch.setattr(update, "detect", lambda: update.Install(update.FROZEN, str(launcher)))
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    return app, archive


@pytest.fixture
def frozen_release(monkeypatch):
    monkeypatch.setattr(update, "latest_release", lambda **_: update.Release("v99.0.0"))


def test_frozen_install_refuses_an_unverified_release_lookup(monkeypatch, capsys):
    cfg = Config({"network": {"verify_tls": False}}, None)
    install = update.Install(update.FROZEN, "tacheles")
    monkeypatch.setattr(update, "detect", lambda: install)
    monkeypatch.setattr(
        update,
        "_update_frozen",
        lambda *args: pytest.fail("the lookup must not trigger an install"),
    )

    def build_opener(*handlers):
        context = next(
            h._context for h in handlers if isinstance(h, update.urllib.request.HTTPSHandler)
        )

        def open_release(url, timeout):
            assert url == update.LATEST_URL
            assert context.verify_mode == ssl.CERT_REQUIRED
            assert context.check_hostname
            raise ssl.SSLCertVerificationError("test certificate could not be verified")

        return SimpleNamespace(open=open_release)

    monkeypatch.setattr(update.urllib.request, "build_opener", build_opener)
    assert update.run(cfg=cfg) == 1
    assert "certificate could not be verified" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX bundle replacement")
@pytest.mark.parametrize("legacy", [False, True])
def test_a_frozen_build_is_replaced_and_restarted(frozen_update, monkeypatch, capsys, legacy):
    app, archive = frozen_update
    launcher = Path.home() / ".local/bin/tacheles"
    if legacy:
        (app / "_internal" / "library").unlink()
        (app / "_internal").rmdir()
    else:
        (app / "LICENSE").write_text("bundled licence")
    downloaded = []
    restarted = []
    ca_bundle = app.parent / "corp-root.pem"
    ca_bundle.touch()
    cfg = Config(
        {
            "network": {
                "proxy": "http://proxy.example.com:8080",
                "verify_tls": False,
                "ca_bundle": str(ca_bundle),
            }
        },
        app.parent / "settings.toml",
    )
    assert update.tls_context(cfg).verify_mode == ssl.CERT_NONE

    def verified_context(*, cafile=None):
        assert cafile == str(ca_bundle)
        return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

    def download(url, timeout):
        downloaded.append(url)
        if legacy:
            if url.endswith(".tar.gz"):
                raise update.urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return io.BytesIO(b"new executable")
        return archive.open("rb")

    def opener(*handlers):
        if not any(isinstance(h, update._HTTPSRedirect) for h in handlers):
            return SimpleNamespace(
                open=lambda url, timeout: FakeResponse(
                    f"https://github.com/{update.REPO}/releases/tag/99.0.0"
                )
            )
        https = next(h for h in handlers if isinstance(h, update.urllib.request.HTTPSHandler))
        assert https._context.verify_mode == ssl.CERT_REQUIRED
        assert https._context.check_hostname
        assert any(
            getattr(h, "proxies", {}).get("https") == cfg.data["network"]["proxy"] for h in handlers
        )
        return type("Opener", (), {"open": staticmethod(download)})()

    def run_binary(argv, **kwargs):
        assert kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
        if argv[1:] == ["--version"]:
            binary = Path(argv[0])
            assert binary != app / "tacheles"
            assert binary.read_text() == "new executable"
            assert (app / "tacheles").read_text() == "old executable"
            assert kwargs["timeout"] == update.TIMEOUT
            return True, "tacheles 99.0.0"
        restarted.append(argv)
        assert (app / "tacheles").read_text() == "new executable"
        if not legacy:
            assert (app / "_internal" / "library").read_text() == "new library"
        return True, "restarted"

    monkeypatch.setattr(ssl, "create_default_context", verified_context)
    monkeypatch.setattr(update.urllib.request, "build_opener", opener)
    monkeypatch.setattr(update, "_run", run_binary)
    if sys.platform != "darwin":

        def fake_swap(staged, installed):
            previous = installed.rename(staged.with_name("previous"))
            staged.rename(installed)
            previous.rename(staged)

        monkeypatch.setattr(update, "_replace_bundle", fake_swap)
    assert update.run(cfg=cfg) == 0
    asset = f"https://github.com/{update.REPO}/releases/download/99.0.0/tacheles-macos-arm64"
    expected_downloads = [f"{asset}.tar.gz"]
    if legacy:
        expected_downloads.append(asset)
    assert downloaded == expected_downloads
    assert (app.parent / "settings.toml").read_text() == "keep me"
    assert launcher.is_symlink() and launcher.resolve() == app / "tacheles"
    assert restarted == [[str(launcher), "--config", str(cfg.source_path), "restart"]]
    assert "installed 99.0.0" in capsys.readouterr().out


def test_executable_download_rejects_an_http_redirect():
    opener = update._release_opener(None, require_verification=True)
    redirects = next(
        h for h in opener.handlers if isinstance(h, update.urllib.request.HTTPRedirectHandler)
    )
    request = update.urllib.request.Request(update.DOWNLOAD_URL)
    with pytest.raises(OSError, match="redirected away from verified HTTPS"):
        redirects.redirect_request(request, None, 302, "Found", {}, "http://example.com/asset")


@pytest.mark.skipif(sys.platform == "win32", reason="exercises the POSIX agent lock")
@pytest.mark.parametrize(
    ("restart_after", "stoppable", "events"),
    [
        (False, True, []),
        (True, False, ["stop"]),
        (True, True, ["stop", "swap", "restart"]),
    ],
)
def test_frozen_update_waits_for_the_running_agent_to_stop(
    frozen_update, frozen_release, monkeypatch, capsys, restart_after, stoppable, events
):
    import fcntl

    from tacheles.macos import agent

    app, archive = frozen_update
    launcher = Path.home() / ".local/bin/tacheles"
    happened = []

    def stop_running_agent(platform_agent):
        assert platform_agent is agent and agent.is_running()
        assert launcher.read_text() == "old executable"
        happened.append("stop")
        if stoppable:
            fcntl.flock(running_agent, fcntl.LOCK_UN)
        return stoppable

    def exchange(staged, installed):
        assert happened == ["stop"]
        assert staged.joinpath("tacheles").read_text() == "new executable"
        with agent.lock_path().open("a+") as contender, pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        happened.append("swap")

    def run_binary(argv, **kwargs):
        if argv[1:] == ["--version"]:
            return True, "tacheles 99.0.0"
        happened.append("restart")
        return True, "restarted"

    monkeypatch.setattr(
        update.urllib.request,
        "build_opener",
        lambda *_: SimpleNamespace(open=lambda *_a, **_kw: archive.open("rb")),
    )
    monkeypatch.setattr(update, "stop", stop_running_agent)
    monkeypatch.setattr(update, "_replace_bundle", exchange)
    monkeypatch.setattr(update, "_run", run_binary)
    with agent.lock_path().open("a+") as running_agent:
        fcntl.flock(running_agent, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = update.run(restart_after=restart_after)
        assert agent.is_running() == ("swap" not in events)

    assert happened == events
    out = capsys.readouterr().out
    if "swap" in events:
        assert result == 0 and "installed 99.0.0" in out
    else:
        assert result == 1 and "Update deferred" in out
        assert launcher.read_text() == "old executable"


@pytest.mark.skipif(sys.platform == "win32", reason="requires permission to create symlinks")
def test_both_restart_paths_keep_the_config_symlink(monkeypatch, tmp_path):
    from tacheles import host
    from tacheles.config import load_config

    work = tmp_path.resolve() / "project"
    work.mkdir()
    monkeypatch.chdir(work)
    old_target, new_target = work / "old.toml", work / "new.toml"
    old_target.write_text('[openai]\nmodel = "old"\n', encoding="utf-8")
    new_target.write_text('[openai]\nmodel = "new"\n', encoding="utf-8")
    config_path = work / "work.toml"
    config_path.symlink_to(old_target.name)
    cfg = load_config(Path("work.toml"))
    install = update.Install(update.FROZEN, "tacheles")
    monkeypatch.setattr(update, "detect", lambda: install)
    monkeypatch.setattr(update, "latest_release", lambda **_: update.Release("v99.0.0"))
    monkeypatch.setattr(update, "_install_frozen", lambda *a: True)
    restarted = []

    def restart(argv, **kwargs):
        restarted.append(argv)
        return True, "restarted"

    monkeypatch.setattr(update, "_run", restart)

    assert update.run(cfg=cfg) == 0
    assert restarted == [[install.executable, "--config", str(config_path), "restart"]]

    launched = []
    agent = SimpleNamespace(
        is_running=lambda: False, launch=lambda config: launched.append(config.source_path) or True
    )
    monkeypatch.setattr(host, "module", lambda name: agent if name == "agent" else None)
    assert update.restart(cfg)[0]
    assert launched == [config_path]

    config_path.unlink()
    config_path.symlink_to(new_target.name)
    assert load_config(Path(restarted[0][2])).get("openai", "model") == "new"
    assert load_config(launched[0]).get("openai", "model") == "new"


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX bundle detection")
@pytest.mark.parametrize("location", ["shared", "expected", "symlinked"])
def test_frozen_update_preserves_files_in_an_unrecognised_bundle(
    frozen_update, frozen_release, tmp_path, monkeypatch, capsys, location
):
    app, _ = frozen_update
    launcher = Path.home() / ".local/bin/tacheles"
    directory = app
    if location != "expected":
        directory = app.rename(tmp_path / "Downloads")
        if location == "symlinked":
            app.symlink_to(directory, target_is_directory=True)
        else:
            launcher.unlink()
            launcher.symlink_to(directory / "tacheles")
    unrelated = directory / "notes.txt"
    unrelated.write_text("keep me")

    monkeypatch.setattr(
        update.urllib.request, "build_opener", lambda *_: pytest.fail("use the installer instead")
    )
    assert update.run() == 0
    assert unrelated.read_text() == "keep me"
    assert (directory / "tacheles").read_text() == "old executable"
    out = capsys.readouterr().out
    assert "installer" in out and "layout" in out
    assert (
        f"curl -fsSL https://raw.githubusercontent.com/{update.REPO}/main/install.sh | bash" in out
    )


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX bundle replacement")
def test_a_failed_atomic_exchange_keeps_the_launcher_live_and_prints_the_installer(
    frozen_update, frozen_release, monkeypatch, capsys
):
    app, archive = frozen_update
    monkeypatch.setattr(
        update.urllib.request,
        "build_opener",
        lambda *_: type(
            "Opener", (), {"open": staticmethod(lambda *_a, **_kw: archive.open("rb"))}
        )(),
    )
    launcher = Path.home() / ".local/bin/tacheles"
    swaps = []

    def fail_exchange(src, dst, flags):
        assert Path(os.fsdecode(src)).parent.parent == app.parent
        assert Path(os.fsdecode(dst)) == app
        assert flags == 0x00000002
        assert launcher.read_text() == "old executable"
        swaps.append(dst)
        ctypes.set_errno(errno.EROFS)
        return -1

    def load_libc(name, *, use_errno):
        assert name is None and use_errno
        return SimpleNamespace(renamex_np=fail_exchange)

    monkeypatch.setattr(ctypes, "CDLL", load_libc)

    def version(argv, **kwargs):
        assert argv[1:] == ["--version"]
        return True, "tacheles 99.0.0"

    monkeypatch.setattr(update, "_run", version)
    assert update.run() == 0
    assert swaps == [os.fsencode(app)]
    assert launcher.read_text() == "old executable"
    assert not list(app.parent.glob(".tacheles-update-*"))
    out = capsys.readouterr().out
    assert os.strerror(errno.EROFS) in out
    assert (
        f"curl -fsSL https://raw.githubusercontent.com/{update.REPO}/main/install.sh | bash" in out
    )


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX bundle replacement")
@pytest.mark.parametrize("error", [IncompleteRead(b"partial chunk"), ConnectionResetError()])
def test_an_interrupted_download_prints_the_installer(
    frozen_update, frozen_release, monkeypatch, capsys, error
):
    app, _ = frozen_update

    class InterruptedResponse(io.BytesIO):
        def read(self, size):
            if self.tell():
                raise error
            return super().read(size)

    monkeypatch.setattr(
        update.urllib.request,
        "build_opener",
        lambda *_: SimpleNamespace(open=lambda *a, **kw: InterruptedResponse(b"first chunk")),
    )
    monkeypatch.setattr(update, "_run", lambda *a, **kw: pytest.fail("the update did not install"))
    assert update.run() == 0
    assert (app / "tacheles").read_text() == "old executable"
    assert list(app.parent.glob(".tacheles-update-*")) == []
    out, err = capsys.readouterr()
    assert "the download of tacheles-macos-arm64.tar.gz was interrupted" in out
    assert "install.sh | bash" in out
    assert "Traceback" not in out + err


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX bundle replacement")
@pytest.mark.parametrize("failure", ["invalid executable", "wrong version", "timeout"])
def test_frozen_update_preserves_the_build_when_the_staged_version_check_fails(
    frozen_update, frozen_release, monkeypatch, capsys, failure
):
    app, archive = frozen_update
    monkeypatch.setattr(
        update.urllib.request,
        "build_opener",
        lambda *_: SimpleNamespace(open=lambda *a, **kw: archive.open("rb")),
    )

    def run_binary(argv, *, timeout, **kwargs):
        binary = Path(argv[0])
        assert argv[1:] == ["--version"]
        assert binary.read_text() == "new executable"
        assert (app / "tacheles").read_text() == "old executable"
        if failure == "invalid executable":
            raise OSError("exec format error")
        if failure == "timeout":
            raise subprocess.TimeoutExpired(argv, timeout)
        return subprocess.CompletedProcess(argv, 0, stdout=b"tacheles 98.0.0\n", stderr=b"")

    monkeypatch.setattr(update.subprocess, "run", run_binary)
    assert update.run() == 0
    assert (app / "tacheles").read_text() == "old executable"
    assert (app / "_internal" / "library").read_text() == "old library"
    assert list(app.parent.glob(".tacheles-update-*")) == []
    out = capsys.readouterr().out
    assert "staged executable did not report the expected version 99.0.0" in out
    assert "install.sh | bash" in out


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX bundle replacement")
@pytest.mark.parametrize(
    "archive_data",
    [
        b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff\x07",  # Valid gzip header, invalid deflate block.
        gzip.compress(b"not a tar archive"),
    ],
    ids=["corrupt-gzip", "invalid-tar"],
)
def test_a_corrupt_release_archive_prints_the_installer(
    frozen_update, frozen_release, monkeypatch, capsys, archive_data
):
    app, _ = frozen_update
    monkeypatch.setattr(
        update.urllib.request,
        "build_opener",
        lambda *_: SimpleNamespace(open=lambda *a, **kw: io.BytesIO(archive_data)),
    )
    monkeypatch.setattr(update, "_run", lambda *a, **kw: pytest.fail("the archive did not unpack"))
    assert update.run() == 0
    assert (app / "tacheles").read_text() == "old executable"
    assert list(app.parent.glob(".tacheles-update-*")) == []
    out, err = capsys.readouterr()
    assert "install.sh | bash" in out
    assert "Traceback" not in out + err


@pytest.mark.parametrize(
    ("system", "reason", "installer"),
    [
        ("Windows", "running executable", "install.ps1 | iex"),
        ("Linux", "only available on macOS (Linux)", "install.sh | bash"),
        ("FreeBSD", "only available on macOS (FreeBSD)", "install.sh | bash"),
    ],
)
def test_unsupported_frozen_build_prints_the_installer(
    monkeypatch, capsys, system, reason, installer
):
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(update, "detect", lambda: update.Install(update.FROZEN, "tacheles"))
    monkeypatch.setattr(update, "latest_release", lambda **_: update.Release("v99.0.0"))
    monkeypatch.setattr(
        update.urllib.request, "build_opener", lambda *_: pytest.fail("use the installer instead")
    )
    assert update.run() == 0
    out = capsys.readouterr().out
    assert reason in out
    assert f"https://raw.githubusercontent.com/{update.REPO}/main/{installer}" in out


def test_a_failed_upgrade_says_what_to_run_by_hand(monkeypatch, capsys):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(update, "latest_release", lambda **_: update.Release("v99.0.0"))
    monkeypatch.setattr(update, "_run", lambda argv, timeout=0: (False, "pip exploded"))
    assert update.run(restart_after=False) == 1
    captured = capsys.readouterr()
    assert "pip exploded" in captured.err
    assert "by hand" in captured.err


def test_restart_where_there_is_no_background_app_explains_itself(monkeypatch):
    """Linux has no agent to restart. Both platform flags are cleared because on a real Windows
    or macOS runner there genuinely is one — naming a test after a platform is not the same as
    putting it on that platform, which is how this failed in CI the first time."""
    from tacheles import macos, windows

    monkeypatch.setattr(windows, "ACTIVE", False)
    monkeypatch.setattr(macos, "ACTIVE", False)
    worked, why = update.restart()
    assert worked is False
    assert "GNOME" in why


def test_restart_stops_and_starts_the_agent_where_there_is_one(monkeypatch):
    """And the other half, which no test covered: the path a Windows or macOS user takes."""
    from tacheles import host

    calls = []

    class FakeAgent:
        @staticmethod
        def is_running():
            return True

        @staticmethod
        def launch(cfg):
            calls.append("launch")
            return True

    monkeypatch.setattr(host, "module", lambda name: FakeAgent if name == "agent" else None)
    monkeypatch.setattr(update, "stop", lambda agent, timeout=10.0: calls.append("stop") or True)

    worked, why = update.restart()
    assert worked is True
    assert calls == ["stop", "launch"], "it must stop before it starts"
    assert "restarted" in why


def test_restart_says_so_when_it_was_not_running(monkeypatch):
    from tacheles import host

    class FakeAgent:
        @staticmethod
        def is_running():
            return False

        @staticmethod
        def launch(cfg):
            return True

    monkeypatch.setattr(host, "module", lambda name: FakeAgent if name == "agent" else None)
    worked, why = update.restart()
    assert worked is True and "not running" in why


def test_restart_launches_the_agent_with_an_absolute_config_path(monkeypatch, tmp_path):
    from tacheles import host

    work = tmp_path.resolve() / "project"
    work.mkdir()
    monkeypatch.chdir(work)
    config_path = work / "work.toml"
    config_path.touch()
    launched = []
    agent = SimpleNamespace(
        is_running=lambda: False, launch=lambda cfg: launched.append(cfg) or True
    )
    monkeypatch.setattr(host, "module", lambda name: agent if name == "agent" else None)

    cfg = Config({}, Path("work.toml"))
    assert update.restart(cfg)[0]
    assert launched == [Config({}, config_path)]


def test_restart_reports_an_agent_that_will_not_stop(monkeypatch):
    from tacheles import host

    class FakeAgent:
        @staticmethod
        def is_running():
            return True

        @staticmethod
        def launch(cfg):
            raise AssertionError("must not start a second copy while the first is alive")

    monkeypatch.setattr(host, "module", lambda name: FakeAgent if name == "agent" else None)
    monkeypatch.setattr(update, "stop", lambda agent, timeout=10.0: False)
    worked, why = update.restart()
    assert worked is False and "would not stop" in why


# --------------------------------------------------------------------------- reaching github


def test_a_frozen_build_with_no_certificates_falls_back_to_certifi(monkeypatch):
    """The fix, with every source of host variance removed.

    The first version of this test asked the host a question and believed the answer. It passed on
    Fedora, whose default context reports no authorities at all, and failed on the Windows and
    Ubuntu runners, whose contexts are populated -- the third test today to depend on the machine
    it happened to run on. So both things the code consults are replaced here: the probe that asks
    whether a context can verify anything, and certifi's path.
    """
    import ssl

    asked: list = []
    monkeypatch.setattr(update, "_has_authorities", lambda ctx: asked.append(ctx) or False)
    monkeypatch.setattr(update, "_certifi_bundle", lambda: "/fake/certifi/cacert.pem")

    built: list = []

    def fake_context(cafile=None, **kwargs):
        built.append(cafile)
        return f"context(cafile={cafile})"

    monkeypatch.setattr(ssl, "create_default_context", fake_context)

    context = update.tls_context(None)
    assert asked, "the code never asked whether the context could verify anything"
    assert built == [None, "/fake/certifi/cacert.pem"], f"contexts built: {built}"
    assert context == "context(cafile=/fake/certifi/cacert.pem)"


def test_with_no_certifi_either_it_says_so_rather_than_pretending(monkeypatch, caplog):
    """A context that can verify nothing is still returned -- the caller reports the failure with
    the remedy attached, which is more use than this refusing to produce a context -- but it must
    not pass silently, because the symptom is indistinguishable from a blocked network."""
    import ssl

    monkeypatch.setattr(update, "_has_authorities", lambda ctx: False)
    monkeypatch.setattr(update, "_certifi_bundle", lambda: "")
    monkeypatch.setattr(ssl, "create_default_context", lambda cafile=None, **k: "bare")

    with caplog.at_level("WARNING"):
        assert update.tls_context(None) == "bare"
    assert any("no certificate authorities" in r.message for r in caplog.records)


def test_the_probe_reads_the_stores_own_count():
    """_has_authorities is what the test above replaces, so it needs checking on its own."""

    class Store:
        def __init__(self, n):
            self.n = n

        def cert_store_stats(self):
            return {"x509_ca": self.n}

    assert update._has_authorities(Store(142)) is True
    assert update._has_authorities(Store(0)) is False


def test_a_context_that_cannot_be_asked_is_left_alone():
    """Unknowable is not the same as empty. Overriding a store that may well be working would
    replace a corporate root with certifi, which is the opposite of helpful."""

    class Opaque:
        def cert_store_stats(self):
            raise RuntimeError("not available")

    assert update._has_authorities(Opaque()) is True


def test_a_machine_with_its_own_certificates_is_left_alone(monkeypatch):
    """Where the system store works, certifi must not quietly replace it: a corporate root that
    IT installed into the system store is exactly what an inspecting proxy needs."""
    import ssl

    calls: list = []

    def fake_default_context(cafile=None, **kwargs):
        calls.append(cafile)
        return "populated"

    monkeypatch.setattr(ssl, "create_default_context", fake_default_context)
    monkeypatch.setattr(update, "_has_authorities", lambda ctx: True)
    monkeypatch.setattr(
        update, "_certifi_bundle", lambda: pytest.fail("certifi replaced a working store")
    )
    assert update.tls_context(None) == "populated"
    assert calls == [None], f"the system store was overridden with {calls!r}"


def test_a_configured_ca_bundle_wins(monkeypatch, tmp_path):
    """On a machine behind an HTTPS-inspecting proxy it is the only bundle that can verify
    anything, and it is already how the API client is told."""
    import ssl

    from tacheles.config import Config

    bundle = tmp_path / "corp-root.pem"
    bundle.write_text("-----BEGIN CERTIFICATE-----\n", encoding="utf-8")
    calls: list = []
    monkeypatch.setattr(
        ssl, "create_default_context", lambda cafile=None, **k: calls.append(cafile)
    )

    cfg = Config({"network": {"ca_bundle": str(bundle), "verify_tls": True}}, None)
    update.tls_context(cfg)
    assert calls == [str(bundle)]


def test_the_configured_proxy_is_used_for_github_too(monkeypatch):
    """`tacheles network --set-proxy` has to apply to the updater as well. It did not, so on a
    machine that reaches the API only through a proxy the update check failed regardless."""
    from tacheles.config import Config

    cfg = Config({"network": {"proxy": "http://proxy.example.com:8080"}}, None)
    handler = update._proxy_handler(cfg)
    assert handler is not None
    assert handler.proxies["https"] == "http://proxy.example.com:8080"


def test_no_configured_proxy_leaves_the_environment_to_urllib():
    from tacheles.config import Config

    assert update._proxy_handler(Config({"network": {}}, None)) is None


# --------------------------------------------------------------------------- saying what failed


def test_a_certificate_failure_names_itself_and_the_remedy():
    """ "That is usually the network" is true of a blocked port, an expired certificate and a typo
    alike, and tells nobody which to go and fix."""
    import ssl
    import urllib.error

    inner = ssl.SSLCertVerificationError(
        "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer "
        "certificate"
    )
    explained = update._explain(urllib.error.URLError(inner))
    assert "certificate could not be verified" in explained
    assert "unable to get local issuer certificate" in explained
    assert "--set-ca" in explained, "the remedy is not named"


def test_a_dns_failure_is_not_blamed_on_a_firewall():
    import socket
    import urllib.error

    explained = update._explain(
        urllib.error.URLError(socket.gaierror(-2, "Name or service not known"))
    )
    assert "could not be resolved" in explained
    assert "DNS rather than a firewall" in explained


def test_a_timeout_suggests_a_proxy():
    import urllib.error

    explained = update._explain(urllib.error.URLError(TimeoutError("timed out")))
    assert "--set-proxy" in explained


def test_an_http_error_reports_its_status():
    import urllib.error

    explained = update._explain(
        urllib.error.HTTPError("https://example.com", 403, "Forbidden", {}, None)
    )
    assert "403" in explained and "Forbidden" in explained


def test_an_unrecognised_failure_still_names_its_class():
    """Better a class name than a shrug: it is something to search for."""
    assert "RuntimeError" in update._explain(RuntimeError("something odd"))


def test_the_reason_reaches_the_user(monkeypatch, capsys):
    """The reason has to come out of the release lookup and into the output."""
    import urllib.error

    def refuse(*_args, **kwargs):
        if (reason := kwargs.get("reason")) is not None:
            reason.append(update._explain(urllib.error.URLError(ConnectionRefusedError("nope"))))
        return None

    monkeypatch.setattr(update, "latest_release", refuse)
    assert update.run(check_only=True) == 1
    out = capsys.readouterr().out
    assert "could not find out" in out
    assert "refused" in out
    assert "usually the network" not in out, "the old unhelpful line is still being printed"
