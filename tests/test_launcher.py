"""Unit tests for the terminal launcher (script file, verified start, fallbacks, diagnostics)."""
from __future__ import annotations

import os
import shlex
import shutil
import stat
import subprocess
import time

import pytest

from mergexcybe.tui import launcher
from mergexcybe.tui.launcher import (
    Candidate, build_argv, diagnose, find_terminals, open_tool_in_terminal, prepare_script, render_script,
)

SLEEP, PS, TR = (shutil.which(x) for x in ("sleep", "ps", "tr"))

# A fake terminal that behaves like a real one: skips its own options (-e / -x / --) and runs the command.
RUNS_COMMAND = '#!/bin/sh\nwhile [ "${1#-}" != "$1" ]; do shift; done\nexec "$@" >/dev/null 2>&1 </dev/null\n'
RUNS_JOINED_COMMAND = '#!/bin/sh\nwhile [ "${1#-}" != "$1" ]; do shift; done\nexec /bin/sh -c "$1" >/dev/null 2>&1 </dev/null\n'


@pytest.fixture(autouse=True)
def fast_timeout(monkeypatch):
    monkeypatch.setattr(launcher, "START_TIMEOUT", 1.5)


def make_exe(directory, name, body="#!/bin/sh\nexit 0\n"):
    path = directory / name
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


@pytest.fixture
def bin_env(tmp_path):
    d = tmp_path / "bin"
    d.mkdir()
    return d, (lambda **extra: {"PATH": str(d), "DISPLAY": ":1", "HOME": str(tmp_path), **extra})


# ------------------------------------------------------------------ finding terminals
def test_no_display_and_no_tmux_means_no_terminal(bin_env):
    d, env = bin_env
    make_exe(d, "xterm")
    assert find_terminals({"PATH": str(d)}) == []
    result = open_tool_in_terminal("t", "/bin/true", env={"PATH": str(d)})
    assert not result.ok and "no graphical display" in result.message


def test_display_but_no_emulator_installed(bin_env):
    d, env = bin_env
    result = open_tool_in_terminal("t", "/bin/true", env=env())
    assert not result.ok and "no terminal emulator found" in result.message


def test_preference_order_and_override(bin_env):
    d, env = bin_env
    for n in ("xterm", "gnome-terminal", "konsole"):
        make_exe(d, n)
    assert [c.name for c in find_terminals(env())] == ["gnome-terminal", "konsole", "xterm"]
    found = find_terminals(env(TERMINAL="xterm"))
    assert found[0].name == "xterm" and len(found) == 4
    found = find_terminals(env(MERGEXCYBE_TERMINAL="konsole", TERMINAL="xterm"))
    assert found[0].name == "konsole"
    found = find_terminals(env(TERMINAL="konsole --profile hacking"))
    assert found[0].prefix[1:] == ["--profile", "hacking", "-e"]
    assert [c.name for c in find_terminals(env(TERMINAL="does-not-exist"))][0] == "gnome-terminal"


def test_tmux_used_only_without_display_or_as_last_resort(bin_env):
    d, env = bin_env
    make_exe(d, "tmux")
    assert [c.name for c in find_terminals({"PATH": str(d), "TMUX": "/tmp/x,1,0"})] == ["tmux"]
    make_exe(d, "xterm")
    assert [c.name for c in find_terminals(env(TMUX="/tmp/x,1,0"))] == ["xterm", "tmux"]
    assert [c.name for c in find_terminals(env())] == ["xterm"]


