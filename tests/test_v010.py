"""v0.10 regressions, each one cut down from a real GitHub tool that S2G misread in the
stress test (dirsearch, sherlock, sqlmap, Sublist3r, XSStrike, spiderfoot, theHarvester, you-get)."""
import textwrap
from pathlib import Path

import pytest

from s2gui.analyzer import analyze, analyze_source
from s2gui.analyzer.inputs import guess_widget
from s2gui.intake import find_entries
from s2gui.runner.command import build_plan


def write(folder: Path, rel: str, body: str) -> Path:
    p = folder / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body))
    return p


def by_name(report):
    return {f.name: f for f in report.inputs}


# ------------------------------------------------------------------ 1. dirsearch: optparse in lib/
@pytest.fixture
def dirsearch(tmp_path):
    write(tmp_path, "lib/__init__.py", "")
    write(tmp_path, "lib/parse/__init__.py", "")
    write(tmp_path, "lib/core/__init__.py", "")
    write(tmp_path, "lib/parse/cmdline.py", """
        from optparse import OptionParser, OptionGroup

        def parse_arguments():
            parser = OptionParser(add_help_option=False)
            parser.add_option("-h", "--help", action="callback", callback=print, help="Show help")
            mandatory = OptionGroup(parser, "Mandatory")
            mandatory.add_option("-u", "--url", action="append", dest="urls", help="Target URL(s)")
            mandatory.add_option("-l", "--urls-file", action="store", dest="urls_file",
                                 help="URL list file")
            general = OptionGroup(parser, "General Settings")
            general.add_option("-t", "--threads", action="store", type="int", dest="thread_count",
                               default=25, help="Number of threads")
            general.add_option("-r", "--recursive", action="store_true", dest="recursive",
                               help="Brute-force recursively")
            general.add_option("--suffixes", dest="suffixes",
                               help="Add custom suffixes to all wordlist entries, ignore directories")
            parser.add_option_group(mandatory)
            parser.add_option_group(general)
            return parser.parse_args()[0]
    """)
    write(tmp_path, "lib/core/options.py", """
        from lib.parse.cmdline import parse_arguments

        def parse_options():
            return vars(parse_arguments())
    """)
    return write(tmp_path, "dirsearch.py", """
        import sys
        from lib.core.options import parse_options

        def main():
            options = parse_options()
            if options.get("session_file"):
                if input("[c]ontinue / [q]uit: ") != "c":
                    sys.exit(1)
            try:
                print("scanning")
            except KeyboardInterrupt:
                input("Paused. Press Enter to resume")

        if __name__ == "__main__":
            main()
    """)


def test_optparse_options_followed_into_lib(dirsearch):
    r = analyze(dirsearch)
    f = by_name(r)
    assert r.interface == "optparse"
    assert set(f) == {"urls", "urls_file", "thread_count", "recursive", "suffixes"}  # no --help, no prompts
    assert f["urls"].multiple and f["urls"].repeat
    assert f["urls_file"].widget == "file"
    assert f["thread_count"].widget == "number" and f["thread_count"].default == 25
    assert f["recursive"].widget == "checkbox"
    assert f["suffixes"].widget == "text"  # "ignore directories" in passing isn't a folder
    assert f["urls"].section == "Mandatory" and f["thread_count"].section == "General Settings"
    assert r.options_from.endswith("cmdline.py")


def test_append_option_repeats_the_flag(dirsearch):
    plan = build_plan(analyze(dirsearch), {"urls": "http://a.test http://b.test"})
    assert plan.args.count("--url") == 2
    assert plan.args.index("http://a.test") < plan.args.index("http://b.test")


def test_input_in_except_handler_is_not_a_field():
    r = analyze_source(textwrap.dedent("""
        name = input("Your name: ")
        try:
            print(name)
        except KeyboardInterrupt:
            input("[c]ontinue / [q]uit: ")
    """))
    assert [f.label for f in r.inputs] == ["Your name"]


# ------------------------------------------------------------------ 2+3. picker
def test_picker_prefers_the_command_named_after_the_repo(tmp_path):
    """theHarvester: three [project.scripts]; the one called theHarvester wins."""
    write(tmp_path, "pyproject.toml", """
        [project]
        name = "theHarvester"
        [project.scripts]
        theHarvester = "theHarvester.theHarvester:main"
        harvestview = "theHarvester.harvestview:main"
    """)
    write(tmp_path, "README.md", "Run `theHarvester -d example.com` or `harvestview`.\n")
    write(tmp_path, "theHarvester/__init__.py", "")
    write(tmp_path, "theHarvester/theHarvester.py", "import sys\ndef main():\n    print(sys.argv)\n")
    write(tmp_path, "theHarvester/harvestview.py",
          "import sys\ndef main():\n    print(sys.argv)\nif __name__ == '__main__':\n    main()\n")
    entries = find_entries(tmp_path, "theHarvester")
    assert entries[0].path.name == "theHarvester.py"


