"""End-to-end TUI tests: drive the real Textual app with Pilot against real subprocesses."""
from __future__ import annotations

import asyncio
import os
import shutil
import sqlite3
import time

import pytest
from textual.widgets import Button, DataTable, Input, RichLog, Static

from mergexcybe.tui.app import MergeXcybeApp
from mergexcybe.tui.execution import JobKind, JobStatus
from mergexcybe.core.library import LibraryError
from mergexcybe.tui.library_screens import (
    LibraryCategoriesScreen, LibraryDetailScreen, LibraryListScreen,
)
from mergexcybe.tui.screens import (
    ConfirmScreen, ConsoleScreen, RunConfigScreen, ToolDetailScreen, ToolPickerScreen,
)


# ------------------------------------------------------------------ harness
def tui(size=(140, 48), real_manifest=False):
    """Run an async test body inside a live app. Always cleans up leftover processes."""
    def deco(fn):
        def wrapper(lab):
            async def go():
                app = MergeXcybeApp()
                async with app.run_test(size=size) as pilot:
                    try:
                        await fn(app, pilot, lab)
                    finally:
                        await app.jobs.stop_all(timeout=5)
            asyncio.run(go())
        wrapper.__name__ = fn.__name__
        return wrapper
    return deco


async def wait_for(pilot, predicate, timeout=15.0, what="condition"):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        await pilot.pause(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def plain(widget) -> str:
    if hasattr(widget, "plain"):                      # a bare rich Text / Textual Content (e.g. a table cell)
        return widget.plain
    content = getattr(widget, "content", None)
    if content is None:
        content = getattr(widget, "renderable", "")
    return getattr(content, "plain", None) or str(content)


def log_text(app) -> str:
    try:
        log = app.screen.query_one("#console-log", RichLog)
    except Exception:          # the console is still mounting: nothing to read yet
        return ""
    return "\n".join(strip.text for strip in log.lines)


def default_screen(app):
    return app.screen_stack[0]


def card(app, name) -> str:
    return default_screen(app).query_one(f"#card-{name}", Static).value if False else \
        default_screen(app).query_one(f"#card-{name}").value


def job(app):
    return app.jobs.jobs[-1]


def audit(lab):
    if not lab.db.exists():
        return []
    return sqlite3.connect(lab.db).execute("select action,target,status,exit_code from actions order by id").fetchall()


async def open_tool(app, pilot, name):
    """Registry -> search -> `d` on the row (details). Enter would open a terminal for installed tools."""
    await pilot.press("2")
    app._q("#search", Input).value = ""
    await pilot.press("/")
    await pilot.press(*name)
    await pilot.press("enter")   # leave the search box
    await pilot.press("d")       # details
    await wait_for(pilot, lambda: isinstance(app.screen, ToolDetailScreen), what=f"details for {name}")


async def start_run(app, pilot, name, args="", cpu=None, mem=None, timeout=None):
    await open_tool(app, pilot, name)
    await pilot.click("#btn-run")
    await wait_for(pilot, lambda: isinstance(app.screen, RunConfigScreen), what="run config")
    app.screen.query_one("#args", Input).value = args
    if cpu is not None:
        app.screen.query_one("#cpu", Input).value = str(cpu)
    if mem is not None:
        app.screen.query_one("#mem", Input).value = str(mem)
    if timeout is not None:
        app.screen.query_one("#timeout", Input).value = str(timeout)
    await pilot.click("#run")
    await wait_for(pilot, lambda: isinstance(app.screen, ConsoleScreen), what="console")


def alive(pid):
    try:
        return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


# ------------------------------------------------------------------ dashboard / navigation
@tui()
async def test_dashboard_reflects_real_state(app, pilot, lab):
    assert (card(app, "total"), card(app, "installed"), card(app, "missing"), card(app, "running")) == (
        "10 TOOLS", "7", "3", "0")
    for qa in ("registry", "run", "install", "refresh", "update", "payloads", "grc", "resources"):
        assert app.query_one(f"#qa-{qa}", Button)
    assert app.query_one("#activity-empty").display is True
    assert app.query_one("#nav").index == 0


@tui()
async def test_number_keys_and_sidebar_navigation(app, pilot, lab):
    rows = lambda: app.query_one("#tools", DataTable).row_count
    views = lambda: app.query_one("#views").current
    await pilot.press("2");  assert (views(), rows(), app.domain) == ("registry", 10, None)
    await pilot.press("3");  assert (views(), rows(), app.domain) == ("registry", 5, "pentest")
    await pilot.press("4");  assert (views(), rows(), app.domain) == ("registry", 1, "forensics")
    await pilot.press("5");  assert (views(), rows(), app.domain) == ("registry", 4, "reversing")
    assert app.query_one("#nav").index == 4
    await pilot.press("1");  assert views() == "dashboard" and app.query_one("#nav").index == 0
    # sidebar selection (what a mouse click or Enter on a sidebar row posts)
    nav = app.query_one("#nav")
    await pilot.press("1")
    nav.focus()
    nav.index = 3
    await pilot.press("enter")
    await pilot.pause()
    assert app.domain == "forensics" and views() == "registry"
    # real mouse click on a sidebar row (Pilot only accepts widget instances on newer Textual)
    await pilot.press("1")
    try:
        await pilot.click(list(app.query("#nav ListItem"))[4])
    except Exception:
        nav.focus(); nav.index = 4; await pilot.press("enter")
    await pilot.pause()
    assert app.domain == "reversing" and views() == "registry"


@tui()
async def test_search_and_escape(app, pilot, lab):
    await pilot.press("2")
    await pilot.press("/")
    assert app.focused.id == "search"
    await pilot.press(*"scan")                     # matches name AND category text
    await pilot.pause()
    table = app.query_one("#tools", DataTable)
    assert [r.value for r in table.rows] == ["fakescan", "instme", "failinst", "noinstall", "ghost"]
    await pilot.press(*"ner")                      # "scanner": only fakescan's description
    await pilot.pause()
    assert [r.value for r in table.rows] == ["fakescan"]
    await pilot.press("escape")
    assert app.focused.id == "tools"
    app.query_one("#search", Input).value = ""
    await pilot.pause()
    assert table.row_count == 10


@tui()
async def test_slash_from_dashboard_jumps_to_search(app, pilot, lab):
    await pilot.press("slash")
    assert app.query_one("#views").current == "registry" and app.focused.id == "search"


@tui()
async def test_domain_view_allows_execution(app, pilot, lab):
    await pilot.press("4")                       # forensics: only longrun
    await pilot.press("d")
    await wait_for(pilot, lambda: isinstance(app.screen, ToolDetailScreen))
    assert app.screen.tool.name == "longrun"
    await pilot.click("#btn-run")
    await wait_for(pilot, lambda: isinstance(app.screen, RunConfigScreen))
    assert app.screen.tool.name == "longrun"


# ------------------------------------------------------------------ tool details
@tui()
async def test_details_installed_tool(app, pilot, lab):
    await open_tool(app, pilot, "fakescan")
    text = " ".join(plain(s) for s in app.screen.query(".dialog-body"))
    for expected in ("Penetration Testing", "Network Scanning", "Installed", "fakescan",
                     "Fake network scanner for tests.", "fakescan -v <target>", "Test-only."):
        assert expected in text, expected
    assert str(app.screen.query_one("#btn-terminal", Button).label) == "OPEN TERMINAL"
    assert not app.screen.query_one("#btn-terminal", Button).disabled
    assert str(app.screen.query_one("#btn-run", Button).label) == "RUN HERE"
    assert not app.screen.query_one("#btn-run", Button).disabled
    assert str(app.screen.query_one("#btn-install", Button).label) == "REINSTALL"
    assert not app.screen.query_one("#btn-help", Button).disabled
    await pilot.press("escape")
    assert not isinstance(app.screen, ToolDetailScreen)


@tui()
async def test_details_missing_tool_offers_install(app, pilot, lab):
    await open_tool(app, pilot, "instme")
    assert "Missing" in plain(app.screen.query_one(".dialog-body"))
    assert str(app.screen.query_one("#btn-install", Button).label) == "INSTALL TOOL"
    assert app.screen.query_one("#btn-run", Button).disabled
    assert app.screen.query_one("#btn-terminal", Button).disabled
    assert app.screen.query_one("#btn-help", Button).disabled


@tui()
async def test_help_disabled_for_gui_tools(app, pilot, lab):
    await open_tool(app, pilot, "guitool")
    assert not app.screen.query_one("#btn-run", Button).disabled
    assert app.screen.query_one("#btn-help", Button).disabled


@tui()
async def test_view_help_runs_manifest_help_args(app, pilot, lab):
    await open_tool(app, pilot, "fakescan")
    await pilot.click("#btn-help")
    await wait_for(pilot, lambda: isinstance(app.screen, ConsoleScreen))
    await wait_for(pilot, lambda: job(app).status is JobStatus.COMPLETED)
    await pilot.pause(0.2)
    assert plain(app.screen.query_one("#console-command")) == "$ fakescan --help"
    assert "ARG=<--help>" in log_text(app)


# ------------------------------------------------------------------ run flow
@tui()
async def test_run_dialog_defaults_match_cli(app, pilot, lab):
    await open_tool(app, pilot, "fakescan")
    await pilot.click("#btn-run")
    await wait_for(pilot, lambda: isinstance(app.screen, RunConfigScreen))
    s = app.screen
    assert (s.query_one("#args", Input).value, s.query_one("#cpu", Input).value,
            s.query_one("#mem", Input).value, s.query_one("#timeout", Input).value) == ("", "300", "1024", "600")
    assert s.query_one("#args", Input).placeholder == "-v <target>"     # from manifest run_template
    await pilot.click("#cancel")
    assert not isinstance(app.screen, RunConfigScreen) and not app.jobs.jobs


@tui()
async def test_live_output_ui_responsive_and_audited(app, pilot, lab):
    lags = []

    async def ticker():
        while True:
            a = time.monotonic()
            await asyncio.sleep(0.02)
            lags.append(time.monotonic() - a - 0.02)
    t = asyncio.ensure_future(ticker())

    await start_run(app, pilot, "fakescan", "--slow")
    j = job(app)
    # output must be visible while the process is still RUNNING (not buffered until exit)
    await wait_for(pilot, lambda: "tick 2" in log_text(app), what="live output")
    assert j.status is JobStatus.RUNNING
    assert "tick 8" not in log_text(app)
    assert card(app, "running") == "1"
    assert plain(app.screen.query_one("#console-meta")).count("RUNNING") == 1
    assert not app.screen.query_one("#stop", Button).disabled

    await wait_for(pilot, lambda: j.status is JobStatus.COMPLETED, what="completion")
    await pilot.pause(0.2)
    t.cancel()
    text = log_text(app)
    assert all(f"tick {i}" in text for i in range(1, 9))
    assert "COMPLETED" in plain(app.screen.query_one("#console-meta"))
    assert app.screen.query_one("#stop", Button).disabled
    assert j.exit_code == 0 and card(app, "running") == "0"
    # the dashboard underneath kept updating even though the console was on top the whole time
    activity = default_screen(app).query_one("#activity", DataTable)
    assert activity.row_count == 1 and plain(activity.get_row_at(0)[3]) == "COMPLETED"
    assert max(lags) < 0.3, f"UI loop stalled for {max(lags):.2f}s"
    assert ("run", "fakescan", "exit=0", 0) in audit(lab)


@tui()
async def test_args_are_safe_and_output_is_literal(app, pilot, lab):
    await start_run(app, pilot, "fakescan", "'; echo pwned' '$(id)' \"a b\" '[bold]x[/bold]'")
    await wait_for(pilot, lambda: job(app).status is JobStatus.COMPLETED)
    await pilot.pause(0.2)
    text = log_text(app)
    lines = text.splitlines()
    assert "ARGC=4" in lines
    assert "ARG=<; echo pwned>" in lines and "ARG=<$(id)>" in lines and "ARG=<a b>" in lines
    assert "ARG=<[bold]x[/bold]>" in lines
    assert "pwned" not in [l.strip() for l in lines]           # never executed as a command
    assert "uid=" not in text
    assert "[+] found [/admin] [bold]not markup[/bold]" in lines   # brackets survive: no markup parsing
    assert "red text plain" in lines                              # SGR colour consumed, no escape junk
    assert "progress 100%" in lines and not any("progress 10%" in l for l in lines)
    assert "cleaned" in lines and "evil title" not in text         # OSC title / clear-screen stripped
    assert "\x1b" not in text
    assert "to-stderr" in lines
    cmd = plain(app.screen.query_one("#console-command"))
    assert "[bold]x[/bold]" in cmd


@tui()
async def test_invalid_input_keeps_dialog_open_with_message(app, pilot, lab):
    await open_tool(app, pilot, "fakescan")
    await pilot.click("#btn-run")
    await wait_for(pilot, lambda: isinstance(app.screen, RunConfigScreen))
    err = lambda: plain(app.screen.query_one("#error"))

    async def submit(args="ok", cpu="300", mem="1024", timeout="600"):
        app.screen.query_one("#args", Input).value = args
        app.screen.query_one("#cpu", Input).value = cpu
        app.screen.query_one("#mem", Input).value = mem
        app.screen.query_one("#timeout", Input).value = timeout
        await pilot.click("#run")
        await pilot.pause(0.2)
        assert isinstance(app.screen, RunConfigScreen), "dialog must stay open on invalid input"

    await submit(args="'unterminated");   assert "cannot parse arguments" in err()
    await submit(cpu="0");                assert "CPU limit must be at least 1" in err()
    await submit(cpu="");                 assert "CPU limit is required" in err()
    await submit(mem="0");                assert "Memory limit must be at least 1" in err()
    await submit(timeout="99999999999");  assert "Timeout must be at most" in err()
    assert not app.jobs.jobs
    # fixing the input lets the same dialog proceed
    app.screen.query_one("#args", Input).value = "fixed"
    app.screen.query_one("#timeout", Input).value = "600"
    await pilot.click("#run")
    await wait_for(pilot, lambda: isinstance(app.screen, ConsoleScreen))


@tui()
async def test_enter_in_args_field_runs(app, pilot, lab):
    await open_tool(app, pilot, "fakescan")
    await pilot.click("#btn-run")
    await wait_for(pilot, lambda: isinstance(app.screen, RunConfigScreen))
    app.screen.query_one("#args", Input).value = "hello"
    await pilot.press("enter")
    await wait_for(pilot, lambda: isinstance(app.screen, ConsoleScreen))


@tui()
async def test_last_arguments_are_remembered_per_tool(app, pilot, lab):
    await start_run(app, pilot, "fakescan", "remember-me")
    await wait_for(pilot, lambda: job(app).status is JobStatus.COMPLETED)
    await pilot.click("#back")
    await open_tool(app, pilot, "fakescan")
    await pilot.click("#btn-run")
    await wait_for(pilot, lambda: isinstance(app.screen, RunConfigScreen))
    assert app.screen.query_one("#args", Input).value == "remember-me"


# ------------------------------------------------------------------ stop / timeout / failures
@tui()
async def test_stop_process_cleans_up(app, pilot, lab):
    await start_run(app, pilot, "longrun")
    j = job(app)
    await wait_for(pilot, lambda: "working 2" in log_text(app) and "child=" in log_text(app))
    child = int(next(l for l in log_text(app).splitlines() if l.startswith("child=")).split("=")[1])
    parent = j.process.pid
    assert alive(parent) and alive(child)

    await pilot.click("#stop")
    await wait_for(pilot, lambda: j.status is JobStatus.STOPPED, timeout=8, what="STOPPED")
    await pilot.pause(0.3)
    assert not alive(parent), "tool process left behind"
    assert not alive(child), "tool's child left behind"
    assert not os.path.exists(f"/proc/{parent}"), "zombie: parent was never reaped"
    assert "STOPPED" in plain(app.screen.query_one("#console-meta"))
    assert app.screen.query_one("#stop", Button).disabled
    assert card(app, "running") == "0"
    assert ("run", "longrun", "stopped", j.exit_code) in audit(lab)
    n = len(log_text(app).splitlines())
    await pilot.pause(0.6)
    assert len(log_text(app).splitlines()) == n, "output kept arriving after STOP"


@tui()
async def test_stop_hotkey(app, pilot, lab):
    await start_run(app, pilot, "longrun")
    await wait_for(pilot, lambda: "working 1" in log_text(app))
    await pilot.press("s")
    await wait_for(pilot, lambda: job(app).status is JobStatus.STOPPED, timeout=8)


@tui()
async def test_timeout(app, pilot, lab):
    await start_run(app, pilot, "longrun", timeout=1)
    await wait_for(pilot, lambda: job(app).status is JobStatus.TIMEOUT, timeout=10, what="TIMEOUT")
    assert "timeout" in log_text(app).lower()
    assert ("run", "longrun", "timeout", -1) in audit(lab)
    assert not alive(job(app).process.pid)


@tui()
async def test_crash_and_failure_do_not_take_the_app_down(app, pilot, lab):
    await start_run(app, pilot, "crasher")
    await wait_for(pilot, lambda: job(app).status is JobStatus.FAILED)
    await pilot.pause(0.2)
    assert "about to crash" in log_text(app) and "SIGSEGV" in log_text(app)
    await pilot.click("#back")
    await start_run(app, pilot, "failing")
    await wait_for(pilot, lambda: job(app).status is JobStatus.FAILED)
    await pilot.pause(0.2)
    assert "nope" in log_text(app) and "exited with code 3" in log_text(app)
    assert job(app).exit_code == 3
    await pilot.click("#back")
    assert app.query_one("#qa-registry")                         # app is alive and usable


@tui()
async def test_tool_removed_after_selection(app, pilot, lab):
    await open_tool(app, pilot, "ghost")                         # cached as installed
    os.remove(lab.bindir / "ghost")
    await pilot.click("#btn-run")
    await pilot.pause(0.3)
    assert not isinstance(app.screen, (RunConfigScreen, ConsoleScreen))
    assert app.installed["ghost"] is False and card(app, "installed") == "6"
    assert not app.jobs.jobs


@tui()
async def test_back_keeps_job_running_and_activity_reopens_it(app, pilot, lab):
    await start_run(app, pilot, "longrun")
    j = job(app)
    await wait_for(pilot, lambda: "working 2" in log_text(app))
    await pilot.click("#back")
    assert not isinstance(app.screen, ConsoleScreen)
    assert j.status is JobStatus.RUNNING and card(app, "running") == "1"
    await pilot.press("1")
    activity = app.query_one("#activity", DataTable)
    assert activity.row_count == 1 and app.query_one("#activity-empty").display is False
    activity.focus()
    await pilot.press("enter")
    await wait_for(pilot, lambda: isinstance(app.screen, ConsoleScreen))
    await wait_for(pilot, lambda: "working 1" in log_text(app), what="replay")   # earlier output replayed
    await pilot.click("#stop")
    await wait_for(pilot, lambda: j.status is JobStatus.STOPPED, timeout=8)


@tui()
async def test_clear_output(app, pilot, lab):
    await start_run(app, pilot, "fakescan", "x")
    await wait_for(pilot, lambda: job(app).status is JobStatus.COMPLETED)
    await pilot.pause(0.2)
    assert log_text(app)
    await pilot.click("#clear")
    assert log_text(app) == "" and not job(app).lines


@tui()
async def test_huge_burst_of_output_keeps_ui_alive(app, pilot, lab):
    lags = []

    async def ticker():
        while True:
            a = time.monotonic()
            await asyncio.sleep(0.02)
            lags.append(time.monotonic() - a - 0.02)
    t = asyncio.ensure_future(ticker())
    await start_run(app, pilot, "burst")
    await wait_for(pilot, lambda: job(app).status is JobStatus.COMPLETED)
    await wait_for(pilot, lambda: "burst line 3000" in log_text(app), what="all output rendered")
    t.cancel()
    assert max(lags) < 0.5, f"UI stalled {max(lags):.2f}s on bursty output"


# ------------------------------------------------------------------ install / update
@tui()
async def test_install_requires_confirmation_and_cancel_does_nothing(app, pilot, lab):
    await open_tool(app, pilot, "instme")
    await pilot.click("#btn-install")
    await wait_for(pilot, lambda: isinstance(app.screen, ConfirmScreen))
    body = " ".join(plain(s) for s in app.screen.query("Static"))
    assert "Install instme?" in body and "may download packages and modify the system" in body
    assert "cp " in body                                          # exact command is shown
    assert app.focused.id == "cancel"                             # Enter never confirms by reflex
    await pilot.click("#cancel")
    await pilot.pause(0.2)
    assert not app.jobs.jobs and not (lab.bindir / "instme").exists()


@tui()
async def test_install_from_ui_end_to_end(app, pilot, lab):
    assert app.installed["instme"] is False
    await open_tool(app, pilot, "instme")
    await pilot.click("#btn-install")
    await wait_for(pilot, lambda: isinstance(app.screen, ConfirmScreen))
    await pilot.click("#confirm")
    await wait_for(pilot, lambda: isinstance(app.screen, ConsoleScreen))
    await wait_for(pilot, lambda: job(app).status is JobStatus.COMPLETED, what="install")
    await pilot.pause(0.2)
    text = log_text(app)
    assert "installing instme" in text and "fetching-instme" in text and "done-instme" in text
    assert "instme installed" in text
    assert (lab.bindir / "instme").exists()
    # status refreshed automatically, everywhere
    assert app.installed["instme"] is True
    assert (card(app, "installed"), card(app, "missing")) == ("8", "2")
    await pilot.click("#back")
    await pilot.press("2")
    assert "INSTALLED" in plain(app.query_one("#tools", DataTable).get_row("instme")[3])
    assert ("install", "instme", "ok", 0) in audit(lab)
    # and the freshly installed tool is immediately runnable
    await start_run(app, pilot, "instme")
    await wait_for(pilot, lambda: job(app).status is JobStatus.COMPLETED)
    await pilot.pause(0.2)
    assert "instme-ran" in log_text(app)


@tui()
async def test_install_failure_is_explained(app, pilot, lab):
    await open_tool(app, pilot, "failinst")
    await pilot.click("#btn-install")
    await wait_for(pilot, lambda: isinstance(app.screen, ConfirmScreen))
    await pilot.click("#confirm")
    await wait_for(pilot, lambda: job(app).status is JobStatus.FAILED)
    await pilot.pause(0.2)
    text = log_text(app)
    assert "installer-exploded" in text and "install failed" in text
    assert app.installed["failinst"] is False
    assert ("install", "failinst", "failed", 3) in audit(lab)
    await pilot.click("#back")
    assert app.query_one("#qa-registry")


@tui()
async def test_install_with_no_method_is_reported(app, pilot, lab):
    await open_tool(app, pilot, "noinstall")
    await pilot.click("#btn-install")
    await wait_for(pilot, lambda: isinstance(app.screen, ConfirmScreen))
    await pilot.click("#confirm")
    await wait_for(pilot, lambda: job(app).status is JobStatus.FAILED)
    await pilot.pause(0.2)
    assert "no install method defined for noinstall" in log_text(app)


@tui()
async def test_install_missing_from_dashboard(app, pilot, lab):
    await pilot.click("#qa-install")
    await wait_for(pilot, lambda: isinstance(app.screen, ConfirmScreen))
    body = " ".join(plain(s) for s in app.screen.query("Static"))
    assert "Install 3 missing tools?" in body
    for name in ("instme", "failinst", "noinstall"):
        assert name in body
    await pilot.click("#confirm")
    await wait_for(pilot, lambda: job(app).status is JobStatus.FAILED, timeout=20)
    await pilot.pause(0.2)
    assert job(app).kind is JobKind.INSTALL and job(app).step == 3 and "2 of 3 failed" in job(app).message
    assert "[1/3] instme" in log_text(app) and "[3/3] noinstall" in log_text(app)
    assert app.installed["instme"] is True and card(app, "missing") == "2"


@tui()
async def test_install_missing_when_nothing_missing(app, pilot, lab):
    for name in ("instme", "failinst", "noinstall"):
        p = lab.bindir / name
        p.write_text("#!/bin/sh\n"); p.chmod(0o755)
    await pilot.click("#qa-refresh")
    await wait_for(pilot, lambda: card(app, "missing") == "0")
    await pilot.click("#qa-install")
    await pilot.pause(0.2)
    assert not isinstance(app.screen, ConfirmScreen) and not app.jobs.jobs


@tui()
async def test_update_installed_tools_forces_reinstall(app, pilot, lab):
    lab.tools[0].install = {"cmd": "sh -c 'echo updating-fakescan'"}   # fakescan is installed
    await pilot.click("#qa-update")
    await wait_for(pilot, lambda: isinstance(app.screen, ConfirmScreen))
    body = " ".join(plain(s) for s in app.screen.query("Static"))
    assert "Update 7 installed tools?" in body and "fakescan" in body
    await pilot.click("#confirm")
    await wait_for(pilot, lambda: job(app).status in (JobStatus.FAILED, JobStatus.COMPLETED), timeout=20)
    await pilot.pause(0.2)
    text = log_text(app)
    assert job(app).kind is JobKind.UPDATE
    assert "updating-fakescan" in text                                # installer re-ran for an installed tool
    assert "fakescan already installed" not in text                   # ...instead of being skipped
    assert ("install", "fakescan", "ok", 0) in audit(lab)


@tui()
async def test_only_one_install_at_a_time_and_stop_needs_confirmation(app, pilot, lab):
    lab.tools[6].install = {"cmd": "sh -c 'echo slow-install; sleep 30'"}   # instme
    await pilot.click("#qa-install")
    await wait_for(pilot, lambda: isinstance(app.screen, ConfirmScreen))
    await pilot.click("#confirm")
    await wait_for(pilot, lambda: "slow-install" in log_text(app))
    j = job(app)
    await pilot.click("#back")
    await pilot.click("#qa-install")                                # second attempt while one is running
    await pilot.pause(0.3)
    assert not isinstance(app.screen, ConfirmScreen) and len(app.jobs.jobs) == 1
    # reopen and stop: installers get an extra confirmation
    await pilot.press("1")
    app.query_one("#activity", DataTable).focus()
    await pilot.press("enter")
    await wait_for(pilot, lambda: isinstance(app.screen, ConsoleScreen))
    await pilot.click("#stop")
    await wait_for(pilot, lambda: isinstance(app.screen, ConfirmScreen))
    assert j.status is JobStatus.RUNNING                             # nothing stopped yet
    await pilot.click("#confirm")
    await wait_for(pilot, lambda: j.status is JobStatus.STOPPED, timeout=10)
    assert "remaining tools skipped" in log_text(app) or "stopped" in log_text(app)


# ------------------------------------------------------------------ refresh / picker / quit
@tui()
async def test_refresh_status_detects_external_changes(app, pilot, lab):
    os.remove(lab.bindir / "ghost")
    p = lab.bindir / "instme"; p.write_text("#!/bin/sh\n"); p.chmod(0o755)
    assert card(app, "installed") == "7"                           # stale until refreshed
    await pilot.press("r")
    await wait_for(pilot, lambda: app.installed["ghost"] is False and app.installed["instme"] is True)
    assert (card(app, "installed"), card(app, "missing")) == ("7", "3")
    await pilot.press("2")
    table = app.query_one("#tools", DataTable)
    assert "MISSING" in plain(table.get_row("ghost")[3]) and "INSTALLED" in plain(table.get_row("instme")[3])


@tui()
async def test_refresh_preserves_selection(app, pilot, lab):
    await pilot.press("2")
    table = app.query_one("#tools", DataTable)
    table.move_cursor(row=4)
    selected = app._selected_tool_name()
    await pilot.press("r")
    await pilot.pause(0.4)
    assert app._selected_tool_name() == selected


@tui()
async def test_registry_refresh_button(app, pilot, lab):
    os.remove(lab.bindir / "ghost")
    await pilot.press("2")
    await pilot.click("#reg-refresh")
    await wait_for(pilot, lambda: app.installed["ghost"] is False)


@tui()
async def test_dashboard_run_tool_picker(app, pilot, lab):
    await pilot.click("#qa-run")
    await wait_for(pilot, lambda: isinstance(app.screen, ToolPickerScreen))
    table = app.screen.query_one("#picker-table", DataTable)
    assert table.row_count == 7                                     # installed tools only
    assert "instme" not in [r.value for r in table.rows]
    app.screen.query_one("#picker-search", Input).value = "long"
    await pilot.pause()
    assert [r.value for r in table.rows] == ["longrun"]
    table.focus()
    await pilot.press("enter")
    await wait_for(pilot, lambda: isinstance(app.screen, RunConfigScreen))
    assert app.screen.tool.name == "longrun"


@tui()
async def test_quit_without_jobs_exits(app, pilot, lab):
    called = []
    app.exit = lambda *a, **k: called.append(1)
    try:
        await pilot.press("q")
        await pilot.pause(0.1)
        assert called == [1]
    finally:
        del app.exit                                  # restore the real method for Pilot's teardown


@tui()
async def test_quit_with_running_job_confirms_then_kills(app, pilot, lab):
    await start_run(app, pilot, "longrun")
    await wait_for(pilot, lambda: "child=" in log_text(app))
    pid = job(app).process.pid
    called = []
    app.exit = lambda *a, **k: called.append(1)
    try:
        await pilot.press("q")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmScreen))
        assert "1 process is still running" in " ".join(plain(s) for s in app.screen.query("Static"))
        await pilot.click("#cancel")                                # STAY
        await pilot.pause(0.2)
        assert called == [] and alive(pid)
        await pilot.press("q")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmScreen))
        await pilot.click("#confirm")                               # STOP & QUIT
        await wait_for(pilot, lambda: called == [1], timeout=10, what="exit after stopping")
        assert not alive(pid)
        assert job(app).status is JobStatus.STOPPED
    finally:
        del app.exit


