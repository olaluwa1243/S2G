"""Windows support. These run on Linux too: they fake the platform and check what S2G would do."""
import subprocess
import sys
from pathlib import Path

import pytest

from s2gui import osinfo, sandbox, updates
from s2gui.envbuilder import _venv_python, data_dir
from s2gui.runner import terminal


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(osinfo, "IS_WINDOWS", True)
    monkeypatch.delenv("S2G_HOME", raising=False)
    return monkeypatch


def test_venv_python_path_per_platform(win):
    assert osinfo.venv_python(Path("/e")).as_posix().endswith("Scripts/python.exe")
    win.setattr(osinfo, "IS_WINDOWS", False)
    assert osinfo.venv_python(Path("/e")).as_posix().endswith("bin/python")
    assert _venv_python(Path("/e")).as_posix().endswith("bin/python")


def test_data_home_uses_localappdata(win, tmp_path):
    win.setenv("LOCALAPPDATA", str(tmp_path))
    assert osinfo.data_home() == tmp_path
    assert data_dir() == tmp_path / "s2g"


def test_process_group_options(win):
    kw = osinfo.group_kwargs()
    assert "creationflags" in kw and "start_new_session" not in kw
    win.setattr(osinfo, "IS_WINDOWS", False)
    assert osinfo.group_kwargs() == {"start_new_session": True}
    assert osinfo.hide_console_kwargs() == {}


def test_sandbox_is_off_on_windows_with_a_clear_reason(win):
    sandbox.availability.cache_clear()
    ok, why = sandbox.availability()
    sandbox.availability.cache_clear()
    assert not ok
    assert "Windows has no sandbox" in why and "bubblewrap" not in why


