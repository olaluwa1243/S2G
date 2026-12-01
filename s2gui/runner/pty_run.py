"""Run a script inside a real (pseudo) terminal, for the built-in terminal panel.

ScriptRun talks to the script through pipes: great for normal tools, but
interactive ones notice there's no terminal and lose arrow keys, tab
completion, full-screen menus (curses, prompt_toolkit) and password prompts.
PtyRun gives the script a pseudo-terminal instead. Everything else (command,
environment, sandbox, stop button, crash explanations) is shared with ScriptRun.
"""
from __future__ import annotations

import codecs
import errno
import fcntl
import os
import struct
import subprocess
import termios
import threading
import time
from typing import Optional

from . import ScriptRun

DEFAULT_SIZE = (100, 30)  # columns, rows until the panel tells us its real size


def _set_size(fd: int, cols: int, rows: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _take_terminal() -> None:
    """In the child, before exec: become a session leader that owns the pty,
    so Ctrl+C, job control and /dev/tty (getpass) work like in a terminal."""
    os.setsid()
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


def traceback_tail(text: str) -> str:
    """The last Python traceback in combined terminal output (stdout and stderr are one stream here)."""
    i = text.rfind("Traceback (most recent call last):")
    return text[i:] if i >= 0 else ""


class PtyRun(ScriptRun):
    """Same as ScriptRun, but the script gets a real terminal.

    on_output receives decoded text with all terminal codes intact (the panel
    renders them). write() sends raw keystrokes; resize() follows the panel size.
    """

    def __init__(self, *args, size: tuple[int, int] = DEFAULT_SIZE, **kwargs):
        super().__init__(*args, **kwargs)
        self.size = size
        self.master: Optional[int] = None
        self._wlock = threading.Lock()

    def start(self) -> None:
        cmd, env = self.command(terminal=True)
        env["TERM"] = "xterm-256color"
        env.setdefault("COLORTERM", "truecolor")
        for k in ("COLUMNS", "LINES"):
            env.pop(k, None)  # the pty size is the truth; stale values confuse curses
        master, slave = os.openpty()
        cols, rows = self.size
        _set_size(slave, cols, rows)
        self._t0 = time.time()
        try:
            self.proc = subprocess.Popen(
                cmd, cwd=str(self.plan.cwd), env=env,
                stdin=slave, stdout=slave, stderr=slave,
                preexec_fn=_take_terminal, close_fds=True,
            )
        finally:
            os.close(slave)  # the child has its copy; ours would keep EOF from ever coming
        self.master = master
        t = threading.Thread(target=self._pty_reader, daemon=True)
        t.start()
        self._threads.append(t)
        w = threading.Thread(target=self._watch_prompts, daemon=True)  # still auto-types form answers
        w.start()
        self._threads.append(w)

    # ------------------------------------------------------------ talking to it
    def write(self, data: bytes | str) -> None:
        """Keystrokes, exactly as typed (the terminal echoes them, not us)."""
        if isinstance(data, str):
            data = data.encode("utf-8")
        if self.master is None or not self.running:
            return
        with self._wlock:
            try:
                os.write(self.master, data)
            except OSError:
                pass
        with self._lock:
            self.waiting_for_input = False
            self._prompt_handled = False

    def send_input(self, text: str, echo: bool = True, mask: bool = False) -> None:
        # a form answer typed for the user; Enter in a terminal is \r
        self.write(text + "\r")
        with self._lock:
            self._tail = ""

    def close_input(self) -> None:
        self.write(b"\x04")  # Ctrl+D

    def resize(self, cols: int, rows: int) -> None:
        self.size = (cols, rows)
        if self.master is not None:
            try:
                _set_size(self.master, cols, rows)  # the kernel sends SIGWINCH to the script
            except OSError:
                pass

    # ------------------------------------------------------------ internals
    def _pty_reader(self) -> None:
        dec = codecs.getincrementaldecoder("utf-8")(errors="replace")  # never split a character
        while True:
            try:
                chunk = os.read(self.master, 65536)
            except OSError as e:
                if e.errno in (errno.EIO, errno.EBADF):  # the script (and its children) closed the terminal
                    break
                raise
            if not chunk:
                break
            text = dec.decode(chunk)
            if not text:
                continue
            with self._lock:
                self._buf_out.append(text)
                self._last_out_time = time.time()
                nl = max(text.rfind("\n"), text.rfind("\r"))
                self._tail = text[nl + 1:] if nl >= 0 else self._tail + text
                self._prompt_handled = False
            self.on_output(text, "out")
        rest = dec.decode(b"", final=True)
        if rest:
            self._buf_out.append(rest)
            self.on_output(rest, "out")

    def _cleanup(self) -> None:
        # one stream in a terminal: hand the crash translator just the traceback part
        self._buf_err = [traceback_tail("".join(self._buf_out))]
        if self.master is not None:
            try:
                os.close(self.master)
            except OSError:
                pass
            self.master = None
        super()._cleanup()
