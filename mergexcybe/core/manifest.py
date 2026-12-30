"""Loads and validates MergeXcybe tool manifests (mergexcybe/domains/*.json)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from .helpers import mx_home

DEFAULT_HOME = "/opt/mergexcybe"


def _localize(value):
    """Point the manifest's `/opt/mergexcybe` paths at $MERGEXCYBE_HOME when that is set elsewhere.

    The toolkit is relocatable (e.g. onto a bigger disk), but a few install commands and notes
    hard-coded the default location, so they would have written to /opt and described the wrong
    path. A no-op with the default location.
    """
    home = str(mx_home())
    if home == DEFAULT_HOME:
        return value
    if isinstance(value, str):
        return value.replace(DEFAULT_HOME, home)
    if isinstance(value, dict):
        return {k: _localize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_localize(v) for v in value]
    return value


@dataclass
class ToolEntry:
    name: str
    category: str
    domain: str
    description: str
    check_cmd: str
    install: dict
    run_template: str = ""
    safety_notes: str = ""
    # Arguments that print the tool's help text (used by the TUI's "VIEW HELP").
    # Default is ["--help"]; `"help_args": null` in the manifest means the tool has no
    # safe non-interactive help (GUI / server / interactive tools).
    help_args: list[str] | None = field(default_factory=lambda: ["--help"])

    @staticmethod
    def from_dict(domain: str, data: dict) -> "ToolEntry":
        return ToolEntry(
            name=data["name"],
            category=data.get("category", "general"),
            domain=domain,
            description=data.get("description", ""),
            check_cmd=data.get("check_cmd", data["name"]),
            install=_localize(data.get("install", {})),
            run_template=_localize(data.get("run_template", "")),
            safety_notes=_localize(data.get("safety_notes", "")),
            help_args=data.get("help_args", ["--help"]),
        )


def _domain_files() -> list[Path]:
    domains_dir = resources.files("mergexcybe.domains")
    return sorted(Path(p) for p in domains_dir.iterdir() if str(p).endswith(".json"))


def load_manifest(domain_filter: str | None = None) -> list[ToolEntry]:
    """Load all tool entries, optionally filtered to a single domain."""
    tools: list[ToolEntry] = []
    for path in _domain_files():
        domain = path.stem
        if domain_filter and domain != domain_filter:
            continue
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        for entry in data.get("tools", []):
            tools.append(ToolEntry.from_dict(domain, entry))
    return tools


def find_tool(name: str) -> ToolEntry | None:
    for tool in load_manifest():
        if tool.name == name:
            return tool
    return None
