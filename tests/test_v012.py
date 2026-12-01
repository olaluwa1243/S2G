"""v0.12: packaging. Launcher works from pipx/venv/AppImage; envs never sit on the AppImage mount."""
import os
import sys
from pathlib import Path

import pytest

from s2gui import envbuilder
from s2gui.gui import ICON, _quote, install_launcher, launch_command, remove_launcher

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.delenv("APPIMAGE", raising=False)
    monkeypatch.delenv("APPDIR", raising=False)
    return tmp_path


def test_icon_ships_with_the_package():
    assert ICON.is_file() and ICON.read_text().lstrip().startswith("<svg")
    assert 'assets/*' in (ROOT / "pyproject.toml").read_text()


def test_launcher_uses_this_python(data):
    f = install_launcher()
    text = f.read_text()
    assert f"Exec={_quote(sys.executable)} -m s2gui gui %f" in text
    assert "Icon=s2g\n" in text
    assert (data / "icons/hicolor/scalable/apps/s2g.svg").is_file()


def test_launcher_points_at_the_appimage_file(data, tmp_path, monkeypatch):
    app = tmp_path / "My Apps" / "S2G-0.12.0-x86_64.AppImage"
    app.parent.mkdir()
    app.write_text("")
    monkeypatch.setenv("APPIMAGE", str(app))
    assert launch_command() == [str(app), "gui"]
    assert f'Exec="{app}" gui %f' in install_launcher().read_text()  # space in path -> quoted


def test_remove_launcher(data):
    install_launcher()
    gone = remove_launcher()
    assert len(gone) == 2 and not any(p.exists() for p in gone)
    assert remove_launcher() == []


def test_quote_follows_desktop_spec():
    assert _quote("/usr/bin/python3") == "/usr/bin/python3"
    assert _quote("/a b/py") == '"/a b/py"'
    assert _quote('/a"b$c') == '"/a\\"b\\$c"'


def test_envs_build_on_this_python_normally(data):
    assert envbuilder.base_python() == (sys.executable, {})


def test_envs_never_use_the_appimage_mount(tmp_path, monkeypatch):
    ver = f"{sys.version_info.major}.{sys.version_info.minor}"
    mount = tmp_path / "mount"
    host = tmp_path / "host"
    for d in (mount / "usr/bin", host):
        d.mkdir(parents=True)
        py = d / f"python{ver}"
        py.write_text("")
        py.chmod(0o755)
    monkeypatch.setenv("APPIMAGE", "/x/S2G.AppImage")
    monkeypatch.setenv("APPDIR", str(mount))
    monkeypatch.setenv("PATH", os.pathsep.join([str(mount / "usr/bin"), str(host)]))
    assert envbuilder.base_python() == (str(host / f"python{ver}"), {})
    # no system Python of that version: uv fetches its own (kept in its cache)
    monkeypatch.setenv("PATH", str(mount / "usr/bin"))
    base, env = envbuilder.base_python()
    assert base == ver and env["UV_PYTHON_PREFERENCE"] == "only-managed"


def test_appimage_files_present():
    run = ROOT / "packaging/appimage/AppRun"
    assert os.access(run, os.X_OK)
    assert "set -- gui" in run.read_text()  # double-click opens the window
    assert os.access(ROOT / "packaging/build_appimage.sh", os.X_OK)
