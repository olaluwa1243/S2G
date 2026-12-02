"""Drives the real GUI headlessly: open → fill → run → answer → crash → risk gate.

Set S2G_SHOTS=/some/dir to save a screenshot of every step.
"""
import os
import textwrap
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from s2gui.gui import store  # noqa: E402
from s2gui.gui.window import MainWindow  # noqa: E402

S = Path(__file__).parent / "samples"
SHOTS = os.environ.get("S2G_SHOTS")


@pytest.fixture
def app(qapp):
    """One QApplication for the whole test run (see conftest.qapp)."""
    return qapp


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    # auto-answer any dialog with "Yes"/"OK"
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    w = MainWindow()
    w.resize(1100, 760)
    w.show()
    yield w
    if w.bridge and w.bridge.running:
        w.bridge.run.stop(grace=0.5)
    w.close()


def pump(cond, timeout=60.0):
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def shot(w, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        QApplication.processEvents()
        w.grab().save(str(Path(SHOTS) / f"{name}.png"))


def finished(w):
    return w.runner.banner.isVisible()


def write(tmp_path, name, code):
    p = tmp_path / name
    p.write_text(textwrap.dedent(code))
    return str(p)


# ----------------------------------------------------------------------------
def test_home_and_recent(win, tmp_path):
    shot(win, "01_home")
    p = write(tmp_path, "hello.py", "print('hi')\n")
    win.open_script(p)
    win.go_home()
    assert win.home.recent.count() == 1
    shot(win, "02_home_recent")


def test_full_run_with_form(win, tmp_path):
    # the test itself needs Pillow to make a sample image (the script gets its own copy in its env)
    Image = pytest.importorskip("PIL.Image")
    pics = tmp_path / "pics"
    pics.mkdir()
    Image.new("RGB", (1200, 900), "orange").save(pics / "a.png")
    out = tmp_path / "out"

    win.open_script(str(S / "clean_argparse.py"))
    assert win.stack.currentWidget() is win.script
    ed = win.script.form.editors
    assert set(ed) == {"input_folder", "width", "format", "output_dir", "verbose"}
    # Run with the required folder missing -> highlighted, no run
    win.script.run_btn.click()
    assert win.stack.currentWidget() is win.script
    assert "border" in ed["input_folder"].edit.styleSheet()

    ed["input_folder"].set_value(str(pics))
    ed["width"].set_value(300)
    ed["format"].set_value("webp")
    ed["output_dir"].set_value(str(out))
    ed["verbose"].set_value(True)
    shot(win, "03_script_form")
    win.script.run_btn.click()
    assert win.stack.currentWidget() is win.runner
    assert pump(lambda: finished(win), 240)
    shot(win, "04_run_success")
    assert "Finished" in win.runner.banner.text(), win.runner.console.toPlainText()
    assert "done: a.png" in win.runner.console.toPlainText()
    assert Image.open(out / "a.webp").size == (300, 225)
    # values remembered for next time
    assert store.saved_values(str(S / "clean_argparse.py"))["width"] == 300


def test_interactive_prompts_and_password(win, tmp_path):
    p = write(tmp_path, "ask.py", """
        from getpass import getpass
        name = input("Your name? ")
        pin = getpass("Secret PIN: ")
        print(f"hello {name}, pin has {len(pin)} digits")
    """)
    win.open_script(p)
    win.script.form.editors["name"].set_value("Sosa")   # pre-filled
    win.script.run_btn.click()
    # the PIN wasn't pre-filled, so the input bar should open, masked
    assert pump(lambda: win.runner.input_row.isEnabled(), 60)
    from PySide6.QtWidgets import QLineEdit
    assert win.runner.input.echoMode() == QLineEdit.EchoMode.Password
    shot(win, "05_waiting_for_input")
    win.runner.input.setText("1234")
    win.runner.send_btn.click()
    assert pump(lambda: finished(win), 30)
    text = win.runner.console.toPlainText()
    shot(win, "06_interactive_done")
    assert "hello Sosa, pin has 4 digits" in text
    assert "1234" not in text           # masked in the console
    assert "GetPassWarning" not in text  # noise filtered


def test_crash_is_friendly(win, tmp_path):
    p = write(tmp_path, "crashy.py", """
        import argparse
        ap = argparse.ArgumentParser(); ap.add_argument("data_file"); a = ap.parse_args()
        print("loading", a.data_file)
        open(a.data_file).read()
    """)
    win.open_script(p)
    win.script.form.editors["data_file"].set_value(str(tmp_path / "missing.csv"))
    win.script.run_btn.click()
    assert pump(lambda: finished(win), 60)
    shot(win, "07_crash")
    banner = win.runner.banner.text()
    assert "crashed" in banner and "missing.csv" in banner
    assert "Traceback" not in win.runner.console.toPlainText()  # hidden live
    assert win.runner.details_btn.isVisible()
    win.runner.details_btn.click()
    assert "FileNotFoundError" in win.runner.details.toPlainText()
    shot(win, "08_crash_details")


def test_missing_module_offers_install(win, tmp_path):
    p = write(tmp_path, "dyn.py", "import importlib\nimportlib.import_module('s2g_fake_mod_q')\n")
    win.open_script(p)
    win.script.run_btn.click()
    assert pump(lambda: finished(win), 60)
    assert win.runner.install_btn.isVisible()
    assert win.runner.install_btn.property("pkg") == "s2g_fake_mod_q"


def test_stop_button(win, tmp_path):
    p = write(tmp_path, "loop.py", """
        import time
        i = 0
        while True:
            i += 1; print("tick", i, flush=True); time.sleep(0.1)
    """)
    win.open_script(p)
    win.script.run_btn.click()
    assert pump(lambda: "tick 3" in win.runner.console.toPlainText(), 60)
    assert win.runner.stop_btn.isEnabled()
    win.runner.stop_btn.click()
    assert pump(lambda: finished(win), 15)
    assert "Stopped" in win.runner.banner.text()


def test_risky_script_gate(win):
    win.open_script(str(S / "sketchy.py"))
    shot(win, "09_risky_report")
    assert win.script.trust.isVisible()
    assert not win.script.run_btn.isEnabled()
    win.script.trust.setChecked(True)
    assert win.script.run_btn.isEnabled()


def test_cant_run_blocked(win):
    win.open_script(str(S / "python2_script.py"))
    assert not win.script.run_btn.isEnabled()
    shot(win, "10_blocked")


def test_constants_form(win):
    win.open_script(str(S / "messy_constants.py"))
    ed = win.script.form.editors
    assert ed["INPUT_FILE"].value() == "contacts.xlsx"   # current value shown
    assert ed["SEND_EMAILS"].value() is False
    shot(win, "11_constants")


# ---------------------------------------------------------------- polish pass
def test_long_form_folds_extras(win):
    win.open_script(str(S / "many_options.py"))
    form = win.script.form
    assert form.more_button is not None
    assert not form.expanded()
    # essentials stay visible, defaults are tucked away
    assert "target_ip" not in form.advanced
    assert "output" not in form.advanced
    assert {"mdns_timeout", "ble_timeout", "format", "verbose", "active"} <= form.advanced
    assert not form.editors["mdns_timeout"].isVisibleTo(win)
    shot(win, "20_folded")
    form.more_button.click()
    assert form.expanded() and form.editors["mdns_timeout"].isVisibleTo(win)
    shot(win, "21_expanded")
    form.more_button.click()
    # a validation error inside the fold opens it
    form.highlight({"max_hosts"})
    assert form.expanded()


def test_saved_advanced_values_open_fold(win):
    win.open_script(str(S / "many_options.py"))
    win.script.form.set_values({"target_ip": "10.0.0.1", "format": "text"})  # same as default
    assert not win.script.form.expanded()
    win.script.form.set_values({"format": "json"})
    assert win.script.form.expanded()


def test_short_form_not_folded(win):
    win.open_script(str(S / "clean_argparse.py"))
    assert win.script.form.more_button is None


def test_labels_keep_acronyms(win):
    win.open_script(str(S / "many_options.py"))
    labels = {f.name: f.label for f in win.script.report.inputs}
    assert labels["mdns_timeout"] == "mDNS timeout"
    assert labels["ble_timeout"] == "BLE timeout"
    assert labels["from_json"] == "From JSON"
    assert labels["target_ip"] == "Target IP"
    assert labels["no_oui"] == "No OUI"


def test_save_output_only_script_text(win, tmp_path):
    win.open_script(str(S / "many_options.py"))
    win.script.form.editors["target_ip"].set_value("192.168.1.0/24")
    win.script.run_btn.click()
    assert pump(lambda: finished(win))
    rv = win.runner
    assert rv.save_btn.isEnabled()
    text = rv.script_text()
    assert "Audited 192.168.1.0/24 (passive)" in text
    assert "scan 3/3" in text and "scan 1/3" not in text   # progress redraws collapsed
    assert "Preparing" not in text and "─" * 10 not in text  # no setup lines
    assert rv.default_save_name().startswith("many_options-output-")
    out = tmp_path / "saved.txt"
    rv.save_output(str(out))
    assert out.read_text() == text
    shot(win, "22_done_with_save")


def test_console_carriage_returns(app):
    from s2gui.gui.run_view import Console
    c = Console()
    for chunk in ["scan 1/3\r", "scan 2/3\r", "scan 3/3\r", "\n", "done\n"]:
        c.write(chunk)
    assert c.toPlainText() == "scan 3/3\ndone\n"


# ---------------------------------------------------------------- Phase 4: GitHub intake
def fetched_ok(win):
    return not (win.fetcher and win.fetcher.isRunning()) and win.home.get_btn.isEnabled()


def test_paste_link_opens_best_script(win, gh):
    win.home.link.setText("me/tool")
    shot(win, "30_paste_link")
    win.home.get_btn.click()
    assert pump(lambda: win.stack.currentWidget() is win.script, 30)
    assert win.script.report.script.endswith("tool.py")
    assert win.script.origin.isVisible() and "github.com/me/tool" in win.script.origin.text()
    assert win.script.report.pip_packages == ["requests"]
    shot(win, "31_downloaded_script")
    win.go_home()
    assert "from me/tool" in win.home.recent.item(0).text()


def test_link_with_many_scripts_asks(win, gh, monkeypatch):
    asked = {}

    def pick(got):
        asked["n"] = len(got.entries)
        return str(next(e.path for e in got.entries if e.path.name == "scan.py"))
    monkeypatch.setattr(win, "pick_entry", pick)
    win.fetch_link("https://github.com/me/multi")
    assert pump(lambda: win.stack.currentWidget() is win.script, 30)
    assert asked["n"] == 2 and win.script.report.script.endswith("scan.py")


def test_bad_link_shows_error(win, gh):
    win.fetch_link("me/nope")
    assert pump(lambda: fetched_ok(win) and "❌" in win.home.fetch_status.text(), 30)
    assert "Not found" in win.home.fetch_status.text()
    assert win.stack.currentWidget() is win.home
    shot(win, "32_fetch_error")


def test_downloaded_medium_risk_needs_trust(win, gh):
    win.fetch_link("me/risky")
    assert pump(lambda: win.stack.currentWidget() is win.script, 30)
    assert win.script.report.risk_level == "medium"
    assert win.script.trust.isVisible() and not win.script.run_btn.isEnabled()
    win.script.trust.setChecked(True)
    assert win.script.run_btn.isEnabled()


def test_mutex_choice_in_form(win):
    win.open_script(str(S / "mutex_modes.py"))
    ed = win.script.form.editors["passive_or_active"]
    assert ed.combo is not None and ed.combo.count() == 3  # script default + 2 modes
    ed.set_value("Active")
    win.script.form.editors["target"].set_value("10.0.0.1")
    win.script.run_btn.click()
    assert pump(lambda: finished(win))
    assert "mode: active" in win.runner.script_text()


def test_console_renders_colors_and_hides_codes(win, tmp_path):
    p = write(tmp_path, "colors.py", r'''
        print("\x1b[32m[+]\x1b[0m found")
        print("Try: \x1b]8;;https://x.org/go\x1b\\https://x.org\x1b]8;;\x1b\\")
    ''')
    win.open_script(p)
    win.script.run_btn.click()
    assert pump(lambda: finished(win))
    text = win.runner.console.toPlainText()
    assert "[+] found" in text and "Try: https://x.org" in text and "]8;;" not in text
    assert "\x1b" not in win.runner.script_text()
    shot(win, "40_colors")


# ---------------------------------------------------------------- Phase 5: sandbox
from s2gui import sandbox as sb  # noqa: E402

needs_bwrap = pytest.mark.skipif(not sb.available(), reason="bubblewrap not usable here")


def test_local_script_sandbox_is_opt_in(win, tmp_path):
    win.open_script(write(tmp_path, "local.py", "import requests\nprint(1)\n"))
    panel = win.script.sandbox
    assert not panel.enable.isChecked()
    assert panel.permissions().network  # suggested from `import requests`, used once turned on
    shot(win, "20_sandbox_local")


@needs_bwrap
def test_downloaded_script_sandboxed_by_default(win, gh):
    win.fetch_link("me/tool")
    assert pump(lambda: win.stack.currentWidget() is win.script, 30)
    assert win.script.sandbox.enable.isChecked()
    shot(win, "21_sandbox_downloaded")


@needs_bwrap
def test_blocked_then_allow_and_rerun(win, tmp_path):
    secret = tmp_path / "elsewhere"
    secret.mkdir()
    (secret / "note.txt").write_text("found me")
    proj = tmp_path / "proj"
    proj.mkdir()
    p = write(proj, "peek.py", f"print(open('{secret}/note.txt').read())\n")
    win.open_script(p)
    win.script.sandbox.enable.setChecked(True)
    win.script.run_btn.click()
    assert pump(lambda: finished(win), 240)
    assert "sandbox" in win.runner.banner.text().lower(), win.runner.console.toPlainText()
    assert win.runner.allow_btn.isVisible()
    assert "Sandboxed" in win.runner.console.toPlainText()
    shot(win, "22_sandbox_blocked")
    win.runner.allow_btn.click()
    assert pump(lambda: finished(win) and "Finished" in win.runner.banner.text(), 240), \
        win.runner.console.toPlainText()
    assert "found me" in win.runner.console.toPlainText()
    # the allowance is remembered
    assert str(secret) in store.permissions(p)["read"]
    shot(win, "23_sandbox_allowed")


@needs_bwrap
def test_success_but_internet_blocked(win, tmp_path):
    p = write(tmp_path, "quiet.py", """
        import socket
        try:
            socket.getaddrinfo("example.com", 443)
        except Exception as e:
            print("[ERROR] lookup failed:", e)
    """)
    win.open_script(p)
    win.script.sandbox.enable.setChecked(True)
    win.script.sandbox.net.setChecked(False)
    win.script.run_btn.click()
    assert pump(lambda: finished(win), 240)
    assert "blocked its internet" in win.runner.banner.text()
    assert win.runner.allow_btn.isVisible()
    shot(win, "24_sandbox_quiet_net")


# ---------------------------------------------------------------- Phase 6a: results
def test_results_panel_shows_files_not_just_log(win, tmp_path):
    p = write(tmp_path, "scrape.py", """
        import json
        urls = ["https://example.com/a", "https://example.com/b"]
        open("found.txt", "w").write("\\n".join(urls) + "\\n")
        json.dump({"urls": urls}, open("found.json", "w"))
        open("scrape.log", "w").write("chatty log")
        for i in range(30):
            print("working on item", i)
        print("Total URLs found: 2")
    """)
    win.open_script(p)
    win.script.run_btn.click()
    assert pump(lambda: finished(win), 240)
    rv = win.runner
    assert "Total URLs found: 2" in rv.banner.text()
    assert rv.results.isVisible()
    names = [c.name for c in rv.results.changes]
    assert set(names) == {"found.txt", "found.json", "scrape.log"} and names[-1] == "scrape.log"
    assert "https://example.com/a" in rv.results.preview.toPlainText()
    assert not rv.console.isVisible() and rv.log_btn.isVisible()   # log folds away
    shot(win, "30_results")
    rv.log_btn.click()
    assert rv.console.isVisible() and "working on item 29" in rv.console.toPlainText()
    assert pump(lambda: not win.bridge.running, 10)
    win.start_run()   # run again: panel resets, then fills again
    assert not rv.results.isVisible() and rv.console.isVisible()
    assert pump(lambda: finished(win), 240)


def test_no_files_keeps_console(win, tmp_path):
    win.open_script(write(tmp_path, "hi.py", "print('Processed 3 items')\n"))
    win.script.run_btn.click()
    assert pump(lambda: finished(win), 240)
    assert not win.runner.results.isVisible() and win.runner.console.isVisible()
    assert "Processed 3 items" in win.runner.banner.text()


def test_missing_output_file_is_flagged(win, tmp_path):
    p = write(tmp_path, "saver.py", """
        import argparse, time
        ap = argparse.ArgumentParser()
        ap.add_argument("--output-file")
        a = ap.parse_args()
        print("Results: 0 found so far")
        # only writes at the very end, like pagodo's JSON file
    """)
    win.open_script(p)
    win.script.form.editors["output_file"].set_value(str(tmp_path / "out.json"))
    win.script.run_btn.click()
    assert pump(lambda: finished(win), 240)
    assert "wasn't created" in win.runner.banner.text()
    shot(win, "31_missing_output")


def test_exit_zero_with_error_line_is_not_green(win, tmp_path, monkeypatch):
    p = write(tmp_path, "picky.py", """
        import argparse, os, sys
        ap = argparse.ArgumentParser()
        ap.add_argument("-g", "--dorks-file")
        a = ap.parse_args()
        if not a.dorks_file or not os.path.isfile(a.dorks_file):
            print("Specify a valid file containing Google dorks with -g")
            sys.exit(0)
        print("read", open(a.dorks_file).read().strip())
    """)
    fake_home = tmp_path / "home_dir"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))   # don't touch the real home folder
    (fake_home / ".s2g-test-dorks.txt").write_text("site:x.example")
    if True:
        win.open_script(p)
        win.script.form.editors["dorks_file"].set_value("/nope/missing.txt")
        win.script.run_btn.click()
        assert pump(lambda: finished(win), 240)
        assert "reported a problem" in win.runner.banner.text()
        shot(win, "32_complaint")
        # ~ is expanded like in a terminal
        assert pump(lambda: not win.bridge.running, 10)
        win.script.form.editors["dorks_file"].set_value("~/.s2g-test-dorks.txt")
        win.start_run()
        assert pump(lambda: finished(win), 240)
        assert "Finished in" in win.runner.banner.text() and "problem" not in win.runner.banner.text()
        assert "read site:x.example" in win.runner.console.toPlainText()


