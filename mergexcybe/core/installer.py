"""Skip-if-exists tool installer.

Used as a library by the CLI (`mergexcybe install <tool>`), and invoked
directly by install.sh to provision every tool across all three domains:

    python3 -m mergexcybe.core.installer --pkg-manager apt
    python3 -m mergexcybe.core.installer --pkg-manager apt --domain pentest
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import queue
import re
import select
import shlex
import shutil
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path
from typing import Callable

try:
    import termios
    import tty
except ImportError:  # not a POSIX terminal-capable platform
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]

from . import helpers
from .logger import log_action
from .manifest import ToolEntry, load_manifest
from .runner import COMPLETED, STOPPED, ManagedProcess
from ..ui import console as term

_PKG_INSTALL_CMD = {
    "apt": ["apt-get", "install", "-y"],
    "dnf": ["dnf", "install", "-y"],
    "pacman": ["pacman", "-S", "--noconfirm"],
}


def is_installed(tool: ToolEntry) -> bool:
    """True if the tool's command is on PATH, i.e. it can actually be run."""
    return shutil.which(tool.check_cmd) is not None


# Install methods that put a command on PATH. A tool with only `git` is a *source checkout*.
_PATH_METHODS = ("apt", "dnf", "pacman", "apt_repo", "pip", "go", "cmd")

STATE_INSTALLED = "installed"   # command on PATH
STATE_CLONED = "cloned"         # source checkout present (nothing on PATH to find, by nature)
STATE_MISSING = "missing"


def is_source_only(tool: ToolEntry) -> bool:
    """A tool whose only install method is `git clone`: its install result is a source tree."""
    return bool(tool.install.get("git")) and not any(tool.install.get(key) for key in _PATH_METHODS)


def source_checkout(tool: ToolEntry) -> Path | None:
    """The tool's checkout directory if it is source-only and already cloned, else None.

    Cheap on purpose (no subprocess): the dashboard calls this for every tool on every refresh.
    """
    if not is_source_only(tool):
        return None
    dest = git_checkout_path(tool)
    return dest if (dest / ".git" / "HEAD").is_file() else None


def install_state(tool: ToolEntry) -> str:
    """installed (runnable) | cloned (source checkout present) | missing.

    `is_installed` alone cannot see a source checkout, so ~285 git-only tools stayed MISSING in
    the dashboard even after a successful clone.
    """
    if is_installed(tool):
        return STATE_INSTALLED
    return STATE_CLONED if source_checkout(tool) is not None else STATE_MISSING


def _helper_argv(*args: str) -> list[str]:
    """argv that runs one of core/helpers.py's subcommands with the interpreter we run on."""
    return [sys.executable, "-m", "mergexcybe.core.helpers", *args]


def _install_method(tool: ToolEntry, pkg_manager: str) -> str | None:
    """Which install method applies to `tool` on `pkg_manager` (one place decides, in priority order)."""
    install = tool.install
    if install.get(pkg_manager):
        return "pkg"
    if pkg_manager == "apt" and isinstance(install.get("apt_repo"), dict):
        return "apt_repo"
    if install.get("pip"):
        return "pip"
    if install.get("go"):
        return "go"
    if install.get("git"):
        return "git"
    if install.get("cmd"):
        return "cmd"
    return None


def git_checkout_path(tool: ToolEntry) -> Path:
    return helpers.tools_dir() / helpers.safe_name(tool.name)


