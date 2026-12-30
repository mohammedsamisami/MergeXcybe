"""Installer hardening: the failures seen on real hardware, reproduced and pinned.

* ``git clone`` exit 128 ("destination path ... already exists and is not an empty directory")
  on every re-run                                        -> git-sync is clone-or-update
* hundreds of "X requires Y but you have Z" pip conflicts -> one virtualenv per Python tool
* ``NO_PUBKEY`` from a Kismet key URL that returned a 404 page -> apt-repo verifies the key,
  probes the repository on its own and rolls back
* "cloned from source" notes printed after a failed/stopped install, and on tools that were
  never cloned

Everything here runs the real code: real git repositories (local, over ``file://``), real
virtualenvs, a real hand-built wheel, and a real (fake-binary) ``apt-get`` on PATH. Only core
modules are imported, so none of this needs Textual.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from mergexcybe.core import helpers
from mergexcybe.core import installer
from mergexcybe.core.installer import (
    OUTCOME_ALREADY_CLONED, OUTCOME_ALREADY_INSTALLED, OUTCOME_CLONED, OUTCOME_FAILED, OUTCOME_INSTALLED,
    OUTCOME_NEEDS_ROOT, OUTCOME_NO_METHOD, OUTCOME_UNVERIFIED, STATE_CLONED, STATE_INSTALLED, STATE_MISSING,
    _primary_executable, classify_failure, describe_install, install_state, install_tool_async,
    install_tool_outcome_async, installed_tools, is_source_only, looks_like_error, missing_runtime,
    requires_root, resolve_install_argv, source_checkout, summarize_outcomes, write_install_report,
)
from mergexcybe.core.manifest import ToolEntry, load_manifest

REPO_ROOT = Path(__file__).resolve().parent.parent


def run(coro):
    return asyncio.run(coro)


# ----------------------------------------------------------------------------- fixtures
def make_repo(tmp_path: Path, name: str = "upstream") -> tuple[Path, str]:
    """A real local git repository with one commit; returns (path, file:// URL)."""
    repo = tmp_path / name
    repo.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "README.md").write_text("one\n")
    subprocess.run([*git, "-C", str(repo), "add", "."], check=True)
    subprocess.run([*git, "-C", str(repo), "commit", "-q", "-m", "one"], check=True)
    return repo, f"file://{repo}"


def add_commit(repo: Path, text: str) -> None:
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    (repo / "README.md").write_text(text)
    subprocess.run([*git, "-C", str(repo), "commit", "-q", "-am", text.strip()], check=True)


def build_wheel(directory: Path, dist: str = "demo_tool", script: str = "demo-tool") -> Path:
    """A tiny but genuine wheel, so pip installs it offline and generates a console script."""
    version = "1.0"
    info = f"{dist}-{version}.dist-info"
    files = {
        f"{dist}/__init__.py": f"def main():\n    print('{script} ran')\n",
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {dist.replace('_', '-')}\nVersion: {version}\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{info}/entry_points.txt": f"[console_scripts]\n{script} = {dist}:main\n",
    }
    record = []
    for path, text in files.items():
        data = text.encode()
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append(f"{path},sha256={digest},{len(data)}")
    record.append(f"{info}/RECORD,,")
    files[f"{info}/RECORD"] = "\n".join(record) + "\n"
    wheel = directory / f"{dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        for path, text in files.items():
            zf.writestr(path, text)
    return wheel


GOOD_BINARY_KEY = b"\x99" + b"k" * 120
GOOD_ARMORED_KEY = b"-----BEGIN PGP PUBLIC KEY BLOCK-----\n\nabcdef\n-----END PGP PUBLIC KEY BLOCK-----\n"
HTML_404 = b"<!DOCTYPE html><html><body><h1>404 Not Found</h1></body></html>"
REPO_LINE = "deb [signed-by={keyring}] https://repo.example.invalid/apt/{codename} {codename} main"


