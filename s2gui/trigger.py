"""A tiny local API so other tools (n8n, a cron job, a script) can run your S2G chains.

Safety, because this lets something else start programs:
  * off unless you turn it on, and it only listens on 127.0.0.1 (this computer)
  * every request needs the secret token (Authorization: Bearer ...)
  * browsers are refused (Origin header) and so are odd Host names (DNS rebinding)
  * it can only run chains you already saved, with their declared parameters, nothing else
  * it never grants trust: a risky tool only runs if YOU already marked that app trusted in S2G
"""
from __future__ import annotations

import hmac
import json
import re
import secrets
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

HOST = "127.0.0.1"
DEFAULT_PORT = 5679           # n8n itself uses 5678
MAX_RUNNING = 2
MAX_WAIT = 3600
TAIL = 4000
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
HOSTS_OK = {"127.0.0.1", "localhost", "[::1]"}


def token() -> str:
    """The secret. Made once, kept in S2G's settings."""
    from .gui import store
    t = store.setting("trigger_token")
    if not t:
        t = secrets.token_urlsafe(24)
        store.set_setting("trigger_token", t)
    return t


def new_token() -> str:
    from .gui import store
    store.set_setting("trigger_token", secrets.token_urlsafe(24))
    return token()


def port() -> int:
    from .gui import store
    try:
        return int(store.setting("trigger_port", DEFAULT_PORT))
    except (TypeError, ValueError):
        return DEFAULT_PORT


def chain_summary(rec: dict) -> dict:
    from . import chains as ch
    try:
        params = ch.from_dict(rec).params
    except ch.ChainError:
        params = {}
    return {"id": rec["id"], "name": rec["name"], "params": params,
            "steps": [s["app"] if isinstance(s, dict) else str(s) for s in rec.get("steps", [])],
            "last_status": rec.get("last_status"), "last_run": rec.get("last_run")}


class Job:
    def __init__(self, chain: dict, params: dict[str, str]):
        self.id = uuid.uuid4().hex[:12]
        self.chain = chain
        self.params = params
        self.status = "running"          # running | ok | failed | stopped
        self.exit_code: Optional[int] = None
        self.output = ""
        self.work: Optional[str] = None
        self.started = time.time()
        self.proc: Optional[subprocess.Popen] = None
        self.done = threading.Event()

    def public(self) -> dict:
        files = []
        if self.work and Path(self.work).is_dir():
            files = sorted(p.name for p in Path(self.work).iterdir() if p.is_file())
        return {"job": self.id, "chain": self.chain["name"], "status": self.status,
                "exit_code": self.exit_code, "seconds": round(time.time() - self.started, 1),
                "work_folder": self.work, "files": files, "output_tail": self.output[-TAIL:]}


