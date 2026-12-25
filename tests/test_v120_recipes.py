"""1.12.0: recipes fit onto your saved apps; the run window reads progress events."""
from __future__ import annotations

import json
import os
import sys

import pytest

from s2gui import __main__ as cli
from s2gui import chain_cli, recipes
from s2gui.gui import store

FINDER = '''
import argparse, json
p = argparse.ArgumentParser()
p.add_argument("--domain", required=True)
p.add_argument("--json-out", help="save results to this JSON file")
a = p.parse_args()
json.dump([{"host": h + "." + a.domain} for h in ("www", "api")], open(a.json_out, "w"))
print("found 2")
'''
SCANNER = '''
import argparse
p = argparse.ArgumentParser()
p.add_argument("--hosts-file", help="file with one host per line")
p.add_argument("--output-file", help="write results here")
a = p.parse_args()
open(a.output_file, "w").write("".join(h.strip() + " 80/open\\n" for h in open(a.hosts_file)))
print("scanned")
'''
ODD = 'import argparse\np = argparse.ArgumentParser(); p.add_argument("--zzz"); p.parse_args()\n'


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "userhome"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "userhome"))
    (tmp_path / "userhome").mkdir()
    return tmp_path


@pytest.fixture
def pinned(home):
    d = home / "tools"
    d.mkdir()
    for n, src in (("dnsrecon", FINDER), ("nmap", SCANNER), ("odd", ODD)):
        (d / f"{n}.py").write_text(src)
        a = cli.build_parser().parse_args(["pin", str(d / f"{n}.py"), "--name", n, "--no-sandbox", "--i-trust-this"])
        assert cli.cmd_pin(a) == 0
    return d


def cmd(*argv) -> int:
    return chain_cli.cmd_recipe(cli.build_parser().parse_args(["recipe", *argv]))


def test_bundled_recipes_all_load():
    rs = recipes.load()
    assert {"recon-chain", "port-scan-one", "web-links-check", "emails-from-page"} <= {r.id for r in rs}
    assert all(r.slots for r in rs)


def test_bad_recipes_are_skipped():
    bad = json.dumps({"recipes": [
        {"id": "Bad Id", "name": "x", "steps": [{"role": "a", "in": {"aliases": ["x"], "value": "{t}"}}]},
        {"id": "no-steps", "name": "x", "steps": []},
        {"id": "dup-role", "name": "x", "steps": [{"role": "a", "in": {"aliases": ["x"], "value": "{t}"}},
                                                  {"role": "a", "in": {"aliases": ["x"], "value": "{t}"}}]},
        {"id": "bad-convert", "name": "x", "steps": [{"convert": "nonsense", "from": "{prev}"}]},
        {"id": "fine", "name": "Fine", "steps": [{"role": "a", "in": {"aliases": ["x"], "value": "{t}"}}]}]})
    assert [r.id for r in recipes.parse(bad)] == ["fine"]


def test_user_recipe_overrides_builtin(home):
    d = recipes.user_dir()
    d.mkdir(parents=True)
    (d / "mine.json").write_text(json.dumps({"recipes": [
        {"id": "port-scan-one", "name": "My scan", "steps": [{"role": "a", "in": {"aliases": ["x"], "value": "{t}"}}]}]}))
    assert recipes.get("port-scan-one").name == "My scan"


def test_guess_and_fit(pinned):
    r = recipes.get("recon-chain")
    apps = store.apps()
    assert recipes.guess_app(r.slots[0], apps)["name"] == "dnsrecon"
    assert recipes.guess_app(r.slots[1], apps)["name"] == "nmap"
    f = recipes.fit(r, {"subdomains": {"app": "dnsrecon"}, "portscan": {"app": "nmap"}})
    assert not f.problems, f.problems
    steps = f.chain["steps"]
    assert steps[0]["app"] == "dnsrecon" and steps[0]["set"] == {"domain": "{target}", "json_out": "{work}/subdomains.json"}
    assert steps[1]["app"] == "convert:hosts"
    assert steps[2]["set"] == {"hosts_file": "{prev}", "output_file": "{work}/ports.txt"}


def test_fit_never_guesses_a_field_it_cannot_find(pinned):
    f = recipes.fit(recipes.get("port-scan-one"), {"portscan": {"app": "odd"}})
    assert f.problems and "which field" in f.problems[0] and "zzz" in f.problems[0]
    f = recipes.fit(recipes.get("port-scan-one"), {})
    assert f.problems and "pick one of your saved apps" in f.problems[0]
    f = recipes.fit(recipes.get("port-scan-one"), {"portscan": {"app": "odd", "in": "zzz"}})
    assert not f.problems


def test_cli_add_runs_a_real_chain(pinned, capsys):
    assert cmd("add", "recon-chain") == 0
    assert store.chains()[0]["name"] == "Subdomains to port scan"
    assert cmd("add", "recon-chain") == 2                      # same name, no --replace
    assert cmd("add", "recon-chain", "--replace") == 0
    rc = chain_cli.cmd_chain(cli.build_parser().parse_args(
        ["run-chain", "Subdomains to port scan", "--set", "target=example.com", "--i-trust-this"]))
    assert rc == 0
    ports = store.chains()[0]["last_work"]
    assert "www.example.com 80/open" in open(os.path.join(ports, "ports.txt")).read()


def test_cli_add_without_tools_says_what_is_missing(home, capsys):
    assert cmd("add", "recon-chain") == 2
    out = capsys.readouterr().out
    assert "pick one of your saved apps" in out and "Pin the tools" in out
    assert cmd("show", "nope") == 2