# ---------------------------------------------------------------- Phase 6b: saved apps
from s2gui.gui import apps as apps_mod  # noqa: E402

GREETER = """
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--times", type=int, default=1)
    a = ap.parse_args()
    for _ in range(a.times):
        print("hi", a.name)
    print(f"Done: greeted {a.times} times")
"""


def pin(win, monkeypatch, name, icon="🎵"):
    def fake_exec(self):
        self.name.setText(name)
        self._pick(icon)
        return True
    monkeypatch.setattr(apps_mod.PinDialog, "exec", fake_exec)
    win.pin_current()


def test_pin_and_reopen_app_with_its_own_settings(win, tmp_path, monkeypatch):
    p = write(tmp_path, "greeter.py", GREETER)
    win.open_script(p)
    win.script.form.editors["name"].set_value("Sosa")
    win.script.form.editors["times"].set_value(3)
    pin(win, monkeypatch, "Greet Sosa")
    a = store.apps()[0]
    assert a["name"] == "Greet Sosa" and a["icon"] == "🎵" and a["values"]["name"] == "Sosa"
    assert "Greet Sosa" in win.script.pin_btn.text()

    # same script, a second app with different settings
    win.script.form.editors["name"].set_value("Ada")
    win.script.form.editors["times"].set_value(1)
    pin(win, monkeypatch, "Greet Ada", "🤖")
    assert [x["name"] for x in store.apps()] == ["Greet Sosa", "Greet Ada"]

    win.go_home()
    assert win.home.apps.isVisible() and len(win.home.apps.tiles) == 2
    shot(win, "40_apps_home")

    # opening an app restores *its* values, not whatever was used last
    win.home.apps.tiles[a["id"]].click()
    assert win.stack.currentWidget() is win.script
    assert win.script.form.values()["name"] == "Sosa" and win.script.form.values()["times"] == 3


