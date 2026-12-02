"""Background work for the GUI. Nothing slow ever runs on the UI thread."""
from __future__ import annotations

import threading
from typing import Optional

from PySide6.QtCore import QObject, QThread, Signal

from .. import osinfo
from ..analyzer.report import Report
from ..envbuilder import BlockedError, build_env
from ..runner import Plan, ScriptRun


class FetchWorker(QThread):
    """Downloads a GitHub link in the background. Never runs what it downloads."""
    log = Signal(str)
    done = Signal(object)      # intake.Fetched
    error = Signal(str)

    def __init__(self, link: str, parent=None):
        super().__init__(parent)
        self.link = link
        self.cancel = threading.Event()

    def run(self) -> None:
        from ..intake import Cancelled, FetchError, fetch, parse_link
        try:
            self.done.emit(fetch(parse_link(self.link), log=self.log.emit, cancel=self.cancel))
        except Cancelled:
            self.error.emit("")
        except FetchError as e:
            self.error.emit(str(e))
        except Exception as e:
            self.error.emit(f"Something went wrong: {type(e).__name__}: {e}")


class EnvWorker(QThread):
    log = Signal(str)
    done = Signal(object)      # EnvResult
    blocked = Signal(str)
    error = Signal(str)

    def __init__(self, report: Report, extra: Optional[list[str]] = None, parent=None):
        super().__init__(parent)
        self.report = report
        self.extra = extra or []

    def run(self) -> None:
        try:
            env = build_env(self.report, log=self.log.emit, extra_packages=self.extra)
            self.done.emit(env)
        except BlockedError as e:
            self.blocked.emit(str(e))
        except Exception as e:  # never let a worker crash the app
            self.error.emit(f"{type(e).__name__}: {e}")


class RunBridge(QObject):
    """Wraps ScriptRun; its callbacks fire on background threads, signals move them to the UI."""
    output = Signal(str, str)   # text, stream
    waiting = Signal(str)       # prompt text
    finished = Signal(object)   # RunResult

    def __init__(self, python: str, plan: Plan, timeout: Optional[float] = None, parent=None,
                 sandbox=None, project=None, pty: bool = False, size: tuple[int, int] = (100, 30)):
        super().__init__(parent)
        kw = dict(on_output=self.output.emit, on_waiting=self.waiting.emit, timeout=timeout,
                  sandbox=sandbox, project=project)
        if pty and not osinfo.IS_WINDOWS:
            from ..runner.pty_run import PtyRun
            self.run = PtyRun(python, plan, size=size, **kw)
        else:
            self.run = ScriptRun(python, plan, **kw)
        self.pty = pty and not osinfo.IS_WINDOWS

    def write(self, data: bytes) -> None:
        """Keystrokes from the terminal panel."""
        if self.pty:
            self.run.write(data)

    def resize(self, cols: int, rows: int) -> None:
        if self.pty:
            self.run.resize(cols, rows)

    def start(self) -> None:
        self.run.start()
        threading.Thread(target=lambda: self.finished.emit(self.run.wait()), daemon=True).start()

    def send(self, text: str, mask: bool = False) -> None:
        self.run.send_input(text, mask=mask)

    def end_input(self) -> None:
        self.run.close_input()

    def stop(self) -> None:
        threading.Thread(target=self.run.stop, daemon=True).start()

    @property
    def running(self) -> bool:
        return self.run.running


class ScanWorker(QThread):
    """Finds the tools in a folder in the background. Reads code only."""
    log = Signal(str)
    done = Signal(object)      # scan.ScanResult
    error = Signal(str)

    def __init__(self, folder: str, parent=None):
        super().__init__(parent)
        self.folder = folder
        self.cancel = threading.Event()

    def run(self) -> None:
        from ..scan import scan_folder
        try:
            self.done.emit(scan_folder(self.folder, log=self.log.emit, cancel=self.cancel))
        except Exception as e:
            self.error.emit(f"{type(e).__name__}: {e}")


class ExplainWorker(QThread):
    """Asks the configured AI to explain a crash."""
    done = Signal(str)
    error = Signal(str)

    def __init__(self, cfg, prompt_args: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.args = prompt_args

    def run(self) -> None:
        from .. import ai
        try:
            self.done.emit(ai.explain_crash(self.cfg, **self.args))
        except ai.AIError as e:
            self.error.emit(str(e))
        except Exception as e:
            self.error.emit(f"{type(e).__name__}: {e}")


class ToolInstallWorker(QThread):
    """Installs a missing system program with winget without freezing the window."""
    done = Signal(bool, str)

    def __init__(self, tool: str, parent=None):
        super().__init__(parent)
        self.tool = tool

    def run(self) -> None:
        from .. import toolhints
        ok, msg = toolhints.run_install(self.tool)
        self.done.emit(ok, msg)
