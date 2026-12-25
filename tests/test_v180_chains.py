"""1.8.0: chains. Saved apps run one after another and pass results along as files."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from s2gui import __main__ as cli
from s2gui import chain_cli
from s2gui import chains as ch
from s2gui.gui import store

SUBS = '''
import argparse
p = argparse.ArgumentParser()
p.add_argument("--domain", required=True)
p.add_argument("--out", required=True)
a = p.parse_args()
open(a.out, "w").write("\\n".join(f"{s}.{a.domain}" for s in ("www", "api", "mail")) + "\\n")
print("wrote", a.out)
'''
PORTS = '''
import argparse
p = argparse.ArgumentParser()
p.add_argument("--hosts-file", required=True)
p.add_argument("--report", required=True)
a = p.parse_args()
hosts = open(a.hosts_file).read().split()
open(a.report, "w").write("\\n".join(h + ": 80,443" for h in hosts))
print(len(hosts), "hosts scanned")
'''
BOOM = 'import argparse, sys\np = argparse.ArgumentParser(); p.add_argument("--x", default="1"); p.parse_args()\nsys.exit(3)\n'
QUIET = 'import argparse\np = argparse.ArgumentParser(); p.add_argument("--x", default="1"); p.parse_args()\nprint("no file")\n'
RISKY = ('import argparse, subprocess\np = argparse.ArgumentParser(); p.add_argument("--x", default="1"); '
         'p.parse_args()\nsubprocess.run(["echo", "hi"], shell=True)\n')


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "userhome"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "userhome"))
    (tmp_path / "userhome").mkdir()
    return tmp_path


@pytest.fixture
def tools(home):
    d = home / "tools"
    d.mkdir()
    for name, src in (("subs", SUBS), ("ports", PORTS), ("boom", BOOM), ("quiet", QUIET), ("risky", RISKY)):
        (d / f"{name}.py").write_text(src)
    return d


def run(*argv) -> int:
    a = cli.build_parser().parse_args(list(argv))
    if a.cmd == "pin":
        return cli.cmd_pin(a)
    return chain_cli.cmd_chain(a)


def pin_all(tools: Path, *names: str) -> None:
    for n in names:
        assert run("pin", str(tools / f"{n}.py"), "--name", n, "--no-sandbox", "--i-trust-this") == 0


# ── the chain itself (no scripts run) ─────────────────────────────────────────────────

@pytest.mark.parametrize("data, words", [
    ("nope", "object"),
    ({"steps": [{"app": "a"}]}, "name"),
    ({"name": "x"}, "at least one step"),
    ({"name": "x", "steps": [{"set": {}}]}, "Step 1 needs an 'app'"),
    ({"name": "x", "steps": [{"app": "a", "set": 5}]}, "'set'"),
    ({"name": "x", "params": ["has space"], "steps": [{"app": "a"}]}, "no spaces"),
    ({"name": "x", "params": ["work"], "steps": [{"app": "a"}]}, "reserved"),
    ({"name": "x", "params": ["step3"], "steps": [{"app": "a"}]}, "reserved"),
])
def test_bad_chains_say_what_to_fix(data, words):
    with pytest.raises(ch.ChainError, match=words):
        ch.from_dict(data)


def test_a_chain_round_trips_through_plain_data():
    c = ch.from_dict({"name": "recon", "params": ["target", "depth"], "description": "d",
                      "steps": ["@subs", {"app": "ports", "set": {"hosts": "{prev}"}, "keep_going": True}]})
    assert c.params == {"target": "", "depth": ""}
    assert [s.app for s in c.steps] == ["subs", "ports"]
    again = ch.from_dict(json.loads(json.dumps(c.to_dict())))
    assert again.to_dict() == c.to_dict()
    assert c.to_dict()["steps"][1]["keep_going"] is True


def test_substitute_fills_names_and_escapes_braces():
    names = {"target": "a.com", "work": "/w"}
    assert ch.substitute("{target}/{work}", names) == "a.com//w"
    assert ch.substitute("{{literal}} and {target}", names) == "{literal} and a.com"
    assert ch.substitute("a{2}b", names) == "a{2}b"  # a regex quantifier is not a placeholder
    with pytest.raises(ch.ChainError):
        ch.substitute("{missing}", names)


def test_references_that_point_nowhere_are_caught_before_running():
    c = ch.from_dict({"name": "x", "params": ["t"], "steps": [
        {"app": "a", "set": {"f": "{prev}", "g": "{typo}"}},
        {"app": "b", "set": {"f": "{step2}", "g": "{step1}", "h": "{t}/{work}"}}]})
    msgs = ch.check_references(c)
    assert any("Step 1 (f)" in m and "nothing before" in m for m in msgs)
    assert any("unknown {typo}" in m for m in msgs)
    assert any("{step2}" in m and "earlier step" in m for m in msgs)
    assert len(msgs) == 3  # {step1}, {t} and {work} in step 2 are fine


def test_parameters_must_be_given_and_must_exist():
    c = ch.from_dict({"name": "x", "params": {"target": "", "depth": "2"}, "steps": ["a"]})
    assert ch.resolve_params(c, {"target": "z"}) == {"target": "z", "depth": "2"}
    with pytest.raises(ch.ChainError, match="--set target=VALUE"):
        ch.resolve_params(c, {})
    with pytest.raises(ch.ChainError, match="no parameter nope"):
        ch.resolve_params(c, {"target": "z", "nope": "1"})


def _fake_engine(tmp_path, behaviour):
    """run_chain with scripted steps: behaviour[i] is (exit_code, filename or None)."""
    calls = []

    def run_step(i, step, values, work):
        calls.append((i, dict(values)))
        code, fname = behaviour[i]
        if fname:
            (work / fname).write_text("data")
        return code

    def snap(work):
        return {p.name: p.stat().st_mtime_ns for p in work.iterdir()}

    def newest(before, after):
        return [str(tmp_path / "w" / n) for n in after if n not in before]

    return calls, run_step, snap, newest


def test_a_result_file_travels_to_the_next_step(tmp_path):
    c = ch.from_dict({"name": "x", "params": ["t"], "steps": [
        {"app": "a", "set": {"out": "{work}/a.txt", "who": "{t}"}},
        {"app": "b", "set": {"in": "{prev}"}},
        {"app": "c", "set": {"first": "{step1}", "second": "{step2}"}}]})
    calls, run_step, snap, newest = _fake_engine(tmp_path, {1: (0, "a.txt"), 2: (0, "b.txt"), 3: (0, None)})
    res = ch.run_chain(c, {"t": "z"}, tmp_path / "w", run_step, snap, newest, log=lambda s: None)
    assert res.ok and [s.status for s in res.steps] == ["ok"] * 3
    assert calls[0][1] == {"out": str(tmp_path / "w" / "a.txt"), "who": "z"}
    assert calls[1][1] == {"in": str(tmp_path / "w" / "a.txt")}
    assert calls[2][1] == {"first": str(tmp_path / "w" / "a.txt"), "second": str(tmp_path / "w" / "b.txt")}


def test_a_failed_step_stops_the_chain_and_skips_the_rest(tmp_path):
    c = ch.from_dict({"name": "x", "steps": ["a", "b", "c"]})
    calls, run_step, snap, newest = _fake_engine(tmp_path, {1: (0, None), 2: (3, None), 3: (0, None)})
    res = ch.run_chain(c, {}, tmp_path / "w", run_step, snap, newest, log=lambda s: None)
    assert [s.status for s in res.steps] == ["ok", "failed", "skipped"]
    assert res.status == "failed" and len(calls) == 2
    assert res.steps[1].exit_code == 3


def test_keep_going_lets_a_chain_continue_past_a_failure(tmp_path):
    c = ch.from_dict({"name": "x", "steps": [{"app": "a", "keep_going": True}, "b"]})
    calls, run_step, snap, newest = _fake_engine(tmp_path, {1: (1, None), 2: (0, None)})
    res = ch.run_chain(c, {}, tmp_path / "w", run_step, snap, newest, log=lambda s: None)
    assert [s.status for s in res.steps] == ["failed", "ok"]
    assert res.status == "failed"  # the failure still counts in the result, it just did not stop the run


def test_asking_for_prev_when_nothing_was_left_explains_itself(tmp_path):
    c = ch.from_dict({"name": "x", "steps": ["a", {"app": "b", "set": {"in": "{prev}"}}]})
    calls, run_step, snap, newest = _fake_engine(tmp_path, {1: (0, None), 2: (0, None)})
    res = ch.run_chain(c, {}, tmp_path / "w", run_step, snap, newest, log=lambda s: None)
    assert res.steps[1].status == "failed" and len(calls) == 1
    assert "didn't leave a file" in res.steps[1].note and "{work}" in res.steps[1].note


# ── saving, listing, sharing ──────────────────────────────────────────────────────────

def test_new_show_list_export_import_rm(tools, capsys):
    pin_all(tools, "subs", "ports")
    capsys.readouterr()
    assert run("chain", "new", "recon", "--param", "target", "--step", "subs", "domain={target}",
               "out={work}/subs.txt", "--step", "ports", "hosts-file={prev}", "report={work}/p.txt") == 0
    assert [c["name"] for c in store.chains()] == ["recon"]
    assert run("chain", "new", "recon", "--step", "subs") == 2          # same name
    assert "already have a chain" in capsys.readouterr().out
    assert run("chain", "list") == 0
    assert run("chain", "show", "rec") == 0                              # a prefix is enough
    out = capsys.readouterr().out
    assert "subs → ports" in out and "hosts-file = {prev}" in out

    f = tools / "recon.json"
    assert run("chain", "export", "recon", "--file", str(f)) == 0
    assert json.loads(f.read_text())["steps"][1]["set"]["hosts-file"] == "{prev}"
    assert run("chain", "rm", "recon") == 0
    assert store.chains() == []
    assert run("chain", "import", str(f)) == 0
    assert [c["name"] for c in store.chains()] == ["recon"]
    assert run("chain", "import", str(f)) == 2                           # already there
    assert run("chain", "import", str(f), "--replace") == 0
    assert len(store.chains()) == 1


def test_new_refuses_unknown_apps_and_bad_references(tools, capsys):
    pin_all(tools, "subs")
    capsys.readouterr()
    assert run("chain", "new", "a", "--step", "nope") == 2
    assert "No saved app called 'nope'" in capsys.readouterr().out
    assert run("chain", "new", "b", "--step", "subs", "domain={zzz}") == 2
    assert "unknown {zzz}" in capsys.readouterr().out
    assert run("chain", "new", "c", "--step", "subs", "oops") == 2        # not name=value
    assert store.chains() == []


def test_import_of_a_broken_file_is_a_clean_error(tools, capsys):
    bad = tools / "bad.json"
    bad.write_text("{not json")
    assert run("chain", "import", str(bad)) == 2
    assert "isn't valid JSON" in capsys.readouterr().out
    bad.write_text(json.dumps({"name": "x", "steps": []}))
    assert run("chain", "import", str(bad)) == 2
    assert run("chain", "import", str(tools / "missing.json")) == 2


def test_apps_can_be_found_by_id_so_renaming_never_breaks_a_chain(tools):
    pin_all(tools, "subs")
    app = store.apps()[0]
    assert cli.find_app(app["id"])["name"] == "subs"


# ── checking before running ───────────────────────────────────────────────────────────

def test_preflight_lists_every_problem_and_runs_nothing(tools, home):
    pin_all(tools, "subs", "risky")
    store.add_chain({"name": "bad", "params": {}, "steps": [
        {"app": "subs", "set": {"nofield": "1"}},
        {"app": "subs", "set": {"domain": "a.com"}},          # `out` is required and missing
        {"app": "ghost", "set": {}},
        {"app": "risky", "set": {}}]})
    work = home / "w"
    c = ch.from_dict(store.chains()[0])
    problems, prepared = chain_cli.preflight(c, {}, work, trust_all=False)
    text = "\n".join(problems)
    assert "no field called nofield" in text and "Its fields: domain, out" in text
    assert "Step 2 (subs): Please fill in:" in text
    assert "No saved app called 'ghost'" in text
    assert not work.exists()


def test_risky_steps_need_a_yes_unless_the_app_is_trusted(tools, home):
    assert run("pin", str(tools / "risky.py"), "--name", "risky", "--no-sandbox") == 0
    c = ch.from_dict({"name": "r", "steps": ["risky"]})
    problems, _ = chain_cli.preflight(c, {}, home / "w", trust_all=False)
    assert problems and "risk" in problems[0]
    assert chain_cli.preflight(c, {}, home / "w", trust_all=True)[0] == []


# ── running for real ──────────────────────────────────────────────────────────────────

def _make_recon(tools):
    pin_all(tools, "subs", "ports")
    assert run("chain", "new", "recon", "--param", "target", "--step", "subs", "domain={target}",
               "out={work}/subs.txt", "--step", "ports", "hosts-file={prev}", "report={work}/ports.txt") == 0


def test_dry_run_shows_each_command_and_runs_nothing(tools, home, capsys):
    _make_recon(tools)
    capsys.readouterr()
    assert run("run-chain", "recon", "--set", "target=example.com", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "Dry run" in out and "--domain example.com" in out and "<result of step 1>" in out
    assert not (home / "home" / "chain-runs").exists()


def test_a_real_chain_hands_a_file_from_one_tool_to_the_next(tools, home, capsys):
    _make_recon(tools)
    out_dir = home / "results"
    capsys.readouterr()
    assert run("run-chain", "recon", "--set", "target=example.com", "--out", str(out_dir)) == 0
    text = capsys.readouterr().out
    assert "2 of 2 step(s) worked" in text
    assert (out_dir / "subs.txt").read_text().split() == ["www.example.com", "api.example.com", "mail.example.com"]
    assert (out_dir / "ports.txt").read_text().splitlines()[0] == "www.example.com: 80,443"
    assert "3 hosts scanned" in (out_dir / "chain.log").read_text()
    rec = store.chains()[0]
    assert rec["last_status"] == "ok" and rec["last_work"] == str(out_dir.resolve())


def test_a_real_failure_stops_and_is_remembered(tools, home, capsys):
    pin_all(tools, "boom", "ports")
    assert run("chain", "new", "f", "--step", "boom", "--step", "ports", "hosts-file=/x", "report=/y") == 0
    capsys.readouterr()
    assert run("run-chain", "f", "--out", str(home / "r")) == 1
    text = capsys.readouterr().out
    assert "exit code 3" in text and "an earlier step failed" in text
    assert store.chains()[0]["last_status"] == "failed"


def test_a_step_that_leaves_no_file_for_prev_is_explained(tools, home, capsys):
    pin_all(tools, "quiet", "ports")
    assert run("chain", "new", "q", "--step", "quiet", "--step", "ports",
               "hosts-file={prev}", "report={work}/p") == 0
    capsys.readouterr()
    assert run("run-chain", "q", "--out", str(home / "r")) == 1
    assert "didn't leave a file" in capsys.readouterr().out


def test_missing_parameter_stops_before_anything_runs(tools, home, capsys):
    _make_recon(tools)
    capsys.readouterr()
    assert run("run-chain", "recon", "--out", str(home / "r")) == 2
    assert "--set target=VALUE" in capsys.readouterr().out
    assert not (home / "r").exists()


def test_old_automatic_run_folders_are_pruned(home, capsys):
    base = home / "home" / "chain-runs" / "recon"
    for n in range(chain_cli.KEEP_RUNS + 4):
        (base / f"20260101-{n:06d}").mkdir(parents=True)
    keep = base / "my-own-folder"
    keep.mkdir()
    chain_cli._prune(base / "20260101-999999")
    left = sorted(p.name for p in base.iterdir())
    assert len(left) == chain_cli.KEEP_RUNS + 1 and "my-own-folder" in left
    assert "20260101-000000" not in left and "Removed 4" in capsys.readouterr().out