def test_picker_prefers_the_main_package(tmp_path):
    """you-get: src/you_get/__main__.py beats the helper scripts in processor/."""
    write(tmp_path, "src/you_get/__init__.py", "")
    write(tmp_path, "src/you_get/__main__.py",
          "import sys\nif __name__ == '__main__':\n    print(sys.argv)\n")
    write(tmp_path, "src/you_get/processor/__init__.py", "")
    for n in ("join_flv", "join_mp4"):
        write(tmp_path, f"src/you_get/processor/{n}.py",
              "import sys\nif __name__ == '__main__':\n    print(sys.argv)\n")
    entries = find_entries(tmp_path, "you-get")
    assert entries[0].path.as_posix().endswith("you_get/__main__.py")
    assert entries[0].score > entries[1].score


def test_clear_winner_needs_no_question(tmp_path):
    """Photon: photon.py named after the repo, everything else is a helper."""
    from s2gui.intake import Fetched
    write(tmp_path, "photon.py", "import argparse\np = argparse.ArgumentParser()\n")
    write(tmp_path, "core/updater.py", "x = input('update? ')\n")
    write(tmp_path, "core/utils.py", "import sys\nprint(sys.argv)\n")
    entries = find_entries(tmp_path, "Photon")
    assert entries[0].path.name == "photon.py"
    assert Fetched.obvious.fget(type("F", (), {"entries": entries})())


def test_no_question_when_running_in_the_background(monkeypatch):
    """Under `timeout` the terminal is attached but reading it freezes the process."""
    import os
    import sys
    from s2gui import __main__ as cli

    class FakeTTY:
        def isatty(self):
            return True

        def fileno(self):
            return 0

    monkeypatch.setattr(sys, "stdin", FakeTTY())
    monkeypatch.setattr(os, "tcgetpgrp", lambda fd: 111)
    monkeypatch.setattr(os, "getpgrp", lambda: 222)
    assert cli.can_ask() is False
    monkeypatch.setattr(os, "getpgrp", lambda: 111)
    assert cli.can_ask() is True


# ------------------------------------------------------------------ 5. labels
def test_labels_come_from_the_flag_not_the_variable():
    r = analyze_source(textwrap.dedent("""
        import argparse
        p = argparse.ArgumentParser()
        p.add_argument("--passwords", dest="getPasswordHashes", action="store_true")
        p.add_argument("--hh", dest="advancedHelp", action="store_true")
        p.add_argument("--folderoutput", "-fo", dest="folderoutput")
        p.add_argument("--json", "-j", dest="json_file")
        p.add_argument("--site", action="append", dest="site_list", default=[])
        p.add_argument("--csrf-token", dest="csrfToken")
        p.parse_args()
    """))
    labels = {f.name: f.label for f in r.inputs}
    assert labels["getPasswordHashes"] == "Passwords"
    assert labels["advancedHelp"] == "Advanced help"
    assert labels["folderoutput"] == "Folder output"
    assert labels["json_file"] == "JSON file"
    assert labels["site_list"] == "Site list"
    assert labels["csrfToken"] == "CSRF token"


# ------------------------------------------------------------------ 6+7. widget guesses
@pytest.mark.parametrize("name,help_text,widget", [
    ("csvDel", "Delimiting character used in CSV output (default \",\")", "text"),
    ("dumpFormat", "Format of dumped data (CSV (default), HTML or SQLITE)", "text"),
    ("file_log_level", "File logging level", "text"),
    ("D", "Delimiter to use for CSV output", "text"),
    ("urls_file", "URL list file", "file"),
    ("config", "Path to configuration file", "file"),
    ("folderoutput", "Results will be saved here", "folder"),
    ("tmpPath", "Remote absolute path of temporary files directory", "folder"),
    ("csrfUrl", "URL address for accessing the anti-CSRF token", "text"),
    ("csrfMethod", "HTTP method to use during anti-CSRF token page visit", "text"),
    ("csrfToken", "Parameter used to hold anti-CSRF token", "password"),
    ("authCred", "HTTP authentication credentials (name:password)", "password"),
    ("password", "", "password"),
])
def test_widget_guesses(name, help_text, widget):
    assert guess_widget(name, "str", None, help_text) == widget


# ------------------------------------------------------------------ 8. types
def test_field_types_from_defaults_and_nargs():
    r = analyze_source(textwrap.dedent("""
        import argparse
        def timeout_check(v):
            return float(v)
        p = argparse.ArgumentParser()
        p.add_argument("--timeout", type=timeout_check, default=60)
        p.add_argument("-b", "--bruteforce", nargs="?", default=False)
        p.add_argument("--site", action="append", dest="site_list", default=[])
        p.parse_args()
    """))
    f = by_name(r)
    assert f["timeout"].widget == "number"
    assert f["bruteforce"].widget == "checkbox"
    assert f["site_list"].multiple and f["site_list"].repeat


