from __future__ import annotations
from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich import box

console = Console()

def panel(title: str, body: str, style: str='bright_cyan') -> None:
    console.print(Panel(body, title=f'[bold {style}]{title}[/bold {style}]', border_style=style, box=box.ROUNDED, padding=(1,2)))

def ok(msg): console.print(f'  [bold green]✔[/bold green]  {msg}')
def skip(msg): console.print(f'  [bold yellow]◌[/bold yellow]  {msg}')
def fail(msg): console.print(f'  [bold red]✖[/bold red]  {msg}')
def note(msg): console.print(f'  [dim cyan]◆[/dim cyan]  {msg}')
def info(msg): console.print(f'[bold cyan]◈ MERGEXCYBE[/bold cyan] [dim]│[/dim] {msg}')
