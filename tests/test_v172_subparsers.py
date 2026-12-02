"""1.7.2: argparse subcommands get a command dropdown plus their own options, and
relative imports like `from . import __version__` are never mistaken for pip packages."""
from __future__ import annotations

import textwrap

import pytest

from s2gui.analyzer import analyze
from s2gui.runner.command import MissingValueError, build_plan

CLI = '''
import argparse
from . import __version__

def main():
    p = argparse.ArgumentParser(prog="r2s")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="Scan a target")
    s.add_argument("target", help="Domain or URL")
    s.add_argument("--depth", type=int, default=2)
    s.add_argument("--mode", choices=["passive", "active"], default="passive")
    e = sub.add_parser("export", help="Export results")
    e.add_argument("--format", choices=["json", "csv"], default="json")
    e.add_argument("out")
    p.parse_args()
'''


@pytest.fixture
def project(tmp_path):
    pkg = tmp_path / "r2s"
    pkg.mkdir()
    (pkg / "__init__.py").write_text('__version__ = "0.3.0"\n')
    (pkg / "cli.py").write_text(textwrap.dedent(CLI))
    (tmp_path / "run.py").write_text("from r2s.cli import main\nmain()\n")
    return tmp_path


def test_dunder_relative_import_is_not_a_package(project):
    deps = analyze(str(project / "run.py")).dependencies
    assert not [d for d in deps if d.import_name.startswith("__")]
    assert not [d for d in deps if d.kind == "third-party"]


def test_sibling_module_in_relative_import_is_still_followed(tmp_path):
    pkg = tmp_path / "pk"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "helpers.py").write_text("import requests\n")
    (pkg / "cli.py").write_text("from . import helpers\n")
    (tmp_path / "run.py").write_text("from pk.cli import x\n")
    deps = {d.import_name: d for d in analyze(str(tmp_path / "run.py")).dependencies}
    assert deps["requests"].kind == "third-party"


def test_subcommands_become_a_dropdown_and_their_own_fields(project):
    r = analyze(str(project / "r2s" / "cli.py"))
    by = {f.name: f for f in r.inputs}
    sel = by["cmd"]
    assert sel.selector and sel.widget == "dropdown" and sel.choices == ["scan", "export"] and sel.required
    assert by["scan.target"].command == "scan" and by["export.out"].command == "export"
    assert [n for n in by if n.endswith("target")] == ["scan.target"]       # not duplicated
    assert by["verbose"].command is None


def test_command_line_has_global_flags_then_command_then_its_options(project):
    r = analyze(str(project / "r2s" / "cli.py"))
    plan = build_plan(r, {"cmd": "scan", "scan.target": "example.com", "scan.depth": 3,
                          "scan.mode": "active", "verbose": True,
                          "export.out": "ignored.json"})        # other command's values never leak
    assert plan.args == ["--verbose", "scan", "example.com", "--depth", "3", "--mode", "active"]
    plan = build_plan(r, {"cmd": "export", "export.out": "o.csv", "export.format": "csv"})
    assert plan.args == ["export", "o.csv", "--format", "csv"]


def test_only_the_chosen_commands_required_fields_count(project):
    r = analyze(str(project / "r2s" / "cli.py"))
    with pytest.raises(MissingValueError) as e:
        build_plan(r, {"cmd": "scan"})
    assert [f.name for f in e.value.missing] == ["scan.target"]     # not export's "out"


def test_nested_subcommands(tmp_path):
    (tmp_path / "t.py").write_text(textwrap.dedent('''
        import argparse
        p = argparse.ArgumentParser()
        sub = p.add_subparsers(dest="cmd")
        remote = sub.add_parser("remote")
        rsub = remote.add_subparsers(dest="action")
        add = rsub.add_parser("add")
        add.add_argument("name")
        add.add_argument("--url")
        rsub.add_parser("list")
        p.parse_args()
    '''))
    r = analyze(str(tmp_path / "t.py"))
    by = {f.name: f for f in r.inputs}
    assert by["cmd"].choices == ["remote"] and by["remote.action"].choices == ["add", "list"]
    assert by["remote.action"].command == "remote" and by["remote_add.name"].command == "remote add"
    plan = build_plan(r, {"cmd": "remote", "remote.action": "add", "remote_add.name": "origin",
                          "remote_add.url": "http://x"})
    assert plan.args == ["remote", "add", "origin", "--url", "http://x"]


def test_form_shows_only_the_chosen_commands_options(qapp, project):
    from s2gui.gui.form import FormView
    r = analyze(str(project / "r2s" / "cli.py"))
    form = FormView(r.inputs)
    form.show()
    form.set_expanded(True)

    def shown(name):
        layout, label = form._rows[name]
        return label.isVisibleTo(form)
    form.editors["cmd"].combo.setCurrentIndex(form.editors["cmd"].combo.findData("scan"))
    assert shown("scan.target") and not shown("export.out") and shown("verbose")
    form.editors["cmd"].combo.setCurrentIndex(form.editors["cmd"].combo.findData("export"))
    assert shown("export.out") and not shown("scan.target")
