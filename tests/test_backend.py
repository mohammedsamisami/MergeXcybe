"""Backend tests: ManagedProcess, argument/limit parsing, output sanitising, install resolution."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
import time

import pytest

from mergexcybe.core import runner
from mergexcybe.core.installer import describe_install, install_tool_async, resolve_install_argv
from mergexcybe.core.manifest import ToolEntry, find_tool
from mergexcybe.core.runner import COMPLETED, ERROR, FAILED, STOPPED, TIMEOUT, ManagedProcess
from mergexcybe.tui.execution import (
    Job, JobKind, JobStatus, OutputLine, parse_arguments, render_output_line, sanitize_line, validate_limits,
)


def run(coro):
    return asyncio.run(coro)


def proc_state(pid: int) -> str:
    try:
        return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError:
        return "gone"


# ---------------------------------------------------------------- parsing / validation
def test_parse_arguments_is_shell_free():
    assert parse_arguments("-sV -T4 192.168.0.1") == ["-sV", "-T4", "192.168.0.1"]
    assert parse_arguments("--name 'two words' \"x y\"") == ["--name", "two words", "x y"]
    # shell metacharacters are inert literals, never operators
    assert parse_arguments("a; rm -rf / && echo $(id) | cat > /tmp/x") == [
        "a;", "rm", "-rf", "/", "&&", "echo", "$(id)", "|", "cat", ">", "/tmp/x"]
    assert parse_arguments("") == []


@pytest.mark.parametrize("bad", ["'unterminated", 'say "hi', "a\x00b"])
def test_parse_arguments_rejects_malformed(bad):
    with pytest.raises(ValueError):
        parse_arguments(bad)


def test_validate_limits():
    assert validate_limits("300", "1024", "600") == (300, 1024, 600)
    assert validate_limits(" 5 ", "64", "9") == (5, 64, 9)
    for args, word in [(("", "1", "1"), "CPU"), (("0", "1", "1"), "CPU"), (("x", "1", "1"), "CPU"),
                       (("1", "-5", "1"), "Memory"), (("1", "1", "99999999999"), "Timeout")]:
        with pytest.raises(ValueError, match=word):
            validate_limits(*args)


def test_defaults_match_cli():
    assert (runner.DEFAULT_CPU_SECONDS, runner.DEFAULT_MEMORY_MB, runner.DEFAULT_WALLCLOCK_SECONDS) == (300, 1024, 600)
    from click.testing import CliRunner
    from mergexcybe.cli import main
    out = CliRunner().invoke(main, ["--no-banner", "run", "--help"]).output
    assert "300" in out and "1024" in out and "600" in out


# ---------------------------------------------------------------- output sanitising
def test_sanitize_strips_dangerous_sequences_but_keeps_colour():
    assert sanitize_line("progress 10%\rprogress 100%") == "progress 100%"
    assert sanitize_line("windows line\r") == "windows line"
    assert sanitize_line("\x1b]0;evil title\x07\x1b[2Jcleaned") == "cleaned"
    assert sanitize_line("a\x00b\x07c\x08d") == "abcd"
    assert sanitize_line("\x1b[31mred\x1b[0m") == "\x1b[31mred\x1b[0m"          # SGR kept
    assert sanitize_line("\x1b[1;1Hhome") == "home"                              # cursor move dropped
    assert sanitize_line("tab\tstays") == "tab\tstays"


def test_render_never_parses_markup():
    for raw in ["[/admin]", "[bold]x[/bold]", "[+] found", "[red", "[/]"]:
        text = render_output_line(OutputLine("stdout", raw))
        assert text.plain == raw
    coloured = render_output_line(OutputLine("stdout", "\x1b[31mred\x1b[0m ok"))
    assert coloured.plain == "red ok" and coloured.spans


def test_job_line_assembly_across_chunks():
    job = Job(1, JobKind.RUN, "t", "cmd")
    seen = []
    job.subscribe(lambda j, lines: seen.extend(l.text for l in lines))
    job.feed("stdout", "hel")
    job.feed("stdout", "lo\nwor")
    job.feed("stdout", "ld\nlast-no-newline")
    assert seen == ["hello", "world"]
    job.flush_partials()
    assert seen == ["hello", "world", "last-no-newline"]
    job.feed("stderr", "e1\n")
    assert job.lines[-1] == OutputLine("stderr", "e1")


def test_job_buffer_is_bounded():
    job = Job(1, JobKind.RUN, "t", "cmd")
    job.feed("stdout", "x\n" * (Job.MAX_LINES + 500))
    assert len(job.lines) == Job.MAX_LINES


# ---------------------------------------------------------------- ManagedProcess
def test_streams_output_and_reports_success():
    got = []
    r = run(ManagedProcess(["sh", "-c", "echo out; echo err >&2"], cpu_seconds=10, memory_bytes=1 << 30,
                           wallclock_seconds=10).run(lambda s, t: got.append((s, t))))
    assert (r.status, r.exit_code) == (COMPLETED, 0)
    assert ("stdout", "out\n") in got and ("stderr", "err\n") in got


def test_output_is_live_not_buffered_until_exit():
    async def go():
        stamps = []
        t0 = time.monotonic()
        await ManagedProcess(["sh", "-c", "echo first; sleep 1; echo last"]).run(
            lambda s, t: stamps.append((time.monotonic() - t0, t.strip())))
        return stamps
    stamps = run(go())
    assert stamps[0][1] == "first" and stamps[0][0] < 0.5
    assert stamps[-1][1] == "last" and stamps[-1][0] > 0.9


def test_event_loop_stays_responsive_while_tool_runs():
    async def go():
        lags = []

        async def ticker():
            while True:
                a = time.monotonic()
                await asyncio.sleep(0.02)
                lags.append(time.monotonic() - a - 0.02)
        t = asyncio.ensure_future(ticker())
        await ManagedProcess(["sh", "-c", "for i in $(seq 1 20000); do echo line $i; done; sleep 0.5"]).run(lambda s, x: None)
        t.cancel()
        return max(lags)
    assert run(go()) < 0.25


def test_nonzero_exit_is_failed_with_code():
    r = run(ManagedProcess(["sh", "-c", "exit 7"]).run(lambda s, t: None))
    assert (r.status, r.exit_code) == (FAILED, 7) and "7" in r.message


def test_crash_is_reported_as_signal():
    r = run(ManagedProcess(["sh", "-c", "kill -SEGV $$"]).run(lambda s, t: None))
    assert r.status == FAILED and r.exit_code == -11 and "SIGSEGV" in r.message


def test_stop_terminates_whole_process_group_and_reaps():
    async def go():
        out = []
        p = ManagedProcess(["sh", "-c", "sleep 300 & echo gc=$!; sleep 300"])
        task = asyncio.ensure_future(p.run(lambda s, t: out.append(t)))
        for _ in range(100):
            await asyncio.sleep(0.05)
            if out:
                break
        gc, pid = int(out[0].strip().split("=")[1]), p.pid
        assert proc_state(pid) not in ("gone", "Z") and proc_state(gc) not in ("gone", "Z")
        t0 = time.monotonic()
        p.stop()
        r = await task
        await asyncio.sleep(0.2)
        return r, proc_state(pid), proc_state(gc), time.monotonic() - t0
    r, parent, grandchild, took = run(go())
    assert r.status == STOPPED and took < 2.5
    assert parent == "gone"                      # reaped: no zombie
    assert grandchild in ("gone", "Z")           # killed with the group (init reaps orphans)


def test_stop_escalates_to_sigkill_when_sigterm_is_ignored():
    async def go():
        out = []
        p = ManagedProcess(["sh", "-c", "trap '' TERM; echo ready; while true; do sleep 0.1; done"])
        p.GRACE_SECONDS = 0.5
        task = asyncio.ensure_future(p.run(lambda s, t: out.append(t)))
        while not out:
            await asyncio.sleep(0.05)
        p.stop()
        return await task
    r = run(go())
    assert r.status == STOPPED and r.exit_code == -9


def test_stop_is_idempotent_and_safe_before_start():
    p = ManagedProcess(["sleep", "30"])
    p.stop(); p.stop()
    assert run(p.run(lambda s, t: None)).status == STOPPED


def test_wallclock_timeout():
    t0 = time.monotonic()
    r = run(ManagedProcess(["sleep", "30"], wallclock_seconds=1).run(lambda s, t: None))
    assert r.status == TIMEOUT and "1s" in r.message and time.monotonic() - t0 < 5


def test_cpu_limit_is_enforced():
    r = run(ManagedProcess([sys.executable, "-c", "while True: pass"], cpu_seconds=1, memory_bytes=1 << 30,
                           wallclock_seconds=30).run(lambda s, t: None))
    assert r.status == FAILED and r.exit_code in (-9, -24) and "CPU" in r.message


def test_memory_limit_is_enforced():
    out = []
    r = run(ManagedProcess([sys.executable, "-c", "x = bytearray(600*1024*1024); print('allocated')"],
                           cpu_seconds=30, memory_bytes=200 << 20, wallclock_seconds=30).run(lambda s, t: out.append(t)))
    assert r.status == FAILED and not any("allocated" in o for o in out)


def test_limits_actually_applied_to_child():
    out = []
    run(ManagedProcess([sys.executable, "-c", "import resource;print(resource.getrlimit(resource.RLIMIT_CPU), resource.getrlimit(resource.RLIMIT_AS))"],
                       cpu_seconds=42, memory_bytes=3 << 30, wallclock_seconds=30).run(lambda s, t: out.append(t)))
    text = "".join(out)  # chunk boundaries are arbitrary
    assert "(42, 42)" in text and str(3 << 30) in text


def test_error_paths_do_not_raise():
    assert run(ManagedProcess(["/nonexistent/tool"]).run(lambda s, t: None)).status == ERROR
    r = run(ManagedProcess(["/nonexistent/tool"]).run(lambda s, t: None))
    assert r.exit_code == 127 and "not found" in r.message
    assert run(ManagedProcess(["echo", "a\x00b"]).run(lambda s, t: None)).status == ERROR


def test_permission_denied(tmp_path):
    f = tmp_path / "noexec"
    f.write_text("#!/bin/sh\necho hi\n")
    f.chmod(0o644)
    r = run(ManagedProcess([str(f)]).run(lambda s, t: None))
    assert r.status == ERROR and r.exit_code == 126 and "Permission denied" in r.message


def test_limit_above_hard_limit_is_reported_not_raised():
    import resource
    soft, hard = resource.getrlimit(resource.RLIMIT_CPU)
    if os.geteuid() == 0:
        pytest.skip("root may raise hard limits")
    r = run(ManagedProcess(["true"], cpu_seconds=10**9, memory_bytes=1 << 30).run(lambda s, t: None))
    assert r.status in (COMPLETED, ERROR)


def test_consumer_exception_does_not_stall_the_pipe():
    def bad(stream, text):
        raise RuntimeError("ui bug")
    r = run(ManagedProcess(["sh", "-c", "seq 1 50000"]).run(bad))
    assert r.status == COMPLETED


def test_cancellation_kills_the_child():
    async def go():
        p = ManagedProcess(["sleep", "300"])
        task = asyncio.ensure_future(p.run(lambda s, t: None))
        await asyncio.sleep(0.3)
        pid = p.pid
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.3)
        return proc_state(pid)
    assert run(go()) in ("gone", "Z")


def test_invalid_utf8_is_replaced_not_fatal():
    out = []
    run(ManagedProcess(["sh", "-c", r"printf '\377\376ok\n'"]).run(lambda s, t: out.append(t)))
    assert "ok" in "".join(out)


# ---------------------------------------------------------------- installer helpers
# Tools whose real upstream install path is inherently multi-step - download a GitHub release
# asset and unpack/symlink it, or run an official curl-pipe installer script - so
# `resolve_install_argv` correctly routes them through `/bin/sh -c` instead of a single exec'd
# argv. Every other manifest entry is still held to the original "never needs a shell" bar.
# (kismet and osquery used to be here: they add a third-party apt repository, which now goes
# through the `apt-repo` helper - key verified, repo probed, rolled back on failure - instead
# of a curl|gpg|tee one-liner. git and pip installs likewise run through helpers.)
SHELL_REQUIRED_INSTALLS = {
    "chainsaw", "grype", "jadx", "metasploit-framework",
    "phoneinfoga", "sliver", "syft", "trivy", "velociraptor",
    "bearer", "horusec", "kubescape", "steampipe", "trufflehog",
}


def test_every_real_manifest_install_command_resolves_without_a_shell():
    from mergexcybe.core.manifest import load_manifest
    for tool in load_manifest():
        for pm in ("apt", "dnf", "pacman"):
            argv = resolve_install_argv(tool, pm)
            if argv is None:  # no method for this package manager: both helpers must agree
                assert describe_install(tool, pm) is None
                continue
            if tool.name in SHELL_REQUIRED_INSTALLS:
                assert argv[0] == "/bin/sh", (tool.name, pm, argv)
            else:
                assert argv[0] != "/bin/sh", (tool.name, pm, argv)
            assert describe_install(tool, pm)


def test_shell_only_used_when_operators_present():
    mk = lambda cmd: ToolEntry("x", "c", "d", "", "x", {"cmd": cmd})
    assert resolve_install_argv(mk("echo a && echo b"), "apt") == ["/bin/sh", "-c", "echo a && echo b"]
    assert resolve_install_argv(mk("echo 'a && b'"), "apt") == ["echo", "a && b"]
    assert resolve_install_argv(mk("env X=1 go install pkg@latest"), "apt") == ["env", "X=1", "go", "install", "pkg@latest"]
    with pytest.raises(ValueError):
        resolve_install_argv(mk("echo 'oops"), "apt")


def test_install_async_logs_and_streams(tmp_path, monkeypatch):
    import mergexcybe.core.logger as lg
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "l" / "m.db")
    marker = tmp_path / "marker"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    # a realistic installer: it really puts the tool on PATH
    tool = ToolEntry("faketool", "c", "d", "", "faketool-bin",
                     {"cmd": f"sh -c 'echo hi; touch {marker}; cp /bin/true {bindir}/faketool-bin'"})
    lines = []
    ok = run(install_tool_async(tool, "apt", lambda s, t: lines.append((s, t))))
    assert ok and marker.exists()
    assert any(s == "stdout" and "hi" in t for s, t in lines)
    assert any(s == "system" and "installed" in t for s, t in lines)
    rows = sqlite3.connect(tmp_path / "l" / "m.db").execute("select action,target,status,exit_code from actions").fetchall()
    assert rows == [("install", "faketool", "ok", 0)]


def test_install_async_does_not_claim_success_when_tool_still_missing(tmp_path, monkeypatch):
    import mergexcybe.core.logger as lg
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "l" / "m.db")
    # like the real `ghidra` manifest entry: the "installer" only prints instructions
    tool = ToolEntry("ghostly", "c", "d", "", "no-such-bin-qqq", {"cmd": "echo 'download it manually'"})
    lines = []
    assert run(install_tool_async(tool, "apt", lambda s, t: lines.append((s, t)))) is True   # command exit 0, as in the CLI
    system = " ".join(t for s, t in lines if s == "system")
    assert "still show as MISSING" in system and "installed" not in system.replace("MISSING", "")


def test_install_async_failure_skip_and_no_method(tmp_path, monkeypatch):
    import mergexcybe.core.logger as lg
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "l" / "m.db")
    bad = ToolEntry("bad", "c", "d", "", "no-such-bin-xyz", {"cmd": "sh -c 'echo kaboom >&2; exit 4'"})
    none = ToolEntry("none", "c", "d", "", "no-such-bin-abc", {})
    present = ToolEntry("present", "c", "d", "", "sh", {"cmd": "false"})
    lines = []
    cb = lambda s, t: lines.append((s, t))
    assert run(install_tool_async(bad, "apt", cb)) is False
    assert run(install_tool_async(none, "apt", cb)) is False
    assert run(install_tool_async(present, "apt", cb)) is True              # already installed -> skipped
    text = " ".join(t for _, t in lines)
    assert "kaboom" in text and "install failed" in text and "no install method" in text and "already installed" in text
    rows = sqlite3.connect(tmp_path / "l" / "m.db").execute("select target,status from actions order by id").fetchall()
    assert rows == [("bad", "failed"), ("none", "no-method"), ("present", "skipped")]


# ---------------------------------------------------------------- logger hardening
def test_log_action_survives_unwritable_log_dir(monkeypatch, capsys):
    import pathlib
    import mergexcybe.core.logger as lg
    monkeypatch.setattr(lg, "DB_PATH", pathlib.Path("/proc/definitely/not/writable/m.db"))
    lg.log_action("run", "x", "exit=0", 0)          # used to raise FileNotFoundError / PermissionError
    assert "could not write log entry" in capsys.readouterr().out


# ---------------------------------------------------------------- manifest
def test_manifest_help_args_schema():
    assert find_tool("nmap").help_args == ["--help"]          # default
    assert find_tool("nikto").help_args == ["-Help"]
    assert find_tool("radare2").help_args == ["-h"]
    for gui in ("ghidra", "autopsy", "guymager", "pwndbg"):
        assert find_tool(gui).help_args is None
    assert ToolEntry.from_dict("pentest", {"name": "n"}).help_args == ["--help"]


# ---------------------------------------------------------------- bulk install UX
def test_install_command_preview_stays_readable_at_scale():
    from mergexcybe.tui.execution import _install_command_preview
    assert _install_command_preview("install", ["nmap"]) == "install nmap"
    assert _install_command_preview("install", ["nmap", "sqlmap"]) == "install nmap sqlmap"
    names = [f"tool{i}" for i in range(388)]
    preview = _install_command_preview("install", names)
    assert preview == "install 388 tools (tool0, tool1, tool2, tool3, tool4, and 383 more)"
    assert len(preview) < 200          # must never again fill the whole screen with every name


def test_bulk_install_status_reflects_partial_success(tmp_path, monkeypatch):
    import mergexcybe.core.logger as lg
    from mergexcybe.tui.execution import JobManager, JobKind
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "l" / "m.db")

    def tool(name, ok):
        return ToolEntry(name, "c", "d", "", f"no-such-bin-{name}", {"cmd": "true" if ok else "false"})

    mgr = JobManager(app=None)

    all_ok = [tool("a", True), tool("b", True), tool("c", True)]
    job = mgr._new_job(JobKind.INSTALL, "x", "install a b c")
    run(mgr._install_tools(job, all_ok, "apt", False))
    assert job.status is JobStatus.COMPLETED

    all_bad = [tool("d", False), tool("e", False)]
    job = mgr._new_job(JobKind.INSTALL, "x", "install d e")
    run(mgr._install_tools(job, all_bad, "apt", False))
    assert job.status is JobStatus.FAILED
    assert "all 2" in job.message

    mixed = [tool("f", True), tool("g", False), tool("h", True), tool("i", False), tool("j", True)]
    job = mgr._new_job(JobKind.INSTALL, "x", "install f g h i j")
    run(mgr._install_tools(job, mixed, "apt", False))
    assert job.status is JobStatus.PARTIAL          # NOT the same red FAILED as "everything failed"
    # these `cmd` tools "succeed" but are not on PATH afterwards, and the summary must say so
    # instead of calling them installed
    assert job.message == "5 processed: 3 set up but not detected on PATH, 2 failed"


# ---------------------------------------------------------------- external-terminal launcher
def test_render_script_is_valid_posix_shell(tmp_path):
    import subprocess
    from mergexcybe.tui.launcher import render_script

    cases = [
        dict(tool_name="sqlmap", executable="/usr/bin/sqlmap", example="sqlmap -u <url> --batch",
             help_args=["--help"], marker=str(tmp_path / "m1"), notice=""),
        dict(tool_name="wireshark", executable="/usr/bin/wireshark", example="",
             help_args=None, marker=str(tmp_path / "m2"), notice="opens its own GUI window"),
        dict(tool_name="weird name with 'quotes' & $(stuff)", executable="/bin/true", example="",
             help_args=["-h"], marker=None, notice="a tool name that is actively trying to break quoting"),
    ]
    for kwargs in cases:
        script = render_script(**kwargs)
        path = tmp_path / "script.sh"
        path.write_text(script)
        result = subprocess.run(["sh", "-n", str(path)], capture_output=True, text=True)
        assert result.returncode == 0, (kwargs["tool_name"], result.stderr)
        # the banner and styling must never depend on anything user/tool-controlled
        # being safely embeddable - only $tool (already shell-quoted) is interpolated
        assert "MERGEXCYBE" in script
