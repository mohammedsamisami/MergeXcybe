"""Runs tools inside a lightweight resource-limited wrapper.

This is the piece of the architecture that directly answers the
'Gobuster/Dirsearch/Nmap freezes the whole machine' problem from the
report's literature survey: every run goes through prlimit-style caps
on CPU time, memory, and wall-clock duration instead of running unbounded.

Two entry points share the same resource limits:

* ``run_tool``       - blocking; captures output and prints it when the tool
                       exits. Used by the CLI (``mergexcybe run``).
* ``ManagedProcess`` - asyncio; streams output while the tool runs and can be
                       stopped. Used by the Textual TUI (and by the streaming
                       installer), so the UI never blocks on a subprocess.
"""
from __future__ import annotations

import asyncio
import codecs
import os
import resource
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Sequence

from .logger import log_action

DEFAULT_CPU_SECONDS = 300
DEFAULT_MEMORY_BYTES = 1 * 1024 * 1024 * 1024  # 1 GB
DEFAULT_MEMORY_MB = DEFAULT_MEMORY_BYTES // (1024 * 1024)
DEFAULT_WALLCLOCK_SECONDS = 600


def _limit_resources(cpu_seconds: int, memory_bytes: int) -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))


def run_tool(
    binary: str,
    args: list[str],
    cpu_seconds: int = DEFAULT_CPU_SECONDS,
    memory_bytes: int = DEFAULT_MEMORY_BYTES,
    wallclock_seconds: int = DEFAULT_WALLCLOCK_SECONDS,
    log_dir: Path | None = None,
) -> int:
    cmd = [binary, *args]
    start = time.time()
    try:
        result = subprocess.run(
            cmd,
            preexec_fn=lambda: _limit_resources(cpu_seconds, memory_bytes),
            capture_output=True,
            text=True,
            timeout=wallclock_seconds,
        )
        exit_code = result.returncode
        stdout, stderr = result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        exit_code = -1
        stdout, stderr = "", f"Execution exceeded the {wallclock_seconds}s wall-clock timeout"

    duration = time.time() - start
    log_action("run", binary, f"exit={exit_code}", exit_code, duration=duration)

    if log_dir:
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        (log_dir / f"{binary}-{stamp}.log").write_text(
            f"$ {' '.join(cmd)}\n\n--- stdout ---\n{stdout}\n--- stderr ---\n{stderr}\n"
        )

    print(stdout)
    if stderr:
        print(stderr)
    return exit_code


# ---------------------------------------------------------------------------
# Async / streaming execution (used by the TUI)
# ---------------------------------------------------------------------------

# Terminal states reported by ManagedProcess.run()
COMPLETED = "completed"  # exited with status 0
FAILED = "failed"        # exited non-zero, or was killed by a signal (crash / limit)
STOPPED = "stopped"      # stopped on request via ManagedProcess.stop()
TIMEOUT = "timeout"      # exceeded the wall-clock limit
ERROR = "error"          # could not be started at all (missing binary, permissions, ...)

# on_output(stream, text): stream is "stdout" or "stderr"; text is a raw decoded chunk.
OutputCallback = Callable[[str, str], None]


@dataclass
class ProcessResult:
    status: str
    exit_code: int
    duration: float
    message: str = ""


def describe_exit(returncode: int, cpu_seconds: int | None = None) -> str:
    """Human-readable explanation of a subprocess return code."""
    if returncode == 0:
        return "completed successfully"
    if returncode > 0:
        return f"exited with code {returncode}"
    number = -returncode
    try:
        name = signal.Signals(number).name
    except ValueError:
        name = f"signal {number}"
    hints = {
        signal.SIGXCPU: (
            f"CPU-time limit ({cpu_seconds}s) exceeded"
            if cpu_seconds is not None
            else "CPU-time limit exceeded"
        ),
        # With equal soft/hard RLIMIT_CPU the kernel sends SIGKILL (not SIGXCPU) at the limit.
        signal.SIGKILL: (
            f"killed (SIGKILL) - likely the CPU-time limit ({cpu_seconds}s), the memory limit, or the OOM killer"
            if cpu_seconds is not None
            else "killed (SIGKILL) - likely a resource limit or the OOM killer"
        ),
        signal.SIGSEGV: "crashed (SIGSEGV) - may mean the memory limit was too low",
        signal.SIGABRT: "aborted (SIGABRT) - may mean the memory limit was too low",
        signal.SIGBUS: "crashed (SIGBUS)",
        signal.SIGFPE: "crashed (SIGFPE)",
        signal.SIGILL: "crashed (SIGILL)",
        signal.SIGTERM: "terminated (SIGTERM)",
        signal.SIGINT: "interrupted (SIGINT)",
        signal.SIGHUP: "hung up (SIGHUP)",
        signal.SIGPIPE: "broken pipe (SIGPIPE)",
    }
    try:
        return hints.get(signal.Signals(number), f"terminated by {name}")
    except ValueError:
        return f"terminated by {name}"


