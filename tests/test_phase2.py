import json
import os
import socket
import sys
import textwrap
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from s2gui.analyzer import analyze, analyze_source
from s2gui.envbuilder import BlockedError, build_env, check_tools, check_vulnerabilities
from s2gui.runner import MissingValueError, ScriptRun, build_plan
from s2gui.runner.crash import parse_traceback

S = Path(__file__).parent / "samples"


@pytest.fixture(autouse=True)
def s2g_home(tmp_path, monkeypatch):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "s2ghome"))


def write(tmp_path, name, code):
    p = tmp_path / name
    p.write_text(textwrap.dedent(code))
    return p


def online(host="pypi.org"):
    try:
        socket.create_connection((host, 443), timeout=3).close()
        return True
    except OSError:
        return False


def run_script(path, values=None, answers_live=None, timeout=20):
    """Analyze + plan + run with the current interpreter (no env build)."""
    r = analyze(path)
    plan = build_plan(r, values or {})
    out, waits = [], []
    live = list(answers_live or [])

    def on_waiting(prompt):
        waits.append(prompt)
        if live:
            run.send_input(live.pop(0))
        else:
            run.close_input()

    run = ScriptRun(sys.executable, plan, on_output=lambda t, s: out.append(t),
                    on_waiting=on_waiting, timeout=timeout)
    run.start()
    res = run.wait()
    return res, "".join(out), waits


# ---------------------------------------------------------------- command building
def test_argparse_command():
    r = analyze(S / "clean_argparse.py")
    plan = build_plan(r, {"input_folder": "pics", "width": "640", "verbose": True, "format": ""})
    assert plan.args == ["pics", "--width", "640", "--verbose"]  # empty optional -> script default


def test_missing_required_value():
    r = analyze(S / "clean_argparse.py")
    with pytest.raises(MissingValueError) as e:
        build_plan(r, {})
    assert e.value.missing[0].name == "input_folder"


def test_wrong_type_value():
    r = analyze(S / "clean_argparse.py")
    with pytest.raises(ValueError):
        build_plan(r, {"input_folder": "x", "width": "big"})


def test_store_false_and_multiple(tmp_path):
    p = write(tmp_path, "t.py", """
        import argparse
        p = argparse.ArgumentParser()
        p.add_argument("files", nargs="+")
        p.add_argument("--no-color", dest="color", action="store_false")
        p.add_argument("--tags", nargs="*")
        a = p.parse_args(); print(a.files, a.color, a.tags)
    """)
    r = analyze(p)
    plan = build_plan(r, {"files": "a.txt 'my file.txt'", "color": False, "tags": ["x", "y"]})
    assert plan.args == ["a.txt", "my file.txt", "--no-color", "--tags", "x", "y"]
    res, out, _ = run_script(p, {"files": "a.txt 'my file.txt'", "color": False, "tags": ["x", "y"]})
    assert "['a.txt', 'my file.txt'] False ['x', 'y']" in out


def test_typer_bool_flags():
    r = analyze_source("import typer\ndef main(loud: bool = False):\n    pass\ntyper.run(main)\n")
    assert build_plan(r, {"loud": True}).args == ["--loud"]
    assert build_plan(r, {"loud": False}).args == ["--no-loud"]


def test_constants_patch_keeps_original(tmp_path):
    p = write(tmp_path, "c.py", '''
        NAME = "hi"
        COUNT = (
            1
        )
        print(NAME * COUNT)
    ''')
    original = p.read_text()
    res, out, _ = run_script(p, {"NAME": "ab", "COUNT": 3})
    assert res.success and "ababab" in out
    assert p.read_text() == original
    assert not list(tmp_path.glob(".s2g_run_*"))  # temp copy removed


# ---------------------------------------------------------------- running
def test_prefilled_and_live_answers(tmp_path):
    p = write(tmp_path, "q.py", """
        print("numbers please:")
        a = int(input())
        b = int(input("second? "))
        print("sum", a + b)
    """)
    r = analyze(p)
    plan = build_plan(r, {r.inputs[0].name: "2"})  # first answer pre-filled, second asked live
    out, waits = [], []
    run = ScriptRun(sys.executable, plan, on_output=lambda t, s: out.append(t),
                    on_waiting=lambda pr: (waits.append(pr), run.send_input("40")))
    run.start()
    res = run.wait()
    assert res.success and "sum 42" in "".join(out)
    assert waits == ["second? "]


def test_loop_prompts_until_eof(tmp_path):
    p = write(tmp_path, "loop.py", """
        while True:
            try:
                cmd = input("> ")
            except EOFError:
                print("bye"); break
            print("got", cmd)
    """)
    res, out, waits = run_script(p, answers_live=["a", "b"])
    assert "got a" in out and "got b" in out and "bye" in out
    assert len(waits) == 3


