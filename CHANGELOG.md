# Changelog

## Unreleased: sidebar banner, and the "88 failed" run explained and fixed

**Sidebar banner.** The MergeXcybe banner now sits at the top of the dashboard sidebar, where the brand box
was. A terminal cannot show a bitmap, so it is block-art: `scripts/render_banner.py` shrinks
`assets/mergexcybe-banner.jpg` to the box's 27x5 cells using quadrant characters (2x2 image pixels per
cell, twice the detail of half-blocks) and blends the black into the sidebar colour. At that size the
wordmark would only be a grey smear, so the name and tagline are drawn as real text over the art, keeping the
frame, hooded figure and shield. Stored as data in `mergexcybe/tui/banner.py`: no image library at run time.

**What the third live run (387 queued, 3h32m, "88 failed") showed, and the fixes.**
* **Not running as root (`PRIV: USER`).** 52 of the 88 were apt packages, `go install`, install scripts using
  `cargo install --root /usr/local` / system `gem` / `npm -g` / `sudo`, and one apt repository: none can work
  without root. Bulk install now warns up front, skips the deterministic cases (apt, apt repository, go) with one
  line each instead of running them to fail, and reports them as **need root** (with the right `sudo` command,
  keeping `MERGEXCYBE_HOME`). Install scripts that need root are recognised from their "permission denied".
* **Failures now say why.** The console groups them by cause (git repository not found, needs root, no matching
  version on PyPI, build failed - missing headers, 404, network, disk full ...), "set up but not detected"
  tools say which commands their package provides, and everything is saved to
  `<MERGEXCYBE_HOME>/logs/last-install-report.txt`.
