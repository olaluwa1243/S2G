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


def main(argv: list[str] | None = None) -> int:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("The S2G window needs PySide6. Install it with:\n    pip install -e \".[gui]\"")
        return 1
    from .window import MainWindow

    argv = sys.argv[1:] if argv is None else argv
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("S2G")
    app.setStyle("Fusion")
    win = MainWindow()
    win.show()
    from ..intake import looks_like_link
    files = [a for a in argv if a.endswith((".py", ".pyw")) and Path(a).exists()]
    links = [a for a in argv if not Path(a).exists() and looks_like_link(a)]
    if files:
        win.open_script(files[0])
    elif links:
        win.home.link.setText(links[0])
        win.fetch_link(links[0])
    return app.exec()


DESKTOP = """[Desktop Entry]
Type=Application
Name=S2G
GenericName=Run Python tools
Comment=Run any Python tool without the terminal
Exec={exe} -m s2gui gui %f
Icon=utilities-terminal
Terminal=false
Categories=Development;Utility;
MimeType=text/x-python;text/x-python3;text/x-script.python;
"""


def install_launcher() -> Path:
    apps = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    f = apps / "s2g.desktop"
    f.write_text(DESKTOP.format(exe=sys.executable))
    f.chmod(0o755)
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(apps)], capture_output=True)
    return f