def _install_command(tool: ToolEntry, pkg_manager: str) -> tuple[list[str] | str | None, bool]:
    """Resolve the command to install `tool`. Returns (command, use_shell)."""
    method = _install_method(tool, pkg_manager)
    if method == "pkg":
        return _PKG_INSTALL_CMD[pkg_manager] + [tool.install[pkg_manager]], False
    if method == "apt_repo":
        # A third-party apt repository: key checked, repo probed on its own, rolled back on
        # failure (see core/helpers.py) - not a `curl | gpg | tee && apt-get update` one-liner
        # that happily writes an empty keyring when the key URL is wrong.
        spec = tool.install["apt_repo"]
        if not all(spec.get(key) for key in ("key_url", "repo", "package")):
            return None, False
        return _helper_argv("apt-repo", tool.name, "--key-url", spec["key_url"],
                            "--repo", spec["repo"], "--package", spec["package"]), False
    if method == "pip":
        # Each Python tool gets its OWN virtualenv. Installing them all into one shared
        # environment (MergeXcybe's own) caused hundreds of dependency conflicts and could
        # break the dashboard's dependencies. Console scripts are linked into /usr/local/bin.
        argv = _helper_argv("pip-isolated", tool.name, tool.install["pip"])
        if tool.check_cmd:
            argv += ["--check-cmd", tool.check_cmd]
        return argv, False
    if method == "go":
        # Force the binary into a system-wide PATH location. Without this,
        # `sudo go install ...` drops the binary in /root/go/bin, which is
        # unreachable (and often unreadable) for normal users.
        return f"env GOBIN=/usr/local/bin go install {tool.install['go']}", True
    if method == "git":
        # Clone-or-update into a temp dir and rename into place: re-running the installer no
        # longer dies with "destination path already exists" (git exit 128).
        return _helper_argv("git-sync", tool.install["git"], str(git_checkout_path(tool))), False
    if method == "cmd":
        return tool.install["cmd"], True
    return None, False


def _display(cmd: list[str] | str) -> str:
    """A readable one-line description of an install command (helper argv -> plain English)."""
    if isinstance(cmd, str):
        return cmd
    if cmd[1:3] == ["-m", "mergexcybe.core.helpers"] and len(cmd) > 3:
        sub, rest = cmd[3], cmd[4:]
        if sub == "git-sync" and len(rest) >= 2:
            return f"git clone --depth 1 {rest[0]} {rest[1]}  (updates the checkout if it already exists)"
        if sub == "pip-isolated" and len(rest) >= 2:
            return f"pip install {rest[1]}  (in its own virtualenv under {helpers.pytools_dir() / helpers.safe_name(rest[0])})"
        if sub == "apt-repo" and rest:
            package = rest[rest.index("--package") + 1] if "--package" in rest else rest[0]
            return f"add the {rest[0]} apt repository (signing key verified first), then apt-get install -y {package}"
    return " ".join(cmd)


# Package managers and language toolchains some manifest commands need. When one is absent,
# say so up front instead of failing later with a bare "sh: npm: not found".
_RUNTIME_HINTS = {
    "npm": "Node.js and npm - apt install nodejs npm",
    "gem": "Ruby - apt install ruby-full",
    "cargo": "the Rust toolchain - apt install cargo",
    "go": "Go - apt install golang-go",
    "pipx": "pipx - apt install pipx",
    "snap": "snapd - apt install snapd",
}


def _primary_executable(argv: list[str]) -> str:
    tokens = list(argv)
    if tokens and os.path.basename(tokens[0]) == "env":
        tokens = tokens[1:]
        while tokens and "=" in tokens[0] and not tokens[0].startswith("-"):
            tokens = tokens[1:]
    return os.path.basename(tokens[0]) if tokens else ""


def missing_runtime(argv: list[str]) -> str | None:
    """A human message if `argv` needs a toolchain that is not installed, else None."""
    exe = _primary_executable(argv)
    hint = _RUNTIME_HINTS.get(exe)
    if hint and shutil.which(exe) is None:
        return f"needs '{exe}' ({hint}), which is not installed - install it first, then retry"
    return None


def is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def requires_root(tool: ToolEntry, pkg_manager: str) -> bool:
    """True if installing `tool` cannot work for a normal user, however it is run.

    Deterministic cases only: distro packages, third-party apt repositories, and `go install`
    (which writes to /usr/local/bin). Install scripts (`cmd`) are not guessed at; if one needs
    root it fails with "permission denied", which is reported as such.
    """
    method = _install_method(tool, pkg_manager)
    if method in ("pkg", "apt_repo"):
        return True
    if method == "go":
        return not os.access("/usr/local/bin", os.W_OK)
    return False


