"""Shared fixtures: a throw-away manifest of fake tools on a private PATH.

The fake tools are real executables, so the TUI exercises the real runner /
installer code paths (subprocess, process groups, limits, audit log) - nothing in
the backend is mocked. Only the manifest, the package manager name and the log
directory are redirected.
"""
from __future__ import annotations

import os
import stat
import textwrap

import pytest

from mergexcybe.core.distro import DistroInfo
from mergexcybe.core.manifest import ToolEntry

SCRIPTS = {
    # echoes its argv, emits colour / progress / markup-looking text, writes to stderr
    "fakescan": r"""
        #!/bin/bash
        if [ "$1" = "--slow" ]; then
            for i in 1 2 3 4 5 6 7 8; do echo "tick $i"; sleep 0.25; done
            exit 0
        fi
        echo "ARGC=$#"
        for a in "$@"; do echo "ARG=<$a>"; done
        echo "[+] found [/admin] [bold]not markup[/bold]"
        printf '\033[31mred text\033[0m plain\n'
        printf 'progress 10%%\rprogress 50%%\rprogress 100%%\n'
        printf '\033]0;evil title\007\033[2Jcleaned\n'
        echo "to-stderr" >&2
        exit 0
    """,
    # runs until stopped; its child sleeps in the same process group
    "longrun": r"""
        #!/bin/bash
        sleep 300 &
        echo "child=$!"
        i=0
        while true; do i=$((i+1)); echo "working $i"; sleep 0.2; done
    """,
    "crasher": r"""
        #!/bin/bash
        echo "about to crash"
        kill -SEGV $$
    """,
    "failing": r"""
        #!/bin/bash
        echo "nope" >&2
        exit 3
    """,
    "guitool": r"""
        #!/bin/bash
        echo "gui started"
    """,
    "burst": r"""
        #!/bin/bash
        for i in $(seq 1 3000); do echo "burst line $i"; done
    """,
}

# tool name -> kwargs for ToolEntry
FAKE_TOOLS = [
    dict(name="fakescan", category="network-scanning", domain="pentest",
         description="Fake network scanner for tests.", run_template="fakescan -v <target>",
         safety_notes="Test-only."),
    dict(name="longrun", category="dynamic-analysis", domain="forensics",
         description="Runs until stopped.", run_template="longrun"),
    dict(name="crasher", category="debugging", domain="reversing", description="Segfaults."),
    dict(name="failing", category="debugging", domain="reversing", description="Exits 3."),
    dict(name="guitool", category="disassembly", domain="reversing",
         description="Pretend GUI tool.", help_args=None),
    dict(name="burst", category="debugging", domain="reversing", description="Floods output."),
    # NOT installed at start; its install command really creates the binary
    dict(name="instme", category="web-scanning", domain="pentest",
         description="Installable fake.", install={"cmd": "@INSTALL_INSTME@"}),
    dict(name="failinst", category="web-scanning", domain="pentest",
         description="Installer exits non-zero.",
         install={"cmd": "sh -c 'echo installer-exploded >&2; exit 3'"}),
    dict(name="noinstall", category="web-scanning", domain="pentest",
         description="No install method.", install={}),
    # listed as installed, binary removed by a test to simulate a race
    dict(name="ghost", category="web-scanning", domain="pentest", description="Vanishes."),
]
INSTALLED_AT_START = ["fakescan", "longrun", "crasher", "failing", "guitool", "burst", "ghost"]


@pytest.fixture
def lab(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in SCRIPTS.items():
        path = bindir / name
        path.write_text(textwrap.dedent(body).lstrip())
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    ghost = bindir / "ghost"
    ghost.write_text("#!/bin/sh\necho boo\n")
    ghost.chmod(0o755)

    # a real installer: copies a script into the private bin dir
    template = tmp_path / "instme.template"
    template.write_text("#!/bin/sh\necho instme-ran\n")
    install_cmd = f"sh -c 'echo fetching-instme; cp {template} {bindir}/instme; chmod 755 {bindir}/instme; echo done-instme'"

    tools = []
    for spec in FAKE_TOOLS:
        spec = dict(spec)
        spec.setdefault("install", {})
        if spec["install"].get("cmd") == "@INSTALL_INSTME@":
            spec["install"] = {"cmd": install_cmd}
        spec["check_cmd"] = spec["name"]
        tools.append(ToolEntry(**spec))

    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    # by default there is NO way to open a terminal window (no display), so tests never pop real windows
    for var in ("DISPLAY", "WAYLAND_DISPLAY", "TMUX", "TERMINAL", "MERGEXCYBE_TERMINAL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MERGEXCYBE_HOME", str(tmp_path / "home"))
    # modules read DB_PATH at import time, so point the logger at the temp dir directly
    import mergexcybe.core.logger as logger_mod
    monkeypatch.setattr(logger_mod, "DB_PATH", tmp_path / "home" / "logs" / "mergexcybe.db")
    monkeypatch.setattr("mergexcybe.tui.app.load_manifest", lambda *a, **k: list(tools))
    monkeypatch.setattr("mergexcybe.core.installer.load_manifest", lambda *a, **k: list(tools))
    monkeypatch.setattr("mergexcybe.tui.app.detect_distro", lambda: DistroInfo("test", "apt"))

    class Lab:
        pass

    lab = Lab()
    lab.bindir, lab.tools, lab.home = bindir, tools, tmp_path / "home"
    lab.term_log = tmp_path / "fake_terminal.args"     # argv the fake terminal received, one per line
    lab.term_out = tmp_path / "fake_terminal.out"      # what the command inside it printed

    lab.term_count = tmp_path / "fake_terminal.count"  # one line per terminal launched

    def enable_terminal():
        """Pretend a desktop exists and install a fake `xterm` that records argv and runs the command."""
        fake = bindir / "xterm"
        fake.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\0" "$@" > "{lab.term_log}"\n'          # NUL-separated: the wrapper script has newlines
            f'echo launched >> "{lab.term_count}"\n'
            '[ "$1" = "-e" ] && shift\n'
            f'exec "$@" > "{lab.term_out}" 2>&1 < /dev/null\n'
        )
        fake.chmod(0o755)
        monkeypatch.setenv("DISPLAY", ":fake")
        monkeypatch.setenv("MERGEXCYBE_TERMINAL", str(fake))
        return fake

    lab.monkeypatch = monkeypatch
    lab.enable_terminal = enable_terminal
    lab.db = tmp_path / "home" / "logs" / "mergexcybe.db"
    return lab
