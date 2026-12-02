"""S2G runner: runs a script in its environment with live output.

    from s2gui.runner import ScriptRun, build_plan
    plan = build_plan(report, {"width": 800, "input_folder": "~/pics"})
    run = ScriptRun(env.python, plan, on_output=print, on_waiting=lambda: ...)
    run.start()
    run.send_input("hello")   # answer a prompt from the UI
    run.stop()                # the stop button
    result = run.wait()       # exit code, duration, crash explanation
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .. import osinfo
from .command import MissingValueError, Plan, build_plan, patch_constants
from .crash import Crash, parse_traceback
from .output import StderrFilter, strip_ansi

__all__ = ["ScriptRun", "RunResult", "Plan", "build_plan", "patch_constants",
           "MissingValueError", "Crash", "StderrFilter"]

# read() syscall numbers by CPU, to detect "waiting on stdin" via /proc
_READ_SYSCALLS = {"x86_64": {0, 19}, "aarch64": {63, 65}, "arm64": {63, 65}, "i686": {3, 145}}


def blocked_on_stdin(pid: int) -> Optional[bool]:
    """True if the process is sitting in read(0, ...). None if we can't tell (non-Linux)."""
    try:
        with open(f"/proc/{pid}/syscall") as f:
            parts = f.read().split()
    except OSError:
        return None
    if not parts or parts[0] in ("running", "-1"):
        return False
    nums = _READ_SYSCALLS.get(os.uname().machine)
    if nums is None:
        return None
    try:
        return int(parts[0]) in nums and int(parts[1], 16) == 0
    except (ValueError, IndexError):
        return None


def _family(pid: int) -> list[int]:
    """pid and all its descendants (a sandboxed script runs a couple of levels below bwrap)."""
    out, todo = [], [pid]
    while todo and len(out) < 64:
        p = todo.pop()
        out.append(p)
        try:
            for task in os.listdir(f"/proc/{p}/task"):
                with open(f"/proc/{p}/task/{task}/children") as f:
                    todo += [int(c) for c in f.read().split()]
        except (OSError, ValueError):
            pass
    return out


def family_blocked_on_stdin(pid: int) -> Optional[bool]:
    """Like blocked_on_stdin, but checks the whole process tree."""
    results = [blocked_on_stdin(p) for p in _family(pid)]
    if any(r is True for r in results):
        return True
    return None if all(r is None for r in results) else False


# how long output must be quiet (with no trailing newline) before we decide it's a prompt
PROMPT_IDLE_SECONDS = 0.35


@dataclass
class RunResult:
    exit_code: int
    seconds: float
    stopped_by_user: bool
    crash: Optional[Crash]
    output: str
    errors: str = ""            # raw stderr, for "Show technical details"
    blocked: object = None      # sandbox.Blocked: what the sandbox stopped, if that caused the crash

    @property
    def success(self) -> bool:
        return self.exit_code == 0


