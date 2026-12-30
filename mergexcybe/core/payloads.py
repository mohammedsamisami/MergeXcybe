"""Payload reference library: a read-only browser for the community payload
and wordlist collection ``install.sh`` already clones into
``$MERGEXCYBE_HOME/payloads/community`` (see ``sync_payload_library``).

This module only reads files that are already on disk. It never fetches or
writes anything itself - keeping the library in sync with its upstream repo
is install.sh's job, exactly like the tool manifests. If the library hasn't
been synced yet, ``list_sections()`` just returns an empty dict and the
caller says so.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

MERGEXCYBE_HOME = Path(os.environ.get("MERGEXCYBE_HOME", "/opt/mergexcybe"))
PAYLOAD_ROOT = MERGEXCYBE_HOME / "payloads" / "community"

MISC_SECTION = "Misc / Other"

# Display order for known sections. A file the upstream repo adds later that
# isn't in SECTION_MAP below still shows up - under MISC_SECTION, at the end -
# rather than being silently dropped.
SECTION_ORDER = [
    "XSS",
    "SQL Injection",
    "SSRF",
    "LFI / RFI / Path Traversal",
    "SSTI",
    "WAF Bypass",
    "Admin Panel Discovery",
    "Secrets & Sensitive Data",
    "API & Routes",
    "Fuzzing & Discovery",
    "Platform / Tech-Specific",
    MISC_SECTION,
]

# Filename (as it actually sits in mohammedsamisami/Payloads - a flat
# directory, no subfolders) -> section. Grouped along the lines of that
# repo's own README category table, with a few extra sections (API & Routes,
# Platform / Tech-Specific, Misc / Other) for files the README's table
# doesn't name a category for.
SECTION_MAP = {
    "403_header_payloads.txt": "WAF Bypass",
    "403_url_payloads.txt": "WAF Bypass",
    "SQL.txt": "SQL Injection",
    "Sqlmap Tamper Scripts cheatSheet.ods": "SQL Injection",
    "admin.txt": "Admin Panel Discovery",
    "adminer.txt": "Admin Panel Discovery",
    "all-files-leaked.txt": "Secrets & Sensitive Data",
    "all_attacks.txt": "Fuzzing & Discovery",
    "all_fuzz.txt": "Fuzzing & Discovery",
    "allsqli.txt": "SQL Injection",
    "android_all_permissions.txt": "Platform / Tech-Specific",
    "apac.txt": "API & Routes",
    "api.txt": "API & Routes",
    "aspx.txt": "Platform / Tech-Specific",
    "backup_files_only.txt": "Fuzzing & Discovery",
    "bambda.txt": MISC_SECTION,
    "blindsqli.txt": "SQL Injection",
    "cgi-bin.txt": "Fuzzing & Discovery",
    "cgi-files.txt": "Fuzzing & Discovery",
    "config.txt": "Secrets & Sensitive Data",
    "crlf.txt": MISC_SECTION,
    "directory_traversal_unix.txt": "LFI / RFI / Path Traversal",
    "directory_traversal_win.txt": "LFI / RFI / Path Traversal",
    "env.txt": "Secrets & Sensitive Data",
    "everything.txt": "Fuzzing & Discovery",
    "extensions.txt": "Fuzzing & Discovery",
    "fuzz.txt": "Fuzzing & Discovery",
    "fuzz_php_special.txt": "Fuzzing & Discovery",
    "git_config.txt": "Secrets & Sensitive Data",
    "github-dork.txt": "Secrets & Sensitive Data",
    "htaccess": "Secrets & Sensitive Data",
    "httparchive_apiroutes_2022_08_28.txt": "API & Routes",
    "iis.txt": "Platform / Tech-Specific",
    "jsf.txt": "Platform / Tech-Specific",
    "jsp.txt": "Platform / Tech-Specific",
    "juicy-paths.txt": "Fuzzing & Discovery",
    "juicy_files.txt": "Fuzzing & Discovery",
    "jwt-secrets.txt": "Secrets & Sensitive Data",
    "kibana.txt": "Admin Panel Discovery",
    "lfi.txt": "LFI / RFI / Path Traversal",
    "mafia-wp-fuzz.txt": "Fuzzing & Discovery",
    "onelistforallmicro.txt": "Fuzzing & Discovery",
    "onelistforallshort.txt": "Fuzzing & Discovery",
    "param.txt": "API & Routes",
    "params.txt": "API & Routes",
    "phpmyadmin.txt": "Admin Panel Discovery",
    "pl.txt": "Platform / Tech-Specific",
    "robots.txt": MISC_SECTION,
    "spring-boot.txt": "Platform / Tech-Specific",
    "sqldb.txt": "SQL Injection",
    "sqli2.txt": "SQL Injection",
    "ssrf.txt": "SSRF",
    "ssti.txt": "SSTI",
    "vhosts.txt": MISC_SECTION,
    "vulJs.txt": MISC_SECTION,
    "wordpress-random.txt": "Admin Panel Discovery",
    "wp-content.txt": "Admin Panel Discovery",
    "xml.txt": MISC_SECTION,
    "xor.txt": MISC_SECTION,
    "xss.txt": "XSS",
    "xsspollygots.txt": "XSS",
    "xsswafbypss.txt": "WAF Bypass",
    "zip.txt": MISC_SECTION,
}

SKIP_NAMES = {"README.md", "LICENSE", ".gitignore", ".gitattributes"}


@dataclass(frozen=True)
class PayloadFile:
    name: str
    path: Path
    size_bytes: int
    section: str


def is_synced() -> bool:
    """Whether the payload library has been cloned onto this machine yet."""
    return PAYLOAD_ROOT.is_dir() and any(PAYLOAD_ROOT.iterdir())


def list_sections() -> dict[str, list[PayloadFile]]:
    """Scan PAYLOAD_ROOT and group its files by section.

    Returns an empty dict if the library hasn't been synced - callers should
    treat that the same way the rest of the app treats a missing tool: tell
    the operator how to get it (``sudo ./install.sh``), not raise.
    """
    sections: dict[str, list[PayloadFile]] = {}
    if not PAYLOAD_ROOT.is_dir():
        return sections
    for entry in sorted(PAYLOAD_ROOT.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file() or entry.name in SKIP_NAMES or entry.name.startswith("."):
            continue
        section = SECTION_MAP.get(entry.name, MISC_SECTION)
        try:
            size = entry.stat().st_size
        except OSError:
            size = 0
        sections.setdefault(section, []).append(PayloadFile(entry.name, entry, size, section))
    ordered = {name: sections[name] for name in SECTION_ORDER if name in sections}
    for name in sorted(sections):  # anything SECTION_MAP didn't anticipate, alphabetically, last
        ordered.setdefault(name, sections[name])
    return ordered


def human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{int(size)}{unit}" if unit == "B" else f"{size:.1f}{unit}"
        size /= 1024
    return f"{size:.1f}GB"


MAX_PREVIEW_BYTES = 200_000
MAX_PREVIEW_LINES = 300


def read_preview(path: Path) -> str:
    """A bounded, safe preview of one payload file's content.

    Never loads a whole file into memory for display - several of these are
    10+ MB wordlists - and never raises on binary content (e.g. the .ods
    spreadsheet in this collection); it says so instead of erroring.
    """
    try:
        size = path.stat().st_size
    except OSError as exc:
        return f"(could not read this file: {exc})"
    try:
        with open(path, "rb") as fh:
            chunk = fh.read(MAX_PREVIEW_BYTES)
    except OSError as exc:
        return f"(could not read this file: {exc})"
    try:
        text = chunk.decode("utf-8")
    except UnicodeDecodeError:
        return (
            f"(binary file, {human_size(size)} - no text preview. Open it directly, e.g. "
            f"a spreadsheet app for .ods, or your own editor for anything else.)"
        )
    lines = text.splitlines()
    shown_count = min(len(lines), MAX_PREVIEW_LINES)
    shown = "\n".join(lines[:MAX_PREVIEW_LINES])
    if len(lines) > MAX_PREVIEW_LINES or size > MAX_PREVIEW_BYTES:
        shown += (
            f"\n\n... preview truncated (showing the first {shown_count} lines of "
            f"{human_size(size)} total) - open the full file at the path above for everything."
        )
    return shown
