"""Shared fixtures: a fake GitHub served from localhost, so tests never touch the internet."""
import http.server
import os
import io
import json
import tarfile
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from s2gui import intake

MAIN = 'import argparse\np = argparse.ArgumentParser()\np.add_argument("name")\nargs = p.parse_args()\n' \
       'from helpers import greet\nif __name__ == "__main__":\n    print(greet(args.name))\n'
HELPERS = 'import requests\ndef greet(n):\n    return "hi " + n\n'


def make_tar(files: dict, top="repo-abc123", evil=False) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        d = tarfile.TarInfo(top)
        d.type = tarfile.DIRTYPE
        tf.addfile(d)
        for name, body in files.items():
            data = body.encode()
            ti = tarfile.TarInfo(f"{top}/{name}")
            ti.size = len(data)
            ti.mode = 0o755
            tf.addfile(ti, io.BytesIO(data))
        if evil:
            for name in (f"{top}/../escaped.py", "/abs.py"):
                ti = tarfile.TarInfo(name)
                ti.size = 2
                tf.addfile(ti, io.BytesIO(b"x\n"))
            ln = tarfile.TarInfo(f"{top}/link.py")
            ln.type = tarfile.SYMTYPE
            ln.linkname = "/etc/passwd"
            tf.addfile(ln)
    return buf.getvalue()


REPO = {
    "tool.py": MAIN,
    "helpers.py": HELPERS,
    "requirements.txt": "requests>=2\n# comment\n-e .\n",
    "README.md": "Run it:\n\n    python tool.py Sosa\n",
    "setup.py": "from setuptools import setup\nsetup()\n",
    "tests/test_tool.py": "def test_x(): pass\n",
    "examples/demo.py": 'if __name__ == "__main__":\n    print(1)\n',
    "sub/other.py": 'import sys\nif __name__ == "__main__":\n    print(sys.argv)\n',
}


class FakeGitHub(http.server.BaseHTTPRequestHandler):
    routes: dict = {}

    def do_GET(self):  # noqa: N802
        body = self.routes.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def gh(monkeypatch, tmp_path):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeGitHub)
    base = f"http://127.0.0.1:{srv.server_port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(intake, "GITHUB", base + "/gh")
    monkeypatch.setattr(intake, "RAW", base + "/raw")
    monkeypatch.setattr(intake, "API", base + "/api")
    monkeypatch.setenv("S2G_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    FakeGitHub.routes = {
        "/gh/me/tool/archive/HEAD.tar.gz": make_tar(REPO),
        "/gh/me/tool/archive/dev.tar.gz": make_tar(REPO),
        "/gh/me/tool/archive/main.tar.gz": make_tar(REPO),
        "/gh/me/multi/archive/HEAD.tar.gz": make_tar({
            "scan.py": 'import sys\nif __name__ == "__main__":\n    print("scan", sys.argv[1])\n',
            "report.py": 'import sys\nif __name__ == "__main__":\n    print("report", sys.argv[1])\n'}),
        "/gh/me/risky/archive/HEAD.tar.gz": make_tar({
            "risky.py": 'import subprocess\nif __name__ == "__main__":\n    subprocess.run(["echo", "hi"])\n'}),
        "/gh/me/evil/archive/HEAD.tar.gz": make_tar({"ok.py": "print(1)\n"}, evil=True),
        "/raw/me/tool/main/tool.py": MAIN.encode(),
        "/raw/me/tool/main/helpers.py": HELPERS.encode(),
        "/raw/me/tool/main/requirements.txt": b"requests\n",
        "/raw/me/solo/main/solo.py": b"import sys\nprint('hello', sys.argv[1])\n",
        "/raw/me/web/main/page.py": b"<!DOCTYPE html><html>nope</html>",
        "/api/gists/0123456789abcdef0123": json.dumps({"files": {
            "hello.py": {"content": "name = input('Name? ')\nprint('hi', name)\n", "truncated": False},
            "notes.md": {"content": "x", "truncated": False}}}).encode(),
    }
    yield base
    srv.shutdown()




@pytest.fixture(scope="session")
def qapp():
    """A single QApplication shared by every GUI test, shut down cleanly at the end.

    Letting Python's garbage collector destroy Qt objects at interpreter exit is what
    caused the random segfault after "156 passed" (worst on Python 3.14), so we close
    every window, flush pending events and shut Qt down ourselves while Python is
    still fully alive.
    """
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    for w in QtWidgets.QApplication.topLevelWidgets():
        w.close()
        w.deleteLater()
    app.processEvents()
    app.sendPostedEvents(None, 0)  # 0 == QEvent.DeferredDelete
    app.processEvents()
    if hasattr(app, "shutdown"):  # PySide6 >= 6.5: deterministic teardown
        app.shutdown()
