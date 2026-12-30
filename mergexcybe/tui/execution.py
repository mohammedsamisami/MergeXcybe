"""Glue between the Textual UI and the MergeXcybe backend.

Nothing in here talks to a terminal. It turns UI requests into backend calls and
turns backend output into plain, bounded data the screens can display:

    screens / app  ->  JobManager  ->  core.runner.ManagedProcess   (run a tool)
                                   ->  core.installer.install_tool_async (install/update)

Security notes
--------------
* Only tools registered in the manifest are ever executed: callers pass a
  ``ToolEntry`` and the binary is always ``tool.check_cmd`` - never user text.
* User-supplied arguments are split with ``shlex`` into an argv list and exec'd
  directly. There is no shell, so ``; | & $() >`` are just literal characters.
* Resource limits are the very same RLIMIT_CPU / RLIMIT_AS caps the CLI applies.
"""
from __future__ import annotations

import asyncio
import os
import re
import shlex
import shutil
import time
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Callable

from rich.text import Text

from ..core.installer import (
    OUTCOME_FAILED, OUTCOME_NEEDS_ROOT, OUTCOME_STOPPED, OUTCOME_UNVERIFIED, SUCCESS_OUTCOMES, install_tool_outcome_async,
    is_root, requires_root, summarize_outcomes, write_install_report,
)
from ..core.logger import log_action
from ..core.manifest import ToolEntry
from ..core.runner import (
    COMPLETED,
    ERROR,
    FAILED,
    STOPPED,
    TIMEOUT,
    ManagedProcess,
    ProcessResult,
)


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------

# Upper bounds only exist to keep values inside what setrlimit()/asyncio accept.
MAX_CPU_SECONDS = 10**7
MAX_MEMORY_MB = 1_048_576  # 1 TiB
MAX_TIMEOUT_SECONDS = 10**7


def parse_arguments(text: str) -> list[str]:
    """Split an argument string the way a shell would, *without* involving a shell.

    Raises ValueError with a user-presentable message on malformed input.
    """
    if "\x00" in text:
        raise ValueError("arguments must not contain NUL bytes")
    try:
        return shlex.split(text)
    except ValueError as exc:  # e.g. "No closing quotation"
        raise ValueError(f"cannot parse arguments: {exc}") from None


def _positive_int(label: str, raw: str, maximum: int) -> int:
    raw = raw.strip()
    if not raw:
        raise ValueError(f"{label} is required")
    try:
        value = int(raw, 10)
    except ValueError:
        raise ValueError(f"{label} must be a whole number") from None
    if value < 1:
        raise ValueError(f"{label} must be at least 1")
    if value > maximum:
        raise ValueError(f"{label} must be at most {maximum}")
    return value


def validate_limits(cpu_text: str, memory_text: str, timeout_text: str) -> tuple[int, int, int]:
    """Return (cpu_seconds, memory_mb, timeout_seconds) or raise ValueError."""
    return (
        _positive_int("CPU limit", cpu_text, MAX_CPU_SECONDS),
        _positive_int("Memory limit", memory_text, MAX_MEMORY_MB),
        _positive_int("Timeout", timeout_text, MAX_TIMEOUT_SECONDS),
    )


@dataclass
class RunRequest:
    """A validated request to run one manifest tool."""

    tool: ToolEntry
    args: list[str]
    cpu_seconds: int
    memory_mb: int
    timeout_seconds: int
    raw_args: str = ""


# ---------------------------------------------------------------------------
# Output handling
# ---------------------------------------------------------------------------

# Escape sequences: keep only SGR (colours, ending in "m"); drop everything else
# (cursor movement, OSC window titles, charset switches, ...) so a tool can't
# repaint or retitle the operator's terminal through the console view.
_ESC_SEQUENCE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[()][0-~]|[@-Z\\-_=>])"
)
_SGR = re.compile(r"\x1b\[[0-9;:]*m\Z")
_STRAY_ESC = re.compile(r"\x1b(?!\[[0-9;:]*m)")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1a\x1c-\x1f\x7f]")  # keeps \t \n \r ESC

STDERR_STYLE = "#ff9d9d"


def sanitize_line(line: str) -> str:
    """Make one line of tool output safe and sensible to display.

    * ``\\r`` progress redraws collapse to what the terminal would finally show;
    * non-colour escape sequences and control characters are removed.
    """
    if "\r" in line:
        segments = [part for part in line.split("\r") if part]
        line = segments[-1] if segments else ""
    line = _ESC_SEQUENCE.sub(lambda m: m.group(0) if _SGR.match(m.group(0)) else "", line)
    line = _STRAY_ESC.sub("", line)
    return _CONTROL.sub("", line)