class Service:
    """The jobs and the rules. The HTTP layer is a thin skin over this, so tests can poke it directly."""

    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()

    def running(self) -> int:
        return sum(1 for j in self.jobs.values() if j.status == "running")

    def list_chains(self) -> list[dict]:
        from .gui import store
        return [chain_summary(c) for c in store.chains()]

    def start(self, name: str, params: Optional[dict]) -> tuple[int, dict]:
        from . import chain_cli
        from . import chains as ch
        c = chain_cli.find_chain(name)
        if c is None:
            return 404, {"error": f"No chain called {name}."}
        if isinstance(c, list):
            return 400, {"error": "More than one chain matches: " + ", ".join(x["name"] for x in c)}
        declared = chain_summary(c)["params"]
        params = params or {}
        if not isinstance(params, dict):
            return 400, {"error": "params must be an object like {\"target\": \"example.com\"}."}
        extra = [k for k in params if k not in declared]
        if extra:
            return 400, {"error": f"This chain has no parameter called {', '.join(extra)}. "
                                  f"It takes: {', '.join(declared) or 'none'}."}
        clean = {}
        for k, v in params.items():
            if isinstance(v, (dict, list)) or v is None:
                return 400, {"error": f"Parameter {k} must be text or a number."}
            clean[k] = str(v)
        try:
            ch.resolve_params(ch.from_dict(c), clean)
        except ch.ChainError as e:
            return 400, {"error": str(e)}
        with self.lock:
            if self.running() >= MAX_RUNNING:
                return 429, {"error": f"{MAX_RUNNING} chains are already running. Try again when one finishes."}
            job = Job(c, clean)
            self.jobs[job.id] = job
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        self._prune()
        return 202, job.public()

    def _run(self, job: Job) -> None:
        from . import chain_cli
        from .gui import store
        args = ["run-chain", job.chain["id"]]
        for k, v in job.params.items():
            args += ["--set", f"{k}={v}"]
        # never --i-trust-this: only apps the person already trusted may run risky code
        try:
            job.proc = subprocess.Popen(chain_cli.cli_command(args), stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            assert job.proc.stdout is not None
            for raw in iter(job.proc.stdout.readline, b""):
                job.output = (job.output + ANSI.sub("", raw.decode("utf-8", "replace")))[-TAIL * 3:]
            job.proc.wait()
            job.exit_code = job.proc.returncode
        except OSError as e:
            job.output += f"Couldn't start: {e}\n"
            job.exit_code = 127
        rec = store.chain(job.chain["id"]) or {}
        job.work = rec.get("last_work")
        job.status = "ok" if job.exit_code == 0 else ("stopped" if job.exit_code == 130 else "failed")
        job.done.set()

    def _prune(self) -> None:
        done = [j for j in self.jobs.values() if j.status != "running"]
        for j in sorted(done, key=lambda j: j.started)[:-50]:
            self.jobs.pop(j.id, None)

    def stop_all(self) -> None:
        for j in list(self.jobs.values()):
            if j.status == "running" and j.proc and j.proc.poll() is None:
                j.proc.terminate()


def make_handler(service: Service, secret: str):
    class H(BaseHTTPRequestHandler):
        server_version = "S2G"
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):  # quiet
            pass

        def _send(self, code: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _guard(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
            if host not in HOSTS_OK or self.headers.get("Origin"):
                self._send(403, {"error": "Not allowed."})
                return False
            sent = self.headers.get("Authorization", "")
            if not sent.startswith("Bearer ") or not hmac.compare_digest(sent[7:].strip().encode(), secret.encode()):
                self._send(401, {"error": "Missing or wrong token. Send: Authorization: Bearer <token>"})
                return False
            return True

        def do_GET(self):
            if not self._guard():
                return
            u = urlparse(self.path)
            if u.path == "/health":
                return self._send(200, {"ok": True, "app": "S2G", "running": service.running()})
            if u.path == "/chains":
                return self._send(200, {"chains": service.list_chains()})
            m = re.fullmatch(r"/jobs/([0-9a-f]+)", u.path)
            if m:
                job = service.jobs.get(m.group(1))
                return self._send(200, job.public()) if job else self._send(404, {"error": "No such job."})
            self._send(404, {"error": "Not found. Try /chains, /chains/<name>/run or /jobs/<id>."})

        def do_POST(self):
            if not self._guard():
                return
            u = urlparse(self.path)
            m = re.fullmatch(r"/chains/([^/]+)/run", u.path)
            if not m:
                return self._send(404, {"error": "Not found. Try POST /chains/<name>/run"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 100_000:
                    return self._send(413, {"error": "Too big."})
                body = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, json.JSONDecodeError):
                return self._send(400, {"error": "Body must be JSON."})
            if not isinstance(body, dict):
                return self._send(400, {"error": "Body must be a JSON object."})
            from urllib.parse import unquote
            code, out = service.start(unquote(m.group(1)), body.get("params", {}))
            qs = parse_qs(u.query)
            if code == 202 and (qs.get("wait") or ["0"])[0] in ("1", "true", "yes"):
                job = service.jobs[out["job"]]
                try:
                    secs = min(float((qs.get("timeout") or [MAX_WAIT])[0]), MAX_WAIT)
                except ValueError:
                    secs = MAX_WAIT
                job.done.wait(secs)
                out = job.public()
                code = 200
            self._send(code, out)

    return H


class TriggerServer:
    def __init__(self, port_: Optional[int] = None, secret: Optional[str] = None):
        self.port = port_ if port_ is not None else port()
        self.secret = secret or token()
        self.service = Service()
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None

    @property
    def running(self) -> bool:
        return self.httpd is not None

    def start(self) -> int:
        """Start listening on this computer only. Returns the port (0 asks the system for a free one)."""
        if self.httpd:
            return self.port
        self.httpd = ThreadingHTTPServer((HOST, self.port), make_handler(self.service, self.secret))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="s2g-trigger")
        self.thread.start()
        return self.port

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        self.service.stop_all()


_server: Optional[TriggerServer] = None


def current() -> Optional[TriggerServer]:
    return _server if _server and _server.running else None


def turn_on() -> TriggerServer:
    """Used by the window: start (once) and remember that it should come back next time."""
    global _server
    from .gui import store
    if not current():
        _server = TriggerServer()
        _server.start()
    store.set_setting("trigger_on", True)
    return _server  # type: ignore[return-value]


def turn_off() -> None:
    global _server
    from .gui import store
    if _server:
        _server.stop()
        _server = None
    store.set_setting("trigger_on", False)


def autostart() -> None:
    from .gui import store
    if store.setting("trigger_on", False) and not current():
        try:
            turn_on()
        except OSError:
            store.set_setting("trigger_on", False)   # port taken: stay off rather than guess


def serve_forever() -> int:
    """`s2g serve`: run the trigger in the terminal until Ctrl+C."""
    srv = TriggerServer()
    try:
        srv.start()
    except OSError as e:
        print(f"❌ Couldn't listen on {HOST}:{srv.port}: {e}")
        return 1
    print(f"🔌 S2G trigger on http://{HOST}:{srv.port}  (this computer only)")
    print(f"   Token: {srv.secret}")
    print("   Try:   curl -H 'Authorization: Bearer <token>' " f"http://{HOST}:{srv.port}/chains")
    print("   Ctrl+C to stop.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.stop()
        print("\nStopped.")
    return 0