def test_stop_button(tmp_path):
    p = write(tmp_path, "forever.py", """
        import time
        while True:
            print("tick", flush=True); time.sleep(0.1)
    """)
    plan = build_plan(analyze(p), {})
    run = ScriptRun(sys.executable, plan)
    run.start()
    time.sleep(0.5)
    t = time.time()
    run.stop()
    res = run.wait()
    assert res.stopped_by_user and time.time() - t < 5 and res.crash is None


def test_stop_kills_child_processes(tmp_path):
    p = write(tmp_path, "parent.py", """
        import subprocess, sys, time
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        print("started", flush=True); time.sleep(60)
    """)
    plan = build_plan(analyze(p), {})
    run = ScriptRun(sys.executable, plan)
    run.start()
    time.sleep(0.8)
    pgid = os.getpgid(run.proc.pid)
    run.stop(grace=0.5)
    run.wait()
    time.sleep(0.3)
    alive = []
    for d in Path("/proc").iterdir():
        try:
            fields = (d / "stat").read_text().rsplit(")", 1)[1].split()
        except (OSError, IndexError):
            continue
        if int(fields[2]) == pgid and fields[0] != "Z":  # zombies are already dead
            alive.append(d.name)
    assert alive == []


def test_timeout(tmp_path):
    p = write(tmp_path, "slow.py", "import time\ntime.sleep(30)\n")
    res, out, _ = run_script(p, timeout=1)
    assert res.stopped_by_user and res.seconds < 10


def test_crash_explained(tmp_path):
    p = write(tmp_path, "boom.py", """
        import sys
        data = open(sys.argv[1]).read()
    """)
    res, _, _ = run_script(p, {"arg1": "/nope/missing.csv"})
    assert not res.success
    assert res.crash.error_type == "FileNotFoundError"
    assert "missing.csv" in res.crash.explanation and res.crash.line == 3


def test_crash_parser_module_missing():
    tb = ('Traceback (most recent call last):\n  File "/x/tool.py", line 2, in <module>\n'
          '    import pandas\nModuleNotFoundError: No module named \'pandas\'\n')
    c = parse_traceback(tb, "tool.py")
    assert c.line == 2 and "pandas" in c.explanation


def test_runs_in_script_folder(tmp_path):
    (tmp_path / "data.txt").write_text("hello from beside the script")
    (tmp_path / "helper.py").write_text("X = 'local import works'\n")
    p = write(tmp_path, "main.py", "import helper\nprint(open('data.txt').read(), helper.X)\n")
    res, out, _ = run_script(p)
    assert res.success and "hello from beside the script local import works" in out


# ---------------------------------------------------------------- env builder
def test_env_no_packages_and_reuse(tmp_path):
    p = write(tmp_path, "plain.py", "print('hi')\n")
    r = analyze(p)
    e1 = build_env(r, check_vulns=False)
    assert e1.ok and Path(e1.python).exists() and not e1.reused
    e2 = build_env(r, check_vulns=False)
    assert e2.ok and e2.reused and e2.path == e1.path


def test_env_isolated_from_host(tmp_path):
    p = write(tmp_path, "iso.py", "import sys\nprint(sys.prefix)\n")
    r = analyze(p)
    env = build_env(r, check_vulns=False)
    plan = build_plan(r, {})
    out = []
    run = ScriptRun(env.python, plan, on_output=lambda t, s: out.append(t))
    run.start()
    run.wait()
    assert str(env.path) in "".join(out)


def test_typosquat_blocked():
    r = analyze_source("import requessts\n")
    with pytest.raises(BlockedError):
        build_env(r)


def test_python_too_old():
    r = analyze_source("print('x')\n")
    r.min_python = "9.99"
    env = build_env(r, check_vulns=False)
    assert not env.ok and "Python 9.99" in env.error


def test_missing_tool_hint():
    missing = check_tools(["ffmpeg-definitely-not-installed-s2g", "sh"])
    assert "ffmpeg-definitely-not-installed-s2g" in missing and "sh" not in missing


def test_vuln_check_with_fake_osv():
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            res = [{"vulns": [{"id": "GHSA-fake-1"}]} if q["package"]["name"] == "oldlib" else {}
                   for q in body["queries"]]
            data = json.dumps({"results": res}).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    v = check_vulnerabilities({"oldlib": "1.0", "goodlib": "2.0"}, lambda s: None,
                              url=f"http://127.0.0.1:{srv.server_port}/")
    srv.shutdown()
    assert [x.package for x in v] == ["oldlib"] and v[0].ids == ["GHSA-fake-1"]


