"""Modal dialogs and the live execution console for the MergeXcybe TUI.

None of these screens run anything themselves. They collect a decision from the
operator and hand it back to the app, which drives the backend through
``execution.JobManager``.
"""
from __future__ import annotations

import shutil

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Input, RichLog, Static

from ..core.manifest import ToolEntry
from ..core.payloads import PayloadFile, human_size, list_sections, read_preview
from ..core.runner import DEFAULT_CPU_SECONDS, DEFAULT_MEMORY_MB, DEFAULT_WALLCLOCK_SECONDS
from .execution import (
    STATUS_STYLES,
    Job,
    JobKind,
    OutputLine,
    RunRequest,
    format_elapsed,
    parse_arguments,
    render_output_line,
    validate_limits,
)

DOMAIN_LABELS = {
    "pentest": "Penetration Testing",
    "forensics": "Digital Forensics",
    "reversing": "Reverse Engineering",
}


def domain_label(domain: str) -> str:
    return DOMAIN_LABELS.get(domain, domain.replace("-", " ").title())


def pretty(value: str) -> str:
    """``network-scanning`` -> ``Network Scanning``."""
    return value.replace("-", " ").replace("_", " ").title()


# ---------------------------------------------------------------------------
# Confirmation
# ---------------------------------------------------------------------------

class ConfirmScreen(ModalScreen[bool]):
    """Yes/no confirmation. CANCEL has focus by default so Enter never confirms by reflex."""

    BINDINGS = [
        Binding("escape,n", "cancel", "Cancel"),
        Binding("y", "confirm", "Confirm"),
    ]

    def __init__(
        self,
        title: str,
        body: str | Text,
        *,
        confirm_label: str = "CONFIRM",
        cancel_label: str = "CANCEL",
        warning: str = "",
        confirm_variant: str = "warning",
    ) -> None:
        super().__init__()
        self._title = title
        self._body = body if isinstance(body, Text) else Text(body)
        self._confirm_label = confirm_label
        self._cancel_label = cancel_label
        self._warning = warning
        self._variant = confirm_variant

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(Text(self._title), classes="dialog-title")
            with VerticalScroll(classes="dialog-scroll"):
                yield Static(self._body, classes="dialog-body")
                if self._warning:
                    yield Static(Text("\u26a0 " + self._warning), classes="dialog-warning")
            yield Static(Text("Y = confirm   N / Esc = cancel", style="dim"), classes="dialog-hint")
            with Horizontal(classes="dialog-buttons"):
                yield Button(self._cancel_label, id="cancel")
                yield Button(self._confirm_label, id="confirm", variant=self._variant)  # type: ignore[arg-type]

    def on_mount(self) -> None:
        # Nested children may still be mounting here: set focus once the first refresh is done.
        self.call_after_refresh(self._focus, "#cancel")

    def _focus(self, selector: str) -> None:
        try:
            self.query_one(selector).focus()
        except NoMatches:
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "confirm")

    def action_cancel(self) -> None:
        self.dismiss(False)

    def action_confirm(self) -> None:
        self.dismiss(True)


# ---------------------------------------------------------------------------
# Tool details
# ---------------------------------------------------------------------------

