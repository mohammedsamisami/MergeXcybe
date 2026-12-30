"""MergeXcybe Textual dashboard: a front-end for the same backend the CLI uses.

    Textual UI  ->  JobManager (tui/execution.py)  ->  core.runner / core.installer / core.manifest

* Tool runs go through ``core.runner.ManagedProcess`` (same CPU / memory / wall-clock
  limits as ``mergexcybe run``).
* Installs and updates go through ``core.installer.install_tool_async`` (same command
  resolution, skip rules and audit log as ``mergexcybe install`` / ``update``).
* Only tools registered in the manifest can be executed. There is no free-form shell.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import time
from functools import partial

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical
from textual.css.query import NoMatches
from textual.widgets import (
    Button,
    ContentSwitcher,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    ListItem,
    ListView,
    Static,
)

from ..core.distro import detect_distro
from ..core.installer import describe_install, installed_tools, is_installed, source_checkout
from ..core.logger import log_action
from ..core.manifest import ToolEntry, load_manifest
from ..core.runner import DEFAULT_CPU_SECONDS, DEFAULT_MEMORY_MB, DEFAULT_WALLCLOCK_SECONDS
from .banner import banner_text
from .execution import (
    STATUS_STYLES,
    Job,
    JobKind,
    JobManager,
    RunRequest,
    format_elapsed,
)
from .screens import (
    ConfirmScreen,
    ConsoleScreen,
    PayloadSectionsScreen,
    RunConfigScreen,
    ToolDetailScreen,
    ToolPickerScreen,
    domain_label,
    pretty,
)
from . import launcher
from .library_screens import grc_screen, resources_screen
from .widgets import StatCard, ToolTable

# (label, domain) pairs, in the same order as the sidebar ListView and the
# 1-5 key bindings, so the highlighted nav row and the active domain filter
# can always be kept in sync no matter which input triggered the change.
NAV_ITEMS = [
    ('1  Dashboard', None),
    ('2  Tool Registry', None),
    ('3  Penetration Testing', 'pentest'),
    ('4  Digital Forensics', 'forensics'),
    ('5  Reverse Engineering', 'reversing'),
]

INSTALLED_CELL = Text("\u25cf INSTALLED", style="bold #73f5bd")
MISSING_CELL = Text("\u25cb MISSING", style="bold #ff6b6b")
# A git-only tool's install result is a source tree, not a PATH command: present, but not runnable.
CLONED_CELL = Text("\u25c6 CLONED", style="bold #f5d76e")


def _is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


class MergeXcybeApp(App):
    CSS_PATH = 'theme.tcss'
    TITLE = 'MERGEXCYBE // SECURITY OPERATIONS'
    BINDINGS = [
        Binding('q,Q', 'request_quit', 'Quit'),
        Binding('1', 'dashboard', 'Dashboard'),
        Binding('2', 'registry', 'Registry'),
        Binding('3', 'pentest', 'Pentest'),
        Binding('4', 'forensics', 'Forensics'),
        Binding('5', 'reversing', 'Reversing'),
        Binding('/', 'search', 'Search', priority=True),  # priority: handled before later keys are routed
        Binding('d,D', 'details', 'Details'),
        Binding('r,R', 'refresh_status', 'Refresh'),
        Binding('i,I', 'install_missing', 'Install missing'),
        Binding('u,U', 'update_tools', 'Update'),
        Binding('p,P', 'payloads', 'Payloads'),
        Binding('g,G', 'grc', 'GRC'),
        Binding('e,E', 'resources', 'Resources'),
        Binding('escape', 'focus_table', 'Back to list', show=False),
    ]

    def __init__(self):
        super().__init__()
        self.domain = None
        self.tools = load_manifest()
        self._tools_by_name = {t.name: t for t in self.tools}
        self.installed: dict[str, bool] = {}   # runnable: the command is on PATH
        self.cloned: dict[str, bool] = {}      # a source checkout is present (git-only tools)
        self.last_args: dict[str, str] = {}
        self._last_activation: tuple[str, float] = ('', 0.0)
        self.jobs = JobManager(self)


    # ------------------------------------------------------------------
    # Screen plumbing
    # ------------------------------------------------------------------
    def _q(self, selector, expect_type=None):
        """Look a widget up on the *main* screen, whichever screen is currently on top.

        The dashboard and registry must keep updating (job counters, install status)
        while a modal or the console is open; App.query_one is scoped to the active
        screen on some Textual versions, so never rely on it here.
        """
        main = self.screen_stack[0]
        return main.query_one(selector, expect_type) if expect_type else main.query_one(selector)

    def _focus(self, widget) -> None:
        """Move focus *now*.

        ``Widget.focus()`` is deferred until the message queue drains, so keys that are already
        queued (a paste, key-repeat, fast typing: ``/nmap`` + Enter in one go) would still be
        delivered to the previously focused widget. That made an Enter meant for the search box
        select a table row and open a tool nobody chose.
        """
        try:
            widget.screen.set_focus(widget)
        except Exception:
            widget.focus()

    # Keys that act on the dashboard / registry. They are disabled (and hidden from
    # the footer) while a modal dialog or the execution console is on top.
    MAIN_SCREEN_ACTIONS = frozenset({
        'dashboard', 'registry', 'pentest', 'forensics', 'reversing', 'search',
        'focus_table', 'refresh_status', 'install_missing', 'update_tools', 'details', 'payloads',
        'grc', 'resources',
    })

    def check_action(self, action, parameters):
        if action in self.MAIN_SCREEN_ACTIONS and len(self.screen_stack) > 1:
            return False
        if action == 'search' and getattr(self.focused, 'id', None) == 'search':
            return False  # already typing in the search box: "/" is just a character (e.g. "port/service")
        return True

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id='body'):
            with Vertical(id='sidebar'):
                yield Static(banner_text(), id='logo')   # the MergeXcybe banner (tui/banner.py), 27x5 cells
                yield ListView(*[ListItem(Label(label)) for label, _ in NAV_ITEMS], id='nav')
                yield Static('', id='system')
            with Vertical(id='main'):
                with ContentSwitcher(initial='dashboard', id='views'):
                    with Vertical(id='dashboard'):
                        with Horizontal(id='cards'):
                            yield StatCard('TOTAL', id='card-total', tone='neutral')
                            yield StatCard('INSTALLED', id='card-installed', tone='ok')
                            yield StatCard('MISSING', id='card-missing', tone='bad')
                            yield StatCard('RUNNING', id='card-running', tone='info')
                        yield Static('QUICK ACTIONS', classes='section-title')
                        with Grid(id='quick-actions'):
                            yield Button('TOOL REGISTRY', id='qa-registry')
                            yield Button('RUN TOOL', id='qa-run', variant='success')
                            yield Button('INSTALL MISSING', id='qa-install', variant='primary')
                            yield Button('REFRESH STATUS', id='qa-refresh')
                            yield Button('UPDATE INSTALLED TOOLS', id='qa-update', variant='warning')
                            yield Button('PAYLOADS', id='qa-payloads')
                            yield Button('GRC', id='qa-grc')
                            yield Button('RESOURCES', id='qa-resources')
                        yield Static('ACTIVITY  (ENTER = open console)', classes='section-title')
                        yield DataTable(id='activity')
                        yield Static(
                            'No activity yet. Run or install a tool to see it here.',
                            id='activity-empty',
                        )
                    with Vertical(id='registry'):
                        with Horizontal(id='registry-bar'):
                            yield Input(placeholder='Search tools...  (/)', id='search')
                            yield Button('REFRESH', id='reg-refresh')
                        yield Static('', id='summary')
                        yield ToolTable(id='tools')
                        yield Static(
                            'ENTER open tool in a new terminal (missing tool: install)   D details   / search   R refresh',
                            id='registry-hint',
                        )
        yield Footer()

    def on_mount(self) -> None:
        tools = self._q('#tools', DataTable)
        tools.add_columns('DOMAIN', 'TOOL', 'CATEGORY', 'STATUS')
        # Default cursor_type is "cell", which only ever posts CellSelected -
        # RowSelected (what opens the tool details) needs "row" cursor mode.
        tools.cursor_type = 'row'
        tools.zebra_stripes = True

        activity = self._q('#activity', DataTable)
        activity.add_columns('#', 'TYPE', 'TARGET', 'STATUS', 'ELAPSED')
        activity.cursor_type = 'row'
        activity.zebra_stripes = True

        self.jobs.on_change = self._on_jobs_changed
        self.jobs.on_finished = self._on_job_finished
        self.jobs.on_install_progress = self._apply_status_now

        self.installed, self.cloned = self._compute_both()
        self._render_all()
        self.set_interval(1.0, self._tick)
        self._focus(self._q('#qa-registry', Button))

    # ------------------------------------------------------------------
    # State -> widgets
    # ------------------------------------------------------------------
    def _compute_status(self) -> dict[str, bool]:
        return {t.name: is_installed(t) for t in self.tools}

    def _compute_cloned(self) -> dict[str, bool]:
        return {t.name: source_checkout(t) is not None for t in self.tools}

    def _compute_both(self) -> tuple[dict[str, bool], dict[str, bool]]:
        return self._compute_status(), self._compute_cloned()

    def _is_cloned(self, name: str) -> bool:
        """Present as a source checkout only (a tool that is runnable is simply installed)."""
        return bool(self.cloned.get(name)) and not self.installed.get(name)

    def _present_counts(self) -> tuple[int, int, int]:
        """(installed, cloned, missing) over the whole manifest."""
        installed = sum(1 for t in self.tools if self.installed.get(t.name))
        cloned = sum(1 for t in self.tools if self._is_cloned(t.name))
        return installed, cloned, len(self.tools) - installed - cloned

    def _apply_status_now(self) -> None:
        self.installed, self.cloned = self._compute_both()
        self._render_all()

    def _render_all(self) -> None:
        self._render_system()
        self._render_cards()
        self._rebuild_table()
        self._rebuild_activity()

    def _render_system(self) -> None:
        lines = Text('SYSTEM ONLINE\nOPERATOR READY\n')
        if _is_root():
            lines.append('PRIV: ROOT')
        else:
            lines.append('PRIV: USER', style='#f5d76e')
        self._q('#system', Static).update(lines)

    def _render_cards(self) -> None:
        total = len(self.tools)
        installed, cloned, missing = self._present_counts()
        self._q('#card-total', StatCard).set_value(f'{total} TOOLS')
        # INSTALLED counts everything that is present on disk (runnable + cloned sources), so a
        # successful clone moves a tool out of MISSING; the registry shows which are which.
        self._q('#card-installed', StatCard).set_value(str(installed + cloned))
        self._q('#card-missing', StatCard).set_value(str(missing))
        self._q('#card-running', StatCard).set_value(str(self.jobs.running_count))

    def _filtered_tools(self, query: str) -> list[ToolEntry]:
        needle = query.strip().lower()
        result = []
        for t in self.tools:
            if self.domain is not None and t.domain != self.domain:
                continue
            haystack = (f'{t.name} {t.category} {pretty(t.category)} {t.domain} '
                        f'{domain_label(t.domain)} {t.description}')
            if needle in haystack.lower():
                result.append(t)
        return result

    def _rebuild_table(self, query: str | None = None) -> None:
        if query is None:
            query = self._q('#search', Input).value
        table = self._q('#tools', DataTable)
        previous = self._selected_tool_name()
        table.clear()
        shown = self._filtered_tools(query)
        for t in shown:
            table.add_row(
                t.domain.upper(),
                Text(t.name, style='bold'),
                pretty(t.category),
                INSTALLED_CELL if self.installed.get(t.name)
                else CLONED_CELL if self._is_cloned(t.name) else MISSING_CELL,
                key=t.name,
            )
        if previous is not None:  # keep the operator's place across refreshes / filtering
            for index, t in enumerate(shown):
                if t.name == previous:
                    table.move_cursor(row=index)
                    break
        installed, cloned, _missing = self._present_counts()
        view = (self.domain or 'ALL').upper()
        detail = f' ({installed} runnable + {cloned} cloned)' if cloned else ''
        self._q('#summary', Static).update(
            Text(
                f'\n  TOOL COVERAGE  {installed + cloned}/{len(self.tools)} INSTALLED{detail}     |     '
                f'VIEW: {view}     |     SHOWING {len(shown)}\n'
            )
        )

    def _selected_tool_name(self) -> str | None:
        table = self._q('#tools', DataTable)
        if table.row_count == 0:
            return None
        try:
            return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        except Exception:
            return None

    def _rebuild_activity(self) -> None:
        activity = self._q('#activity', DataTable)
        previous_row = activity.cursor_row if activity.row_count else 0
        activity.clear()
        for job in reversed(self.jobs.jobs):  # newest first
            activity.add_row(
                str(job.id),
                job.kind.value.upper(),
                job.title,
                Text(job.status.value, style=STATUS_STYLES[job.status]),
                format_elapsed(job.elapsed),
                key=str(job.id),
            )
        if activity.row_count:
            activity.move_cursor(row=min(previous_row, activity.row_count - 1))
        has_jobs = bool(self.jobs.jobs)
        self._q('#activity-empty', Static).display = not has_jobs
        activity.display = has_jobs

    def _tick(self) -> None:
        # Elapsed times only change while something is running.
        if self.jobs.active_jobs and self._q('#views', ContentSwitcher).current == 'dashboard':
            self._rebuild_activity()

    def _on_jobs_changed(self) -> None:
        try:
            self._render_cards()
            self._rebuild_activity()
        except NoMatches:  # app is starting up or shutting down
            pass

    def _on_job_finished(self, job: Job) -> None:
        # Installs / updates change what is on disk: refresh status when they end.
        try:
            if job.kind is not JobKind.RUN:
                self._apply_status_now()
        except NoMatches:
            return
        watching = isinstance(self.screen, ConsoleScreen) and self.screen.job is job
        if not watching:
            severity = {'COMPLETED': 'information', 'STOPPED': 'warning', 'PARTIAL': 'warning'}.get(
                job.status.value, 'error'
            )
            self.notify(f'{job.title}: {job.status.value}', title=job.kind.value.upper(), severity=severity)

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------
    def _show_view(self, view: str) -> None:
        self._q('#views', ContentSwitcher).current = view
        if view == 'dashboard':
            self._rebuild_activity()

    def _select_domain(self, domain, nav_index):
        """Set the active domain filter and keep the sidebar highlight in sync,
        regardless of whether this was triggered by a number key or a click."""
        self.domain = domain
        nav = self._q('#nav', ListView)
        if nav.index != nav_index:
            nav.index = nav_index
        if nav_index == 0:
            self._show_view('dashboard')
            self._focus(self._q('#qa-registry', Button))
        else:
            self._rebuild_table()
            self._show_view('registry')
            self._focus(self._q('#tools', DataTable))

    def action_dashboard(self): self._select_domain(None, 0)
    def action_registry(self): self._select_domain(None, 1)
    def action_pentest(self): self._select_domain('pentest', 2)
    def action_forensics(self): self._select_domain('forensics', 3)
    def action_reversing(self): self._select_domain('reversing', 4)

    def action_search(self):
        if self._q('#views', ContentSwitcher).current != 'registry':
            self._select_domain(self.domain, 1)
        self._focus(self._q('#search', Input))

    def action_focus_table(self):
        if self._q('#views', ContentSwitcher).current == 'registry':
            self._focus(self._q('#tools', DataTable))
        else:
            self._focus(self._q('#qa-registry', Button))

    def on_list_view_selected(self, event):
        # Fires on Enter *and* on mouse click - makes the sidebar an actual
        # nav menu instead of a highlight-only decoration.
        if event.list_view.id != 'nav':
            return
        actions = [self.action_dashboard, self.action_registry, self.action_pentest,
                   self.action_forensics, self.action_reversing]
        # `event.index` only exists on newer Textual; the ListView always knows its index.
        index = getattr(event, 'index', None)
        if index is None:
            index = event.list_view.index
        if index is not None and 0 <= index < len(actions):
            actions[index]()

    def on_input_changed(self, event):
        if event.input.id == 'search':
            self._rebuild_table(event.value)

    def on_input_submitted(self, event):
        if event.input.id == 'search':
            self._focus(self._q('#tools', DataTable))

    def on_data_table_row_selected(self, event):
        table_id = event.data_table.id
        if table_id == 'tools':
            if self.focused is not event.data_table:  # a stray/queued Enter: not a deliberate choice
                return
            self._activate_tool(event.row_key.value)  # Enter on a row
        elif table_id == 'activity':
            job = self.jobs.get(int(event.row_key.value))
            if job is not None:
                self.push_screen(ConsoleScreen(job))

    def on_tool_table_row_clicked(self, event) -> None:
        self._activate_tool(event.row_key.value)  # a single mouse click on a row

    def _activate_tool(self, name: str) -> None:
        """The registry's default action for a tool: open it in a new terminal (or, if it is
        missing, show the install dialog)."""
        tool = self._tools_by_name.get(name)
        if tool is None:
            return
        # A double-click, or a click followed by Enter, must not open two windows.
        last_name, last_time = self._last_activation
        now = time.monotonic()
        if last_name == name and now - last_time < 1.0:
            return
        self._last_activation = (name, now)
        if self.installed.get(tool.name):
            self.open_in_terminal(tool)
        else:
            self.open_details(tool.name)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        handlers = {
            'qa-registry': self.action_registry,
            'qa-run': self.action_run_tool,
            'qa-install': self.action_install_missing,
            'qa-refresh': self.action_refresh_status,
            'qa-update': self.action_update_tools,
            'qa-payloads': self.action_payloads,
            'qa-grc': self.action_grc,
            'qa-resources': self.action_resources,
            'reg-refresh': self.action_refresh_status,
        }
        handler = handlers.get(event.button.id or '')
        if handler is not None:
            handler()

    # ------------------------------------------------------------------
    # Status refresh
    # ------------------------------------------------------------------
    def action_refresh_status(self) -> None:
        self.run_worker(self._refresh_status(), name='refresh-status', group='status',
                        exclusive=True, exit_on_error=False)

    async def _refresh_status(self) -> None:
        # PATH lookups run in a thread so a slow filesystem can never stall the UI.
        status, cloned = await asyncio.to_thread(self._compute_both)
        self.installed, self.cloned = status, cloned
        self._render_all()
        installed, n_cloned, missing = self._present_counts()
        summary = (f'{installed} installed, {n_cloned} cloned, {missing} missing' if n_cloned
                   else f'{installed} installed, {missing} missing')
        self.notify(summary, title='Status refreshed', timeout=3)

    # ------------------------------------------------------------------
    # Tool details -> run / install / help
    # ------------------------------------------------------------------
    def open_details(self, name: str) -> None:
        tool = self._tools_by_name.get(name)
        if tool is None:
            return
        installed = self.installed.get(tool.name, False)
        path = shutil.which(tool.check_cmd) if installed else None
        checkout = source_checkout(tool) if not installed else None
        self.push_screen(
            ToolDetailScreen(tool, installed, path, str(checkout) if checkout else None),
            partial(self._on_detail_action, tool),
        )

    def _on_detail_action(self, tool: ToolEntry, action: str | None) -> None:
        if action == 'terminal':
            self.open_in_terminal(tool)
        elif action == 'run':
            self.begin_run(tool)
        elif action == 'install':
            present = self.installed.get(tool.name, False) or self._is_cloned(tool.name)
            self.begin_install([tool], force=present, kind=JobKind.INSTALL)   # force = reinstall / git pull
        elif action == 'help':
            self.begin_help(tool)

    def action_run_tool(self) -> None:
        installed = [t for t in self.tools if self.installed.get(t.name)]
        if not installed:
            self.notify('No tools are installed yet. Use INSTALL MISSING first.', severity='warning')
            return
        self.push_screen(ToolPickerScreen(installed), lambda tool: self.open_in_terminal(tool) if tool else None)

    def action_details(self) -> None:
        if self._q('#views', ContentSwitcher).current != 'registry':
            return
        name = self._selected_tool_name()
        if name is not None:
            self.open_details(name)

    def action_payloads(self) -> None:
        """Open the payload/wordlist reference library (sections -> files -> preview)."""
        self.push_screen(PayloadSectionsScreen())

    def action_grc(self) -> None:
        """Open the GRC frameworks library (categories -> frameworks -> PDF / official page)."""
        self.push_screen(grc_screen())

    def action_resources(self) -> None:
        """Open the study-resources library (categories -> books, guides, repos, lists)."""
        self.push_screen(resources_screen())

    def open_in_terminal(self, tool: ToolEntry) -> None:
        """Open the tool in a new terminal window (falls back to the in-dashboard run dialog)."""
        path = shutil.which(tool.check_cmd)
        if path is None:
            self.notify(f'{tool.name} is not installed ({tool.check_cmd} not found on PATH).',
                        title='Cannot open', severity='error')
            self._apply_status_now()
            return
        self.run_worker(self._open_in_terminal(tool, path), name=f'open-{tool.name}',
                        exit_on_error=False)

    async def _open_in_terminal(self, tool: ToolEntry, path: str) -> None:
        self.notify(f'Opening {tool.name}...', timeout=2)
        # Starting a window is checked (up to a few seconds): keep it off the UI loop.
        result = await asyncio.to_thread(
            launcher.open_tool_in_terminal, tool.name, path, tool.run_template, tool.help_args
        )
        if result.ok:
            log_action('open', tool.name, result.terminal, 0)
            self.notify(f'{tool.name} opened in a new terminal ({result.terminal}).', title='Opened', timeout=3)
            return
        # No separate window possible (no desktop, SSH, root without a display, a broken terminal...):
        # hand THIS terminal to the tool instead, so it still opens in a real terminal.
        if self._run_in_this_terminal(tool, path, result.message):
            log_action('open', tool.name, 'this-terminal', 0)
            return
        self.notify(f'{result.message}. Running inside the dashboard instead.',
                    title='No terminal', severity='warning', timeout=8)
        self.begin_run(tool)

    def _run_in_this_terminal(self, tool: ToolEntry, path: str, reason: str) -> bool:
        """Step the dashboard aside and give this terminal to the tool; `exit` brings the dashboard back."""
        short = ' '.join(reason.split())[:180]
        notice = (f"No separate terminal window could be opened ({short}). Running here instead: "
                  f"type 'exit' to go back to the dashboard.")
        directory, script, _ = launcher.prepare_script(
            tool.name, path, tool.run_template, tool.help_args, with_marker=False, notice=notice
        )
        try:
            with self.suspend():  # raises if this driver cannot suspend (e.g. headless): caller falls back
                subprocess.run(['/bin/sh', script])
        except Exception:
            return False
        finally:
            shutil.rmtree(directory, ignore_errors=True)
        self._apply_status_now()  # you may have installed something in that shell
        return True

    def begin_run(self, tool: ToolEntry) -> None:
        if shutil.which(tool.check_cmd) is None:
            self.notify(f'{tool.name} is not installed ({tool.check_cmd} not found on PATH).',
                        title='Cannot run', severity='error')
            self._apply_status_now()
            return
        self.push_screen(RunConfigScreen(tool, self.last_args.get(tool.name, '')), self._on_run_request)

    def _on_run_request(self, request: RunRequest | None) -> None:
        if request is None:
            return
        self.last_args[request.tool.name] = request.raw_args
        try:
            job = self.jobs.start_run(
                request.tool,
                request.args,
                cpu_seconds=request.cpu_seconds,
                memory_mb=request.memory_mb,
                timeout_seconds=request.timeout_seconds,
            )
        except FileNotFoundError as exc:
            self.notify(str(exc), title='Cannot run', severity='error')
            self._apply_status_now()
            return
        self.push_screen(ConsoleScreen(job))

    def begin_help(self, tool: ToolEntry) -> None:
        if tool.help_args is None:
            self.notify(f'{tool.name} has no safe non-interactive help.', severity='warning')
            return
        try:
            job = self.jobs.start_run(
                tool,
                list(tool.help_args),
                cpu_seconds=DEFAULT_CPU_SECONDS,
                memory_mb=DEFAULT_MEMORY_MB,
                timeout_seconds=DEFAULT_WALLCLOCK_SECONDS,
                label='help',
            )
        except FileNotFoundError as exc:
            self.notify(str(exc), title='Cannot run', severity='error')
            return
        self.push_screen(ConsoleScreen(job))

    # ------------------------------------------------------------------
    # Install / update (always behind a confirmation)
    # ------------------------------------------------------------------
    def _package_manager(self) -> str | None:
        try:
            return detect_distro().package_manager
        except RuntimeError as exc:
            self.notify(str(exc), title='Cannot install', severity='error')
            return None

    def begin_install(self, tools: list[ToolEntry], *, force: bool, kind: JobKind) -> None:
        if not tools:
            return
        if self.jobs.has_active_install():
            self.notify('An install/update is already running. Wait for it or stop it first.',
                        severity='warning')
            return
        pkg_manager = self._package_manager()
        if pkg_manager is None:
            return

        body = Text()
        body.append('This may download packages and modify the system.\n\n')
        if len(tools) == 1:
            body.append('Tool:     ', style='bold #8fa7c4')
            body.append(tools[0].name + '\n', style='bold #62ddff')
            body.append('Command:  ', style='bold #8fa7c4')
            body.append((describe_install(tools[0], pkg_manager) or 'no install method for this system') + '\n')
        else:
            body.append(f'{len(tools)} tools ', style='bold #8fa7c4')
            body.append(f'(package manager: {pkg_manager}):\n', style='bold #8fa7c4')
            body.append(', '.join(t.name for t in tools) + '\n', style='bold #62ddff')
            if kind is JobKind.UPDATE:
                body.append("\nEach tool's installer is re-run (forced reinstall), exactly like "
                            "'mergexcybe update'.\n", style='dim')
        warning = ''
        if not _is_root():
            warning = ("Not running as root: system package installs will probably fail with 'Permission "
                       "denied'. Restart with sudo, e.g.  sudo \"$(command -v mergexcybe)\"")

        if kind is JobKind.UPDATE:
            title, confirm = f'Update {len(tools)} installed tools?', 'UPDATE'
        elif len(tools) == 1:
            title = f'{"Reinstall" if force else "Install"} {tools[0].name}?'
            confirm = 'REINSTALL' if force else 'INSTALL'
        else:
            title, confirm = f'Install {len(tools)} missing tools?', 'INSTALL'

        def confirmed(yes: bool | None) -> None:
            if not yes:
                return
            if self.jobs.has_active_install():  # re-check: state may have changed while the dialog was open
                self.notify('An install/update is already running.', severity='warning')
                return
            job = self.jobs.start_install(tools, pkg_manager, force=force, kind=kind)
            self.push_screen(ConsoleScreen(job))

        self.push_screen(
            ConfirmScreen(title, body, confirm_label=confirm, warning=warning, confirm_variant='warning'),
            confirmed,
        )

    def action_install_missing(self) -> None:
        missing = [t for t in self.tools if not self.installed.get(t.name) and not self._is_cloned(t.name)]
        if not missing:
            self.notify('Nothing to install: every tool in the manifest is present.', title='All installed')
            return
        self.begin_install(missing, force=False, kind=JobKind.INSTALL)

    def action_update_tools(self) -> None:
        # Same selection the CLI's `mergexcybe update` uses.
        targets = installed_tools()
        if not targets:
            self.notify('No installed tools to update.', severity='warning')
            return
        self.begin_install(targets, force=True, kind=JobKind.UPDATE)

    # ------------------------------------------------------------------
    # Quit (never leave tools running behind the operator's back)
    # ------------------------------------------------------------------
    def action_request_quit(self) -> None:
        running = self.jobs.running_count
        if running == 0:
            self.exit()
            return
        noun = 'process is' if running == 1 else 'processes are'
        self.push_screen(
            ConfirmScreen(
                'Quit MergeXcybe?',
                f'{running} {noun} still running. Quitting will stop {"it" if running == 1 else "them"}.',
                confirm_label='STOP & QUIT',
                cancel_label='STAY',
                confirm_variant='error',
            ),
            self._quit_confirmed,
        )

    def _quit_confirmed(self, yes: bool | None) -> None:
        if yes:
            self.run_worker(self._shutdown(), name='shutdown', exit_on_error=False)

    async def _shutdown(self) -> None:
        await self.jobs.stop_all()
        self.exit()

    def action_quit(self) -> None:  # Ctrl+Q (Textual's built-in binding) gets the same safeguard
        self.action_request_quit()


def main():
    app = MergeXcybeApp()
    app.run()


if __name__ == "__main__":
    main()