@pytest.fixture
def apt_lab(tmp_path, monkeypatch):
    """Redirects apt's keyring/sources dirs to temp dirs and puts a recording fake apt-get on PATH."""
    keyrings, sources, bindir = tmp_path / "keyrings", tmp_path / "sources", tmp_path / "fakebin"
    for d in (keyrings, sources, bindir):
        d.mkdir()
    log = tmp_path / "apt.log"
    fake = bindir / "apt-get"
    fake.write_text(
        "#!/bin/sh\n"
        'echo "apt-get $*" >> "$FAKE_APT_LOG"\n'
        'case "$1" in\n'
        "  update)\n"
        '    if [ -n "$FAKE_APT_UPDATE_FAIL" ]; then\n'
        '      echo "W: GPG error: https://repo.example.invalid noble InRelease: The following signatures '
        "couldn't be verified because the public key is not available: NO_PUBKEY 5345B8BF43403B93\" >&2\n"
        "      exit 100\n"
        "    fi\n"
        '    echo "Hit:1 https://repo.example.invalid noble InRelease" ;;\n'
        '  install) echo "installing $3" ;;\n'
        "esac\n"
        "exit 0\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("MERGEXCYBE_KEYRING_DIR", str(keyrings))
    monkeypatch.setenv("MERGEXCYBE_APT_SOURCES_DIR", str(sources))
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_APT_LOG", str(log))
    monkeypatch.delenv("FAKE_APT_UPDATE_FAIL", raising=False)

    class Lab:
        pass

    lab = Lab()
    lab.keyrings, lab.sources, lab.log = keyrings, sources, log
    lab.calls = lambda: log.read_text().splitlines() if log.exists() else []
    lab.key_url = lambda data, name="key": _write_key(tmp_path, name, data)
    return lab


def _write_key(tmp_path: Path, name: str, data: bytes) -> str:
    path = tmp_path / name
    path.write_bytes(data)
    return f"file://{path}"


# ----------------------------------------------------------------------------- git-sync
def test_git_sync_clones_then_updates_instead_of_failing_with_128(tmp_path):
    upstream, url = make_repo(tmp_path)
    dest = tmp_path / "tools" / "demo"
    lines: list[str] = []
    assert helpers.git_sync(url, dest, out=lines.append) == 0
    assert (dest / "README.md").read_text() == "one\n"
    # THE bug: a second run used to die with "destination path already exists" (exit 128).
    lines.clear()
    assert helpers.git_sync(url, dest, out=lines.append) == 0
    assert any("already a checkout" in line for line in lines)
    # ...and it really does update an existing checkout
    add_commit(upstream, "two\n")
    assert helpers.git_sync(url, dest, out=lines.append) == 0
    assert (dest / "README.md").read_text() == "two\n"


def test_git_sync_failed_clone_leaves_no_destination_and_no_partial(tmp_path):
    dest = tmp_path / "tools" / "ghost"
    rc = helpers.git_sync(f"file://{tmp_path}/does-not-exist", dest, out=lambda _l: None)
    assert rc != 0
    assert not dest.exists()
    assert not list(dest.parent.glob(".ghost.partial-*"))


def test_git_sync_never_clobbers_a_directory_that_is_not_a_checkout(tmp_path):
    _, url = make_repo(tmp_path)
    dest = tmp_path / "tools" / "manual"
    dest.mkdir(parents=True)
    (dest / "my-notes.txt").write_text("hand-made install")
    lines: list[str] = []
    assert helpers.git_sync(url, dest, out=lines.append) == 0
    assert (dest / "my-notes.txt").read_text() == "hand-made install"
    assert not (dest / ".git").exists()
    assert any("not a git checkout" in line for line in lines)


def test_git_sync_replaces_an_empty_directory(tmp_path):
    _, url = make_repo(tmp_path)
    dest = tmp_path / "tools" / "empty"
    dest.mkdir(parents=True)
    assert helpers.git_sync(url, dest, out=lambda _l: None) == 0
    assert (dest / "README.md").exists() and (dest / ".git").exists()


def test_git_sync_sweeps_stale_partials_and_moves_a_broken_checkout_aside(tmp_path):
    _, url = make_repo(tmp_path)
    dest = tmp_path / "tools" / "demo"
    dest.parent.mkdir(parents=True)
    stale = dest.parent / ".demo.partial-999999999"       # a pid that cannot be alive
    stale.mkdir()
    (stale / "junk").write_text("x")
    (dest / ".git").mkdir(parents=True)                   # a .git with no HEAD: unreadable
    lines: list[str] = []
    assert helpers.git_sync(url, dest, out=lines.append) == 0
    assert not stale.exists()
    assert (dest / "README.md").exists()
    assert (dest.parent / "demo.broken").exists()         # moved aside, not deleted
    assert any("unreadable" in line for line in lines)


def test_git_sync_refuses_option_like_urls(tmp_path):
    assert helpers.git_sync("--upload-pack=touch /tmp/pwned", tmp_path / "x", out=lambda _l: None) == 2
    assert not (tmp_path / "x").exists()


# ----------------------------------------------------------------------------- pip-isolated
def test_pip_isolated_gives_each_tool_its_own_venv_and_links_its_scripts(tmp_path, monkeypatch):
    home, bindir = tmp_path / "home", tmp_path / "bin"
    monkeypatch.setenv("MERGEXCYBE_HOME", str(home))
    monkeypatch.setenv("MERGEXCYBE_BIN_DIR", str(bindir))
    wheel_a = build_wheel(tmp_path, "tool_a", "tool-a")
    wheel_b = build_wheel(tmp_path, "tool_b", "tool-b")
    lines: list[str] = []
    assert helpers.pip_isolated("tool-a", str(wheel_a), "tool-a", out=lines.append) == 0
    assert helpers.pip_isolated("tool-b", str(wheel_b), "tool-b", out=lines.append) == 0
    # separate environments, not one shared one
    assert (home / "pytools" / "tool-a" / "bin" / "tool-a").exists()
    assert not (home / "pytools" / "tool-a" / "bin" / "tool-b").exists()
    assert (home / "pytools" / "tool-b" / "bin" / "tool-b").exists()
    # console scripts are reachable from one PATH directory, and really run
    assert (bindir / "tool-a").is_symlink() and (bindir / "tool-b").is_symlink()
    out = subprocess.run([str(bindir / "tool-a")], capture_output=True, text=True)
    assert out.stdout.strip() == "tool-a ran"
    # the venv's own plumbing is not exported as if it were a tool
    assert not (bindir / "pip").exists() and not (bindir / "python").exists()
    assert not any("does not provide" in line for line in lines)
    # running it again is fine
    assert helpers.pip_isolated("tool-a", str(wheel_a), "tool-a", out=lines.append) == 0


def test_pip_isolated_never_overwrites_a_foreign_command(tmp_path, monkeypatch):
    home, bindir = tmp_path / "home", tmp_path / "bin"
    bindir.mkdir()
    monkeypatch.setenv("MERGEXCYBE_HOME", str(home))
    monkeypatch.setenv("MERGEXCYBE_BIN_DIR", str(bindir))
    (bindir / "tool-a").write_text("#!/bin/sh\necho mine\n")
    lines: list[str] = []
    assert helpers.pip_isolated("tool-a", str(build_wheel(tmp_path, "tool_a", "tool-a")), out=lines.append) == 0
    assert (bindir / "tool-a").read_text() == "#!/bin/sh\necho mine\n"
    assert any("not linking 'tool-a'" in line for line in lines)


def test_pip_isolated_reports_a_check_cmd_the_package_does_not_provide(tmp_path, monkeypatch):
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MERGEXCYBE_BIN_DIR", str(tmp_path / "bin"))
    lines: list[str] = []
    assert helpers.pip_isolated("tool-a", str(build_wheel(tmp_path, "tool_a", "tool-a")), "nonexistent-cmd",
                                out=lines.append) == 0
    note = " ".join(lines)
    assert "does not provide a 'nonexistent-cmd' command" in note and "tool-a" in note


def test_pip_isolated_failed_install_leaves_no_empty_environment(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("MERGEXCYBE_HOME", str(home))
    monkeypatch.setenv("MERGEXCYBE_BIN_DIR", str(tmp_path / "bin"))
    rc = helpers.pip_isolated("broken", str(tmp_path / "no-such-package.whl"), out=lambda _l: None)
    assert rc != 0
    assert not (home / "pytools" / "broken").exists()


def test_pip_isolated_interrupted_install_leaves_no_half_built_environment(tmp_path, monkeypatch):
    """STOP during a fresh install: the new venv is removed, so the next run starts clean."""
    home = tmp_path / "home"
    monkeypatch.setenv("MERGEXCYBE_HOME", str(home))
    monkeypatch.setenv("MERGEXCYBE_BIN_DIR", str(tmp_path / "bin"))
    real_run = subprocess.run

    def interrupted(args, *a, **k):
        if "pip" in list(args)[:3]:                     # [<venv python>, "-m", "pip", "install", ...]
            raise SystemExit(143)                       # what the SIGTERM handler raises
        return real_run(args, *a, **k)

    monkeypatch.setattr(helpers.subprocess, "run", interrupted)
    with pytest.raises(SystemExit):
        helpers.pip_isolated("tool-a", str(build_wheel(tmp_path, "tool_a", "tool-a")), out=lambda _l: None)
    assert not (home / "pytools" / "tool-a").exists()


def test_pip_isolated_refuses_option_like_requirements(tmp_path, monkeypatch):
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path / "home"))
    assert helpers.pip_isolated("x", "--index-url=https://evil.invalid", out=lambda _l: None) == 2
    assert not (tmp_path / "home" / "pytools").exists()


