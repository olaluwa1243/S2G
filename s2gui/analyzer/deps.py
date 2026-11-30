"""Figures out what needs installing: pip packages and system tools."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from .astutil import build_import_map, literal, resolve
from .report import Dependency, Finding

# Import names that don't match their pip package name.
IMPORT_TO_PIP = {
    "cv2": "opencv-python", "PIL": "Pillow", "sklearn": "scikit-learn", "skimage": "scikit-image",
    "yaml": "PyYAML", "bs4": "beautifulsoup4", "dotenv": "python-dotenv", "dateutil": "python-dateutil",
    "Crypto": "pycryptodome", "Cryptodome": "pycryptodomex", "OpenSSL": "pyOpenSSL", "jwt": "PyJWT",
    "serial": "pyserial", "usb": "pyusb", "magic": "python-magic", "docx": "python-docx",
    "pptx": "python-pptx", "fitz": "PyMuPDF", "telegram": "python-telegram-bot", "discord": "discord.py",
    "googleapiclient": "google-api-python-client", "google.generativeai": "google-generativeai",
    "attr": "attrs", "win32api": "pywin32", "win32con": "pywin32", "win32gui": "pywin32",
    "wx": "wxPython", "gi": "PyGObject", "Levenshtein": "python-Levenshtein", "zmq": "pyzmq",
    "MySQLdb": "mysqlclient", "psycopg2": "psycopg2-binary", "sentencepiece": "sentencepiece",
    "speech_recognition": "SpeechRecognition", "pytube": "pytube", "yt_dlp": "yt-dlp",
    "moviepy": "moviepy", "ffmpeg": "ffmpeg-python", "websocket": "websocket-client",
    "socketio": "python-socketio", "engineio": "python-engineio", "slugify": "python-slugify",
    "multipart": "python-multipart", "jose": "python-jose", "Bio": "biopython", "tensorflow": "tensorflow",
    "torch": "torch", "playwright": "playwright", "selenium": "selenium", "kivy": "Kivy",
    "pygame": "pygame", "customtkinter": "customtkinter", "pyautogui": "PyAutoGUI", "nacl": "PyNaCl",
}

# pip package -> system program it needs (pip can't install these).
PKG_NEEDS_TOOL = {
    "pytesseract": "tesseract", "pydub": "ffmpeg", "moviepy": "ffmpeg", "ffmpeg-python": "ffmpeg",
    "whisper": "ffmpeg", "yt-dlp": "ffmpeg (optional, for merging)", "pdf2image": "poppler-utils",
    "playwright": "browser binaries (run: playwright install)", "selenium": "a browser + driver",
    "pyaudio": "portaudio", "PyGObject": "GTK libraries", "python-magic": "libmagic",
    "mysqlclient": "MySQL client libraries",
}
KNOWN_TOOLS = {"ffmpeg", "ffprobe", "tesseract", "git", "docker", "node", "npm", "java", "wget",
               "curl", "convert", "magick", "pdftotext", "youtube-dl", "yt-dlp", "adb", "nmap", "zip", "unzip"}

# Popular packages, used to catch typosquats like "requessts".
POPULAR = ["requests", "numpy", "pandas", "flask", "django", "matplotlib", "scipy", "pillow",
           "selenium", "beautifulsoup4", "urllib3", "boto3", "pyyaml", "colorama", "setuptools",
           "openai", "fastapi", "pydantic", "tqdm", "rich", "click", "typer", "httpx", "aiohttp",
           "cryptography", "opencv-python", "scikit-learn", "tensorflow", "torch", "pygame",
           "python-dotenv", "jinja2", "sqlalchemy", "pytest", "discord.py", "telethon", "tweepy",
           "yt-dlp", "pyautogui", "psutil", "paramiko", "websockets", "lxml", "openpyxl"]


def _distance(a: str, b: str) -> int:
    a, b = a.lower(), b.lower()
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def typosquat_warnings(packages: list[str]) -> list[Finding]:
    out = []
    popular_lower = {p.lower() for p in POPULAR}
    for pkg in packages:
        if pkg.lower() in popular_lower or len(pkg) < 5:
            continue
        for real in POPULAR:
            if _distance(pkg, real) == 1:
                out.append(Finding(
                    category="typosquat", severity="high",
                    message=f'Package "{pkg}" looks like a misspelling of the popular "{real}". '
                            f"Fake look-alike packages are a common way to sneak malware in.",
                ))
                break
    return out


def _local_modules(script: Path) -> set[str]:
    names = set()
    for p in script.parent.iterdir():
        if p.suffix == ".py":
            names.add(p.stem)
        elif p.is_dir() and (p / "__init__.py").exists():
            names.add(p.name)
    return names


def _read_requirements(script: Path) -> list[str]:
    req = script.parent / "requirements.txt"
    if not req.exists():
        return []
    pkgs = []
    for line in req.read_text(errors="ignore").splitlines():
        line = line.split("#")[0].strip()
        if not line or line.startswith("-"):
            continue
        pkgs.append(re.split(r"[<>=!~\[; ]", line, maxsplit=1)[0])
    return pkgs


def detect(tree: ast.Module, script: Path) -> tuple[list[Dependency], list[str], list[Finding]]:
    """Returns (dependencies, system_tools, findings)."""
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    local = _local_modules(script) if script.exists() else set()

    roots: dict[str, None] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                roots[a.name] = None
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            roots[node.module] = None

    deps: list[Dependency] = []
    seen = set()
    for full in roots:
        root = full.split(".")[0]
        # some mappings are keyed on a dotted name (google.generativeai)
        key = full if full in IMPORT_TO_PIP else root
        if key in seen:
            continue
        seen.add(key)
        if root in stdlib:
            deps.append(Dependency(root, None, "stdlib"))
        elif root in local:
            deps.append(Dependency(root, None, "local", "a file next to the script"))
        else:
            deps.append(Dependency(key, IMPORT_TO_PIP.get(key, key), "third-party"))

    # requirements.txt wins: it has the real pip names
    for pkg in _read_requirements(script):
        if not any(d.pip_name and d.pip_name.lower() == pkg.lower() for d in deps):
            deps.append(Dependency(pkg, pkg, "third-party", "from requirements.txt"))

    tools: list[str] = []
    for d in deps:
        if d.pip_name in PKG_NEEDS_TOOL:
            tools.append(PKG_NEEDS_TOOL[d.pip_name])

    # subprocess.run(["ffmpeg", ...]) / os.system("ffmpeg ...")
    aliases = build_import_map(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        fn = resolve(node.func, aliases) or ""
        if not (fn.startswith("subprocess.") or fn in ("os.system", "os.popen")):
            continue
        a0 = node.args[0]
        if isinstance(a0, (ast.List, ast.Tuple)) and a0.elts:
            cmd = literal(a0.elts[0])
        else:
            cmd = literal(a0)
        if isinstance(cmd, str) and cmd.split():
            prog = cmd.split()[0]
            if prog in KNOWN_TOOLS:
                tools.append(prog)

    tools = list(dict.fromkeys(tools))
    findings = typosquat_warnings([d.pip_name for d in deps if d.kind == "third-party" and d.pip_name])
    return deps, tools, findings