class ManagedProcess:
    """Run one command asynchronously: streamed output, stop(), timeout.

    * Never uses a shell: ``argv`` is exec'd directly.
    * When both ``cpu_seconds`` and ``memory_bytes`` are given, the child gets the
      exact same RLIMIT_CPU / RLIMIT_AS caps as ``run_tool`` (``_limit_resources``).
    * The child runs in its own session/process group, so stop() and the timeout
      terminate the whole tree (SIGTERM, then SIGKILL after a grace period) and
      the child is always reaped - no zombies.
    * stdin is /dev/null and there is no controlling terminal, so a tool can never
      block waiting for keyboard input or fight the TUI for the terminal.
    * Output pipes are always drained, even if the consumer is slow.
    """

    GRACE_SECONDS = 3.0  # SIGTERM -> SIGKILL escalation delay
    DRAIN_SECONDS = 2.0  # how long to wait for pipes to close after exit

    def __init__(
        self,
        argv: Sequence[str],
        *,
        cpu_seconds: int | None = None,
        memory_bytes: int | None = None,
        wallclock_seconds: float | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.argv = list(argv)
        self.cpu_seconds = cpu_seconds
        self.memory_bytes = memory_bytes
        self.wallclock_seconds = wallclock_seconds
        self.env = dict(env) if env is not None else None
        self._proc: asyncio.subprocess.Process | None = None
        self._stop_event = asyncio.Event()

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    def stop(self) -> None:
        """Ask run() to terminate the process. Safe to call at any time, any number of times."""
        self._stop_event.set()

    async def run(self, on_output: OutputCallback) -> ProcessResult:
        start = time.monotonic()

        def elapsed() -> float:
            return time.monotonic() - start

        preexec = None
        if self.cpu_seconds is not None and self.memory_bytes is not None:
            cpu, mem = self.cpu_seconds, self.memory_bytes
            preexec = lambda: _limit_resources(cpu, mem)  # noqa: E731 - same pattern as run_tool

        try:
            proc = await asyncio.create_subprocess_exec(
                *self.argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self.env,
                preexec_fn=preexec,
                start_new_session=True,
            )
        except FileNotFoundError:
            return ProcessResult(
                ERROR, 127, elapsed(), f"Executable not found: {self.argv[0]} (is it installed and on PATH?)"
            )
        except PermissionError:
            return ProcessResult(
                ERROR, 126, elapsed(), f"Permission denied: cannot execute {self.argv[0]}"
            )
        except subprocess.SubprocessError as exc:
            # Raised when preexec_fn fails, e.g. a requested limit exceeds the hard limit.
            return ProcessResult(
                ERROR, 126, elapsed(), f"Could not apply resource limits / start {self.argv[0]}: {exc}"
            )
        except (OSError, ValueError) as exc:
            reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
            return ProcessResult(ERROR, 126, elapsed(), f"Could not start {self.argv[0]}: {reason}")

        self._proc = proc
        readers = [
            asyncio.ensure_future(self._pump(proc.stdout, "stdout", on_output)),
            asyncio.ensure_future(self._pump(proc.stderr, "stderr", on_output)),
        ]
        wait_task = asyncio.ensure_future(proc.wait())
        stop_task = asyncio.ensure_future(self._stop_event.wait())
        status = COMPLETED
        try:
            done, _ = await asyncio.wait(
                {wait_task, stop_task},
                timeout=self.wallclock_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if wait_task in done:
                status = COMPLETED if proc.returncode == 0 else FAILED
            else:
                status = STOPPED if stop_task in done else TIMEOUT
                await self._terminate()
        except asyncio.CancelledError:
            # The app is shutting down: do not leave the tool running behind us.
            self._signal_group(signal.SIGKILL)
            raise
        finally:
            for task in (wait_task, stop_task):
                if not task.done():
                    task.cancel()
            _, pending = await asyncio.wait(readers, timeout=self.DRAIN_SECONDS)
            for task in pending:  # a daemonised grandchild may keep the pipe open
                task.cancel()
            await asyncio.gather(*readers, return_exceptions=True)

        returncode = proc.returncode if proc.returncode is not None else -1
        if status == TIMEOUT:
            return ProcessResult(
                TIMEOUT, -1, elapsed(), f"Execution exceeded the {self.wallclock_seconds}s wall-clock timeout"
            )
        if status == STOPPED:
            return ProcessResult(STOPPED, returncode, elapsed(), "Stopped by user")
        return ProcessResult(status, returncode, elapsed(), describe_exit(returncode, self.cpu_seconds))

    async def _pump(self, stream: asyncio.StreamReader | None, name: str, on_output: OutputCallback) -> None:
        if stream is None:
            return
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

        def emit(text: str) -> None:
            if not text:
                return
            try:
                on_output(name, text)
            except Exception:  # a consumer bug must never stop us draining the pipe
                pass

        while True:
            chunk = await stream.read(65536)
            if not chunk:
                break
            emit(decoder.decode(chunk))
        emit(decoder.decode(b"", final=True))

    async def _terminate(self) -> None:
        proc = self._proc
        if proc is None or proc.returncode is not None:
            return
        self._signal_group(signal.SIGTERM)
        try:
            await asyncio.wait_for(proc.wait(), self.GRACE_SECONDS)
        except asyncio.TimeoutError:
            self._signal_group(signal.SIGKILL)
            await proc.wait()  # reap

    def _signal_group(self, sig: signal.Signals) -> None:
        proc = self._proc
        if proc is None or proc.returncode is not None:
            return
        try:
            os.killpg(proc.pid, sig)  # pid == pgid: the child called setsid()
        except ProcessLookupError:
            pass
        except PermissionError:
            try:
                proc.send_signal(sig)
            except ProcessLookupError:
                pass