_SYSTEM_STYLES = {
    "\u2714": "bold #73f5bd",  # check mark
    "\u2716": "bold #ff6b6b",  # cross
    "\u25cc": "#f5d76e",       # dotted circle
    "\u25c6": "#6fb7c9",       # diamond
    "\u25c8": "bold #62ddff",  # diamond-in-diamond
    "\u25d1": "bold #f0a93a",  # half circle - partial success
    "$": "bold #e7f4ff",
}


@dataclass
class OutputLine:
    stream: str  # "stdout" | "stderr" | "system"
    text: str


def render_output_line(line: OutputLine) -> Text:
    """Build a Rich ``Text`` for display.

    Output is *never* parsed as Rich/Textual markup: security tools print things
    like ``[+]`` or ``[/etc/passwd]`` that would otherwise be read as markup tags.
    """
    clean = sanitize_line(line.text)
    if line.stream == "system":
        style = _SYSTEM_STYLES.get(clean[:1], "#8fe8ff")
        return Text(clean, style=style, end="")
    base = STDERR_STYLE if line.stream == "stderr" else ""
    try:
        return Text.from_ansi(clean, style=base, end="")
    except Exception:  # extremely malformed colour codes: fall back to plain text
        return Text(_ESC_SEQUENCE.sub("", clean), style=base, end="")