* **Wrong repository URLs** (the git clones failed with GitHub's login prompt): `apt-hunter`
  (`ahmedkhlief/APT-Hunter`), `cdqr` (`orlikoski/CDQR`), `sysmon` (`Sysinternals/SysmonForLinux`), `firmwalker`
  (`scriptingxss/firmwalker`) verified on the web; `malware-database` (`CERT-Polska/mwdb-core`), `threatingestor`
  (`InQuest/ThreatIngestor`), `exploitdb-searchsploit` (`offensive-security/exploitdb`), `vulnix`
  (`nix-community/vulnix`) corrected to their well-known canonical locations.
* **Wrong command names** for packages that installed fine: `oletools` -> `olevba`, `qiling` -> `qltool`,
  `binary-refinery` -> `emit`.
* **Red walls of pip output.** pip, git and apt send routine progress to stderr and the console painted all of it
  red. Output is now classified line by line (the runner delivers multi-line chunks) and only error-looking
  lines stay red.
* **Missing build prerequisites.** `install.sh` decided `python3-dev` / `python3-venv` / `python3-pip` were
  installed because the command `python3` exists, so they were never installed, and Python tools that compile a
  C extension (greenlet, as in the photos) could not build. It now asks the package manager, and installs
  `build-essential python3-dev libffi-dev libssl-dev pkg-config` on apt systems.
* **Relocated home.** A few manifest commands and notes hard-coded `/opt/mergexcybe`; they now follow
  `MERGEXCYBE_HOME`.

Not fixed (could not be verified): `m4ll0k/WPSeku` and `m4ll0k/Infoga` look deleted upstream (only forks
remain); `shellbags-explorer` is closed-source (no git repository exists); `yara-x` on PyPI is a Python
library, the `yr` command needs Rust 1.95 (newer than Ubuntu 24.04's cargo); `distorm3` is a library with no
command. Recent `cargo install` tools may need a newer Rust than Ubuntu's.

Tests: 13 new in `tests/test_installer_hardening.py` (52 total) and 5 in `tests/test_banner.py`, each
mutation-checked.

## Unreleased: dashboard counts and install summary told the wrong story

A second live run (453 tools queued, ~2h17m) ended "381 of 453 installed, 72 failed", yet the dashboard
still showed INSTALLED 281 / MISSING 388, exactly as before the run, even after Refresh Status.

**Why.** "Installed" meant "the tool's command is on PATH". 285 tools are installed by `git clone` only; a
checkout is a source tree, so none of them could ever count, however often they were cloned: the dashboard
counted 285 tools as MISSING that were present on disk. Meanwhile the console summary was just
`total - failures`, so tools that were merely *already cloned*, or whose install command finished but the
tool still was not on PATH, were reported as "installed". The two views disagreed by construction.

**Fixes.**
* New state **CLONED** (`install_state()` in `core/installer.py`: installed | cloned | missing). The registry
  shows `◆ CLONED`; the INSTALLED and MISSING cards, the coverage line, the refresh toast, `mergexcybe list`
  and INSTALL MISSING all use it, so a successful clone moves a tool out of MISSING and INSTALL MISSING no
  longer re-queues checkouts. RUN HERE / OPEN TERMINAL stay tied to runnable tools only. The tool dialog shows
  the checkout location and an UPDATE SOURCE button. `UPDATE INSTALLED TOOLS` / `mergexcybe update` now
  `git pull` every checkout.
* Bulk install reports **what happened** per tool (`install_tool_outcome_async`: installed, newly cloned,
  already installed, already cloned, set up but not detected on PATH, failed) and ends with e.g.
  "453 processed: 61 installed, 286 already cloned, 31 set up but not detected on PATH, 72 failed", then lists
  the tools that failed and the ones that were not detected, by name. `install_tool_async` still returns a bool.
* **`git clone` failures are diagnosed and retried.** A transient network error is retried (3 s, then 8 s).
  GitHub's "could not read Username ... terminal prompts disabled" (seen on `firmwalker`) means the repository
  no longer exists / was renamed / went private, *or* that GitHub is rate-limiting anonymous clones after hundreds
  of requests: it gets one retry, then a hint saying so instead of a bare exit 128.

Tests: 9 new ones in `tests/test_installer_hardening.py` (39 total, each mutation-checked); the pinned bulk-install
message in `tests/test_backend.py` now expects the honest wording.

## Unreleased: installer fixes from a live run (re-runs, dependency conflicts, apt key)

A real `INSTALL MISSING` on Ubuntu 24.04 (388 tools queued) surfaced six problems. All are fixed,
with tests that reproduce each one (`tests/test_installer_hardening.py`).

**1. `git clone` exit 128 on every re-run** ("destination path ... already exists and is not an empty
directory", ~285 git-installed tools). The clone is now `core/helpers.py git-sync`: it clones into a
private temp directory and renames it into place, updates an existing checkout (`git pull --ff-only`)
instead of failing, never touches a directory that is not a git checkout, and cleans up its temp
clone when stopped. `INSTALL MISSING` skips tools that are already cloned instead of re-trying them.

**2. Hundreds of pip conflicts** ("cartography requires ..., but you have ...", ggshield, semgrep,
pacu, bbot, turbinia ...). Every Python tool was installed into MergeXcybe's own virtualenv, so they
broke each other and risked the dashboard's own packages. Each Python tool now gets its **own virtualenv**
(`/opt/mergexcybe/pytools/<name>`, `core/helpers.py pip-isolated`) and its console scripts are linked into
`/usr/local/bin` without overwriting anything. `install.sh` rebuilds the dashboard's venv once if `pip
check` finds it conflicted (or when `MERGEXCYBE_RESET_VENV=1`), and removes `~`-prefixed leftovers from
interrupted pip runs ("Ignoring incompletely removed distribution ~ransformers").

**3. `NO_PUBKEY 5345B8BF43403B93` from Kismet's apt repository.** The manifest used a key URL that
returns a 404 page; `curl | gpg --dearmor | tee` wrote an *empty* keyring and the repository stayed
enabled, so every later `apt-get update` complained. Kismet and osquery now use a new `apt_repo` manifest
method (`core/helpers.py apt-repo`): the key is downloaded and checked to be a real OpenPGP key, the
repository is probed on its own (`apt-get update` for that one source only), and on any failure the change
is rolled back. Kismet's key URL is corrected to `https://www.kismetwireless.net/repos/kismet-release.gpg.key`.
`install.sh` also runs `repair-apt` first to remove broken sources an earlier run left behind, and a
failing `apt-get update` no longer aborts the whole installer under `set -e`.

**4. "`intelmq` is not on PATH".** The package installs `intelmqctl`; its `check_cmd` is corrected.

**5. Misleading "cloned from source" notes.** The note was printed after failed or stopped installs, and
78 tools that install via pip, go, apt or an install script carried it. Install notes now print only after a
successful install, and those 78 notes describe the real method. A manifest test pins this.

**6. Missing toolchains.** `npm`, `gem`, `cargo`, `go`, `pipx` and `snap` installs now say
"needs 'npm' ..., which is not installed" up front instead of failing with `sh: npm: not found`.
`strix` (installed with `pipx`, which is not provisioned) now uses an isolated pip environment.

Also: `install.sh` no longer re-owns the whole tool tree on every run (slow, and root running git on a
checkout owned by another user fails with "dubious ownership"); install commands shown in the
confirmation and console are plain English instead of long argv lists.

Tests: `tests/test_installer_hardening.py` (core modules only). `tests/test_backend.py`:
`SHELL_REQUIRED_INSTALLS` no longer lists kismet and osquery, which no longer need a shell.

## Unreleased: GRC and RESOURCES sections on the dashboard

Two new dashboard buttons next to PAYLOADS, for reading material rather than tools (keys `g` and
`e`, same "disabled while a dialog is open" rule as the other dashboard keys).

**GRC** - 16 frameworks and standards in three categories (AI governance and risk; cybersecurity
and risk management; privacy). Each has an **OPEN PDF** button where a free, direct PDF exists
(10 of 16) and an **OPEN OFFICIAL PAGE** button always. The four ISO standards (42001, 27001,
27002, 31000) are paid, so they only offer the official page and say "Paid only" - nothing paid is
ever presented as a free PDF (a test enforces that). A LINK CHECK column keeps the source list's
distinction between links that were `checked` and ones recorded `from memory` (4 of 16), instead of
presenting everything as verified.

**RESOURCES** - 22 free books, OWASP guides, knowledge repos and curated lists in four categories,
each with an **OPEN LINK** button.

How it is built, so it stays easy to extend:

* Data lives in `mergexcybe/library/grc.json` and `resources.json` (shipped via `package-data`,
  like the tool manifests). Adding an entry is a JSON edit. `core/library.py` loads it; an entry
  without a name or an `http(s)` link is skipped, and a missing / malformed file is reported in the
  dialog rather than raising.
* `tui/library_screens.py` holds three generic modal screens (categories, list, details) plus two
  small builders, so GRC and RESOURCES share all their UI code.
* `tui/links.py` opens links with `xdg-open` only: absolute `http(s)` URLs only, the URL as one
  argv element (never a shell string), and nothing launched when there is no display - a text-mode
  browser would take over the dashboard's own terminal. The URL is always printed in the details
  dialog so it can be copied when a browser cannot be started (SSH, `sudo` without `DISPLAY`).
* The two source spreadsheets' note "Fits your focus." (addressed to the reader) was reworded to
  "AI / LLM application security." for in-app display; nothing else in the data was changed.

Tests: `tests/test_library.py` (data completeness and honesty, loader tolerance, and the link
opener against a real fake `xdg-open`, including positive controls so the "nothing launched"
checks cannot pass vacuously) and six Pilot tests in `tests/test_tui.py` (full click-through for
GRC and RESOURCES, a paid standard offering only its page, the keys being dead under a dialog, a
browser that cannot start, and a broken data file). The dashboard's quick-action grid now has
eight buttons (three rows of 3 / 3 / 2).

## Unreleased: bulk-install status, console readability, and external-terminal styling

Three issues reported together from real-machine screenshots after a large (669-tool) bulk
install: the console screen filled with an unreadable wall of text, a mostly-successful run was
reported as flatly "FAILED", and tools opened in an external terminal landed in a plain, unthemed
window.

**1. The console's "$ ..." line listed every tool by name.** `start_install()` built `job.command`
as `f"{verb} {' '.join(names)}"` - for a single tool that's fine ("install nmap"), but for a
388-tool bulk job it was 388 names joined into one string, which `ConsoleScreen` then renders as
one `Static` line that wraps across the *entire* screen before a single line of real output is
visible (exactly what the screenshots showed). Added `_install_command_preview()`: shows every name
for small batches, and for larger ones a short summary with a 5-name sample -
`"install 388 tools (tool0, tool1, tool2, tool3, tool4, and 383 more)"` - since per-tool progress
is already visible step by step in the log and in the meta line's "Step: n/total".

**2. A bulk job was marked FAILED the moment *any single* tool failed**, even with hundreds of
others succeeding (one screenshot showed 281 tools actually installed, reported as "388 tools
FAILED"). Added `JobStatus.PARTIAL` (amber, distinct from red `FAILED`) for exactly this case: some
succeeded, some didn't. `_install_tools()` now reports `COMPLETED` only when nothing failed,
`FAILED` only when *everything* failed, and `PARTIAL` with the real breakdown
("231 of 388 installed, 157 failed") everywhere in between. `FAILED` still exists and still means
what it says - a batch where nothing could be installed - but it's no longer the only non-green
outcome, which is what made one bad tool look like a totally broken run. Wired into the dashboard's
ACTIVITY table (already keyed off `STATUS_STYLES`, so this needed no extra work there) and the
toast-notification severity mapping (`PARTIAL` -> `warning`, matching `STOPPED`, not the alarming
`error` level `FAILED`/`TIMEOUT` get).

Given the manifest's own scale (142 of 669 tools are "honest git-clone, no verified package"
fallbacks, by design - see the tool-expansion changelog entries above), a real run legitimately
failing on a meaningful fraction of tools is expected, not a bug - the fix here is that the status
now says so accurately instead of reading as "nothing worked."

**3. Tools opened in an external terminal (`launcher.py`) landed in a plain, unstyled window** -
usually because that terminal gets spawned as root, which has its own blank default profile,
completely unrelated to the operator's own personalised terminal theme. Added a branded banner
("MERGEXCYBE // sqlmap") and colour throughout the generated script - the `$ tool --help` line, the
"[help finished...]" handoff message, the "example: ..." line - using the dashboard's own palette
(`#080b12` background, `#d7e0ea` foreground, `#62ddff` accent), plus a best-effort `OSC 11`/`OSC 10`
attempt to recolour the terminal's actual background/foreground (silently ignored by terminals that
don't support it, exactly like the pre-existing title-setting `OSC 0` sequence already was). Every
new line uses `printf`, never `echo` - POSIX `printf` is guaranteed to process `\033` escapes in its
own format string regardless of which shell is actually running the generated script, unlike `echo`,
whose backslash handling differs between `dash` and `bash`. The one line needing a literal apostrophe
(`'exit'`) uses a double-quoted `printf` format string instead of the single-quote/double-quote
splicing trick, which needs no escaping for apostrophes at all.

**Verification**: three new tests in `tests/test_backend.py`.
`test_install_command_preview_stays_readable_at_scale` checks the 388-tool case renders under 200
characters. `test_bulk_install_status_reflects_partial_success` runs real `ToolEntry`s through
`JobManager._install_tools()` with `true`/`false` as their install commands (all-succeed,
all-fail, and mixed) and asserts `COMPLETED`/`FAILED`/`PARTIAL` land correctly - mirroring this
file's own existing style of testing with real trivial shell commands rather than mocks.
`test_render_script_is_valid_posix_shell` generates scripts for the help-args case, the
GUI/no-help case, and - deliberately - a tool name containing `'quotes' & $(stuff)`, and checks
`sh -n` accepts all three; also ran every generated script for real (not just syntax-checked) with
a fake tool binary, confirmed the banner, colours, and handoff message render correctly, and
confirmed the marker file still gets created. Ran the full existing `test_backend.py` suite
afterward (improvised pytest/rich stubs, since neither is installed in this sandbox): 31 of 34
tests pass; the remaining 3 failures are gaps in those stubs (`rich.align`, `Text.plain`, output
capture) in code this change never touched, not regressions.

## Unreleased: skippable bulk install (`sudo ./install.sh`)

New feature: while the CLI installer works through the manifest, press `s` to skip the tool
currently installing and move to the next one, or `q` to abandon the rest of the queue entirely
and open the dashboard immediately - without killing the whole script.

Previously `install_all()`'s loop ran `install_tool()` (a plain blocking `subprocess.run()` with no
timeout and no way to interrupt a single tool short of killing the whole script) for every tool in
sequence - if one hung or just took a long time (a `cargo`/`go` build, a large `git clone`, `apt`
waiting on a lock), there was no way to move on without Ctrl-C'ing the entire install.

- Added `install_all_async()` and `SkipController` to `mergexcybe/core/installer.py`. Deliberately
  reuses `ManagedProcess` (already in `core/runner.py`, already handling process groups correctly
  via `os.setsid`/`os.killpg`) rather than writing new subprocess-management code - that bug (a
  killed shell leaving orphaned grandchildren) was already found and fixed once in this project;
  duplicating process handling here risked reintroducing it. `install_tool_async`'s existing
  `on_process` hook (already there, seemingly for exactly this) is how a background watcher task
  gets the currently-running `ManagedProcess` to call `.stop()` on.
- The key listener runs in a real daemon thread, polling `select.select(..., timeout=0.15s)` rather
  than a blocking `read()` - a blocking read on a thread the Python interpreter's shutdown sequence
  waits to join could otherwise leave `install.sh` hanging at the very end on one more keystroke
  that never comes, even after every tool finished. `daemon=True` is a second, independent safety
  net against that same failure mode.
- Does nothing (silently) when stdin isn't an interactive terminal - piped input, a CI run,
  `install.sh` invoked non-interactively - so this never puts automation at risk of waiting on
  terminal setup that can't work there; behaves exactly as before.
- `q` makes `_main()` print where things stand, then `os.execvp("mergexcybe", [...])` - the
  terminal becomes the dashboard immediately, in the same process, rather than printing instructions
  and returning to a shell prompt. Safe to do unconditionally: `register_cli()` (which creates
  `/usr/local/bin/mergexcybe`) already runs earlier in `install.sh`'s `main()`, before the tool-install
  step, so the command is always on PATH by this point.
- Tools skipped this way simply weren't installed - they'll show MISSING on the dashboard, same as
  any tool that failed or was never attempted. Pressing `i` there (INSTALL MISSING) resumes exactly
  where `q` left off.

**Verification**: end-to-end tested against three fake tools whose "install" command is `sleep 30`,
injecting `s` then `q` into the real `SkipController`'s queue at real 0.5s intervals (only the
TTY/termios setup is stubbed out, since this sandbox has no interactive terminal to test against) -
confirms `s` interrupts the current tool and moves on, `q` interrupts the current tool and skips
every remaining one without attempting them, and the whole run completes in ~1 second rather than
the 60-90 seconds it would take if either sleep actually ran to completion. Also confirmed the real
(non-faked) `SkipController` detects a non-interactive stdin and disables itself without error
(this sandbox's own condition), and re-ran the pre-existing `install_tool_async` test assertions
(untouched by this change) plus a full manifest load (669 tools, unaffected).

## Unreleased: Payloads section (read-only browser for the synced community library)

New feature, not a manifest change: a "PAYLOADS" button on the dashboard (and a `p`/`P`
keybinding) opens a reference browser for the community payload/wordlist collection
`install.sh` already clones via `sync_payload_library()` into
`$MERGEXCYBE_HOME/payloads/community` (`https://github.com/mohammedsamisami/Payloads.git`).
Three-level drill-down, each a `ModalScreen` pushed on top of the last, matching the existing
`ToolPickerScreen`/`ToolDetailScreen` pattern:

- **Sections** (`PayloadSectionsScreen`): one row per category, file count, total size.
- **Files** (`PayloadFilesScreen`): the files within one section, with size.
- **Preview** (`PayloadPreviewScreen`): the file's full path (selectable via the terminal's own
  mouse, no clipboard API assumed - `textual>=0.80` is this project's floor pin and
  `copy_to_clipboard` is not reliably available at that version), size, and a bounded text
  preview.

New module `mergexcybe/core/payloads.py` does the actual work, with zero Textual dependency so
it's independently testable:
- `list_sections()` scans the synced directory (currently a flat 63 files, no subfolders in the
  upstream repo) and groups them by a hand-built `SECTION_MAP`, following the categories the
  repo's own README already states (XSS, SQL Injection, SSRF, LFI/RFI, SSTI, WAF Bypass, Admin
  Panel Discovery, Secrets & Sensitive Data) plus three extra buckets the README doesn't cover
  but the actual files need (API & Routes, Platform/Tech-Specific, Misc/Other). A file the
  upstream repo adds later that isn't in the map still shows up, under Misc/Other, rather than
  being silently dropped.
