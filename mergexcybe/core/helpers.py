"""Install helpers: idempotent, transactional building blocks for tool installs.

Run as ``python -m mergexcybe.core.helpers <command> ...`` (the installer does this for
you). They replace three fragile ``sh -c`` one-liners that broke on real hardware:

``git-sync URL DEST``
    Clone-or-update. A plain ``git clone`` exits 128 ("destination path already exists and
    is not an empty directory") on every re-run. This clones into a private temp directory
    and renames it into place, so an interrupted or failed clone never leaves a half-filled
    DEST behind, and an existing checkout is updated (``git pull --ff-only``) instead of
    failing.

``pip-isolated NAME SPEC [--check-cmd CMD]``
    Installs a Python tool into its *own* virtualenv (``$MERGEXCYBE_HOME/pytools/NAME``) and
    links its console scripts into ``/usr/local/bin``. Installing every tool into one shared
    environment produced hundreds of "X requires Y but you have Z" conflicts and could break
    MergeXcybe's own dependencies (textual, rich, ...).

``apt-repo NAME --key-url URL --repo LINE --package PKG``
    Adds a third-party apt repository *safely*: the signing key is downloaded and checked to
    really be an OpenPGP key (a 404 page is rejected instead of being written out as an empty
    keyring), the repository is probed on its own, and if apt cannot verify it the change is
    rolled back, so one bad repository can no longer make every later ``apt-get update``
    complain (``NO_PUBKEY ...``).

``repair-apt``
    Removes MergeXcybe-managed apt sources whose keyring is missing, empty or invalid (what
    the older installer left behind).

Standard library only, on purpose: install.sh runs this before the virtualenv exists, and it
must work without ``rich`` or ``textual``. No relative imports for the same reason.
"""
from __future__ import annotations

import argparse
import contextlib
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Callable

Out = Callable[[str], None]

MANAGED_MARKER = "# managed by MergeXcybe"
# Lists written by older installer versions carry no marker; these names are ours.
LEGACY_MANAGED_LISTS = {"kismet.list", "osquery.list"}
MAX_KEY_BYTES = 1_000_000


def _say(text: str) -> None:
    print(text, flush=True)


# --------------------------------------------------------------------------- locations
def mx_home() -> Path:
    return Path(os.environ.get("MERGEXCYBE_HOME", "/opt/mergexcybe"))


def tools_dir() -> Path:
    return mx_home() / "tools"


def pytools_dir() -> Path:
    return mx_home() / "pytools"


def bin_dir() -> Path:
    return Path(os.environ.get("MERGEXCYBE_BIN_DIR", "/usr/local/bin"))