# ----------------------------------------------------------------------------- apt-repo
def test_classify_key_accepts_keys_and_rejects_what_a_wrong_url_returns():
    assert helpers.classify_key(GOOD_ARMORED_KEY) == "asc"
    assert helpers.classify_key(GOOD_BINARY_KEY) == "gpg"
    assert helpers.classify_key(HTML_404) is None
    assert helpers.classify_key(b"") is None


def test_apt_repo_rejects_a_404_page_and_changes_nothing(apt_lab):
    """The Kismet bug: a wrong key URL returns HTML; the old one-liner wrote an EMPTY keyring."""
    lines: list[str] = []
    rc = helpers.apt_repo("kismet", apt_lab.key_url(HTML_404), REPO_LINE, "kismet", codename="noble",
                          require_root=False, out=lines.append)
    assert rc == 1
    assert not list(apt_lab.keyrings.iterdir()) and not list(apt_lab.sources.iterdir())
    assert apt_lab.calls() == []                       # apt was never even asked to update
    assert any("not an OpenPGP key" in line for line in lines)


def test_apt_repo_unreachable_key_url_changes_nothing(apt_lab, tmp_path):
    rc = helpers.apt_repo("kismet", f"file://{tmp_path}/no-such-key", REPO_LINE, "kismet", codename="noble",
                          require_root=False, out=lambda _l: None)
    assert rc == 1 and not list(apt_lab.sources.iterdir())


def test_apt_repo_good_key_writes_pinned_source_probes_it_alone_then_installs(apt_lab):
    rc = helpers.apt_repo("kismet", apt_lab.key_url(GOOD_ARMORED_KEY), REPO_LINE, "kismet", codename="noble",
                          require_root=False, out=lambda _l: None)
    assert rc == 0
    keyring = apt_lab.keyrings / "kismet.asc"
    assert keyring.read_bytes() == GOOD_ARMORED_KEY
    text = (apt_lab.sources / "kismet.list").read_text()
    assert helpers.MANAGED_MARKER in text
    assert f"[signed-by={keyring}]" in text and "apt/noble noble main" in text       # {keyring}/{codename} filled in
    update, install = apt_lab.calls()
    assert update.startswith("apt-get update") and f"Dir::Etc::sourcelist={apt_lab.sources / 'kismet.list'}" in update
    assert "Dir::Etc::sourceparts=-" in update          # only this repo: others' errors cannot interfere
    assert install == "apt-get install -y kismet"


def test_apt_repo_rolls_back_when_apt_cannot_verify_the_repository(apt_lab, monkeypatch):
    monkeypatch.setenv("FAKE_APT_UPDATE_FAIL", "1")
    lines: list[str] = []
    rc = helpers.apt_repo("kismet", apt_lab.key_url(GOOD_BINARY_KEY), REPO_LINE, "kismet", codename="noble",
                          require_root=False, out=lines.append)
    assert rc == 1
    # nothing left behind to poison every later `apt-get update` with NO_PUBKEY
    assert not list(apt_lab.keyrings.iterdir()) and not list(apt_lab.sources.iterdir())
    assert all(not call.startswith("apt-get install") for call in apt_lab.calls())
    assert any("NOT left enabled" in line for line in lines)


def test_apt_repo_rollback_restores_a_previously_working_source(apt_lab, monkeypatch):
    previous = b"deb [signed-by=/old/key.gpg] https://old.example.invalid stable main\n"
    (apt_lab.sources / "kismet.list").write_bytes(previous)
    monkeypatch.setenv("FAKE_APT_UPDATE_FAIL", "1")
    rc = helpers.apt_repo("kismet", apt_lab.key_url(GOOD_ARMORED_KEY), REPO_LINE, "kismet", codename="noble",
                          require_root=False, out=lambda _l: None)
    assert rc == 1
    assert (apt_lab.sources / "kismet.list").read_bytes() == previous


def test_apt_repo_refuses_an_unpinned_repository_line(apt_lab):
    rc = helpers.apt_repo("x", apt_lab.key_url(GOOD_ARMORED_KEY), "deb https://r.example.invalid stable main", "x",
                          codename="noble", require_root=False, out=lambda _l: None)
    assert rc == 2 and not list(apt_lab.sources.iterdir())


def test_apt_repo_needs_root_unless_told_otherwise(apt_lab, monkeypatch):
    monkeypatch.setattr(helpers.os, "geteuid", lambda: 1000)
    lines: list[str] = []
    assert helpers.apt_repo("x", apt_lab.key_url(GOOD_ARMORED_KEY), REPO_LINE, "x", codename="noble",
                            out=lines.append) == 1
    assert any("needs root" in line for line in lines) and not list(apt_lab.sources.iterdir())


def test_repair_removes_broken_managed_sources_and_nothing_else(apt_lab):
    kr = apt_lab.keyrings
    # what the old installer left behind: kismet.list (no marker) pointing at an EMPTY keyring
    (kr / "kismet-release.gpg").write_bytes(b"")
    (apt_lab.sources / "kismet.list").write_text(f"deb [signed-by={kr / 'kismet-release.gpg'}] https://k.example.invalid noble main\n")
    # a managed source whose keyring vanished
    (apt_lab.sources / "gone.list").write_text(f"{helpers.MANAGED_MARKER}\ndeb [signed-by={kr / 'gone.asc'}] https://g.example.invalid x main\n")
    # a healthy managed source (not probed here) and somebody else's source: both must survive
    (kr / "ok.asc").write_bytes(GOOD_ARMORED_KEY)
    (apt_lab.sources / "ok.list").write_text(f"{helpers.MANAGED_MARKER}\ndeb [signed-by={kr / 'ok.asc'}] https://o.example.invalid x main\n")
    (apt_lab.sources / "docker.list").write_text("deb [signed-by=/missing/docker.gpg] https://download.docker.com/linux/ubuntu noble stable\n")
    lines: list[str] = []
    assert helpers.repair_apt_sources(probe=False, out=lines.append) == 0
    names = sorted(p.name for p in apt_lab.sources.iterdir())
    assert names == ["docker.list", "ok.list"]
    assert not (kr / "kismet-release.gpg").exists() and (kr / "ok.asc").exists()
    assert sum("removing apt source" in line for line in lines) == 2


