# MergeXcybe Toolkit

MergeXcybe turns a stable Linux distribution (Ubuntu, Debian, Fedora, Linux
Mint) into a single-command security lab covering three domains -
**Penetration Testing**, **Digital Forensics**, and **Reverse Engineering**
- without the instability of a dedicated security distro.

## Project status
This is the Week 1-2 scaffold from the development plan: installer,
directory layout, CLI skeleton, and the tool manifests for all three
domains, organised Parrot-OS-style. Payload content is synced from the
project's own [Payloads repository](https://github.com/mohammedsamisami/Payloads)
rather than being duplicated here.

## Quick start (Ubuntu 24.04 LTS)

```bash
git clone <this-repo-url> mergexcybe-toolkit
cd mergexcybe-toolkit
sudo ./install.sh
```

The installer will:
1. Detect your distro/package manager
2. Install core build dependencies (skip-if-exists)
3. Create `/opt/mergexcybe/` with the tools/payloads/scripts/logs layout
4. Install the `mergexcybe` CLI in editable mode (rebuilding its virtualenv first if an older
   run left it with conflicting packages)
5. Clone the community payload library
6. Install every tool listed in `mergexcybe/domains/*.json`

It is safe to run again at any time: tools that are already installed or already cloned are
skipped, and a broken third-party apt source left by an earlier run is removed first.

## CLI usage

```bash
mergexcybe list                    # all tools + install status
mergexcybe list --domain pentest   # filter by domain (pentest/forensics/reversing)
mergexcybe install nmap            # install a single tool
mergexcybe run nmap -sV target.com # run inside the resource-limited wrapper
mergexcybe update                  # update everything already installed
mergexcybe                         # open the dashboard (see "Dashboard (TUI)")
```

## Dashboard (TUI)

`mergexcybe` with no subcommand opens a Textual dashboard. **Pick a tool, click it, and it
opens in a new terminal window**, so you use it exactly as you normally would. The dashboard
can also install, update and refresh tools, and run them inside itself with live output.
It is a front-end for the **same backend the CLI uses** (manifests in
`mergexcybe/domains/*.json`), and it can only open tools that are registered in a manifest.

The MergeXcybe banner sits at the top of the sidebar, above the navigation list. A terminal cannot
show a bitmap, so it is drawn as colour block-art from `assets/mergexcybe-banner.jpg`, with the name
and tagline as real text so they stay readable at that size. It is stored as plain data in
`mergexcybe/tui/banner.py` (no image library needed at run time). To change it, replace the image
and run `python3 scripts/render_banner.py` (needs Pillow; add `--preview out.png` to see the result).

### How to run the TUI

```bash
# one-time setup (no root needed)
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
export MERGEXCYBE_HOME="$PWD/.mergexcybe-dev"   # optional: keeps logs out of /opt

# open the dashboard - either of these:
mergexcybe --no-banner            # (without --no-banner the startup banner plays first)
python -m mergexcybe.tui.app
```

Running tools works as a normal user. **Installing** system packages needs root, so
start the dashboard with sudo if you want to install or update from it (the venv
path matters, because `sudo` does not see your activated venv):

```bash
sudo "$(command -v mergexcybe)" --no-banner
```

The sidebar shows `PRIV: ROOT` or `PRIV: USER` so you can tell which you have.

### How to open a tool from the UI (the simple way)

1. Press `2` for the registry (or `3` / `4` / `5` for one domain). Use the mouse or the
   arrow keys, or press `/` and type to search by name, category or description.
2. **Click a tool** (or press `Enter` on it). A new terminal window opens with the tool.

The window looks like you typed the command yourself: it shows `$ nmap --help` and the tool's real
**help** (each tool uses the right flag from the manifest: `nikto -Help`, `r2 -h`, `fls -h`, and so on),
then leaves you in your normal shell, in your home directory, with the manifest's example command printed
above the prompt. Just type the full command (`nmap -sV -T4 target`). Type `exit` to close the window. The
window is independent of the dashboard: closing the dashboard does not close it. GUI/server tools with no
safe command-line help (Ghidra, Autopsy, Guymager, pwndbg) are **not started**: the window just says so
and gives you a shell.