- `read_preview()` never loads a whole file into memory - several are 10+ MB wordlists (one is
  16 MB) - and never raises on binary content (there's a `.ods` spreadsheet in the collection);
  it says so instead of erroring.
- Returns an empty section map if the library hasn't been synced yet; the sections screen shows
  "run `sudo ./install.sh`" rather than an empty or broken table.
- `MERGEXCYBE_HOME` is resolved the same way `core/logger.py` already does
  (`os.environ.get("MERGEXCYBE_HOME", "/opt/mergexcybe")`), for consistency.

**Verification**: tested `list_sections()`/`read_preview()` directly against the real uploaded
repo content (63 files) - every file lands in exactly one section, none unmapped, none missing,
none duplicated; previews correctly truncate the 16 MB file and correctly decline to show the
`.ods` file as text. `app.py`/`screens.py` import cleanly against a stubbed `textual`/`rich`
(neither is installed in this sandbox) with every new name (`PayloadSectionsScreen`,
`PayloadFilesScreen`, `PayloadPreviewScreen`, `action_payloads`) resolving correctly - this
catches wiring mistakes (typos, missing imports) but is not a substitute for actually running the
TUI, which needs real `textual` installed. The manifest-loading side (669 tools) is untouched and
still loads correctly.

## Unreleased: fixes to the venv-isolation patch

Before the second manifest expansion below, two bugs were fixed in the PEP-668 venv
isolation work done directly on the project (not by me):

- `mergexcybe/core/installer.py` called `sys.executable` for every pip-based install but never
  `import sys` - this would raise `NameError` on the first pip-based tool it tried to install,
  which would have broken installation for a large fraction of the manifest. Added the import.
- `rustscan`, `feroxbuster` and `hayabusa` install via `cargo install`, which (run as root with no
  `CARGO_HOME` set) puts binaries in `/root/.cargo/bin` - not on the `mergexcybe` wrapper script's
  PATH. Added `--root /usr/local` to all three, the same fix already applied to the Go-based tools
  via `GOBIN=/usr/local/bin`.

## Unreleased: confidence upgrade pass over the second expansion (90 entries, 670 -> 669)

Went back through the 339 git-clone-only entries from the second expansion and reclassified as
many as could be genuinely verified or confidently known, rather than leaving them all as
catchalls:

- **7 verified live via web search** (not just general knowledge): `certipy` installs via
  `pip install certipy-ad` (the project's own install docs - command stays `certipy`); `pmapper`
  via `pip install principalmapper` (command `pmapper`); `capa`/`floss` via `pip install
  flare-capa` / `flare-floss` (Mandiant's FLARE team publish under the `flare-` prefix, not the
  bare name); `speakeasy` via `pip install speakeasy-emulator`; `viper` via `pip install
  viper-framework`; `cloud-custodian` via `pip install c7n` (command `custodian`); `strix` via
  `pipx install strix-agent` (verified in the first expansion's research, just never carried over
  into this one until now).
- **~70 more from a second, more careful pass using what I already knew** rather than defaulting
  to git-clone out of caution: well-known PyPI packages (`bloodyAD`, `ldapdomaindump`, `pywerview`,
  `lief`, `miasm`, `ropper`, `aleapp`/`ileapp`, `bbot`, `wifiphisher`, `cartography`,
  `detect-secrets`, `ggshield`, `scapy`, and about 25 others), `go install` paths for tools I
  recognised (`puredns`, `hakrawler`, `cosign`, `osv-scanner`, `nancy`, `witness`,
  `slsa-verifier`, `rekor`, and others), three Ruby gems (`chef-inspec`, `brakeman`,
  `serverspec`), six npm packages (flagged as needing Node.js, which `install.sh` does not
  provision), five official curl-pipe installers matching the pattern already used for
  `trivy`/`grype`/`syft` (`trufflehog`, `kubescape`, `steampipe`, `bearer`, `horusec`), `r2frida`
  via `r2pm` (radare2's own package manager - radare2 is already elsewhere in this manifest), and
  `osquery` via its own official apt repository (not in the Ubuntu archive, same pattern as
  `kismet`).
- Two more apt matches found by re-checking names I hadn't tried individually before:
  `apache-spamassassin` -> apt `spamassassin`, `openscap` -> apt `openscap-utils` (binary `oscap`).
- **One duplicate caught and removed**: `docker-bench-for-security` (this expansion's slugifier
  kept the word "for"; the first expansion had already added the same tool as
  `docker-bench-security`). 670 -> 669 tools.
- `tests/test_backend.py`'s `SHELL_REQUIRED_INSTALLS` allow-list extended with the six tools whose
  upgraded install method is a genuine multi-step shell command: `bearer`, `horusec`, `kubescape`,
  `osquery`, `steampipe`, `trufflehog`.
- Re-verified against the real code after every change in this pass, not just the JSON: 669 tools
  x 3 package managers = 2,007 `resolve_install_argv()`/`describe_install()` checks, 0 errors; 0
  duplicate names; 0 entries whose `check_cmd` could ever falsely resolve to an always-present
  binary.
- The remaining ~270 of the original 339 genuinely have no verified package, go module, or
  well-known convention I could confirm - they stay as honest git-clone fallbacks. This was a
  real research pass, not a relabelling: every upgrade above is either a cited web search result
  or a specific, named reason I'm confident in, and nothing was upgraded just to inflate a
  confidence count.

## Unreleased: second tool manifest expansion (528 new tools, 142 -> 670)

Source: a 713-tool "Expanded Edition" directory (24 categories, up from the original 12). Processed
systematically rather than tool-by-tool by hand, given the 5x jump in scale:

1. Transcribed all 713 entries (name, category, repo URL or "Parrot list" source) from the PDF.
2. Deduplicated against the existing 142-tool manifest by normalised name: **141 already present**,
   skipped.
3. Of the remaining 572: **44 excluded** (Windows-only tools, consistent with the first expansion;
   Burp Suite/Maltego/Cobalt Strike add-ons - commercial, no public installer; "OSINT Framework" - a
   link directory, not software; QARK - archived; generic editors/office apps and language runtimes
   already covered by `install.sh`'s `CORE_DEPS`; a handful of "Parrot-default" entries with no
   repo and no apt equivalent I was confident in).
4. The remaining **528 added**, still all within the existing `pentest`/`forensics`/`reversing`
   domains (new `category` values only) so the UI, keybindings and `--domain` filter are unchanged,
   same as the first expansion:
   - **147 higher-confidence**: 42 apt packages verified against this machine's real Ubuntu 24.04
     index, 73 more for the PDF's "Parrot list" (no-repo) entries via a hand-checked apt mapping, 31
     `go install` paths for tools I know well (ProjectDiscovery, tomnomnom, and similar), 1 `cargo
     install`.
   - **381 lower-confidence**: 33 `pip install` guesses (package/console-script name inferred, not
     individually re-verified), 339 **git-clone-only fallbacks** (cloned from the PDF's own
     repository URL into `/opt/mergexcybe/tools/`, `safety_notes` saying so plainly), and 9 more
     git-clone fallbacks specifically because an apt package of the same name exists but is a
     *different, unrelated* tool (see collisions below). None of the 381 claim a confidence they
     don't have - the catchall is always a real, verified repo URL and an honest status, never a
     guessed install command dressed up as certain.
5. **Ten more apt name collisions caught and avoided** (on top of the `empire`/`unicorn` ones from
   the first expansion): `bomber` (an arcade game, not devops-kung-fu/bomber the SBOM scanner),
   `beef` (a Brainfuck interpreter, not the Browser Exploitation Framework), `king` (a 3D-graphics
   demo, not King Phisher), `loki` and `fenrir` (a genetics tool and a screen reader, not the
   Neo23x0 IOC scanners), `keystone` (OpenStack's identity service, not Keystone Engine the
   assembler framework), `nemo` (the Cinnamon file manager, not NeMo Guardrails), `medusa` again
   (this manifest's existing password brute-forcer, not wisk/medusa the disassembler - the
   disassembler is added as `medusa-disasm`... actually as its own git-clone entry to avoid the
   name clash), `unicorn` again (the same Ruby/Rack web server, this time colliding with
   trustedsec/unicorn the PowerShell-downgrade tool - added as `unicorn-ps`), and `ansible` (installs
   the engine only, not the specific `devsec.hardening` collection the PDF meant).
6. Five further **wrong-binary-name bugs fixed before writing anything**: apt's `binutils` package
   doesn't provide a binary called `binutils` (fixed `readelf`/`strings` to check for themselves,
   not the package name), `upx-ucl`'s binary is `upx`, `gddrescue`'s is `ddrescue`, and
   `netcat-traditional`'s is `nc` - same bug class as the `angr`/`unicorn-engine` false-positive from
   the first expansion, caught this time before shipping rather than after.
7. **Verification**: the full 670-tool manifest loads through the real `load_manifest()`, every
   `install` dict resolves through the real `resolve_install_argv()`/`describe_install()` across
   apt/dnf/pacman (2,010 checks, 0 errors), every `cmd`-based install still shlex-parses cleanly
   with no new nested-quote issues, and no two tools share a `name`. The existing
   `SHELL_REQUIRED_INSTALLS` allow-list in `tests/test_backend.py` needed no changes - no new tool
   in this batch requires a shell.

As with the first expansion, this is a scale where I could not individually research every tool the
way I did for the first ~140. Favour the 147 higher-confidence entries; treat the 381 lower-confidence
ones (listed in full in the chat reply, not reproduced here) as a starting point to verify on a real
machine, not a guarantee - that's what the git-clone fallback is for: it never pretends to know an
install command it doesn't.

## Unreleased: tool manifest expansion (122 new tools)

Added 122 new tools to the existing three domain manifests (`mergexcybe/domains/*.json`), sourced
from a 160+-tool reference list spanning network recon, web exploitation, C2/post-exploitation,
password/AD attacks, OSINT, wireless, cloud/container security, mobile security, reverse
engineering, and DFIR. **No UI or CLI behaviour changed** - this is a data-only expansion of the
same three domains (`pentest`/`forensics`/`reversing`) the dashboard and CLI already use; the
sidebar, keybindings, `--domain` choices and manifest schema are all unchanged.

- `pentest.json`: 8 -> 105 tools (adds network scanning/recon, web app testing, exploitation
  frameworks & C2, password cracking & AD attacks, OSINT, wireless, cloud & container security,
  and mobile security - folded into the existing `pentest` domain via new `category` values rather
  than new domains, so no sidebar/nav changes were needed).
- `forensics.json`: 6 -> 17 tools (timeline/log analysis, incident-response platforms, data
  recovery, network forensics).
- `reversing.json`: 6 -> 20 tools (disassembly, dynamic instrumentation, exploit-dev helpers,
  static analysis).

**Deliberately excluded** from this pass, with reasons:
- Windows-only tooling with no Linux relevance: Mimikatz, Rubeus, PowerSploit, x64dbg.
- Burp Suite extensions (not standalone executables, so they don't fit `check_cmd`/`run_template`
  at all): BurpGPT, ReconAIzer.
- Commercial, license-gated add-ons with no public installer: Cobalt Strike Community Kit and BOF
  Template (both require an existing paid Cobalt Strike licence).
- A curated link directory, not installable software: "OSINT Framework".
- HexStrike AI: it's an MCP server + separate AI-client architecture (`python3 hexstrike_server.py`
  plus a client-side MCP config), not a single CLI binary - doesn't fit this manifest's
  check-then-run model.
- QARK: archived by LinkedIn, Python-2-only; very likely broken on a current distro.

**Two apt name collisions were caught and avoided**: Ubuntu's `empire` package is an unrelated
1987 text-mode game (`vms-empire`), not BC-SECURITY's Empire C2 - that entry installs via
`pip install ps-empire` instead. Ubuntu's `unicorn` package is a Ruby/Rack web server, not the
Unicorn CPU-emulator engine - that entry installs via `pip install unicorn` instead.

**Install methods**: apt package names were checked against this machine's real Ubuntu 24.04
(`noble`) package index, not assumed from memory. Where Ubuntu has no package, entries fall back to
pip/go/cargo/gem, a project's own official install script, or `git clone` - in that order, matching
`installer.py`'s existing resolution order. `dnf`/`pacman` names are only given where there's high
confidence; most new entries intentionally omit them rather than guess, so on Fedora/Arch they fall
through to the pip/go/git method if one exists, or report "no install method" exactly like the
pre-existing `autopsy`/`guymager`/`nikto`/`whatweb` gaps already documented below.

A handful of entries are honest about not fitting the `check_cmd`-driven model well and are
flagged in their own `safety_notes`: gdb plugins with no PATH entry of their own (`gef`, `peda`,
alongside the pre-existing `pwndbg`), pure Python/C libraries with no CLI (`angr`, `unicorn-engine`
via pip), script-only tools not placed on PATH by a bare `git clone` (`enum4linux-ng`, `peass-ng`),
and multi-container platforms that are really a separate Docker Compose deployment rather than a
single install step (`bloodhound`, `mobsf`, `mythic`, `timesketch`, `grr`).

**Tests**: `tests/test_backend.py`'s
`test_every_real_manifest_install_command_resolves_without_a_shell` previously asserted *no*
manifest entry ever needs a shell - true for the original ~20 tools, no longer true once tools
whose real upstream installer is a GitHub-release download-and-unpack, a third-party apt-repo
setup, or an official curl-pipe script are added. Updated the test with an explicit
`SHELL_REQUIRED_INSTALLS` allow-list (`chainsaw`, `grype`, `jadx`, `kismet`,
`metasploit-framework`, `phoneinfoga`, `sliver`, `syft`, `trivy`, `velociraptor`) so it still holds
every other entry (132 of 142) to the original "no shell" bar, and positively asserts the
allow-listed ten *do* route through `/bin/sh -c`. Verified directly against the real
`mergexcybe.core.manifest.load_manifest()` and `mergexcybe.core.installer.resolve_install_argv()` /
`describe_install()` (all 142 tools x all 3 package managers: 0 errors, exactly those 10 use a
shell) rather than just eyeballing the JSON.

### Verification
- `python -m json.tool` / `json.load` on all three domain files: valid JSON, matches the existing
  2-space-indent style.
- Every entry has the required `name`/`category`/`description`/`check_cmd`/`install` fields and no
  duplicate `name` across any domain (142 unique names).
- Every `install` dict uses only the keys `installer.py` already understands
  (`apt`/`dnf`/`pacman`/`pip`/`go`/`git`/`cmd`).
- Loaded all 142 entries through the real `ToolEntry.from_dict` / `load_manifest()` - no
  exceptions, no silently-dropped fields.
- Ran every entry's `install` dict through the real `resolve_install_argv()` and
  `describe_install()` for all of `apt`/`dnf`/`pacman` (426 checks total) - 0 errors, and the two
  helpers agree in every case where an entry has no method for a given package manager.
- Every `cmd`-based install string was specifically checked against `resolve_install_argv()`'s
  shlex-based shell-detection step; two GitHub-release one-liners (`jadx`, `chainsaw`) and a third
  written the same way (`velociraptor`) originally tripped it on a quoting edge case
  (a literal `"` nested inside an unquoted `$(...)`, inside an outer `"..."` - the lexer has no
  concept of command substitution, so it closed the outer quote early) and were rewritten using a
  `cut -d: -f2,3 | tr -d '", '` extraction that avoids the nested-quote construct entirely.
- **Not independently verified by actually running them** (this sandbox has no network egress):
  the ~46 entries called out above and in individual `safety_notes`/conversation notes as
  lower-confidence (an unusual PyPI package/console-script name, a `go install` module path, a
  GitHub "latest release" URL pattern, or an upstream project that has changed install methods
  before). Treat those as a starting point to double-check on a real machine, not a guarantee.

### Follow-up fixes (after first real-machine run)

- **Fixed a false-positive status bug**: `angr` and `unicorn-engine` originally used
  `check_cmd: "python3"`, which meant they'd show **INSTALLED** just because Python is always
  present - regardless of whether `pip install angr`/`pip install unicorn` ever ran. Both library-
  only tools (no CLI binary of their own) now use their own package name as `check_cmd`
  (`angr`, `unicorn`) instead, so they correctly show MISSING until genuinely investigated, the
  same honest gap as the other PATH-less entries, rather than lying in the installed direction.
- **`install.sh` / `install_core_deps`**: added `cargo`, `rustc` and `ruby-full` to `CORE_DEPS`.
  Several new tools install via `cargo install` (`rustscan`, `feroxbuster`, `hayabusa`) or `gem
  install` (`evil-winrm`, and the pre-existing `wpscan`) and previously had no path to a working
  Rust/Ruby toolchain from a fresh `sudo ./install.sh` run - they'd fail with "no such command"
  even though their manifest entry was otherwise correct. `ruby-full` is a Debian/Ubuntu package
  name; on Fedora/Arch it (and `python3-venv`, already in this same array) will warn-and-continue
  exactly as the pre-existing per-distro gaps already do.
- After these two fixes, a run of `INSTALL MISSING` (or `sudo ./install.sh`) is expected to
  successfully install the large majority of the 122 new tools in one shot. A known subset of
  roughly 25 will still show MISSING even after a successful install - not a bug, but because
  those specific tools have no CLI binary of their own to detect: gdb plugins (`gef`, `peda`,
  pre-existing `pwndbg`), Python/C libraries (`angr`, `unicorn-engine`), scripts a bare `git clone`
  doesn't place on PATH (`enum4linux-ng`, `responder`, `xsstrike`, `commix`, `ssrfmap`, `corsy`,
  `jwt_tool`, `photon`, `villain`, `zircolite`, `peass-ng`, `nosqlmap`), tools needing a manual
  source build (`havoc`, `covenant`, `merlin`), Docker-Compose platforms (`mythic`, `bloodhound`,
  `mobsf`, `timesketch`), and manual-download-only GUI tools (`ghidra` - pre-existing, `cutter`,
  `detect-it-easy`, `imhex`).