@tui(size=(80, 24))
async def test_small_terminal_dialogs_keep_buttons_reachable(app, pilot, lab):
    await open_tool(app, pilot, "fakescan")
    screen = app.screen
    for b in screen.query(Button):
        assert b.region.bottom <= app.size.height and b.region.right <= app.size.width, b.id
    await pilot.click("#btn-run")
    await wait_for(pilot, lambda: isinstance(app.screen, RunConfigScreen))
    for b in app.screen.query(Button):
        assert b.region.bottom <= app.size.height and b.region.right <= app.size.width, b.id
    app.screen.query_one("#args", Input).value = "x"
    await pilot.click("#run")
    await wait_for(pilot, lambda: isinstance(app.screen, ConsoleScreen))
    await wait_for(pilot, lambda: job(app).status is JobStatus.COMPLETED)


# ------------------------------------------------------------------ the real thing
@pytest.mark.skipif(shutil.which("nmap") is None, reason="nmap not installed")
def test_real_nmap_help_through_the_ui(tmp_path, monkeypatch):
    """The acceptance scenario: real manifest, real nmap, `nmap --help` run from the dashboard."""
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path / "home"))
    for var in ("DISPLAY", "WAYLAND_DISPLAY", "TMUX", "TERMINAL", "MERGEXCYBE_TERMINAL"):
        monkeypatch.delenv(var, raising=False)
    import mergexcybe.core.logger as lg
    monkeypatch.setattr(lg, "DB_PATH", tmp_path / "home" / "logs" / "mergexcybe.db")

    async def go():
        app = MergeXcybeApp()
        async with app.run_test(size=(140, 48)) as pilot:
            assert app.installed["nmap"] is True
            await pilot.press("3")                                   # Penetration Testing
            await pilot.press("/"); await pilot.press(*"nmap"); await pilot.press("enter"); await pilot.press("d")
            await wait_for(pilot, lambda: isinstance(app.screen, ToolDetailScreen))
            text = plain(app.screen.query_one(".dialog-body"))
            assert "Penetration Testing" in text and "Network Scanning" in text and "Installed" in text
            await pilot.click("#btn-run")
            await wait_for(pilot, lambda: isinstance(app.screen, RunConfigScreen))
            app.screen.query_one("#args", Input).value = "--help"
            await pilot.click("#run")
            await wait_for(pilot, lambda: isinstance(app.screen, ConsoleScreen))
            await wait_for(pilot, lambda: job(app).status is JobStatus.COMPLETED, timeout=20)
            await pilot.pause(0.3)
            text = log_text(app)
            assert "Usage: nmap [Scan Type(s)] [Options] {target specification}" in text
            assert "$ nmap --help" in text and job(app).exit_code == 0
            await pilot.click("#back")
            assert card(app, "running") == "0"

            # VIEW HELP path on the real tool too
            await open_tool(app, pilot, "nmap")
            await pilot.click("#btn-help")
            await wait_for(pilot, lambda: isinstance(app.screen, ConsoleScreen))
            await wait_for(pilot, lambda: job(app).status is JobStatus.COMPLETED, timeout=20)
            await pilot.pause(0.3)
            assert "Usage: nmap" in log_text(app)
        rows = sqlite3.connect(tmp_path / "home" / "logs" / "mergexcybe.db").execute(
            "select action,target,status,exit_code from actions").fetchall()
        assert rows == [("run", "nmap", "exit=0", 0), ("run", "nmap", "exit=0", 0)]
    asyncio.run(go())


