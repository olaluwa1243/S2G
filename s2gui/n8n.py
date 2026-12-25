"""Set up n8n (free, self-hosted automation) next to S2G, so n8n can run your chains.

n8n Community edition is free. We install it only on this computer (127.0.0.1) and never use its
"Execute Command" node (n8n 2.x turns it off). n8n talks to S2G through the local trigger instead,
using a plain HTTP Request node.

Two ways to run it:
  docker  the official container, on the host network so it can reach the S2G trigger (Linux)
  node    npm installs n8n into S2G's own folder; no admin rights needed
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from . import osinfo
from .envbuilder import data_dir

CONTAINER = "s2g-n8n"
VOLUME = "s2g_n8n_data"
IMAGE = "docker.n8n.io/n8nio/n8n"
N8N_PORT = 5678
URL = f"http://127.0.0.1:{N8N_PORT}"

Say = Callable[[str], None]


def home() -> Path:
    return data_dir() / "n8n"


def have_docker() -> bool:
    return shutil.which("docker") is not None


def have_node() -> bool:
    return shutil.which("node") is not None and shutil.which("npm") is not None


def choose_mode(prefer: Optional[str] = None) -> tuple[Optional[str], str]:
    """(mode, why). Docker on Linux if it's there; otherwise Node. Never guesses silently."""
    d, n = have_docker(), have_node()
    linux = sys.platform.startswith("linux")
    if prefer == "node" and n:
        return "node", ""
    if prefer == "docker" and d and linux:
        return "docker", ""
    if d and linux:
        return "docker", ""
    if n:
        return "node", ""
    if d:
        return None, ("Docker is installed, but on this system S2G can only reach n8n in Docker on Linux. "
                      "Install Node.js (nodejs.org) and try again.")
    return None, "Install Docker or Node.js first (nodejs.org), then come back here."


def is_up(timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", N8N_PORT), timeout=timeout):
            return True
    except OSError:
        return False


def docker_exists() -> bool:
    if not have_docker():
        return False
    r = subprocess.run(["docker", "ps", "-a", "--filter", f"name=^{CONTAINER}$", "--format", "{{.Names}}"],
                       capture_output=True, text=True, timeout=20)
    return CONTAINER in r.stdout.split()


def node_installed() -> bool:
    return (home() / "node_modules" / ".bin" / ("n8n.cmd" if os.name == "nt" else "n8n")).exists()


def installed() -> Optional[str]:
    try:
        if docker_exists():
            return "docker"
    except (OSError, subprocess.SubprocessError):
        pass
    return "node" if node_installed() else None


def docker_run_cmd() -> list[str]:
    """Host network so n8n reaches the S2G trigger at 127.0.0.1; n8n itself listens on 127.0.0.1 only."""
    return ["docker", "run", "-d", "--name", CONTAINER, "--restart", "unless-stopped", "--network", "host",
            "-v", f"{VOLUME}:/home/node/.n8n",
            "-e", "N8N_LISTEN_ADDRESS=127.0.0.1", "-e", f"N8N_PORT={N8N_PORT}",
            "-e", "N8N_SECURE_COOKIE=false", "-e", "N8N_DIAGNOSTICS_ENABLED=false",
            "-e", "N8N_PERSONALIZATION_ENABLED=false",
            IMAGE]


def node_env() -> dict[str, str]:
    return {**os.environ, "N8N_LISTEN_ADDRESS": "127.0.0.1", "N8N_PORT": str(N8N_PORT),
            "N8N_USER_FOLDER": str(home() / "data"), "N8N_SECURE_COOKIE": "false",
            "N8N_DIAGNOSTICS_ENABLED": "false", "N8N_PERSONALIZATION_ENABLED": "false"}


def _stream(cmd: list[str], say: Say, **kw) -> int:
    say("$ " + " ".join(cmd))
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             text=True, errors="replace", **kw)
    except OSError as e:
        say(f"❌ Couldn't run {cmd[0]}: {e}")
        return 127
    assert p.stdout is not None
    for line in p.stdout:
        say(line.rstrip())
    return p.wait()


