"""v0.15: 📖 Help & manual. The script's own --help, its man page, or a manual S2G writes."""
import os
import sys
import textwrap
import time

import pytest

from s2gui.analyzer import analyze
from s2gui.runner import ScriptRun
from s2gui.runner import manual

TOOL = """
    import argparse
    p = argparse.ArgumentParser(description="Scans things for fun.")
    p.add_argument("target", help="what to scan")
    g = p.add_argument_group("Output")
    g.add_argument("--out", help="where to save the report")
    g.add_argument("--json", action="store_true", help="save it as JSON")
    p.add_argument("--threads", type=int, default=4, help="how many at once")
    args = p.parse_args()
    print("scanning", args.target)
"""

MAN_FOR_TOOL = """.TH SCANNY 1
.SH NAME
scanny \\- scans things
.SH OPTIONS
.TP
.B \\-\\-out
where to save
.TP
.B \\-\\-json
json please
.TP
.B \\-\\-threads
how many
"""


def script(tmp_path, code, name="scanny.py"):
    p = tmp_path / name
    p.write_text(textwrap.dedent(code))
    return p


def fake_man(tmp_path, monkeypatch, pages):
    """A `man` on PATH that prints canned pages: {name or file path: text}."""
    d = tmp_path / "fakebin"
    d.mkdir(exist_ok=True)
    db = tmp_path / "pages"
    db.mkdir(exist_ok=True)
    for i, (key, text) in enumerate(pages.items()):
        (db / f"{i}.key").write_text(key)
        (db / f"{i}.txt").write_text(text)
    (d / "man").write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import sys, pathlib
        args = [a for a in sys.argv[1:] if a != "-l"]
        db = pathlib.Path({str(db)!r})
        for k in db.glob("*.key"):
            if k.read_text() == args[-1]:
                sys.stdout.write(k.with_suffix(".txt").read_text()); sys.exit(0)
        sys.stderr.write("No manual entry for " + args[-1] + "\\n"); sys.exit(16)
    """))
    (d / "man").chmod(0o755)
    monkeypatch.setenv("PATH", f"{d}{os.pathsep}{os.environ['PATH']}")


# ---------------------------------------------------------------- --help
def test_help_plan_runs_without_required_fields(tmp_path):
    p = script(tmp_path, TOOL)
    r = analyze(p)
    assert manual.has_help(r)
    plan = manual.help_plan(r)                     # "target" is required, but --help doesn't need it
    assert plan.args == ["--help"] and plan.preview.endswith("--help")
    out = []
    run = ScriptRun(sys.executable, plan, on_output=lambda t, s: out.append(t), timeout=30)
    run.start()
    res = run.wait()
    text = "".join(out)
    assert res.success and "Scans things for fun." in text and "--threads" in text


def test_no_help_for_question_scripts(tmp_path):
    p = script(tmp_path, "name = input('Your name? ')\nprint('hi', name)\n", "ask.py")
    assert not manual.has_help(analyze(p))


# ---------------------------------------------------------------- man pages
def test_names():
    from s2gui.analyzer.report import Report
    assert manual.names(Report(script="/x/sqlmap.py")) == ["sqlmap"]
    assert manual.names(Report(script="/x/sherlock/__main__.py")) == ["sherlock"]


def test_installed_man_page_found(tmp_path, monkeypatch):
    fake_man(tmp_path, monkeypatch, {"scanny": "SCANNY(1)\n  --out FILE\n  --json\n  --threads N\n"})
    page = manual.find_man(analyze(script(tmp_path, TOOL)))
    assert page and page.title == "scanny(1)" and "installed" in page.where and "--json" in page.text


def test_same_name_page_for_another_tool_is_ignored(tmp_path, monkeypatch):
    # a script called test.py must not show the manual of /usr/bin/test
    fake_man(tmp_path, monkeypatch, {"scanny": "TEST(1)\n  -e FILE exists\n  -z STRING empty\n"})
    assert manual.find_man(analyze(script(tmp_path, TOOL))) is None


def test_project_man_page_wins(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    (proj / "man").mkdir(parents=True)
    page_file = proj / "man" / "scanny.1"
    page_file.write_text(MAN_FOR_TOOL)
    p = script(proj, TOOL)
    fake_man(tmp_path, monkeypatch, {str(page_file): "SCANNY(1)\n --out\n --json\n --threads\n"})
    assert manual.project_pages(analyze(p)) == [page_file]
    page = manual.find_man(analyze(p))
    assert page and "project" in page.where and "man/scanny.1" in page.where


def test_overstrike_cleaned():
    assert manual._clean("B\bBO\bOL\bLD\bD _\bu") == "BOLD u"


def test_no_man_program_is_fine(tmp_path, monkeypatch):
    monkeypatch.setattr(manual.shutil, "which", lambda name: None)
    assert manual.render_man("ls") == ""
    assert manual.find_man(analyze(script(tmp_path, TOOL))) is None


# ---------------------------------------------------------------- generated manual
def test_generated_manual(tmp_path):
    html = manual.generated_manual(analyze(script(tmp_path, TOOL)))
    assert "SYNOPSIS" in html and "scanny &lt;" in html and "[OPTIONS]" in html
    assert "OUTPUT" in html and "--out" in html and "where to save the report" in html
    assert "default: 4" in html and "required" in html


def test_generated_manual_for_question_script(tmp_path):
    html = manual.generated_manual(analyze(script(tmp_path, "n = input('Your name? ')\n", "ask.py")))
    assert "QUESTIONS IT ASKS" in html


# ---------------------------------------------------------------- GUI
def _pump(qapp, cond, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_gui_help_window(qapp, tmp_path, monkeypatch):
    from s2gui.gui.window import MainWindow
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    fake_man(tmp_path, monkeypatch, {})                    # no man page -> S2G writes one
    p = script(tmp_path, TOOL)
    w = MainWindow()
    w.show()
    w.open_script(str(p))
    w.script.help_btn.click()
    d = w.help_dialog
    assert _pump(qapp, lambda: "Scans things for fun." in d.help_view.toPlainText(), 120)
    assert "\x1b" not in d.help_view.toPlainText()
    assert _pump(qapp, lambda: "by S2G" in d.tabs.tabText(1), 20)
    assert "where to save the report" in d.man_view.toPlainText()
    d.find.setText("threads")
    assert d.find_next() and d.help_view.textCursor().selectedText() == "threads"
    d.find.setText("zzznope")
    assert not d.find_next() and d.status.text() == "Not found"
    w.script.help_btn.click()                              # second click reuses the same window
    assert w.help_dialog is d
    d.close()
    w.close()


def test_gui_help_shows_real_man_page(qapp, tmp_path, monkeypatch):
    from s2gui.gui.window import MainWindow
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    fake_man(tmp_path, monkeypatch, {"scanny": "SCANNY(1)\n  --out FILE\n  --json\n  --threads N\n"})
    w = MainWindow()
    w.show()
    w.open_script(str(script(tmp_path, TOOL)))
    w.script.help_btn.click()
    d = w.help_dialog
    assert _pump(qapp, lambda: "man scanny(1)" in d.tabs.tabText(1), 20)
    assert "installed on your system" in d.man_view.toPlainText()
    d.close()
    w.close()


def test_gui_question_script_opens_on_manual(qapp, tmp_path, monkeypatch):
    from s2gui.gui.window import MainWindow
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    w = MainWindow()
    w.show()
    w.open_script(str(script(tmp_path, "n = input('Your name? ')\nprint(n)\n", "ask.py")))
    w.script.help_btn.click()
    d = w.help_dialog
    assert d.tabs.currentWidget() is d.man_view and "doesn't have a --help" in d.help_view.toPlainText()
    d.close()
    w.close()
