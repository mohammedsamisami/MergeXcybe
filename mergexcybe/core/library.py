"""Reference library: GRC frameworks and study resources.

Two read-only catalogues, shipped inside the package as JSON (like the tool manifests in
``mergexcybe/domains``) and browsed from the dashboard's GRC and RESOURCES buttons:

* ``mergexcybe/library/grc.json``       - governance / risk / compliance frameworks, with the
  official page and, where one exists, a direct link to the free PDF.
* ``mergexcybe/library/resources.json`` - free books, guides, knowledge repos and curated lists.

This module only *reads* those files and never touches the network. Opening a link is the
TUI's job (``tui/links.py``). Adding an entry is a JSON edit - no code change needed.

An entry that is unusable (no name, or no http/https link) is skipped rather than shown as a
dead row. A file that is missing or is not valid JSON raises ``LibraryError`` so the screen can
say so, instead of silently showing an empty list.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

LIBRARY_DIR = Path(__file__).resolve().parent.parent / "library"
GRC_FILE = LIBRARY_DIR / "grc.json"
RESOURCES_FILE = LIBRARY_DIR / "resources.json"


class LibraryError(Exception):
    """A library data file is missing, unreadable or malformed."""


@dataclass(frozen=True)
class GrcFramework:
    name: str
    category: str
    page: str                 # official page (always present)
    pdf: str | None           # direct link to a free PDF, if one exists
    pdf_note: str             # why there is no direct PDF ("Paid only", ...); "" when pdf is set
    access: str               # "Free" / "Paid"
    verified: bool            # the link was checked (False = recorded from memory, unchecked)
    notes: str

    @property
    def is_free(self) -> bool:
        return self.access.strip().lower() == "free"


@dataclass(frozen=True)
class Resource:
    name: str
    category: str
    url: str
    kind: str                 # "1 book", "Website", "List", ...
    notes: str


def is_web_url(url: object) -> bool:
    """True only for an absolute http(s) URL. Everything the TUI opens goes through this."""
    if not isinstance(url, str) or not url or url != url.strip():
        return False
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _read_entries(path: Path, key: str) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError as exc:
        raise LibraryError(f"{path.name} is missing from the install ({path})") from exc
    except (OSError, ValueError) as exc:  # ValueError covers json.JSONDecodeError
        raise LibraryError(f"{path.name} could not be read: {exc}") from exc
    entries = data.get(key) if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise LibraryError(f'{path.name} has no "{key}" list')
    return [e for e in entries if isinstance(e, dict)]


def _text(entry: dict, field: str) -> str:
    value = entry.get(field)
    return value.strip() if isinstance(value, str) else ""


def load_grc(path: Path | None = None) -> dict[str, list[GrcFramework]]:
    """GRC frameworks grouped by category, in the order the file lists them."""
    groups: dict[str, list[GrcFramework]] = {}
    for entry in _read_entries(path or GRC_FILE, "frameworks"):
        name, page = _text(entry, "name"), _text(entry, "page")
        if not name or not is_web_url(page):
            continue
        pdf = _text(entry, "pdf")
        pdf = pdf if is_web_url(pdf) else None
        category = _text(entry, "category") or "Other"
        groups.setdefault(category, []).append(
            GrcFramework(
                name=name,
                category=category,
                page=page,
                pdf=pdf,
                pdf_note="" if pdf else _text(entry, "pdf_note"),
                access=_text(entry, "access") or "Free",
                verified=entry.get("verified") is True,
                notes=_text(entry, "notes"),
            )
        )
    return groups


def load_resources(path: Path | None = None) -> dict[str, list[Resource]]:
    """Resources grouped by category, in the order the file lists them."""
    groups: dict[str, list[Resource]] = {}
    for entry in _read_entries(path or RESOURCES_FILE, "resources"):
        name, url = _text(entry, "name"), _text(entry, "url")
        if not name or not is_web_url(url):
            continue
        category = _text(entry, "category") or "Other"
        groups.setdefault(category, []).append(
            Resource(
                name=name,
                category=category,
                url=url,
                kind=_text(entry, "type"),
                notes=_text(entry, "notes"),
            )
        )
    return groups