def install(say: Say, prefer: Optional[str] = None) -> bool:
    """Download and start n8n. Safe to run again."""
    mode, why = choose_mode(prefer)
    if not mode:
        say("❌ " + why)
        return False
    say(f"📦 Setting up n8n with {mode}. The first time downloads a few hundred MB, so be patient.")
    if mode == "docker":
        if docker_exists():
            say("n8n is already installed here. Starting it.")
            return start(say)
        code = _stream(docker_run_cmd(), say)
        if code != 0:
            say("❌ Docker couldn't start n8n. If it says permission denied, add yourself to the docker group "
                "(sudo usermod -aG docker $USER, then log out and in) or ask me for the sudo version.")
            return False
    else:
        home().mkdir(parents=True, exist_ok=True)
        npm = shutil.which("npm") or "npm"
        code = _stream([npm, "install", "--prefix", str(home()), "n8n", "--no-audit", "--no-fund"], say)
        if code != 0:
            say("❌ npm couldn't install n8n (it needs a Node version n8n supports, and internet).")
            return False
        if not start(say):
            return False
    return wait_until_up(say)


def start(say: Say) -> bool:
    kind = installed()
    if kind is None:
        say("n8n isn't installed yet. Press Set up n8n.")
        return False
    if is_up():
        say("n8n is already running.")
        return True
    if kind == "docker":
        return _stream(["docker", "start", CONTAINER], say) == 0 and wait_until_up(say)
    exe = str(home() / "node_modules" / ".bin" / ("n8n.cmd" if os.name == "nt" else "n8n"))
    log = open(home() / "n8n.log", "ab")
    try:
        p = subprocess.Popen([exe, "start"], env=node_env(), stdout=log, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, cwd=str(home()), **osinfo.group_kwargs())
    except OSError as e:
        say(f"❌ Couldn't start n8n: {e}")
        return False
    (home() / "n8n.pid").write_text(str(p.pid))
    say("Started n8n in the background.")
    return wait_until_up(say)


def stop(say: Say) -> bool:
    kind = installed()
    if kind == "docker":
        return _stream(["docker", "stop", CONTAINER], say) == 0
    pidf = home() / "n8n.pid"
    if pidf.exists():
        try:
            osinfo.kill_tree(int(pidf.read_text().strip()), force=False, pgid=None)
        except (ValueError, OSError):
            pass
        pidf.unlink(missing_ok=True)
        say("Stopped n8n.")
        return True
    say("n8n isn't running from S2G.")
    return False


def wait_until_up(say: Say, seconds: int = 90) -> bool:
    import time
    end = time.time() + seconds
    while time.time() < end:
        if is_up():
            say(f"✅ n8n is running at {URL} (this computer only). First visit asks you to make a free local account.")
            return True
        time.sleep(1.5)
    say("⏳ n8n is still starting. Give it another minute, then press Open n8n.")
    return False


# ── the workflow template ─────────────────────────────────────────────────────────────

def workflow_template(chain: dict, port: int, token: str) -> dict:
    """A workflow n8n can import (or paste on its canvas): Manual Trigger → run the chain and wait.
    The token is inside it, so treat the file like a password."""
    from urllib.parse import quote
    from .trigger import chain_summary
    s = chain_summary(chain)
    body = {"params": {k: (v or f"YOUR_{k.upper()}") for k, v in s["params"].items()}}
    url = f"http://127.0.0.1:{port}/chains/{quote(chain['name'], safe='')}/run?wait=1"
    return {
        "name": f"S2G: {chain['name']}",
        "nodes": [
            {"id": "s2g-start", "name": "Start", "type": "n8n-nodes-base.manualTrigger", "typeVersion": 1,
             "position": [0, 0], "parameters": {}},
            {"id": "s2g-run", "name": f"Run {chain['name']} in S2G", "type": "n8n-nodes-base.httpRequest",
             "typeVersion": 4.2, "position": [260, 0],
             "parameters": {
                 "method": "POST", "url": url,
                 "sendHeaders": True,
                 "headerParameters": {"parameters": [{"name": "Authorization", "value": f"Bearer {token}"}]},
                 "sendBody": True, "specifyBody": "json", "jsonBody": json.dumps(body, indent=2),
                 "options": {"timeout": 3600000}}},
        ],
        "connections": {"Start": {"main": [[{"node": f"Run {chain['name']} in S2G", "type": "main", "index": 0}]]}},
        "pinData": {}, "settings": {"executionOrder": "v1"},
    }
