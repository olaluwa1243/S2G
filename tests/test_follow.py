"""Thin wrappers (dnsrecon-style): options live in another file of the project."""
import json
import shutil
import sys
from pathlib import Path

import pytest

from s2gui.analyzer import analyze
from s2gui.intake import find_entries
from s2gui.runner import ScriptRun, build_plan
from s2gui.runner.crash import Crash, is_local_module, localize

SAMPLE = Path(__file__).parent / "samples" / "wrapped"


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "me__wraptool__default"
    shutil.copytree(SAMPLE, root)
    (root / ".s2g-origin.json").write_text(json.dumps({"url": "x", "title": "me/wraptool", "local": []}))
    return root


def run(script, values, root):
    r = analyze(script)
    plan = build_plan(r, values)
    out = []
    sr = ScriptRun(sys.executable, plan, on_output=lambda t, s: out.append(t),
                   on_waiting=lambda p: None, timeout=60, project=root)
    sr.start()
    return sr.wait(), "".join(out)


def test_wrapper_gets_the_real_options(repo):
    for entry in ("wraptool.py", "wrapcli/__main__.py"):
        r = analyze(repo / entry)
        assert r.interface == "argparse", entry
        assert r.options_from == "wrapcli/cli.py"
        f = {i.name: i for i in r.inputs}
        assert set(f) == {"domain", "a", "type", "json"}
        assert f["a"].label == "Perform AXFR with standard enumeration (-a)"
        assert f["type"].widget == "text"      # long help mentioning "file" isn't a file field
        assert f["domain"].required


def test_entry_picker_prefers_the_real_command(repo):
    entries = find_entries(repo, "wraptool")
    top = entries[0].path.relative_to(repo).as_posix()
    assert top in ("wrapcli/__main__.py", "wraptool.py"), [(e.path.name, e.score) for e in entries]
    names = [e.path.name for e in entries]
    assert names.index("generate_manpage.py") > names.index("wraptool.py")
    helper = next(e for e in entries if e.path.name == "generate_manpage.py")
    assert "looks like a developer helper" in helper.reasons


def test_wrapper_runs_with_form_values(repo, tmp_path):
    res, out = run(repo / "wraptool.py", {"domain": "zonetransfer.me", "a": True,
                                         "json": str(tmp_path / "o.json")}, repo)
    assert res.success, out
    assert json.loads((tmp_path / "o.json").read_text())["axfr"] is True
    res, out = run(repo / "wrapcli" / "__main__.py", {"domain": "x.example"}, repo)
    assert res.success and "3 Records Found" in out, out


def test_subfolder_script_can_import_project_package(repo):
    res, out = run(repo / "tools" / "generate_manpage.py", {}, repo)
    assert res.success, out   # used to crash: No module named 'wrapcli'


def test_local_module_crash_is_not_a_pip_install():
    c = Crash("ModuleNotFoundError", "No module named 'wrapcli.cli'", 3, None, "x", "y")
    assert is_local_module(c, {"wrapcli"})
    localize(c, {"wrapcli"})
    assert "part of this project" in c.explanation and "pip" not in c.suggestion.lower()
    other = Crash("ModuleNotFoundError", "No module named 'requests'", 3, None, "x", "y")
    assert not is_local_module(other, {"wrapcli"})