# ------------------------------------------------------------------ overlay hygiene
@tui()
async def test_main_screen_keys_are_inert_under_dialogs_and_console(app, pilot, lab):
    """1-5 / r / i / u / slash act on the dashboard only; under an overlay they must do nothing."""
    assert app.check_action("registry", ()) is True
    keys = ["1", "2", "3", "4", "5", "r", "i", "u", "d", "slash", "I", "U"]

    await open_tool(app, pilot, "fakescan")
    domain, view = app.domain, app._q("#views").current
    assert app.check_action("registry", ()) is False
    for k in keys:
        await pilot.press(k)
    await pilot.pause(0.2)
    assert isinstance(app.screen, ToolDetailScreen) and len(app.screen_stack) == 2
    assert (app.domain, app._q("#views").current) == (domain, view)
    await pilot.press("escape")

    await open_tool(app, pilot, "fakescan")
    await pilot.click("#btn-help")
    await wait_for(pilot, lambda: isinstance(app.screen, ConsoleScreen))
    await wait_for(pilot, lambda: job(app).status is JobStatus.COMPLETED)
    for k in keys:
        await pilot.press(k)
    await pilot.pause(0.2)
    assert isinstance(app.screen, ConsoleScreen) and len(app.screen_stack) == 2    # no install/update dialog
    assert (app.domain, app._q("#views").current) == (domain, view)
    assert not app.jobs.has_active_install() and len(app.jobs.jobs) == 1
    await pilot.press("escape")                                    # Esc still means BACK in the console
    assert not isinstance(app.screen, ConsoleScreen)
    assert app.check_action("registry", ()) is True