def test_run_now_records_last_result(win, tmp_path, monkeypatch):
    p = write(tmp_path, "greeter.py", GREETER)
    win.open_script(p)
    win.script.form.editors["name"].set_value("Sosa")
    win.script.form.editors["times"].set_value(2)
    pin(win, monkeypatch, "Greeter")
    app_id = store.apps()[0]["id"]
    win.go_home()
    win.home.apps.run_app.emit(app_id)       # right-click > Run now
    assert pump(lambda: finished(win), 240)
    assert "hi Sosa" in win.runner.console.toPlainText()
    a = store.app(app_id)
    assert a["last_status"] == "ok" and a["last_headline"] == "Done: greeted 2 times" and a["last_run"]
    win.go_home()
    tile = win.home.apps.tiles[app_id].text()
    assert "✅" in tile and "Done: greeted 2 times" in tile
    shot(win, "41_apps_after_run")


def test_app_remembers_changes_and_can_be_renamed_and_unpinned(win, tmp_path, monkeypatch):
    p = write(tmp_path, "greeter.py", GREETER)
    win.open_script(p)
    win.script.form.editors["name"].set_value("Sosa")
    pin(win, monkeypatch, "Greeter")
    app_id = store.apps()[0]["id"]
    win.open_app(app_id)
    win.script.form.editors["name"].set_value("Sam")
    win.start_run()
    assert pump(lambda: finished(win), 240)
    assert store.app(app_id)["values"]["name"] == "Sam"     # the app keeps how you last ran it

    def fake_exec(self):
        self.name.setText("Hello tool")
        return True
    monkeypatch.setattr(apps_mod.PinDialog, "exec", fake_exec)
    win.home.apps.rename(app_id)
    assert store.app(app_id)["name"] == "Hello tool"
    store.remove_app(app_id)
    win.go_home()
    assert not win.home.apps.isVisible()


