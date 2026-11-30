"""Static security scan, written for people who don't read code.

Severity: low | medium | high | critical
Each rule explains in plain English what the script *can* do. This is a
warning system, not proof of safety: obfuscated code can hide from it,
which is why S2G will also run scripts in a sandbox (Phase 5).
"""
from __future__ import annotations

import ast
import re

from .astutil import build_import_map, kwarg, literal, resolve, src_line
from .report import Finding

# exact dotted call name -> (category, severity, message)
CALL_RULES: dict[str, tuple[str, str, str]] = {
    # deleting things
    "os.remove": ("deletes-files", "medium", "Can delete files."),
    "os.unlink": ("deletes-files", "medium", "Can delete files."),
    "os.rmdir": ("deletes-files", "medium", "Can delete folders."),
    "os.removedirs": ("deletes-files", "medium", "Can delete folders."),
    "shutil.rmtree": ("deletes-files", "high", "Can delete entire folders and everything inside them."),
    "shutil.move": ("moves-files", "low", "Moves files around."),
    # running other programs
    "os.system": ("runs-commands", "medium", "Runs system commands on your computer."),
    "os.popen": ("runs-commands", "medium", "Runs system commands on your computer."),
    "subprocess.run": ("runs-commands", "medium", "Runs other programs or system commands."),
    "subprocess.call": ("runs-commands", "medium", "Runs other programs or system commands."),
    "subprocess.check_call": ("runs-commands", "medium", "Runs other programs or system commands."),
    "subprocess.check_output": ("runs-commands", "medium", "Runs other programs or system commands."),
    "subprocess.Popen": ("runs-commands", "medium", "Runs other programs or system commands."),
    "pty.spawn": ("runs-commands", "high", "Opens an interactive shell. Often used in backdoors."),
    # hidden / dynamic code
    "eval": ("hidden-code", "high", "Runs code that is built while the script runs, so you can't see it in advance."),
    "exec": ("hidden-code", "high", "Runs code that is built while the script runs, so you can't see it in advance."),
    "compile": ("hidden-code", "medium", "Builds new code while running."),
    "__import__": ("hidden-code", "medium", "Loads modules by name at runtime, which can hide what it really uses."),
    "importlib.import_module": ("hidden-code", "low", "Loads modules by name at runtime."),
    "pickle.loads": ("unsafe-loading", "medium", "Loads pickled data, which can run hidden code if the data is malicious."),
    "pickle.load": ("unsafe-loading", "medium", "Loads pickled data, which can run hidden code if the data is malicious."),
    "marshal.loads": ("hidden-code", "high", "Loads raw compiled code, a common trick to hide what a script does."),
    # system / privileges
    "ctypes.CDLL": ("low-level", "medium", "Talks directly to system libraries."),
    "os.chmod": ("permissions", "low", "Changes file permissions."),
    "os.setuid": ("permissions", "high", "Tries to change which user it runs as."),
    "os.kill": ("kills-processes", "medium", "Can stop other running programs."),
    "os.getenv": ("reads-env", "low", "Reads environment variables (sometimes where passwords and API keys live)."),
    "os.environ.get": ("reads-env", "low", "Reads environment variables (sometimes where passwords and API keys live)."),
    "socket.socket": ("network", "medium", "Opens raw network connections."),
    "smtplib.SMTP": ("sends-email", "medium", "Sends emails."),
    "smtplib.SMTP_SSL": ("sends-email", "medium", "Sends emails."),
    "webbrowser.open": ("opens-browser", "low", "Opens web pages in your browser."),
}

# whole modules -> rule (triggered on import)
MODULE_RULES: dict[str, tuple[str, str, str]] = {
    "requests": ("network", "low", "Connects to the internet."),
    "httpx": ("network", "low", "Connects to the internet."),
    "aiohttp": ("network", "low", "Connects to the internet."),
    "urllib": ("network", "low", "Connects to the internet."),
    "http.client": ("network", "low", "Connects to the internet."),
    "ftplib": ("network", "medium", "Uploads or downloads files over FTP."),
    "paramiko": ("network", "medium", "Connects to other computers over SSH."),
    "pynput": ("keyboard-mouse", "high", "Can record keystrokes and mouse movement (keylogger territory)."),
    "keyboard": ("keyboard-mouse", "high", "Can record or fake keystrokes (keylogger territory)."),
    "pyautogui": ("keyboard-mouse", "medium", "Controls your mouse and keyboard."),
    "mss": ("screen-capture", "medium", "Takes screenshots."),
    "PIL.ImageGrab": ("screen-capture", "medium", "Takes screenshots."),
    "pyperclip": ("clipboard", "low", "Reads or writes your clipboard."),
    "browser_cookie3": ("steals-data", "critical", "Reads browser cookies, which can hijack your logged-in accounts."),
    "win32crypt": ("steals-data", "high", "Decrypts saved Windows passwords."),
    "ctypes": ("low-level", "low", "Talks directly to system libraries."),
}