# ------------------------------------------------------------------ 9-12. false alarms
SUBLIST3R = """
    import sys
    import argparse
    import requests
    import dns.resolver
    from urllib.parse import urlparse as up
    if sys.version > '3':
        import urllib.parse as urlparse
    else:
        import urlparse
    is_windows = sys.platform.startswith('win')
    if is_windows:
        try:
            import win_unicode_console, colorama
        except ImportError:
            pass
    def check(resp):
        return type(resp) is str or type(resp) is unicode
    p = argparse.ArgumentParser()
    p.add_argument('-d', '--domain', required=True)
    p.parse_args()
    PATTERN = "\\.example\\.com"
"""


def test_python2_name_is_a_warning_not_a_crash():
    r = analyze_source(textwrap.dedent(SUBLIST3R))
    py2 = [b for b in r.bugs if "unicode" in b.message]
    assert py2 and py2[0].severity == "warning"
    assert not any(b.category == "undefined-name" for b in r.bugs)


def test_install_list_skips_python2_windows_and_backports(tmp_path):
    p = write(tmp_path, "sublist3r.py", SUBLIST3R)
    write(tmp_path, "requirements.txt", "argparse\ndnspython\nrequests\n")
    pip = sorted(d.pip_name for d in analyze(p).dependencies if d.kind == "third-party")
    assert pip == ["dnspython", "requests"]


def test_urllib_parse_is_not_internet():
    r = analyze_source("from urllib.parse import urlparse\nprint(urlparse('http://x').netloc)\n")
    assert not any(s.category == "network" for s in r.security)
    r = analyze_source("import urllib.request\nurllib.request.urlopen('http://x')\n")
    assert any(s.category == "network" for s in r.security)


def test_syntax_warnings_from_old_code_stay_quiet(tmp_path):
    """Sublist3r printed '<unknown>:374: SyntaxWarning' into the report. Checked in a real
    process because pytest manages warning filters itself."""
    import subprocess
    import sys
    write(tmp_path, "old.py", 'import re\nprint(re.match("\\.x", "a"))\n')
    code = ("from pathlib import Path; import s2gui; from s2gui.intake import find_entries; "
            "from s2gui.analyzer import analyze; "
            f"find_entries(Path({str(tmp_path)!r}), 'old'); analyze(Path({str(tmp_path)!r}) / 'old.py')")
    out = subprocess.run([sys.executable, "-W", "default", "-c", code],
                         capture_output=True, text=True, cwd=Path(__file__).parent.parent)
    assert out.returncode == 0, out.stderr
    assert "SyntaxWarning" not in out.stderr


# ------------------------------------------------------------------ v0.10.1: theHarvester layout
@pytest.fixture
def harvester(tmp_path):
    """theHarvester: theHarvester/theHarvester.py only DEFINES main(); the installed
    `theHarvester` command calls it. The argparse options live in theHarvester/__main__.py."""
    import json
    root = tmp_path / "laramies__theHarvester__default"
    (root).mkdir()
    (root / ".s2g-origin.json").write_text(json.dumps({"url": "x", "title": "laramies/theHarvester", "local": []}))
    write(root, "pyproject.toml", """
        [project]
        name = "theHarvester"
        dependencies = ["aiohttp", "uvloop; platform_system != 'Windows'", "winloop; platform_system == 'Windows'"]
        [project.scripts]
        theHarvester = "theHarvester.theHarvester:main"
    """)
    write(root, "theHarvester/__init__.py", "")
    write(root, "theHarvester/__main__.py", """
        import argparse

        def build_parser():
            p = argparse.ArgumentParser()
            p.add_argument("-d", "--domain", required=True, help="Company name or domain to search")
            p.add_argument("-l", "--limit", type=int, default=500, help="Limit the number of results")
            return p

        async def entry_point():
            args = build_parser().parse_args()
            print(f"searching {args.domain} limit={args.limit}")
    """)
    return write(root, "theHarvester/theHarvester.py", """
        import asyncio
        import sys
        from theHarvester import __main__

        def main() -> None:
            if sys.platform == "win32":
                import winloop
            asyncio.run(__main__.entry_point())
    """), root


def test_options_found_through_the_package_import(harvester):
    script, _ = harvester
    r = analyze(script)
    assert r.interface == "argparse" and [f.name for f in r.inputs] == ["domain", "limit"]
    assert r.entry == "main" and r.runs_on_its_own
    assert not any(b.category == "nothing-runs" for b in r.bugs)
    pip = sorted(d.pip_name for d in r.dependencies if d.kind == "third-party")
    assert "winloop" not in pip and "aiohttp" in pip  # pyproject markers respected


def test_entry_function_actually_runs(harvester):
    import sys
    from s2gui.runner import ScriptRun
    script, root = harvester
    plan = build_plan(analyze(script), {"domain": "example.com", "limit": 7})
    out = []
    sr = ScriptRun(sys.executable, plan, on_output=lambda t, s: out.append(t),
                   on_waiting=lambda p: None, timeout=60, project=root)
    sr.start()
    res = sr.wait()
    assert res.exit_code == 0, "".join(out)
    assert "searching example.com limit=7" in "".join(out)