def test_events_only_when_asked(pinned, monkeypatch, capfd):
    cmd("add", "recon-chain")
    args = ["run-chain", "Subdomains to port scan", "--set", "target=example.com", "--i-trust-this"]
    monkeypatch.delenv("S2G_EVENTS", raising=False)
    chain_cli.cmd_chain(cli.build_parser().parse_args(args))
    assert chain_cli.EVENT_MARK not in capfd.readouterr().out   # (people never see them either)
    monkeypatch.setenv("S2G_EVENTS", "1")
    chain_cli.cmd_chain(cli.build_parser().parse_args(args))
    out = capfd.readouterr().out
    evs = [json.loads(line[1:]) for line in out.split("\n") if line.startswith(chain_cli.EVENT_MARK)]
    kinds = [e["e"] for e in evs]
    assert kinds[0] == "plan" and kinds[-1] == "done" and kinds.count("start") == 3 and kinds.count("end") == 3
    assert evs[-1]["status"] == "ok" and all(s["status"] == "ok" for s in evs[-1]["steps"])


# ── the windows ───────────────────────────────────────────────────────────────────────

@pytest.fixture
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def test_run_window_shows_steps_and_results(pinned, qapp):
    from s2gui.gui.chains import RunChainDialog
    cmd("add", "recon-chain")
    d = RunChainDialog(store.chains()[0]["id"])
    assert [r.property("state") for r in d.rows.values()] == ["waiting"] * 3
    d._event({"e": "plan", "work": "/x", "steps": [{"i": 1, "app": "a", "icon": "🧩"}, {"i": 2, "app": "b", "icon": "🧩"}]})
    assert len(d.rows) == 2
    d._event({"e": "start", "i": 1})
    assert d.rows[1].property("state") == "running"
    d._event({"e": "end", "i": 1, "status": "ok", "seconds": 1.5})
    assert d.rows[1].property("state") == "ok" and d.bar.value() == 1
    d._event({"e": "done", "status": "failed", "steps": [
        {"i": 1, "app": "a", "status": "ok", "seconds": 1.5, "files": [__file__], "note": ""},
        {"i": 2, "app": "b", "status": "skipped", "seconds": 0, "files": [], "note": "an earlier step failed"}]})
    assert d.rows[2].property("state") == "skipped" and d.table.rowCount() == 1
    d.clock.stop()


def test_event_lines_never_reach_the_log(pinned, qapp):
    from s2gui.gui.chains import RunChainDialog
    cmd("add", "recon-chain")
    d = RunChainDialog(store.chains()[0]["id"])
    d._line(chain_cli.EVENT_MARK + json.dumps({"e": "start", "i": 1}) + "\n")
    d._line("hello\n")
    d._line(chain_cli.EVENT_MARK + "not json\n")
    assert d.log.toPlainText().strip() == "hello"
    d.clock.stop()


def test_recipes_dialog_adds_a_chain(pinned, qapp):
    from s2gui.gui.recipes_dialog import RecipesDialog
    d = RecipesDialog()
    assert d.list.count() >= 4 and len(d.rows) == 2
    assert d.rows[0].app_name() == "dnsrecon" and d.rows[0].field.currentText() == "domain"
    d.name.setText("From the dialog")
    d.add_chain()
    assert [c["name"] for c in store.chains()] == ["From the dialog"]
    d.rows[1].app.setCurrentIndex(0)           # unpick a tool: it must not add a half chain
    d.name.setText("Half")
    d.add_chain()
    assert "pick one of your saved apps" in d.problems.text() and len(store.chains()) == 1


def test_recipes_dialog_without_apps(home, qapp):
    from s2gui.gui.recipes_dialog import RecipesDialog
    d = RecipesDialog()
    assert not d.add.isEnabled() and "no saved apps" in d.empty.text()


def test_sidebar_has_recipes(home, qapp):
    from s2gui.gui.window import MainWindow
    w = MainWindow()
    assert w.nav_recipes.text().strip().endswith("Recipes")


# ── 1.12.1: fixing an inherited huge range without leaving the window ─────────────────

def test_app_unset_and_show(pinned, capsys):
    from s2gui import chain_cli as cc
    nm = next(a for a in store.apps() if a["name"] == "nmap")
    store.update_app(nm["id"], values={"output_file": "x.txt", "target": "10.0.0.0/0"})
    ns = lambda *a: cc.cmd_app(cli.build_parser().parse_args(["app", *a]))
    assert ns("show", "nmap") == 0 and "10.0.0.0/0" in capsys.readouterr().out
    assert ns("unset", "nmap") == 2                                   # needs a field name
    assert ns("unset", "nmap", "target") == 0
    assert store.app(nm["id"])["values"] == {"output_file": "x.txt"}  # only that one went
    assert ns("unset", "nmap", "target") == 0 and "Nothing to do" in capsys.readouterr().out
    assert ns("show", "nope") == 2


def test_window_offers_to_clear_the_huge_range(pinned, qapp):
    from s2gui.gui.chains import RunChainDialog
    cmd("add", "recon-chain")
    nm = next(a for a in store.apps() if a["name"] == "nmap")
    store.update_app(nm["id"], values={"hosts_file": "", "target": "10.0.0.0/0"})
    d = RunChainDialog(store.chains()[0]["id"])
    d.log.setPlainText("   • Step 3 (nmap): the saved app has target=10.0.0.0/0, a huge range, and this chain doesn't set target.")
    d._done(2, True)
    assert d.fix_btn.isEnabled() and "target on nmap" in d.fix_btn.text() and not d.fix_btn.isHidden()
    d._huge_hits()
    from s2gui import chain_cli as cc
    assert cc.unset_values(nm["id"], ["target"]) == ["target"]
    d._done(0, True)
    assert d.fix_btn.isHidden()
    d.clock.stop()