@pytest.mark.parametrize("name,expected_prefix,joined", [
    ("gnome-terminal", ["--"], False), ("kgx", ["-e"], True), ("ptyxis", ["--"], False),
    ("konsole", ["-e"], False), ("xfce4-terminal", ["-x"], False), ("qterminal", ["-e"], False),
    ("mate-terminal", ["-x"], False), ("lxterminal", ["-e"], False), ("terminator", ["-x"], False),
    ("tilix", ["-e"], True), ("kitty", [], False), ("alacritty", ["-e"], False),
    ("wezterm", ["start", "--"], False), ("foot", [], False), ("xterm", ["-e"], False),
    ("urxvt", ["-e"], False), ("st", ["-e"], False), ("terminology", ["-e"], True),
    ("sakura", ["-x"], True), ("roxterm", ["-e"], False),
])
def test_command_syntax_per_terminal(bin_env, name, expected_prefix, joined):
    d, env = bin_env
    exe = make_exe(d, name)
    cand = find_terminals(env())[0]
    assert cand.name == name and cand.prefix == [str(exe), *expected_prefix] and cand.joined is joined
    argv = build_argv(cand, "/tmp/mergexcybe-abc/run.sh")
    if joined:      # one string, for terminals whose -e takes a single command line
        assert argv == [*cand.prefix, "/bin/sh /tmp/mergexcybe-abc/run.sh"]
    else:           # short and space-free: the form every terminal handles
        assert argv == [*cand.prefix, "/bin/sh", "/tmp/mergexcybe-abc/run.sh"]


def test_tmux_command(bin_env):
    d, env = bin_env
    make_exe(d, "tmux")
    cand = find_terminals({"PATH": str(d), "TMUX": "x"})[0]
    argv = build_argv(cand, "/tmp/x/run.sh", "nmap")
    assert argv[1:4] == ["new-window", "-n", "nmap"] and argv[4] == "/bin/sh /tmp/x/run.sh"


def test_x_terminal_emulator_symlink_is_resolved_to_the_real_terminal(bin_env):
    d, env = bin_env
    make_exe(d, "gnome-terminal.wrapper")
    (d / "x-terminal-emulator").symlink_to(d / "gnome-terminal.wrapper")
    cand = find_terminals(env())[0]
    assert cand.name == "x-terminal-emulator" and cand.prefix[1:] == ["--"]
    make_exe(d, "tilix")
    (d / "x-terminal-emulator").unlink()
    (d / "x-terminal-emulator").symlink_to(d / "tilix")
    assert find_terminals(env())[0].joined is True


# ------------------------------------------------------------------ the script that runs in the terminal
def run_script(text, tmp_path, stdin="exit\n", shell="/bin/sh"):
    script = tmp_path / "script.sh"
    script.write_text(text)
    return subprocess.run(["/bin/sh", str(script)], input=stdin, capture_output=True, text=True, timeout=20,
                          env={"PATH": os.environ["PATH"], "SHELL": shell, "HOME": str(tmp_path)})


def test_script_shows_the_tools_help_then_leaves_a_working_shell(tmp_path):
    tool = make_exe(tmp_path, "mytool", "#!/bin/sh\necho HELP-TEXT argc=$# arg1=$1\nexit 7\n")
    done = run_script(render_script("mytool", str(tool), "mytool -x <t>", ["--help"]), tmp_path,
                      stdin="echo typed-by-user\nexit\n")
    out = done.stdout
    assert "$ mytool --help" in out                                    # the command being shown, like a typed one
    assert "HELP-TEXT argc=1 arg1=--help" in out                       # the flag reached the tool as ONE argument
    assert "help finished: exit code 7" in out
    assert "mergexcybe ::" not in out                                  # no branding banner any more
    assert out.index("$ mytool --help") < out.index("HELP-TEXT") < out.index("help finished") < out.index("example: mytool -x <t>")
    assert "typed-by-user" in out and done.returncode == 0             # the shell afterwards is interactive


def test_script_uses_the_manifests_own_help_flags(tmp_path):
    tool = make_exe(tmp_path, "t", "#!/bin/sh\necho got:$*\n")
    assert "got:-Help" in run_script(render_script("nikto", str(tool), "", ["-Help"]), tmp_path).stdout
    assert "got:-h" in run_script(render_script("radare2", str(tool), "", ["-h"]), tmp_path).stdout
    assert "got:\n" in run_script(render_script("x", str(tool), "", []), tmp_path).stdout    # [] = run bare
    out = run_script(render_script("x", str(tool), "", ["--flag", "two words"]), tmp_path).stdout
    assert "got:--flag two words" in out and "$ t --flag two words" in out