def test_missing_script_app_does_not_crash(win, tmp_path, monkeypatch):
    p = write(tmp_path, "gone.py", "print(1)\n")
    win.open_script(p)
    pin(win, monkeypatch, "Gone")
    Path(p).unlink()
    win.go_home()
    app_id = store.apps()[0]["id"]
    assert "missing" in win.home.apps.tiles[app_id].text()
    win.open_app(app_id)          # warns, stays on Home
    assert win.stack.currentWidget() is win.home


def test_icon_and_name_suggestions(tmp_path):
    from s2gui.analyzer import analyze_source
    r = analyze_source("import dns.resolver\nimport argparse\n", str(tmp_path / "x.py"))
    assert apps_mod.guess_icon(r, "dnsrecon") == "📡"
    assert apps_mod.suggest_name("/x/dnsrecon/__main__.py", {"title": "darkoperator/dnsrecon"}) == "dnsrecon"
    assert apps_mod.suggest_name("/x/tools/image_resizer.py", None) == "Image resizer"
    assert apps_mod.suggest_name("/x/sleuth/__main__.py", None) == "Sleuth"


def test_scan_folder_dialog_pins_checked(win, tmp_path):
    import shutil
    from PySide6.QtCore import Qt
    from s2gui.gui import store
    d = tmp_path / "tools"
    d.mkdir()
    samples = Path(__file__).parent / "samples"
    for n in ("clean_argparse.py", "python2_script.py", "mutex_modes.py"):
        shutil.copy(samples / n, d)
    dlg = win.scan_folder(str(d))
    assert pump(lambda: dlg.result is not None, 30)
    assert dlg.tree.topLevelItemCount() == 3
    assert not dlg.pin_btn.isEnabled()
    last = dlg.tree.topLevelItem(2)
    assert "python2_script" in last.text(0) and "⛔" in last.text(2)
    assert not (last.flags() & Qt.ItemFlag.ItemIsUserCheckable)
    dlg.select_ready()
    assert dlg.pin_btn.text() == "📌 Pin 2 selected"
    shot(dlg, "50_scan_dialog")
    assert dlg.pin_checked() == 2
    assert sorted(a["name"] for a in store.apps()) == ["clean_argparse", "mutex_modes"]
    assert pump(lambda: len(win.home.apps.tiles) == 2, 5), (list(win.home.apps.tiles), store.apps())
    assert "📌" in dlg.tree.topLevelItem(0).text(0)  # now marked as pinned, no checkbox
    dlg.tree.setCurrentItem(dlg.tree.topLevelItem(0))
    dlg.open_btn.click()
    assert pump(lambda: win.script.report is not None, 10)
    shot(win, "51_after_scan_open")


