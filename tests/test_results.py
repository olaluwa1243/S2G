"""Phase 6a: showing the result of a run, not just its output."""
import json
import pytest
import time
from pathlib import Path

from s2gui.runner import results as rs


def test_snapshot_and_changes(tmp_path):
    (tmp_path / "keep.txt").write_text("same")
    (tmp_path / "edit.csv").write_text("a,b\n")
    (tmp_path / "__pycache__").mkdir()
    before = rs.snapshot([tmp_path])
    time.sleep(0.01)
    (tmp_path / "edit.csv").write_text("a,b\n1,2\n")
    (tmp_path / "found.txt").write_text("https://x.example/1\n")
    (tmp_path / "tool.log").write_text("noise")
    (tmp_path / "__pycache__" / "m.pyc").write_bytes(b"\0")
    (tmp_path / ".s2g_run_tool.py").write_text("x")
    ch = rs.changes(before, rs.snapshot([tmp_path]))
    names = [c.name for c in ch]
    assert set(names) == {"edit.csv", "found.txt", "tool.log"}
    assert names[-1] == "tool.log" and ch[-1].is_log          # logs go last
    kinds = {c.name: c.kind for c in ch}
    assert kinds["found.txt"] == "new" and kinds["edit.csv"] == "changed"


def test_headline_picks_the_summary_line():
    log = ("2026-11-30 11:31:20,243 [MainThread  ] [INFO] Results: 0 URLs found for Google dork: x\n"
           "2026-11-30 11:31:20,243 [MainThread  ] [INFO] Total URLs found for the 2 total dorks searched: 0\n"
           "2026-11-30 11:31:20,243 [MainThread  ] [INFO] Completion timestamp: 2026-11-30T11:17:47\n")
    assert rs.headline(log) == "Total URLs found for the 2 total dorks searched: 0"
    assert rs.headline("[*] Search completed with 10 results\n") == "Search completed with 10 results"
    assert rs.headline("Processed 12 images\nSleeping 3 seconds\n") == "Processed 12 images"
    assert rs.headline("hello world\n") is None
    assert rs.headline("Traceback: error found 3\n") is None


def test_preview_text_json_and_binary(tmp_path):
    t = tmp_path / "a.txt"
    t.write_text("\n".join(f"line {i}" for i in range(100)))
    p = rs.preview(str(t), max_lines=10)
    assert p.startswith("line 0") and "90 more lines" in p
    j = tmp_path / "r.json"
    j.write_text(json.dumps({"dork": "x", "urls": ["https://a"]}))
    assert '"urls": [' in rs.preview(str(j))
    b = tmp_path / "pic.png"
    b.write_bytes(b"\x89PNG\0\0")
    assert rs.preview(str(b)) is None
    assert rs.count_lines(str(t)) == 100


def test_watch_dirs_skips_home(tmp_path):
    dirs = rs.watch_dirs(tmp_path, tmp_path / "sub", [str(Path.home()), str(tmp_path / "out" / "f.txt")])
    assert Path.home().resolve() not in dirs
    assert tmp_path.resolve() in dirs


def test_complaint_detection():
    assert rs.complaint("Specify a valid file containing Google dorks with -g\n")
    assert rs.complaint("x.py: error: the following arguments are required: -g\n")
    assert rs.complaint("Processed 3 items\n") is None
    assert rs.complaint("ok\n" * 30 + "error: x\n") is None   # long run: real work happened


def test_tilde_paths_expanded_in_plan(tmp_path):
    from s2gui.analyzer import analyze_source
    from s2gui.runner import build_plan
    r = analyze_source(
        "import argparse\np = argparse.ArgumentParser()\n"
        "p.add_argument('-g', '--dorks-file', type=argparse.FileType('r'))\n"
        "p.add_argument('--note')\na = p.parse_args()\n", str(tmp_path / "t.py"))
    plan = build_plan(r, {"dorks_file": "~/d.txt", "note": "~/x and ~y"})
    home = str(Path.home())
    assert f"{home}/d.txt" in plan.args
    assert "~/x and ~y" not in plan.args or plan.args[plan.args.index("--note") + 1].startswith(home)