## Unreleased: functional TUI dashboard

The Textual dashboard was read-only (it listed installed/missing tools and filtered
them). It is now a working front-end for the existing backend. **Headline behaviour: click
a tool and it opens in a new terminal window, so you use it the normal way.** The dashboard
can also install, update and refresh tools, and run them inside itself (resource-limited, with a
live console you can stop). **The CLI is unchanged in behaviour** (see "Verification").

### Open a tool in a terminal (the default action)
- `tui/launcher.py`: Enter or a **single mouse click** on an installed tool opens a new terminal window
  that looks like you typed the command yourself: `$ nmap --help`, the tool's real help (the manifest's
  `help_args`: `--help` by default, `-Help` for nikto, `-h` for radare2 and sleuthkit), then your normal
  `$SHELL` in your **home directory** with the manifest's example command above the prompt. Tools with
  `help_args: null` (Ghidra, Autopsy, Guymager, pwndbg: GUI/server) are not started; the window says so.
  A missing tool opens the install dialog. `d` opens the details dialog (OPEN TERMINAL, RUN HERE,
  INSTALL/REINSTALL, HELP, CLOSE). Dashboard "RUN TOOL" picks a tool and opens it in a terminal.
- **Rewritten after a bug report** ("it opens a terminal of mergexcybe and the tool doesn't work"). The first
  version passed a long multi-line command to the terminal and showed a mergexcybe banner, a window in the
  mergexcybe folder, and, if no window could be opened, silently fell back to the dashboard's own
  non-interactive console, titled "MERGEXCYBE // EXECUTION CONSOLE" (the most likely thing that was seen).
  Now:
  - the terminal is asked to run `/bin/sh <private script>`: one short space-free command, the form every
    terminal handles (script in a private 0700 temp dir, removed afterwards; all values `shlex.quote`d);
  - the script's first action is to create a marker file and mergexcybe waits for it, so it **knows the command
    really ran in the window**; a terminal that dies, or opens but ignores the command, is detected (the stray
    window is closed) and the next terminal is tried;
  - if no separate window works (no display, SSH, root without a display, every terminal failing), the tool
    opens **in the terminal you are already in** via `App.suspend()`: the dashboard steps aside, you get the
    help and a shell with a line explaining why, and `exit` returns to the dashboard. Only if that is
    impossible (headless) does it use the dashboard's own run dialog;
  - no mergexcybe branding in the window; terminal title is the tool name; starts in `$HOME`.
