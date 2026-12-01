"""v1.2: feedback to the maker."""
import io
import json
import urllib.parse

import pytest

from s2gui import feedback as fbm


def fb(msg="The sqlmap form froze when I hit Run", kind="bug", reply="", info="S2G 1.2.0"):
    return fbm.Feedback(kind, msg, reply, info)


def test_subject_and_body():
    f = fb(reply="me@x.com")
    assert f.subject.startswith("[S2G ") and "Bug: The sqlmap form froze" in f.subject
    assert "Reply to: me@x.com" in f.body() and f.body().endswith("S2G 1.2.0")


def test_validation():
    with pytest.raises(fbm.FeedbackError, match="few words"):
        fb(msg="  ").validate()
    with pytest.raises(fbm.FeedbackError, match="email"):
        fb(reply="not an email").validate()
    fb(reply="").validate()


def test_mailto_goes_to_the_maker():
    url = fbm.mailto_url(fb())
    assert url.startswith("mailto:oolayade@yahoo.com?subject=")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url.replace("mailto:", "mailto://x/", 1)).query)
    assert "sqlmap form froze" in q["body"][0]


def test_mailto_long_message_is_cut_to_fit():
    url = fbm.mailto_url(fb(msg="ä" * 20000))
    assert len(url) <= fbm.MAX_URL and "cut short" in urllib.parse.unquote(url)


def test_issue_url():
    url = fbm.issue_url(fb(kind="idea", msg="Add a GIF recorder"))
    assert url.startswith("https://github.com/olaluwa1243/S2G/issues/new?")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert q["labels"] == ["enhancement"] and q["title"][0].startswith("Idea: Add a GIF")


class Resp(io.BytesIO):
    status = 200
    def __enter__(self):
        return self
    def __exit__(self, *a):
        pass


def test_send_needs_setup(monkeypatch):
    monkeypatch.delenv("S2G_FEEDBACK_URL", raising=False)
    monkeypatch.setattr(fbm, "FORM_ID", "")
    assert not fbm.can_send_directly()
    with pytest.raises(fbm.FeedbackError, match="isn't set up"):
        fbm.send(fb())


def test_send_posts_json(monkeypatch):
    monkeypatch.setattr(fbm, "FORM_ID", "abc123")
    seen = {}
    def opener(req, timeout):
        seen["url"], seen["data"] = req.full_url, json.loads(req.data)
        return Resp(b"{}")
    fbm.send(fb(reply="me@x.com"), opener=opener)
    assert seen["url"] == "https://formspree.io/f/abc123"
    assert seen["data"]["email"] == "me@x.com" and "froze" in seen["data"]["message"]
    assert seen["data"]["_subject"].startswith("[S2G")


def test_send_errors_are_human(monkeypatch):
    import urllib.error
    monkeypatch.setenv("S2G_FEEDBACK_URL", "https://example.test/f")
    def down(req, timeout):
        raise urllib.error.URLError("dns")
    with pytest.raises(fbm.FeedbackError, match="internet"):
        fbm.send(fb(), opener=down)


# ---------------------------------------------------------------- GUI
def test_dialog_routes(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("S2G_HOME", str(tmp_path))
    monkeypatch.delenv("S2G_FEEDBACK_URL", raising=False)
    monkeypatch.setattr(fbm, "FORM_ID", "")
    from PySide6.QtGui import QDesktopServices, QGuiApplication
    from s2gui.gui.feedback_dialog import FeedbackDialog
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    d = FeedbackDialog()
    d.show()
    assert not d.send_btn.isVisible()                    # no form id -> no direct send button
    d.mail_btn.click()
    assert not opened and "few words" in d.status.text()  # empty message blocked
    d.message.setPlainText("Love it, thanks!")
    d.kind.setCurrentIndex(d.kind.findData("praise"))
    d.mail_btn.click()
    assert opened[-1].startswith("mailto:oolayade@yahoo.com")
    d.gh_btn.click()
    assert opened[-1].startswith("https://github.com/olaluwa1243/S2G/issues/new")
    d.copy_btn.click()
    assert QGuiApplication.clipboard().text().startswith("To: oolayade@yahoo.com")
    assert "Data:" not in d.feedback().system_info and "S2G" in d.feedback().system_info
    d.info_box.setChecked(False)
    assert d.feedback().system_info == ""


def test_dialog_direct_send(qapp, tmp_path, monkeypatch):
    import time
    monkeypatch.setenv("S2G_HOME", str(tmp_path))
    monkeypatch.setattr(fbm, "FORM_ID", "abc123")
    sent = []
    monkeypatch.setattr(fbm, "send", lambda f, **k: sent.append(f))
    from s2gui.gui.feedback_dialog import FeedbackDialog
    d = FeedbackDialog()
    d.show()
    assert d.send_btn.isVisible()
    d.message.setPlainText("Crash on start")
    d.send_btn.click()
    end = time.time() + 5
    while "Sent" not in d.status.text() and time.time() < end:
        qapp.processEvents()
        time.sleep(0.02)
    assert sent and "Sent" in d.status.text() and d.message.toPlainText() == ""


def test_feedback_buttons_on_home_and_about(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("S2G_HOME", str(tmp_path))
    from s2gui.gui.dialogs import AboutDialog
    from s2gui.gui.window import MainWindow
    w = MainWindow()
    assert "Feedback" in w.home.feedback_btn.text()
    assert "Feedback" in AboutDialog().feedback_btn.text()
    w.close()


def test_direct_send_is_set_up():
    assert fbm.FORM_ID and fbm.endpoint() == f"https://formspree.io/f/{fbm.FORM_ID}"


def test_license_is_mit():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    text = (root / "LICENSE").read_text()
    assert text.startswith("MIT License") and "Olayade Omobolarinwa" in text