def test_explain_crash_with_ai(win, tmp_path, monkeypatch):
    import threading
    from http.server import ThreadingHTTPServer
    from s2gui import ai
    from tests.test_ai import FakeAI
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    FakeAI.seen, FakeAI.status = [], 200
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeAI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        p = write(tmp_path, "calc.py", """
            import argparse
            ap = argparse.ArgumentParser(); ap.add_argument("--count", type=int, default=0)
            ap.add_argument("--password"); a = ap.parse_args()
            print(10 / a.count)
        """)
        win.open_script(p)
        win.script.form.editors["password"].set_value("hunter22")
        win.script.run_btn.click()
        assert pump(lambda: finished(win), 60)
        assert win.runner.ai_btn.isVisible()
        # not set up yet: the button opens settings; fill them in like a person would
        from s2gui.gui import ai_settings

        def fake_exec(dlg):
            dlg.provider.setCurrentIndex(list(ai.PROVIDERS).index("anthropic"))
            dlg.key.setText("sk-ant-test-1234567890")
            dlg.url.setText(f"http://127.0.0.1:{srv.server_port}")
            shot(dlg, "60_ai_settings")
            dlg.save()
            return 1
        monkeypatch.setattr(ai_settings.AISettings, "exec", fake_exec)
        win.runner.ai_btn.click()
        assert pump(lambda: "divided by zero" in win.runner.ai_box.toPlainText(), 30), \
            win.runner.ai_box.toPlainText()
        assert win.runner.ai_btn.text() == "🤖 Ask again"
        sent = FakeAI.seen[-1][2]["messages"][0]["content"]
        assert "hunter22" not in sent and "ZeroDivisionError" in sent
        assert "AI: Anthropic" in win.home.ai_btn.text()
        shot(win, "61_ai_explained")
        win.start_run()  # a new run clears the old explanation
        assert pump(lambda: finished(win), 60)
        assert "divided by zero" not in win.runner.ai_box.toPlainText()
    finally:
        srv.shutdown()