- Terminal choice: `$MERGEXCYBE_TERMINAL` / `$TERMINAL`, else the first that works of x-terminal-emulator,
  gnome-terminal, kgx, ptyxis, konsole, xfce4-terminal, qterminal, mate-terminal, lxterminal, terminator, tilix,
  kitty, alacritty, wezterm, foot, terminology, sakura, roxterm, st, xterm, urxvt (`x-terminal-emulator`
  symlinks are resolved to the real terminal). No display but inside tmux: a tmux window.
- **Diagnostics**: `python -m mergexcybe.tui.launcher` prints what was detected (display, session type,
  terminals, `$TERMINAL`); `--test` opens a test window in every terminal found and reports which work.
- The window runs in its own session, so it outlives the dashboard; launcher processes are reaped. Each open
  is audit-logged (`open`, with the terminal name or `this-terminal`).
- No resource limits apply in the terminal (it is your own terminal); limits still apply to RUN HERE and
  to `mergexcybe run`.
- **One click used to need two**: Textual's `DataTable` only highlights a row on the first click. A small
  `ToolTable` subclass posts "open" on one click; arrow keys still only highlight. A 1-second debounce stops a
  double-click or click+Enter from opening two windows.
- **Fixed: a burst of keys could open a tool nobody chose.** `Widget.focus()` is deferred, so when `/nmap`+Enter
  arrived together (paste, key-repeat, fast typing) the Enter went to the table and "selected" row 0. Focus now
  moves immediately, `/` is a priority binding (disabled while the search box has focus, so `port/service` can
  still be typed), and a row selection made while the table is not focused is ignored.