def test_script_does_not_start_tools_without_safe_help(tmp_path):
    marker = tmp_path / "started"
    tool = make_exe(tmp_path, "ghidraRun", f"#!/bin/sh\ntouch {marker}\necho GUI-STARTED\n")
    done = run_script(render_script("ghidra", str(tool), "ghidraRun", None), tmp_path)
    assert not marker.exists() and "GUI-STARTED" not in done.stdout
    assert "ghidra has no safe command-line help" in done.stdout and "was not started" in done.stdout
    assert "example: ghidraRun" in done.stdout and done.returncode == 0


def test_script_starts_in_the_home_directory_not_the_project(tmp_path):
    tool = make_exe(tmp_path, "t", "#!/bin/sh\necho CWD=$(pwd)\n")
    out = run_script(render_script("t", str(tool), "", []), tmp_path).stdout
    assert f"CWD={tmp_path}" in out


def test_script_prints_the_notice_and_creates_the_marker(tmp_path):
    tool = make_exe(tmp_path, "t", "#!/bin/sh\necho hi\n")
    marker = tmp_path / "started"
    out = run_script(render_script("t", str(tool), "", [], marker=str(marker), notice="no window (why); it's fine"), tmp_path).stdout
    assert marker.exists() and "no window (why); it's fine" in out and out.index("it's fine") < out.index("$ t")


def test_script_survives_bad_shell_variable_and_missing_example(tmp_path):
    tool = make_exe(tmp_path, "t", "#!/bin/sh\necho hi\n")
    done = run_script(render_script("t", str(tool), "", []), tmp_path, shell="/does/not/exist")
    assert "hi" in done.stdout and "example:" not in done.stdout and done.returncode == 0


def test_script_treats_every_value_as_data_not_code(tmp_path):
    hostile = "x'; echo INJECTED1; echo '"
    tool = make_exe(tmp_path, "my tool; echo INJECTED2", "#!/bin/sh\necho args=$#\nfor a in \"$@\"; do echo \"A<$a>\"; done\n")
    text = render_script(hostile, str(tool), "$(echo INJECTED3) `echo INJECTED4`",
                         ["--help; echo INJECTED5", "$(echo INJECTED6)", "a b", "it's"],
                         marker=str(tmp_path / "m x"), notice="n'; echo INJECTED7; '")
    lines = run_script(text, tmp_path).stdout.splitlines()
    assert "args=4" in lines and "A<--help; echo INJECTED5>" in lines and "A<$(echo INJECTED6)>" in lines
    assert "A<a b>" in lines and "A<it's>" in lines
    assert not any(l.strip().startswith("INJECTED") for l in lines)        # nothing was executed as code
    assert (tmp_path / "m x").exists()


def test_prepare_script_is_private(tmp_path):
    directory, script, marker = prepare_script("t", "/bin/true", "ex", ["--help"])
    try:
        assert stat.S_IMODE(os.stat(directory).st_mode) == 0o700
        assert stat.S_IMODE(os.stat(script).st_mode) == 0o600
        assert os.path.dirname(script) == directory == os.path.dirname(marker) and " " not in script
        assert shlex.quote(marker) in open(script).read()
    finally:
        shutil.rmtree(directory)
    d2, s2, _ = prepare_script("t", "/bin/true", with_marker=False)
    try:
        assert ": > " not in open(s2).read()                           # no marker line when not asked for
    finally:
        shutil.rmtree(d2)


# ------------------------------------------------------------------ opening windows
def test_terminal_that_runs_the_command_is_used(bin_env, tmp_path):
    d, env = bin_env
    make_exe(d, "xterm", RUNS_COMMAND)
    result = open_tool_in_terminal("t", "/bin/true", env=env(), help_args=["--help"])
    assert result.ok and result.terminal == "xterm"


def test_joined_command_terminals_work_too(bin_env):
    d, env = bin_env
    make_exe(d, "tilix", RUNS_JOINED_COMMAND)
    result = open_tool_in_terminal("t", "/bin/true", env=env(), help_args=["--help"])
    assert result.ok and result.terminal == "tilix"


def test_dead_terminal_is_skipped_and_next_one_is_used(bin_env):
    d, env = bin_env
    make_exe(d, "gnome-terminal", "#!/bin/sh\necho 'Cannot open display' >&2\nexit 1\n")
    make_exe(d, "konsole", RUNS_COMMAND)
    result = open_tool_in_terminal("t", "/bin/true", env=env(), help_args=["--help"])
    assert result.ok and result.terminal == "konsole"