def test_ai_settings_dialog_tests_and_saves(app, tmp_path, monkeypatch):
    from s2gui import ai
    from s2gui.gui.ai_settings import AISettings
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    d = AISettings()
    d.provider.setCurrentIndex(list(ai.PROVIDERS).index("anthropic"))
    d.save()
    assert "needs an API key" in d.status.text() and not ai.load().provider
    d.provider.setCurrentIndex(list(ai.PROVIDERS).index("ollama"))
    assert not d.key.isEnabled() and "llama3.2" in d.model.placeholderText()
    d.url.setText("http://127.0.0.1:1")
    d.test()
    assert pump(lambda: "Couldn't reach" in d.status.text(), 20), d.status.text()
    d.save()
    assert ai.load().provider == "ollama"


@pytest.mark.skipif(os.name == "nt", reason="the fake program is a shell script")
def test_program_that_isnt_python_runs_from_the_window(win, tmp_path):
    from test_v140 import SCRIPT
    tool = tmp_path / "scan"
    tool.write_text(SCRIPT)
    tool.chmod(0o755)
    win.open_script(str(tool))
    assert win.stack.currentWidget() is win.script
    assert win.script.report.runtime == "program"
    ed = win.script.form.editors
    assert {"command", "target", "count", "verbose", "extra_args"} <= set(ed)
    ed["target"].set_value("x.test")
    ed["verbose"].set_value(True)
    win.script.run_btn.click()
    assert win.stack.currentWidget() is win.runner
    assert pump(lambda: finished(win), 120)
    assert "ARGS:--target x.test --verbose" in win.runner.console.toPlainText(), win.runner.console.toPlainText()