class ToolDetailScreen(ModalScreen[str]):
    """Details for one manifest tool.

    Dismisses with "terminal" | "run" | "install" | "help" | "" (close).
    """

    BINDINGS = [Binding("escape,q", "close", "Close")]

    def __init__(
        self, tool: ToolEntry, installed: bool, resolved_path: str | None, cloned_path: str | None = None,
    ) -> None:
        super().__init__()
        self.tool = tool
        self.installed = installed
        self.resolved_path = resolved_path
        # A git-only tool that is cloned: present on disk but not a command, so not runnable.
        self.cloned_path = cloned_path if not installed else None

    def _details(self) -> Text:
        tool = self.tool
        text = Text()

        def field(label: str, value: str | Text, style: str = "") -> None:
            text.append(f"{label:<13}", style="bold #8fa7c4")
            text.append_text(value if isinstance(value, Text) else Text(value, style=style))
            text.append("\n")

        field("Domain", domain_label(tool.domain))
        field("Category", pretty(tool.category))
        if self.installed:
            field("Status", Text("\u25cf Installed", style="bold #73f5bd"))
        elif self.cloned_path:
            field("Status", Text("\u25c6 Cloned (source checkout - not a PATH command)", style="bold #f5d76e"))
        else:
            field("Status", Text("\u25cb Missing", style="bold #ff6b6b"))
        if self.cloned_path:
            field("Location", self.cloned_path)
        else:
            exe = tool.check_cmd
            if self.resolved_path and self.resolved_path != exe:
                exe = f"{exe}  ({self.resolved_path})"
            field("Executable", exe)
        methods = ", ".join(tool.install) if tool.install else "none defined"
        field("Install via", methods)
        text.append("\nDescription\n", style="bold #8fa7c4")
        text.append(tool.description or "(no description in manifest)")
        text.append("\n")
        if tool.run_template:
            text.append("\nExample usage\n", style="bold #8fa7c4")
            text.append(tool.run_template, style="#e7f4ff")
            text.append("\n")
        if tool.safety_notes:
            text.append("\nSafety notes\n", style="bold #f5d76e")
            text.append(tool.safety_notes, style="#f5d76e")
            text.append("\n")
        return text

    def compose(self) -> ComposeResult:
        has_help = self.tool.help_args is not None
        with Vertical(classes="dialog dialog-wide"):
            yield Static(Text.assemble(("TOOL: ", "bold"), (self.tool.name, "bold #62ddff")), classes="dialog-title")
            with VerticalScroll(classes="dialog-scroll"):
                yield Static(self._details(), classes="dialog-body")
            with Horizontal(classes="dialog-buttons"):
                terminal = Button("OPEN TERMINAL", id="btn-terminal", variant="success", disabled=not self.installed)
                terminal.tooltip = (
                    "Open the tool in a new terminal window" if self.installed else "Install the tool first"
                )
                yield terminal
                run = Button("RUN HERE", id="btn-run", disabled=not self.installed)
                run.tooltip = (
                    "Run inside the dashboard: resource-limited, with a live console you can stop"
                    if self.installed
                    else "Install the tool first"
                )
                yield run
                present = self.installed or bool(self.cloned_path)
                yield Button(
                    "REINSTALL" if self.installed else "UPDATE SOURCE" if self.cloned_path else "INSTALL TOOL",
                    id="btn-install",
                    variant="warning" if present else "primary",
                )
                help_button = Button("VIEW HELP", id="btn-help", disabled=not (self.installed and has_help))
                if self.installed and not has_help:
                    help_button.tooltip = "This tool has no safe non-interactive help (GUI/interactive tool)"
                yield help_button
                yield Button("CLOSE", id="btn-close")

    def on_mount(self) -> None:
        self.call_after_refresh(self._focus_default)

    def _focus_default(self) -> None:
        try:
            self.query_one("#btn-terminal" if self.installed else "#btn-install", Button).focus()
        except NoMatches:
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(
            {"btn-terminal": "terminal", "btn-run": "run", "btn-install": "install", "btn-help": "help"}.get(
                event.button.id or "", ""
            )
        )

    def action_close(self) -> None:
        self.dismiss("")


# ---------------------------------------------------------------------------
# Run configuration
# ---------------------------------------------------------------------------

