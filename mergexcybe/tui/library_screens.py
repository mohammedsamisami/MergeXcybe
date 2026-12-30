"""Browsers for the GRC and RESOURCES dashboard buttons.

Same shape as the payload browser (``screens.py``): categories -> entries -> details, all
read-only modal dialogs. Three generic screens do the work; ``grc_screen()`` and
``resources_screen()`` plug the two catalogues into them.

    LibraryCategoriesScreen   one row per category          (ENTER opens it)
    LibraryListScreen         the entries in one category   (ENTER opens one)
    LibraryDetailScreen       fields + OPEN buttons for the entry's links

Nothing here fetches or writes anything. OPEN hands a validated http(s) URL to
``links.open_in_browser`` off the UI thread; the URL is also printed in the dialog so it can be
copied by hand when no browser can be started (SSH, root without a display, ...).
"""
from __future__ import annotations

import asyncio
from typing import Callable, Sequence

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Static

from ..core.library import GrcFramework, LibraryError, Resource, load_grc, load_resources
from .links import open_in_browser

LABEL_STYLE = "bold #8fa7c4"
FREE_STYLE = "bold #73f5bd"
PAID_STYLE = "bold #f5d76e"


async def open_link(app, url: str) -> None:
    """Open ``url`` in the desktop browser without blocking the UI, and report what happened."""
    ok, detail = await asyncio.to_thread(open_in_browser, url)
    if ok:
        app.notify("Link opened in your browser.", title="Opened", timeout=3)
    else:
        app.notify(
            f"{detail}. The link is shown in the dialog - copy it from there.",
            title="Could not open link",
            severity="warning",
            timeout=8,
        )


# ---------------------------------------------------------------------------
# Generic screens
# ---------------------------------------------------------------------------

class LibraryDetailScreen(ModalScreen[None]):
    """One entry: labelled fields, its link(s) in full, and an OPEN button per link."""

    BINDINGS = [Binding("escape,b", "close", "Back")]

    def __init__(
        self,
        kind: str,
        title: str,
        fields: Sequence[tuple[str, str]],
        links: Sequence[tuple[str, str]],
    ) -> None:
        super().__init__()
        self.kind = kind
        self.title_text = title
        self.fields = list(fields)
        self.links = list(links)  # (label, url); the label becomes "OPEN <label>"

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog dialog-wide"):
            yield Static(
                Text.assemble((f"{self.kind}: ", "bold"), (self.title_text, "bold #62ddff")),
                classes="dialog-title",
            )
            with VerticalScroll(classes="dialog-scroll"):
                info = Text()
                for label, value in self.fields:
                    if value:
                        if info.plain:
                            info.append("\n")
                        info.append(f"{label:<12}", style=LABEL_STYLE)
                        info.append(value, style="#e7f4ff")
                yield Static(info, classes="dialog-body")
                if self.links:
                    urls = Text()
                    urls.append("\nLinks\n", style=LABEL_STYLE)
                    for label, url in self.links:
                        urls.append(f"  {label}\n", style=LABEL_STYLE)
                        urls.append(f"  {url}\n", style="#e7f4ff")
                    yield Static(urls, classes="dialog-body")
            yield Static(
                Text("Select a link with your terminal's own mouse-select to copy it.   Esc = back", style="dim"),
                classes="dialog-hint",
            )
            with Horizontal(classes="dialog-buttons"):
                for index, (label, _url) in enumerate(self.links):
                    yield Button(f"OPEN {label}", id=f"open-{index}", variant="success" if index == 0 else "default")
                yield Button("BACK", id="back", variant="primary")

    def on_mount(self) -> None:
        self.call_after_refresh(self._focus_first)

    def _focus_first(self) -> None:
        for selector in ("#open-0", "#back"):
            try:
                self.query_one(selector, Button).focus()
                return
            except NoMatches:
                continue

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        button_id = event.button.id or ""
        if button_id.startswith("open-"):
            try:
                _label, url = self.links[int(button_id[len("open-"):])]
            except (ValueError, IndexError):
                return
            # Run on the app, not this screen: the worker must survive the dialog being closed.
            self.app.run_worker(open_link(self.app, url), name="open-link", group="open-link",
                                exclusive=True, exit_on_error=False)
            return
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)


class LibraryListScreen(ModalScreen[None]):
    """The entries of one category. ENTER opens an entry's details."""

    BINDINGS = [Binding("escape,b", "close", "Back")]

    def __init__(
        self,
        title: str,
        columns: Sequence[str],
        entries: Sequence,
        row: Callable[[object], Sequence[Text]],
        make_detail: Callable[[object], ModalScreen],
    ) -> None:
        super().__init__()
        self.title_text = title
        self.columns = list(columns)
        self.entries = list(entries)
        self.row = row
        self.make_detail = make_detail

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog dialog-wide"):
            yield Static(Text(self.title_text, style="bold #62ddff"), classes="dialog-title")
            yield DataTable(id="library-list-table", classes="library-table", cursor_type="row", zebra_stripes=True)
            yield Static(Text("ENTER = details   Esc = back", style="dim"), classes="dialog-hint")
            with Horizontal(classes="dialog-buttons"):
                yield Button("BACK", id="back")

    def on_mount(self) -> None:
        self.call_after_refresh(self._setup)

    def _setup(self) -> None:
        try:
            table = self.query_one("#library-list-table", DataTable)
        except NoMatches:
            return
        table.add_columns(*self.columns)
        for index, entry in enumerate(self.entries):
            table.add_row(*self.row(entry), key=str(index))
        table.focus()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        try:
            entry = self.entries[int(event.row_key.value)]
        except (TypeError, ValueError, IndexError):
            return
        self.app.push_screen(self.make_detail(entry))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)


