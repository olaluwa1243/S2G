"""1.4.0: tools that aren't Python (Go, Node, Java, PHP, compiled programs) via their --help."""
import io
import json
import os
import stat
import sys
import tarfile
import textwrap

import pytest

from s2gui import intake
from s2gui.analyzer import analyze
from s2gui.intake import FetchError, fetch, parse_link
from s2gui.native import helpparse, kind_of, launcher_for
from s2gui.native.releases import pick_asset
from s2gui.runner import ScriptRun, build_plan

from conftest import FakeGitHub, make_tar  # noqa: E402

posix = pytest.mark.skipif(sys.platform == "win32", reason="the fake program is a shell script")

FFUF = textwrap.dedent("""\
    Fuzz Faster U Fool - v2.1.0

    HTTP OPTIONS:
      -H                  Header "Name: Value", separated by colon. Multiple -H flags are accepted.
      -d                  POST data
      -r                  Follow redirects (default: false)
      -u                  Target URL

    GENERAL OPTIONS:
      -V                  Show version information. (default: false)
      -t                  Number of concurrent threads. (default: 40)
      -s                  Do not print additional information (silent mode) (default: false)

    INPUT OPTIONS:
      -w                  Wordlist file path and (optional) keyword separated by colon.

    OUTPUT OPTIONS:
      -o                  Write output to file
      -of                 Output file format. Available formats: json, ejson, html (default: json)
    """)

COBRA = textwrap.dedent("""\
    A fast scanner.

    Usage:
      scan [flags]
      scan [command]

    Available Commands:
      completion  Generate the autocompletion script
      help        Help about any command
      run         Run a scan

    Flags:
      -c, --config string     config file (default "$HOME/.scan.yaml")
      -h, --help              help for scan
      -t, --timeout duration  timeout per host (default 5s)
          --threads int       number of workers (default 10)
      -v, --verbose           verbose output
    """)

COMMANDER = textwrap.dedent("""\
    Usage: tool [options] <url>

    Options:
      -V, --version           output the version number
      -p, --port <number>     port to use (default: 3000)
      -f, --format <type>     output format (choices: "json", "text", default: "text")
      -o, --out <file>        write results to a file
      -h, --help              display help for command
    """)

PICOCLI = textwrap.dedent("""\
    Usage: hashcheck [-hvV] [-a=<algorithm>] [-o=<outputFile>] <file>...
    Checks file hashes.
          <file>...             Files to hash.
      -a, --algorithm=<algorithm>
                                MD5, SHA-1, SHA-256 (default: SHA-256)
      -h, --help                Show this help message and exit.
      -o, --output=<outputFile> Where to write results.
      -v, --verbose             Print more.
    """)

GOSTD = textwrap.dedent("""\
    Usage of ./tool:
      -count int
        	how many times (default 3)
      -name string
        	who to greet (default "world")
      -v	verbose output
    """)

SYMFONY = textwrap.dedent("""\
    Usage:
      greet [options] [--] <name>

    Options:
          --yell            If set, the task will yell in uppercase letters
      -h, --help            Display help for the given command.
      -v|vv|vvv, --verbose  Increase the verbosity of messages
    """)


def by_flag(parsed):
    return {f.flag: f for f in parsed.options}


# ---------------------------------------------------------------- reading --help
def test_parse_ffuf_style_no_metavars():
    p = helpparse.parse(FFUF)
    f = by_flag(p)
    assert "-V" not in f and "-h" not in f              # the tool talking about itself
    assert f["-r"].widget == "checkbox" and f["-s"].widget == "checkbox"
    assert f["-u"].widget == "text" and f["-d"].widget == "text"
    assert f["-t"].widget == "number" and f["-t"].default == 40
    assert f["-H"].repeat is True
    assert f["-w"].widget == "file" and f["-o"].widget == "file"
    assert f["-of"].widget == "text" and f["-of"].default == "json"   # a format, not a file
    assert f["-u"].section == "HTTP options" and f["-w"].section == "Input options"


