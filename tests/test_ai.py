"""AI crash translator, against a fake AI server (no real network, no real keys)."""
import json
import os
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from s2gui import ai


class FakeAI(BaseHTTPRequestHandler):
    seen: list = []
    status = 200

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        FakeAI.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        if FakeAI.status != 200:
            self.send_response(FakeAI.status)
            self.end_headers()
            self.wfile.write(json.dumps({"error": {"message": "invalid x-api-key"}}).encode())
            return
        text = "**What happened**\nIt divided by zero.\n\n**Why**\nCount was 0.\n\n**How to fix it**\n1. Set count above 0."
        if self.path == "/v1/messages":
            out = {"content": [{"type": "text", "text": text}]}
        elif self.path.endswith("/chat/completions"):
            out = {"choices": [{"message": {"content": text}}]}
        elif self.path == "/api/chat":
            out = {"message": {"content": text}}
        else:
            self.send_response(404)
            self.end_headers()
            return
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def fake(monkeypatch, tmp_path):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    FakeAI.seen = []
    FakeAI.status = 200
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeAI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


CRASHER = ("import argparse\nap = argparse.ArgumentParser()\nap.add_argument('--count', type=int, default=0)\n"
           "ap.add_argument('--password')\na = ap.parse_args()\nprint('working')\nprint(10 / a.count)\n")


@pytest.mark.parametrize("provider,path", [("anthropic", "/v1/messages"), ("openai", "/v1/chat/completions"),
                                           ("ollama", "/api/chat")])
def test_each_provider(fake, provider, path):
    url = fake + ("/v1" if provider == "openai" else "")
    cfg = ai.AIConfig(provider, "sk-test-123456789012345" if provider != "ollama" else "", "m1", url)
    text = ai.ask(cfg, "hello")
    assert "divided by zero" in text
    p, headers, body = FakeAI.seen[-1]
    assert p == path and body["model"] == "m1"
    if provider == "anthropic":
        assert headers["x-api-key"] == "sk-test-123456789012345" and body["system"]
    if provider == "openai":
        assert headers["authorization"] == "Bearer sk-test-123456789012345"


def test_bad_key_is_explained(fake):
    FakeAI.status = 401
    with pytest.raises(ai.AIError) as e:
        ai.ask(ai.AIConfig("anthropic", "bad", "", fake), "hi")
    assert "401" in str(e.value) and "rejected" in str(e.value)


def test_not_set_up_and_unreachable(fake):
    with pytest.raises(ai.AIError):
        ai.ask(ai.AIConfig(), "hi")
    with pytest.raises(ai.AIError) as e:
        ai.ask(ai.AIConfig("ollama", "", "", "http://127.0.0.1:1"), "hi")
    assert "Couldn't reach" in str(e.value)


def test_settings_saved_privately(fake):
    ai.save(ai.AIConfig("openai", "sk-secret-abcdefghijkl", "gpt-x", ""))
    f = ai._file()
    assert stat.S_IMODE(os.stat(f).st_mode) == 0o600
    c = ai.load()
    assert c.provider == "openai" and c.key == "sk-secret-abcdefghijkl" and c.model_name == "gpt-x"
    assert c.url == "https://api.openai.com/v1"
    ai.clear()
    assert not ai.load().ready


def test_env_key_works_without_saving(fake, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-env-123456")
    c = ai.AIConfig("anthropic")
    assert c.ready and c.key == "sk-ant-from-env-123456"


def test_prompt_has_code_and_masks_secrets(tmp_path):
    from s2gui.runner.crash import parse_traceback
    p = tmp_path / "calc.py"
    p.write_text(CRASHER)
    err = (f'Traceback (most recent call last):\n  File "{p}", line 7, in <module>\n'
           "    print(10 / a.count)\nZeroDivisionError: division by zero\n")
    crash = parse_traceback(err, "calc.py")
    prompt = ai.build_prompt(script=str(p), command="python calc.py --password hunter22 --count 0",
                             errors=err + "\nAPI token=abc123xyz sk-ant-api03-SECRETSECRETSECRET",
                             output="working", crash=crash, secrets=("hunter22",), sandboxed=True)
    assert ">>    7 | print(10 / a.count)" in prompt
    assert "ZeroDivisionError" in prompt and "sandbox" in prompt
    assert "hunter22" not in prompt and "abc123xyz" not in prompt and "SECRETSECRET" not in prompt


def _cli(monkeypatch, capsys, *args):
    from s2gui import __main__ as cli
    monkeypatch.setattr(sys, "argv", ["s2g", *args])
    with pytest.raises(SystemExit) as e:
        cli.main()
    return e.value.code, capsys.readouterr().out


def test_cli_setup_and_explain(fake, tmp_path, monkeypatch, capsys):
    code, out = _cli(monkeypatch, capsys, "ai")
    assert "not set up" in out
    code, out = _cli(monkeypatch, capsys, "ai", "setup", "--provider", "anthropic",
                     "--key", "sk-ant-test-1234567890", "--url", fake)
    assert code == 0 and "The AI answered" in out and "sk-ant-test-1234567890" not in out, out
    code, out = _cli(monkeypatch, capsys, "ai")
    assert "Anthropic" in out and "sk-ant" in out and "1234567890" not in out
    p = tmp_path / "calc.py"
    p.write_text(CRASHER)
    code, out = _cli(monkeypatch, capsys, "run", str(p), "--set", "password=hunter22", "--explain",
                     "--no-vuln-check", "--no-sandbox")
    assert code != 0 and "Crashed" in out and "Asking Anthropic" in out and "divided by zero" in out, out
    sent = FakeAI.seen[-1][2]["messages"][0]["content"]
    assert "hunter22" not in sent and "ZeroDivisionError" in sent
    n = len(FakeAI.seen)
    code, out = _cli(monkeypatch, capsys, "run", str(p), "--no-explain", "--no-vuln-check", "--no-sandbox")
    assert len(FakeAI.seen) == n and "Asking" not in out
    code, out = _cli(monkeypatch, capsys, "ai", "off")
    assert not ai.load().provider


def test_command_preview_hides_passwords(tmp_path):
    from s2gui.analyzer import analyze
    from s2gui.runner import build_plan
    p = tmp_path / "calc.py"
    p.write_text(CRASHER)
    plan = build_plan(analyze(str(p)), {"password": "hunter22", "count": 3})
    assert "hunter22" not in plan.preview and "••••" in plan.preview
    assert "hunter22" in plan.args  # the script still gets the real value


def test_ctrl_c_at_key_prompt_is_quiet(monkeypatch, tmp_path, capsys):
    """v0.9.1: pressing Ctrl+C at the hidden key prompt cancels cleanly, no traceback, nothing saved."""
    import argparse
    import getpass

    from s2gui import ai
    from s2gui.__main__ import cmd_ai

    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    for env in ai.KEY_ENV.values():
        monkeypatch.delenv(env, raising=False)

    def boom(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(getpass, "getpass", boom)
    a = argparse.Namespace(action="setup", provider="openai", key=None, model=None, url=None)
    assert cmd_ai(a) == 2
    assert "Cancelled" in capsys.readouterr().out
    assert not ai.load().provider


def test_ctrl_c_at_provider_menu_is_quiet(monkeypatch, tmp_path, capsys):
    import argparse
    import builtins

    from s2gui.__main__ import cmd_ai

    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))

    def boom(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(builtins, "input", boom)
    a = argparse.Namespace(action="setup", provider=None, key=None, model=None, url=None)
    assert cmd_ai(a) == 2
    assert "Cancelled" in capsys.readouterr().out