@tui()
async def test_search_box_swallows_hotkey_letters(app, pilot, lab):
    """Typing a tool name that contains r/i/u/q/digits must not trigger app actions."""
    await pilot.press("2")
    await pilot.press("/")
    await pilot.press(*"quirk1")
    await pilot.pause(0.2)
    assert app.focused.id == "search" and app.query_one("#search", Input).value == "quirk1"
    assert not app.jobs.jobs and len(app.screen_stack) == 1


# ------------------------------------------------------------------ click a tool -> new terminal window
async def select_in_registry(app, pilot, name, domain_key="2"):
    await pilot.press(domain_key)
    app._q("#search", Input).value = ""
    await pilot.press("/")
    await pilot.press(*name)
    await pilot.press("enter")           # leave the search box; the filtered row is selected


async def wait_for_file(pilot, path, timeout=10):
    await wait_for(pilot, lambda: path.exists() and path.stat().st_size > 0, timeout=timeout, what=f"{path.name}")


@tui()
async def test_enter_on_installed_tool_opens_a_new_terminal(app, pilot, lab):
    lab.enable_terminal()
    await select_in_registry(app, pilot, "fakescan")
    await pilot.press("enter")                                       # the whole feature
    await wait_for_file(pilot, lab.term_log)
    await wait_for(pilot, lambda: "help finished" in (lab.term_out.read_text() if lab.term_out.exists() else ""))

    # the dashboard did not open any internal console / dialog / job
    assert len(app.screen_stack) == 1 and not app.jobs.jobs

    # what the terminal was asked to run: a fixed wrapper + the tool's absolute path as a separate argument
    argv = lab.term_log.read_bytes().decode().split("\0")[:-1]
    assert len(argv) == 3 and argv[:2] == ["-e", "/bin/sh"]            # short and space-free: works in every terminal
    assert os.path.basename(argv[2]) == "run.sh" and os.path.basename(os.path.dirname(argv[2])).startswith("mergexcybe-")
    assert not os.path.exists(os.path.dirname(argv[2]))                 # the private temp script was cleaned up

    out = lab.term_out.read_text()
    assert "mergexcybe ::" not in out                                # looks like a normal terminal, not a mergexcybe one
    assert "$ fakescan --help" in out                                # the terminal shows the tool's help command
    assert "ARGC=1" in out and "ARG=<--help>" in out                 # ...and the tool really ran with --help
    assert "help finished: exit code 0" in out
    assert "example: fakescan -v <target>" in out                    # example sits right above the prompt
    assert out.index("$ fakescan --help") < out.index("ARG=<--help>") < out.index("help finished") < out.index("example:")
    assert ("open", "fakescan", "xterm", 0) in audit(lab)


