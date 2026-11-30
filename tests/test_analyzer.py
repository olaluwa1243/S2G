from pathlib import Path

from s2gui.analyzer import analyze, analyze_source

S = Path(__file__).parent / "samples"


def by_name(report):
    return {f.name: f for f in report.inputs}


def cats(findings):
    return {f.category for f in findings}


# ---------------- inputs
def test_argparse_form():
    r = analyze(S / "clean_argparse.py")
    f = by_name(r)
    assert r.interface == "argparse"
    assert f["input_folder"].widget == "folder" and f["input_folder"].required
    assert f["width"].widget == "number" and f["width"].default == 1280
    assert f["format"].widget == "dropdown" and f["format"].choices == ["jpg", "png", "webp"]
    assert f["verbose"].widget == "checkbox" and f["verbose"].flag == "--verbose"
    assert r.pip_packages == ["Pillow"]
    assert r.can_run and r.risk_level == "low"


def test_input_prompts():
    r = analyze(S / "interactive.py")
    f = by_name(r)
    assert r.interface == "input"
    assert f["age"].value_type == "int" and f["age"].widget == "number"
    assert f["api_key"].widget == "password"
    assert f["cmd"].multiple  # input() inside a loop
    assert [x.position for x in r.inputs] == [0, 1, 2, 3, 4]


def test_click_form_and_system_tool():
    r = analyze(S / "click_tool.py")
    assert r.interface == "click"
    assert [x.name for x in r.inputs] == ["video", "quality", "fps", "mute"]
    assert by_name(r)["video"].widget == "file"
    assert "ffmpeg" in r.system_tools


def test_typer():
    src = (
        "import typer\n"
        "def main(name: str, count: int = 3, loud: bool = False):\n"
        "    print(name)\n"
        "typer.run(main)\n"
    )
    r = analyze_source(src)
    f = by_name(r)
    assert r.interface == "typer"
    assert f["name"].required and f["name"].position == 0
    assert f["count"].widget == "number" and f["count"].flag == "--count"
    assert f["loud"].widget == "checkbox"


def test_sys_argv():
    src = "import sys\nsrc = sys.argv[1]\nn = int(sys.argv[2])\nprint(src, n)\n"
    r = analyze_source(src)
    assert r.interface == "sys.argv"
    assert [(x.name, x.value_type) for x in r.inputs] == [("src", "str"), ("n", "int")]


def test_constants_for_messy_scripts():
    r = analyze(S / "messy_constants.py")
    f = by_name(r)
    assert r.interface == "constants"
    assert f["INPUT_FILE"].widget == "file"
    assert f["SEND_EMAILS"].widget == "checkbox"
    assert f["DELAY_SECONDS"].widget == "number"


def test_library_file_does_nothing():
    r = analyze_source("def helper(x):\n    return x * 2\n")
    assert not r.runs_on_its_own
    assert "nothing-runs" in cats(r.bugs)


# ---------------- bugs
def test_bugs_detected():
    r = analyze(S / "buggy.py")
    c = cats(r.bugs)
    assert {"undefined-name", "windows-only", "hardcoded-path", "input-not-converted"} <= c
    assert not r.can_run  # winreg at top level crashes on Linux
    assert r.min_python == "3.10"  # uses match


def test_python2_blocked():
    r = analyze(S / "python2_script.py")
    assert r.bugs[0].category == "python2" and not r.can_run


def test_syntax_error_still_security_scanned():
    r = analyze_source("import os\nos.system('rm -rf ~/')\nprint('x'\n")
    assert not r.can_run
    assert r.risk_level == "critical"


# ---------------- security
def test_sketchy_is_critical():
    r = analyze(S / "sketchy.py")
    c = cats(r.security)
    assert r.risk_level == "critical"
    assert {"sensitive-files", "hidden-code", "deletes-files", "runs-commands",
            "persistence", "sends-data-out"} <= c
    obf = [f for f in r.security if f.category == "hidden-code"][0]
    assert obf.severity == "critical"


def test_aliases_resolved():
    r = analyze_source("from shutil import rmtree as nuke\nnuke('/tmp/x')\n")
    assert "deletes-files" in cats(r.security)


def test_typosquat():
    r = analyze_source("import requessts\n")
    assert "typosquat" in cats(r.security)


def test_clean_script_is_quiet():
    r = analyze(S / "clean_argparse.py")
    assert r.security == [] and r.bugs == []


def test_labels_are_acronym_aware():
    from s2gui.analyzer.inputs import _labelize as L
    assert L("--mdns-timeout") == "mDNS timeout"
    assert L("from_json") == "From JSON"
    assert L("api_key") == "API key"
    assert L("OUTPUT_DIR") == "Output dir"
    assert L("input_folder") == "Input folder"
    assert L("") == "Value"


def test_messages_mentioning_sudo_are_not_commands(tmp_path):
    from s2gui.analyzer import analyze
    p = tmp_path / "m.py"
    p.write_text('"""Run with sudo if needed."""\nimport argparse, logging, os\n'
                 'ap = argparse.ArgumentParser(description="needs sudo apt install x")\n'
                 'print("Install it with: sudo apt install nmap")\nlogging.warning("never sudo rm -rf /")\n'
                 'raise SystemExit("try sudo")\n')
    r = analyze(str(p))
    assert not [s for s in r.security if s.category == "admin"], r.security
    p.write_text('import os\nos.system("sudo reboot")\nprint(os.popen("sudo id").read())\n')
    assert [s for s in analyze(str(p)).security if s.category == "admin"]


def test_choices_from_names_and_calls(tmp_path):
    from s2gui.analyzer import analyze
    p = tmp_path / "c.py"
    p.write_text('import argparse\nSCANS = {"quick": 1, "full": 2}\nSPEEDS = ("slow", "fast")\n'
                 'ap = argparse.ArgumentParser()\nap.add_argument("--scan", choices=list(SCANS))\n'
                 'ap.add_argument("--speed", choices=SPEEDS)\nap.add_argument("--mode", choices=sorted({"b", "a"}))\n'
                 'ap.add_argument("--k", choices=SCANS.keys())\nap.parse_args()\n')
    f = {x.name: x for x in analyze(str(p)).inputs}
    assert f["scan"].choices == ["quick", "full"] and f["scan"].widget == "dropdown"
    assert f["speed"].choices == ["slow", "fast"]
    assert f["mode"].choices == ["a", "b"]
    assert f["k"].choices == ["quick", "full"]