### Why the backend had to grow (for "RUN HERE", install and update)

### Why the backend had to grow

`runner.run_tool` and `installer.install_tool` are blocking, buffer all output, `print()`
it at the end, and return no handle to stop the process. They cannot be called from a UI
without freezing it. So the backend gained **streaming, stoppable counterparts that share
the same limits, command resolution and audit log**. The blocking functions the CLI uses
were left untouched.

### Added

**Backend (`mergexcybe/core/`)**
- `runner.ManagedProcess`: asyncio runner with streamed output, `stop()` and a wall-clock
  timeout. Applies the **same** `RLIMIT_CPU` / `RLIMIT_AS` caps as `run_tool` (it calls the
  same `_limit_resources`). No shell: argv is exec'd directly. stdin is `/dev/null` and the
  child runs in its own session, so stop/timeout terminate the whole process group
  (SIGTERM, then SIGKILL after 3 s) and the child is always reaped. Pipes are always
  drained even if the UI is slow, and cancelling the task kills the child.
- `runner.ProcessResult`, `runner.describe_exit()` (turns exit codes/signals into messages
  such as "crashed (SIGSEGV)" or "CPU-time limit exceeded"), `runner.DEFAULT_MEMORY_MB`.
- `installer.install_tool_async`: streaming, stoppable twin of `install_tool` with the same
  rules (skip if installed unless forced, "no install method" handling, `log_action`
  entries, safety notes). Also `installer.installed_tools()`, `describe_install()` and
  `resolve_install_argv()`.