This is your own terminal. **No CPU/memory/time limits are applied** (those apply to `mergexcybe run` and to
"RUN HERE" below). Opening a tool is recorded in the audit log.

**If a separate window can't be opened** (SSH, a bare console, no desktop, a terminal that won't start), the
tool opens **in the terminal you are already in**: the dashboard steps aside, the tool shows its help and
you get a shell with a line explaining why; type `exit` to come back to the dashboard.

Which terminal is used: `$MERGEXCYBE_TERMINAL` or `$TERMINAL` if set, otherwise the first one that works of
`x-terminal-emulator`, `gnome-terminal`, `kgx` (GNOME Console), `ptyxis`, `konsole`, `xfce4-terminal`,
`qterminal`, `mate-terminal`, `lxterminal`, `terminator`, `tilix`, `kitty`, `alacritty`, `wezterm`, `foot`,
`terminology`, `sakura`, `roxterm`, `st`, `xterm`, `urxvt`. mergexcybe checks that the window really started
the command, and if one doesn't it tries the next. Inside tmux with no display it opens a tmux window.

If you start the dashboard with `sudo`, some terminals may refuse to open a window as root. The simplest
setup is to run the dashboard as your normal user and use `sudo` inside the terminal for tools that need it
(for example `sudo nmap -sS target`).

A tool that is **missing** opens its install dialog instead. Press `d` on any tool for its **details**: domain,
category, status, executable and where it resolves, install methods, description, example usage and safety
notes, all from the manifest, with these buttons: **OPEN TERMINAL**, **RUN HERE**, **INSTALL / REINSTALL**,
**HELP**, **CLOSE**. On the dashboard, **RUN TOOL** opens a picker of installed tools and then opens your
choice in a terminal.

**Something not opening?** Run `python -m mergexcybe.tui.launcher` to see what was detected on your machine
(display, session type, terminals found), and `python -m mergexcybe.tui.launcher --test` to open a test
window in every terminal found and see which ones work. If the dashboard picked a terminal you don't want,
set `MERGEXCYBE_TERMINAL` (for example `export MERGEXCYBE_TERMINAL=xfce4-terminal`).

### How to run a tool inside the dashboard (with limits and live output)

Press `d` on a tool and choose **RUN HERE** . Type the **arguments** (for example `-sV -T4 192.168.56.101`) and adjust the limits if
needed. The defaults are the CLI's: CPU limit **300** s, memory limit **1024** MB, timeout **600** s.
Press `Enter` in the arguments box or click **RUN**; the **execution console** shows stdout/stderr live.
**HELP** in the details runs the tool's help flag (`--help` unless the manifest says otherwise via
`help_args`; it is disabled for GUI/interactive tools that have no safe non-interactive help).

Arguments are split like a shell would split them (quotes work) but are **never passed to a shell**:
`;`, `|`, `&&` and `$(...)` are just literal characters, so nothing you type can run a second command.
These runs use the same CPU, memory and wall-clock limits as `mergexcybe run` and are recorded in the
same audit log.

### How to install a tool from the UI

1. Open a tool whose status is **MISSING** (select it and press `Enter`).
2. Press **INSTALL TOOL**. A confirmation shows the tool and the exact command that will
   run, for example `apt-get install -y sqlmap`. Nothing is installed until you confirm.
3. Press **INSTALL**. The installation console streams the installer's output and the
   status columns and dashboard counters update when it finishes.

Other ways in: `i` (or **INSTALL MISSING** on the dashboard) installs every missing tool
in one job; **REINSTALL** in the details of an installed tool forces a reinstall; `u` (or
**UPDATE INSTALLED TOOLS**) force-reinstalls every installed tool, exactly like
`mergexcybe update`. Both ask for confirmation first. Only one install/update runs at a time.

