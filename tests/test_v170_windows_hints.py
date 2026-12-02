"""v1.7: Windows dependency hints (winget), platform-aware bug checks."""
import subprocess
import sys
import types

import pytest

from s2gui import osinfo, toolhints
from s2gui.analyzer import analyze_source
from s2gui.envbuilder import APT_HINTS, check_tools


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(osinfo, "IS_WINDOWS", True)


def test_linux_hint_is_apt(monkeypatch):
    monkeypatch.setattr(osinfo, "IS_WINDOWS", False)
    assert toolhints.hint("ffmpeg", APT_HINTS) == "sudo apt install ffmpeg"
    assert "package manager" in toolhints.hint("zzz-unknown", APT_HINTS)


def test_windows_hint_is_winget(windows):
    h = toolhints.hint("ffmpeg", APT_HINTS)
    assert "winget install -e --id Gyan.FFmpeg" in h and "apt" not in h
    assert "Windows" in toolhints.hint("curl", APT_HINTS)
    assert "PATH" in toolhints.hint("zzz-unknown", APT_HINTS)
    assert "BuildTools" in toolhints.compiler_hint()


def test_check_tools_uses_platform_hint(windows, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda p: None)
    miss = check_tools(["nmap"])
    assert "winget install -e --id Insecure.Nmap" in miss["nmap"]


def test_install_argv_needs_winget(windows, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda p: None)
    assert toolhints.install_argv("git") is None
    monkeypatch.setattr("shutil.which", lambda p: "C:/winget.exe")
    argv = toolhints.install_argv("git")
    assert argv[:5] == ["winget", "install", "-e", "--id", "Git.Git"] and "--silent" in argv
    assert toolhints.install_argv("zzz-unknown") is None


def test_run_install_results(windows, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda p: "C:/winget.exe")
    monkeypatch.setattr(toolhints, "refresh_path", lambda: None)

    def fake(code, out):
        return lambda *a, **k: subprocess.CompletedProcess(a[0], code, out, "")
    monkeypatch.setattr(subprocess, "run", fake(0, "Successfully installed"))
    assert toolhints.run_install("git")[0] is True
    monkeypatch.setattr(subprocess, "run", fake(1, "Package is already installed"))
    assert toolhints.run_install("git")[0] is True
    monkeypatch.setattr(subprocess, "run", fake(1, "boom\nNo package found"))
    ok, msg = toolhints.run_install("git")
    assert not ok and "No package found" in msg


def test_refresh_path_reads_registry(windows, monkeypatch):
    class Key:
        def __init__(self, v): self.v = v
        def __enter__(self): return self
        def __exit__(self, *a): return False
    fake = types.SimpleNamespace(HKEY_LOCAL_MACHINE="M", HKEY_CURRENT_USER="U",
                                 OpenKey=lambda root, sub: Key(root),
                                 QueryValueEx=lambda k, name: ({"M": "/sys", "U": "/newtool"}[k.v], 1))
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setenv("PATH", "/sys")
    toolhints.refresh_path()
    import os
    assert "/newtool" in os.environ["PATH"].split(os.pathsep)


def test_bug_checks_follow_the_platform(monkeypatch):
    src_win = "import msvcrt\nmsvcrt.getch()\n"
    src_lin = "import fcntl\nfcntl.flock(0, 1)\n"
    monkeypatch.setattr(osinfo, "IS_WINDOWS", True)
    assert analyze_source(src_win, "a.py").can_run
    r = analyze_source(src_lin, "b.py")
    assert not r.can_run and "Windows" in r.bugs[0].message
    monkeypatch.setattr(osinfo, "IS_WINDOWS", False)
    assert not analyze_source(src_win, "a.py").can_run
    assert analyze_source(src_lin, "b.py").can_run


def test_runner_button_offer():
    from PySide6.QtWidgets import QApplication
    from s2gui.gui.run_view import RunView
    app = QApplication.instance() or QApplication([])
    rv = RunView()
    seen = []
    rv.tool_install_clicked.connect(seen.append)
    rv.offer_tool_install("ffmpeg", "FFmpeg")
    assert "FFmpeg" in rv.tool_btn.text() and not rv.tool_btn.isHidden()
    rv.tool_btn.click()
    assert seen == ["ffmpeg"]
    rv.tool_install_done(True, "Installed.")
    assert rv.tool_btn.isHidden()