def safe_name(name: str) -> str:
    """A tool name that is safe as one path component."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", name).lstrip(".")
    return cleaned or "tool"


# --------------------------------------------------------------------------- git
def _git(*args: str) -> list[str]:
    return ["git", *args]


def _safe(dest: Path) -> list[str]:
    # Root operating on a checkout owned by another user ("dubious ownership") must not
    # turn into exit 128. `-c` is command-line scope, which git honours for this key.
    return ["-c", f"safe.directory={dest}"]


def is_git_checkout(dest: Path | str) -> bool:
    """True if `dest` is a usable git checkout (has a .git entry and a resolvable HEAD)."""
    dest = Path(dest)
    if not (dest / ".git").exists():
        return False
    probe = subprocess.run(
        _git(*_safe(dest), "-C", str(dest), "rev-parse", "--verify", "--quiet", "HEAD"),
        capture_output=True,
    )
    return probe.returncode == 0


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _sweep_stale_partials(dest: Path) -> None:
    """Delete temp clones left behind by an earlier run that was SIGKILLed."""
    for leftover in dest.parent.glob(f".{dest.name}.partial-*"):
        pid = leftover.name.rsplit("-", 1)[-1]
        if pid.isdigit() and _pid_alive(int(pid)):
            continue
        shutil.rmtree(leftover, ignore_errors=True)


def _move_aside(path: Path, label: str) -> Path:
    n = 0
    while True:
        target = path.with_name(f"{path.name}.{label}" + (f"-{n}" if n else ""))
        if not target.exists():
            os.replace(path, target)
            return target
        n += 1


# Why a clone failed, from git's own words. GitHub answers "could not read Username" both when a
# repository no longer exists / was renamed / went private AND when it is throttling anonymous
# clones, so that case gets one retry and then an explanation instead of a bare "exit 128".
_NEEDS_LOGIN = re.compile(r"could not read Username|terminal prompts disabled|Authentication failed", re.I)
_TRANSIENT = re.compile(
    r"Could not resolve host|Temporary failure|timed out|Connection (?:reset|refused|timed)|RPC failed|"
    r"early EOF|unexpected disconnect|returned error: (?:429|5\d\d)|TLS|SSL_", re.I)
_RETRY_WAITS = (3, 8)   # seconds to wait before the 1st and 2nd retry


def _clone_once(url: str, tmp: Path, depth: int) -> tuple[int, str]:
    done = subprocess.run(
        _git("clone", "--quiet", "--depth", str(depth), url, str(tmp)),
        stderr=subprocess.PIPE, text=True,
    )
    return done.returncode, done.stderr or ""


def _clone_with_retries(url: str, tmp: Path, depth: int, out: Out) -> int:
    attempt = 0
    while True:
        shutil.rmtree(tmp, ignore_errors=True)
        rc, err = _clone_once(url, tmp, depth)
        if err.strip():
            out(err.rstrip())
        if rc == 0:
            return 0
        login = bool(_NEEDS_LOGIN.search(err))
        retryable = login or bool(_TRANSIENT.search(err))
        allowed = 1 if login else len(_RETRY_WAITS)         # an unknown repo is rarely worth three tries
        if not retryable or attempt >= allowed:
            if login:
                out("hint: GitHub asks for a login like this when the repository no longer exists, was "
                    "renamed or made private - or when it is rate-limiting anonymous clones. Check the "
                    "URL in the manifest, or re-run the installer later.")
            return rc
        wait = _RETRY_WAITS[attempt]
        attempt += 1
        out(f"clone failed ({'GitHub login prompt' if login else 'network error'}); retrying in {wait}s "
            f"(retry {attempt})")
        time.sleep(wait)


def git_sync(url: str, dest: Path | str, *, depth: int = 1, out: Out = _say) -> int:
    """Make `dest` a checkout of `url`. Safe to run any number of times. Returns an exit code."""
    dest = Path(dest)
    if url.startswith("-"):
        out(f"error: refusing a repository URL that looks like an option: {url!r}")
        return 2
    dest.parent.mkdir(parents=True, exist_ok=True)
    _sweep_stale_partials(dest)

    if is_git_checkout(dest):
        out(f"{dest} is already a checkout - updating it instead of cloning again")
        pulled = subprocess.run(_git(*_safe(dest), "-C", str(dest), "pull", "--ff-only", "--quiet"))
        if pulled.returncode == 0:
            out("up to date")
        else:
            # The checkout is intact and usable; an offline box or rewritten upstream
            # history is not a reason to call the tool uninstalled.
            out("warning: could not update (offline, or upstream history changed) - keeping the existing checkout")
        return 0

    if dest.exists():
        if (dest / ".git").exists():
            moved = _move_aside(dest, "broken")
            out(f"the existing checkout was unreadable; moved it to {moved} and cloning fresh")
        elif dest.is_dir() and not any(dest.iterdir()):
            pass  # an empty directory is simply replaced below
        else:
            out(f"{dest} already exists and is not a git checkout - leaving it untouched")
            return 0

    tmp = dest.with_name(f".{dest.name}.partial-{os.getpid()}")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        out(f"cloning {url}")
        rc = _clone_with_retries(url, tmp, depth, out)
        if rc != 0:
            return rc
        if dest.exists():
            dest.rmdir()  # verified empty above
        os.replace(tmp, dest)
        out(f"cloned into {dest}")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- pip (isolated)
_VENV_OWN_SCRIPTS = re.compile(r"^(activate.*|Activate\.ps1|python[\d.]*|pip[\d.]*|easy_install[\d.-]*|wheel)$")


def console_scripts(venv: Path) -> list[Path]:
    """Executables a package put into the venv (everything but the venv's own plumbing)."""
    bindir = venv / "bin"
    if not bindir.is_dir():
        return []
    return sorted(
        p for p in bindir.iterdir()
        if p.is_file() and os.access(p, os.X_OK) and not _VENV_OWN_SCRIPTS.match(p.name)
    )


def _link_script(src: Path, target_dir: Path) -> str:
    """Symlink `src` into `target_dir`. Never overwrites a file or link we do not own.

    Returns "linked" or a short reason it was left alone.
    """
    dst = target_dir / src.name
    if dst.is_symlink():
        ours = not dst.exists() or pytools_dir().resolve() in Path(os.path.realpath(dst)).parents
        if not ours:
            return "an existing link to something else"
        dst.unlink()
    elif dst.exists():
        return "an existing file"
    target_dir.mkdir(parents=True, exist_ok=True)
    dst.symlink_to(src)
    return "linked"


def pip_isolated(name: str, spec: str, check_cmd: str | None = None, *, out: Out = _say) -> int:
    if spec.startswith("-"):
        out(f"error: refusing a pip requirement that looks like an option: {spec!r}")
        return 2
    venv = pytools_dir() / safe_name(name)
    python = venv / "bin" / "python"
    created = False
    if not python.exists():
        shutil.rmtree(venv, ignore_errors=True)  # a half-made venv from an earlier interrupted run
        venv.parent.mkdir(parents=True, exist_ok=True)
        out(f"creating an isolated environment for {name}: {venv}")
        made = subprocess.run([sys.executable, "-m", "venv", str(venv)])
        if made.returncode != 0:
            shutil.rmtree(venv, ignore_errors=True)
            out("error: could not create the virtual environment (is the python3-venv package installed?)")
            return made.returncode or 1
        created = True

    out(f"pip install {spec}")
    try:
        installed = subprocess.run([
            str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", spec,
        ])
    except BaseException:  # Stop (SIGTERM -> SystemExit) or Ctrl-C mid-install
        if created:
            shutil.rmtree(venv, ignore_errors=True)  # no half-built environment left behind
        raise
    if installed.returncode != 0:
        if created:
            shutil.rmtree(venv, ignore_errors=True)  # do not leave an empty shell that looks installed
        return installed.returncode

    scripts = console_scripts(venv)
    links: list[str] = []
    for script in scripts:
        try:
            result = _link_script(script, bin_dir())
        except OSError as exc:  # e.g. not root: the install itself still succeeded
            out(f"note: could not link '{script.name}' into {bin_dir()} ({exc.strerror or exc}); "
                f"it is available at {script}")
            continue
        if result == "linked":
            links.append(script.name)
        else:
            out(f"note: not linking '{script.name}' into {bin_dir()}: there is already {result}")
    if links:
        out(f"linked into {bin_dir()}: {', '.join(links)}")
    if check_cmd and not (venv / "bin" / check_cmd).exists():
        provided = ", ".join(s.name for s in scripts) or "no command-line scripts"
        out(f"note: installed in {venv}, but the package does not provide a '{check_cmd}' command "
            f"(it provides: {provided})")
    return 0


# --------------------------------------------------------------------------- apt repositories
def classify_key(data: bytes) -> str | None:
    """'asc' for an ASCII-armoured OpenPGP public key, 'gpg' for a binary one, else None.

    Rejects what a mistyped key URL actually returns: an empty body or an HTML error page.
    """
    stripped = data.lstrip()
    if (stripped.startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----")
            and b"-----END PGP PUBLIC KEY BLOCK-----" in stripped):
        return "asc"
    # A binary OpenPGP packet header always has its top bit set; '<html' (0x3c) never does.
    if len(data) >= 64 and data[0] & 0x80:
        return "gpg"
    return None


def fetch_key(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "mergexcybe-installer"})
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - manifest URL, https
        data = response.read(MAX_KEY_BYTES + 1)
    if len(data) > MAX_KEY_BYTES:
        raise ValueError("the key download is implausibly large")
    return data