If you are not root the confirmation says so, and apt/dnf/pacman will refuse (the error is
shown in the console). Restart with `sudo` as shown above.

### How to stop a running tool

Tools opened in a **terminal window** are stopped like any program there (`Ctrl+C`, or close the
window). For a tool running **inside the dashboard**, in the execution console press **STOP PROCESS** (or `s`). The tool gets SIGTERM, and
SIGKILL after 3 seconds if it ignores it. The whole process group is stopped, so child
processes die too, the process is reaped (no zombies), and the status becomes `STOPPED`.
Stopping an *installer* asks for an extra confirmation, because interrupting a package
manager can leave packages half-configured.

**BACK** (or `Esc`) leaves the console **without** stopping the job. Running jobs are
counted on the dashboard (RUNNING) and listed under ACTIVITY; press `Enter` on a row to
reopen its console. Quitting while jobs are running asks for confirmation and then stops them.

### Refreshing status

Press `r` (or **REFRESH STATUS** / **REFRESH**) to re-check which tools are on `PATH`.
It also happens automatically after every install or update.

### Keyboard shortcuts

| Key | Action |
| --- | --- |
| `1` | Dashboard |
| `2` | Tool Registry (all domains) |
| `3` | Penetration Testing |
| `4` | Digital Forensics |
| `5` | Reverse Engineering |
| `/` | Focus the search box (then `Enter` or `Esc` returns to the list) |
| `Enter` / click | Open the selected tool in a new terminal (registry); missing tool: install dialog; in ACTIVITY: reopen the job's console |
| `d` | Details of the selected tool (buttons: open terminal, run here, install, help) |
| `r` | Refresh installation status |
| `i` | Install all missing tools (asks first) |
| `u` | Update all installed tools (asks first) |
| `p` | Payload library (synced from the Payloads repo) |
| `g` | GRC frameworks library (NIST, ISO, CIS, privacy law ... with PDF links) |
| `e` | Resources library (free books, guides, knowledge repos, curated lists) |
| `q` | Quit (asks first if something is running) |
| `s` / `c` / `Esc` | In the console: stop / clear output / back |
| `y` / `n` / `Esc` | In a confirmation: confirm / cancel / cancel |

The number keys, `/`, `d`, `r`, `i`, `u`, `p`, `g` and `e` act on the dashboard only; they are disabled while a
dialog or the console is open. Everything is also clickable.

### GRC and Resources (reading material)

Two read-only reference libraries, opened from the dashboard's **GRC** and **RESOURCES** buttons
(or `g` / `e`). Both work like the payload browser: **category -> entry -> details**, `Enter`
goes in, `Esc` goes back.

* **GRC** lists governance / risk / compliance frameworks and standards: AI governance and risk
  (NIST AI RMF, MITRE ATLAS, EU AI Act ...), cybersecurity and risk management (NIST CSF 2.0,
  SP 800-53 / 37 / 30, ISO 27001 / 27002 / 31000, CIS Controls) and privacy (NIST Privacy
  Framework, India DPDP Act). The details dialog has **OPEN PDF** (where a free, direct PDF
  exists) and **OPEN OFFICIAL PAGE**.
* **RESOURCES** lists free books, OWASP guides, knowledge repos (HackTricks, PayloadsAllTheThings
  ...) and curated "awesome" lists, each with an **OPEN LINK** button.

Things to know:

* ISO standards are paid. They are listed with their official page only - the dashboard never
  presents a paid standard as a free PDF.
* The GRC list has a **LINK CHECK** column. `checked` is what the source list recorded as
  checked; `unchecked` means it was recorded from memory - treat those as a starting point.
  Links can change over time; the official page is the fallback.
