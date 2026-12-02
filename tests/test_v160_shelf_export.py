"""v1.6: Tool shelf and save-as-any-type."""
import json

import pytest

from s2gui import shelf
from s2gui.runner import export


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    return tmp_path


def test_bundled_shelf_is_sane():
    tools = shelf.parse(shelf.BUNDLED.read_text())
    assert len(tools) >= 15
    assert len({t.name for t in tools}) == len(tools)
    assert all(t.repo.startswith("https://github.com/") and t.about for t in tools)


def test_parse_skips_bad_entries():
    text = json.dumps({"tools": [
        {"name": "ok", "repo": "https://github.com/a/b", "about": "x"},
        {"name": "evil", "repo": "https://evil.example/a/b"},
        {"name": "", "repo": "https://github.com/a/c"},
        "junk"]})
    assert [t.name for t in shelf.parse(text)] == ["ok"]


def test_search_and_categories():
    tools = shelf.load()
    assert "Web" in shelf.categories(tools)
    assert [t.name for t in shelf.search(tools, "sqlmap")] == ["sqlmap"]
    assert all(t.category == "Recon" for t in shelf.search(tools, "", "Recon"))


def test_refresh_keeps_old_on_bad_data(home):
    good = json.dumps({"tools": [{"name": "t1", "repo": "https://github.com/a/b", "about": "x"}]})
    assert shelf.refresh(lambda u: good) == 1
    assert [t.name for t in shelf.load()] == ["t1"]
    with pytest.raises(ValueError):
        shelf.refresh(lambda u: json.dumps({"tools": []}))
    assert [t.name for t in shelf.load()] == ["t1"]


def test_export_formats():
    text = "name  port\nweb   80\nssh   22\n"
    meta = {"tool": "scan", "seconds": 1.5, "exit_code": 0}
    assert export.render(text, "txt").startswith("name")
    assert "```text" in export.render(text, "md", meta) and "**Tool:** scan" in export.render(text, "md", meta)
    h = export.render("<b>x</b>", "html", meta)
    assert "&lt;b&gt;" in h and "<b>x</b>" not in h
    j = json.loads(export.render(text, "json", meta))
    assert j["tool"] == "scan" and j["lines"][1] == "web   80"
    assert export.render(text, "csv").splitlines()[1] == "web,80"
    assert export.render("a\nb\n", "csv").splitlines()[0] == "line,text"


def test_export_names_and_save(tmp_path):
    assert export.format_from_filter("JSON (*.json)", "/x/y") == "json"
    assert export.format_from_filter("", "/x/y.csv") == "csv"
    assert export.with_extension("/x/y", "md") == "/x/y.md"
    assert export.default_name("my tool", "json").endswith(".json")
    out = export.save(str(tmp_path / "r"), "hi", "html", {"tool": "t"})
    assert out.endswith(".html") and "hi" in open(out).read()


def test_gui_save_and_autosave(home, tmp_path):
    from PySide6.QtWidgets import QApplication
    from s2gui.gui import store
    from s2gui.gui.run_view import RunView
    app = QApplication.instance() or QApplication([])
    rv = RunView()
    rv.script_name = "scan"
    rv.transcript.append("a  1\nb  2\n")
    out = rv.save_output(str(tmp_path / "o.json"), "json")
    assert json.loads(open(out).read())["tool"] == "scan"
    store.set_setting("autosave_dir", str(tmp_path / "auto"))
    store.set_setting("save_fmt", "md")
    rv.auto_chk.blockSignals(True)
    rv.auto_chk.setChecked(True)
    p = rv.autosave()
    assert p and p.endswith(".md") and (tmp_path / "auto").exists()


def test_window_opens_shelf_and_adds(home):
    from PySide6.QtWidgets import QApplication
    from s2gui.gui.window import MainWindow
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    got = []
    w.fetch_link = got.append
    d = w.open_shelf()
    assert len(d.rows) >= 15
    d.add_tool.connect(got.append)
    d.rows[0][1].click()
    assert got and got[0].startswith("https://github.com/")


def test_crash_explains_missing_gpu_and_libraries():
    from s2gui.runner import crash
    tb = ("Traceback (most recent call last):\n  File \"x.py\", line 3, in <module>\n"
          "pynvml.NVMLError_LibraryNotFound: NVML Shared Library Not Found\n")
    c = crash.parse_traceback(tb, "x.py")
    assert "NVIDIA" in c.explanation and c.line == 3
    e, _ = crash.explain("OSError", "libfoo.so.1: cannot open shared object file: No such file or directory")
    assert "libfoo.so.1" in e


def test_collection_repo_is_scanned_as_many_tools(tmp_path):
    from s2gui import scan
    root = tmp_path / "scripts"
    for i in range(7):
        d = root / f"Tool {i}"
        d.mkdir(parents=True)
        (d / "main.py").write_text("import argparse\np=argparse.ArgumentParser()\np.add_argument('--x')\np.parse_args()\n")
    (root / "requirements.txt").write_text("requests\n")
    assert scan.looks_like_collection(root)
    res = scan.scan_folder(root)
    assert len(res.tools) >= 7 and sum(t.ready for t in res.tools) >= 7


def test_real_project_is_still_one_tool(tmp_path):
    from s2gui import scan
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "cli.py").write_text("import argparse\np=argparse.ArgumentParser()\np.parse_args()\n")
    (root / "pyproject.toml").write_text("[project]\nname='x'\n")
    assert not scan.looks_like_collection(root)
