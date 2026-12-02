"""v1.1: check for updates."""
import io
import json
import os

import pytest

from s2gui import __version__, updates


def release_json(tag="v9.9.0", assets=True, body="- shiny new thing"):
    return json.dumps({
        "tag_name": tag, "html_url": "https://github.com/olaluwa1243/S2G/releases/tag/" + tag,
        "body": body, "published_at": "2027-01-15T10:00:00Z",
        "assets": [{"name": f"S2G-{tag.lstrip('v')}-x86_64.AppImage", "size": 2_000_000,
                    "browser_download_url": "https://github.com/olaluwa1243/S2G/releases/download/x/S2G.AppImage"}]
        if assets else []}).encode()


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("APPIMAGE", raising=False)
    return tmp_path


def test_version_compare():
    assert updates.parse_version("v1.2.3") == (1, 2, 3)
    assert updates.parse_version("1.10") == (1, 10, 0)
    assert updates.parse_version("2.0.0-beta1") == (2, 0, 0)
    assert updates.is_newer("1.10.0", "1.9.9") and not updates.is_newer("1.0.0", "1.0.0")
    assert not updates.is_newer("0.9.0", "1.0.0")


def test_check_newer_and_current():
    rel = updates.check(fetch=lambda url: release_json())
    assert rel.newer and rel.version == "9.9.0" and rel.published == "2027-01-15"
    assert rel.notes == "- shiny new thing"
    if os.uname().machine == "x86_64":
        assert rel.appimage_url and rel.appimage_size == 2_000_000
    same = updates.check(fetch=lambda url: release_json("v" + __version__))
    assert not same.newer


def test_check_errors_are_human(monkeypatch):
    import urllib.error
    def boom(req, timeout):
        raise urllib.error.HTTPError(updates.API, 404, "nope", {}, None)
    monkeypatch.setattr(updates.urllib.request, "urlopen", boom)
    with pytest.raises(updates.UpdateError, match="No releases"):
        updates.check()
    monkeypatch.setattr(updates.urllib.request, "urlopen",
                        lambda req, timeout: (_ for _ in ()).throw(urllib.error.URLError("dns")))
    with pytest.raises(updates.UpdateError, match="internet"):
        updates.check()
    with pytest.raises(updates.UpdateError):
        updates.check(fetch=lambda url: b"not json")


def test_install_kind_and_commands(monkeypatch, tmp_path):
    assert updates.install_kind() == "git"                       # this checkout
    assert updates.update_command("git").endswith(" pull")
    assert updates.update_command("pipx") == "pipx upgrade s2gui"
    assert "git+https://github.com/olaluwa1243/S2G.git" in updates.update_command("pip")
    img = tmp_path / "S2G.AppImage"
    img.write_bytes(b"x")
    monkeypatch.setenv("APPIMAGE", str(img))
    assert updates.install_kind() == "appimage"


def test_due():
    assert updates.due(None) and updates.due(0)
    assert not updates.due(1000.0, now=1000.0 + 3600)
    assert updates.due(1000.0, now=1000.0 + 2 * 86400)


class FakeResp(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}
    def __enter__(self):
        return self
    def __exit__(self, *a):
        self.close()


def test_replace_appimage(tmp_path):
    target = tmp_path / "S2G.AppImage"
    target.write_bytes(b"old")
    new = b"\x7fELF" + b"\0" * 1_500_000
    seen = []
    out = updates.replace_appimage("https://github.com/x/S2G.AppImage", target, len(new),
                                   progress=lambda d, t: seen.append((d, t)),
                                   opener=lambda req, timeout: FakeResp(new))
    assert out == target and target.read_bytes() == new and os.access(target, os.X_OK)
    assert seen[-1] == (len(new), len(new))
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".part")]


def test_replace_appimage_refuses_bad_downloads(tmp_path):
    target = tmp_path / "S2G.AppImage"
    target.write_bytes(b"old")
    with pytest.raises(updates.UpdateError, match="outside GitHub"):
        updates.replace_appimage("https://evil.example/S2G.AppImage", target)
    html = b"<html>" + b"x" * 1_500_000
    with pytest.raises(updates.UpdateError, match="isn't an AppImage"):
        updates.replace_appimage("https://github.com/x", target, opener=lambda r, timeout: FakeResp(html))
    with pytest.raises(updates.UpdateError, match="incomplete"):
        updates.replace_appimage("https://github.com/x", target, size=5_000_000,
                                 opener=lambda r, timeout: FakeResp(b"\x7fELF" + b"\0" * 1_500_000))
    assert target.read_bytes() == b"old"                          # untouched every time
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".part")]


