from __future__ import annotations
import os, sys, time
from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.progress import Progress, BarColumn, TextColumn
from rich.text import Text
from rich import box

console = Console()
TAGLINE='PENETRATION TESTING  •  DIGITAL FORENSICS  •  REVERSE ENGINEERING'
DEFAULT_THEME='matrix'
AVAILABLE_THEMES=('matrix','cyberpunk','synthwave','neon','tokyo_night','tokyo_storm','dracula','nord','gruvbox')

def _should_show_banner(force=False):
    if force: return True
    if os.environ.get('MERGEXCYBE_NO_BANNER','').lower() in ('1','true','yes'): return False
    # Allow banner in redirected/IDE terminals too.
    return not any(os.environ.get(v) for v in ('CI','CONTINUOUS_INTEGRATION','GITHUB_ACTIONS','GITLAB_CI'))

def show_startup_banner(theme=None,effect_name=None,force=False):
    if not _should_show_banner(force): return
    style={'matrix':'green','cyberpunk':'bright_magenta','synthwave':'magenta','neon':'bright_cyan','tokyo_night':'blue','tokyo_storm':'cyan','dracula':'bright_magenta','nord':'cyan','gruvbox':'yellow'}.get(theme or os.getenv('MERGEXCYBE_THEME',DEFAULT_THEME),'green')
    title=Text('MERGE X CYBE',style=f'bold {style}',justify='center')
    subtitle=Text('SECURITY OPERATIONS TERMINAL',style='bold white',justify='center')
    body=Group(Align.center(title),Align.center(subtitle),Text(''),Align.center(Text(TAGLINE,style='dim',justify='center')),Text(''),Align.center(Text('◉  SYSTEM STATUS: ONLINE  ◉',style=f'bold {style}')))
    console.print()
    console.print(Panel(body,border_style=style,box=box.DOUBLE,padding=(1,4),title='[bold white] MERGEXCYBE // v0.1.0 [/bold white]',subtitle='[dim]AUTHORIZED SECURITY LAB[/dim]'))
    console.print()
    with Progress(TextColumn('[bold cyan]INITIALIZING[/bold cyan] {task.description}'),BarColumn(bar_width=32),TextColumn('[bold green]{task.percentage:>3.0f}%'),console=console,transient=True) as p:
        t=p.add_task('CORE MODULES',total=100)
        for i in range(0,101,20): p.update(t,completed=i); time.sleep(.06)
    for msg in ('UI ENGINE ONLINE','TOOL MANIFEST LOADED','RESOURCE GUARD ENABLED','COMMAND CHANNEL READY'):
        console.print(f' [bold {style}]✔[/bold {style}] [white]{msg}[/white]')
        time.sleep(.035)
    console.print(Align.center(Text('ACCESS GRANTED  //  READY FOR OPERATOR INPUT',style=f'bold black on {style}')))
    console.print()
