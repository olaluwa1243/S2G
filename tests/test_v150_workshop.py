"""v1.5: Workshop mode."""
import pytest

from s2gui import workshop as ws


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    return tmp_path


@pytest.mark.parametrize("name", list(ws.TEMPLATES))
def test_every_template_analyzes_cleanly(name):
    filename, source = ws.TEMPLATES[name]
    rep = ws.analyze_text(source, filename)
    assert rep.can_run
    assert rep.inputs, name
    assert not any(h.kind == "warn" for h in ws.hints(rep, source)), name


def test_template_interfaces():
    kinds = {n: ws.analyze_text(s, f).interface for n, (f, s) in ws.TEMPLATES.items()}
    assert kinds["Simple options (argparse)"] == "argparse"
    assert kinds["click"] == "click"
    assert kinds["typer"] == "typer"
    assert kinds["Questions (input)"] == "input"


def test_hints_syntax_error_and_empty_form():
    bad = "def f(:\n"
    rep = ws.analyze_text(bad, "x.py")
    assert any(h.kind == "warn" for h in ws.hints(rep, bad))
    src = "print('hi')\n"
    rep = ws.analyze_text(src, "x.py")
    assert any("no options" in h.text.lower() or "form" in h.text.lower() for h in ws.hints(rep, src))


def test_hint_missing_help():
    src = "import argparse\np=argparse.ArgumentParser()\np.add_argument('--name')\np.parse_args()\n"
    rep = ws.analyze_text(src, "x.py")
    assert any("help" in h.text.lower() for h in ws.hints(rep, src))


def test_new_script_path_never_overwrites(home):
    a = ws.new_script_path("hello.py")
    a.write_text("x")
    b = ws.new_script_path("hello.py")
    assert a != b and b.name == "hello-2.py"


def test_cheat_sheet_has_rows():
    assert len(ws.CHEAT_SHEET) >= 6


def test_page_live_preview(home, qtbot=None):
    from PySide6.QtWidgets import QApplication
    from s2gui.gui.workshop import WorkshopPage
    app = QApplication.instance() or QApplication([])
    page = WorkshopPage()
    page.new_from_template("Simple options (argparse)")
    n1 = len(page.report.inputs)
    assert n1 >= 1 and page.path.exists() and page.try_btn.isEnabled()
    page.editor.setPlainText(page.editor.toPlainText()
                             + "\nparser.add_argument('--extra-thing', help='more')\n")
    page.refresh()
    assert len(page.report.inputs) >= n1
    page.editor.setPlainText("def f(:\n")
    page.refresh()
    assert not page.try_btn.isEnabled()
    emitted = []
    page.try_it.connect(emitted.append)
    page.editor.setPlainText(ws.TEMPLATES[ws.DEFAULT_TEMPLATE][1])
    page.refresh()
    page.try_btn.click()
    assert emitted and emitted[0] == str(page.path)


def test_window_has_workshop(home):
    from PySide6.QtWidgets import QApplication
    from s2gui.gui.window import MainWindow
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w.open_workshop()
    assert w.stack.currentWidget() is w.workshop
    w.workshop.home_btn.click()
    assert w.stack.currentWidget() is w.home