def test_repair_probes_a_source_whose_keyring_looks_fine_but_apt_rejects(apt_lab, monkeypatch):
    kr = apt_lab.keyrings
    (kr / "wrongkey.gpg").write_bytes(GOOD_BINARY_KEY)
    (apt_lab.sources / "osquery.list").write_text(f"deb [signed-by={kr / 'wrongkey.gpg'}] https://o.example.invalid deb main\n")
    monkeypatch.setenv("FAKE_APT_UPDATE_FAIL", "1")
    assert helpers.repair_apt_sources(probe=True, out=lambda _l: None) == 0
    assert not (apt_lab.sources / "osquery.list").exists()


# ----------------------------------------------------------------------------- installer wiring
def mk(install: dict, name: str = "demo", check_cmd: str | None = None) -> ToolEntry:
    return ToolEntry(name, "c", "d", "", check_cmd or name, install)


def test_install_commands_route_through_the_helpers():
    git = resolve_install_argv(mk({"git": "https://github.com/o/r.git"}, "r"), "apt")
    assert git[1:4] == ["-m", "mergexcybe.core.helpers", "git-sync"] and git[4] == "https://github.com/o/r.git"
    assert git[5].endswith("/tools/r")
    pip = resolve_install_argv(mk({"pip": "demo-pkg"}, "demo", "demo-cmd"), "apt")
    assert pip[3:] == ["pip-isolated", "demo", "demo-pkg", "--check-cmd", "demo-cmd"]
    repo = {"apt_repo": {"key_url": "https://k/key", "repo": REPO_LINE, "package": "pkg"}}
    apt = resolve_install_argv(mk(repo, "kismet"), "apt")
    assert apt[3] == "apt-repo" and "--package" in apt and apt[apt.index("--package") + 1] == "pkg"
    # an apt repository is an apt-only method
    assert resolve_install_argv(mk(repo, "kismet"), "dnf") is None
    # a distro package still wins over the isolated pip install, as before
    assert resolve_install_argv(mk({"apt": "nmap", "pip": "x"}, "nmap"), "apt") == ["apt-get", "install", "-y", "nmap"]
    # an incomplete apt_repo spec is "no method", not a crash
    assert resolve_install_argv(mk({"apt_repo": {"key_url": "https://k/key"}}), "apt") is None


def test_describe_install_is_plain_english_not_a_wall_of_python_argv():
    git = describe_install(mk({"git": "https://github.com/o/r.git"}, "r"), "apt")
    assert git.startswith("git clone --depth 1 https://github.com/o/r.git ") and "mergexcybe.core.helpers" not in git
    pip = describe_install(mk({"pip": "demo-pkg"}), "apt")
    assert pip.startswith("pip install demo-pkg") and "own virtualenv" in pip and "mergexcybe.core.helpers" not in pip
    repo = {"apt_repo": {"key_url": "https://k/key", "repo": REPO_LINE, "package": "kismet"}}
    assert "signing key verified first" in describe_install(mk(repo, "kismet"), "apt")


def test_shipped_manifests_use_the_new_methods_correctly():
    tools = {t.name: t for t in load_manifest()}
    for name in ("kismet", "osquery"):
        spec = tools[name].install["apt_repo"]
        assert set(spec) == {"key_url", "repo", "package"} and "signed-by={keyring}" in spec["repo"]
        assert spec["key_url"].startswith("https://")
    # the broken path that returned a 404 page and produced the empty keyring
    assert "/Kismet/kismet-release.gpg.key" not in json.dumps(tools["kismet"].install)
    assert tools["kismet"].install["apt_repo"]["key_url"] == "https://www.kismetwireless.net/repos/kismet-release.gpg.key"
    assert tools["strix"].install == {"pip": "strix-agent"}                      # pipx is not installed by default
    assert tools["intelmq"].check_cmd == "intelmqctl"                            # `intelmq` is not a command it ships
    for tool in tools.values():
        for key in ("apt_repo",):
            if key in tool.install:
                assert tool.install[key]["package"]


def test_only_git_installed_tools_claim_to_be_cloned():
    """The note printed after `pip install intelmq` said it had been cloned from source."""
    for tool in load_manifest():
        if "cloned from source" in tool.safety_notes:
            assert tool.install.get("git") and not any(
                tool.install.get(m) for m in ("apt", "pip", "go", "cmd")), tool.name


def test_primary_executable_and_missing_runtime(monkeypatch, tmp_path):
    assert _primary_executable(["env", "GOBIN=/usr/local/bin", "go", "install", "x@latest"]) == "go"
    assert _primary_executable(["npm", "install", "-g", "x"]) == "npm"
    assert _primary_executable(["/bin/sh", "-c", "curl x | sh"]) == "sh"
    monkeypatch.setenv("PATH", str(tmp_path))                                    # nothing on PATH
    message = missing_runtime(["npm", "install", "-g", "retire"])
    assert message and "npm" in message and "apt install nodejs npm" in message
    assert missing_runtime(["/bin/sh", "-c", "curl x | sh"]) is None             # shell pipelines: not guessed at
    assert missing_runtime(["apt-get", "install", "-y", "nmap"]) is None


# ----------------------------------------------------------------------------- end to end
def test_reinstall_flow_end_to_end(tmp_path, monkeypatch):
    """Install, re-install, fail, stop: through the real async installer and the real helper process."""
    import mergexcybe.core.logger as lg
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "logs" / "m.db")
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PYTHONPATH", f"{REPO_ROOT}{os.pathsep}{os.environ.get('PYTHONPATH', '')}")
    _, url = make_repo(tmp_path)
    tool = ToolEntry("demo-src", "c", "d", "", "demo-src-bin", {"git": url},
                     safety_notes="No verified package for this tool; cloned from source - read its README.")
    lines: list[tuple[str, str]] = []
    cb = lambda s, t: lines.append((s, t))
    system = lambda: " | ".join(t for s, t in lines if s == "system")

    assert run(install_tool_async(tool, "apt", cb)) is True
    first = system()
    assert "installing demo-src" in first and "source checked out at" in first and "shown as CLONED" in first
    assert "cloned from source - read its README" in first                       # a note belongs after a real install
    assert (tmp_path / "home" / "tools" / "demo-src" / "README.md").exists()

    lines.clear()
    assert run(install_tool_async(tool, "apt", cb)) is True                      # THE re-run: was exit 128
    again = system()
    assert "already cloned at" in again and "install failed" not in again and "installing" not in again

    broken = ToolEntry("demo-bad", "c", "d", "", "demo-bad-bin", {"git": f"file://{tmp_path}/missing-repo"},
                       safety_notes="No verified package for this tool; cloned from source - read its README.")
    lines.clear()
    assert run(install_tool_async(broken, "apt", cb)) is False
    failed = system()
    assert "install failed" in failed
    assert "cloned from source" not in failed                                     # was printed after failures
    assert not (tmp_path / "home" / "tools" / "demo-bad").exists()

    rows = sqlite3.connect(tmp_path / "logs" / "m.db").execute(
        "select target,status from actions order by id").fetchall()
    assert rows == [("demo-src", "ok"), ("demo-src", "skipped"), ("demo-bad", "failed")]