def test_short_flags_get_readable_labels():
    f = by_flag(helpparse.parse(FFUF))
    assert f["-u"].label == "Target URL (-u)"
    assert f["-t"].label == "Number of concurrent threads (-t)"
    assert f["-w"].label == "Wordlist file path (-w)"
    assert helpparse.parse(COBRA).options[2].label == "Threads"     # long names keep their plain label


def test_parse_cobra_commands_and_types():
    p = helpparse.parse(COBRA)
    f = by_flag(p)
    assert p.commands == ["run"]                         # help and completion aren't commands to pick
    assert f["--config"].widget == "file" and f["--config"].default is None
    assert f["--timeout"].widget == "text" and f["--timeout"].default == "5s"
    assert f["--threads"].widget == "number" and f["--threads"].default == 10
    assert f["--verbose"].widget == "checkbox"


def test_parse_commander_choices_and_positional():
    p = helpparse.parse(COMMANDER)
    f = by_flag(p)
    assert [x.name for x in p.positionals] == ["url"] and p.positionals[0].required
    assert f["--format"].widget == "dropdown" and f["--format"].choices == ["json", "text"]
    assert f["--format"].default == "text"
    assert f["--port"].widget == "number" and f["--port"].default == 3000
    assert f["--out"].widget == "file"


def test_parse_picocli_description_on_next_line():
    p = helpparse.parse(PICOCLI)
    f = by_flag(p)
    assert f["--algorithm"].default == "SHA-256"
    assert f["--output"].widget == "file"
    assert p.positionals[0].name == "file" and p.positionals[0].multiple


def test_parse_go_flag_package():
    f = by_flag(helpparse.parse(GOSTD))
    assert f["-count"].widget == "number" and f["-count"].default == 3
    assert f["-name"].default == "world"
    assert f["-v"].widget == "checkbox"


def test_parse_symfony_usage_on_next_line():
    p = helpparse.parse(SYMFONY)
    assert [x.name for x in p.positionals] == ["name"]
    assert "--verbose" in by_flag(p) and "--yell" in by_flag(p)


def test_parse_garbage_gives_nothing_not_a_crash():
    p = helpparse.parse("segmentation fault\n\x1b[31mboom\x1b[0m\n")
    assert not p.options and not p.positionals and not p.commands


# ---------------------------------------------------------------- picking a release file
ASSETS = [{"name": n, "size": 1000, "browser_download_url": "https://x/" + n} for n in [
    "ffuf_2.1.0_checksums.txt", "ffuf_2.1.0_freebsd_amd64.tar.gz", "ffuf_2.1.0_linux_arm64.tar.gz",
    "ffuf_2.1.0_linux_amd64.tar.gz", "ffuf_2.1.0_macOS_amd64.tar.gz", "ffuf_2.1.0_windows_amd64.zip",
    "ffuf_2.1.0_linux_amd64.tar.gz.sig"]]


def test_pick_asset_for_each_computer():
    assert pick_asset(ASSETS, "linux", "x86_64")["name"] == "ffuf_2.1.0_linux_amd64.tar.gz"
    assert pick_asset(ASSETS, "linux", "aarch64")["name"] == "ffuf_2.1.0_linux_arm64.tar.gz"
    assert pick_asset(ASSETS, "windows", "amd64")["name"] == "ffuf_2.1.0_windows_amd64.zip"
    assert pick_asset(ASSETS, "darwin", "x86_64")["name"] == "ffuf_2.1.0_macOS_amd64.tar.gz"
    assert pick_asset(ASSETS, "linux", "riscv64") is None


