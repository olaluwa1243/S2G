"""Phase 5: run scripts inside a bubblewrap (bwrap) sandbox.

What a sandboxed script can see:
    • the system (/usr, /etc, ...)            read-only
    • its own project folder                  read + write
    • its Python environment                  read-only
    • a fresh, empty home folder and /tmp     thrown away after the run
    • folders you pick in the form            read-only or read + write
    • the internet                            only if allowed
    • Bluetooth / system services (D-Bus)     only if allowed
    • your screen (for scripts with windows)  only if allowed

Everything else in your home folder (documents, ~/.ssh, browser data, other
projects) simply doesn't exist from the script's point of view.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Optional

from .. import osinfo
from ..analyzer.report import Report

# python modules that mean "needs the internet"
NET_IMPORTS = {"yagooglesearch", "googlesearch", "shodan", "censys", "whois", "tldextract", "pycurl",
               "httplib2", "grequests", "mechanize", "requests_html", "cloudscraper", "tweepy", "praw",
               "requests", "httpx", "aiohttp", "urllib", "urllib3", "http", "socket", "ftplib",
               "paramiko", "smtplib", "websocket", "websockets", "zeroconf", "scapy", "dns",
               "openai", "anthropic", "telegram", "discord", "tweepy", "boto3", "googleapiclient",
               "yt_dlp", "pytube", "selenium", "playwright", "requests_futures", "bs4", "nmap",
               "imaplib", "poplib", "ssl", "xmlrpc", "grpc", "pymongo", "psycopg2", "pymysql",
               "redis", "slack_sdk", "stem", "praw", "instaloader", "shodan", "whois", "ipwhois",
               "netifaces", "speedtest", "ping3", "icmplib"}
DBUS_IMPORTS = {"bleak", "dbus", "dbus_next", "pydbus", "bluetooth", "pybluez", "gi",
                "notify2", "secretstorage", "keyring", "jeepney", "pyudev"}
GUI_IMPORTS = {"tkinter", "PyQt5", "PyQt6", "PySide2", "PySide6", "wx", "kivy", "pygame",
               "pyglet", "arcade", "customtkinter", "dearpygui", "flet", "matplotlib", "cv2",
               "pyautogui", "pynput", "mss", "turtle", "PySimpleGUI", "ttkbootstrap"}
SYSTEM_RO = ["/usr", "/etc", "/opt", "/srv", "/var/lib", "/sys"]
LINK_DIRS = ["/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32"]


@dataclass
class Permissions:
    enabled: bool = True
    network: bool = False
    dbus: bool = False           # Bluetooth, notifications, keyring... (system + session bus)
    display: bool = False        # X11 / Wayland, for scripts that open windows
    read: list[str] = field(default_factory=list)    # extra folders/files, read-only
    write: list[str] = field(default_factory=list)   # extra folders/files, read + write

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "Permissions":
        if not d:
            return cls()
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)

    def summary(self, project: Optional[Path] = None) -> str:
        if not self.enabled:
            return "⚠️ Not sandboxed: the script can see and change everything your user account can."
        bits = [f"only {_tilde(project)}" if project else "only its own folder"]
        bits.append("internet ON" if self.network else "no internet")
        if self.dbus:
            bits.append("Bluetooth/system services ON")
        if self.display:
            bits.append("can open windows")
        if self.read:
            bits.append("reads " + ", ".join(_tilde(p) for p in self.read))
        if self.write:
            bits.append("writes " + ", ".join(_tilde(p) for p in self.write))
        return "🛡️ Sandboxed: " + ", ".join(bits)


@dataclass
class Suggestion:
    """What the analysis thinks a script needs, with reasons for the form."""
    network: list[str] = field(default_factory=list)
    dbus: list[str] = field(default_factory=list)
    display: list[str] = field(default_factory=list)


def _tilde(p) -> str:
    s = str(p)
    home = os.path.expanduser("~")
    return "~" + s[len(home):] if s == home or s.startswith(home + os.sep) else s


# ---------------------------------------------------------------- availability
@lru_cache(maxsize=1)
def availability() -> tuple[bool, str]:
    """(usable, reason). Probes bwrap once, because some kernels block it."""
    if osinfo.IS_WINDOWS:
        return False, "Windows has no sandbox yet, so scripts run with your full access. Only run tools you trust."
    exe = shutil.which("bwrap")
    if not exe:
        return False, "bubblewrap isn't installed (sudo apt install bubblewrap)"
    try:
        r = subprocess.run([exe, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                            "--unshare-pid", "--unshare-net", "--die-with-parent", "true"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"bubblewrap couldn't start ({e})"
    if r.returncode != 0:
        msg = (r.stderr or "").strip().splitlines()[-1:] or ["unknown error"]
        return False, f"bubblewrap is installed but blocked by the system ({msg[0]})"
    return True, ""


def available() -> bool:
    return availability()[0]


# ---------------------------------------------------------------- suggestions
def suggest(report: Report) -> Suggestion:
    s = Suggestion()
    if getattr(report, "runtime", "python") != "python":
        s.network.append("it's a program S2G can't read, and tools like this usually need the internet")
    imports = {d.import_name.split(".")[0] for d in report.dependencies}
    net = sorted(imports & NET_IMPORTS)
    if net:
        s.network.append("uses " + ", ".join(net))
    if any(f.category in ("network", "sends-email") for f in report.security) and not net:
        s.network.append("opens network connections")
    if any(t in ("arp", "nmap", "ping", "curl", "wget", "ssh", "traceroute", "dig", "nslookup")
           for t in report.system_tools):
        s.network.append("runs network tools")
    db = sorted(imports & DBUS_IMPORTS)
    if db:
        s.dbus.append("uses " + ", ".join(db))
    gui = sorted(imports & GUI_IMPORTS)
    if report.interface == "gui" or gui:
        s.display.append("opens windows" + (f" ({', '.join(gui)})" if gui else ""))
    return s


def default_permissions(report: Report, downloaded: bool) -> Permissions:
    """Downloaded code is sandboxed by default; your own scripts are opt-in."""
    s = suggest(report)
    return Permissions(enabled=downloaded and available(), network=bool(s.network),
                       dbus=bool(s.dbus), display=bool(s.display))


def project_folder(script: Path, cwd: Optional[Path] = None) -> Path:
    """The folder a script may use: its downloaded project, its package root, or its own folder."""
    from ..analyzer.deps import project_root
    from ..runner.command import package_mode
    script = Path(script).resolve()
    cands = [project_root(script), script.parent]
    pm = package_mode(script)
    if pm:
        cands.append(pm[0])
    if cwd:
        cands.append(Path(cwd).resolve())
    # the widest of them (they're all ancestors of the script)
    return min(cands, key=lambda p: len(p.parts))


# ---------------------------------------------------------------- building the command
def _python_dirs(python: str) -> list[Path]:
    """Folders the env's interpreter needs: the venv itself and the real Python it points to."""
    p = Path(python)
    dirs = []
    env = p.parent.parent  # <env>/bin/python -> <env>
    if (env / "pyvenv.cfg").exists():
        dirs.append(env)
        for line in (env / "pyvenv.cfg").read_text(errors="ignore").splitlines():
            if line.strip().startswith("home"):
                home = Path(line.split("=", 1)[1].strip())
                dirs.append(home.parent)  # .../bin -> prefix
    real = p.resolve()
    dirs.append(real.parent.parent)
    # stdlib lives under the prefix; uv-managed Pythons keep everything in one folder
    out = []
    for d in dirs:
        d = d.resolve() if d.exists() else d
        if d.exists() and str(d) not in ("/", "/usr") and not any(str(d).startswith(s + "/") for s in SYSTEM_RO):
            out.append(d)
    return list(dict.fromkeys(out))


