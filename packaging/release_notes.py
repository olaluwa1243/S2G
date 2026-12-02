"""Print the CHANGELOG.md section for one version (used as the GitHub Release text).

    python packaging/release_notes.py 1.2.0
"""
import re
import sys
from pathlib import Path

version = sys.argv[1].lstrip("v")
text = (Path(__file__).resolve().parent.parent / "CHANGELOG.md").read_text()
m = re.search(rf"^## \[?v?{re.escape(version)}\]?[^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
notes = m.group(1).strip() if m else ""
install = """
---
**Linux:** download `S2G-{v}-x86_64.AppImage` below, then `chmod +x S2G-*.AppImage` and double-click it.
Already have S2G? It updates itself: ℹ️ About → 🔄 Check for updates.

**Windows (beta):** download `S2G-{v}-windows-x64-setup.exe` and run it (no admin needed), or unzip
`S2G-{v}-windows-x64.zip` and double-click `Start S2G.vbs`. Windows may show a blue "protected your PC" screen
because the installer isn't code-signed yet: click **More info → Run anyway**. There is no sandbox on Windows
yet, so only run tools you trust.""".format(v=version)
print((notes or f"S2G {version}") + "\n" + install)