def test_terminal_that_opens_but_ignores_the_command_is_detected(bin_env, tmp_path):
    """The failure mode that matters: a window appears, but our command never runs in it."""
    d, env = bin_env
    pidfile = tmp_path / "ignorer.pid"
    make_exe(d, "gnome-terminal", f"#!/bin/sh\necho $$ > {pidfile}\nexec {SLEEP} 30\n")   # opens, ignores the command
    make_exe(d, "konsole", RUNS_COMMAND)
    t0 = time.monotonic()
    result = open_tool_in_terminal("t", "/bin/true", env=env(), help_args=["--help"])
    assert result.ok and result.terminal == "konsole"                  # fell through to a terminal that works
    assert time.monotonic() - t0 < 10
    pid = int(pidfile.read_text())
    time.sleep(0.5)
    assert not os.path.exists(f"/proc/{pid}") or open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] == "Z", \
        "the useless stray window was left running"


def test_all_terminals_failing_reports_every_reason(bin_env):
    d, env = bin_env
    make_exe(d, "gnome-terminal", "#!/bin/sh\necho 'no display here' >&2\nexit 1\n")
    make_exe(d, "xterm", f"#!/bin/sh\nexec {SLEEP} 30\n")               # ignores the command
    result = open_tool_in_terminal("t", "/bin/true", env=env())
    assert not result.ok
    assert "gnome-terminal: no display here" in result.message and "xterm:" in result.message
    assert "did not run the command" in result.message


def test_long_running_terminal_counts_as_opened(bin_env):
    d, env = bin_env
    make_exe(d, "xterm", RUNS_COMMAND.replace('exec "$@"', '"$@"; ' + SLEEP + " 2; true #"))
    assert open_tool_in_terminal("t", "/bin/true", env=env(), help_args=[]).ok


def test_window_runs_in_its_own_session_and_in_the_home_directory(bin_env, tmp_path):
    d, env = bin_env
    info = tmp_path / "info"
    make_exe(d, "xterm", f'#!/bin/sh\necho "$$ $({PS} -o pgid= -p $$ | {TR} -d " ") $({PS} -o sid= -p $$ | {TR} -d " ") $(pwd)" > {info}\n'
                         + RUNS_COMMAND.split("\n", 1)[1])
    assert open_tool_in_terminal("t", "/bin/true", env=env(), help_args=[]).ok
    pid, pgid, sid, cwd = info.read_text().split(None, 3)
    assert pid == pgid == sid and int(sid) != os.getsid(0)             # own session: not killed with the dashboard
    assert cwd.strip() == str(tmp_path)                                 # HOME, not the directory mergexcybe runs in


def test_temp_script_is_cleaned_up(bin_env, tmp_path, monkeypatch):
    d, env = bin_env
    make_exe(d, "xterm", RUNS_COMMAND)
    base = tmp_path / "tmp"
    base.mkdir()
    monkeypatch.setattr(launcher.tempfile, "tempdir", str(base))
    assert open_tool_in_terminal("t", "/bin/true", env=env(), help_args=[]).ok
    assert list(base.iterdir()) == []


# ------------------------------------------------------------------ diagnostics
def test_diagnose_reports_the_environment(bin_env):
    d, env = bin_env
    make_exe(d, "xterm")
    text = diagnose(env(XDG_SESSION_TYPE="x11"))
    assert "DISPLAY           : :1" in text and "XDG_SESSION_TYPE  : x11" in text and "xterm" in text
    none = diagnose({"PATH": str(d)})
    assert "none - no graphical display" in none and "THIS terminal" in none


def test_main_test_mode_reports_which_terminals_work(bin_env, capsys, monkeypatch):
    d, env = bin_env
    make_exe(d, "gnome-terminal", "#!/bin/sh\nexit 1\n")
    make_exe(d, "xterm", RUNS_COMMAND)
    for k, v in env().items():
        monkeypatch.setenv(k, v)
    assert launcher.main(["--test"]) == 0
    out = capsys.readouterr().out
    assert "gnome-terminal" in out and "FAILED" in out and "xterm" in out and "WORKS" in out and "1 of 2 terminals worked" in out
    assert launcher.main([]) == 0