# ---------------------------------------------------------------- GUI
def _pump(qapp, cond, timeout=10):
    import time
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_dialog_new_version_from_source_checkout(qapp, home):
    from s2gui.gui.update_dialog import UpdateDialog
    d = UpdateDialog(release=updates.check(fetch=lambda u: release_json()))
    d.show()
    assert "9.9.0 is out" in d.headline.text()
    assert "shiny new thing" in d.notes.toPlainText()
    assert d.cmd.isVisible() and d.cmd.text().endswith("pull")    # git checkout -> git pull
    assert not d.install_btn.isVisible()
    d.copy_btn.click()
    from PySide6.QtGui import QGuiApplication
    assert QGuiApplication.clipboard().text() == d.cmd.text()


def test_dialog_up_to_date(qapp, home):
    from s2gui.gui.update_dialog import UpdateDialog
    d = UpdateDialog(release=updates.check(fetch=lambda u: release_json("v" + __version__)))
    assert "up to date" in d.headline.text() and d.cmd.isHidden()


def test_dialog_appimage_one_click(qapp, home, monkeypatch, tmp_path):
    from s2gui.gui.update_dialog import UpdateDialog
    img = tmp_path / "S2G.AppImage"
    img.write_bytes(b"old")
    monkeypatch.setenv("APPIMAGE", str(img))
    rel = updates.check(fetch=lambda u: release_json())
    rel.appimage_url = rel.appimage_url or "https://github.com/x"
    new = b"\x7fELF" + b"\0" * 1_500_000
    rel.appimage_size = len(new)
    real = updates.replace_appimage
    monkeypatch.setattr(updates, "replace_appimage",
                        lambda *a, **k: real(*a, **k, opener=lambda r, timeout: FakeResp(new)))
    d = UpdateDialog(release=rel)
    d.show()
    assert d.install_btn.isVisible() and d.cmd.isHidden()
    d.install_btn.click()
    assert _pump(qapp, lambda: d.restart_btn.isVisible())
    assert "is installed" in d.headline.text() and img.read_bytes() == new


def test_dialog_error_and_live_check(qapp, home, monkeypatch):
    from s2gui.gui.update_dialog import UpdateDialog
    monkeypatch.setattr(updates, "check", lambda *a, **k: (_ for _ in ()).throw(updates.UpdateError("offline!")))
    d = UpdateDialog()
    assert _pump(qapp, lambda: "Couldn't check" in d.headline.text())
    assert "offline!" in d.detail.text() and d.again_btn.isEnabled()


def test_home_banner_and_daily_check(qapp, home, monkeypatch):
    from s2gui.gui import store
    from s2gui.gui.window import MainWindow
    calls = []
    real = updates.check
    def fake_check(*a, **k):
        calls.append(1)
        return real(fetch=lambda u: release_json())
    monkeypatch.setattr(updates, "check", fake_check)
    w = MainWindow()
    w.show()
    assert w.home.update_banner.isHidden()
    w.home.check_updates_quietly()
    assert _pump(qapp, lambda: w.home.update_banner.isVisible())
    assert "9.9.0" in w.home.update_banner.text() and store.setting("update_available") == "9.9.0"
    w.home.check_updates_quietly()                                 # checked today already: no second call
    assert len(calls) == 1 and w.home.update_banner.isVisible()
    assert "9.9.0" in w.home.update_btn.text()      # the footer button says it too
    store.set_setting("auto_update_check", False)                  # turned off: banner stays away
    store.set_setting("last_update_check", 0)
    w.home.update_banner.hide()
    w.home.check_updates_quietly()
    qapp.processEvents()
    assert len(calls) == 1 and w.home.update_banner.isHidden()
    w.close()


def test_about_has_update_button(qapp, home):
    from s2gui.gui.dialogs import AboutDialog
    assert "updates" in AboutDialog().update_btn.text().lower()


def test_cli_update(home, monkeypatch, capsys):
    import sys
    from s2gui import __main__ as cli
    monkeypatch.setattr(updates, "check",
                        lambda *a, **k: updates.Release(version="9.9.0", url="u", notes="- new", newer=True))
    monkeypatch.setattr(sys, "argv", ["s2g", "update"])
    with pytest.raises(SystemExit) as e:
        cli.main()
    out = capsys.readouterr().out
    assert e.value.code == 0 and "9.9.0 is out" in out and "pull" in out