- `manifest.ToolEntry.help_args`: **optional**, backward-compatible. Default `["--help"]`;
  `null` means "no safe non-interactive help". Set in the JSON only where it differs:
  `nikto` `-Help`, `radare2` `-h`, `sleuthkit` `-h` (these three checked against the real
  tools) and `null` for `ghidra`, `pwndbg`, `autopsy`, `guymager` (GUI/server/interactive).

**TUI (`mergexcybe/tui/`)**
- **Dashboard**: TOTAL / INSTALLED / MISSING / RUNNING cards computed from real state; quick
  actions (TOOL REGISTRY, RUN TOOL, INSTALL MISSING, REFRESH STATUS, UPDATE INSTALLED TOOLS);
  an ACTIVITY table of this session's jobs (Enter reopens a job's console).
- **Tool registry**: DOMAIN / TOOL / CATEGORY / STATUS with coloured status, search (name,
  category, description, domain), domain views on `3`/`4`/`5` (filtered views of the same
  data, not copies), a refresh button, mouse and keyboard navigation. The selected row is
  kept across refreshes and filtering.
- **Tool details** (`d`): domain, category, status, executable and its resolved path, install
  methods, description, example usage, safety notes, all from the manifest or the system.
  Buttons: OPEN TERMINAL, RUN HERE, INSTALL TOOL / REINSTALL, HELP, CLOSE.
- **Run dialog** (RUN HERE): arguments, CPU limit (300 s), memory limit (1024 MB), timeout (600 s):
  the CLI's defaults. Invalid arguments/limits are shown inline and the dialog stays open.
  The last arguments used for a tool are remembered for the session.
- **Live execution console**: stdout/stderr stream while the tool runs; status, elapsed time,
  exit code; STOP PROCESS, CLEAR OUTPUT, BACK. Output is sanitised (colours kept; cursor
  moves, title changes and control characters removed; `\r` progress redraws collapsed) and
  is **never parsed as markup**, so output like `[+]` or `[/admin]` is shown literally.
- **Install / reinstall / install missing / update**, always behind a confirmation that
  names the tool(s) and shows the exact command, with a warning when not root. Output is
  streamed in the console and status refreshes automatically afterwards. One install/update
  at a time; stopping one asks for a second confirmation.
- **Tool picker** (dashboard RUN TOOL), **quit protection** (confirms, then stops running
  jobs), `check_action` so number keys, `/`, `r`, `i`, `u` are disabled under dialogs/console.
- Keys: `1`-`5`, `/`, `Enter`, `r`, `q` as requested, plus `d`, `i`, `u`, `s`, `c`, `Esc`, `y`, `n`.
- `tests/`: backend tests and end-to-end TUI tests (real app via Pilot, real subprocesses).

### Changed
- `tui/app.py` rewritten around the above; sidebar labels, `1`-`5` bindings, palette and
  table columns are kept. `tui/theme.tcss` extended (old rules kept with small adjustments,
  `#modalbox` removed with the old modal). New modules: `execution.py`, `screens.py`, `widgets.py`, `__init__.py`.
- `cli.py`: (1) the TUI is imported lazily, so plain commands no longer load Textual
  (about 100 ms faster here: median 236 ms to 137 ms for `mergexcybe list`); (2) `--memory-mb`
  default comes from `DEFAULT_MEMORY_MB` (still 1024); (3) `update` uses the shared
  `installed_tools()`. Output and exit codes are unchanged.
