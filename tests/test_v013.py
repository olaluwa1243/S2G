"""v0.13: Run in terminal. Same command, env and sandbox, in the user's real terminal app."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from s2gui.runner import ScriptRun, build_plan
from s2gui.analyzer import analyze
from s2gui.runner import terminal as T

S = Path(__file__).parent / "samples"


def fake_bin(folder: Path, name: str, body: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(0o755)
    return p


def test_finds_preferred_then_installed(tmp_path, monkeypatch):
    bins = tmp_path / "bin"
    fake_bin(bins, "xterm", "")
    fake_bin(bins, "kitty", "")
    monkeypatch.setenv("PATH", str(bins))
    monkeypatch.delenv("TERMINAL", raising=False)
    exe, args = T.find_terminal()
    assert Path(exe).name == "kitty" and args == []  # kitty comes before xterm in the list
    monkeypatch.setenv("TERMINAL", "xterm")
    exe, args = T.find_terminal()
    assert Path(exe).name == "xterm" and args == ["-e"]
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert T.find_terminal() is None
    with pytest.raises(T.NoTerminalError):
        T.open_in_terminal(["true"], {}, tmp_path, "x")


def test_launcher_runs_with_exact_env_and_cleans_up(tmp_path, monkeypatch):
    """A fake 'xterm' that just runs what it's given, with Enter already pressed."""
    out = tmp_path / "out.txt"
    bins = tmp_path / "bin"
    fake_bin(bins, "xterm", f'shift; echo | "$@" > {out} 2>&1\n')
    monkeypatch.setenv("PATH", f"{bins}{os.pathsep}/usr/bin{os.pathsep}/bin")
    monkeypatch.setenv("TERMINAL", "xterm")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    work = tmp_path / "work dir"
    work.mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    env = {"PATH": os.environ["PATH"], "S2G_SECRET": "it's a \"value\" $HOME", "TERM": "dumb-from-s2g"}
    cmd = [sys.executable, "-c", "import os; print('cwd', os.getcwd()); print('val', os.environ['S2G_SECRET']);"
           "print('term', os.environ.get('TERM')); print('leak', os.environ.get('HOME'))"]
    T.open_in_terminal(cmd, env, work, "demo.py", cleanup=scratch).wait(10)
    text = out.read_text()
    assert f"cwd {work}" in text
    assert "val it's a \"value\" $HOME" in text          # quoted safely, not expanded
    assert "term dumb-from-s2g" not in text               # the terminal's own TERM wins
    assert "leak None" in text                            # only the env we passed
    assert "Finished." in text
    assert not scratch.exists()                           # sandbox scratch home removed
    assert not list(tmp_path.glob("s2g-run-*.sh"))        # the script deleted itself


def test_launcher_reports_exit_code(tmp_path):
    script = T.launcher_script(["sh", "-c", "exit 3"], {"PATH": os.environ["PATH"]}, tmp_path, "x")
    f = tmp_path / "s.sh"
    f.write_text(script)
    r = subprocess.run(["bash", str(f)], input="\n", capture_output=True, text=True, timeout=10)
    assert "Exited with code 3" in r.stdout


def test_terminal_command_matches_normal_run_minus_color_faking(tmp_path):
    script = S / "grouped_options.py"
    plan = build_plan(analyze(script), {"url": "http://x"})
    run = ScriptRun(sys.executable, plan)
    cmd, env = run.command()
    tcmd, tenv = run.command(terminal=True)
    assert cmd == tcmd and "--url" in cmd and "http://x" in cmd
    assert env.get("FORCE_COLOR") == "1" and "FORCE_COLOR" not in tenv
    assert tenv["PYTHONPATH"] == env["PYTHONPATH"]


# ---------------------------------------------------------------- GUI
PySide6 = pytest.importorskip("PySide6")


def test_gui_button_opens_terminal(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from s2gui.gui.window import MainWindow
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    calls = []
    monkeypatch.setattr(T, "open_in_terminal", lambda *a, **k: calls.append((a, k)))
    monkeypatch.setattr(T, "find_terminal", lambda: ("/usr/bin/qterminal", ["-e"]))
    w = MainWindow()
    w.show()
    w.open_script(str(S / "grouped_options.py"))
    w.script.form.editors["url"].set_value("http://target")
    assert w.script.term_btn.isEnabled()
    w.script.term_btn.click()
    end = time.time() + 120
    while time.time() < end and not w.runner.banner.isVisible():
        qapp.processEvents()
        time.sleep(0.02)
    assert len(calls) == 1
    cmd, env, cwd, title = calls[0][0]
    assert "http://target" in cmd and title == "grouped_options.py"
    assert "qterminal" in w.runner.banner.text()
    assert w.bridge is None or not w.bridge.running  # nothing ran inside S2G
    w.close()


def test_qt_chatter_muted_but_overridable(monkeypatch):
    import s2gui.gui as g
    assert "qt.qpa.wayland.textinput=false" in g.QUIET_QT and "qt.qpa.services=false" in g.QUIET_QT
    src = Path(g.__file__).read_text()
    assert 'os.environ.setdefault("QT_LOGGING_RULES", QUIET_QT)' in src