def test_pick_asset_rust_and_capitalised_names():
    rg = [{"name": n, "size": 5} for n in [
        "ripgrep-14.1.0-x86_64-unknown-linux-musl.tar.gz", "ripgrep-14.1.0-aarch64-unknown-linux-gnu.tar.gz",
        "ripgrep-14.1.0-x86_64-pc-windows-msvc.zip", "ripgrep_14.1.0-1_amd64.deb"]]
    assert pick_asset(rg, "linux", "x86_64")["name"].startswith("ripgrep-14.1.0-x86_64-unknown-linux")
    assert pick_asset(rg, "windows", "x86_64")["name"].endswith("msvc.zip")
    gb = [{"name": "gobuster_Linux_x86_64.tar.gz", "size": 5}, {"name": "gobuster_Windows_x86_64.zip", "size": 5}]
    assert pick_asset(gb, "linux", "x86_64")["name"] == "gobuster_Linux_x86_64.tar.gz"


def test_pick_asset_jar_has_no_os_in_its_name():
    jars = [{"name": "tool-1.0-sources.jar", "size": 5}, {"name": "tool-1.0.jar", "size": 5}]
    assert pick_asset(jars, "linux", "x86_64")["name"] == "tool-1.0.jar"


# ---------------------------------------------------------------- a program on disk
SCRIPT = """#!/bin/sh
case "$1" in
  --help) cat <<'EOF'
Usage:
  scan [flags]
  scan [command]

Available Commands:
  run         Run a scan

Flags:
  -t, --target string   host to scan
  -n, --count int       how many (default 3)
  -v, --verbose         verbose output
EOF
  ;;
  *) echo "ARGS:$*" ;;
esac
"""


@pytest.fixture
def tool(tmp_path, monkeypatch):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    p = tmp_path / "scan"
    p.write_text(SCRIPT)
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return p


@posix
def test_analyze_a_program_from_its_help(tool):
    assert kind_of(tool) == "program"
    r = analyze(str(tool))
    assert (r.runtime, r.interface) == ("program", "help")
    names = [f.name for f in r.inputs]
    assert names[0] == "command" and names[-1] == "extra_args"
    assert {"target", "count", "verbose"} <= set(names)
    assert r.can_run and r.risk_level == "medium"        # can't read its code: say so
    assert any(f.category == "compiled-program" for f in r.security)


@posix
def test_plan_orders_command_flags_then_raw_options(tool):
    r = analyze(str(tool))
    plan = build_plan(r, {"command": "run", "target": "scanme.nmap.org", "count": 5, "verbose": True,
                          "extra_args": "--rate 50 'two words'"})
    assert plan.launcher == [str(tool.resolve())]
    assert plan.args == ["run", "--target", "scanme.nmap.org", "--count", "5", "--verbose",
                         "--rate", "50", "two words"]
    assert plan.preview.startswith("scan run --target scanme.nmap.org")


@posix
def test_run_a_program_end_to_end(tool):
    r = analyze(str(tool))
    plan = build_plan(r, {"target": "x.test"})
    out = []
    run = ScriptRun(r.launcher[0], plan, on_output=lambda t, s: out.append(t))
    run.start()
    res = run.wait()
    assert res.exit_code == 0 and "ARGS:--target x.test" in "".join(out)


def test_missing_runtime_is_a_friendly_blocking_problem(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    js = tmp_path / "cli.js"
    js.write_text("console.log(1)\n")
    r = analyze(str(js))
    assert r.runtime == "node" and not r.can_run
    assert "Node.js" in r.bugs[0].message and "install" in r.bugs[0].message.lower()
    assert launcher_for(js)[0] == []


def test_node_project_without_packages_warns(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/node" if name == "node" else None)
    monkeypatch.setattr("s2gui.native.read_help", lambda launcher, cwd: ("Usage: cli [options]\n\nOptions:\n  -p, --port <n>  port\n", True))
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"express": "^4"}}))
    js = tmp_path / "cli.js"
    js.write_text("console.log(1)\n")
    r = analyze(str(js))
    assert r.can_run                                      # a warning, not a wall
    assert any(b.category == "not-installed" and "npm install" in b.message for b in r.bugs)
    assert r.launcher == ["/usr/bin/node", str(js.resolve())]


