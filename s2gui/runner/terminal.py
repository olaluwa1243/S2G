"""Run a script in the user's real terminal app (the "Run in terminal" button).

Some tools need a real terminal: arrow keys, tab completion, full-screen menus
(curses, prompt_toolkit), interactive shells. S2G's own console talks to the
script through pipes, so for those we hand the exact same command (same
environment, same sandbox, same answers from the form) to a terminal window.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from .. import osinfo

# (binary, args that come before the command). Order = preference when nothing is configured.
TERMINALS: list[tuple[str, list[str]]] = [
    ("x-terminal-emulator", ["-e"]),   # Debian/Kali: whatever the user picked as default
    ("qterminal", ["-e"]),             # Kali's default
    ("gnome-terminal", ["--"]),
    ("konsole", ["-e"]),
    ("xfce4-terminal", ["-x"]),
    ("kitty", []),
    ("alacritty", ["-e"]),
    ("wezterm", ["start", "--"]),
    ("foot", []),
    ("tilix", ["-e"]),
    ("terminator", ["-x"]),
    ("lxterminal", ["-e"]),
    ("mate-terminal", ["-x"]),
    ("xterm", ["-e"]),
]
_ARGS = dict(TERMINALS)

# set by the terminal itself; the script should see the terminal's values, not S2G's
_TERMINAL_OWNED = {"TERM", "COLORTERM", "COLUMNS", "LINES", "TERM_PROGRAM", "TERM_PROGRAM_VERSION"}


def find_terminal() -> Optional[tuple[str, list[str]]]:
    """The terminal app to use: $TERMINAL if set, else the first one installed."""
    if osinfo.IS_WINDOWS:
        return (shutil.which("cmd.exe") or "cmd.exe"), ["/k"]
    pref = os.environ.get("TERMINAL", "").strip()
    if pref:
        parts = shlex.split(pref)
        exe = shutil.which(parts[0])
        if exe:
            name = Path(parts[0]).name
            return exe, parts[1:] or _ARGS.get(name, ["-e"])
    for name, args in TERMINALS:
        exe = shutil.which(name)
        if exe:
            return exe, args
    return None


def launcher_script(cmd: list[str], env: dict[str, str], cwd: Path, title: str,
                    cleanup: Optional[Path] = None) -> str:
    """A small bash script that runs `cmd` with exactly `env` and waits for Enter at the end.

    The environment is passed explicitly (env -i) because many terminal apps
    don't inherit it: gnome-terminal, for one, starts the window from a
    background server, not from us.
    """
    keep = {k: v for k, v in env.items() if k not in _TERMINAL_OWNED and "=" not in k}
    pairs = " ".join(shlex.quote(f"{k}={v}") for k, v in sorted(keep.items()))
    lines = [
        "#!/usr/bin/env bash",
        'rm -f -- "$0"  # holds your form values; gone as soon as it starts',
        f"printf '\\033]0;%s\\007' {shlex.quote('S2G: ' + title)}",
        f"cd {shlex.quote(str(cwd))} || exit 1",
        f"printf '\\033[2m▶ S2G running %s\\033[0m\\n\\n' {shlex.quote(title)}",
        f'env -i TERM="${{TERM:-xterm-256color}}" COLORTERM="${{COLORTERM:-}}" {pairs} '
        + " ".join(shlex.quote(c) for c in cmd),
        "code=$?",
    ]
    if cleanup:
        lines.append(f"rm -rf -- {shlex.quote(str(cleanup))}")
    lines += [
        'echo',
        'if [ "$code" -eq 0 ]; then printf "\\033[32m✔ Finished.\\033[0m"; '
        'else printf "\\033[31m✘ Exited with code %s.\\033[0m" "$code"; fi',
        'printf " Press Enter to close this window."',
        "read -r _",
    ]
    return "\n".join(lines) + "\n"


def launcher_batch(cmd: list[str], env: dict[str, str], cwd: Path, title: str,
                   cleanup: Optional[Path] = None) -> str:
    """The Windows version of launcher_script: a .cmd file that sets the environment, runs, and waits."""
    def q(s: str) -> str:
        return '"' + str(s).replace('"', '""') + '"'
    keep = {k: v for k, v in env.items() if k not in _TERMINAL_OWNED and "=" not in k and "\n" not in v}
    lines = ["@echo off", f"title S2G: {title}"]
    for k, v in sorted(keep.items()):
        lines.append('set "%s=%s"' % (k, v.replace(chr(34), "").replace("%", "%%")))
    lines += [f"cd /d {q(cwd)}", f"echo S2G running {title}", "echo.", " ".join(q(c) for c in cmd),
              "set CODE=%ERRORLEVEL%"]
    if cleanup:
        lines.append(f'rmdir /s /q {q(cleanup)}')
    lines += ["echo.", "if %CODE%==0 (echo Finished.) else (echo Exited with code %CODE%.)",
              "echo Press any key to close this window.", "pause >nul",
              '(goto) 2>nul & del "%~f0"']   # last line: the file holds your form values, so it deletes itself
    return "\r\n".join(lines) + "\r\n"


class NoTerminalError(RuntimeError):
    pass


def open_in_terminal(cmd: list[str], env: dict[str, str], cwd: Path, title: str,
                     cleanup: Optional[Path] = None) -> subprocess.Popen:
    """Start `cmd` in a new terminal window. Returns the terminal app's process."""
    term = find_terminal()
    if not term:
        raise NoTerminalError("No terminal app found. Install one (for example: sudo apt install qterminal) "
                              "or set the TERMINAL environment variable.")
    exe, args = term
    if osinfo.IS_WINDOWS:
        fd, path = tempfile.mkstemp(prefix="s2g-run-", suffix=".cmd")
        with os.fdopen(fd, "w", newline="") as f:
            f.write(launcher_batch(cmd, env, cwd, title, cleanup))
        return subprocess.Popen([exe, "/k", path], cwd=str(cwd), stdin=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10))
    folder = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    fd, path = tempfile.mkstemp(prefix="s2g-run-", suffix=".sh", dir=folder)
    with os.fdopen(fd, "w") as f:           # mkstemp: 0600, only you can read your form values
        f.write(launcher_script(cmd, env, cwd, title, cleanup))
    return subprocess.Popen([exe, *args, "bash", path], cwd=str(cwd), start_new_session=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