# Why an install failed, from the tool's own last words. Ordered: the first match wins.
_FAILURE_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.I), reason) for pattern, reason in (
        (r"could not read Username|terminal prompts disabled|Repository not found",
         "git repository not found, renamed or private (or GitHub is rate-limiting)"),
        (r"does not appear to be a git repository|repository '.*' does not exist|remote: Repository not found|"
         r"remote: Not Found", "git repository not found"),
        (r"are you root|Permission denied|Operation not permitted|Could not open lock file|"
         r"Could not get lock|Unable to acquire the dpkg|EACCES|must be run as root|"
         r"requires? root|sudo: a (?:password|terminal) is required",
         "permission denied - needs root (run MergeXcybe with sudo)"),
        (r"Unable to locate package|has no installation candidate|no package .* found|Package '.*' has no",
         "package not available for this release"),
        (r"No matching distribution found|Could not find a version that satisfies|No matching version",
         "no matching version on PyPI for this Python"),
        (r"Python\.h: No such file|fatal error: .*\.h: No such file|command '(?:gcc|cc|x86_64-linux-gnu-gcc)'|"
         r"error: command .* failed|Failed building wheel|subprocess-exited-with-error|unable to execute 'gcc'",
         "build failed - missing compiler or development headers (install build-essential and python3-dev)"),
        (r"returned error: 404|HTTP(?:/\S+)? 404|404 Not Found|\b404\b.*not found",
         "download not found (404) - the URL may have moved"),
        (r"Could not resolve host|Temporary failure in name resolution|timed out|Connection (?:reset|refused|timed)|"
         r"Network is unreachable|early EOF|RPC failed",
         "network error"),
        (r"No space left on device", "disk full"),
        (r"command not found|: not found$|No such file or directory: '(?:npm|gem|cargo|go|git)'",
         "a required command is missing"),
    )
)


def classify_failure(lines) -> str:
    """A short human reason for a failed install, from the last lines of its output."""
    tail = [ln.strip() for ln in lines if ln and ln.strip()][-80:]
    text = "\n".join(tail)
    for pattern, reason in _FAILURE_RULES:
        if pattern.search(text):
            return reason
    meaningful = [ln for ln in tail if not ln.startswith(("\u25c8", "\u25cc", "\u25c6", "["))]
    for line in reversed(meaningful):                 # nothing recognised: quote the last line that reads like an error...
        if looks_like_error(line):
            return line[:110]
    if meaningful:                                    # ...or else simply the last line
        return meaningful[-1][:110]
    return "failed (no output)"


_PROVIDES = re.compile(r"does not provide a '([^']+)' command \(it provides: ([^)]*)\)")
_ERROR_LINE = re.compile(
    r"\b(?:error|fatal|failed|failure|traceback|exception|denied|unable|cannot|can't|could not|no such file|"
    r"not found|not permitted|refused|aborted)\b|^E: |^ERROR", re.I)


def looks_like_error(text: str) -> bool:
    """Does an stderr line read like an error? pip, git and apt send plain progress to stderr, and
    painting all of it red made routine build output ("copying src/greenlet/...") look like failures."""
    return bool(_ERROR_LINE.search(text))


def _existing_checkout(tool: ToolEntry, pkg_manager: str) -> Path | None:
    """The tool's git checkout if it is installed by cloning and is already cloned."""
    if _install_method(tool, pkg_manager) != "git":
        return None
    dest = git_checkout_path(tool)
    return dest if helpers.is_git_checkout(dest) else None


def _tail(text: str, limit: int = 300) -> str:
    text = text.strip()
    return text if len(text) <= limit else "..." + text[-limit:]


def install_tool(tool: ToolEntry, pkg_manager: str, force: bool = False) -> bool:
    if not force and is_installed(tool):
        term.skip(f"{tool.name} already installed")
        log_action("install", tool.name, "skipped", 0)
        return True
    if not force:
        checkout = _existing_checkout(tool, pkg_manager)
        if checkout is not None:
            term.skip(f"{tool.name} already cloned at {checkout} (a source checkout, not a PATH command)")
            log_action("install", tool.name, "skipped", 0)
            return True

    cmd, use_shell = _install_command(tool, pkg_manager)
    if cmd is None:
        term.fail(f"no install method defined for {tool.name} on {pkg_manager}")
        log_action("install", tool.name, "no-method", 1)
        return False

    try:
        problem = missing_runtime(resolve_install_argv(tool, pkg_manager) or [])
    except ValueError:
        problem = None  # malformed command string: let the shell report it
    if problem:
        term.fail(f"{tool.name}: {problem}")
        log_action("install", tool.name, "failed", 127)
        return False

    term.info(f"installing {tool.name} -> {_display(cmd)}")
    result = subprocess.run(cmd, shell=use_shell, capture_output=True, text=True, env=_install_env())
    success = result.returncode == 0
    log_action("install", tool.name, "ok" if success else "failed", result.returncode)
    if success:
        term.ok(f"{tool.name} installed")
        # Install notes ("cloned from source ...") describe a finished install: showing them
        # after a failure or a stop told people a clone had happened when it had not.
        if tool.safety_notes:
            term.note(tool.safety_notes)
    else:
        term.fail(f"{tool.name}: {_tail((result.stdout or '') + chr(10) + (result.stderr or ''))}")
    return success