def format_elapsed(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

class JobKind(str, Enum):
    RUN = "run"
    INSTALL = "install"
    UPDATE = "update"


class JobStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"  # a bulk install/update where some, but not all, tools failed
    FAILED = "FAILED"
    STOPPED = "STOPPED"
    TIMEOUT = "TIMEOUT"
    ERROR = "ERROR"


ACTIVE_STATUSES = frozenset({JobStatus.PENDING, JobStatus.RUNNING, JobStatus.STOPPING})

STATUS_STYLES = {
    JobStatus.PENDING: "#f5d76e",
    JobStatus.RUNNING: "bold #62ddff",
    JobStatus.STOPPING: "bold #f5d76e",
    JobStatus.COMPLETED: "bold #73f5bd",
    JobStatus.PARTIAL: "bold #f0a93a",
    JobStatus.FAILED: "bold #ff6b6b",
    JobStatus.STOPPED: "bold #f5d76e",
    JobStatus.TIMEOUT: "bold #ff9d5c",
    JobStatus.ERROR: "bold #ff6b6b",
}

_RESULT_TO_STATUS = {
    COMPLETED: JobStatus.COMPLETED,
    FAILED: JobStatus.FAILED,
    STOPPED: JobStatus.STOPPED,
    TIMEOUT: JobStatus.TIMEOUT,
    ERROR: JobStatus.ERROR,
}

# Listener signature: (job, new_lines). new_lines is empty for pure state changes.
JobListener = Callable[["Job", list[OutputLine]], None]


class Job:
    """One execution (a tool run, or an install/update batch) and its output.

    Output is kept in a bounded buffer so the console can be re-opened later, and
    it never blocks the process that produces it.
    """

    MAX_LINES = 20_000
    MAX_PARTIAL = 64 * 1024  # a single line longer than this is flushed as-is

    def __init__(self, job_id: int, kind: JobKind, title: str, command: str) -> None:
        self.id = job_id
        self.kind = kind
        self.title = title
        self.command = command
        self.status = JobStatus.PENDING
        self.exit_code: int | None = None
        self.message = ""
        self.started_at: float | None = None
        self.ended_at: float | None = None
        self.step = 0
        self.total_steps = 1
        self.step_label = ""
        self.process: ManagedProcess | None = None
        self.stop_requested = False
        self.lines: deque[OutputLine] = deque(maxlen=self.MAX_LINES)
        self._listeners: list[JobListener] = []
        self._partial: dict[str, str] = {}
        self._partial_at: dict[str, float] = {}

    # -- state ---------------------------------------------------------
    @property
    def active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    @property
    def elapsed(self) -> float:
        if self.started_at is None:
            return 0.0
        return (self.ended_at if self.ended_at is not None else time.monotonic()) - self.started_at

    def subscribe(self, listener: JobListener) -> None:
        self._listeners.append(listener)

    def unsubscribe(self, listener: JobListener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _notify(self, new_lines: list[OutputLine]) -> None:
        for listener in list(self._listeners):
            try:
                listener(self, new_lines)
            except Exception:  # a UI listener must never break job bookkeeping
                pass

    def begin(self) -> None:
        self.status = JobStatus.RUNNING
        self.started_at = time.monotonic()
        self._notify([])

    def set_step(self, step: int, total: int, label: str) -> None:
        self.step, self.total_steps, self.step_label = step, total, label
        self._notify([])

    def set_process(self, process: ManagedProcess) -> None:
        self.process = process
        if self.stop_requested:  # STOP was pressed before the process existed
            process.stop()

    def request_stop(self) -> None:
        if not self.active or self.stop_requested:
            return
        self.stop_requested = True
        self.status = JobStatus.STOPPING
        if self.process is not None:
            self.process.stop()
        self._notify([])

    def finish(self, status: JobStatus, exit_code: int, message: str) -> None:
        self.flush_partials()
        self.status = status
        self.exit_code = exit_code
        self.message = message
        self.ended_at = time.monotonic()
        took = f"{self.elapsed:.1f}s"
        if status is JobStatus.COMPLETED:
            self._append([OutputLine("system", f"\u2714 {message} (exit {exit_code}) - {took}")])
        elif status is JobStatus.STOPPED:
            self._append([OutputLine("system", f"\u25cc {message} - {took}")])
        elif status is JobStatus.PARTIAL:
            self._append([OutputLine("system", f"\u25d1 {message} - {took}")])
        else:
            self._append([OutputLine("system", f"\u2716 {status.value}: {message} - {took}")])
        self._notify([])

    def finish_result(self, result: ProcessResult) -> None:
        self.finish(_RESULT_TO_STATUS.get(result.status, JobStatus.ERROR), result.exit_code, result.message)

    # -- output --------------------------------------------------------
    def _append(self, lines: list[OutputLine]) -> None:
        if not lines:
            return
        self.lines.extend(lines)
        self._notify(lines)

    def feed(self, stream: str, text: str) -> None:
        """Output callback for the backend. ``stream``: stdout / stderr / system."""
        if stream == "system":
            self._append([OutputLine("system", part) for part in text.split("\n")])
            return
        parts = (self._partial.get(stream, "") + text).split("\n")
        tail = parts[-1]
        completed = [OutputLine(stream, part) for part in parts[:-1]]
        if len(tail) > self.MAX_PARTIAL:
            completed.append(OutputLine(stream, tail))
            tail = ""
        if tail:
            self._partial[stream] = tail
            self._partial_at[stream] = time.monotonic()
        else:
            self._partial.pop(stream, None)
            self._partial_at.pop(stream, None)
        self._append(completed)

    def flush_partials(self, older_than: float = 0.0) -> None:
        """Emit unterminated lines (prompts, progress) that have been idle long enough."""
        now = time.monotonic()
        ready = [
            OutputLine(stream, text)
            for stream, text in list(self._partial.items())
            if text and now - self._partial_at.get(stream, now) >= older_than
        ]
        for line in ready:
            self._partial.pop(line.stream, None)
            self._partial_at.pop(line.stream, None)
        self._append(ready)

    def clear_output(self) -> None:
        self.lines.clear()
        self._partial.clear()
        self._partial_at.clear()


_COMMAND_PREVIEW_NAMES = 5  # tool names shown by name on the console's "$ ..." line


def _install_command_preview(verb: str, names: list[str]) -> str:
    """The short, human-scaled text shown on the console's "$ ..." line.

    Per-tool progress is already visible step by step in the log itself and in
    the meta line's "Step: n/total" - this is just a one-line label, so a batch
    of hundreds of tools gets a sample and a count instead of every name
    (which would otherwise wrap across the entire screen before a single
    line of real output ever appears).
    """
    if len(names) <= _COMMAND_PREVIEW_NAMES:
        return f"{verb} {' '.join(names)}"
    shown = ", ".join(names[:_COMMAND_PREVIEW_NAMES])
    return f"{verb} {len(names)} tools ({shown}, and {len(names) - _COMMAND_PREVIEW_NAMES} more)"


# ---------------------------------------------------------------------------
# Job manager
# ---------------------------------------------------------------------------

class JobManager:
    """Starts, tracks and stops jobs. Jobs run as Textual workers on the event loop,
    so the UI stays responsive while a tool runs."""

    IDLE_FLUSH_AFTER = 1.0

    def __init__(self, app) -> None:
        self.app = app
        self.jobs: list[Job] = []
        self._next_id = 1
        self.on_change: Callable[[], None] | None = None          # any job state change
        self.on_finished: Callable[[Job], None] | None = None     # a job reached a final state
        self.on_install_progress: Callable[[], None] | None = None  # one tool finished installing

    # -- queries -------------------------------------------------------
    @property
    def active_jobs(self) -> list[Job]:
        return [job for job in self.jobs if job.active]

    @property
    def running_count(self) -> int:
        return len(self.active_jobs)

    def has_active_install(self) -> bool:
        return any(job.kind in (JobKind.INSTALL, JobKind.UPDATE) for job in self.active_jobs)

    def get(self, job_id: int) -> Job | None:
        return next((job for job in self.jobs if job.id == job_id), None)

    # -- starting ------------------------------------------------------
    def _new_job(self, kind: JobKind, title: str, command: str) -> Job:
        job = Job(self._next_id, kind, title, command)
        self._next_id += 1
        self.jobs.append(job)
        job.subscribe(self._on_job_event)
        self._changed()
        return job

    def _on_job_event(self, job: Job, new_lines: list[OutputLine]) -> None:
        if not new_lines:  # state change, not output: refresh dashboard counters
            self._changed()

    def _changed(self) -> None:
        if self.on_change is not None:
            self.on_change()

    def start_run(
        self,
        tool: ToolEntry,
        args: list[str],
        *,
        cpu_seconds: int,
        memory_mb: int,
        timeout_seconds: int,
        label: str = "",
    ) -> Job:
        """Run a manifest tool inside the resource-limited wrapper."""
        binary = tool.check_cmd
        if shutil.which(binary) is None:
            raise FileNotFoundError(f"{binary} is not installed")
        command = shlex.join([binary, *args])
        job = self._new_job(JobKind.RUN, f"{tool.name} ({label})" if label else tool.name, command)
        self.app.run_worker(
            self._run_tool(job, binary, args, cpu_seconds, memory_mb, timeout_seconds),
            name=f"job-{job.id}",
            group="jobs",
            exit_on_error=False,
        )
        return job

    def start_install(self, tools: list[ToolEntry], pkg_manager: str, *, force: bool, kind: JobKind) -> Job:
        """Install (skip-if-exists) or force-reinstall/update tools, sequentially."""
        names = [tool.name for tool in tools]
        verb = "update" if kind is JobKind.UPDATE else ("reinstall" if force else "install")
        title = names[0] if len(names) == 1 else f"{len(names)} tools"
        job = self._new_job(kind, title, _install_command_preview(verb, names))
        self.app.run_worker(
            self._install_tools(job, tools, pkg_manager, force),
            name=f"job-{job.id}",
            group="jobs",
            exit_on_error=False,
        )
        return job

    # -- stopping ------------------------------------------------------
    def stop(self, job: Job) -> None:
        job.request_stop()

    async def stop_all(self, timeout: float = 10.0) -> None:
        active = self.active_jobs
        for job in active:
            job.request_stop()
        deadline = time.monotonic() + timeout
        while any(job.active for job in active) and time.monotonic() < deadline:
            await asyncio.sleep(0.05)

    # -- workers -------------------------------------------------------
    async def _idle_flusher(self, job: Job) -> None:
        while True:
            await asyncio.sleep(0.5)
            job.flush_partials(older_than=self.IDLE_FLUSH_AFTER)

    def _finished(self, job: Job) -> None:
        self._changed()
        if self.on_finished is not None:
            self.on_finished(job)

    async def _run_tool(
        self, job: Job, binary: str, args: list[str], cpu_seconds: int, memory_mb: int, timeout_seconds: int
    ) -> None:
        job.begin()
        job.feed("system", f"$ {job.command}")
        job.feed(
            "system",
            f"\u25c8 limits: cpu={cpu_seconds}s  memory={memory_mb}MB  timeout={timeout_seconds}s",
        )
        flusher = asyncio.ensure_future(self._idle_flusher(job))
        try:
            process = ManagedProcess(
                [binary, *args],
                cpu_seconds=cpu_seconds,
                memory_bytes=memory_mb * 1024 * 1024,
                wallclock_seconds=timeout_seconds,
                env=_tool_env(),
            )
            job.set_process(process)
            result = await process.run(job.feed)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # never let one tool take the whole app down
            result = ProcessResult(ERROR, 1, job.elapsed, f"internal error: {exc!r}")
        finally:
            flusher.cancel()
        # Same audit trail the CLI writes (status "exit=<code>" for normal exits).
        if result.status in (COMPLETED, FAILED):
            log_status = f"exit={result.exit_code}"
        else:
            log_status = result.status
        log_action("run", binary, log_status, result.exit_code, duration=result.duration)
        job.finish_result(result)
        self._finished(job)

    async def _install_tools(self, job: Job, tools: list[ToolEntry], pkg_manager: str, force: bool) -> None:
        job.begin()
        total = len(tools)
        outcomes: dict[str, str] = {}
        reasons: dict[str, str] = {}
        if not is_root():
            system_wide = [t.name for t in tools if requires_root(t, pkg_manager)]
            if system_wide:
                keep = " --preserve-env=MERGEXCYBE_HOME" if "MERGEXCYBE_HOME" in os.environ else ""
                job.feed("system", f"\u26a0 Not running as root: {len(system_wide)} of these {total} tools install system-wide "
                                   f"(apt packages, go install, third-party apt repositories) and will be skipped. Python tools "
                                   f"and source checkouts install fine. To install everything, quit and start: sudo{keep} mergexcybe")
        flusher = asyncio.ensure_future(self._idle_flusher(job))
        try:
            for index, tool in enumerate(tools, start=1):
                if job.stop_requested:
                    job.feed("system", "\u25cc stopped - remaining tools skipped")
                    break
                job.set_step(index, total, tool.name)
                job.feed("system", f"[{index}/{total}] {tool.name}")
                try:
                    outcomes[tool.name] = await install_tool_outcome_async(
                        tool, pkg_manager, job.feed, force=force, on_process=job.set_process, reasons=reasons
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    job.feed("system", f"\u2716 {tool.name}: internal error: {exc!r}")
                    outcomes[tool.name] = OUTCOME_FAILED
                if self.on_install_progress is not None:
                    self.on_install_progress()
        finally:
            flusher.cancel()

        needs_root = [name for name, outcome in outcomes.items() if outcome == OUTCOME_NEEDS_ROOT]
        failed = [name for name, outcome in outcomes.items()
                  if outcome not in SUCCESS_OUTCOMES and outcome not in (OUTCOME_STOPPED, OUTCOME_NEEDS_ROOT)]
        undetected = [name for name, outcome in outcomes.items() if outcome == OUTCOME_UNVERIFIED]
        failures = len(failed) + len(needs_root)
        summary = summarize_outcomes(outcomes.values())
        if total > 1:
            # Say what happened to each tool, and why. A bare "381 of 453 installed" lumped tools that
            # were merely already cloned, or set up but not detected, in with ones that really installed.
            if needs_root:
                job.feed("system", f"\u26a0 need root ({len(needs_root)}) - start MergeXcybe with sudo to install: "
                                   f"{', '.join(needs_root)}")
            if failed:
                by_reason: dict[str, list[str]] = {}
                for name in failed:
                    by_reason.setdefault(reasons.get(name, "failed"), []).append(name)
                job.feed("system", f"\u2716 failed ({len(failed)}), by cause:")
                for why, names in sorted(by_reason.items(), key=lambda kv: -len(kv[1])):
                    job.feed("system", f"    {why} ({len(names)}): {', '.join(names)}")
            if undetected:
                job.feed("system", f"\u25cc set up but not detected on PATH ({len(undetected)}) - they stay MISSING until a "
                                   f"manual step is done or the manifest's command name is corrected:")
                for name in undetected:
                    job.feed("system", f"    {name} - {reasons.get(name, 'not on PATH after install')}")
            report = write_install_report(outcomes, reasons, summary)
            if report is not None:
                job.feed("system", f"\u25c6 full report: {report}")

        if job.stop_requested:
            job.finish(JobStatus.STOPPED, 1, "stopped by user")
        elif not failures:
            noun = "tool" if total == 1 else "tools"
            job.finish(JobStatus.COMPLETED, 0, f"{total} {noun} processed")
        elif failures == total:
            noun = "tool" if total == 1 else "tools"
            job.finish(JobStatus.FAILED, 1, f"all {total} {noun} failed")
        else:
            # Most bulk installs land here: a handful of tools out of hundreds
            # don't have a confident install method yet (see the manifest's own
            # lower-confidence entries) - that's expected, not a broken run, so
            # it gets its own status rather than the same red FAILED as "every
            # single tool failed."
            job.finish(JobStatus.PARTIAL, 1, summary)
        self._finished(job)


def _tool_env() -> dict[str, str]:
    """Environment for tool runs: unbuffered Python output so it streams live."""
    import os

    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env
