"""v0.14: the built-in terminal. Scripts run in a real pseudo-terminal inside S2G."""
import sys
import time
import textwrap
from pathlib import Path

import pytest

from s2gui.analyzer import analyze, analyze_source
from s2gui.runner import build_plan
from s2gui.runner.pty_run import PtyRun, traceback_tail

pytest.importorskip("pyte")


def script(tmp_path, code, name="s.py"):
    p = tmp_path / name
    p.write_text(textwrap.dedent(code))
    return p


def run_pty(path, keys=(), size=(80, 24), values=None):
    out = []
    r = PtyRun(sys.executable, build_plan(analyze(path), values or {}), on_output=lambda t, s: out.append(t),
               size=size, timeout=30)
    r.start()
    for wait_for, k in keys:
        end = time.time() + 10
        while wait_for not in "".join(out) and time.time() < end:
            time.sleep(0.02)
        r.write(k)
    res = r.wait()
    return res, "".join(out)


# ---------------------------------------------------------------- runner
def test_script_sees_a_real_terminal(tmp_path):
    p = script(tmp_path, """
        import sys, shutil
        print("tty", sys.stdin.isatty(), sys.stdout.isatty(), shutil.get_terminal_size())
    """)
    res, out = run_pty(p, size=(120, 40))
    assert "tty True True" in out and "columns=120, lines=40" in out
    assert res.exit_code == 0


def test_typing_and_hidden_password(tmp_path):
    p = script(tmp_path, """
        import getpass
        n = input("name? ")
        pw = getpass.getpass("pw? ")
        print("got", n, len(pw))
    """)
    res, out = run_pty(p, keys=[("name?", "sosa\r"), ("pw?", "hunter2\r")])
    assert "got sosa 7" in out
    assert "hunter2" not in out  # the terminal doesn't echo passwords


def test_form_answers_still_typed_for_you(tmp_path):
    p = script(tmp_path, """
        name = input("Your name: ")
        print("hi", name)
    """)
    plan_vals = {f.name: "Ada" for f in analyze(p).inputs}
    res, out = run_pty(p, values=plan_vals)
    assert "hi Ada" in out


def test_crash_is_still_explained(tmp_path):
    p = script(tmp_path, """
        print("start")
        {}["missing"]
    """)
    res, out = run_pty(p)
    assert res.exit_code == 1 and res.crash is not None
    assert "KeyError" in (res.crash.kind if hasattr(res.crash, "kind") else str(res.crash))


def test_ctrl_c_reaches_the_script(tmp_path):
    p = script(tmp_path, """
        import time
        try:
            print("ready", flush=True)
            time.sleep(30)
        except KeyboardInterrupt:
            print("caught ctrl+c")
    """)
    res, out = run_pty(p, keys=[("ready", b"\x03")])
    assert "caught ctrl+c" in out and res.seconds < 10


def test_resize_reaches_the_script(tmp_path):
    p = script(tmp_path, """
        import signal, shutil, time
        signal.signal(signal.SIGWINCH, lambda *a: print("now", shutil.get_terminal_size().columns, flush=True))
        print("ready", flush=True)
        time.sleep(3)
    """)
    out = []
    r = PtyRun(sys.executable, build_plan(analyze(p), {}), on_output=lambda t, s: out.append(t), size=(80, 24))
    r.start()
    end = time.time() + 10
    while "ready" not in "".join(out) and time.time() < end:
        time.sleep(0.02)
    r.resize(132, 30)
    end = time.time() + 5
    while "now 132" not in "".join(out) and time.time() < end:
        time.sleep(0.02)
    r.stop(grace=0.5)
    r.wait()
    assert "now 132" in "".join(out)


def test_stop_button(tmp_path):
    p = script(tmp_path, "import time\nprint('ready', flush=True)\ntime.sleep(60)\n")
    out = []
    r = PtyRun(sys.executable, build_plan(analyze(p), {}), on_output=lambda t, s: out.append(t))
    r.start()
    time.sleep(0.5)
    r.stop(grace=0.5)
    res = r.wait()
    assert res.stopped_by_user and res.seconds < 10


def test_traceback_tail():
    assert traceback_tail("hi\nTraceback (most recent call last):\n  x\nValueError: no") .startswith("Traceback")
    assert traceback_tail("all good") == ""


# ---------------------------------------------------------------- detection
@pytest.mark.parametrize("code,why", [
    ("import curses\ncurses.wrapper(print)", "curses"),
    ("from prompt_toolkit import prompt\nprompt('> ')", "prompt_toolkit"),
    ("import questionary\nquestionary.select('x', choices=['a']).ask()", "questionary"),
    ("import cmd\nclass S(cmd.Cmd):\n    pass\nS().cmdloop()", "cmd"),
    ("import code\ncode.interact()", "Python shell"),
    ("import tty, sys\ntty.setraw(sys.stdin)", "tty raw"),
])
def test_needs_terminal(code, why):
    r = analyze_source(code)
    assert r.interactive and any(why in w for w in r.interactive)


def test_normal_tools_stay_in_the_normal_view():
    r = analyze_source("import argparse\np = argparse.ArgumentParser()\np.add_argument('x')\np.parse_args()")
    assert r.interactive == []
    assert analyze_source("name = input('name? ')\nprint(name)").interactive == []


