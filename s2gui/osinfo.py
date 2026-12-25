"""Where S2G is running, and the few places Windows and Linux differ.

Everything platform specific goes through here so the rest of the code stays the
same on both. Functions read IS_WINDOWS at call time, so tests can fake it.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"


def venv_python(env: Path) -> Path:
    """The interpreter inside a virtual environment."""
    return Path(env) / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")


def data_home() -> Path:
    """Where S2G keeps its environments, apps and settings."""
    if IS_WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def group_kwargs() -> dict:
    """Popen options that put a script in its own process group, so Stop can end it and its children."""
    if IS_WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {"start_new_session": True}


def hide_console_kwargs() -> dict:
    """Popen options that stop a black console window flashing up on Windows."""
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if IS_WINDOWS else {}


def process_group(pid: int):
    """Remember a script's process group now: once it exits the pid no longer says."""
    if IS_WINDOWS:
        return None
    try:
        return os.getpgid(pid)
    except (ProcessLookupError, PermissionError):
        return None


def kill_tree(pid: int, force: bool = False, pgid=None) -> None:
    """End a process and everything it started. Linux: Ctrl+C, or SIGKILL when forced.
    Windows has no polite version for a windowless child, so it always means taskkill /F."""
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, **hide_console_kwargs())
        return
    import signal
    try:
        os.killpg(pgid if pgid is not None else os.getpgid(pid), signal.SIGKILL if force else signal.SIGINT)
    except (ProcessLookupError, PermissionError):
        pass


def cli_python() -> str:
    """The interpreter for running S2G's command line from the window: console flavour, so its
    output can be read (pythonw has none)."""
    exe = Path(sys.executable)
    if IS_WINDOWS and exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return sys.executable


def gui_python() -> str:
    """The interpreter to start S2G's window with (no console on Windows)."""
    exe = Path(sys.executable)
    if IS_WINDOWS and exe.name.lower() == "python.exe" and (exe.parent / "pythonw.exe").exists():
        return str(exe.parent / "pythonw.exe")
    return sys.executable