def test_stop_uses_taskkill_on_windows(win):
    calls = []
    win.setattr(subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    osinfo.kill_tree(1234)
    assert calls == [["taskkill", "/PID", "1234", "/T", "/F"]]


def test_stop_really_ends_a_script_and_its_child(tmp_path):
    """Linux path of the same Stop button: the child process must die too."""
    from s2gui.runner import ScriptRun, build_plan
    from s2gui.analyzer import analyze
    script = tmp_path / "hang.py"
    script.write_text("import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\ntime.sleep(60)\n")
    plan = build_plan(analyze(script), {})
    run = ScriptRun(sys.executable, plan, on_output=lambda *a: None)
    run.start()
    import time
    time.sleep(0.8)
    run.stop(grace=1)
    assert run.proc.wait(timeout=5) is not None


def test_terminal_batch_file(win):
    text = terminal.launcher_batch(["C:\\Py\\python.exe", "-u", "my tool.py"], {"PATH": "C:\\x", "K": "50%"},
                                   Path("C:/work"), "tool.py", Path("C:/tmp/s"))
    assert text.count("\r\n") == len(text.splitlines())          # real Windows line endings
    assert 'set "K=50%%"' in text                                  # % is escaped for cmd
    assert '"C:\\Py\\python.exe" "-u" "my tool.py"' in text
    assert text.rstrip().endswith('del "%~f0"')                   # holds form values, deletes itself last
    assert "rmdir /s /q" in text
    assert terminal.find_terminal()[1] == ["/k"]


def test_windows_installer_asset_is_found(win):
    data = {"tag_name": "v9.0.0", "html_url": "https://x", "assets": [
        {"name": "S2G-9.0.0-x86_64.AppImage", "browser_download_url": "https://a", "size": 1},
        {"name": "S2G-9.0.0-windows-x64-setup.exe", "browser_download_url": "https://w", "size": 2},
        {"name": "S2G-9.0.0-windows-x64.zip", "browser_download_url": "https://z", "size": 3}]}
    import json
    rel = updates.check("1.0.0", fetch=lambda url: json.dumps(data).encode())
    assert rel.windows_url == "https://w"


def test_install_kind_windows_bundle(win, tmp_path):
    win.setattr(sys, "prefix", str(tmp_path))
    win.delenv("APPIMAGE", raising=False)
    assert updates.install_kind() != "windows"
    (tmp_path / "S2G_BUNDLE").write_text("1")
    assert updates.install_kind() == "windows"
    assert updates.update_command("windows") == ""


def test_start_menu_shortcut(win, tmp_path, monkeypatch):
    from s2gui import gui
    monkeypatch.setenv("APPDATA", str(tmp_path))
    lnk = gui.launcher_paths()[0]
    assert lnk.name == "S2G.lnk" and "Start Menu" in lnk.as_posix()
    made = {}

    def fake_run(cmd, env=None, **kw):
        made.update(env)
        lnk.write_bytes(b"x")
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert gui.install_launcher() == lnk
    assert made["S2G_ARGS"].endswith("-m s2gui gui")
    assert made["S2G_ICON"].endswith("s2g.ico")
    assert gui.remove_launcher() == [lnk] and not lnk.exists()


def test_icon_for_windows_ships():
    ico = Path(__file__).resolve().parent.parent / "s2gui" / "assets" / "s2g.ico"
    assert ico.read_bytes()[:4] == b"\x00\x00\x01\x00"


def test_analyze_survives_a_cp1252_console(tmp_path):
    """Windows consoles are cp1252: the health report's box characters must not crash it."""
    import os
    script = tmp_path / "t.py"
    script.write_text("import argparse\np=argparse.ArgumentParser()\np.add_argument('--n',type=int)\np.parse_args()\n")
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
    r = subprocess.run([sys.executable, "-m", "s2gui", "analyze", str(script)], capture_output=True, env=env)
    assert r.returncode == 0, r.stderr.decode(errors="replace")[-400:]


# ---- 1.4.2: one-click updates
def test_upgrade_argv_per_install():
    assert updates.upgrade_argv("pipx") == ["pipx", "upgrade", "s2gui"]
    a = updates.upgrade_argv("pip")
    assert a[1:4] == ["-m", "pip", "install"] and a[-1] == updates.PIP_SPEC
    assert updates.upgrade_argv("git") is None and updates.upgrade_argv("appimage") is None


def test_run_upgrade_ok_and_failure():
    class R:
        def __init__(self, code, out="", err=""):
            self.returncode, self.stdout, self.stderr = code, out, err
    assert updates.run_upgrade("pipx", runner=lambda *a, **k: R(0, "a\nupgraded s2gui\n")) == "upgraded s2gui"
    with pytest.raises(updates.UpdateError, match="failed: boom"):
        updates.run_upgrade("pipx", runner=lambda *a, **k: R(1, "", "boom"))

    def missing(*a, **k):
        raise FileNotFoundError("pipx")
    with pytest.raises(updates.UpdateError, match="pipx upgrade s2gui"):
        updates.run_upgrade("pipx", runner=missing)
    with pytest.raises(updates.UpdateError):
        updates.run_upgrade("git")


class _Resp:
    def __init__(self, data):
        self.data, self.headers = data, {"Content-Length": str(len(data))}
        self.pos = 0

    def read(self, n):
        c = self.data[self.pos:self.pos + n]
        self.pos += n
        return c

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_download_installer_checks(tmp_path):
    good = b"MZ" + b"\0" * 1_200_000
    p = updates.download_installer("https://github.com/o/r/x.exe", opener=lambda req, timeout: _Resp(good),
                                   dest_dir=tmp_path)
    assert p.read_bytes() == good
    with pytest.raises(updates.UpdateError, match="outside GitHub"):
        updates.download_installer("https://evil.example/x.exe", dest_dir=tmp_path)
    with pytest.raises(updates.UpdateError, match="isn't a Windows installer"):
        updates.download_installer("https://github.com/o/r/x.exe", dest_dir=tmp_path,
                                   opener=lambda req, timeout: _Resp(b"PK" + b"\0" * 1_200_000))
    with pytest.raises(updates.UpdateError, match="incomplete"):
        updates.download_installer("https://github.com/o/r/x.exe", dest_dir=tmp_path,
                                   opener=lambda req, timeout: _Resp(b"MZ123"))
    assert not (tmp_path / "S2G-setup.exe").exists()


def test_installer_script_waits_installs_relaunches():
    bat = updates.installer_script(Path("C:/t/S2G-setup.exe"), Path("C:/a/python/pythonw.exe"), 4242)
    assert "4242" in bat and bat.index("tasklist") < bat.index("/SILENT") < bat.index("-m s2gui gui")
    assert "\r\n" in bat
    assert 'findstr /C:" 4242 "' in bat          # exact PID match, not a loose substring
    assert "geq 30 goto go" in bat               # can't wait forever


def test_update_helper_has_a_hidden_console_not_none(monkeypatch, tmp_path):
    import subprocess
    seen = {}
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: seen.update(k))
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(subprocess, "DETACHED_PROCESS", 0x8, raising=False)
    monkeypatch.setattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    updates.launch_windows_update(tmp_path / "S2G-setup.exe")
    assert seen["creationflags"] & 0x08000000
    assert not seen["creationflags"] & 0x8      # DETACHED_PROCESS makes ping/find pop up windows
