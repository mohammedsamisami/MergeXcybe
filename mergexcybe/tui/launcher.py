"""Open a tool in a terminal: a new window if possible, otherwise the terminal you are in.

What the terminal shows is what you would see after typing the tool's help command yourself:

    $ nmap --help
    ...the tool's help...
    [help finished ...]
    example: nmap -sV -T4 <target>
    user@host:~$            <- your normal shell, ready for the real command

Tools with no safe command-line help (GUI / server / interactive ones such as Ghidra or
Autopsy) are *not* started; the window says so and leaves you at the shell.

How it works, and why:

* The command is written to a small private script and the terminal is asked to run
  ``/bin/sh <script>``: one short, space-free command, the form every terminal handles. (Passing a
  long multi-line command as separate arguments is what terminals disagree about.)
* The script's first action is to create a marker file. We wait for it, so we *know* the command
  really started inside the window. A terminal that opens but ignores the command (or dies) is
  detected and the next terminal is tried.
* All values (tool name, path, help flags, example) are shell-quoted with ``shlex.quote`` when the
  script is written, so they are data, never code.
* The window starts in your home directory, in its own session, so it outlives the dashboard.
* No resource limits are applied: it is your terminal, running the tool's help.

Run ``python -m mergexcybe.tui.launcher`` to see what was detected, and ``--test`` to try every
terminal found and see which ones work.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Sequence

START_TIMEOUT = 6.0  # seconds to wait for a new window to actually start our command

# name -> (arguments placed before the command, command must be one joined string?)
_STYLES: dict[str, tuple[list[str], bool]] = {
    "gnome-terminal": (["--"], False),
    "kgx": (["-e"], True),  # GNOME Console
    "ptyxis": (["--"], False),
    "konsole": (["-e"], False),
    "xfce4-terminal": (["-x"], False),
    "qterminal": (["-e"], False),
    "mate-terminal": (["-x"], False),
    "lxterminal": (["-e"], False),
    "terminator": (["-x"], False),
    "tilix": (["-e"], True),
    "kitty": ([], False),
    "alacritty": (["-e"], False),
    "wezterm": (["start", "--"], False),
    "foot": ([], False),
    "xterm": (["-e"], False),
    "urxvt": (["-e"], False),
    "st": (["-e"], False),
    "terminology": (["-e"], True),
    "sakura": (["-x"], True),
    "roxterm": (["-e"], False),
}

# Tried in this order. x-terminal-emulator is the Debian/Ubuntu/Kali "default terminal" choice.
_GUI_ORDER = [
    "x-terminal-emulator", "gnome-terminal", "kgx", "ptyxis", "konsole", "xfce4-terminal", "qterminal",
    "mate-terminal", "lxterminal", "terminator", "tilix", "kitty", "alacritty", "wezterm", "foot",
    "terminology", "sakura", "roxterm", "st", "xterm", "urxvt",
]


@dataclass(frozen=True)
class Candidate:
    name: str
    prefix: list[str]   # executable + options that come right before the command
    joined: bool        # True if the command must be passed as a single string


@dataclass
class LaunchResult:
    ok: bool
    terminal: str = ""
    message: str = ""


# ---------------------------------------------------------------------------
# The script that runs inside the terminal
# ---------------------------------------------------------------------------

# Fixed lines of the in-terminal script (raw: they contain shell quoting and backslashes).
#
# Colours match the dashboard's own theme (background #080b12, foreground
# #d7e0ea, accent #62ddff / rgb(98,221,255)) so a tool opened in a fallback
# terminal still feels like part of the same app rather than a bare,
# unthemed shell. Everything here is `printf`, never `echo` - POSIX printf
# is guaranteed to process \033 escapes in its own format string regardless
# of which shell is actually running the script, unlike plain `echo`, whose
# backslash handling differs between dash and bash. The OSC 10/11 colour
# line is best-effort: a terminal that doesn't understand it just ignores
# it, exactly like a terminal that doesn't understand the title-setting
# OSC 0 sequence below already does.
_SET_COLORS_LINE = r'''printf '\033]11;#080b12\007\033]10;#d7e0ea\007' 2>/dev/null'''
_TITLE_LINE = r'''printf '\033]0;%s\007' "$tool"'''
_RULE = "-" * 64
_BANNER_RULE = "printf '\\033[1;38;2;98;221;255m%s\\033[0m\\n' " + shlex.quote(_RULE)
_BANNER_LABEL = r'''printf '\033[1;38;2;98;221;255mMERGEXCYBE\033[0m \033[2m// %s\033[0m\n' "$tool"'''
_SHOW_COMMAND_LINE = r'''printf '\033[1m$ \033[1;38;2;231;244;255m%s\033[0m' "${exe##*/}"'''
_SHOW_ARGS_LINE = r'''for a in "$@"; do printf ' %s' "$a"; done'''
_HELP_FINISHED_LINE = (
    r'''printf "\033[2;38;2;98;221;255m[help finished: exit code %s. This is your normal shell now: '''
    r'''type the full command, or 'exit' to close.]\033[0m\n" "$rc"'''
)


def render_script(
    tool_name: str,
    executable: str,
    example: str = "",
    help_args: Sequence[str] | None = None,
    marker: str | None = None,
    notice: str = "",
) -> str:
    """Text of the script the terminal runs. ``help_args=None`` means: do not start the tool."""
    q = shlex.quote
    lines = ["#!/bin/sh"]
    if marker:
        lines.append(f": > {q(marker)}")  # proves to mergexcybe that the command really started
    lines += [
        'cd "${HOME:-/}" 2>/dev/null',
        f"tool={q(tool_name)}; exe={q(executable)}; example={q(example)}",
        _TITLE_LINE,
        _SET_COLORS_LINE,
        _BANNER_RULE,
        _BANNER_LABEL,
        _BANNER_RULE,
        "echo",
    ]
    if notice:
        lines += [f"echo {q(notice)}", "echo"]
    if help_args is None:
        lines.append(
            'printf "\\033[2m$tool has no safe command-line help (it is a GUI / server / interactive '
            'tool), so it was not started.\\033[0m\\n"'
        )
    else:
        lines += [
            ("set -- " + " ".join(q(a) for a in help_args)).rstrip(),
            _SHOW_COMMAND_LINE,
            _SHOW_ARGS_LINE,
            "echo",
            "echo",
            '"$exe" "$@"',
            "rc=$?",
            "echo",
            _HELP_FINISHED_LINE,
        ]
    lines += [
        '[ -n "$example" ] && printf "\\033[2mexample: %s\\033[0m\\n" "$example"',
        "sh=${SHELL:-}",
        '[ -x "$sh" ] || sh=$(command -v bash) || sh=/bin/sh',
        'exec "$sh" -i',
        "",
    ]
    return "\n".join(lines)


def prepare_script(
    tool_name: str,
    executable: str,
    example: str = "",
    help_args: Sequence[str] | None = None,
    with_marker: bool = True,
    notice: str = "",
) -> tuple[str, str, str]:
    """Write the script into a private temp dir. Returns (dir, script_path, marker_path)."""
    base = tempfile.gettempdir()
    if any(ch.isspace() for ch in base):  # some terminals re-split the command on spaces
        base = "/tmp"
    directory = tempfile.mkdtemp(prefix="mergexcybe-", dir=base)  # mode 0700
    script = os.path.join(directory, "run.sh")
    marker = os.path.join(directory, "started")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(render_script(tool_name, executable, example, help_args, marker if with_marker else None, notice))
    os.chmod(script, 0o600)
    return directory, script, marker


# ---------------------------------------------------------------------------
# Finding terminals
# ---------------------------------------------------------------------------

def _style_for(path: str, name: str) -> tuple[list[str], bool]:
    """Pick the right "run this command" syntax, looking through x-terminal-emulator symlinks."""
    for candidate in (name, os.path.basename(os.path.realpath(path))):
        key = candidate[: -len(".wrapper")] if candidate.endswith(".wrapper") else candidate
        if key in _STYLES:
            return _STYLES[key]
    return (["-e"], False)  # the de-facto convention


def has_display(env) -> bool:
    return bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))


def find_terminals(env=None) -> list[Candidate]:
    """Terminal launchers available here, best first. Empty if none can open a window."""
    env = os.environ if env is None else env
    path = env.get("PATH")
    found: list[Candidate] = []

    override = (env.get("MERGEXCYBE_TERMINAL") or env.get("TERMINAL") or "").strip()
    if override:
        try:
            parts = shlex.split(override)
        except ValueError:
            parts = []
        exe = shutil.which(parts[0], path=path) if parts else None
        if exe:
            style, joined = _style_for(exe, os.path.basename(parts[0]))
            found.append(Candidate(os.path.basename(parts[0]), [exe, *parts[1:], *style], joined))

    if has_display(env):
        for name in _GUI_ORDER:
            exe = shutil.which(name, path=path)
            if exe:
                style, joined = _style_for(exe, name)
                found.append(Candidate(name, [exe, *style], joined))

    if env.get("TMUX"):  # no display (e.g. over SSH) but inside tmux: open a tmux window
        exe = shutil.which("tmux", path=path)
        if exe:
            found.append(Candidate("tmux", [exe, "new-window"], True))
    return found


def build_argv(candidate: Candidate, script_path: str, title: str = "") -> list[str]:
    """Command line that makes ``candidate`` run ``/bin/sh <script_path>``."""
    inner = ["/bin/sh", script_path]
    if candidate.name == "tmux":
        return [*candidate.prefix, "-n", (title or "tool")[:20], shlex.join(inner)]
    if candidate.joined:
        return [*candidate.prefix, shlex.join(inner)]
    return [*candidate.prefix, *inner]


# ---------------------------------------------------------------------------
# Starting a window and checking that it really ran the command
# ---------------------------------------------------------------------------

def _reap(proc: subprocess.Popen, err) -> None:
    try:
        proc.wait()
    finally:
        err.close()


def _home(env=None) -> str | None:
    home = (env or {}).get("HOME") or os.path.expanduser("~")
    return home if os.path.isdir(home) else None


def _spawn(argv: list[str], env: dict[str, str], marker: str, timeout: float | None = None) -> tuple[bool, str]:
    err = tempfile.TemporaryFile()
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=err,
            env=env,
            cwd=_home(env),
            start_new_session=True,  # the window must outlive the dashboard
            close_fds=True,
        )
    except OSError as exc:
        err.close()
        return False, exc.strerror or str(exc)

    deadline = time.monotonic() + (START_TIMEOUT if timeout is None else timeout)
    while True:
        if os.path.exists(marker):  # the command is running inside the window
            threading.Thread(target=_reap, args=(proc, err), daemon=True).start()
            return True, ""
        code = proc.poll()
        if code is not None and code != 0:  # died: no window
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)

    detail_lines = []
    try:
        err.seek(0)
        detail_lines = err.read(2000).decode("utf-8", "replace").strip().splitlines()
    except (OSError, ValueError):
        pass
    if proc.poll() is None:  # opened, but never ran our command: close the stray window
        proc.terminate()
    threading.Thread(target=_reap, args=(proc, err), daemon=True).start()
    code = proc.poll()
    if detail_lines:
        return False, detail_lines[-1]
    if code not in (None, 0):
        return False, f"exited with code {code}"
    return False, "it did not run the command (no window, or it ignored the command)"


def _try(candidate: Candidate, script_args: dict, child_env: dict[str, str], timeout: float | None = None) -> tuple[bool, str]:
    directory, script, marker = prepare_script(**script_args)
    try:
        return _spawn(build_argv(candidate, script, script_args["tool_name"]), child_env, marker, timeout)
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _no_terminal_reason(env) -> str:
    if not has_display(env) and not env.get("TMUX"):
        return "no graphical display (DISPLAY / WAYLAND_DISPLAY is not set)"
    return "no terminal emulator found (install gnome-terminal, konsole or xterm, or set $TERMINAL)"


def open_tool_in_terminal(
    tool_name: str,
    executable: str,
    example: str = "",
    help_args: Sequence[str] | None = None,
    env=None,
) -> LaunchResult:
    """Open a new terminal window showing the tool's help.

    Blocks (up to START_TIMEOUT per terminal that fails); call it from a thread.
    """
    env = dict(os.environ if env is None else env)
    candidates = find_terminals(env)
    if not candidates:
        return LaunchResult(False, message=_no_terminal_reason(env))

    child_env = {k: v for k, v in env.items() if k not in ("COLUMNS", "LINES")}
    script_args = dict(tool_name=tool_name, executable=executable, example=example, help_args=help_args)
    failures = []
    for candidate in candidates:
        ok, detail = _try(candidate, script_args, child_env)
        if ok:
            return LaunchResult(True, terminal=candidate.name)
        failures.append(f"{candidate.name}: {detail}")
    return LaunchResult(False, message="could not open a terminal (" + "; ".join(failures) + ")")


# ---------------------------------------------------------------------------
# Diagnostics:  python -m mergexcybe.tui.launcher [--test]
# ---------------------------------------------------------------------------

def diagnose(env=None) -> str:
    env = dict(os.environ if env is None else env)
    root = hasattr(os, "geteuid") and os.geteuid() == 0
    lines = [
        "mergexcybe terminal check",
        f"  user              : {'root' if root else 'normal user'}",
        f"  DISPLAY           : {env.get('DISPLAY', '(not set)')}",
        f"  WAYLAND_DISPLAY   : {env.get('WAYLAND_DISPLAY', '(not set)')}",
        f"  XDG_SESSION_TYPE  : {env.get('XDG_SESSION_TYPE', '(not set)')}",
        f"  TMUX              : {'yes' if env.get('TMUX') else 'no'}",
        f"  SSH session       : {'yes' if env.get('SSH_CONNECTION') else 'no'}",
        f"  $TERMINAL         : {env.get('TERMINAL', '(not set)')}",
        f"  $MERGEXCYBE_TERMINAL: {env.get('MERGEXCYBE_TERMINAL', '(not set)')}",
    ]
    candidates = find_terminals(env)
    if candidates:
        lines.append("  terminals found   : " + ", ".join(f"{c.name} ({c.prefix[0]})" for c in candidates))
    else:
        lines.append(f"  terminals found   : none - {_no_terminal_reason(env)}")
        lines.append("  -> the dashboard will open the tool in THIS terminal instead.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    print(diagnose())
    if "--test" not in args:
        print("\nRun with --test to open a test window in each terminal found.")
        return 0
    env = dict(os.environ)
    candidates = find_terminals(env)
    if not candidates:
        return 1
    echo = shutil.which("echo") or "/bin/echo"
    print("\ntesting each terminal (a window should appear and print a line):")
    child_env = {k: v for k, v in env.items() if k not in ("COLUMNS", "LINES")}
    script_args = dict(
        tool_name="terminal-test", executable=echo, example="",
        help_args=["mergexcybe terminal test: if you can read this, this terminal works"],
    )
    working = 0
    for candidate in candidates:
        ok, detail = _try(candidate, script_args, child_env)
        working += ok
        print(f"  {candidate.name:<20} {'WORKS' if ok else 'FAILED: ' + detail}")
    print(f"\n{working} of {len(candidates)} terminals worked.")
    return 0 if working else 1


if __name__ == "__main__":
    sys.exit(main())
