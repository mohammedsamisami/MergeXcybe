"""The dashboard banner (tui/banner.py), generated from assets/mergexcybe-banner.jpg.

Core-only: needs `rich` for Text, not Textual. The regeneration test needs Pillow and is skipped
without it (Pillow is a development tool, not a MergeXcybe dependency).
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from mergexcybe.tui import banner

REPO = Path(__file__).resolve().parent.parent
QUADRANTS = set(" \u2598\u259d\u2580\u2596\u258c\u259e\u259b\u2597\u259a\u2590\u259c\u2584\u2599\u259f")
HEX = re.compile(r"^#[0-9a-f]{6}$")


def sidebar_inner_width() -> int:
    """Columns available inside the sidebar, read from the stylesheet (width - padding both sides - border)."""
    css = (REPO / "mergexcybe" / "tui" / "theme.tcss").read_text()
    rule = re.search(r"#sidebar\s*\{([^}]*)\}", css).group(1)
    width = int(re.search(r"width:\s*(\d+)", rule).group(1))
    pad = int(re.search(r"padding:\s*\d+\s+(\d+)", rule).group(1))
    border = 1 if "border-right" in rule else 0
    return width - 2 * pad - border


def test_banner_is_exactly_as_wide_as_the_sidebar_and_five_rows_tall():
    assert banner.COLUMNS == sidebar_inner_width() == 27     # a wider sidebar means regenerating the banner
    assert banner.ROWS == 5                                   # the height of the box that was circled
    assert len(banner.BANNER) == banner.ROWS
    assert all(len(row) == banner.COLUMNS for row in banner.BANNER)


def test_every_cell_is_a_block_glyph_or_lettering_with_valid_colours():
    for row in banner.BANNER:
        for glyph, fg, bg in row:
            assert len(glyph) == 1
            assert glyph in QUADRANTS or glyph.isalpha() or glyph == "\u00b7", repr(glyph)
            assert HEX.match(fg) and HEX.match(bg)


def test_the_name_and_tagline_are_real_readable_text():
    lines = banner.banner_text().plain.split("\n")
    assert len(lines) == banner.ROWS
    assert "MERGEXCYBE" in lines[2]
    assert "HACK\u00b7EXPLOIT\u00b7SECURE" in lines[3]
    assert all(len(line) == banner.COLUMNS for line in lines)  # one character per cell: nothing wraps


def test_the_dashboard_uses_the_banner_and_the_stylesheet_gives_it_room():
    app = (REPO / "mergexcybe" / "tui" / "app.py").read_text()
    assert "Static(banner_text(), id='logo')" in app
    css = (REPO / "mergexcybe" / "tui" / "theme.tcss").read_text()
    logo = re.search(r"#logo\s*\{([^}]*)\}", css).group(1)
    assert "border: none" in logo and "padding: 0" in logo       # a border or padding would steal columns


def test_the_committed_banner_is_what_the_generator_produces(tmp_path):
    pytest.importorskip("PIL")
    before = (REPO / "mergexcybe" / "tui" / "banner.py").read_text()
    try:
        done = subprocess.run([sys.executable, str(REPO / "scripts" / "render_banner.py")],
                              capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        assert (REPO / "mergexcybe" / "tui" / "banner.py").read_text() == before
    finally:
        (REPO / "mergexcybe" / "tui" / "banner.py").write_text(before)