async def click_row(app, pilot, name, times=1):
    """Mouse-click a registry row the way a user would (tall border + header = 2 rows above the data)."""
    table = app.query_one("#tools", DataTable)
    row = [r.value for r in table.rows].index(name)
    for _ in range(times):
        await pilot.click("#tools", offset=(6, 2 + row))
    return row


def launches(lab) -> int:
    return len(lab.term_count.read_text().splitlines()) if lab.term_count.exists() else 0


@tui()
async def test_single_mouse_click_on_a_tool_opens_a_terminal(app, pilot, lab):
    lab.enable_terminal()
    await pilot.press("2")
    assert app.query_one("#tools", DataTable).cursor_row == 0           # row 0 (fakescan) is highlighted
    row = await click_row(app, pilot, "failing")                        # ONE click on a different row
    assert row != 0
    await wait_for_file(pilot, lab.term_log)
    await wait_for(pilot, lambda: "help finished" in (lab.term_out.read_text() if lab.term_out.exists() else ""))
    out = lab.term_out.read_text()
    assert "$ failing --help" in out and "nope" in out and "help finished: exit code 3" in out
    assert launches(lab) == 1 and len(app.screen_stack) == 1


@tui()
async def test_tool_without_safe_help_opens_a_terminal_but_is_not_started(app, pilot, lab):
    lab.enable_terminal()                                               # guitool has help_args = null
    await select_in_registry(app, pilot, "guitool")
    await pilot.press("enter")
    await wait_for_file(pilot, lab.term_log)
    await wait_for(pilot, lambda: "was not started" in (lab.term_out.read_text() if lab.term_out.exists() else ""))
    out = lab.term_out.read_text()
    assert "guitool has no safe command-line help" in out and "gui started" not in out


