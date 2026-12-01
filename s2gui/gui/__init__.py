"""S2G desktop app.

    s2g gui                 open the window
    s2g gui script.py       open straight into a script
    s2g install-launcher    add S2G to the app menu + right-click "Open with" for .py files
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


# Harmless Qt chatter on some desktops (Wayland focus changes, the portal app-ID handshake).
# Only these two categories: real problems still print. Your own QT_LOGGING_RULES wins.
QUIET_QT = "qt.qpa.wayland.textinput=false;qt.qpa.services=false"


def main(argv: list[str] | None = None) -> int:
    os.environ.setdefault("QT_LOGGING_RULES", QUIET_QT)
    import faulthandler
    if sys.stderr is not None:
        faulthandler.enable()  # a native crash prints where it happened instead of just "bus error"
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("The S2G window needs PySide6. Install it with:\n    pip install -e \".[gui]\"")
        return 1
    from .window import MainWindow

    argv = sys.argv[1:] if argv is None else argv
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("S2G")
    app.setDesktopFileName("s2g")  # lets the taskbar match the window to the launcher's icon
    from PySide6.QtGui import QIcon
    from . import theme
    theme.apply(app)
    theme.follow_system(app)
    app.setWindowIcon(QIcon(str(ICON)))
    win = MainWindow()
    win.show()
    if not os.environ.get("S2G_NO_WELCOME"):
        # after the main loop is running and the window is mapped: a modal dialog opened before
        # that can take Qt's Wayland backend down (bus error) on some desktops
        from PySide6.QtCore import QTimer
        from .dialogs import first_run, should_show_about, should_welcome
        if should_welcome() or should_show_about():
            QTimer.singleShot(400, lambda: first_run(win))
    if not os.environ.get("S2G_NO_UPDATE_CHECK"):
        from PySide6.QtCore import QTimer
        QTimer.singleShot(2500, win.home.check_updates_quietly)
    from ..intake import looks_like_link
    files = [a for a in argv if a.endswith((".py", ".pyw")) and Path(a).exists()]
    links = [a for a in argv if not Path(a).exists() and looks_like_link(a)]
    if files:
        win.open_script(files[0])
    elif links:
        win.home.link.setText(links[0])
        win.fetch_link(links[0])
    return app.exec()


ICON = Path(__file__).resolve().parent.parent / "assets" / "s2g.svg"

DESKTOP = """[Desktop Entry]
Type=Application
Name=S2G
GenericName=Run Python tools
Comment=Run any Python tool without the terminal
Exec={exec_line} %f
Icon=s2g
Terminal=false
StartupWMClass=s2g
Categories=Development;Utility;
MimeType=text/x-python;text/x-python3;text/x-script.python;
"""


def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def _quote(arg: str) -> str:
    """Quote one Exec= argument the way the desktop-entry spec wants."""
    if not any(c in arg for c in ' \t\n"\'\\><~|&;$*?#()`'):
        return arg
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$") + '"'


def launch_command() -> list[str]:
    """How the menu entry should start S2G, wherever it was installed from.

    AppImage: the .AppImage file itself (sys.executable lives in a temporary mount
    that changes every launch). Otherwise this Python, so pipx, a venv or a dev
    checkout all keep working without needing anything on PATH.
    """
    appimage = os.environ.get("APPIMAGE")
    if appimage and Path(appimage).is_file():
        return [appimage, "gui"]
    return [sys.executable, "-m", "s2gui", "gui"]


def launcher_paths() -> tuple[Path, list[Path]]:
    data = _data_home()
    icons = [data / "icons/hicolor/scalable/apps/s2g.svg"]
    return data / "applications" / "s2g.desktop", icons


def install_launcher() -> Path:
    desktop, icons = launcher_paths()
    desktop.parent.mkdir(parents=True, exist_ok=True)
    for i in icons:
        i.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ICON, i)
    desktop.write_text(DESKTOP.format(exec_line=" ".join(_quote(a) for a in launch_command())))
    desktop.chmod(0o755)
    _refresh(desktop.parent, icons)
    return desktop


def remove_launcher() -> list[Path]:
    desktop, icons = launcher_paths()
    gone = []
    for f in [desktop, *icons]:
        if f.exists():
            f.unlink()
            gone.append(f)
    _refresh(desktop.parent, icons)
    return gone


def _refresh(apps: Path, icons: list[Path]) -> None:
    if shutil.which("update-desktop-database") and apps.exists():
        subprocess.run(["update-desktop-database", str(apps)], capture_output=True)
    theme = icons[0].parents[2]  # .../icons/hicolor
    if shutil.which("gtk-update-icon-cache") and theme.exists():
        subprocess.run(["gtk-update-icon-cache", "-q", "-t", "-f", str(theme)], capture_output=True)
