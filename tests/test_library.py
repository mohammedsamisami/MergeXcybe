"""GRC / Resources libraries: the bundled data, the loaders and the link opener.

No Textual here - these exercise the same code the dashboard's GRC and RESOURCES buttons use.
The link-opener tests run a real (fake) ``xdg-open`` executable on a private PATH, in the same
spirit as the fake terminal in conftest.py: nothing in ``open_in_browser`` is mocked.
"""
from __future__ import annotations

import json
import stat
import textwrap
import time

import pytest

from mergexcybe.core.library import LibraryError, is_web_url, load_grc, load_resources
from mergexcybe.tui.links import open_in_browser


# ------------------------------------------------------------------ bundled data
def test_bundled_grc_catalogue_is_complete_and_honest():
    groups = load_grc()
    assert list(groups) == ["AI governance and risk", "Cybersecurity and risk management", "Privacy"]
    assert [len(v) for v in groups.values()] == [6, 8, 2]
    frameworks = [f for g in groups.values() for f in g]
    assert len({f.name for f in frameworks}) == len(frameworks) == 16
    for f in frameworks:
        assert is_web_url(f.page), f.name
        assert f.pdf is None or f.pdf.startswith("https://"), f.name
        assert f.pdf or f.pdf_note, f"{f.name}: no direct PDF and no explanation why"
        assert not (f.pdf and not f.is_free), f"{f.name}: a paid standard must not be offered as a free PDF"
    assert sum(1 for f in frameworks if f.pdf) == 10
    assert sorted(f.name for f in frameworks if not f.is_free) == [
        "ISO 31000 (risk management)",
        "ISO/IEC 27001:2022",
        "ISO/IEC 27002:2022 (controls)",
        "ISO/IEC 42001 (AI management system)",
    ]
    rmf = groups["AI governance and risk"][0]
    assert rmf.name == "NIST AI RMF 1.0" and rmf.pdf == "https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.100-1.pdf"
    assert rmf.verified is True
    # recorded-from-memory entries stay visibly unverified instead of being promoted to "checked"
    assert not next(f for f in frameworks if f.name == "EU AI Act").verified


def test_bundled_resources_catalogue_is_complete():
    groups = load_resources()
    assert list(groups) == ["Free book", "OWASP", "Knowledge repo", "Curated list"]
    assert [len(v) for v in groups.values()] == [7, 5, 5, 5]
    resources = [r for g in groups.values() for r in g]
    assert len({r.name for r in resources}) == len({r.url for r in resources}) == 22
    assert all(is_web_url(r.url) for r in resources)
    assert not any("your focus" in r.notes for r in resources)       # sheet-author aside, not app text
    assert next(r for r in resources if r.name == "HackTricks").url == "https://github.com/HackTricks-wiki/hacktricks"


# ------------------------------------------------------------------ URL validation
@pytest.mark.parametrize("url", [
    "https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.100-1.pdf",
    "http://toc.cryptobook.us",
    "https://www.cl.cam.ac.uk/~rja14/book.html",
])
def test_web_urls_are_accepted(url):
    assert is_web_url(url)


@pytest.mark.parametrize("url", [
    "", None, 123, "example.com", "//evil.example", "https://", "ftp://example.com/x",
    "file:///etc/passwd", "javascript:alert(1)", "data:text/html,<b>x</b>", " https://example.com",
    "https://example.com ", "-https://example.com",
])
def test_everything_else_is_refused(url):
    assert not is_web_url(url)


# ------------------------------------------------------------------ loaders tolerate bad data
def write(tmp_path, payload, name="data.json"):
    path = tmp_path / name
    path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
    return path


def test_missing_file_is_a_library_error(tmp_path):
    with pytest.raises(LibraryError, match="missing"):
        load_grc(tmp_path / "nope.json")


@pytest.mark.parametrize("content", ["{not json", "[]", '{"frameworks": "oops"}', '{"other": []}'])
def test_malformed_file_is_a_library_error(tmp_path, content):
    with pytest.raises(LibraryError):
        load_grc(write(tmp_path, content))


