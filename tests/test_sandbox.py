"""Phase 5: the bubblewrap sandbox."""
import http.server
import socket
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from s2gui import sandbox as sb
from s2gui.analyzer import analyze, analyze_source
from s2gui.runner import ScriptRun, build_plan

needs_bwrap = pytest.mark.skipif(not sb.available(), reason="bubblewrap not usable here")


def write(folder: Path, name: str, code: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_text(textwrap.dedent(code))
    return p


def run(script: Path, perms: sb.Permissions, values=None, timeout=60, on_waiting=None, env=None):
    r = analyze(script)
    plan = build_plan(r, values or {})
    out = []
    run = ScriptRun(sys.executable, plan, on_output=lambda t, s: out.append(t),
                    on_waiting=on_waiting or (lambda p: None), timeout=timeout, sandbox=perms,
                    project=script.parent, env=env)
    run.start()
    return run, out


def finish(script, perms, **kw):
    r, out = run(script, perms, **kw)
    res = r.wait()
    return res, "".join(out)


# ---------------------------------------------------------------- pure logic
def test_permissions_roundtrip_and_summary():
    p = sb.Permissions(network=True, read=["/data"], write=[])
    q = sb.Permissions.from_dict(p.to_dict() | {"junk": 1})
    assert q == p
    assert "internet ON" in q.summary(Path("/x")) and "reads /data" in q.summary()
    assert "Not sandboxed" in sb.Permissions(enabled=False).summary()


def test_suggestions_from_analysis():
    r = analyze_source("import requests\nimport tkinter\nimport bleak\nrequests.get('https://x')\n")
    s = sb.suggest(r)
    assert s.network and "requests" in s.network[0]
    assert s.dbus and s.display
    quiet = sb.suggest(analyze_source("print(1)\n"))
    assert not (quiet.network or quiet.dbus or quiet.display)


def test_defaults_downloaded_vs_local(monkeypatch):
    monkeypatch.setattr(sb, "available", lambda: True)
    r = analyze_source("import requests\n")
    d = sb.default_permissions(r, downloaded=True)
    assert d.enabled and d.network
    assert not sb.default_permissions(r, downloaded=False).enabled
    monkeypatch.setattr(sb, "available", lambda: False)
    assert not sb.default_permissions(r, downloaded=True).enabled  # fallback: runs unsandboxed


def test_secrets_stripped_from_env():
    e = sb.sandbox_env({"GITHUB_TOKEN": "x", "OPENAI_API_KEY": "y", "DB_PASSWORD": "z",
                        "SSH_AUTH_SOCK": "/s", "LANG": "C"}, Path("/home/me"))
    assert e == {"LANG": "C", "HOME": "/home/me", "TMPDIR": "/tmp", "S2G_SANDBOX": "1"}


def test_explain_block(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    other = tmp_path / "secret"
    other.mkdir()
    (other / "a.txt").write_text("hidden from the sandbox, but there")
    perms = sb.Permissions()
    b = sb.explain_block("socket.gaierror: [Errno -3] Temporary failure in name resolution", perms, proj)
    assert b.kind == "network"
    assert sb.explain_block("Temporary failure in name resolution",
                            sb.Permissions(network=True), proj) is None
    b = sb.explain_block(f"FileNotFoundError: [Errno 2] No such file or directory: '{other}/a.txt'",
                         perms, proj)
    assert b.kind == "read" and b.path == str(other)
    b = sb.explain_block(f"OSError: [Errno 30] Read-only file system: '{other}/out.txt'",
                         sb.Permissions(read=[str(other)]), proj)
    assert b.kind == "write" and b.path == str(other)
    # inside the project, or really missing: not the sandbox's fault
    assert sb.explain_block(f"No such file or directory: '{proj}/x'", perms, proj) is None
    assert sb.explain_block(f"No such file or directory: '{tmp_path}/nope/x'", perms, proj) is None
    assert sb.explain_block("anything", sb.Permissions(enabled=False), proj) is None


def test_form_paths(tmp_path):
    data = tmp_path / "data.csv"
    data.write_text("x")
    outdir = tmp_path / "out"
    outdir.mkdir()
    r = analyze_source(textwrap.dedent("""
        import argparse
        p = argparse.ArgumentParser()
        p.add_argument("--input-file", type=argparse.FileType("r"))
        p.add_argument("--output-dir")
        a = p.parse_args()
    """))
    kinds = {f.name: f.widget for f in r.inputs}
    vals = {"input_file": str(data), "output_dir": str(outdir)}
    rd, wr = sb.form_paths(r, vals)
    if kinds.get("input_file") == "file":
        assert str(data) in rd
    if kinds.get("output_dir") in ("file", "folder"):
        assert str(outdir) in wr


def test_project_folder_is_origin_root(tmp_path):
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / ".s2g-origin.json").write_text("{}")
    s = write(tmp_path / "repo" / "tools", "x.py", "print(1)\n")
    assert sb.project_folder(s) == (tmp_path / "repo").resolve()
    s2 = write(tmp_path / "plain", "y.py", "print(1)\n")
    assert sb.project_folder(s2) == s2.parent.resolve()


# ---------------------------------------------------------------- real bwrap runs
@needs_bwrap
def test_only_project_is_visible(tmp_path):
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "s.txt").write_text("hush")
    s = write(tmp_path / "proj", "peek.py", f"""
        import os
        from pathlib import Path
        Path("made.txt").write_text("ok")
        print("HOME", sorted(os.listdir(os.environ["HOME"])))
        print("SANDBOX", os.environ.get("S2G_SANDBOX"))
        print(open("{secret}/s.txt").read())
    """)
    res, out = finish(s, sb.Permissions())
    assert (s.parent / "made.txt").read_text() == "ok"       # project is writable
    assert "SANDBOX 1" in out
    # fresh home: nothing in it except the mount point for Python itself, when the
    # interpreter's venv lives under the real home (e.g. ~/Downloads/s2g/.venv)
    home = Path.home().resolve()
    allowed = {d.relative_to(home).parts[0] for d in sb._python_dirs(sys.executable)
               if d.is_relative_to(home)}
    seen = eval(out.split("HOME ", 1)[1].splitlines()[0])
    assert set(seen) <= allowed, (seen, allowed)
    assert not res.success
    assert res.blocked and res.blocked.kind == "read" and res.blocked.path == str(secret)
    # allowed -> works
    res, out = finish(s, sb.Permissions(read=[str(secret)]))
    assert res.success and "hush" in out