def _home() -> Path:
    return Path(os.path.expanduser("~")).resolve()


def bwrap_args(perms: Permissions, project: Path, python: str, scratch_home: Optional[Path] = None,
               chdir: Optional[Path] = None) -> list[str]:
    """The bwrap prefix. The caller appends the real command after it."""
    exe = shutil.which("bwrap") or "bwrap"
    a = [exe, "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
         "--unshare-cgroup-try", "--hostname", "s2g-sandbox"]
    if not perms.network:
        a.append("--unshare-net")

    # system, read-only
    for d in SYSTEM_RO:
        if os.path.isdir(d):
            a += ["--ro-bind", d, d]
    for d in LINK_DIRS:  # /bin -> usr/bin on merged-/usr systems
        if os.path.islink(d):
            a += ["--symlink", os.readlink(d), d]
        elif os.path.isdir(d):
            a += ["--ro-bind", d, d]
    a += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/run", "--tmpfs", "/var/tmp"]
    a += ["--dir", "/var/cache"]

    # hide every home folder, then build a fresh one
    home = _home()
    for d in ("/home", "/root", "/mnt", "/media"):
        if os.path.isdir(d):
            a += ["--tmpfs", d]
    if scratch_home:
        scratch_home.mkdir(parents=True, exist_ok=True)
        a += ["--bind", str(scratch_home), str(home)]
    else:
        a += ["--dir", str(home)]

    # DNS on systemd-resolved points /etc/resolv.conf into /run
    if perms.network:
        for d in ("/run/systemd/resolve", "/run/NetworkManager", "/run/resolvconf"):
            if os.path.isdir(d):
                a += ["--ro-bind", d, d]

        for var in ("SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
            v = os.environ.get(var)
            if v and os.path.exists(v) and not v.startswith(tuple(SYSTEM_RO)):
                a += ["--ro-bind", v, v]

    if perms.dbus:
        if os.path.exists("/run/dbus"):
            a += ["--ro-bind", "/run/dbus", "/run/dbus"]  # system bus: BlueZ lives here
        rt = os.environ.get("XDG_RUNTIME_DIR")
        if rt and os.path.exists(os.path.join(rt, "bus")):
            a += ["--ro-bind", os.path.join(rt, "bus"), os.path.join(rt, "bus")]

    if perms.display:
        if os.path.isdir("/tmp/.X11-unix"):
            a += ["--ro-bind", "/tmp/.X11-unix", "/tmp/.X11-unix"]
        xa = os.environ.get("XAUTHORITY")
        if xa and os.path.exists(xa):
            a += ["--ro-bind", xa, xa]
        rt = os.environ.get("XDG_RUNTIME_DIR")
        wl = os.environ.get("WAYLAND_DISPLAY")
        if rt and wl and os.path.exists(os.path.join(rt, wl)):
            a += ["--ro-bind", os.path.join(rt, wl), os.path.join(rt, wl)]

    # the Python environment, read-only
    for d in _python_dirs(python):
        a += ["--ro-bind", str(d), str(d)]

    # folders picked in the form (read-only first, so a writable pick inside one wins)
    for p in perms.read:
        rp = Path(p).expanduser()
        if rp.exists():
            a += ["--ro-bind", str(rp.resolve()), str(rp.resolve())]
    for p in perms.write:
        rp = Path(p).expanduser()
        if rp.exists():
            a += ["--bind", str(rp.resolve()), str(rp.resolve())]

    # the project itself, read + write (last, so nothing above can hide it)
    proj = project.resolve()
    a += ["--bind", str(proj), str(proj), "--chdir", str((chdir or proj).resolve())]
    return a


def sandbox_env(env: dict, home: Optional[Path] = None) -> dict:
    """Environment for the sandboxed process: secrets and session handles removed."""
    out = dict(env)
    for k in list(out):
        if re.search(r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_KEY|CREDENTIAL|_AUTH)", k, re.I):
            out.pop(k)
    for k in ("SSH_AUTH_SOCK", "GPG_AGENT_INFO", "SSH_AGENT_PID"):
        out.pop(k, None)
    out["HOME"] = str(home or _home())
    out["TMPDIR"] = "/tmp"
    out["S2G_SANDBOX"] = "1"
    return out


# ---------------------------------------------------------------- after a run
_PATH_ERR = re.compile(
    r"(?:No such file or directory|Permission denied|Read-only file system|Not a directory)"
    r"(?::|\])\s*'(?P<path>/[^']+)'")
_NET_ERR = re.compile(
    r"Temporary failure in name resolution|Name or service not known|Network is unreachable|"
    r"nodename nor servname|getaddrinfo failed|\[Errno -[23]\]|No address associated with hostname|"
    r"Failed to resolve|NameResolutionError|Max retries exceeded.*(?:resolve|Name)", re.S)


@dataclass
class Blocked:
    kind: str          # network | read | write
    path: str = ""     # folder to allow (for read/write)
    message: str = ""


def quiet_network_block(output: str, perms: Permissions) -> Optional[Blocked]:
    """For scripts that catch their own errors and still 'succeed' (pagodo, many scrapers)."""
    if perms.enabled and not perms.network and _NET_ERR.search(output):
        return Blocked("network", message="The script finished, but it couldn't reach the internet "
                                          "(internet access is off for this script), so its results "
                                          "are probably empty.")
    return None


def explain_block(errors: str, perms: Permissions, project: Path) -> Optional[Blocked]:
    """If a crash looks like the sandbox's doing, say what to allow."""
    if not perms.enabled:
        return None
    if not perms.network and _NET_ERR.search(errors):
        return Blocked("network", message="The script tried to use the internet, but internet "
                                          "access is off for this script.")
    for m in _PATH_ERR.finditer(errors):
        raw = m.group("path")
        p = Path(raw)
        proj = project.resolve()
        if p == proj or proj in p.parents:
            continue
        allowed = [Path(x).expanduser().resolve() for x in perms.read + perms.write]
        # creating a file that isn't there yet is a write, even if the error says "not found"
        writing = "Read-only file system" in m.group(0) or (not p.exists() and p.parent.is_dir())
        if not writing and any(p == a or a in p.parents for a in allowed):
            continue
        # only blame the sandbox for places it actually hides
        if not writing and not (str(p).startswith(("/home", "/root", "/mnt", "/media", "/tmp", "/run"))
                                or str(p).startswith(str(_home()))):
            continue
        folder = p if (p.exists() and p.is_dir()) else p.parent
        if not folder.exists():
            continue  # really missing, not hidden
        if writing:
            return Blocked("write", str(folder), f"The script tried to write to {_tilde(folder)}, "
                                                 "which the sandbox keeps read-only.")
        return Blocked("read", str(folder), f"The script tried to open {_tilde(raw)}, "
                                            "which is hidden by the sandbox.")
    return None


def form_paths(report: Report, values: dict) -> tuple[list[str], list[str]]:
    """Files and folders picked in the form: inputs become readable, outputs writable."""
    from ..analyzer.inputs import is_output
    read, write = [], []
    for f in report.inputs:
        if f.widget not in ("file", "folder"):
            continue
        v = values.get(f.name)
        if not v:
            continue
        items = v if isinstance(v, list) else (str(v).split() if f.multiple else [str(v)])
        for item in items:
            p = Path(item).expanduser()
            if not p.is_absolute():
                continue  # relative to the project, which is already open
            # a file that doesn't exist yet can only be something the script creates
            is_out = is_output(f) or (f.widget == "file" and not p.exists())
            if is_out:
                target = p if p.is_dir() else p.parent
                if target.exists():
                    write.append(str(target))
            elif p.exists():
                read.append(str(p))
    return list(dict.fromkeys(read)), list(dict.fromkeys(write))