class RunConfigScreen(ModalScreen["RunRequest | None"]):
    """Arguments + resource limits for one run. Dismisses with a validated RunRequest or None."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, tool: ToolEntry, initial_args: str = "") -> None:
        super().__init__()
        self.tool = tool
        self.initial_args = initial_args

    def _template_hint(self) -> str:
        # run_template starts with the executable; show only the arguments part.
        parts = self.tool.run_template.split(None, 1)
        return parts[1] if len(parts) > 1 else ""

    def compose(self) -> ComposeResult:
        hint = self._template_hint()
        with Vertical(classes="dialog dialog-wide"):
            yield Static(Text("MERGEXCYBE // TOOL EXECUTION"), classes="dialog-title")
            with VerticalScroll(classes="dialog-scroll"):
                yield Static(
                    Text.assemble(("Tool: ", "bold #8fa7c4"), (self.tool.name, "bold #62ddff")),
                    classes="dialog-body",
                )
                if self.tool.run_template:
                    yield Static(
                        Text.assemble(("Example: ", "dim"), (self.tool.run_template, "dim #e7f4ff")),
                        classes="dialog-body",
                    )
                yield Static(Text("Arguments", style="bold #8fa7c4"), classes="field-label")
                yield Input(
                    value=self.initial_args,
                    placeholder=hint or "arguments (optional)",
                    id="args",
                )
                with Horizontal(classes="limits"):
                    with Vertical(classes="limit"):
                        yield Static(Text("CPU Limit (seconds)", style="bold #8fa7c4"), classes="field-label")
                        yield Input(value=str(DEFAULT_CPU_SECONDS), type="integer", id="cpu")
                    with Vertical(classes="limit"):
                        yield Static(Text("Memory Limit (MB)", style="bold #8fa7c4"), classes="field-label")
                        yield Input(value=str(DEFAULT_MEMORY_MB), type="integer", id="mem")
                    with Vertical(classes="limit"):
                        yield Static(Text("Timeout (seconds)", style="bold #8fa7c4"), classes="field-label")
                        yield Input(value=str(DEFAULT_WALLCLOCK_SECONDS), type="integer", id="timeout")
                yield Static(
                    Text(
                        "Arguments are split like a shell would (quotes allowed) but are never "
                        "passed to a shell.",
                        style="dim",
                    ),
                    classes="dialog-hint",
                )
                yield Static("", id="error", classes="dialog-error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("CANCEL", id="cancel")
                yield Button("RUN", id="run", variant="success")

    def on_mount(self) -> None:
        self.call_after_refresh(self._focus_args)

    def _focus_args(self) -> None:
        try:
            self.query_one("#args", Input).focus()
        except NoMatches:
            pass

    def _show_error(self, message: str) -> None:
        self.query_one("#error", Static).update(Text("\u2716 " + message))

    def _submit(self) -> None:
        raw_args = self.query_one("#args", Input).value
        try:
            args = parse_arguments(raw_args)
            cpu, mem, timeout = validate_limits(
                self.query_one("#cpu", Input).value,
                self.query_one("#mem", Input).value,
                self.query_one("#timeout", Input).value,
            )
        except ValueError as exc:
            self._show_error(str(exc))
            return
        if shutil.which(self.tool.check_cmd) is None:
            self._show_error(f"{self.tool.check_cmd} is not installed. Install it first.")
            return
        self.dismiss(RunRequest(self.tool, args, cpu, mem, timeout, raw_args))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "run":
            self._submit()
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


# ---------------------------------------------------------------------------
# Tool picker (dashboard "RUN TOOL")
# ---------------------------------------------------------------------------

class ToolPickerScreen(ModalScreen["ToolEntry | None"]):
    """Pick one of the installed tools to run."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, tools: list[ToolEntry]) -> None:
        super().__init__()
        self.tools = tools

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog dialog-wide"):
            yield Static(Text("SELECT A TOOL TO RUN"), classes="dialog-title")
            yield Input(placeholder="filter installed tools...", id="picker-search")
            yield DataTable(id="picker-table", cursor_type="row", zebra_stripes=True)
            yield Static(Text("ENTER = select   Esc = cancel", style="dim"), classes="dialog-hint")
            with Horizontal(classes="dialog-buttons"):
                yield Button("CANCEL", id="cancel")

    def on_mount(self) -> None:
        self.call_after_refresh(self._setup)

    def _setup(self) -> None:
        try:
            table = self.query_one("#picker-table", DataTable)
        except NoMatches:
            return
        table.add_columns("TOOL", "DOMAIN", "CATEGORY")
        self._fill("")
        table.focus()

    def _fill(self, query: str) -> None:
        table = self.query_one("#picker-table", DataTable)
        table.clear()
        needle = query.strip().lower()
        for tool in self.tools:
            hay = f"{tool.name} {tool.domain} {tool.category} {tool.description}".lower()
            if needle in hay:
                table.add_row(
                    Text(tool.name, style="bold"),
                    domain_label(tool.domain),
                    pretty(tool.category),
                    key=tool.name,
                )

    def on_input_changed(self, event: Input.Changed) -> None:
        event.stop()
        self._fill(event.value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.query_one("#picker-table", DataTable).focus()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        name = event.row_key.value
        self.dismiss(next((t for t in self.tools if t.name == name), None))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


# ---------------------------------------------------------------------------
# Live execution console
# ---------------------------------------------------------------------------

class ConsoleScreen(Screen):
    """Live view of one job. Closing it (BACK) does not stop the job."""

    BINDINGS = [
        Binding("escape,b", "back", "Back"),
        Binding("s", "stop", "Stop process"),
        Binding("c", "clear", "Clear output"),
    ]

    FLUSH_INTERVAL = 0.05
    CHUNK_LINES = 1000  # most lines rendered per tick: a huge burst must not freeze the UI in one big render

    def __init__(self, job: Job) -> None:
        super().__init__()
        self.job = job
        self._pending: list[OutputLine] = []
        self._meta_signature: tuple | None = None

    def compose(self) -> ComposeResult:
        title = "EXECUTION CONSOLE" if self.job.kind is JobKind.RUN else "INSTALLATION CONSOLE"
        yield Static(Text(f"MERGEXCYBE // {title}"), id="console-title")
        yield Static("", id="console-meta")
        yield Static(Text(f"$ {self.job.command}", style="bold #e7f4ff"), id="console-command")
        yield RichLog(id="console-log", wrap=True, markup=False, highlight=False, min_width=20, max_lines=Job.MAX_LINES)
        with Horizontal(id="console-buttons"):
            yield Button("STOP PROCESS", id="stop", variant="error")
            yield Button("CLEAR OUTPUT", id="clear")
            yield Button("BACK", id="back", variant="primary")
        yield Footer()

    def on_mount(self) -> None:
        # Replay what the job already printed through the same paced queue as live output.
        # (No await between this and subscribe(), so nothing is lost or duplicated.)
        self._pending.extend(self.job.lines)
        self.job.subscribe(self._on_job_event)
        self.set_interval(self.FLUSH_INTERVAL, self._tick)
        # Nested children may still be mounting here: do the widget work after the first refresh.
        self.call_after_refresh(self._finish_mount)

    def _finish_mount(self) -> None:
        self._refresh_meta(force=True)
        try:
            self.query_one("#back", Button).focus()
        except NoMatches:
            pass

    def on_unmount(self) -> None:
        self.job.unsubscribe(self._on_job_event)

    # -- job -> screen -------------------------------------------------
    def _on_job_event(self, job: Job, new_lines: list[OutputLine]) -> None:
        if new_lines:
            self._pending.extend(new_lines)

    def _tick(self) -> None:
        try:
            self.query_one("#console-log", RichLog)
        except NoMatches:
            return  # still mounting: try again next tick
        if self._pending:
            # The view only keeps the last MAX_LINES anyway: never queue more than that.
            if len(self._pending) > Job.MAX_LINES:
                skipped = len(self._pending) - Job.MAX_LINES
                self._pending = [
                    OutputLine("system", f"\u25cc {skipped} earlier lines not shown (view keeps the last {Job.MAX_LINES})")
                ] + self._pending[-Job.MAX_LINES:]
            batch = self._pending[: self.CHUNK_LINES]
            del self._pending[: self.CHUNK_LINES]
            self._write(batch)
        self._refresh_meta()

    def _write(self, lines: list[OutputLine]) -> None:
        # One write per batch keeps a chatty tool from flooding the UI with refreshes.
        combined = Text("\n").join(render_output_line(line) for line in lines)
        self.query_one("#console-log", RichLog).write(combined)

    def _refresh_meta(self, force: bool = False) -> None:
        job = self.job
        signature = (job.status, job.exit_code, job.step, int(job.elapsed))
        if not force and signature == self._meta_signature:
            return
        try:
            meta_widget = self.query_one("#console-meta", Static)
            stop_button = self.query_one("#stop", Button)
        except NoMatches:
            return  # still mounting; the next tick retries
        self._meta_signature = signature
        meta = Text()
        meta.append("Tool: ", style="bold #8fa7c4")
        meta.append(job.title, style="bold #62ddff")
        meta.append("   Status: ", style="bold #8fa7c4")
        meta.append(job.status.value, style=STATUS_STYLES[job.status])
        if job.total_steps > 1 or job.kind is not JobKind.RUN:
            meta.append("   Step: ", style="bold #8fa7c4")
            meta.append(f"{job.step}/{job.total_steps}" + (f" {job.step_label}" if job.step_label else ""))
        meta.append("   Elapsed: ", style="bold #8fa7c4")
        meta.append(format_elapsed(job.elapsed))
        if job.exit_code is not None:
            meta.append("   Exit: ", style="bold #8fa7c4")
            meta.append(str(job.exit_code))
        meta_widget.update(meta)
        stop_button.disabled = not job.active or job.stop_requested

    # -- actions -------------------------------------------------------
    def action_back(self) -> None:
        if self.job.active:
            self.app.notify(
                "Still running in the background. Reopen it from ACTIVITY on the dashboard.",
                title=self.job.title,
                timeout=5,
            )
        self.app.pop_screen()

    def action_clear(self) -> None:
        self.job.clear_output()
        self._pending.clear()
        self.query_one("#console-log", RichLog).clear()

    def action_stop(self) -> None:
        job = self.job
        if not job.active or job.stop_requested:
            return
        if job.kind is JobKind.RUN:
            self.app.jobs.stop(job)  # type: ignore[attr-defined]
            return

        def confirmed(yes: bool | None) -> None:
            if yes:
                self.app.jobs.stop(job)  # type: ignore[attr-defined]

        self.app.push_screen(
            ConfirmScreen(
                "Stop installation?",
                "Interrupting a package manager part-way can leave packages half-installed "
                "or half-configured. Remaining tools will be skipped.",
                confirm_label="STOP",
                cancel_label="KEEP RUNNING",
                confirm_variant="error",
            ),
            confirmed,
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        {"stop": self.action_stop, "clear": self.action_clear, "back": self.action_back}[event.button.id or "back"]()


# ---------------------------------------------------------------------------
# Payload library (read-only browser for the synced community collection)
# ---------------------------------------------------------------------------

class PayloadPreviewScreen(ModalScreen[None]):
    """One payload file: its full path (for copying out via the terminal's own
    mouse-select), size, and a bounded text preview. Never edits or deletes."""

    BINDINGS = [Binding("escape,b", "close", "Back")]

    def __init__(self, payload: PayloadFile) -> None:
        super().__init__()
        self.payload = payload

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog dialog-wide"):
            yield Static(
                Text.assemble(("PAYLOAD FILE: ", "bold"), (self.payload.name, "bold #62ddff")),
                classes="dialog-title",
            )
            with VerticalScroll(classes="dialog-scroll"):
                header = Text()
                header.append("Path     ", style="bold #8fa7c4")
                header.append(str(self.payload.path), style="#e7f4ff")
                header.append("\n")
                header.append("Size     ", style="bold #8fa7c4")
                header.append(human_size(self.payload.size_bytes))
                header.append("\n")
                header.append("Section  ", style="bold #8fa7c4")
                header.append(self.payload.section)
                yield Static(header, classes="dialog-body")
                yield Static(Text("\nPreview\n", style="bold #8fa7c4"), classes="dialog-body")
                yield Static(Text(read_preview(self.payload.path), style="dim #e7f4ff"), classes="dialog-body")
            yield Static(
                Text("Select the path above with your terminal's own mouse-select to copy it.", style="dim"),
                classes="dialog-hint",
            )
            with Horizontal(classes="dialog-buttons"):
                yield Button("BACK", id="back", variant="primary")

    def on_mount(self) -> None:
        self.call_after_refresh(self._focus_back)

    def _focus_back(self) -> None:
        try:
            self.query_one("#back", Button).focus()
        except NoMatches:
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)


class PayloadFilesScreen(ModalScreen[None]):
    """Files within one payload section. Selecting one opens its preview."""

    BINDINGS = [Binding("escape,b", "close", "Back")]

    def __init__(self, section: str, files: list[PayloadFile]) -> None:
        super().__init__()
        self.section = section
        self.files = files

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog dialog-wide"):
            yield Static(
                Text.assemble(("PAYLOADS: ", "bold"), (self.section, "bold #62ddff")),
                classes="dialog-title",
            )
            yield DataTable(id="payload-files-table", cursor_type="row", zebra_stripes=True)
            yield Static(Text("ENTER = preview   Esc = back to sections", style="dim"), classes="dialog-hint")
            with Horizontal(classes="dialog-buttons"):
                yield Button("BACK", id="back")

    def on_mount(self) -> None:
        self.call_after_refresh(self._setup)

    def _setup(self) -> None:
        try:
            table = self.query_one("#payload-files-table", DataTable)
        except NoMatches:
            return
        table.add_columns("FILE", "SIZE")
        for f in self.files:
            table.add_row(Text(f.name, style="bold"), human_size(f.size_bytes), key=f.name)
        table.focus()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        payload = next((f for f in self.files if f.name == event.row_key.value), None)
        if payload is not None:
            self.app.push_screen(PayloadPreviewScreen(payload))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)


