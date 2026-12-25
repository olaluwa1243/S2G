"""v1.0 polish: dark mode, first-run welcome, About."""
import pytest


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    return tmp_path


def test_settings_roundtrip(home):
    from s2gui.gui import store
    assert store.setting("theme", "system") == "system"
    store.set_setting("theme", "dark")
    store.add_recent(str(home))                    # other state still saves alongside
    assert store.setting("theme") == "dark"


def test_theme_cycle_and_palette(qapp, home):
    from PySide6.QtGui import QPalette
    from s2gui.gui import store, theme
    assert theme.current() == "dark"                 # dark is the default look
    assert theme.cycle(qapp) == "system"
    assert theme.cycle(qapp) == "light"
    assert qapp.palette().color(QPalette.ColorRole.Window).lightness() > 150
    assert theme.cycle(qapp) == "dark"
    assert qapp.palette().color(QPalette.ColorRole.Window).lightness() < 60
    assert store.setting("theme") == "dark"
    store.set_setting("theme", "nonsense")
    assert theme.current() == "dark"
    theme.apply(qapp, "light")


def test_home_footer_theme_and_about(qapp, home, monkeypatch):
    from s2gui.gui import store
    from s2gui.gui.dialogs import AboutDialog
    from s2gui.gui.window import MainWindow
    shown = []
    monkeypatch.setattr(AboutDialog, "exec", lambda self: shown.append(self) or 0)
    w = MainWindow()
    w.show()
    assert "dark" in w.home.theme_btn.text()
    w.home.theme_btn.click()
    assert "system" in w.home.theme_btn.text() and store.setting("theme") == "system"
    w.home.about_btn.click()
    assert shown and "S2G" in shown[0].info.toPlainText()
    w.close()


def test_home_centers_when_empty(qapp, home, tmp_path):
    from s2gui.gui import store
    from s2gui.gui.window import MainWindow
    w = MainWindow()
    w.show()
    w.go_home()
    assert w.home.top_space.isVisible() and w.home.recent.isHidden()
    p = tmp_path / "x.py"
    p.write_text("print(1)\n")
    store.add_recent(str(p))
    w.go_home()
    assert not w.home.top_space.isVisible() and w.home.recent.isVisible()
    assert "—" not in w.home.recent.item(0).text()
    w.close()


def test_about_system_info(qapp, home):
    from PySide6.QtGui import QGuiApplication
    from s2gui import __version__
    from s2gui.gui.dialogs import AboutDialog, system_info
    info = system_info()
    assert f"S2G {__version__}" in info and "PySide6" in info and "Sandbox" in info
    d = AboutDialog()
    d.copy_btn.click()
    assert QGuiApplication.clipboard().text() == info and "Copied" in d.copy_btn.text()


def test_welcome_first_run_only(qapp, home):
    from s2gui.gui import launcher_paths
    from s2gui.gui.dialogs import WelcomeDialog, should_welcome
    assert should_welcome()
    d = WelcomeDialog()
    d.show()
    assert d.launcher_box.isVisible() and d.launcher_box.isChecked()
    d.theme_btns["dark"].click()
    from s2gui.gui import theme
    assert theme.current() == "dark"
    d.accept()
    assert not should_welcome()
    assert launcher_paths()[0].exists()              # menu entry added
    d2 = WelcomeDialog()
    assert not d2.launcher_box.isVisibleTo(d2)       # already there: no checkbox
    theme.apply(qapp, "light")


def test_welcome_can_skip_launcher(qapp, home):
    from s2gui.gui import launcher_paths
    from s2gui.gui.dialogs import WelcomeDialog
    d = WelcomeDialog()
    d.launcher_box.setChecked(False)
    d.reject()                                       # closing with X counts as done too
    from s2gui.gui.dialogs import should_welcome
    assert not should_welcome() and not launcher_paths()[0].exists()


def test_first_run_shows_welcome_then_about_once(qapp, home, monkeypatch):
    from s2gui.gui import dialogs
    seen = []
    monkeypatch.setattr(dialogs.WelcomeDialog, "exec", lambda self: seen.append("welcome") or self.accept())
    monkeypatch.setattr(dialogs.AboutDialog, "exec", lambda self: seen.append("about") or 0)
    dialogs.first_run()
    assert seen == ["welcome", "about"]
    dialogs.first_run()                              # second launch: nothing pops up
    assert seen == ["welcome", "about"]


def test_about_has_no_location():
    import inspect
    from s2gui.gui import dialogs
    src = inspect.getsource(dialogs.AboutDialog)
    assert "Made by Olayade Omobolarinwa" in src and "Lagos" not in src