# string literals pointing at sensitive places
SENSITIVE_PATTERNS: list[tuple[re.Pattern, str, str, str]] = [
    (re.compile(r"\.ssh(/|\\|$)|id_rsa|id_ed25519"), "sensitive-files", "critical",
     "References your SSH keys, which give access to servers and GitHub."),
    (re.compile(r"\.aws/|\.azure/|\.kube/config|gcloud/"), "sensitive-files", "critical",
     "References cloud account credentials."),
    (re.compile(r"\.gnupg"), "sensitive-files", "high", "References your encryption keys."),
    (re.compile(r"Login Data|Cookies|\.mozilla/firefox|google-chrome|BraveSoftware|logins\.json|key4\.db"),
     "steals-data", "critical", "References browser data (saved passwords or cookies)."),
    (re.compile(r"wallet\.dat|\.electrum|Exodus|metamask", re.I), "steals-data", "critical",
     "References crypto wallet files."),
    (re.compile(r"/etc/shadow|/etc/sudoers"), "system-files", "critical", "Touches protected system password files."),
    (re.compile(r"/etc/passwd"), "system-files", "medium", "Reads the system user list."),
    (re.compile(r"\.bashrc|\.zshrc|\.profile|crontab|/etc/cron|systemd/system|autostart"),
     "persistence", "high", "Touches startup files, a way to make something run every time you log in."),
    (re.compile(r"(^|\s)sudo\s"), "admin", "high", "Tries to run something as administrator (sudo)."),
    (re.compile(r"rm\s+-rf?\s+(/|~|\$HOME)"), "deletes-files", "critical", "Contains a command that wipes folders."),
    (re.compile(r"curl[^|]*\|\s*(ba)?sh|wget[^|]*\|\s*(ba)?sh"), "downloads-and-runs", "critical",
     "Downloads something from the internet and runs it immediately."),
    (re.compile(r"discord(app)?\.com/api/webhooks|api\.telegram\.org/bot"), "sends-data-out", "high",
     "Sends data to a Discord/Telegram bot. Fine for alert bots, but also how stolen data gets sent out."),
    (re.compile(r"(nc|ncat|netcat)\s+-e|/dev/tcp/"), "backdoor", "critical", "Contains a reverse-shell pattern (remote control of your computer)."),
]

DECODERS = {"base64.b64decode", "base64.b32decode", "base64.a85decode", "base64.decodebytes",
            "codecs.decode", "zlib.decompress", "bytes.fromhex", "binascii.unhexlify", "lzma.decompress",
            "gzip.decompress", "bz2.decompress"}

_ORDER = ["low", "medium", "high", "critical"]


def _bump(sev: str, steps: int = 1) -> str:
    return _ORDER[min(_ORDER.index(sev) + steps, len(_ORDER) - 1)]


