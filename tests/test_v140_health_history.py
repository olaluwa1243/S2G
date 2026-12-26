"""1.14.0: a step that worked but found nothing is flagged, and runs can be listed and compared."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from s2gui import chain_cli, health, history
from s2gui.gui import store

from test_v180_chains import SUBS, home, pin_all, run  # noqa: F401

NMAP_EMPTY = ('import argparse\np = argparse.ArgumentParser(); p.add_argument("--hosts-file", required=True); '
              'p.add_argument("--report", required=True); a = p.parse_args()\n'
              'open(a.report, "w").write("")\n'
              'print("Nmap done: 0 IP addresses (0 hosts up) scanned in 0.4 seconds")\n')


# ── health ────────────────────────────────────────────────────────────────────────────

def test_only_ok_steps_are_judged():
    assert health.assess("failed", [], "0 hosts up") == ""


@pytest.mark.parametrize("text", [
    "Nmap done: 1 IP address (0 hosts up) scanned in 3.1 seconds",
    "Nmap done: 0 IP addresses (0 hosts up) scanned in 0.0 seconds",
    "No results found.", "found 0 subdomains", "🔀 0 hosts → hosts-2.txt"])
def test_tool_output_that_means_nothing_found(text):
    assert health.assess("ok", [], text)


def test_real_results_are_not_flagged():
    assert health.assess("ok", [], "Nmap done: 1 IP address (1 host up) scanned in 3.1 seconds") == ""
    assert health.assess("ok", [], "12 hosts scanned") == ""


def test_empty_files(tmp_path):
    e, j, ok = tmp_path / "e.txt", tmp_path / "j.json", tmp_path / "ok.txt"
    e.write_text("  \n")
    j.write_text("[]")
    ok.write_text("a.example.com\n")
    assert "empty" in health.assess("ok", [str(e)])
    assert "empty" in health.assess("ok", [str(j)])
    assert health.assess("ok", [str(ok)]) == ""
    assert health.assess("ok", [str(e), str(ok)]) == ""          # one real file is enough
    assert health.assess("ok", [str(tmp_path / "chain.log")]) == ""


def test_binary_files_are_not_guessed_about(tmp_path):
    b = tmp_path / "x.bin"
    b.write_bytes(b"\x00\x01\x02" * 50)
    assert health.assess("ok", [str(b)]) == ""


# ── history and diff ──────────────────────────────────────────────────────────────────

@pytest.fixture
def recon_chain(home):
    t = home / "tools"
    t.mkdir()
    (t / "subs.py").write_text(SUBS)
    (t / "nmapish.py").write_text(NMAP_EMPTY)
    pin_all(t, "subs", "nmapish")
    assert run("chain", "new", "recon", "--param", "target", "--step", "subs", "domain={target}",
               "out={work}/subs.txt", "--step", "nmapish", "hosts-file={prev}", "report={work}/ports.txt") == 0
    return store.chains()[0]


def test_chain_run_flags_the_empty_step_and_still_exits_zero(recon_chain, capsys):
    assert run("chain", "run", "recon", "--set", "target=example.com") == 0
    out = capsys.readouterr().out
    assert "looked empty" in out and "Done, but a step looked empty" in out
    rec = store.chains()[0]
    assert rec["last_status"] == "ok" and rec["last_warn"]


def test_run_json_and_report_carry_the_warning(recon_chain):
    run("chain", "run", "recon", "--set", "target=example.com")
    work = Path(store.chains()[0]["last_work"])
    j = json.loads((work / "run.json").read_text())
    assert j["status"] == "ok" and j["params"] == {"target": "example.com"}
    assert j["steps"][1]["warn"] and not j["steps"][0]["warn"]
    assert "Looked empty" in (work / "report.md").read_text()
    assert "Looked empty" in (work / "report.html").read_text()


def test_two_runs_in_one_second_get_their_own_folders(recon_chain):
    run("chain", "run", "recon", "--set", "target=a.com")
    run("chain", "run", "recon", "--set", "target=a.com")
    runs = history.list_runs("recon")
    assert len(runs) == 2 and runs[0].name > runs[1].name


def test_history_lists_newest_first(recon_chain, capsys):
    run("chain", "run", "recon", "--set", "target=a.com")
    run("chain", "run", "recon", "--set", "target=b.com")
    capsys.readouterr()
    assert run("chain", "history", "recon") == 0
    out = capsys.readouterr().out
    assert "2 run(s)" in out and out.index("target=b.com") < out.index("target=a.com")
    assert "looked empty" in out


def _fake_run(base: Path, stamp: str, files: dict[str, str]) -> Path:
    d = base / stamp
    d.mkdir(parents=True)
    for n, t in files.items():
        (d / n).write_text(t)
    (d / "chain.log").write_text("log")
    return d


def test_diff_shows_new_and_gone_items(tmp_path):
    a = _fake_run(tmp_path, "20260101-000001", {"hosts.txt": "a.com\nb.com\nc.com\n"})
    b = _fake_run(tmp_path, "20260101-000002", {"hosts.txt": "b.com\nc.com\nd.com\n", "extra.txt": "x\n"})
    d = {x["file"]: x for x in history.diff(a, b)}
    assert d["hosts.txt"]["added"] == ["d.com"] and d["hosts.txt"]["removed"] == ["a.com"]
    assert d["hosts.txt"]["same"] == 2 and d["extra.txt"]["state"] == "new"
    assert "chain.log" not in d
    assert history.summary(list(d.values())) == (2, 1)
    text = history.format_diff(list(d.values()))
    assert "+ d.com" in text and "- a.com" in text


def test_diff_reads_json_values_and_sqlite(tmp_path):
    import sqlite3
    a = _fake_run(tmp_path, "20260101-000001", {"o.json": json.dumps({"hosts": ["a.com", "b.com"]})})
    b = _fake_run(tmp_path, "20260101-000002", {"o.json": json.dumps({"hosts": ["b.com", "z.com"]})})
    d = history.diff(a, b)[0]
    assert d["added"] == ["z.com"] and d["removed"] == ["a.com"]
    for n, rows in (("x", ["a.com"]), ("y", ["a.com", "n.com"])):
        db = tmp_path / f"{n}.db"
        con = sqlite3.connect(db)
        con.execute("create table t(h text)")
        con.executemany("insert into t values (?)", [(r,) for r in rows])
        con.commit()
        con.close()
    assert history._items(tmp_path / "y.db") - history._items(tmp_path / "x.db") == {"n.com"}


def test_diff_command_and_error_for_one_run(recon_chain, capsys):
    run("chain", "run", "recon", "--set", "target=a.com")
    capsys.readouterr()
    assert run("chain", "diff", "recon") == 2 and "at least two runs" in capsys.readouterr().out
    run("chain", "run", "recon", "--set", "target=b.com")
    capsys.readouterr()
    assert run("chain", "diff", "recon") == 0
    out = capsys.readouterr().out
    assert "subs.txt" in out and "www.b.com" in out and "www.a.com" in out


def test_run_prints_what_changed_since_last_time(recon_chain, capsys):
    run("chain", "run", "recon", "--set", "target=a.com")
    capsys.readouterr()
    run("chain", "run", "recon", "--set", "target=b.com")
    assert "Since the last run:" in capsys.readouterr().out


def test_pick_runs(tmp_path):
    rs = [history.Run(tmp_path / n, n, 0) for n in ("20260101-000003", "20260101-000002", "20260101-000001")]
    assert history.pick(rs, "last") is rs[0] and history.pick(rs, "prev") is rs[1]
    assert history.pick(rs, "20260101-000001") is rs[2] and history.pick(rs, "nope") is None


# ── the window ────────────────────────────────────────────────────────────────────────

def test_window_shows_empty_step_and_changes_tab(recon_chain, qapp):
    import time
    from s2gui.gui.chains import RunChainDialog

    def wait(cond, secs=60):
        end = time.time() + secs
        while time.time() < end:
            qapp.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    for target in ("a.com", "b.com"):
        d = RunChainDialog(recon_chain["id"])
        d.fields["target"].setText(target)
        d.start(dry=False)
        assert wait(lambda: d.worker and not d.worker.isRunning() and d.status.text().startswith(("⚠️", "✅", "💥")))
    assert d.rows[1].property("state") == "ok" and d.rows[2].property("state") == "warn"
    assert "looked empty" in d.rows[2].detail.text()
    assert "looked empty" in d.status.text()
    assert d.compare_to.count() == 1
    assert "www.b.com" in d.changes.toPlainText() and "www.a.com" in d.changes.toPlainText()
    # the Home tile carries the warning
    from s2gui.gui.chains import ChainsGrid
    assert store.chains()[0]["last_warn"]


# ── scope ─────────────────────────────────────────────────────────────────────────────

from s2gui import scope  # noqa: E402


def test_empty_scope_allows_everything():
    assert scope.allowed("anything.com", []) and scope.problems({"target": "evil.com"}, []) == []


@pytest.mark.parametrize("target,ok", [
    ("example.com", True), ("www.example.com", True), ("https://api.example.com/x?y=1", True),
    ("notexample.com", False), ("example.com.evil.org", False), ("10.0.0.5", True), ("10.0.1.5", False),
    ("10.0.0.0/25", True), ("10.0.0.0/16", False), ("8.8.8.8", False), ("hello world", True)])
def test_scope_matching(target, ok):
    assert scope.allowed(target, ["example.com", "10.0.0.0/24"]) is ok


def test_a_domain_rule_does_not_allow_a_network_and_vice_versa():
    assert not scope.allowed("10.0.0.0/24", ["example.com"])
    assert not scope.allowed("example.com", ["10.0.0.0/24"])


def test_chain_refuses_a_target_outside_scope_and_allows_one_inside(recon_chain, capsys):
    assert run_scope("add", "good.com") == 0
    capsys.readouterr()
    assert run("chain", "run", "recon", "--set", "target=evil.com") == 2
    out = capsys.readouterr().out
    assert "outside your scope" in out and "s2g scope add evil.com" in out
    assert run("chain", "run", "recon", "--set", "target=www.good.com", "--dry-run") == 0


def run_scope(*argv) -> int:
    from s2gui import __main__ as cli
    return chain_cli.cmd_scope(cli.build_parser().parse_args(["scope", *argv]))


def test_scope_commands(home, capsys):
    assert run_scope("list") == 0 and "empty" in capsys.readouterr().out
    assert run_scope("add", "Example.com", "10.0.0.0/24") == 0
    assert scope.load() == ["10.0.0.0/24", "example.com"]
    assert run_scope("check", "a.example.com") == 0 and run_scope("check", "evil.com") == 1
    assert run_scope("add", "not a target") == 2
    assert run_scope("rm", "example.com") == 0 and scope.load() == ["10.0.0.0/24"]
    assert run_scope("clear") == 0 and scope.load() == []


# ── recipes never use a tick box as a step's input ────────────────────────────────────

TICKY = ('import argparse\np = argparse.ArgumentParser()\np.add_argument("--domain")\n'
         'p.add_argument("--shodan", action="store_true", help="use shodan")\n'
         'p.add_argument("--emails-file", help="file of emails")\n'
         'p.add_argument("--out", help="results")\np.parse_args()\n')


def test_recipe_rejects_a_tick_box_as_input(home):
    from s2gui import __main__ as cli, recipes
    d = home / "t"
    d.mkdir()
    (d / "ticky.py").write_text(TICKY)
    assert cli.cmd_pin(cli.build_parser().parse_args(
        ["pin", str(d / "ticky.py"), "--name", "ticky", "--no-sandbox", "--i-trust-this"])) == 0
    app = store.apps()[0]
    assert recipes.value_fields(app) == ["domain", "emails_file", "out"]
    rec = recipes.get("emails-from-page")
    bad = recipes.fit(rec, {"harvester": {"app": "ticky"}, "lookup": {"app": "ticky", "in": "shodan"}})
    assert any("tick box" in p for p in bad.problems)
    good = recipes.fit(rec, {"harvester": {"app": "ticky"}, "lookup": {"app": "ticky"}})
    assert not good.problems and good.chain["steps"][2]["set"]["emails_file"] == "{prev}"


def test_dialog_never_offers_a_tick_box(home, qapp):
    from s2gui import __main__ as cli, recipes
    from s2gui.gui.recipes_dialog import SlotRow
    d = home / "t"
    d.mkdir()
    (d / "ticky.py").write_text(TICKY)
    cli.cmd_pin(cli.build_parser().parse_args(["pin", str(d / "ticky.py"), "--name", "ticky", "--no-sandbox", "--i-trust-this"]))
    slot = recipes.get("emails-from-page").slots[1]
    row = SlotRow(slot, store.apps())
    row.app.setCurrentIndex(1)
    items = [row.field.itemText(i) for i in range(row.field.count())]
    assert "shodan" not in items and "emails_file" in items


# ── a list of results never goes into a setting like --ports ──────────────────────────

NMAPISH = ('import argparse\np = argparse.ArgumentParser()\np.add_argument("target", nargs="?")\n'
           'p.add_argument("--target-file", help="file of targets")\np.add_argument("--ports", help="ports to scan")\n'
           'p.add_argument("--output-file", help="results")\np.parse_args()\n')


def test_wrong_kind_of_field():
    from s2gui import recipes
    assert "ports" in recipes.wrong_kind_of_field("ports", "{prev}")
    assert recipes.wrong_kind_of_field("exclude", "{work}/hosts.txt")
    assert recipes.wrong_kind_of_field("target_file", "{prev}") == ""
    assert recipes.wrong_kind_of_field("ports", "80,443") == ""            # a typed value is fine
    assert recipes.wrong_kind_of_field("output_file", "{work}/ports.txt") == ""


def test_recipe_and_dialog_refuse_ports_as_the_input(home, qapp):
    from s2gui import __main__ as cli, recipes
    from s2gui.gui.recipes_dialog import SlotRow
    d = home / "t"
    d.mkdir()
    (d / "nm.py").write_text(NMAPISH)
    cli.cmd_pin(cli.build_parser().parse_args(["pin", str(d / "nm.py"), "--name", "nm", "--no-sandbox", "--i-trust-this"]))
    rec = recipes.get("recon-chain")
    bad = recipes.fit(rec, {"subdomains": {"app": "nm", "in": "target"}, "portscan": {"app": "nm", "in": "ports"}})
    assert any("ports" in p and "setting" in p for p in bad.problems)
    slot = [s for s in rec.slots if s.role == "portscan"][0]
    row = SlotRow(slot, store.apps())
    row.app.setCurrentIndex(1)
    items = [row.field.itemText(i) for i in range(row.field.count())]
    assert "ports" not in items and row.field.currentText() == "target_file"


def test_a_stored_chain_with_that_mistake_is_blocked_with_a_clear_message(home, capsys):
    from s2gui import __main__ as cli
    d = home / "t"
    d.mkdir()
    for n, src in (("nm", NMAPISH), ("subs", SUBS)):
        (d / f"{n}.py").write_text(src)
        cli.cmd_pin(cli.build_parser().parse_args(["pin", str(d / f"{n}.py"), "--name", n, "--no-sandbox", "--i-trust-this"]))
    assert run("chain", "new", "bad", "--param", "target", "--step", "subs", "domain={target}", "out={work}/s.txt",
               "--step", "nm", "ports={prev}") == 0
    capsys.readouterr()
    assert run("chain", "run", "bad", "--set", "target=a.com", "--dry-run") == 2
    assert "looks like a ports setting" in capsys.readouterr().out