* OPEN uses `xdg-open`, so it needs a desktop session. Over SSH, or under `sudo` without
  `DISPLAY`, nothing is launched (a text browser would take over the dashboard's terminal);
  the link is printed in the dialog instead, so you can select and copy it.
* Only `http(s)` links are ever opened.
* To add or fix an entry, edit `mergexcybe/library/grc.json` or `mergexcybe/library/resources.json`
  (same fields as the existing rows; `"verified": true` only for a link you have actually
  checked). No code change is needed. An entry without a name or an `http(s)` link is skipped.

### Things to know

* The dashboard's own console ("RUN HERE") is **not a terminal**: stdin is closed and there is no TTY, so
  interactive or full-screen tools (`gdb` sessions, `testdisk`, GUI tools such as Ghidra/Guymager) are not
  usable there. Open those in a terminal window instead (click the tool).
* Output arrives as the tool flushes it. Some tools buffer when writing to a pipe, so their
  output can appear in bursts rather than line by line. That is the tool's behaviour.
* The memory limit is `RLIMIT_AS` (address space), as in the CLI. It counts reserved address
  space, not just resident memory, so a tool that maps a lot (a JVM such as Ghidra, for example)
  may fail to start under 1024 MB; raise it in the run dialog if you see an out-of-memory error.
* The console keeps the last 20,000 lines per job.
* In the **CLI**, `mergexcybe run nmap --help` prints the CLI's own help, because Click
  handles `--help` itself. Use `mergexcybe run nmap -- --help` to send it to the tool. The
  dashboard has no such quirk.

### Running the installer as a normal user, and reading the result

Some installs are system-wide: apt packages, `go install` (into `/usr/local/bin`), third-party apt
repositories, and install scripts that use `cargo install --root /usr/local`, system `gem` or
`npm -g`. They **cannot work without root**. If the dashboard shows `PRIV: USER`, bulk install warns
at the start, skips the apt / go / apt-repository tools with one clear line each (instead of running
them to fail), and reports them as **need root**. Start with `sudo mergexcybe` to install those; if you
keep MergeXcybe somewhere other than `/opt/mergexcybe`, use
`sudo --preserve-env=MERGEXCYBE_HOME mergexcybe` (sudo drops the environment by default).

When a bulk install ends, the console groups failures **by cause** (for example "git repository not
found", "needs root", "build failed - missing compiler or development headers") and, for tools that
installed but are not on `PATH`, says which commands their package actually provides. The same
information is saved to `<MERGEXCYBE_HOME>/logs/last-install-report.txt`, so it can be read or sent as
text. Routine progress that pip, git and apt print on stderr is no longer painted red; only
error-looking lines are.

`MERGEXCYBE_HOME` also relocates the install commands and notes in the manifests (a few hard-coded
`/opt/mergexcybe`), so the whole toolkit can live on another disk.

### Re-running installs, and what each install method does

* **Source checkouts (git).** A tool installed by cloning goes to `/opt/mergexcybe/tools/<name>`.
  Running the installer again never fails with "destination path already exists": an existing
  checkout is skipped (or updated with `git pull --ff-only`), and a clone that fails or is
  stopped leaves nothing half-written behind. A transient network error is retried with a short
  back-off. A checkout is a source tree, not a command on `PATH`, so the dashboard shows it as
  **CLONED** (counted as present, with its location in the tool's details), not INSTALLED; build
  and run it from its own README. `UPDATE INSTALLED TOOLS` runs `git pull` on every checkout.
* **Reading the dashboard.** `INSTALLED` = the command is on `PATH` (runnable). `CLONED` = a source
  checkout is present. `MISSING` = neither. The INSTALLED card counts both present kinds; the
  registry shows which is which. At the end of a bulk install the console reports what actually
  happened (for example "453 processed: 61 installed, 286 already cloned, 31 set up but not
  detected on PATH, 72 failed") and lists the tools that failed or were not detected.
* **Python tools (pip).** Each gets its **own virtualenv** under `/opt/mergexcybe/pytools/<name>`
  and its console scripts are linked into `/usr/local/bin` (an existing command of the same name
  is never overwritten). They no longer share one environment, so they cannot conflict with each
  other or with the dashboard's own packages.
* **Third-party apt repositories (Kismet, osquery).** The signing key is downloaded and checked to
  be a real OpenPGP key, the repository is probed on its own, and if apt cannot verify it the
  change is rolled back, so one bad repository cannot make every later `apt-get update` fail.
* **Toolchains.** Tools installed with `npm`, `gem`, `cargo`, `go`, `pipx` or `snap` report
  "needs 'npm' ..., which is not installed" up front when that toolchain is missing.

`sudo MERGEXCYBE_RESET_VENV=1 ./install.sh` rebuilds the dashboard's own virtualenv even if it looks
healthy (tools in `pytools/` and `tools/` are untouched).

### Tests

```bash
pip install pytest
pytest tests
```

The tests drive the real app with Textual's `Pilot` against real subprocesses (fake tools on
a private `PATH`, and real `nmap` if it is installed). They need Linux.

`tests/test_installer_hardening.py` covers the install helpers (git clone-or-update, isolated pip
environments, apt repositories) with real git repositories, real virtualenvs and a fake `apt-get`;
it needs only the core modules, not Textual.

`tests/test_banner.py` checks the banner is exactly as wide as the sidebar, that the name and tagline are
real text, and that the committed `banner.py` is what the generator produces.

`tests/test_library.py` covers the GRC / Resources data, the loaders and the link opener
(it runs a real fake `xdg-open`); the dashboard side of those two buttons is in
`tests/test_tui.py` (`test_grc_*`, `test_resources_*`, ...).

## Local development (no root required)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
export MERGEXCYBE_HOME="$PWD/.mergexcybe-dev"   # keeps logs out of /opt
mergexcybe --help
```

## Repo layout

```
install.sh                 system installer
mergexcybe/
  cli.py                    Click CLI entry point
  core/                     distro detection, manifest loader, installer, runner, logger,
                            helpers.py (git clone-or-update, isolated pip, apt repositories;
                            stdlib only), library.py (GRC / Resources loader)
  tui/                      Textual dashboard
    launcher.py               opens a tool in a new terminal window
    app.py                    main app: dashboard, registry, navigation, key bindings
    screens.py                tool details, run dialog, confirmations, live console, payload browser
    library_screens.py        GRC and Resources browsers (category -> entry -> details)
    links.py                  opens an http(s) link in the desktop browser (xdg-open)
    execution.py              job manager: runs the core backend without blocking the UI
    widgets.py                dashboard stat cards
    banner.py                 the sidebar banner as block-art data (GENERATED by scripts/render_banner.py)
    theme.tcss                styling
  domains/                  pentest.json / forensics.json / reversing.json manifests
  library/                  grc.json / resources.json - the GRC and Resources catalogues
  workflows/                manual testing workflows, one per domain
assets/                    mergexcybe-banner.jpg - the source image for the sidebar banner
scripts/                   render_banner.py - regenerates tui/banner.py (development only)
tests/                     backend and end-to-end TUI tests
```

## Next up
- `mergexcybe payload` subcommand (search/list against the synced repo)
- `mergexcybe encode` subcommand (Base64/URL/Hex/ROT13/Caesar/XOR)
- Docker Compose vulnerable lab (Chapter 5, Layer 5 of the report)
- `mergexcybe report generate` (SQLite -> HTML/PDF)

See Chapter 8 (Future Scope) of the project report for the longer-term
roadmap: multi-user sandboxing, encrypted cloud sync, a plugin system,
ARM64 support, and the PyQt5 dashboard.


## Ubuntu 24.04 / PEP 668 Python isolation

The installer creates `/opt/mergexcybe/venv`, installs the application there, and registers
`/usr/local/bin/mergexcybe`. Python-based security tools are **not** installed into that
environment: each gets its own virtualenv under `/opt/mergexcybe/pytools/` (see "Re-running
installs" above). Nothing is installed into Ubuntu's externally managed system Python and
`--break-system-packages` is never used. Run the installer with `sudo ./install.sh`.