# ---------------------------------------------------------------- the panel
PySide6 = pytest.importorskip("PySide6")


def test_keys_become_terminal_bytes():
    from PySide6.QtCore import Qt
    from s2gui.gui.terminal_view import key_bytes
    M = Qt.KeyboardModifier
    assert key_bytes(Qt.Key.Key_Up, M.NoModifier, "", False) == b"\x1b[A"
    assert key_bytes(Qt.Key.Key_Up, M.NoModifier, "", True) == b"\x1bOA"   # app cursor mode (curses)
    assert key_bytes(Qt.Key.Key_C, M.ControlModifier, "\x03", False) == b"\x03"
    assert key_bytes(Qt.Key.Key_Tab, M.NoModifier, "\t", False) == b"\t"
    assert key_bytes(Qt.Key.Key_Return, M.NoModifier, "\r", False) == b"\r"
    assert key_bytes(Qt.Key.Key_Backspace, M.NoModifier, "", False) == b"\x7f"
    assert key_bytes(Qt.Key.Key_X, M.AltModifier, "x", False) == b"\x1bx"
    assert key_bytes(Qt.Key.Key_E, M.NoModifier, "é", False) == "é".encode()


def test_shrinking_keeps_prompt_and_last_lines():
    import pyte
    from s2gui.gui.terminal_view import _Screen
    s = _Screen(40, 10, lambda d: None)
    st = pyte.Stream(s)
    st.feed("pick> sher")
    s.resize(6, 40)
    assert s.display[0].startswith("pick> sher")      # prompt at the top survives
    s = _Screen(40, 10, lambda d: None)
    st = pyte.Stream(s)
    st.feed("\x1b[1;8r" + "\r\n".join(f"line{i}" for i in range(10)))  # app set a scroll region
    s.resize(6, 40)
    assert s.display[-1].startswith("line9")          # the newest line survives
    assert len(s.history.top) == 4                    # the rest went to scrollback


def test_screen_answers_cursor_queries(qapp):
    from s2gui.gui.terminal_view import TerminalView
    t = TerminalView()
    t.live = True
    sent = []
    t.typed.connect(sent.append)
    t.feed("abc\x1b[6n")  # "where's the cursor?" (prompt_toolkit asks this)
    assert sent and sent[0].startswith(b"\x1b[1;4R")


def _pump(qapp, cond, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_gui_cmd_shell_end_to_end(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox
    from s2gui.gui.window import MainWindow
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Yes)
    p = script(tmp_path, """
        import cmd
        class Shell(cmd.Cmd):
            prompt = "s2g> "
            def do_hello(self, arg): print("hey", arg or "you")
            def do_exit(self, arg): return True
        Shell().cmdloop()
    """, "shell.py")
    w = MainWindow()
    w.resize(1000, 700)
    w.show()
    w.open_script(str(p))
    assert w.script.pty_box.isChecked()                       # switched on by itself
    assert "Interactive" in w.script.report_view.toPlainText()
    w.script.run_btn.click()
    t = w.runner.term
    assert _pump(qapp, lambda: "s2g>" in t.plain_text(), 120)
    assert w.runner.input_row.isHidden()                      # no answer box: you type in the terminal
    QTest.keyClicks(t, "hell")
    QTest.keyClick(t, Qt.Key.Key_Tab)
    _pump(qapp, lambda: "hello" in t.plain_text(), 5)
    QTest.keyClicks(t, " Sosa")
    QTest.keyClick(t, Qt.Key.Key_Return)
    assert _pump(qapp, lambda: "hey Sosa" in t.plain_text(), 10)
    QTest.keyClick(t, Qt.Key.Key_Up)                          # history
    assert _pump(qapp, lambda: t.plain_text().rstrip().endswith("s2g> hello Sosa"), 10)
    QTest.keyClick(t, Qt.Key.Key_U, Qt.KeyboardModifier.ControlModifier)   # clear line
    QTest.keyClicks(t, "exit")
    QTest.keyClick(t, Qt.Key.Key_Return)
    assert _pump(qapp, lambda: w.runner.banner.isVisible(), 20)
    assert "Finished" in w.runner.banner.text()
    assert "hey Sosa" in w.runner.script_text()               # Copy/Save output still work
    w.close()


def test_gui_box_off_uses_normal_view(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from s2gui.gui.window import MainWindow
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Yes)
    p = script(tmp_path, "import sys\nprint('tty', sys.stdout.isatty())\n", "plain.py")
    w = MainWindow()
    w.show()
    w.open_script(str(p))
    assert not w.script.pty_box.isChecked()
    w.script.run_btn.click()
    assert _pump(qapp, lambda: w.runner.banner.isVisible(), 120)
    assert "tty False" in w.runner.script_text() and w.runner.term.isHidden()
    w.script.pty_box.setChecked(True)
    w.start_run()
    assert _pump(qapp, lambda: w.runner.banner.isVisible() and "tty" in w.runner.script_text(), 120)
    assert "tty True" in w.runner.script_text() and w.runner.term.isVisible()
    w.close()