def installed_tools(domain: str | None = None) -> list[ToolEntry]:
    """Manifest tools that are present (what `mergexcybe update` refreshes).

    Source checkouts count: updating one is a `git pull`.
    """
    return [tool for tool in load_manifest(domain_filter=domain) if install_state(tool) != STATE_MISSING]


def describe_install(tool: ToolEntry, pkg_manager: str) -> str | None:
    """The exact command `install_tool` would run for `tool`, for display. None = no method."""
    cmd, _ = _install_command(tool, pkg_manager)
    if cmd is None:
        return None
    return _display(cmd)


def resolve_install_argv(tool: ToolEntry, pkg_manager: str) -> list[str] | None:
    """Resolve the install command for `tool` as an argv list (no shell).

    Uses the same resolution as `install_tool` (`_install_command`). Manifest strings
    are split with shlex and exec'd directly. Only if a string genuinely needs shell
    syntax (pipes, `&&`, redirects, ...) is it run via `/bin/sh -c` - that mirrors what
    the CLI does for every string command, and is the only place the TUI uses a shell.
    Raises ValueError for a malformed command string (e.g. unbalanced quotes).
    """
    cmd, _ = _install_command(tool, pkg_manager)
    if cmd is None:
        return None
    if isinstance(cmd, list):
        return cmd
    lexer = shlex.shlex(cmd, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    tokens = list(lexer)
    operators = set(lexer.punctuation_chars)
    if any(token and set(token) <= operators for token in tokens):
        return ["/bin/sh", "-c", cmd]
    return tokens


def _install_env() -> dict[str, str]:
    """Environment for non-interactive installs: nothing may wait for a keyboard."""
    env = dict(os.environ)
    env.setdefault("DEBIAN_FRONTEND", "noninteractive")
    env.setdefault("NEEDRESTART_MODE", "a")  # Ubuntu's needrestart must not wait on a prompt
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")
    return env


# on_output(stream, text): stream is "stdout" / "stderr" (raw chunks from the installer)
# or "system" (one status line written by MergeXcybe itself).
InstallOutput = Callable[[str, str], None]


# What one install attempt ended as. `install_tool_async` collapses these to a bool; bulk callers
# use `install_tool_outcome_async` so the summary can say what really happened instead of lumping
# "already cloned" and "set up but not detected" in with "installed".
OUTCOME_INSTALLED = "installed"              # ran, and the tool is now on PATH
OUTCOME_CLONED = "cloned"                    # a source checkout was newly cloned
OUTCOME_ALREADY_INSTALLED = "already-installed"
OUTCOME_ALREADY_CLONED = "already-cloned"
OUTCOME_UNVERIFIED = "unverified"            # command succeeded but the tool is still not on PATH
OUTCOME_FAILED = "failed"
OUTCOME_NEEDS_ROOT = "needs-root"            # skipped: apt / go install / apt repository, but not running as root
OUTCOME_STOPPED = "stopped"
OUTCOME_NO_METHOD = "no-method"
SUCCESS_OUTCOMES = frozenset({OUTCOME_INSTALLED, OUTCOME_CLONED, OUTCOME_ALREADY_INSTALLED,
                              OUTCOME_ALREADY_CLONED, OUTCOME_UNVERIFIED})

_SUMMARY_PARTS = (
    (OUTCOME_INSTALLED, "installed"),
    (OUTCOME_CLONED, "newly cloned"),
    (OUTCOME_ALREADY_INSTALLED, "already installed"),
    (OUTCOME_ALREADY_CLONED, "already cloned"),
    (OUTCOME_UNVERIFIED, "set up but not detected on PATH"),
    (OUTCOME_NEEDS_ROOT, "need root (run with sudo)"),
    ("failed", "failed"),
)


def summarize_outcomes(outcomes) -> str:
    """"453 processed: 61 installed, 286 already cloned, 31 set up but not detected on PATH, 72 failed"."""
    counts: dict[str, int] = {}
    for outcome in outcomes:
        # stopped / no-method are failures for the purposes of a summary
        key = "failed" if outcome in (OUTCOME_STOPPED, OUTCOME_NO_METHOD) else outcome
        counts[key] = counts.get(key, 0) + 1
    total = sum(counts.values())
    parts = [f"{counts[key]} {label}" for key, label in _SUMMARY_PARTS if counts.get(key)]
    return f"{total} processed: {', '.join(parts)}" if parts else f"{total} processed"


def write_install_report(outcomes: dict[str, str], reasons: dict[str, str], summary: str) -> Path | None:
    """Save what happened to every tool in a bulk install, so it can be read (or sent) as text.

    Returns the file path, or None if it could not be written (never raises: a report is a bonus).
    """
    import time
    path = helpers.mx_home() / "logs" / "last-install-report.txt"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [f"MergeXcybe install report - {time.strftime('%Y-%m-%d %H:%M:%S')}", summary, ""]
        rows += [f"{outcome:<17} {name:<28} {reasons.get(name, '')}".rstrip() for name, outcome in outcomes.items()]
        path.write_text("\n".join(rows) + "\n")
        return path
    except OSError:
        return None


async def install_tool_async(
    tool: ToolEntry,
    pkg_manager: str,
    on_output: InstallOutput,
    force: bool = False,
    on_process: Callable[[ManagedProcess], None] | None = None,
) -> bool:
    """Streaming, stoppable counterpart of `install_tool` (same rules, same audit log).

    `on_process` receives the ManagedProcess before it starts, so a caller can stop() it.
    """
    outcome = await install_tool_outcome_async(tool, pkg_manager, on_output, force, on_process)
    return outcome in SUCCESS_OUTCOMES


async def install_tool_outcome_async(
    tool: ToolEntry,
    pkg_manager: str,
    on_output: InstallOutput,
    force: bool = False,
    on_process: Callable[[ManagedProcess], None] | None = None,
    reasons: dict[str, str] | None = None,
) -> str:
    """`install_tool_async`, but returns one of the OUTCOME_* values instead of a bool.

    If `reasons` is given, a short human reason is stored under the tool's name whenever the
    outcome is a failure or "set up but not detected".
    """

    def say(text: str) -> None:
        on_output("system", text)

    recent: deque[str] = deque(maxlen=80)

    def relay(stream: str, text: str) -> None:
        # The runner delivers raw multi-line chunks. Classify each LINE: one "error" word in a chunk
        # of fifty pip build lines must not turn the other forty-nine red.
        for piece in text.splitlines(keepends=True):
            recent.append(piece.rstrip("\r\n"))
            # pip/git/apt write ordinary progress to stderr; only error-looking lines stay red.
            on_output("stdout" if stream == "stderr" and not looks_like_error(piece) else stream, piece)

    def reason(text: str) -> None:
        if reasons is not None:
            reasons[tool.name] = text

    if not force and is_installed(tool):
        say(f"\u25cc {tool.name} already installed")
        log_action("install", tool.name, "skipped", 0)
        return OUTCOME_ALREADY_INSTALLED
    if not force:
        checkout = _existing_checkout(tool, pkg_manager)
        if checkout is not None:
            # The usual reason a re-run used to fail with git exit 128: it is already cloned.
            say(f"\u25cc {tool.name} already cloned at {checkout} (a source checkout, not a PATH command)")
            log_action("install", tool.name, "skipped", 0)
            return OUTCOME_ALREADY_CLONED

    try:
        argv = resolve_install_argv(tool, pkg_manager)
    except ValueError as exc:
        say(f"\u2716 invalid install command for {tool.name}: {exc}")
        log_action("install", tool.name, "failed", 1)
        return OUTCOME_FAILED
    if argv is None:
        say(f"\u2716 no install method defined for {tool.name} on {pkg_manager}")
        log_action("install", tool.name, "no-method", 1)
        return OUTCOME_NO_METHOD

    problem = missing_runtime(argv)
    if problem:
        say(f"\u2716 {tool.name}: {problem}")
        log_action("install", tool.name, "failed", 127)
        reason(problem)
        return OUTCOME_FAILED

    if not is_root() and requires_root(tool, pkg_manager):
        # apt-get / go install into /usr/local/bin / a new apt repository can never work for a
        # normal user: say so in one line instead of hours of permission errors.
        say(f"\u2716 {tool.name}: needs root - this install writes system-wide ({_install_method(tool, pkg_manager)}). "
            f"Run MergeXcybe with sudo to install it")
        log_action("install", tool.name, "needs-root", 1)
        reason("needs root (run MergeXcybe with sudo)")
        return OUTCOME_NEEDS_ROOT

    say(f"\u25c8 installing {tool.name} -> {describe_install(tool, pkg_manager)}")
    proc = ManagedProcess(argv, env=_install_env())
    if on_process is not None:
        on_process(proc)
    result = await proc.run(relay)

    if result.status == COMPLETED:
        log_action("install", tool.name, "ok", result.exit_code, duration=result.duration)
        if is_installed(tool):
            say(f"\u2714 {tool.name} installed")
            outcome = OUTCOME_INSTALLED
        elif _install_method(tool, pkg_manager) == "git":
            # A source checkout has no PATH command to find: say what actually happened.
            say(
                f"\u25c6 {tool.name}: source checked out at {git_checkout_path(tool)} - shown as CLONED "
                f"(a source tree, not a PATH command); build/run it from its README"
            )
            outcome = OUTCOME_CLONED
        else:
            # e.g. a manifest whose "install" only prints instructions: do not claim success
            # the registry will contradict.
            say(
                f"\u25cc {tool.name}: the install command finished, but '{tool.check_cmd}' is not on "
                f"PATH, so it will still show as MISSING (a manual setup step may be required)"
            )
            outcome = OUTCOME_UNVERIFIED
            provided = next((m for m in map(_PROVIDES.search, recent) if m), None)
            reason(f"its package provides: {provided.group(2)} (manifest expects '{provided.group(1)}')"
                   if provided else f"'{tool.check_cmd}' not on PATH after install")
        # Install notes ("cloned from source ...") describe a finished install. Printing them
        # after a failure or a stop said a clone had happened when it had not.
        if tool.safety_notes:
            say(f"\u25c6 {tool.safety_notes}")
        return outcome
    if result.status == STOPPED:
        log_action("install", tool.name, "stopped", result.exit_code, duration=result.duration)
        say(f"\u25cc {tool.name}: install stopped by user")
        return OUTCOME_STOPPED
    log_action("install", tool.name, "failed", result.exit_code, duration=result.duration)
    say(f"\u2716 {tool.name}: install failed - {result.message}")
    reason(classify_failure(recent))
    return OUTCOME_FAILED


def install_all(domain: str | None, pkg_manager: str, force: bool = False) -> None:
    for tool in load_manifest(domain_filter=domain):
        install_tool(tool, pkg_manager, force=force)


# ---------------------------------------------------------------------------
# Interactive, skippable bulk install (what `sudo ./install.sh` actually runs)
# ---------------------------------------------------------------------------

# "system" lines from install_tool_async's say() already carry their own
# leading icon; map each to the same colour ui/console.py uses for it so a
# plain terminal `print` doesn't lose the styling `install_tool` had.
_ICON_STYLE = {
    "\u2714": "bold green",   # done
    "\u25cc": "bold yellow",  # skipped / stopped
    "\u2716": "bold red",     # failed
    "\u25c6": "dim cyan",     # safety note
    "\u25c8": "bold cyan",    # starting
}


def _print_system_line(text: str) -> None:
    style = _ICON_STYLE.get(text[:1], "")
    if style:
        term.console.print(f"  [{style}]{text}[/{style}]")
    else:
        term.console.print(f"  {text}")


class SkipController:
    """Lets the operator skip past slow tools while `sudo ./install.sh` works
    through the manifest: 's' skips the tool currently installing and moves
    on, 'q' abandons the rest of the queue entirely and opens the dashboard.

    Does nothing if stdin isn't an interactive terminal (piped input, a CI
    run, `install.sh` invoked non-interactively) - automation is never at
    risk of waiting on terminal setup that can't work there, and the install
    behaves exactly as it did before this feature existed.
    """

    POLL_SECONDS = 0.15

    def __init__(self) -> None:
        self.enabled = bool(termios and tty and sys.stdin.isatty())
        self.skip_all = False
        self._old_settings = None
        self._stop_event = threading.Event()
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> "SkipController":
        if not self.enabled:
            return self
        try:
            self._old_settings = termios.tcgetattr(sys.stdin)
            tty.setcbreak(sys.stdin.fileno())
        except (termios.error, OSError):
            self.enabled = False
            return self
        self._thread = threading.Thread(target=self._listen, daemon=True)
        self._thread.start()
        term.note("press 's' to skip the current tool, 'q' to skip the rest and open the dashboard")
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        if self.enabled and self._old_settings is not None:
            with contextlib.suppress(termios.error, OSError):
                termios.tcsetattr(sys.stdin, termios.TCSADRAIN, self._old_settings)

    def _listen(self) -> None:
        # Polls with a short timeout rather than blocking on read() so this
        # thread always notices _stop_event promptly - a bare blocking read
        # could otherwise sit waiting on a keystroke that never comes, after
        # everything else is already done.
        while not self._stop_event.is_set():
            try:
                ready, _, _ = select.select([sys.stdin], [], [], self.POLL_SECONDS)
            except (OSError, ValueError):
                return  # stdin closed / not selectable: stop quietly
            if ready:
                ch = sys.stdin.read(1)
                if ch:
                    self._queue.put(ch)

    def _drain(self, current: ManagedProcess | None) -> None:
        if not self.enabled:
            return
        with contextlib.suppress(queue.Empty):
            while True:
                ch = self._queue.get_nowait()
                if ch == "q":
                    self.skip_all = True
                    if current is not None:
                        current.stop()
                elif ch == "s" and current is not None:
                    current.stop()

    async def watch(self, get_current: Callable[[], ManagedProcess | None]) -> None:
        """Background task: run alongside one tool's install and stop() it the
        moment 's' or 'q' is pressed. Cancel this task once that install ends."""
        if not self.enabled:
            return
        while True:
            self._drain(get_current())
            await asyncio.sleep(self.POLL_SECONDS)


async def install_all_async(domain: str | None, pkg_manager: str, force: bool = False) -> bool:
    """Interactive counterpart of `install_all`, used by the CLI (`_main`).

    Same installs, same audit log, but the operator can skip past a slow tool
    without killing the whole run. Returns True if they asked to jump
    straight to the dashboard ('q'), so the caller can launch it immediately
    instead of finishing the manifest.
    """
    tools = load_manifest(domain_filter=domain)
    with SkipController() as controller:
        for index, tool in enumerate(tools):
            if controller.skip_all:
                term.note(f"skipping the remaining {len(tools) - index} tool(s) - opening the dashboard")
                break

            current: ManagedProcess | None = None

            def _register(proc: ManagedProcess) -> None:
                nonlocal current
                current = proc

            def _on_output(stream: str, text: str) -> None:
                if stream == "system":
                    _print_system_line(text)
                # raw stdout/stderr from the tool's own installer is not shown,
                # matching install_tool()'s existing quiet behaviour - only a
                # short summary line, not a wall of apt/pip/go/cargo output.

            watcher = asyncio.ensure_future(controller.watch(lambda: current))
            try:
                await install_tool_async(tool, pkg_manager, _on_output, force=force, on_process=_register)
            finally:
                watcher.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await watcher
    return controller.skip_all


def _main() -> None:
    parser = argparse.ArgumentParser(description="MergeXcybe manifest installer")
    parser.add_argument("--domain", choices=["pentest", "forensics", "reversing"], default=None)
    parser.add_argument("--pkg-manager", required=True, choices=["apt", "dnf", "pacman"])
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    skipped_to_dashboard = asyncio.run(install_all_async(args.domain, args.pkg_manager, force=args.force))
    if skipped_to_dashboard:
        term.info("opening the dashboard - tools not yet installed will show as MISSING; "
                   "use INSTALL MISSING there to finish them")
        os.execvp("mergexcybe", ["mergexcybe"])


if __name__ == "__main__":
    _main()
