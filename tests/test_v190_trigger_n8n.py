"""1.9.0: the local trigger (so n8n can run chains) and the n8n helper."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from s2gui import n8n, n8n_cli, trigger  # noqa: E402
from s2gui.gui import store  # noqa: E402

from test_v180_chains import BOOM, PORTS, RISKY, SUBS, pin_all, run  # noqa: E402,F401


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
    for name, src in (("subs", SUBS), ("ports", PORTS), ("boom", BOOM), ("risky", RISKY)):
        (d / f"{name}.py").write_text(src)
    return d


@pytest.fixture
def recon(tools):
    pin_all(tools, "subs", "ports")
    assert run("chain", "new", "recon", "--param", "target", "--step", "subs", "domain={target}",
               "out={work}/subs.txt", "--step", "ports", "hosts-file={prev}", "report={work}/ports.txt") == 0


@pytest.fixture
def srv(home):
    s = trigger.TriggerServer(port_=0, secret="s3cret")
    s.start()
    yield s
    s.stop()


def call(srv, path, method="GET", body=None, token="s3cret", headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{srv.port}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


# ── safety ────────────────────────────────────────────────────────────────────────────

def test_listens_on_this_computer_only(srv):
    assert srv.httpd.server_address[0] == "127.0.0.1"


def test_no_token_or_wrong_token_is_refused(srv):
    assert call(srv, "/health", token=None)[0] == 401
    assert call(srv, "/chains", token="nope")[0] == 401
    assert call(srv, "/health")[0] == 200


def test_browsers_and_odd_host_names_are_refused(srv):
    assert call(srv, "/chains", headers={"Origin": "http://evil.example"})[0] == 403
    assert call(srv, "/chains", headers={"Host": "evil.example"})[0] == 403


def test_it_only_runs_declared_parameters_and_saved_chains(srv, recon):
    assert call(srv, "/chains/ghost/run", "POST", {})[0] == 404
    code, out = call(srv, "/chains/recon/run", "POST", {"params": {"nope": "x"}})
    assert code == 400 and "no parameter called nope" in out["error"]
    code, out = call(srv, "/chains/recon/run", "POST", {"params": {}})
    assert code == 400 and "target" in out["error"]
    assert call(srv, "/chains/recon/run", "POST", {"params": {"target": ["a"]}})[0] == 400
    assert call(srv, "/chains/recon/run", "POST", [1])[0] == 400
    assert srv.service.jobs == {}                          # nothing started by any of those


def test_the_token_is_made_once_and_can_be_replaced(home):
    t = trigger.token()
    assert t == trigger.token() and len(t) >= 24
    assert trigger.new_token() != t


# ── running ───────────────────────────────────────────────────────────────────────────

def test_lists_chains_with_their_parameters(srv, recon):
    code, out = call(srv, "/chains")
    assert code == 200 and out["chains"][0]["name"] == "recon"
    assert out["chains"][0]["params"] == {"target": ""} and out["chains"][0]["steps"] == ["subs", "ports"]


def test_run_and_wait_returns_the_result_and_files(srv, recon):
    code, out = call(srv, "/chains/recon/run?wait=1", "POST", {"params": {"target": "example.com"}})
    assert code == 200 and out["status"] == "ok" and out["exit_code"] == 0
    assert set(out["files"]) >= {"subs.txt", "ports.txt", "chain.log"}
    assert "2 of 2 step(s) worked" in out["output_tail"]
    assert store.chains()[0]["last_status"] == "ok"


def test_run_without_wait_can_be_polled(srv, recon):
    import time
    code, out = call(srv, "/chains/recon/run", "POST", {"params": {"target": "example.com"}})
    assert code == 202 and out["status"] == "running"
    for _ in range(300):
        code, out2 = call(srv, f"/jobs/{out['job']}")
        if out2["status"] != "running":
            break
        time.sleep(0.2)
    assert out2["status"] == "ok"
    assert call(srv, "/jobs/deadbeef")[0] == 404


def test_a_failing_chain_reports_failed(srv, tools):
    pin_all(tools, "boom")
    run("chain", "new", "bad", "--step", "boom")
    code, out = call(srv, "/chains/bad/run?wait=1", "POST", {})
    assert code == 200 and out["status"] == "failed" and out["exit_code"] != 0


def test_risky_tools_are_never_run_from_the_trigger(srv, tools):
    assert run("pin", str(tools / "risky.py"), "--name", "risky", "--no-sandbox") == 0   # not marked trusted
    run("chain", "new", "r", "--step", "risky")
    code, out = call(srv, "/chains/r/run?wait=1", "POST", {})
    assert out["status"] == "failed" and "risky" in out["output_tail"].lower()
    assert store.chains()[0].get("last_status") != "ok"


def test_apps_you_marked_trusted_do_run(srv, tools):
    pin_all(tools, "risky")                                  # pinned with --i-trust-this: your decision
    run("chain", "new", "t", "--step", "risky")
    assert call(srv, "/chains/t/run?wait=1", "POST", {})[1]["status"] == "ok"


def test_too_many_at_once_is_refused(srv, recon, monkeypatch):
    monkeypatch.setattr(srv.service, "running", lambda: trigger.MAX_RUNNING)
    code, out = call(srv, "/chains/recon/run", "POST", {"params": {"target": "a.com"}})
    assert code == 429


# ── n8n helper ────────────────────────────────────────────────────────────────────────

def test_mode_choice_is_honest(monkeypatch):
    monkeypatch.setattr(n8n.sys, "platform", "linux")
    for d, n, want in ((True, True, "docker"), (False, True, "node"), (True, False, "docker")):
        monkeypatch.setattr(n8n, "have_docker", lambda d=d: d)
        monkeypatch.setattr(n8n, "have_node", lambda n=n: n)
        assert n8n.choose_mode()[0] == want
    monkeypatch.setattr(n8n, "have_docker", lambda: False)
    monkeypatch.setattr(n8n, "have_node", lambda: False)
    mode, why = n8n.choose_mode()
    assert mode is None and "Install Docker or Node" in why
    monkeypatch.setattr(n8n, "have_docker", lambda: True)
    monkeypatch.setattr(n8n.sys, "platform", "win32")
    mode, why = n8n.choose_mode()
    assert mode is None and "Install Node.js" in why
    monkeypatch.setattr(n8n, "have_node", lambda: True)
    assert n8n.choose_mode()[0] == "node"


def test_docker_command_keeps_n8n_on_this_computer():
    cmd = n8n.docker_run_cmd()
    assert "--network" in cmd and "host" in cmd
    assert "N8N_LISTEN_ADDRESS=127.0.0.1" in cmd
    assert not any(c.startswith("-p") or c == "-p" for c in cmd)      # nothing published to the network
    assert "-v" in cmd and n8n.IMAGE == cmd[-1]


def test_node_env_binds_to_localhost(home):
    env = n8n.node_env()
    assert env["N8N_LISTEN_ADDRESS"] == "127.0.0.1" and env["N8N_USER_FOLDER"].startswith(str(home))


def test_workflow_template_is_importable_json(recon):
    wf = n8n.workflow_template(store.chains()[0], 5679, "tok123")
    assert [n["type"] for n in wf["nodes"]] == ["n8n-nodes-base.manualTrigger", "n8n-nodes-base.httpRequest"]
    http = wf["nodes"][1]["parameters"]
    assert http["url"] == "http://127.0.0.1:5679/chains/recon/run?wait=1" and http["method"] == "POST"
    assert http["headerParameters"]["parameters"][0]["value"] == "Bearer tok123"
    assert json.loads(http["jsonBody"]) == {"params": {"target": "YOUR_TARGET"}}
    assert wf["connections"]["Start"]["main"][0][0]["node"] == wf["nodes"][1]["name"]
    json.dumps(wf)


def test_template_url_handles_spaces_in_names(tools):
    pin_all(tools, "subs")
    run("chain", "new", "my chain", "--step", "subs", "domain=a.com", "out={work}/x.txt")
    wf = n8n.workflow_template(store.chains()[0], 5679, "t")
    assert "/chains/my%20chain/run" in wf["nodes"][1]["parameters"]["url"]


def test_cli_template_and_token(recon, capsys):
    assert run_n8n("n8n", "template", "recon") == 0
    wf = json.loads(capsys.readouterr().out)
    assert wf["name"] == "S2G: recon" and trigger.token() in json.dumps(wf)
    assert run_n8n("n8n", "template", "ghost") == 1
    assert run_n8n("n8n", "token") == 0 and trigger.token() in capsys.readouterr().out


def run_n8n(*argv) -> int:
    from s2gui import __main__ as cli
    return n8n_cli.cmd_n8n(cli.build_parser().parse_args(list(argv)))


def test_setup_says_so_when_nothing_is_installed(monkeypatch):
    monkeypatch.setattr(n8n, "have_docker", lambda: False)
    monkeypatch.setattr(n8n, "have_node", lambda: False)
    lines = []
    assert n8n.install(lines.append) is False and "Install Docker or Node" in lines[0]


def test_docker_setup_runs_the_container_command(monkeypatch):
    monkeypatch.setattr(n8n.sys, "platform", "linux")
    monkeypatch.setattr(n8n, "have_docker", lambda: True)
    monkeypatch.setattr(n8n, "docker_exists", lambda: False)
    seen = []
    monkeypatch.setattr(n8n, "_stream", lambda cmd, say, **k: (seen.append(cmd), 0)[1])
    monkeypatch.setattr(n8n, "wait_until_up", lambda say, seconds=90: True)
    assert n8n.install(lambda s: None) is True and seen[0][:3] == ["docker", "run", "-d"]


# ── window ────────────────────────────────────────────────────────────────────────────

def test_n8n_window_toggles_the_trigger_and_copies_a_workflow(qapp, recon, monkeypatch):
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QMessageBox
    from s2gui.gui.n8n_dialog import N8nDialog
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(n8n, "is_up", lambda timeout=0.6: False)
    monkeypatch.setattr(n8n, "installed", lambda: None)
    monkeypatch.setattr(trigger, "port", lambda: 0)
    d = N8nDialog()
    try:
        assert trigger.current() is None and "Off" in d.trig_info.text()
        d.trig.setChecked(True)
        assert trigger.current() is not None and store.setting("trigger_on") is True
        assert "Trigger on http://127.0.0.1:" in d.trig_info.text()
        d._copy()
        wf = json.loads(QGuiApplication.clipboard().text())
        assert wf["name"] == "S2G: recon" and f":{trigger.current().port}/" in json.dumps(wf)
        d.trig.setChecked(False)
        assert trigger.current() is None and store.setting("trigger_on") is False
    finally:
        trigger.turn_off()
        d.timer.stop()


def test_home_has_the_n8n_buttons(qapp, home):
    from s2gui.gui.window import MainWindow
    w = MainWindow()
    assert w.home.n8n_btn.text() == "⚡ n8n" and "n8n" in w.home.chain_n8n_btn.text()
    w.close()
