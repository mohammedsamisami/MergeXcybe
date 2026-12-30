"""MergeXcybe CLI entry point (Click-based)."""
from __future__ import annotations

import shutil
import sys

import click
from rich.console import Console
from rich.table import Table
from rich import box

from .core.distro import detect_distro
from .core.installer import STATE_CLONED, STATE_INSTALLED, install_state, install_tool, installed_tools
from .core.manifest import find_tool, load_manifest
from .core.runner import DEFAULT_CPU_SECONDS, DEFAULT_MEMORY_MB, DEFAULT_WALLCLOCK_SECONDS, run_tool
from .ui.banner import AVAILABLE_THEMES, show_startup_banner

console = Console()


@click.group(invoke_without_command=True)
@click.option("--no-banner", is_flag=True, help="Skip the startup banner")
@click.option(
    "--theme",
    default=None,
    type=click.Choice(AVAILABLE_THEMES),
    help="Startup banner theme (default: matrix)",
)
@click.version_option(version="0.1.0", prog_name="mergexcybe")
def main(no_banner: bool, theme: str | None) -> None:
    """MergeXcybe Toolkit - a single-command security lab orchestrator."""
    if not no_banner:
        # Always show on normal command execution; help/version are handled by Click before callback.
        show_startup_banner(theme=theme, force=True)
    if click.get_current_context().invoked_subcommand is None:
        # Imported lazily: Textual is only needed for the dashboard, so the plain CLI
        # commands (list / run / install / update / banner) start without loading it.
        from .tui.app import MergeXcybeApp

        MergeXcybeApp().run()


@main.command("banner")
@click.option(
    "--theme", default=None, type=click.Choice(AVAILABLE_THEMES), help="Theme to preview"
)
@click.option("--effect", "effect_name", default=None, help="Specific hakcer effect name")
def banner(theme: str | None, effect_name: str | None) -> None:
    """Preview the startup banner - handy for demos."""
    show_startup_banner(theme=theme, effect_name=effect_name, force=True)


@main.command("list")
@click.option(
    "--domain",
    type=click.Choice(["pentest", "forensics", "reversing"]),
    default=None,
    help="Filter by domain",
)
def list_tools(domain: str | None) -> None:
    """List available tools and their installation status."""
    tools = load_manifest(domain_filter=domain)
    table = Table(title="[bold cyan]MERGEXCYBE // TOOL REGISTRY[/bold cyan]", header_style="bold black on cyan", border_style="bright_cyan", box=box.ROUNDED, show_lines=True, title_justify="left")
    table.add_column("Domain", style="magenta")
    table.add_column("Tool", style="bold white")
    table.add_column("Category", style="dim")
    table.add_column("Status", justify="center")
    for t in tools:
        state = install_state(t)
        status = (
            "[bold green]installed[/bold green]" if state == STATE_INSTALLED
            else "[bold yellow]cloned[/bold yellow]" if state == STATE_CLONED
            else "[bold red]missing[/bold red]"
        )
        table.add_row(t.domain, t.name, t.category, status)
    console.print(table)


@main.command("install")
@click.argument("tool_name")
@click.option("--force", is_flag=True, help="Reinstall even if already present")
def install(tool_name: str, force: bool) -> None:
    """Install a single tool by name."""
    tool = find_tool(tool_name)
    if tool is None:
        console.print(f"[bold red]Unknown tool:[/bold red] {tool_name}. Run 'mergexcybe list' to see options.")
        sys.exit(1)
    distro = detect_distro()
    ok = install_tool(tool, distro.package_manager, force=force)
    sys.exit(0 if ok else 1)


@main.command("run", context_settings={"ignore_unknown_options": True})
@click.argument("tool_name")
@click.argument("tool_args", nargs=-1, type=click.UNPROCESSED)
@click.option("--cpu-seconds", default=DEFAULT_CPU_SECONDS, show_default=True)
@click.option("--memory-mb", default=DEFAULT_MEMORY_MB, show_default=True)
@click.option("--timeout", "wallclock_seconds", default=DEFAULT_WALLCLOCK_SECONDS, show_default=True)
def run(
    tool_name: str,
    tool_args: tuple[str, ...],
    cpu_seconds: int,
    memory_mb: int,
    wallclock_seconds: int,
) -> None:
    """Run a tool inside the resource-limited wrapper (prevents freeze/crash)."""
    tool = find_tool(tool_name)
    binary = tool.check_cmd if tool else tool_name
    if shutil.which(binary) is None:
        console.print(f"[bold red]{binary} is not installed.[/bold red] Run: mergexcybe install {tool_name}")
        sys.exit(1)
    exit_code = run_tool(
        binary,
        list(tool_args),
        cpu_seconds=cpu_seconds,
        memory_bytes=memory_mb * 1024 * 1024,
        wallclock_seconds=wallclock_seconds,
    )
    sys.exit(exit_code)


@main.command("update")
def update() -> None:
    """Update every tool that is already installed."""
    distro = detect_distro()
    for tool in installed_tools():  # same selection the TUI's "UPDATE INSTALLED TOOLS" uses
        console.print(f"[bold cyan]Updating[/bold cyan] {tool.name}...")
        install_tool(tool, distro.package_manager, force=True)


if __name__ == "__main__":
    main()