@tui()
async def test_double_click_and_click_plus_enter_open_only_one_window(app, pilot, lab):
    lab.enable_terminal()
    await pilot.press("2")
    await click_row(app, pilot, "fakescan", times=2)                    # a double-click
    await wait_for_file(pilot, lab.term_log)
    await pilot.press("enter")                                          # ...and Enter on the same row
    await pilot.pause(1.0)
    assert launches(lab) == 1


@tui()
async def test_clicking_the_header_or_a_missing_tool(app, pilot, lab):
    lab.enable_terminal()
    await pilot.press("2")
    await pilot.click("#tools", offset=(6, 1))                          # the column header row
    await pilot.pause(0.3)
    assert launches(lab) == 0 and len(app.screen_stack) == 1
    await click_row(app, pilot, "instme")                               # missing tool -> install dialog
    await wait_for(pilot, lambda: isinstance(app.screen, ToolDetailScreen))
    assert app.screen.tool.name == "instme" and launches(lab) == 0


@tui()
async def test_arrow_keys_only_highlight_never_launch(app, pilot, lab):
    lab.enable_terminal()
    await pilot.press("2")
    for _ in range(6):
        await pilot.press("down")
    await pilot.pause(0.5)
    assert launches(lab) == 0 and len(app.screen_stack) == 1


@tui()
async def test_enter_on_missing_tool_shows_install_not_a_terminal(app, pilot, lab):
    lab.enable_terminal()
    await select_in_registry(app, pilot, "instme")
    await pilot.press("enter")
    await wait_for(pilot, lambda: isinstance(app.screen, ToolDetailScreen))
    assert app.screen.tool.name == "instme"
    assert str(app.screen.query_one("#btn-install", Button).label) == "INSTALL TOOL"
    await pilot.pause(0.3)
    assert not lab.term_log.exists()


@tui()
async def test_open_terminal_button_in_details(app, pilot, lab):
    lab.enable_terminal()
    await open_tool(app, pilot, "fakescan")
    await pilot.click("#btn-terminal")
    await wait_for_file(pilot, lab.term_log)
    assert not isinstance(app.screen, ToolDetailScreen)