@needs_bwrap
def test_read_only_folder_blocks_writes(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    s = write(tmp_path / "proj", "w.py", f"open('{shared}/o.txt', 'w').write('x')\n")
    res, _ = finish(s, sb.Permissions(read=[str(shared)]))
    assert res.blocked and res.blocked.kind == "write"
    res, _ = finish(s, sb.Permissions(write=[str(shared)]))
    assert res.success and (shared / "o.txt").exists()


@needs_bwrap
def test_network_off_and_on(tmp_path):
    srv = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        s = write(tmp_path / "proj", "net.py", f"""
            import socket
            c = socket.create_connection(("127.0.0.1", {port}), timeout=5)
            print("CONNECTED")
        """)
        res, out = finish(s, sb.Permissions(network=False))
        assert not res.success and "CONNECTED" not in out
        res, out = finish(s, sb.Permissions(network=True))
        assert res.success and "CONNECTED" in out, out
    finally:
        srv.shutdown()


@needs_bwrap
def test_dns_failure_is_explained(tmp_path):
    s = write(tmp_path / "proj", "dns.py", "import socket\nsocket.getaddrinfo('example.com', 80)\n")
    res, _ = finish(s, sb.Permissions(network=False))
    assert res.blocked and res.blocked.kind == "network"


@needs_bwrap
def test_interactive_input_through_sandbox(tmp_path):
    s = write(tmp_path / "proj", "ask.py", """
        name = input("Name? ")
        print("hello", name)
    """)
    ref = {}
    r, out = run(s, sb.Permissions(), on_waiting=lambda p: ref["r"].send_input("Sosa"))
    ref["r"] = r
    res = r.wait()
    assert res.success and "hello Sosa" in "".join(out)


@needs_bwrap
def test_stop_kills_sandboxed_script(tmp_path):
    s = write(tmp_path / "proj", "loop.py", """
        import time
        print("started", flush=True)
        while True:
            time.sleep(0.1)
    """)
    r, out = run(s, sb.Permissions())
    end = time.time() + 20
    while "started" not in "".join(out) and time.time() < end:
        time.sleep(0.05)
    r.stop(grace=1.0)
    res = r.wait()
    assert res.stopped_by_user
    assert r.proc.poll() is not None


@needs_bwrap
def test_secrets_not_visible_inside(tmp_path):
    s = write(tmp_path / "proj", "env.py", "import os\nprint('TOK', os.environ.get('MY_TOKEN'))\n")
    import os
    res, out = finish(s, sb.Permissions(), env=dict(os.environ, MY_TOKEN="abc"))
    assert res.success and "TOK None" in out


def test_quiet_network_block():
    log = "[ERROR] Error with dork. Exception HTTPSConnectionPool(host='www.google.com'): Max retries " \
          "exceeded (Caused by NameResolutionError: Failed to resolve 'www.google.com')"
    assert sb.quiet_network_block(log, sb.Permissions()).kind == "network"
    assert sb.quiet_network_block(log, sb.Permissions(network=True)) is None
    assert sb.quiet_network_block("all good", sb.Permissions()) is None


@needs_bwrap
def test_script_that_swallows_network_errors(tmp_path):
    # like pagodo: catches the error, logs it, exits 0 with no results
    s = write(tmp_path / "proj", "quiet.py", """
        import socket
        try:
            socket.getaddrinfo("example.com", 443)
        except Exception as e:
            print("[ERROR] lookup failed:", e)
        print("Total URLs found: 0")
    """)
    res, _ = finish(s, sb.Permissions())
    assert res.success and res.blocked and res.blocked.kind == "network"


def test_output_named_only_by_help_gets_write_access(tmp_path):
    from s2gui.analyzer import analyze
    from s2gui import sandbox as sb
    p = tmp_path / "d.py"
    p.write_text("import argparse\nap = argparse.ArgumentParser()\n"
                 "ap.add_argument('-j', '--json', help='save the output to a JSON file')\n"
                 "ap.add_argument('--words', help='read names from this wordlist file')\nap.parse_args()\n")
    r = analyze(str(p))
    out_dir = tmp_path / "scans"
    out_dir.mkdir()
    wl = tmp_path / "w.txt"
    wl.write_text("a")
    rd, wr = sb.form_paths(r, {"json": str(out_dir / "out.json"), "words": str(wl)})
    assert wr == [str(out_dir)] and rd == [str(wl)]


def test_blocked_create_suggests_allow_write(tmp_path):
    from s2gui import sandbox as sb
    perms = sb.Permissions(enabled=True)
    target = tmp_path / "out.json"
    err = f"FileNotFoundError: [Errno 2] No such file or directory: '{target}'"
    b = sb.explain_block(err, perms, tmp_path / "proj")
    assert b and b.kind == "write" and b.path == str(tmp_path)