def scan(tree: ast.AST, lines: list[str]) -> list[Finding]:
    aliases = build_import_map(tree)
    findings: list[Finding] = []

    def add(cat, sev, msg, node=None):
        ln = getattr(node, "lineno", None)
        findings.append(Finding(cat, sev, msg, ln, src_line(lines, ln)))

    # imports
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
        for n in names:
            if n.split(".")[:2] == ["urllib", "parse"] or n in ("urllib.error",):
                continue  # urllib.parse only takes URLs apart; it never connects anywhere
            rule = MODULE_RULES.get(n) or MODULE_RULES.get(n.split(".")[0])
            if rule:
                add(*rule, node=node)

    # calls
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = resolve(node.func, aliases) or ""
        rule = CALL_RULES.get(fn)
        if not rule and fn.startswith(("os.exec", "os.spawn")):
            rule = ("runs-commands", "medium", "Replaces itself with another program.")
        if not rule and isinstance(node.func, ast.Attribute) and node.func.attr in ("unlink", "rmdir") \
                and not fn.startswith("os."):
            rule = ("deletes-files", "medium", "Can delete files (pathlib).")
        if not rule:
            continue
        cat, sev, msg = rule

        # shell=True makes command injection easy
        if cat == "runs-commands" and literal(kwarg(node, "shell")) is True:
            sev, msg = _bump(sev), msg + " It uses shell=True, which is riskier."
        # deleting/running with a value we can't see in advance
        if cat in ("deletes-files", "runs-commands") and node.args:
            a0 = node.args[0]
            if isinstance(a0, (ast.List, ast.Tuple)) and a0.elts and isinstance(literal(a0.elts[0]), str):
                msg += f' (runs "{literal(a0.elts[0])}")'
            elif literal(a0, default=None) is None:
                msg += " The target is decided while running, not written in the code."
        # eval/exec of decoded data = obfuscation, the classic malware move
        if cat == "hidden-code" and node.args:
            inner = node.args[0]
            for sub in ast.walk(inner):
                if isinstance(sub, ast.Call) and (resolve(sub.func, aliases) or "") in DECODERS:
                    sev = "critical"
                    msg = ("Decodes hidden (encoded) code and runs it. This is the #1 trick malware uses "
                           "to hide what it does. Don't run this unless you fully trust the source.")
                    break
            # eval(input()) = user can run anything
            for sub in ast.walk(inner):
                if isinstance(sub, ast.Call) and (resolve(sub.func, aliases) or "") == "input":
                    msg = "Runs whatever text is typed in as code. A typo can do real damage."
                    break
        add(cat, sev, msg, node)

    # sensitive strings. Text that's only shown to people (print, logging, help, errors,
    # docstrings) can mention `sudo rm -rf` without doing it, so command patterns skip those.
    shown = _message_strings(tree, aliases)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for pat, cat, sev, msg in SENSITIVE_PATTERNS:
                if cat in COMMAND_CATS and id(node) in shown:
                    continue
                if pat.search(node.value):
                    add(cat, sev, msg, node)

    # large opaque blobs (encoded payloads)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)) and len(node.value) > 400:
            v = node.value if isinstance(node.value, str) else node.value.decode("latin-1")
            if re.fullmatch(r"[A-Za-z0-9+/=\s]{400,}", v) or re.fullmatch(r"[0-9a-fA-F\s]{400,}", v):
                add("hidden-code", "high",
                    "Contains a large block of encoded data. Could be an image or a hidden payload.", node)

    return _dedupe(findings)


COMMAND_CATS = {"admin", "deletes-files", "downloads-and-runs", "backdoor"}
_SHOW_FUNCS = {"print", "input", "warnings.warn", "sys.exit", "exit", "quit"}
_SHOW_METHODS = {"debug", "info", "warning", "warn", "error", "critical", "exception", "log",
                 "secho", "echo", "print", "rule", "status"}
_SHOW_KWARGS = {"help", "description", "epilog", "usage", "prompt", "msg", "message"}


def _message_strings(tree: ast.AST, aliases) -> set[int]:
    """ids of string constants that are only displayed: print/log args, help text, errors, docstrings."""
    roots: list[ast.AST] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = resolve(node.func, aliases) or ""
            meth = node.func.attr if isinstance(node.func, ast.Attribute) else ""
            if name in _SHOW_FUNCS or meth in _SHOW_METHODS:
                roots += node.args
            roots += [k.value for k in node.keywords if k.arg in _SHOW_KWARGS]
        elif isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            roots += node.exc.args
        elif isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
                roots.append(node.body[0].value)
    out: set[int] = set()
    for r in roots:
        # a message that is also a call (print(run("sudo x"))) only covers its plain text parts
        stack = [r]
        while stack:
            n = stack.pop()
            if isinstance(n, ast.Call):
                continue
            if isinstance(n, ast.Constant):
                out.add(id(n))
            stack.extend(ast.iter_child_nodes(n))
    return out


def scan_text(source: str) -> list[Finding]:
    """Fallback for scripts that don't even parse: regex-only scan."""
    findings = []
    lines = source.splitlines()
    for i, line in enumerate(lines, 1):
        for pat, cat, sev, msg in SENSITIVE_PATTERNS:
            if pat.search(line):
                findings.append(Finding(cat, sev, msg, i, line.strip()[:160]))
        if re.search(r"\b(eval|exec)\s*\(", line):
            findings.append(Finding("hidden-code", "high", "Runs dynamically built code.", i, line.strip()[:160]))
        if re.search(r"shutil\.rmtree|os\.remove", line):
            findings.append(Finding("deletes-files", "medium", "Can delete files.", i, line.strip()[:160]))
    return _dedupe(findings)


def _dedupe(findings: list[Finding]) -> list[Finding]:
    """Same category + message once per line; collapse repeats of low-severity notes."""
    seen = set()
    out = []
    low_seen: dict[str, Finding] = {}
    for f in sorted(findings, key=lambda f: (-_ORDER.index(f.severity), f.line or 0)):
        key = (f.category, f.message, f.line)
        if key in seen:
            continue
        seen.add(key)
        if f.severity == "low":
            if f.category in low_seen:
                continue  # one "connects to the internet" is enough
            low_seen[f.category] = f
        out.append(f)
    return out