def os_codename() -> str:
    try:
        text = Path("/etc/os-release").read_text()
    except OSError:
        return ""
    values = dict(re.findall(r'^([A-Z_]+)="?([^"\n]*)"?$', text, re.M))
    return values.get("UBUNTU_CODENAME") or values.get("VERSION_CODENAME") or ""


def _keyring_dir() -> Path:
    return Path(os.environ.get("MERGEXCYBE_KEYRING_DIR", "/usr/share/keyrings"))


def _sources_dir() -> Path:
    return Path(os.environ.get("MERGEXCYBE_APT_SOURCES_DIR", "/etc/apt/sources.list.d"))


_SIGNATURE_PROBLEM = re.compile(r"NO_PUBKEY|is not signed|The following signatures|GPG error|not available:", re.I)


def _apt_env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("DEBIAN_FRONTEND", "noninteractive")
    env.setdefault("NEEDRESTART_MODE", "a")
    return env


def _probe_repo(list_file: Path) -> tuple[bool, str]:
    """`apt-get update` for just this one source list, so unrelated broken repos cannot interfere.

    Returns (verified, output).
    """
    done = subprocess.run(
        ["apt-get", "update",
         "-o", f"Dir::Etc::sourcelist={list_file}", "-o", "Dir::Etc::sourceparts=-",
         "-o", "APT::Get::List-Cleanup=0"],
        capture_output=True, text=True, env=_apt_env(),
    )
    output = (done.stdout or "") + (done.stderr or "")
    return done.returncode == 0 and not _SIGNATURE_PROBLEM.search(output), output


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def apt_repo(name: str, key_url: str, repo: str, package: str, *, codename: str | None = None,
             require_root: bool = True, install: bool = True, out: Out = _say) -> int:
    if require_root and hasattr(os, "geteuid") and os.geteuid() != 0:
        out("error: adding an apt repository needs root (run the installer with sudo)")
        return 1
    if "signed-by=" not in repo:
        out("error: refusing an apt repository line that is not pinned to its own signing key")
        return 2
    name = safe_name(name)
    codename = codename if codename is not None else os_codename()
    if "{codename}" in repo and not codename:
        out("error: cannot work out this system's release codename from /etc/os-release")
        return 1

    out(f"downloading the signing key for {name}: {key_url}")
    try:
        key = fetch_key(key_url)
    except Exception as exc:  # noqa: BLE001 - any network/URL problem is one clear message
        out(f"error: could not download the signing key ({exc}); nothing was changed")
        return 1
    kind = classify_key(key)
    if kind is None:
        out("error: the downloaded file is not an OpenPGP key (a wrong URL usually returns an HTML "
            "page); nothing was changed")
        return 1

    keyring = _keyring_dir() / f"{name}.{kind}"
    list_file = _sources_dir() / f"{name}.list"
    line = repo.format(keyring=str(keyring), codename=codename)
    previous_list = list_file.read_bytes() if list_file.exists() else None

    _write_atomic(keyring, key)
    _write_atomic(list_file, f"{MANAGED_MARKER}\n{line}\n".encode())

    out(f"checking the repository on its own: apt-get update ({list_file.name})")
    verified, output = _probe_repo(list_file)
    if output.strip():
        out(output.rstrip())
    if not verified:
        # Roll back so one bad repository cannot poison every later `apt-get update`.
        if previous_list is None:
            list_file.unlink(missing_ok=True)
            keyring.unlink(missing_ok=True)
        else:
            _write_atomic(list_file, previous_list)
        out(f"error: apt could not verify the {name} repository; it was NOT left enabled")
        return 1
    # A leftover keyring of the other format from an older run is now unreferenced.
    other = _keyring_dir() / f"{name}.{'gpg' if kind == 'asc' else 'asc'}"
    other.unlink(missing_ok=True)

    if not install:
        return 0
    out(f"apt-get install -y {package}")
    return subprocess.run(["apt-get", "install", "-y", package], env=_apt_env()).returncode