def test_stopping_a_clone_leaves_nothing_half_written(tmp_path, monkeypatch):
    """STOP sends SIGTERM to the process group; the temp clone must be cleaned up, not left as DEST."""
    import time
    from mergexcybe.core.runner import STOPPED, ManagedProcess
    monkeypatch.setenv("PYTHONPATH", f"{REPO_ROOT}{os.pathsep}{os.environ.get('PYTHONPATH', '')}")
    # a "git" that hangs mid-clone, like a slow network
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    slow = fakebin / "git"
    slow.write_text("#!/bin/sh\n"
                    'for a in "$@"; do last="$a"; done\n'
                    'mkdir -p "$last" && echo partial > "$last/half-written"\n'
                    "sleep 30\n")
    slow.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fakebin}:{os.environ['PATH']}")
    dest = tmp_path / "tools" / "slow"

    async def go():
        proc = ManagedProcess([sys.executable, "-m", "mergexcybe.core.helpers", "git-sync",
                               "https://example.invalid/slow.git", str(dest)])
        task = asyncio.ensure_future(proc.run(lambda s, t: None))
        for _ in range(100):                                                      # wait until the clone is under way
            await asyncio.sleep(0.1)
            if list(dest.parent.glob(".slow.partial-*")):
                break
        proc.stop()
        return await asyncio.wait_for(task, 20)

    result = run(go())
    assert result.status == STOPPED
    time.sleep(0.3)
    assert not dest.exists()
    assert not list(dest.parent.glob(".slow.partial-*"))