@tui()
async def test_dashboard_run_tool_picker_opens_a_terminal(app, pilot, lab):
    lab.enable_terminal()
    await pilot.click("#qa-run")
    await wait_for(pilot, lambda: isinstance(app.screen, ToolPickerScreen))
    app.screen.query_one("#picker-search", Input).value = "fakescan"
    await pilot.pause()
    app.screen.query_one("#picker-table", DataTable).focus()
    await pilot.press("enter")
    await wait_for_file(pilot, lab.term_log)
    assert len(app.screen_stack) == 1


@tui()
async def test_no_terminal_available_falls_back_to_the_dashboard_console(app, pilot, lab):
    # default lab: no display -> no way to open a window
    await select_in_registry(app, pilot, "fakescan")
    await pilot.press("enter")
    await wait_for(pilot, lambda: isinstance(app.screen, RunConfigScreen), what="fallback run dialog")
    assert app.screen.tool.name == "fakescan"
    assert not lab.term_log.exists()


@tui()
async def test_tool_removed_after_selection_does_not_open_a_terminal(app, pilot, lab):
    lab.enable_terminal()
    await select_in_registry(app, pilot, "ghost")
    os.remove(lab.bindir / "ghost")
    await pilot.press("enter")
    await pilot.pause(0.5)
    assert not lab.term_log.exists() and app.installed["ghost"] is False and len(app.screen_stack) == 1


@tui()
async def test_console_paces_huge_backlogs_without_freezing(app, pilot, lab):
    from mergexcybe.tui.execution import Job

    lags = []

    async def ticker():
        while True:
            a = time.monotonic()
            await asyncio.sleep(0.02)
            lags.append(time.monotonic() - a - 0.02)
    t = asyncio.ensure_future(ticker())

    job_ = Job(99, JobKind.RUN, "flood", "flood")
    job_.begin()
    job_.feed("stdout", "".join(f"old {i}\n" for i in range(20000)))      # a full buffer to replay on open
    app.push_screen(ConsoleScreen(job_))
    await wait_for(pilot, lambda: isinstance(app.screen, ConsoleScreen))
    await wait_for(pilot, lambda: "old 19999" in log_text(app), timeout=30, what="replay of 20,000 lines")

    job_.feed("stdout", "".join(f"live {i}\n" for i in range(60000)))     # one giant live burst
    await wait_for(pilot, lambda: "live 59999" in log_text(app), timeout=30, what="end of the burst")
    t.cancel()
    text = log_text(app)
    shown = text.splitlines()
    assert len(shown) <= Job.MAX_LINES                                    # the view is bounded...
    assert "live 40000" in text and "live 39999" not in text              # ...and keeps the newest lines
    assert max(lags) < 0.5, f"UI stalled {max(lags):.2f}s"
    assert len(job_.lines) == Job.MAX_LINES


# ------------------------------------------------------------------ keystroke bursts (paste / key-repeat / fast typing)
@tui()
async def test_a_burst_of_keys_never_launches_a_tool_by_accident(app, pilot, lab):
    """`/nmap<Enter>` arriving in ONE burst used to send the letters and the Enter to the table
    (Widget.focus() is deferred), so Enter 'selected' row 0 and opened a tool nobody chose."""
    from textual import events

    lab.enable_terminal()
    await pilot.press("3")                                              # pentest view: fakescan is row 0
    assert app.focused.id == "tools" and app.query_one("#tools", DataTable).cursor_row == 0
    for key, char in [("slash", "/"), ("l", "l"), ("o", "o"), ("n", "n"), ("g", "g"), ("enter", "\r")]:
        app.post_message(events.Key(key, char))                         # queued back-to-back, nothing awaited
    await pilot.pause(0.6)
    assert launches(lab) == 0 and len(app.screen_stack) == 1
    assert app.query_one("#search", Input).value == "long"             # the letters went to the search box
    assert app.focused.id == "tools"                                    # ...and Enter moved focus to the list


@tui()
async def test_slash_is_an_ordinary_character_inside_the_search_box(app, pilot, lab):
    await pilot.press("2", "slash")
    assert app.focused.id == "search"
    await pilot.press("p", "o", "r", "t", "slash", "s", "e", "r", "v")
    await pilot.pause(0.2)
    assert app.query_one("#search", Input).value == "port/serv" and app.focused.id == "search"
    names = [r.value for r in app.query_one("#tools", DataTable).rows]
    assert names == []                                                  # (no lab tool matches; the point is the "/")


@tui()
async def test_row_selection_without_table_focus_is_ignored(app, pilot, lab):
    lab.enable_terminal()
    await pilot.press("2")
    await pilot.press("slash")                                          # focus: search box
    table = app.query_one("#tools", DataTable)
    table.post_message(DataTable.RowSelected(table, 0, table.coordinate_to_cell_key(table.cursor_coordinate).row_key))
    await pilot.pause(0.5)
    assert launches(lab) == 0


# ------------------------------------------------------------------ no separate window possible -> use THIS terminal
@tui()
async def test_without_a_new_window_the_tool_opens_in_this_terminal(app, pilot, lab):
    """No display (SSH, bare console...): the dashboard steps aside and the tool runs in the real terminal."""
    import contextlib
    import subprocess as sp

    ran = {}
    suspended = []
    real_run = sp.run   # keep the real one: patching the module attribute would make fake_run call itself

    @contextlib.contextmanager
    def fake_suspend():
        suspended.append("enter")
        yield
        suspended.append("exit")

    def fake_run(cmd, **kw):
        done = real_run(cmd, input="echo typed-in-shell\nexit\n", capture_output=True, text=True, timeout=20,
                      env={**os.environ, "SHELL": "/bin/sh"})
        ran["out"] = done.stdout
        return done

    lab.monkeypatch.setattr(app, "suspend", fake_suspend)
    lab.monkeypatch.setattr("mergexcybe.tui.app.subprocess.run", fake_run)
    await select_in_registry(app, pilot, "fakescan")
    await pilot.press("enter")
    await wait_for(pilot, lambda: "out" in ran, what="the tool to run in this terminal")
    await wait_for(pilot, lambda: suspended == ["enter", "exit"])
    out = ran["out"]
    assert "No separate terminal window could be opened" in out and "no graphical display" in out
    assert "$ fakescan --help" in out and "ARG=<--help>" in out and "typed-in-shell" in out
    assert out.index("No separate") < out.index("$ fakescan --help")
    assert len(app.screen_stack) == 1                                    # no dashboard console / dialog involved
    assert ("open", "fakescan", "this-terminal", 0) in audit(lab)


@tui()
async def test_missing_tool_in_this_terminal_fallback_is_not_offered(app, pilot, lab):
    await select_in_registry(app, pilot, "instme")
    await pilot.press("enter")
    await wait_for(pilot, lambda: isinstance(app.screen, ToolDetailScreen))   # install dialog, never a launch