def test_unusable_entries_are_skipped_and_the_rest_keep_their_order(tmp_path):
    good = lambda name, **kw: {"name": name, "page": "https://example.com/" + name, **kw}
    path = write(tmp_path, {"frameworks": [
        good("b", category="Zed", access="Paid", verified=True),
        "not a dict",
        {"name": "", "page": "https://example.com/x"},                       # no name
        {"name": "no-link"},                                                 # no page
        {"name": "bad-scheme", "page": "javascript:alert(1)"},
        good("a", category="Alpha", pdf="Paid only", pdf_note="ignored"),     # pdf text is not a URL
        good("c", category="Zed", pdf="https://example.com/c.pdf", verified="yes"),
        good("d"),
    ]})
    groups = load_grc(path)
    assert list(groups) == ["Zed", "Alpha", "Other"]                          # first-appearance order; default category
    assert [f.name for f in groups["Zed"]] == ["b", "c"]
    b, c = groups["Zed"]
    assert (b.access, b.is_free, b.verified) == ("Paid", False, True)
    assert c.pdf == "https://example.com/c.pdf" and c.pdf_note == "" and c.verified is False   # only literal true counts
    a = groups["Alpha"][0]
    assert a.pdf is None and a.pdf_note == "ignored"
    assert groups["Other"][0].is_free                                         # access defaults to Free


def test_resources_loader_skips_entries_without_a_web_link(tmp_path):
    path = write(tmp_path, {"resources": [
        {"name": "ok", "url": "https://example.com", "category": "X", "type": "Website", "notes": " n "},
        {"name": "relative", "url": "/local/file"},
        {"url": "https://example.com/nameless"},
    ]})
    groups = load_resources(path)
    assert list(groups) == ["X"]
    only = groups["X"][0]
    assert (only.name, only.kind, only.notes) == ("ok", "Website", "n")


# ------------------------------------------------------------------ opening a link
def make_opener(tmp_path, body):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    exe = bindir / "xdg-open"
    exe.write_text("#!/bin/sh\n" + textwrap.dedent(body).lstrip())
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    # the fake comes first on PATH; /usr/bin:/bin are only there so the script can call `sleep`
    return {"PATH": f"{bindir}:/usr/bin:/bin", "DISPLAY": ":fake"}


def test_url_reaches_xdg_open_as_exactly_one_argument(tmp_path):
    record = tmp_path / "record"
    env = make_opener(tmp_path, f'echo "$#" > {record}; printf "%s" "$1" >> {record}\n')
    nasty = "https://example.com/a?b=1&c=$(touch pwned);x y"                  # shell metacharacters stay inert
    ok, detail = open_in_browser(nasty, env=env)
    assert (ok, detail) == (True, "xdg-open")
    assert record.read_text().split("\n", 1) == ["1", nasty]                  # argv, byte for byte: no shell involved


def test_failing_opener_is_reported(tmp_path):
    env = make_opener(tmp_path, "exit 3\n")
    assert open_in_browser("https://example.com", env=env) == (False, "xdg-open exited with status 3")


def test_opener_still_running_after_the_check_window_counts_as_started(tmp_path):
    env = make_opener(tmp_path, "sleep 1\n")
    started = time.monotonic()
    ok, _ = open_in_browser("https://example.com", env=env, timeout=0.2)
    assert ok and time.monotonic() - started < 0.9                            # did not wait for it to finish


def test_nothing_is_launched_without_a_display(tmp_path):
    marker = tmp_path / "ran"
    env = make_opener(tmp_path, f": > {marker}\n")                         # `:` + redirect = create the file
    assert open_in_browser("https://example.com", env=env)[0] and marker.exists()   # control: it does run
    marker.unlink()
    env.pop("DISPLAY")
    ok, detail = open_in_browser("https://example.com", env=env)
    assert not ok and "No graphical display" in detail
    assert not marker.exists()


def test_missing_xdg_open_is_reported(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    ok, detail = open_in_browser("https://example.com", env={"PATH": str(empty), "DISPLAY": ":fake"})
    assert not ok and "xdg-open is not installed" in detail


@pytest.mark.parametrize("url", ["file:///etc/passwd", "javascript:alert(1)", "ftp://example.com", ""])
def test_only_http_links_are_ever_opened(tmp_path, url):
    marker = tmp_path / "ran"
    env = make_opener(tmp_path, f": > {marker}\n")
    assert open_in_browser("https://example.com", env=env)[0] and marker.exists()   # control: it does run
    marker.unlink()
    ok, detail = open_in_browser(url, env=env)
    assert not ok and "http(s)" in detail
    assert not marker.exists()