def test_helpers_run_as_a_plain_script_without_the_package_or_rich():
    """install.sh runs `python3 helpers.py repair-apt` before any virtualenv or editable install exists."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    done = subprocess.run([sys.executable, str(REPO_ROOT / "mergexcybe" / "core" / "helpers.py"), "--help"],
                          capture_output=True, text=True, cwd="/", env=env)
    assert done.returncode == 0 and "git-sync" in done.stdout and "repair-apt" in done.stdout


# ----------------------------------------------------------------------------- "installed" vs "cloned"
def fake_checkout(home: Path, name: str) -> Path:
    """What a finished `git clone` leaves behind, as far as the dashboard can tell (no subprocess)."""
    dest = home / "tools" / name
    (dest / ".git").mkdir(parents=True)
    (dest / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    return dest


def test_source_only_tools_are_cloned_not_missing_once_checked_out(tmp_path, monkeypatch):
    """The live report: 285 tools cloned fine, yet the dashboard still said 388 MISSING."""
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path))
    src = ToolEntry("srcy", "c", "d", "", "no-such-bin-srcy", {"git": "https://example.invalid/srcy.git"})
    assert is_source_only(src)
    assert install_state(src) == STATE_MISSING and source_checkout(src) is None
    dest = fake_checkout(tmp_path, "srcy")
    assert install_state(src) == STATE_CLONED and source_checkout(src) == dest
    # a runnable command still wins: it is installed, not merely cloned
    runnable = ToolEntry("srcy", "c", "d", "", "sh", {"git": "https://example.invalid/srcy.git"})
    assert install_state(runnable) == STATE_INSTALLED


def test_a_checkout_only_counts_for_tools_whose_install_is_a_checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path))
    fake_checkout(tmp_path, "pipped")
    piped = ToolEntry("pipped", "c", "d", "", "no-such-bin-pipped", {"pip": "pipped", "git": "https://x.invalid/p.git"})
    assert not is_source_only(piped) and install_state(piped) == STATE_MISSING   # it should be on PATH; it is not
    assert not is_source_only(ToolEntry("n", "c", "d", "", "n", {}))
    # a stray directory without a git HEAD is not a checkout
    (tmp_path / "tools" / "stray").mkdir(parents=True)
    stray = ToolEntry("stray", "c", "d", "", "no-such-bin-stray", {"git": "https://x.invalid/s.git"})
    assert install_state(stray) == STATE_MISSING


def test_update_installed_tools_includes_source_checkouts(tmp_path, monkeypatch):
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path))
    fake_checkout(tmp_path, "cloned-one")
    tools = [
        ToolEntry("cloned-one", "c", "d", "", "no-such-bin-1", {"git": "https://x.invalid/1.git"}),
        ToolEntry("on-path", "c", "d", "", "sh", {"apt": "x"}),
        ToolEntry("absent", "c", "d", "", "no-such-bin-2", {"git": "https://x.invalid/2.git"}),
    ]
    monkeypatch.setattr(installer, "load_manifest", lambda domain_filter=None: tools)
    assert [t.name for t in installed_tools()] == ["cloned-one", "on-path"]       # updating a checkout = git pull


def test_summarize_outcomes_says_what_happened_not_just_installed():
    outcomes = ([OUTCOME_INSTALLED] * 61 + [OUTCOME_CLONED] * 2 + [OUTCOME_ALREADY_CLONED] * 286
                + [OUTCOME_ALREADY_INSTALLED] * 1 + [OUTCOME_UNVERIFIED] * 31 + [OUTCOME_FAILED] * 70 + [OUTCOME_NO_METHOD] * 2)
    assert summarize_outcomes(outcomes) == (
        "453 processed: 61 installed, 2 newly cloned, 1 already installed, 286 already cloned, "
        "31 set up but not detected on PATH, 72 failed")
    assert summarize_outcomes([OUTCOME_INSTALLED, OUTCOME_FAILED]) == "2 processed: 1 installed, 1 failed"
    assert summarize_outcomes([]) == "0 processed"


def test_each_install_attempt_reports_its_outcome(tmp_path, monkeypatch):
    import mergexcybe.core.logger as lg
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "logs" / "m.db")
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PYTHONPATH", f"{REPO_ROOT}{os.pathsep}{os.environ.get('PYTHONPATH', '')}")
    _, url = make_repo(tmp_path)
    cb = lambda s, t: None
    attempt = lambda tool, force=False: run(install_tool_outcome_async(tool, "apt", cb, force=force))

    assert attempt(ToolEntry("on-path", "c", "d", "", "sh", {"cmd": "true"})) == OUTCOME_ALREADY_INSTALLED
    assert attempt(ToolEntry("ran-ok", "c", "d", "", "sh", {"cmd": "true"}), force=True) == OUTCOME_INSTALLED
    assert attempt(ToolEntry("not-found", "c", "d", "", "no-such-bin-q", {"cmd": "true"})) == OUTCOME_UNVERIFIED
    assert attempt(ToolEntry("broken", "c", "d", "", "no-such-bin-q", {"cmd": "false"})) == OUTCOME_FAILED
    assert attempt(ToolEntry("nothing", "c", "d", "", "no-such-bin-q", {})) == OUTCOME_NO_METHOD
    src = ToolEntry("srcy", "c", "d", "", "no-such-bin-srcy", {"git": url})
    assert attempt(src) == OUTCOME_CLONED                       # newly cloned
    assert attempt(src) == OUTCOME_ALREADY_CLONED               # second run: skipped
    assert install_state(src) == STATE_CLONED                   # ...and the dashboard now sees it


def test_bulk_install_summary_and_failed_list_for_the_console(tmp_path, monkeypatch):
    """What the INSTALL MISSING console now prints at the end of a 453-tool run, in miniature."""
    import mergexcybe.core.logger as lg
    from mergexcybe.tui.execution import JobKind, JobManager, JobStatus      # needs rich only, not Textual
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "logs" / "m.db")
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PYTHONPATH", f"{REPO_ROOT}{os.pathsep}{os.environ.get('PYTHONPATH', '')}")
    _, url = make_repo(tmp_path)
    cloned_before = ToolEntry("src-old", "c", "d", "", "no-such-bin-1", {"git": url})
    run(install_tool_async(cloned_before, "apt", lambda s, t: None))                # already cloned from an earlier run
    tools = [
        ToolEntry("on-path", "c", "d", "", "sh", {"cmd": "true"}),                  # already installed
        cloned_before,                                                              # already cloned
        ToolEntry("src-new", "c", "d", "", "no-such-bin-2", {"git": url}),          # newly cloned
        ToolEntry("manual", "c", "d", "", "no-such-bin-3", {"cmd": "true"}),        # ran, not detected
        ToolEntry("gone-repo", "c", "d", "", "no-such-bin-4", {"git": f"file://{tmp_path}/missing"}),
        ToolEntry("bad-cmd", "c", "d", "", "no-such-bin-5", {"cmd": "false"}),
    ]
    mgr = JobManager(app=None)
    job = mgr._new_job(JobKind.INSTALL, "x", "install many")
    run(mgr._install_tools(job, tools, "apt", False))
    assert job.status is JobStatus.PARTIAL
    assert job.message == ("6 processed: 1 newly cloned, 1 already installed, 1 already cloned, "
                           "1 set up but not detected on PATH, 2 failed")
    text = " | ".join(line.text for line in job.lines) if hasattr(job, "lines") else ""
    assert "failed (2), by cause:" in text and "gone-repo" in text and "bad-cmd" in text
    assert "git repository not found (1): gone-repo" in text          # git's own words for a repository that does not exist
    assert "set up but not detected on PATH (1)" in text and "manual - 'no-such-bin-3' not on PATH after install" in text


# ----------------------------------------------------------------------------- clone retries + hints
def install_flaky_git(tmp_path: Path, monkeypatch, failures: int, message: str) -> Path:
    """A `git` that fails `failures` times with `message`, then really clones."""
    real_git = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
    fakebin, counter = tmp_path / "flakybin", tmp_path / "attempts"
    fakebin.mkdir()
    counter.write_text("0")
    git = fakebin / "git"
    git.write_text(
        "#!/bin/sh\n"
        'case " $* " in\n'
        '  *" clone "*)\n'
        f'    n=$(cat "{counter}"); n=$((n+1)); echo $n > "{counter}"\n'
        f'    if [ "$n" -le {failures} ]; then echo "{message}" >&2; exit 128; fi ;;\n'
        "esac\n"
        f'exec "{real_git}" "$@"\n'
    )
    git.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fakebin}:{os.environ['PATH']}")
    monkeypatch.setattr(helpers.time, "sleep", lambda _s: None)
    return counter


def test_clone_retries_a_transient_network_error_then_succeeds(tmp_path, monkeypatch):
    _, url = make_repo(tmp_path)
    counter = install_flaky_git(tmp_path, monkeypatch, 2, "fatal: unable to access 'x': Could not resolve host: github.com")
    lines: list[str] = []
    assert helpers.git_sync(url, tmp_path / "tools" / "demo", out=lines.append) == 0
    assert counter.read_text().strip() == "3"                                    # two failures, then the real clone
    assert (tmp_path / "tools" / "demo" / "README.md").exists()
    assert sum("retrying in" in line for line in lines) == 2


def test_github_login_prompt_gets_one_retry_then_an_explanation(tmp_path, monkeypatch):
    """firmwalker: 'could not read Username ... terminal prompts disabled' then exit 128."""
    counter = install_flaky_git(tmp_path, monkeypatch, 99,
                                "fatal: could not read Username for 'https://github.com': terminal prompts disabled")
    lines: list[str] = []
    rc = helpers.git_sync("https://github.com/o/gone.git", tmp_path / "tools" / "gone", out=lines.append)
    assert rc == 128
    assert counter.read_text().strip() == "2"                                    # tried, retried once, stopped
    assert any("no longer exists" in line and "rate-limiting" in line for line in lines)
    assert not (tmp_path / "tools" / "gone").exists()


def test_an_unrecognised_clone_error_is_not_retried(tmp_path, monkeypatch):
    counter = install_flaky_git(tmp_path, monkeypatch, 99, "fatal: something entirely different")
    assert helpers.git_sync("https://github.com/o/x.git", tmp_path / "tools" / "x", out=lambda _l: None) == 128
    assert counter.read_text().strip() == "1"


# ----------------------------------------------------------------------------- not root / why it failed
def test_requires_root_only_for_installs_that_cannot_work_for_a_normal_user(monkeypatch):
    apt = ToolEntry("a", "c", "d", "", "a", {"apt": "a"})
    repo = ToolEntry("r", "c", "d", "", "r", {"apt_repo": {"key_url": "https://k/key", "repo": REPO_LINE, "package": "r"}})
    go = ToolEntry("g", "c", "d", "", "g", {"go": "example.invalid/g@latest"})
    pip = ToolEntry("p", "c", "d", "", "p", {"pip": "p"})
    git = ToolEntry("s", "c", "d", "", "s", {"git": "https://x.invalid/s.git"})
    script = ToolEntry("c", "c", "d", "", "c", {"cmd": "sudo bash -c true"})
    assert requires_root(apt, "apt") and requires_root(repo, "apt")
    monkeypatch.setattr(installer.os, "access", lambda path, mode: False)       # /usr/local/bin not writable
    assert requires_root(go, "apt")
    monkeypatch.setattr(installer.os, "access", lambda path, mode: True)        # e.g. running as root
    assert not requires_root(go, "apt")
    # pip (own venv), git (a folder), and install scripts are not guessed: a script that needs root says so when it fails
    assert not requires_root(pip, "apt") and not requires_root(git, "apt") and not requires_root(script, "apt")


def test_failure_reasons_are_read_from_the_tools_own_words():
    cases = {
        "fatal: could not read Username for 'https://github.com': terminal prompts disabled": "git repository not found",
        "fatal: repository 'https://x.invalid/gone.git/' does not exist": "git repository not found",
        "E: Could not open lock file /var/lib/dpkg/lock-frontend - open (13: Permission denied)": "needs root",
        "mkdir: cannot create directory '/usr/local/x': Permission denied": "needs root",
        "E: Unable to locate package nosuchpkg": "package not available",
        "ERROR: No matching distribution found for nosuchpkg": "no matching version",
        "Python.h: No such file or directory": "missing compiler or development headers",
        "ERROR: Failed building wheel for greenlet": "missing compiler or development headers",
        "curl: (22) The requested URL returned error: 404": "download not found (404)",
        "fatal: unable to access 'x': Could not resolve host: github.com": "network error",
        "OSError: [Errno 28] No space left on device": "disk full",
        "sh: 1: npm: not found": "a required command is missing",
    }
    for line, expected in cases.items():
        assert expected in classify_failure(["noise", line, ""]), line
    # nothing recognised: quote the last real line instead of hiding it
    assert classify_failure(["\u25c8 installing x", "something strange happened"]) == "something strange happened"
    assert classify_failure([]) == "failed (no output)"


def test_routine_progress_on_stderr_is_not_painted_as_an_error():
    """The red walls in the live run were pip's ordinary build log (copying src/greenlet/...)."""
    for calm in ["copying src/greenlet/platform/switch_x64_masm.asm -> build/lib.linux-x86_64-cpython-312/greenlet",
                 "warning: no previously-included files found matching '*.pyc'",
                 "running egg_info", "writing requirements to src/greenlet.egg-info/requires.txt",
                 "Cloning into 'x'...", "Get:1 http://archive.ubuntu.com/ubuntu noble InRelease"]:
        assert not looks_like_error(calm), calm
    for bad in ["ERROR: Failed building wheel for greenlet", "fatal: could not read Username", "E: Unable to locate package x",
                "Traceback (most recent call last):", "mkdir: cannot create directory: Permission denied", "curl: (22) 404 not found"]:
        assert looks_like_error(bad), bad


