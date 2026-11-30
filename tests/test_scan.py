"""Folder scan: finds tools, never runs them."""
import shutil
import sys
from pathlib import Path

import pytest

from s2gui.scan import scan_folder

SAMPLES = Path(__file__).parent / "samples"


@pytest.fixture
def tools(tmp_path):
    d = tmp_path / "tools"
    d.mkdir()
    shutil.copy(SAMPLES / "clean_argparse.py", d)
    shutil.copy(SAMPLES / "python2_script.py", d)
    shutil.copytree(SAMPLES / "wrapped", d / "wrapped")
    (d / "sub").mkdir()
    shutil.copy(SAMPLES / "click_tool.py", d / "sub")
    (d / "sub" / "helpers.py").write_text("def helper():\n    return 1\n")
    # things a scan must skip
    (d / "myenv" / "bin").mkdir(parents=True)
    (d / "myenv" / "pyvenv.cfg").write_text("home = /usr\n")
    (d / "myenv" / "bin" / "tool.py").write_text("import sys\nif __name__ == '__main__':\n    print(sys.argv)\n")
    (d / ".hidden").mkdir()
    (d / ".hidden" / "x.py").write_text("import sys\nif __name__ == '__main__':\n    print(sys.argv)\n")
    (d / "tests").mkdir()
    (d / "tests" / "run_me.py").write_text("import sys\nif __name__ == '__main__':\n    print(sys.argv)\n")
    # proof it never runs anything
    (d / "boom.py").write_text("import sys, pathlib\npathlib.Path(sys.argv[0]).with_name('RAN').touch()\n"
                               "if __name__ == '__main__':\n    print(sys.argv)\n")
    return d


def test_finds_tools_and_projects(tools):
    res = scan_folder(tools)
    by = {t.name: t for t in res.tools}
    assert set(by) == {"clean_argparse", "python2_script", "wrapped", "click_tool", "boom"}, set(by)
    w = by["wrapped"]
    assert w.project == tools / "wrapped" and w.path.name == "__main__.py" and w.ready
    assert by["clean_argparse"].ready and by["click_tool"].report.interface == "click"
    p2 = by["python2_script"]
    assert not p2.ready and "Python 2" in p2.problem
    assert res.tools[-1] is p2  # not-ready ones go last
    assert not (tools / "RAN").exists()


def test_scanning_a_project_lists_its_entry(tools):
    res = scan_folder(tools / "wrapped")
    assert len(res.tools) == 1 and res.tools[0].path.name == "__main__.py"


def test_duplicate_names_get_told_apart(tmp_path):
    for sub in ("a", "b"):
        (tmp_path / sub).mkdir()
        (tmp_path / sub / "run.py").write_text("import sys\nif __name__ == '__main__':\n    print(sys.argv)\n")
    names = sorted(t.name for t in scan_folder(tmp_path).tools)
    assert names == ["run", "run (b)"]


def test_cli_scan_and_pin_all(tools, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    from s2gui import __main__ as cli
    from s2gui.gui import store

    def s2g(*args):
        monkeypatch.setattr(sys, "argv", ["s2g", *args])
        with pytest.raises(SystemExit) as e:
            cli.main()
        return e.value.code, capsys.readouterr().out

    code, out = s2g("scan", str(tools))
    assert code == 0 and "5 tool(s), 4 ready" in out and "can't run" in out and "--pin-all" in out, out
    code, out = s2g("scan", str(tools), "--pin-all")
    assert "Pinned 4 new app(s)" in out
    assert sorted(a["name"] for a in store.apps()) == ["boom", "clean_argparse", "click_tool", "wrapped"]
    code, out = s2g("scan", str(tools), "--pin-all")
    assert "already pinned" in out and len(store.apps()) == 4
    code, out = s2g("scan", str(tmp_path / "nope"))
    assert code == 2


def test_pins_in_the_same_millisecond_get_different_ids(tmp_path, monkeypatch):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    from s2gui.gui import store
    monkeypatch.setattr(store.time, "time", lambda: 1000.0)
    ids = {store.add_app(f"/x/{i}.py", f"t{i}", "🧩", {}, None)["id"] for i in range(3)}
    assert len(ids) == 3


def test_downloaded_repos_use_the_repo_name_and_entry(tmp_path):
    import json
    d = tmp_path / "opsdisk__pagodo__default"
    d.mkdir()
    (d / ".s2g-origin.json").write_text(json.dumps({"url": "https://github.com/opsdisk/pagodo",
                                                     "kind": "repo", "title": "opsdisk/pagodo"}))
    code = ("import argparse\nap = argparse.ArgumentParser()\nap.add_argument('-g')\n"
            "if __name__ == '__main__':\n    ap.parse_args()\n")
    (d / "ghdb_scraper.py").write_text(code)
    (d / "pagodo.py").write_text(code)
    (tmp_path / "me__other__v2").mkdir()
    (tmp_path / "me__other__v2" / "requirements.txt").write_text("")
    (tmp_path / "me__other__v2" / "go.py").write_text(code)
    by = {t.name: t for t in scan_folder(tmp_path).tools}
    assert by["pagodo"].path.name == "pagodo.py"
    assert "other" in by