def repair_apt_sources(*, probe: bool = True, out: Out = _say) -> int:
    """Remove MergeXcybe-managed apt sources that cannot work (and their broken keyrings)."""
    sources = _sources_dir()
    if not sources.is_dir():
        return 0
    removed = 0
    for list_file in sorted(sources.glob("*.list")):
        try:
            text = list_file.read_text(errors="replace")
        except OSError:
            continue
        if MANAGED_MARKER not in text and list_file.name not in LEGACY_MANAGED_LISTS:
            continue
        match = re.search(r"signed-by=([^\]\s]+)", text)
        keyring = Path(match.group(1)) if match else None
        broken = None
        if keyring is None:
            broken = "it names no signing keyring"
        elif not keyring.is_file():
            broken = f"its keyring {keyring} is missing"
        elif classify_key(keyring.read_bytes()) is None:
            broken = f"its keyring {keyring} is empty or not a valid key"
        elif probe:
            verified, _ = _probe_repo(list_file)
            if not verified:
                broken = "apt cannot verify it with its keyring"
        if broken is None:
            continue
        out(f"removing apt source {list_file.name}: {broken}")
        list_file.unlink(missing_ok=True)
        if keyring is not None and keyring.parent == _keyring_dir():
            keyring.unlink(missing_ok=True)
        removed += 1
    if removed:
        out(f"removed {removed} broken apt source(s); the tool will be set up again on the next install")
    return 0


# --------------------------------------------------------------------------- command line
def _on_sigterm(signum: int, frame: object) -> None:
    # Turn Stop / killpg into a normal exit so `finally:` blocks (temp-clone cleanup) run.
    raise SystemExit(128 + signum)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mergexcybe.core.helpers", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("git-sync")
    p.add_argument("url")
    p.add_argument("dest")

    p = sub.add_parser("pip-isolated")
    p.add_argument("name")
    p.add_argument("spec")
    p.add_argument("--check-cmd", default=None)

    p = sub.add_parser("apt-repo")
    p.add_argument("name")
    p.add_argument("--key-url", required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--package", required=True)

    p = sub.add_parser("repair-apt")
    p.add_argument("--no-probe", action="store_true")

    args = parser.parse_args(argv)
    signal.signal(signal.SIGTERM, _on_sigterm)
    if args.command == "git-sync":
        return git_sync(args.url, args.dest)
    if args.command == "pip-isolated":
        return pip_isolated(args.name, args.spec, args.check_cmd)
    if args.command == "apt-repo":
        return apt_repo(args.name, args.key_url, args.repo, args.package)
    return repair_apt_sources(probe=not args.no_probe)


if __name__ == "__main__":
    sys.exit(main())