def test_install_output_keeps_only_error_lines_on_the_error_stream(tmp_path, monkeypatch):
    import mergexcybe.core.logger as lg
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "logs" / "m.db")
    seen: list[tuple[str, str]] = []
    tool = ToolEntry("noisy", "c", "d", "", "no-such-bin-n", {"cmd": "echo 'copying src/a.c' >&2; echo 'ERROR: boom' >&2; echo plain; exit 3"})
    reasons: dict[str, str] = {}
    assert run(install_tool_outcome_async(tool, "apt", lambda s, t: seen.append((s, t)), reasons=reasons)) == OUTCOME_FAILED
    streams = {text.strip(): stream for stream, text in seen if stream != "system"}
    assert streams == {"copying src/a.c": "stdout", "ERROR: boom": "stderr", "plain": "stdout"}   # progress was red before
    assert reasons["noisy"] == "ERROR: boom"                     # unrecognised -> quotes the last error-looking line


def test_a_multi_line_chunk_is_classified_line_by_line(tmp_path, monkeypatch):
    """The runner hands over raw chunks: one error line in a chunk must not repaint its neighbours."""
    import mergexcybe.core.logger as lg
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "logs" / "m.db")
    seen: list[tuple[str, str]] = []
    cmd = "printf 'copying a\\nERROR: Failed building wheel for greenlet\\ncopying b\\n' >&2; exit 1"
    run(install_tool_outcome_async(ToolEntry("chunky", "c", "d", "", "no-such-bin-k", {"cmd": cmd}), "apt",
                                   lambda s, t: seen.append((s, t))))
    got = [(s, t.strip()) for s, t in seen if s != "system"]
    assert ("stderr", "ERROR: Failed building wheel for greenlet") in got
    assert ("stdout", "copying a") in got and ("stdout", "copying b") in got
    assert not any(s == "stderr" and t.startswith("copying") for s, t in got)


def test_a_normal_user_gets_one_clear_line_for_installs_that_need_root(tmp_path, monkeypatch):
    import mergexcybe.core.logger as lg
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "logs" / "m.db")
    monkeypatch.setattr(installer, "is_root", lambda: False)
    lines: list[str] = []
    reasons: dict[str, str] = {}
    tool = ToolEntry("clamav-ish", "c", "d", "", "no-such-bin-c", {"apt": "clamav-ish"})
    assert run(install_tool_outcome_async(tool, "apt", lambda s, t: lines.append(t), reasons=reasons)) == OUTCOME_NEEDS_ROOT
    assert len(lines) == 1 and "needs root" in lines[0] and "sudo" in lines[0]    # no apt-get was run at all
    assert "run MergeXcybe with sudo" in reasons["clamav-ish"]
    assert run(install_tool_async(tool, "apt", lambda s, t: None)) is False       # not a success


def test_a_pip_tool_that_installs_but_provides_a_different_command_says_which(tmp_path, monkeypatch):
    """oletools / qiling / binary-refinery: installed fine, yet 'not detected' - now the console says what they provide."""
    import mergexcybe.core.logger as lg
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "logs" / "m.db")
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MERGEXCYBE_BIN_DIR", str(tmp_path / "bin"))
    monkeypatch.setenv("PYTHONPATH", f"{REPO_ROOT}{os.pathsep}{os.environ.get('PYTHONPATH', '')}")
    wheel = build_wheel(tmp_path, "tool_a", "tool-a")
    tool = ToolEntry("wrongname", "c", "d", "", "no-such-bin-w", {"pip": str(wheel)})
    reasons: dict[str, str] = {}
    outcome = run(install_tool_outcome_async(tool, "apt", lambda s, t: None, reasons=reasons))
    assert outcome == OUTCOME_UNVERIFIED
    assert reasons["wrongname"] == "its package provides: tool-a (manifest expects 'no-such-bin-w')"