class ScriptRun:
    def __init__(self, python: str, plan: Plan,
                 on_output: Callable[[str, str], None] = lambda text, stream: None,
                 on_waiting: Callable[[str], None] = lambda prompt: None,
                 env: Optional[dict] = None, timeout: Optional[float] = None,
                 sandbox=None, project: Optional[Path] = None):
        """
        on_output(text, stream): stream is "out", "err" or "s2g" (our own notes, like echoed answers)
        on_waiting(prompt): the script is waiting for typed input and we have no pre-filled answer left
        """
        self.python = python
        self.plan = plan
        self.on_output = on_output
        self.on_waiting = on_waiting
        self.timeout = timeout
        self.extra_env = env or {}
        self.proc: Optional[subprocess.Popen] = None
        self._answers = list(plan.answers)
        self._buf_out: list[str] = []
        self._buf_err: list[str] = []
        self._lock = threading.Lock()
        self._last_out_time = 0.0
        self._tail = ""               # output since the last newline (a possible prompt)
        self._prompt_handled = False
        self._stopped = False
        self._t0 = 0.0
        self._threads: list[threading.Thread] = []
        self.waiting_for_input = False
        self.sandbox = sandbox if sandbox is not None and sandbox.enabled else None  # sandbox.Permissions
        self.project = Path(project) if project else Path(plan.cwd)
        self._scratch: Optional[str] = None

    # ------------------------------------------------------------ lifecycle
    def command(self, terminal: bool = False) -> tuple[list[str], dict[str, str]]:
        """The full command line and environment for this run (sandbox included).

        terminal=True is for a real terminal (Run in terminal): it has its own tty,
        so the "fake a terminal" color switches are left out.
        """
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8",
               **({"PYTHONUTF8": "1"} if osinfo.IS_WINDOWS else {}),  # Windows would otherwise open files as cp1252
               # the project's own packages must import from anywhere in it (tools/x.py -> import pkg)
               "PYTHONPATH": os.pathsep.join(dict.fromkeys(
                   [str(self.plan.cwd), str(self.project)]
                   + ([str(self.project / "src")] if (self.project / "src").is_dir() else [])
                   + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else []))),
               **({} if terminal else {
                   # S2G renders colors, so let tools (rich, click, pytest...) use them
                   "FORCE_COLOR": "1", "CLICOLOR_FORCE": "1", "PY_COLORS": "1",
                   "PYTHON_COLORS": "0",  # ...but keep Python's own tracebacks plain for the crash translator
               }),
               **self.extra_env}
        if env.get("NO_COLOR"):  # the user's own "no colors please" still wins
            for k in ("FORCE_COLOR", "CLICOLOR_FORCE", "PY_COLORS"):
                env.pop(k, None)
        env.pop("VIRTUAL_ENV", None)  # don't leak S2G's own venv into the script
        if getattr(self.plan, "launcher", None):
            cmd = [*self.plan.launcher, *self.plan.args]  # not Python: a Go binary, node x.js, java -jar...
        else:
            if getattr(self.plan, "entry", None):
                from .command import entry_code
                how = ["-c", entry_code(self.plan.module, self.plan.entry, Path(self.plan.script).stem)]
            elif self.plan.module:
                how = ["-m", self.plan.module]
            else:
                how = [str(self.plan.script)]
            cmd = [self.python, "-u", *how, *self.plan.args]
        if self.sandbox is not None:
            from ..sandbox import bwrap_args, sandbox_env
            if self._scratch is None:
                self._scratch = tempfile.mkdtemp(prefix="s2g-home-")
            cmd = bwrap_args(self.sandbox, self.project, self.python, Path(self._scratch),
                             chdir=Path(self.plan.cwd)) + cmd
            env = sandbox_env(env)
        return cmd, env

    def start(self) -> None:
        cmd, env = self.command()
        self._t0 = time.time()
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(self.plan.cwd), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env,
            **osinfo.group_kwargs(),  # own process group -> clean stop
        )
        for fd, stream in ((self.proc.stdout, "out"), (self.proc.stderr, "err")):
            t = threading.Thread(target=self._reader, args=(fd, stream), daemon=True)
            t.start()
            self._threads.append(t)
        w = threading.Thread(target=self._watch_prompts, daemon=True)
        w.start()
        self._threads.append(w)

    def wait(self) -> RunResult:
        assert self.proc
        try:
            code = self.proc.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            self.on_output("\n⏱️ Time limit reached, stopping the script.\n", "s2g")
            self.stop()
            code = self.proc.wait()
        for t in self._threads[:2]:
            t.join(timeout=2)
        self._cleanup()
        err = "".join(self._buf_err)
        crash = None
        blocked = None
        if code != 0 and not self._stopped:
            if self.sandbox is not None:
                from ..sandbox import explain_block
                blocked = explain_block(strip_ansi(err) + "\n" + strip_ansi("".join(self._buf_out)),
                                        self.sandbox, self.project)
            crash = parse_traceback(strip_ansi(err), os.path.basename(str(self.plan.script)).replace(".s2g_run_", "").replace("_s2g_run_", ""))
        if code == 0 and self.sandbox is not None:
            from ..sandbox import quiet_network_block
            blocked = quiet_network_block(strip_ansi(err) + "\n" + strip_ansi("".join(self._buf_out)),
                                          self.sandbox)
        return RunResult(code, time.time() - self._t0, self._stopped, crash,
                         "".join(self._buf_out), err, blocked)

    def stop(self, grace: float = 3.0) -> None:
        """Stop button: polite Ctrl+C first, then force-kill the whole process group."""
        if not self.proc or self.proc.poll() is not None:
            return
        self._stopped = True
        pid, pgid = self.proc.pid, osinfo.process_group(self.proc.pid)
        if not osinfo.IS_WINDOWS:                  # Linux: polite Ctrl+C first; Windows has no such thing
            osinfo.kill_tree(pid, pgid=pgid)
            try:
                self.proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                pass
        osinfo.kill_tree(pid, force=True, pgid=pgid)   # sweep: anything the script left behind goes too

    @property
    def running(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    # ------------------------------------------------------------ input
    def send_input(self, text: str, echo: bool = True, mask: bool = False) -> None:
        if not self.running or not self.proc or not self.proc.stdin:
            return
        if echo:
            self.on_output(("•" * 8 if mask else text) + "\n", "s2g")
        try:
            self.proc.stdin.write((text + "\n").encode())
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        with self._lock:
            self.waiting_for_input = False
            self._tail = ""
            self._prompt_handled = False

    def close_input(self) -> None:
        """Like pressing Ctrl+D: tells the script there's no more input."""
        if self.proc and self.proc.stdin:
            try:
                self.proc.stdin.close()
            except OSError:
                pass

    # ------------------------------------------------------------ internals
    def _reader(self, fd, stream: str) -> None:
        while True:
            chunk = os.read(fd.fileno(), 4096)
            if not chunk:
                break
            text = chunk.decode("utf-8", errors="replace")
            with self._lock:
                (self._buf_out if stream == "out" else self._buf_err).append(text)
                # prompts usually go to stdout, but getpass() writes its prompt to stderr
                self._last_out_time = time.time()
                nl = text.rfind("\n")
                self._tail = text[nl + 1:] if nl >= 0 else self._tail + text
                self._prompt_handled = False
            self.on_output(text, stream)

    def _watch_prompts(self) -> None:
        """Detects when the script waits for typed input.

        Linux: ask the kernel if the process is blocked reading stdin (exact).
        Elsewhere: input("Name: ") prints without a newline and goes quiet (heuristic).
        """
        while self.running:
            time.sleep(0.05)
            blocked = family_blocked_on_stdin(self.proc.pid) if self.proc else None
            with self._lock:
                tail, idle = self._tail, time.time() - self._last_out_time
                if self._prompt_handled:
                    continue
                if blocked is None:
                    if not tail or idle < PROMPT_IDLE_SECONDS:
                        continue
                elif not blocked or idle < 0.1:
                    continue
                self._prompt_handled = True
            if self._answers:
                self.send_input(self._answers.pop(0))
            else:
                with self._lock:
                    self.waiting_for_input = True
                self.on_waiting(tail)

    def _cleanup(self) -> None:
        if self._scratch:
            shutil.rmtree(self._scratch, ignore_errors=True)
            self._scratch = None
        if self.plan.script.name.startswith((".s2g_run_", "_s2g_run_")):
            try:
                self.plan.script.unlink()
            except OSError:
                pass
