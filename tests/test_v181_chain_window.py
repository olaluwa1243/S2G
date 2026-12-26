"""1.8.1: chains in the window, the AI builder, and the CLI fixes (Ctrl+C label, output warnings)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from s2gui import __main__ as cli  # noqa: E402
from s2gui import ai, chain_ai, chain_cli  # noqa: E402
from s2gui import chains as ch  # noqa: E402
from s2gui.gui import store  # noqa: E402
from s2gui.gui.chains import BuilderDialog, ChainsGrid, RunChainDialog  # noqa: E402

from test_v180_chains import BOOM, PORTS, QUIET, SUBS, pin_all, run  # noqa: E402,F401


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "userhome"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "userhome"))
    (tmp_path / "userhome").mkdir()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    return tmp_path


@pytest.fixture
def tools(home):
    d = home / "tools"
    d.mkdir()
    for name, src in (("subs", SUBS), ("ports", PORTS), ("boom", BOOM), ("quiet", QUIET)):
        (d / f"{name}.py").write_text(src)
    return d


WRITER = SUBS.replace('"--out"', '"--output-file"').replace("a.out", "a.output_file")
READER = PORTS.replace('"--report"', '"--output-file"').replace("a.report", "a.output_file")


@pytest.fixture
def writers(home):
    d = home / "w"
    d.mkdir()
    (d / "writer.py").write_text(WRITER)
    (d / "reader.py").write_text(READER)
    return d


@pytest.fixture
def recon(tools):
    pin_all(tools, "subs", "ports")
    assert run("chain", "new", "recon", "--param", "target", "--step", "subs", "domain={target}",
               "out={work}/subs.txt", "--step", "ports", "hosts-file={prev}", "report={work}/ports.txt") == 0
    return store.chains()[0]


def wait_for(app, cond, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


# ── Home ──────────────────────────────────────────────────────────────────────────────

def test_home_offers_chains_once_there_are_apps_to_link(qapp, home, tools):
    from s2gui.gui.window import MainWindow
    w = MainWindow()
    w.show()
    w.home.refresh()
    assert w.home.chains_row.isHidden()                # nothing pinned yet, nothing to chain
    pin_all(tools, "subs")
    w.home.refresh()
    assert not w.home.chains_row.isHidden() and not w.home.chain_hint.isHidden()
    assert w.home.chains.isHidden()                    # the hint is there, but no tiles yet
    pin_all(tools, "ports")
    run("chain", "new", "r", "--step", "subs", "domain=a.com", "out=/tmp/x", "--step", "ports",
        "hosts-file={prev}", "report=/tmp/y")
    w.home.refresh()
    assert w.home.chain_hint.isHidden() and not w.home.chains.isHidden()
    tile_text = [b.text() for b in w.home.chains.findChildren(type(w.home.chains.grid.itemAt(0).widget()))]
    assert any("r" in t and "subs → ports" in t for t in tile_text)
    w.close()


def test_grid_delete_and_menu_targets_exist(qapp, home, recon):
    g = ChainsGrid()
    g.refresh()
    assert g.grid.count() == 1
    g.delete(recon["id"])
    assert store.chains() == [] and g.grid.count() == 0


# ── run dialog ────────────────────────────────────────────────────────────────────────

def test_run_dialog_asks_for_required_parameters_first(qapp, home, recon):
    d = RunChainDialog(recon["id"])
    d.start(dry=False)
    assert "Fill in: target" in d.status.text() and d.worker is None


def test_run_dialog_checks_then_runs_for_real(qapp, home, recon):
    d = RunChainDialog(recon["id"])
    d.fields["target"].setText("example.com")
    d.start(dry=True)
    assert wait_for(qapp, lambda: d.worker and not d.worker.isRunning() and "Looks good" in d.status.text())
    assert "Looks good" in d.status.text() and "<result of step 1>" in d.log.toPlainText()
    assert store.chains()[0]["last_run"] is None          # a check runs nothing

    d.start(dry=False)
    assert wait_for(qapp, lambda: d.worker and not d.worker.isRunning() and d.status.text() == "✅ Done.")
    text = d.log.toPlainText()
    assert d.status.text() == "✅ Done." and "2 of 2 step(s) worked" in text
    assert "\x1b" not in text
    rec = store.chains()[0]
    assert rec["last_status"] == "ok" and d.open_btn.isEnabled()
    assert (Path(rec["last_work"]) / "ports.txt").is_file()
    assert store.setting(f"chain_params:{recon['id']}")["target"] == "example.com"   # remembered


def test_run_dialog_shows_a_failed_step(qapp, home, tools):
    pin_all(tools, "boom")
    run("chain", "new", "bad", "--step", "boom")
    d = RunChainDialog(store.chains()[0]["id"])
    d.start(dry=False)
    assert wait_for(qapp, lambda: d.worker and not d.worker.isRunning() and "a step failed" in d.status.text())
    assert "a step failed" in d.status.text() and "exit code 3" in d.log.toPlainText()
    assert d.run_btn.isEnabled() and not d.stop_btn.isEnabled()


# ── builder ───────────────────────────────────────────────────────────────────────────

GOOD = {"name": "recon2", "params": {"target": ""}, "steps": [
    {"app": "subs", "set": {"domain": "{target}", "out": "{work}/subs.txt"}},
    {"app": "ports", "set": {"hosts-file": "{prev}", "report": "{work}/ports.txt"}}]}


def test_builder_only_saves_a_chain_that_checks_out(qapp, home, tools):
    pin_all(tools, "subs", "ports")
    d = BuilderDialog()
    d.text.setPlainText("{not json")
    d.check()
    assert wait_for(qapp, lambda: "Fix these" in d.status.text())
    assert not d.save_btn.isEnabled()

    bad = json.loads(json.dumps(GOOD))
    bad["steps"][0]["set"] = {"nofield": "1"}
    d.text.setPlainText(json.dumps(bad))
    d.check()
    assert wait_for(qapp, lambda: "no field called nofield" in d.status.text())
    assert not d.save_btn.isEnabled()

    d.text.setPlainText(json.dumps(GOOD))
    d.check()
    assert wait_for(qapp, lambda: "Looks good" in d.status.text())
    assert d.save_btn.isEnabled()
    d.text.setPlainText(json.dumps(GOOD) + " ")            # editing again needs a new check
    assert not d.save_btn.isEnabled()
    d.check()
    assert wait_for(qapp, lambda: d.save_btn.isEnabled())
    d.save()
    assert [c["name"] for c in store.chains()] == ["recon2"]


def test_builder_editing_a_chain_updates_it_in_place(qapp, home, recon):
    d = BuilderDialog(edit_id=recon["id"])
    data = json.loads(d.text.toPlainText())
    data["description"] = "new words"
    d.text.setPlainText(json.dumps(data))
    d.check()
    assert wait_for(qapp, lambda: d.save_btn.isEnabled())
    d.save()
    [rec] = store.chains()
    assert rec["id"] == recon["id"] and rec["description"] == "new words"


def test_builder_drafts_with_ai_and_shows_the_result_unsaved(qapp, home, tools, monkeypatch):
    pin_all(tools, "subs", "ports")
    monkeypatch.setattr(ai, "load", lambda: ai.AIConfig("ollama", "", "llama3.2", ""))
    monkeypatch.setattr(chain_ai.ai, "ask", lambda cfg, prompt, system="", max_tokens=0: json.dumps(GOOD))
    d = BuilderDialog()
    d.goal.setPlainText("find subdomains then scan them")
    d.draft()
    assert wait_for(qapp, lambda: "Looks good" in d.status.text())
    assert json.loads(d.text.toPlainText())["name"] == "recon2"
    assert store.chains() == []                             # a draft is never saved by itself
    assert d.save_btn.isEnabled()


def test_builder_without_ai_explains_and_still_lets_you_write_it(qapp, home, tools, monkeypatch):
    pin_all(tools, "subs")
    monkeypatch.setattr(ai, "load", lambda: ai.AIConfig("", "", "", ""))
    d = BuilderDialog()
    d.draft()
    assert "AI isn't set up" in d.status.text()


# ── the AI drafter itself ─────────────────────────────────────────────────────────────

def _cfg():
    return ai.AIConfig("ollama", "", "llama3.2", "")


def test_catalog_has_names_and_fields_but_never_saved_values(writers, home):
    assert run("pin", str(writers / "writer.py"), "--name", "writer", "--no-sandbox", "--i-trust-this",
               "--set", "domain=SECRET-CLIENT.example") == 0
    cat = chain_ai.app_catalog()
    assert cat[0]["app"] == "writer" and {f["name"] for f in cat[0]["fields"]} == {"domain", "output_file"}
    assert any(f.get("saves_a_file") for f in cat[0]["fields"])
    assert "SECRET-CLIENT" not in json.dumps(cat) and "SECRET-CLIENT" not in chain_ai.build_prompt("go", cat)


def test_draft_accepts_fenced_json_and_chatter(tools, home):
    pin_all(tools, "subs", "ports")
    answer = "Sure! Here you go:\n```json\n" + json.dumps(GOOD) + "\n```\nHope that helps."
    d = chain_ai.draft(_cfg(), "scan", ask=lambda *a, **k: answer)
    assert d.ok and d.chain["name"] == "recon2"


def test_draft_gets_one_chance_to_fix_its_mistakes(tools, home):
    pin_all(tools, "subs", "ports")
    wrong = json.loads(json.dumps(GOOD))
    wrong["steps"][1]["set"]["hosts-file"] = "{typo}"
    prompts = []

    def ask(cfg, prompt, **k):
        prompts.append(prompt)
        return json.dumps(wrong if len(prompts) == 1 else GOOD)

    d = chain_ai.draft(_cfg(), "scan", ask=ask)
    assert d.ok and len(prompts) == 2
    assert "unknown {typo}" in prompts[1] and "Your last answer was" in prompts[1]


def test_draft_gives_up_after_the_retry_and_says_what_is_wrong(tools, home):
    pin_all(tools, "subs")
    d = chain_ai.draft(_cfg(), "x", ask=lambda *a, **k: json.dumps({"name": "x", "steps": [{"app": "ghost"}]}))
    assert not d.ok and any("ghost" in p for p in d.problems) and d.chain is not None


def test_draft_handles_nonsense_a_refusal_and_a_down_ai(tools, home):
    pin_all(tools, "subs")
    nonsense = chain_ai.draft(_cfg(), "x", ask=lambda *a, **k: "I think you should try nmap")
    assert not nonsense.ok and "valid JSON" in nonsense.problems[0] and nonsense.chain is None
    cant = chain_ai.draft(_cfg(), "x", ask=lambda *a, **k: json.dumps({"error": "no web tool is pinned"}))
    assert cant.error == "no web tool is pinned"

    def down(*a, **k):
        raise ai.AIError("Couldn't reach localhost:11434")
    assert "Couldn't reach" in chain_ai.draft(_cfg(), "x", ask=down).error
    assert "Say what" in chain_ai.draft(_cfg(), "  ", ask=down).error


def test_draft_needs_apps_to_chain(home):
    assert "no saved apps" in chain_ai.draft(_cfg(), "scan things", ask=lambda *a, **k: "{}").error


# ── CLI fixes ─────────────────────────────────────────────────────────────────────────

def test_ctrl_c_is_reported_as_stopped_not_a_crash(tools, home, capsys, monkeypatch):
    pin_all(tools, "quiet")
    run("chain", "new", "s", "--step", "quiet", "--step", "quiet")

    def fake_run(ns):
        ns.stopped_by_user = True
        return -2

    monkeypatch.setattr(cli, "cmd_run", fake_run)
    capsys.readouterr()
    assert run("run-chain", "s", "--out", str(home / "r")) == 130
    out = capsys.readouterr().out
    assert "Stopped by you" in out and "💥" not in out
    assert store.chains()[0]["last_status"] == "stopped"


def test_output_paths_outside_the_run_folder_are_warned_about(writers, home, capsys):
    for n in ("writer", "reader"):
        assert run("pin", str(writers / f"{n}.py"), "--name", n, "--no-sandbox", "--i-trust-this") == 0
    run("chain", "new", "w", "--step", "writer", "domain=a.com", "output-file=/tmp/elsewhere.txt",
        "--step", "reader", "hosts-file={prev}", "output-file=relative.txt")
    capsys.readouterr()
    assert run("run-chain", "w", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "writes to /tmp/elsewhere.txt, outside the run folder" in out
    assert "relative path (relative.txt)" in out and "{work}/relative.txt" in out
    capsys.readouterr()
    run("chain", "new", "w2", "--step", "writer", "domain=a.com", "output-file={work}/ok.txt")
    run("run-chain", "w2", "--dry-run")
    assert "⚠️" not in capsys.readouterr().out