def test_bulk_install_as_a_normal_user_explains_itself_and_writes_a_report(tmp_path, monkeypatch):
    """The live run: PRIV: USER, 88 'failed'. Now: a warning up front, causes grouped, and a report file."""
    import mergexcybe.core.logger as lg
    from mergexcybe.tui import execution
    from mergexcybe.tui.execution import JobKind, JobManager, JobStatus
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "logs" / "m.db")
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(installer, "is_root", lambda: False)
    monkeypatch.setattr(execution, "is_root", lambda: False)
    tools = [
        ToolEntry("needs-sudo", "c", "d", "", "nb-1", {"apt": "needs-sudo"}),
        ToolEntry("repo-gone", "c", "d", "", "nb-2", {"cmd": "echo \"fatal: could not read Username for 'https://github.com': terminal prompts disabled\" >&2; exit 128"}),
        ToolEntry("wheel-fails", "c", "d", "", "nb-3", {"cmd": "echo 'ERROR: Failed building wheel for greenlet' >&2; exit 1"}),
        ToolEntry("manual", "c", "d", "", "nb-4", {"cmd": "true"}),
        ToolEntry("on-path", "c", "d", "", "sh", {"cmd": "true"}),
    ]
    mgr = JobManager(app=None)
    job = mgr._new_job(JobKind.INSTALL, "x", "install many")
    run(mgr._install_tools(job, tools, "apt", False))
    text = "\n".join(line.text for line in job.lines)
    assert job.status is JobStatus.PARTIAL
    assert job.message == "5 processed: 1 already installed, 1 set up but not detected on PATH, 1 need root (run with sudo), 2 failed"
    # MERGEXCYBE_HOME is set in this test, and sudo drops the environment unless told not to
    assert "Not running as root: 1 of these 5 tools" in text and "sudo --preserve-env=MERGEXCYBE_HOME mergexcybe" in text
    assert "need root (1)" in text and "needs-sudo" in text
    assert "failed (2), by cause:" in text
    assert "git repository not found, renamed or private (or GitHub is rate-limiting) (1): repo-gone" in text
    assert "missing compiler or development headers" in text and "wheel-fails" in text
    assert "set up but not detected on PATH (1)" in text and "manual - 'nb-4' not on PATH after install" in text
    report = tmp_path / "home" / "logs" / "last-install-report.txt"
    assert f"full report: {report}" in text
    body = report.read_text()
    assert "5 processed:" in body and "needs-root" in body and "repo-gone" in body and "git repository not found" in body


def test_the_sudo_hint_keeps_a_relocated_home(tmp_path, monkeypatch):
    import mergexcybe.core.logger as lg
    from mergexcybe.tui import execution
    from mergexcybe.tui.execution import JobKind, JobManager
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "logs" / "m.db")
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path / "home"))
    for mod in (installer, execution):
        monkeypatch.setattr(mod, "is_root", lambda: False)
    mgr = JobManager(app=None)
    job = mgr._new_job(JobKind.INSTALL, "x", "install many")
    run(mgr._install_tools(job, [ToolEntry("a", "c", "d", "", "nb-a", {"apt": "a"}), ToolEntry("b", "c", "d", "", "nb-b", {"apt": "b"})], "apt", False))
    assert "sudo --preserve-env=MERGEXCYBE_HOME mergexcybe" in "\n".join(line.text for line in job.lines)   # sudo drops env by default


def test_write_install_report_never_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path / "home"))
    path = write_install_report({"a": "installed", "b": "failed"}, {"b": "network error"}, "2 processed: 1 installed, 1 failed")
    assert path is not None and "b                            network error" in path.read_text()
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv("MERGEXCYBE_HOME", str(blocker))                              # logs/ cannot be created under a file
    assert write_install_report({"a": "installed"}, {}, "1 processed") is None


# ----------------------------------------------------------------------------- relocation + corrected data
def test_manifest_paths_follow_a_relocated_home(tmp_path, monkeypatch):
    from mergexcybe.core.manifest import find_tool
    default = find_tool("jadx")
    assert "/opt/mergexcybe/tools/jadx" in default.install["cmd"]
    monkeypatch.setenv("MERGEXCYBE_HOME", "/mnt/hdd/MergeXcybe")
    moved = find_tool("jadx")
    assert "/mnt/hdd/MergeXcybe/tools/jadx" in moved.install["cmd"] and "/opt/mergexcybe" not in moved.install["cmd"]
    assert "/mnt/hdd/MergeXcybe/tools/" in find_tool("firmwalker").safety_notes


def test_repository_urls_and_command_names_corrected_from_the_live_failures():
    tools = {t.name: t for t in load_manifest()}
    expected = {
        "apt-hunter": "https://github.com/ahmedkhlief/APT-Hunter.git",
        "cdqr": "https://github.com/orlikoski/CDQR.git",
        "sysmon": "https://github.com/Sysinternals/SysmonForLinux.git",
        "malware-database": "https://github.com/CERT-Polska/mwdb-core.git",
        "threatingestor": "https://github.com/InQuest/ThreatIngestor.git",
        "exploitdb-searchsploit": "https://github.com/offensive-security/exploitdb.git",
        "vulnix": "https://github.com/nix-community/vulnix.git",
        "firmwalker": "https://github.com/scriptingxss/firmwalker.git",
    }
    for name, url in expected.items():
        assert tools[name].install["git"] == url, name
    assert (tools["oletools"].check_cmd, tools["qiling"].check_cmd, tools["binary-refinery"].check_cmd) == ("olevba", "qltool", "emit")


def test_core_dependency_check_asks_about_packages_not_commands():
    """`command -v python3` made python3-dev / python3-venv look installed, so they never were."""
    if not Path("/usr/bin/dpkg").exists():
        pytest.skip("needs dpkg")
    script = (REPO_ROOT / "install.sh").read_text()
    func = script[script.index("dep_present() {"):]
    func = func[:func.index("\n}\n") + 3]
    probe = f'{func}\nPKG_MANAGER=apt\nfor d in "$@"; do if dep_present "$d"; then echo "present $d"; else echo "missing $d"; fi; done'
    out = subprocess.run(["bash", "-c", probe, "bash", "dpkg", "no-such-package-zzz"], capture_output=True, text=True).stdout
    assert "present dpkg" in out and "missing no-such-package-zzz" in out
    assert "python3-dev" in script and "build-essential" in script
