# S2G: Script to GUI

Run any Python tool without the terminal.

**Status:** Phase 1 done ✅ (analyzer engine). Next: Phase 2 (env builder + runner).

## What Phase 1 does

Give it a Python script, get back a **health report**:

| Part | What it finds |
|---|---|
| **Form fields** | argparse, click, typer, `sys.argv`, `input()` / `getpass()` prompts, editable `ALL_CAPS` settings. Each becomes a widget: text, number, checkbox, dropdown, file, folder, password |
| **Dependencies** | pip packages (with import-name fixes like `cv2` → `opencv-python`), `requirements.txt`, system tools pip can't install (ffmpeg, tesseract...) |
| **Bugs** | syntax errors, Python 2 code, undefined names, Windows-only code, hardcoded paths, `input()` used as a number, minimum Python version |
| **Security** | deleting files, running commands, hidden/encoded code, SSH keys, browser data, crypto wallets, startup-file persistence, data sent to webhooks, keyloggers, typosquatted packages |

Outputs: `can_run` (yes/no), `risk_level` (low / medium / high / critical).

## Quick start

```bash
cd s2g
uv venv && source .venv/bin/activate      # or: python3 -m venv .venv
uv pip install -e ".[dev]"                # or: pip install -e ".[dev]"

# readable report
python -m s2gui.analyzer tests/samples/clean_argparse.py

# JSON (what the GUI will consume)
python -m s2gui.analyzer tests/samples/sketchy.py --json

# tests
pytest
```

## Use it from code

```python
from s2gui.analyzer import analyze

r = analyze("some_script.py")
r.can_run        # False if it can't run as-is
r.risk_level     # "low" | "medium" | "high" | "critical"
r.inputs         # list of InputField -> build the form from these
r.pip_packages   # what the env builder installs
r.system_tools   # what to tell the user to install
r.bugs, r.security
r.to_dict()      # JSON-ready
```

## Layout

```
s2gui/
  analyzer/
    __init__.py   analyze() entry point
    report.py     Report / InputField / Finding / Dependency data model
    inputs.py     form detection
    deps.py       packages, system tools, typosquat check
    bugs.py       syntax, py2, pyflakes, Linux traps, min Python
    security.py   risk scan
    astutil.py    shared AST helpers
tests/
  samples/        clean, interactive, buggy, sketchy, python2, click, messy
  test_analyzer.py
```

## Known limits (by design, for now)

- Static scan only. Obfuscated malware can hide from it. The real protection is the sandbox in Phase 5.
- Single files. Multi-file repos and entry-point discovery come with GitHub intake (Phase 4).
- Typosquat check uses a built-in list of popular packages. Live OSV vulnerability lookups come in Phase 2 at install time.
- Catches broken code, not wrong logic.

## Roadmap

1. ~~Phase 1: Analyzer~~ ✅
2. Phase 2: Env builder (`uv` venvs) + Runner (subprocess, live output, `input()` piping)
3. Phase 3: Basic PySide6 GUI → **v0**
4. Phase 4: GitHub intake
5. Phase 5: Sandbox (bubblewrap + permissions)
6. Phase 6: Folder scan, AI crash translator, saved apps