# ------------------------------------------------------------------ GRC / Resources libraries
def library_rows(app) -> int:
    """Rows in the current library dialog's table, or -1 while it is still mounting."""
    try:
        return app.screen.query_one(".library-table", DataTable).row_count
    except Exception:
        return -1


def dialog_text(app) -> str:
    return " ".join(plain(s) for s in app.screen.query(".dialog-body"))


def record_opened_links(lab, result=(True, "xdg-open")):
    """Replace the real browser launcher; returns the list of URLs the dashboard asked to open."""
    opened = []
    lab.monkeypatch.setattr("mergexcybe.tui.library_screens.open_in_browser",
                            lambda url: opened.append(url) or result)
    return opened


@tui()
async def test_grc_button_browses_down_to_a_framework_pdf(app, pilot, lab):
    opened = record_opened_links(lab)
    await pilot.click("#qa-grc")
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryCategoriesScreen), what="GRC categories")
    await wait_for(pilot, lambda: library_rows(app) == 3, what="3 GRC categories")
    assert "GRC" in plain(app.screen.query_one(".dialog-title"))
    await pilot.press("enter")                                             # AI governance and risk
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryListScreen), what="framework list")
    await wait_for(pilot, lambda: library_rows(app) == 6, what="6 AI frameworks")
    await pilot.press("enter")                                             # NIST AI RMF 1.0
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryDetailScreen), what="framework details")
    assert [str(b.label) for b in app.screen.query(Button)] == ["OPEN PDF", "OPEN OFFICIAL PAGE", "BACK"]
    text = dialog_text(app)
    assert "NIST AI RMF 1.0" in plain(app.screen.query_one(".dialog-title")) and "Checked" in text
    assert "https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.100-1.pdf" in text    # the link is printed, copyable
    await pilot.click("#open-0")
    await wait_for(pilot, lambda: len(opened) == 1, what="the PDF to be opened")
    await pilot.click("#open-1")
    await wait_for(pilot, lambda: len(opened) == 2, what="the official page to be opened")
    assert opened == ["https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.100-1.pdf",
                      "https://www.nist.gov/itl/ai-risk-management-framework"]
    for expected in (LibraryListScreen, LibraryCategoriesScreen):          # Esc walks back up, one level each
        await pilot.press("escape")
        await wait_for(pilot, lambda: isinstance(app.screen, expected), what=expected.__name__)
    await pilot.press("escape")
    await wait_for(pilot, lambda: len(app.screen_stack) == 1, what="the dashboard")


@tui()
async def test_paid_standard_offers_only_the_official_page(app, pilot, lab):
    opened = record_opened_links(lab)
    await pilot.press("g")
    await wait_for(pilot, lambda: library_rows(app) == 3, what="GRC categories")
    await pilot.press("down", "enter")                                     # Cybersecurity and risk management
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryListScreen) and library_rows(app) == 8,
                   what="8 cybersecurity frameworks")
    await pilot.press("down", "down", "down", "down", "enter")             # ISO/IEC 27001:2022 (5th row)
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryDetailScreen), what="ISO 27001 details")
    assert "ISO/IEC 27001:2022" in plain(app.screen.query_one(".dialog-title"))
    assert [str(b.label) for b in app.screen.query(Button)] == ["OPEN OFFICIAL PAGE", "BACK"]
    text = dialog_text(app)
    assert "Paid only" in text and "No free official PDF." in text
    await pilot.click("#open-0")
    await wait_for(pilot, lambda: opened == ["https://www.iso.org/standard/27001"], what="the ISO page")


@tui()
async def test_resources_button_browses_down_to_a_link(app, pilot, lab):
    opened = record_opened_links(lab)
    await pilot.click("#qa-resources")
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryCategoriesScreen), what="resource categories")
    await wait_for(pilot, lambda: library_rows(app) == 4, what="4 resource categories")
    assert "RESOURCES" in plain(app.screen.query_one(".dialog-title"))
    await pilot.press("enter")                                             # Free book
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryListScreen) and library_rows(app) == 7,
                   what="7 free books")
    await pilot.press("enter")
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryDetailScreen), what="resource details")
    assert "Security Engineering (Ross Anderson)" in plain(app.screen.query_one(".dialog-title"))
    assert [str(b.label) for b in app.screen.query(Button)] == ["OPEN LINK", "BACK"]
    await pilot.click("#open-0")
    await wait_for(pilot, lambda: opened == ["https://www.cl.cam.ac.uk/~rja14/book.html"], what="the book page")
    await pilot.click("#back")
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryListScreen), what="back to the list")


@tui()
async def test_g_and_e_open_the_libraries_and_are_dead_while_a_dialog_is_open(app, pilot, lab):
    await pilot.press("g")
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryCategoriesScreen), what="GRC")
    assert "GRC" in plain(app.screen.query_one(".dialog-title"))
    depth = len(app.screen_stack)
    await pilot.press("e", "p", "g")                                       # main-screen keys: ignored under a dialog
    await pilot.pause(0.3)
    assert len(app.screen_stack) == depth and "GRC" in plain(app.screen.query_one(".dialog-title"))
    await pilot.press("escape")
    await wait_for(pilot, lambda: len(app.screen_stack) == 1, what="the dashboard")
    await pilot.press("e")
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryCategoriesScreen), what="Resources")
    assert "RESOURCES" in plain(app.screen.query_one(".dialog-title"))


@tui()
async def test_a_browser_that_cannot_start_leaves_the_dialog_usable(app, pilot, lab):
    opened = record_opened_links(lab, result=(False, "No graphical display (DISPLAY / WAYLAND_DISPLAY is not set)"))
    await pilot.press("e")
    await wait_for(pilot, lambda: library_rows(app) == 4, what="resource categories")
    await pilot.press("enter")
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryListScreen) and library_rows(app) == 7, what="list")
    await pilot.press("enter")
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryDetailScreen), what="details")
    await pilot.click("#open-0")
    await wait_for(pilot, lambda: len(opened) == 1, what="the open attempt")
    await pilot.pause(0.3)
    assert isinstance(app.screen, LibraryDetailScreen)                      # still there, link still on screen
    assert "https://www.cl.cam.ac.uk/~rja14/book.html" in dialog_text(app)


@tui()
async def test_a_broken_library_file_is_reported_not_raised(app, pilot, lab):
    def broken():
        raise LibraryError("grc.json is missing from the install (/nowhere/grc.json)")

    lab.monkeypatch.setattr("mergexcybe.tui.library_screens.load_grc", broken)
    await pilot.press("g")
    await wait_for(pilot, lambda: isinstance(app.screen, LibraryCategoriesScreen), what="GRC dialog")
    text = dialog_text(app)
    assert "Could not load the GRC library" in text and "grc.json is missing" in text
    assert len(app.screen.query(".library-table")) == 0
    await pilot.click("#close")
    await wait_for(pilot, lambda: len(app.screen_stack) == 1, what="the dashboard")
    assert app.query_one("#qa-registry")                                     # app is alive and usable