def test_python_files_still_take_the_python_path(tmp_path):
    p = tmp_path / "x.py"
    p.write_text("import argparse\nap=argparse.ArgumentParser()\nap.add_argument('--a')\nap.parse_args()\n")
    r = analyze(str(p))
    assert r.runtime == "python" and r.interface == "argparse"


# ---------------------------------------------------------------- downloading a release
def _release_tar(binary: bytes) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, body in (("ffuf", binary), ("README.md", b"hi"), ("../evil", b"x")):
            ti = tarfile.TarInfo(name)
            ti.size = len(body)
            tf.addfile(ti, io.BytesIO(body))
    return buf.getvalue()


def test_fetch_go_project_downloads_the_release(gh, tmp_path):
    base = intake.API.rsplit("/api", 1)[0]
    FakeGitHub.routes["/gh/me/ffuf/archive/HEAD.tar.gz"] = make_tar({
        "go.mod": "module github.com/me/ffuf\n", "main.go": "package main\n"})
    asset = "ffuf_2.1.0_linux_amd64.tar.gz"
    plat = {"linux": "linux", "darwin": "macOS", "windows": "windows"}
    FakeGitHub.routes["/api/repos/me/ffuf/releases/latest"] = json.dumps({"tag_name": "v2.1.0", "assets": [
        {"name": n, "size": 100, "browser_download_url": f"{base}/dl/{n}"} for n in [
            "ffuf_2.1.0_linux_amd64.tar.gz", "ffuf_2.1.0_linux_arm64.tar.gz",
            "ffuf_2.1.0_windows_amd64.zip", "ffuf_2.1.0_macOS_amd64.tar.gz", "ffuf_2.1.0_macOS_arm64.tar.gz"]]}).encode()
    elf = b"\x7fELF" + b"\x00" * 60
    for n in ("ffuf_2.1.0_linux_amd64.tar.gz", "ffuf_2.1.0_linux_arm64.tar.gz",
              "ffuf_2.1.0_macOS_amd64.tar.gz", "ffuf_2.1.0_macOS_arm64.tar.gz"):
        FakeGitHub.routes[f"/dl/{n}"] = _release_tar(elf)
    got = fetch(parse_link("me/ffuf"))
    if sys.platform == "win32":
        pytest.skip("the fake release is for Linux and Mac")
    assert got.best.path.name == "ffuf" and "ready-to-run program" in got.best.reasons[0]
    assert os.access(got.best.path, os.X_OK)              # only the compiled program became runnable
    assert not os.access(got.best.path.parent / "README.md", os.X_OK)
    assert not (got.folder / "evil").exists() and not (got.folder.parent / "evil").exists()
    assert any("v2.1.0" in n for n in got.notes)
    again = fetch(parse_link("me/ffuf"))                  # reused, still finds the program
    assert again.best.path == got.best.path


def test_fetch_go_project_without_releases_says_so(gh):
    FakeGitHub.routes["/gh/me/nogo/archive/HEAD.tar.gz"] = make_tar({"go.mod": "module x\n", "main.go": "package main\n"})
    with pytest.raises(FetchError, match="looks like a Go project.*no releases"):
        fetch(parse_link("me/nogo"))


def test_fetch_node_project_with_a_bin_is_offered(gh):
    FakeGitHub.routes["/gh/me/nodecli/archive/HEAD.tar.gz"] = make_tar({
        "package.json": json.dumps({"name": "nodecli", "bin": {"nodecli": "bin/cli.js"}}),
        "bin/cli.js": "console.log(1)\n"})
    got = fetch(parse_link("me/nodecli"))
    assert got.best.path.name == "cli.js" and "Node.js" in got.best.reasons[0]