def test_untouched_old_output_counts_as_missing(tmp_path):
    from s2gui.analyzer import analyze_source
    r = analyze_source("import argparse\np = argparse.ArgumentParser()\np.add_argument('--output-file')\n"
                       "p.parse_args()\n", str(tmp_path / "t.py"))
    old = tmp_path / "out.txt"
    old.write_text("from last time")
    assert rs.missing_outputs(r, {"output_file": str(old)}, tmp_path, changed=[])
    assert not rs.missing_outputs(r, {"output_file": str(old)}, tmp_path,
                                  changed=[rs.Change(str(old), "changed", 3)])


def test_cli_apps_and_run_by_name(tmp_path, monkeypatch, capsys):
    import sys
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    from s2gui.gui import store
    from s2gui import __main__ as cli
    script = tmp_path / "greet.py"
    script.write_text("import argparse\nap = argparse.ArgumentParser()\nap.add_argument('--name', required=True)\n"
                      "a = ap.parse_args()\nprint('hi', a.name)\nprint('Done: 1 greeting')\n")
    a = store.add_app(str(script), "Greeter", "🎵", {"name": "Sosa"}, None)
    monkeypatch.setattr(sys, "argv", ["s2g", "apps"])
    with pytest.raises(SystemExit):
        cli.main()
    assert "Greeter" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["s2g", "run", "@greet", "--no-vuln-check"])
    with pytest.raises(SystemExit) as e:
        cli.main()
    out = capsys.readouterr().out
    assert e.value.code == 0 and "hi Sosa" in out, out
    assert store.app(a["id"])["last_status"] == "ok"
    assert store.app(a["id"])["last_headline"] == "Done: 1 greeting"


def test_cli_pin_run_unpin(tmp_path, monkeypatch, capsys):
    import sys
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    from s2gui.gui import store
    from s2gui import __main__ as cli
    script = tmp_path / "greet.py"
    script.write_text("import argparse\nap = argparse.ArgumentParser()\nap.add_argument('--name', required=True)\n"
                      "ap.add_argument('--api-key')\na = ap.parse_args()\nprint('hi', a.name)\n")

    def s2g(*args):
        monkeypatch.setattr(sys, "argv", ["s2g", *args])
        with pytest.raises(SystemExit) as e:
            cli.main()
        return e.value.code, capsys.readouterr().out

    code, out = s2g("pin", str(script), "--set", "nmae=x")
    assert code == 2 and "no field called: nmae" in out and "name" in out
    code, out = s2g("pin", str(script), "--name", "hello", "--set", "name=Sosa", "--set", "api_key=shh")
    assert code == 0 and "Pinned" in out and "api_key" in out and "shh" not in out, out
    assert store.apps()[0]["values"] == {"name": "Sosa"}
    code, out = s2g("pin", str(script), "--name", "hello")
    assert code == 2 and "already have" in out
    code, out = s2g("run", "@hello", "--no-vuln-check")
    assert code == 0 and "hi Sosa" in out, out
    code, out = s2g("unpin", "hello")
    assert code == 0 and not store.apps()


def test_headline_handles_timezone_and_plain_completed():
    out = ("2026-11-30T17:46:20.827161+0100 INFO Completed enumeration for domain: fast.com\n\n"
           "2026-11-30T17:46:20.827974+0100 INFO Saving records to JSON file: out.json\n")
    assert rs.headline(out) == "Completed enumeration for domain: fast.com"
    assert rs.headline("2026-01-01T10:00:00Z INFO Found 12 hosts\n") == "Found 12 hosts"


def test_cli_relative_output_lands_where_you_are(tmp_path, monkeypatch, capsys):
    import sys
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    from s2gui import __main__ as cli
    tool = tmp_path / "tooldir"
    tool.mkdir()
    (tool / "w.py").write_text("import argparse\nap = argparse.ArgumentParser()\n"
                               "ap.add_argument('--output-file', required=True)\na = ap.parse_args()\n"
                               "open(a.output_file, 'w').write('ok')\n")
    here = tmp_path / "here"
    here.mkdir()
    monkeypatch.chdir(here)
    monkeypatch.setattr(sys, "argv", ["s2g", "run", str(tool / "w.py"), "--set", "output_file=res.txt",
                                      "--no-vuln-check"])
    with pytest.raises(SystemExit) as e:
        cli.main()
    assert e.value.code == 0, capsys.readouterr().out
    assert (here / "res.txt").read_text() == "ok" and not (tool / "res.txt").exists()