def test_vuln_check_offline_is_quiet():
    logs = []
    assert check_vulnerabilities({"x": "1"}, logs.append, url="http://127.0.0.1:9/") == []
    assert "Skipped" in logs[0]


@pytest.mark.skipif(not online(), reason="needs PyPI")
def test_real_install_and_bad_package(tmp_path):
    p = write(tmp_path, "net.py", "import six\nimport s2g_no_such_pkg_zz9\nprint(six.__version__)\n")
    env = build_env(analyze(p), check_vulns=False)
    assert not env.ok
    assert "s2g_no_such_pkg_zz9" in env.failed_packages
    assert "PyPI" in env.failed_packages["s2g_no_such_pkg_zz9"]
    assert "six" in {k.lower() for k in env.installed}


def test_mutually_exclusive_switches_become_one_choice():
    from s2gui.analyzer import analyze
    from s2gui.runner.command import build_plan
    r = analyze(str(Path(__file__).parent / "samples" / "mutex_modes.py"))
    names = {f.name: f for f in r.inputs}
    assert "passive" not in names and "active" not in names
    mode = names["passive_or_active"]
    assert mode.widget == "dropdown" and mode.choices == ["Passive", "Active"]
    assert build_plan(r, {"target": "x", "passive_or_active": "Active"}).args == ["x", "--active"]
    assert build_plan(r, {"target": "x"}).args == ["x"]


def test_mutually_exclusive_mixed_group_rejects_two():
    import pytest as _pt
    from s2gui.analyzer import analyze
    from s2gui.runner.command import build_plan
    r = analyze(str(Path(__file__).parent / "samples" / "mutex_modes.py"))
    with _pt.raises(ValueError, match="only accepts one"):
        build_plan(r, {"target": "x", "from_json": "a.json", "live": True})
    assert build_plan(r, {"target": "x", "live": True}).args == ["x", "--live"]


def test_package_script_runs_with_dash_m(tmp_path):
    """sherlock-style: the file imports its own package, so it must run as python -m."""
    import shutil
    from s2gui.analyzer import analyze
    from s2gui.runner import ScriptRun
    from s2gui.runner.command import build_plan, package_mode
    proj = tmp_path / "proj"
    shutil.copytree(Path(__file__).parent / "samples" / "pkgproject", proj)
    script = proj / "sleuth" / "sleuth.py"
    assert package_mode(script) == (proj.resolve(), "sleuth.sleuth")
    assert package_mode(proj / "sleuth" / "__main__.py")[1] == "sleuth"
    assert package_mode(proj / "sleuth" / "sites.py") is None  # plain file stays a file

    r = analyze(str(script))
    assert "sleuth" not in r.pip_packages
    plan = build_plan(r, {"username": "sosa"})
    assert plan.module == "sleuth.sleuth" and plan.cwd == proj.resolve()
    assert plan.preview.startswith("python -m sleuth.sleuth")
    out = []
    run = ScriptRun(sys.executable, plan, on_output=lambda t, s: out.append(t))
    run.start()
    res = run.wait()
    text = "".join(out)
    assert res.success, text + res.errors
    assert "Looking up sosa on github, gitlab | cwd: proj" in text

    # changed settings in a package file: patched copy lives inside the package
    q = analyze(str(proj / "sleuth" / "quick.py"))
    plan = build_plan(q, {"TARGET_USER": "sosa"})
    assert plan.module == "sleuth._s2g_run_quick"
    out.clear()
    run = ScriptRun(sys.executable, plan, on_output=lambda t, s: out.append(t))
    run.start()
    assert run.wait().success and "quick check sosa 2" in "".join(out)
    assert not list((proj / "sleuth").glob("_s2g_run_*"))  # temp copy cleaned up


def test_ansi_stream_colors_links_and_split_codes():
    from s2gui.runner.output import AnsiStream, strip_ansi
    a = AnsiStream()
    assert a.feed("\x1b[1;92m[+]\x1b[0m site\n") == [("[+]", "#56d364", True), (" site\n", None, False)]
    # sherlock's OSC 8 hyperlink: keep the visible text only
    assert strip_ansi("Try: \x1b]8;;https://x.org/go\x1b\\https://x.org\x1b]8;;\x1b\\\n") == "Try: https://x.org\n"
    b = AnsiStream()
    assert b.feed("hi \x1b[3") == [("hi ", None, False)]           # code split across reads
    assert b.feed("1mred\x1b[0m") == [("red", "#f85149", False)]
    assert strip_ansi("\x1b[2K\x1b[1Gdone") == "done"
    assert AnsiStream().feed("odd \x1bz text") == [("odd z text", None, False)]