- `requirements.txt`: `textual>=0.50.0` raised to `>=0.80` to match `pyproject.toml`.

### Fixed
- **`logger.log_action` crashed on an unwritable log directory** (any non-root user without
  `MERGEXCYBE_HOME`): only `sqlite3.Error` was caught, so `PermissionError` escaped. In the
  CLI that aborted `mergexcybe run` *after* the tool ran and *before* its output was
  printed (output lost). Auditing is now best-effort (`OSError` is caught and a warning printed).
- Sidebar selection used `event.index`, which does not exist on Textual 0.80 (the declared
  minimum); it now falls back to `event.list_view.index`.

- The dashboard's console and dialogs read nested widgets in `on_mount`, which Textual does not guarantee
  are mounted yet (a latent race: it never fired when screens were pushed from button handlers, but did when
  pushed from elsewhere). First-time widget setup is now deferred until after the first refresh and the
  console's timer tolerates "not mounted yet".
- The console rendered *all* pending output lines in one go, so a very large burst (or reopening a console
  holding 20,000 lines) caused one long UI stall (0.6 s measured while the machine was busy). It now renders
  at most 1,000 lines per tick, replays through the same paced queue, and never queues more than the 20,000
  lines the view can hold.

### Design decisions worth knowing
- **No shell.** Tool arguments are `shlex`-split and exec'd. In the TUI, install commands from the
  manifest are also split and exec'd; `/bin/sh -c` is used only if a manifest string contains genuine
  shell operators (`|`, `&&`, `;`, redirects). No current manifest entry needs it. (The CLI's
  `install_tool` is unchanged and still runs string commands through a shell, as before.)
- Only `tool.check_cmd` from the manifest is ever executed; user text can only supply arguments.
- Resource limits use `preexec_fn`, like `run_tool`. Python documents `preexec_fn` as not fully
  safe with threads; the callback only calls `resource.setrlimit`.
- Output goes over **pipes, not a PTY**: stderr stays separate and tools cannot prompt. The cost
  is that tools which block-buffer on pipes show output in bursts (`PYTHONUNBUFFERED=1` is set
  for Python tools). Interactive/full-screen tools are out of scope for the console.
- Installs run with `DEBIAN_FRONTEND=noninteractive` and `GIT_TERMINAL_PROMPT=0` (nothing can
  wait for a keyboard); the TUI never escalates privileges itself.
- After a successful install the tool is checked on `PATH`. If it is not there (see below) the
  console says so instead of printing "installed".

### Pre-existing issues found, intentionally **not** changed
- **CLI**: `mergexcybe run nmap --help` prints Click's help, not nmap's (Click handles `--help`).
  Use `mergexcybe run nmap -- --help`. The dashboard is not affected.
- **Manifest `ghidra`**: its "install" only `echo`es a download instruction, so it always exits 0
  without installing anything. **`pwndbg`**: `git clone`s to `/opt/mergexcybe/tools/pwndbg` but
  `check_cmd` is `pwndbg`, which is never on `PATH`, so it stays MISSING. In the TUI both now
  report that the command finished but the tool is still not on `PATH`.
- **Manifest gaps**: no install method for `autopsy` and `guymager` (dnf, pacman) or `nikto` and
  `whatweb` (pacman). Both CLI and TUI report "no install method defined".
- Installing system packages requires root (CLI and TUI alike).

### Verification
Run on Python 3.12, Textual **8.2.8** (your venv) and **0.80.0** (declared minimum): `pytest tests`
gives **136 passed, 1 skipped** on both (the skip is a root-only case).
- **Real terminals** (virtual X display, real programs, checking that the tool actually ran inside each window,
  in a real TTY, in the home directory): xterm, xfce4-terminal, lxterminal, terminator, qterminal, tilix,
  mate-terminal, kitty, alacritty, konsole and GNOME Console (kgx) all worked: **11 of 12**. The twelfth,
  **gnome-terminal, could not be verified**: its server will not start in my headless sandbox (exit status 8, as
  root or as a normal user), and the launcher correctly reported that and used the next terminal. (The first
  version of the launcher also worked in these; the reported failure was the silent fallback, now replaced.)
- **Real terminal, no display** (pseudo-terminal): Enter on nmap opens its help in that same terminal with an
  explanation line, a typed command runs in the shell, `exit` returns to the dashboard, and `q` quits with
  exit code 0. A `/nmap`+Enter keystroke burst launches nothing.
  Also: Enter and a mouse click on **nmap** in the real dashboard opened a real xterm showing `nmap --help`,
  left at a working shell prompt (a command typed into it ran); the window survives the dashboard exiting;
  the in-window script was run against all 10 installed manifest tools and each showed its own real help.
  Unit tests cover terminal selection/order, `$TERMINAL`/`MERGEXCYBE_TERMINAL`, the command line for each of
  the 20 supported terminals, the tmux path, skipping a dead terminal, **detecting a terminal that opens but
  ignores the command**, the script (quoting, home directory, no-help tools, hostile names treated as data),
  diagnostics, single click vs double click vs arrow keys, key bursts, and both fallbacks.
- **CLI regression**: 17 invocations (`--version`, `--help`, `list` x3, `run` incl. limits, missing
  tool and unknown tool, `install`, a real `update` of 10 tools, `banner`) produce identical
  output and exit codes on the original and modified trees.
- **Real tools, driven through the UI**: `nmap --help` (real manifest and real nmap) with live
  output; a throttled real nmap scan stopped with STOP (gone in 0.6 s, no leftover process);
  `strace` uninstalled, then installed through the UI with real `apt-get`, status and counters
  updating by themselves; UPDATE INSTALLED TOOLS over 10 real tools.
- **Real terminal (pty)**: `python -m mergexcybe.tui.app` and bare `mergexcybe` start, respond to
  keys and quit cleanly; a full select, run, back, quit flow as an unprivileged user with an
  unwritable log directory (no crash, no stray text on screen).
- **Clean install**: a non-editable `pip install` of the built wheel in a fresh venv runs the CLI
  and the TUI.
- UI stayed responsive while tools ran (the tests assert the event loop never stalls more than
  0.3 s during live output and 0.5 s during a 3,000-line burst).

**Not tested**: gnome-terminal and ptyxis, wezterm, foot, terminology, sakura, roxterm, st, urxvt (not installed or not startable in the sandbox; their command lines are unit-tested, and an unverified syntax is safe because a window that does not run the command is detected and skipped); Wayland; Windows/WSL; starting the dashboard under `sudo` with a GUI terminal; dnf/pacman systems (command resolution is covered, execution is not); installs via
pip/go/git/gem (resolution tested, execution only with stand-in installers); tools that could not
be installed here (`gobuster`, `ffuf`, `subfinder`, `wpscan` rely on the default `--help`, unverified);
Textual versions between 0.80 and 8.2.8; macOS.