class PayloadSectionsScreen(ModalScreen[None]):
    """Top-level payload browser: one row per section, from the community
    payload library install.sh already syncs to ``payloads/community``."""

    BINDINGS = [Binding("escape", "close", "Close")]

    def __init__(self) -> None:
        super().__init__()
        self.sections = list_sections()

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog dialog-wide"):
            yield Static(Text("PAYLOAD LIBRARY // MANUAL TESTING REFERENCE"), classes="dialog-title")
            if not self.sections:
                with VerticalScroll(classes="dialog-scroll"):
                    yield Static(
                        Text(
                            "The payload library hasn't been synced onto this machine yet.\n\n"
                            "Run  sudo ./install.sh  (it clones the library alongside the tools), "
                            "then reopen this screen.",
                            style="#ff6b6b",
                        ),
                        classes="dialog-body",
                    )
                with Horizontal(classes="dialog-buttons"):
                    yield Button("CLOSE", id="close")
            else:
                yield DataTable(id="payload-sections-table", cursor_type="row", zebra_stripes=True)
                yield Static(Text("ENTER = open section   Esc = close", style="dim"), classes="dialog-hint")
                with Horizontal(classes="dialog-buttons"):
                    yield Button("CLOSE", id="close")

    def on_mount(self) -> None:
        self.call_after_refresh(self._setup)

    def _setup(self) -> None:
        try:
            table = self.query_one("#payload-sections-table", DataTable)
        except NoMatches:
            return
        table.add_columns("SECTION", "FILES", "TOTAL SIZE")
        for name, files in self.sections.items():
            table.add_row(
                Text(name, style="bold"),
                str(len(files)),
                human_size(sum(f.size_bytes for f in files)),
                key=name,
            )
        table.focus()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        name = event.row_key.value
        files = self.sections.get(name)
        if files:
            self.app.push_screen(PayloadFilesScreen(name, files))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)
