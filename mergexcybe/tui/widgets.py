"""Small reusable widgets for the MergeXcybe TUI."""
from __future__ import annotations

from rich.text import Text
from textual import events
from textual.coordinate import Coordinate
from textual.message import Message
from textual.widgets import DataTable, Static


class StatCard(Static):
    """A bordered dashboard tile: a label over a value (e.g. ``INSTALLED`` / ``17``)."""

    def __init__(self, label: str, value: str = "0", *, tone: str = "neutral", id: str | None = None) -> None:
        self._label = label
        self._value = value
        super().__init__(self._build(), id=id, classes=f"stat-card tone-{tone}")

    def _build(self) -> Text:
        # Text objects, not markup strings: nothing here is ever parsed as markup.
        return Text.assemble((f"{self._label}\n", "bold #8fa7c4"), (self._value, "bold"))

    @property
    def value(self) -> str:
        return self._value

    def set_value(self, value: str) -> None:
        if value != self._value:
            self._value = value
            self.update(self._build())


class ToolTable(DataTable):
    """The tool registry table.

    A plain DataTable only *highlights* a row on the first mouse click and needs a second
    click to "select" it. Here one click on a row means "open this tool", so it posts
    ``RowClicked`` straight away. Keyboard navigation is untouched: the arrow keys only
    move the highlight, and Enter selects (``DataTable.RowSelected``).
    """

    class RowClicked(Message):
        def __init__(self, table: "ToolTable", row_key) -> None:
            super().__init__()
            self.table = table
            self.row_key = row_key

    def on_click(self, event: events.Click) -> None:
        meta = event.style.meta
        row = meta.get("row", -1) if meta else -1
        if row is None or row < 0:  # header or empty area
            return
        try:
            row_key = self.coordinate_to_cell_key(Coordinate(row, 0)).row_key
        except Exception:
            return
        self.post_message(self.RowClicked(self, row_key))