class LibraryCategoriesScreen(ModalScreen[None]):
    """Top level of a library: one row per category. ``error`` replaces the table with a message."""

    BINDINGS = [Binding("escape", "close", "Close")]

    def __init__(
        self,
        title: str,
        groups: dict[str, list],
        make_list: Callable[[str, list], ModalScreen],
        error: str | None = None,
    ) -> None:
        super().__init__()
        self.title_text = title
        self.groups = groups
        self.make_list = make_list
        self.error = error

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog dialog-wide"):
            yield Static(Text(self.title_text), classes="dialog-title")
            if self.error or not self.groups:
                with VerticalScroll(classes="dialog-scroll"):
                    message = self.error or "There are no entries in this library yet."
                    yield Static(Text(message, style="#ff6b6b"), classes="dialog-body")
            else:
                yield DataTable(id="library-categories-table", classes="library-table",
                                cursor_type="row", zebra_stripes=True)
                yield Static(Text("ENTER = open category   Esc = close", style="dim"), classes="dialog-hint")
            with Horizontal(classes="dialog-buttons"):
                yield Button("CLOSE", id="close")

    def on_mount(self) -> None:
        self.call_after_refresh(self._setup)

    def _setup(self) -> None:
        try:
            table = self.query_one("#library-categories-table", DataTable)
        except NoMatches:
            return
        table.add_columns("CATEGORY", "ENTRIES")
        for name, entries in self.groups.items():
            table.add_row(Text(name, style="bold"), Text(str(len(entries))), key=name)
        table.focus()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        name = event.row_key.value
        entries = self.groups.get(name)
        if entries:
            self.app.push_screen(self.make_list(name, entries))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)


# ---------------------------------------------------------------------------
# GRC frameworks
# ---------------------------------------------------------------------------

def _grc_row(f: GrcFramework) -> list[Text]:
    return [
        Text(f.name, style="bold"),
        Text(f.access, style=FREE_STYLE if f.is_free else PAID_STYLE),
        Text("yes" if f.pdf else "-"),
        Text("checked" if f.verified else "unchecked", style="" if f.verified else "dim"),
    ]


def _grc_detail(f: GrcFramework) -> LibraryDetailScreen:
    fields = [
        ("Category", f.category),
        ("Access", f.access),
        ("PDF", "Direct link below" if f.pdf else (f.pdf_note or "No direct PDF link")),
        ("Link check", "Checked" if f.verified else "Not re-checked (recorded from memory)"),
        ("Notes", f.notes),
    ]
    links = ([("PDF", f.pdf)] if f.pdf else []) + [("OFFICIAL PAGE", f.page)]
    return LibraryDetailScreen("FRAMEWORK", f.name, fields, links)


def _grc_list(category: str, frameworks: list[GrcFramework]) -> LibraryListScreen:
    return LibraryListScreen(
        f"GRC: {category}", ("FRAMEWORK", "ACCESS", "PDF", "LINK CHECK"), frameworks, _grc_row, _grc_detail
    )


def grc_screen() -> LibraryCategoriesScreen:
    """GRC frameworks and standards (NIST, ISO, CIS, privacy law, ...), grouped by category."""
    try:
        groups, error = load_grc(), None
    except LibraryError as exc:
        groups, error = {}, f"Could not load the GRC library: {exc}"
    return LibraryCategoriesScreen("GRC // FRAMEWORKS & STANDARDS", groups, _grc_list, error)


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------

def _resource_row(r: Resource) -> list[Text]:
    return [Text(r.name, style="bold"), Text(r.kind)]


def _resource_detail(r: Resource) -> LibraryDetailScreen:
    fields = [("Category", r.category), ("Type", r.kind), ("Notes", r.notes)]
    return LibraryDetailScreen("RESOURCE", r.name, fields, [("LINK", r.url)])


def _resource_list(category: str, resources: list[Resource]) -> LibraryListScreen:
    return LibraryListScreen(f"RESOURCES: {category}", ("NAME", "TYPE"), resources, _resource_row, _resource_detail)


def resources_screen() -> LibraryCategoriesScreen:
    """Free books, guides, knowledge repos and curated lists, grouped by category."""
    try:
        groups, error = load_resources(), None
    except LibraryError as exc:
        groups, error = {}, f"Could not load the resources library: {exc}"
    return LibraryCategoriesScreen("RESOURCES // STUDY MATERIAL & REPOS", groups, _resource_list, error)
