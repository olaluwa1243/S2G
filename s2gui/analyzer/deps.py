"""Figures out what needs installing: pip packages and system tools."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from .astutil import build_import_map, literal, parent, resolve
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
    "dns": "dnspython", "whois": "python-whois", "nmap": "python-nmap", "git": "GitPython",
    "Image": "Pillow", "html5lib": "html5lib",
}

# Python 2 standard library names. Dual-version scripts import them in a branch Python 3 skips;
# they are not pip packages (pip install urlparse fails or installs junk).
PY2_STDLIB = {"urlparse", "urllib2", "ConfigParser", "Queue", "StringIO", "cStringIO", "cPickle",
              "httplib", "HTMLParser", "cookielib", "Cookie", "Tkinter", "tkMessageBox", "tkFileDialog",
              "SocketServer", "__builtin__", "commands", "thread", "dummy_thread", "xmlrpclib",
              "SimpleHTTPServer", "BaseHTTPServer", "robotparser", "htmlentitydefs", "md5", "sha",
              "exceptions", "sets", "copy_reg", "anydbm", "dbhash", "whichdb", "repr", "UserDict"}

_OTHER_OS = re.compile(r"win|\bnt\b|windows|darwin|\bmac|cygwin|msys", re.I)


def _other_os_only(node: ast.AST) -> bool:
    """True if this import only runs on Windows/macOS: inside `if is_windows:` /
    `if sys.platform == "win32":` / `if os.name == "nt":` (the if-branch, not the else)."""
    child, p = node, parent(node)
    while p is not None and not isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
        if isinstance(p, ast.If) and child in p.body:
            try:
                test = ast.unparse(p.test)
            except Exception:
                test = ""
            if _OTHER_OS.search(test) and not re.search(r"\bnot\b|!=", test):
                return True
        child, p = p, parent(p)
    return False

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


ORIGIN_FILE = ".s2g-origin.json"  # written by s2gui.intake at the top of every download


def project_root(script: Path, max_up: int = 6) -> Path:
    """Top folder of a project S2G downloaded (marked with .s2g-origin.json).

    For your own local scripts this is just the script's folder: climbing up
    on its own would let an unrelated requirements.txt or pyproject higher up
    sneak packages into the env.
    """
    d = script.resolve().parent
    for _ in range(max_up + 1):
        if (d / ORIGIN_FILE).exists():
            return d
        if d.parent == d:
            break
        d = d.parent
    return script.resolve().parent


def _modules_in(folder: Path) -> set[str]:
    names = set()
    try:
        entries = list(folder.iterdir())
    except OSError:
        return names
    for p in entries:
        if p.suffix == ".py":
            names.add(p.stem)
        elif p.is_dir() and ((p / "__init__.py").exists() or any(p.glob("*.py"))):
            names.add(p.name)
    return names


def _local_modules(script: Path) -> set[str]:
    root = project_root(script)
    names = _modules_in(script.parent) | _modules_in(root)
    if (root / "src").is_dir():
        names |= _modules_in(root / "src")
    origin = root / ORIGIN_FILE
    if origin.is_file():  # parts of the repo S2G knows about but couldn't download
        try:
            import json
            names |= set(json.loads(origin.read_text()).get("local", []))
        except (OSError, ValueError):
            pass
    return names


def _marker_applies(marker: str) -> bool:
    """`winloop; platform_system == 'Windows'` -> False on Linux. Unknown markers count as true."""
    try:
        from packaging.markers import Marker
        return Marker(marker).evaluate()
    except Exception:
        m = marker.lower()
        if re.search(r"(platform_system|sys_platform|os_name)\s*==\s*['\"](windows|win32|nt|darwin|cygwin)", m):
            return False
        if re.search(r"python_version\s*<\s*['\"](2|3\.[0-7])['\"]", m):
            return False  # backports for Pythons S2G never runs
        return True


def _req_name(line: str) -> str | None:
    line = line.split(" #")[0].split("#")[0].strip() if not line.startswith("#") else ""
    if not line or line.startswith("-") or "://" in line or " @ " in line:
        return None
    if ";" in line and not _marker_applies(line.split(";", 1)[1].strip()):
        return None
    name = re.split(r"[<>=!~\[; ]", line, maxsplit=1)[0].strip()
    return name or None


def _read_requirements(script: Path) -> list[str]:
    """requirements.txt next to the script, else at the project root; plus pyproject deps."""
    root = project_root(script)
    pkgs: list[str] = []
    for folder in dict.fromkeys([script.parent, root]):
        req = folder / "requirements.txt"
        if req.is_file():
            for line in req.read_text(errors="ignore").splitlines():
                n = _req_name(line)
                if n:
                    pkgs.append(n)
            break
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        try:
            import tomllib
        except ImportError:  # Python 3.10
            tomllib = None
        if tomllib:
            try:
                data = tomllib.loads(pyproject.read_text(errors="ignore"))
                for dep in data.get("project", {}).get("dependencies", []) or []:
                    n = _req_name(str(dep))
                    if n:
                        pkgs.append(n)
                poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {}) or {}
                for name, spec in poetry.items():
                    if name.lower() == "python" or (isinstance(spec, dict) and spec.get("optional")):
                        continue
                    pkgs.append(name)
            except (tomllib.TOMLDecodeError, AttributeError):
                pass
    return list(dict.fromkeys(pkgs))


def _read_setup(root: Path) -> list[str]:
    """install_requires from setup.py (a plain list in the setup() call) or setup.cfg."""
    pkgs: list[str] = []
    sp = root / "setup.py"
    if sp.is_file():
        try:
            tree = ast.parse(sp.read_text(errors="ignore"))
        except (SyntaxError, ValueError):
            tree = None
        for node in ast.walk(tree) if tree else []:
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "setup":
                for kw in node.keywords:
                    if kw.arg == "install_requires" and isinstance(kw.value, (ast.List, ast.Tuple)):
                        for el in kw.value.elts:
                            if isinstance(el, ast.Constant) and isinstance(el.value, str):
                                n = _req_name(el.value)
                                if n:
                                    pkgs.append(n)
    cfg = root / "setup.cfg"
    if cfg.is_file():
        try:
            import configparser
            cp = configparser.ConfigParser()
            cp.read_string(cfg.read_text(errors="ignore"))
            for line in cp.get("options", "install_requires", fallback="").splitlines():
                n = _req_name(line)
                if n:
                    pkgs.append(n)
        except (configparser.Error, ValueError):
            pass
    return pkgs


def _local_file(dotted: str, bases: list[Path]) -> Path | None:
    parts = dotted.split(".")
    for b in bases:
        f = b.joinpath(*parts).with_suffix(".py")
        if f.is_file():
            return f
        i = b.joinpath(*parts, "__init__.py")
        if i.is_file():
            return i
    return None


def _is_dunder(name: str) -> bool:
    """__version__, __all__, __main__...: names Python defines, never pip packages."""
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


def _imports_of_local_files(tree: ast.Module, script: Path, local: set[str], limit: int = 40) -> dict[str, str]:
    """Third-party imports used by the project's own modules the script pulls in.

    A script that does `from pkg.helpers import x` needs whatever helpers.py imports too.
    Returns {import name: file it came from}."""
    root = project_root(script)
    bases = list(dict.fromkeys([script.resolve().parent, root, root / "src"]))
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    found: dict[str, str] = {}
    seen: set[Path] = {script.resolve()}
    queue: list[tuple[ast.Module, Path]] = [(tree, script.resolve())]
    while queue and len(seen) <= limit:
        t, here = queue.pop(0)
        wanted: list[str] = []
        sibling: list[Path] = []
        for node in ast.walk(t):
            if isinstance(node, (ast.Import, ast.ImportFrom)) and _other_os_only(node):
                continue
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                base = node.module
                if node.level:  # relative: next to this file
                    pkg = here.parent
                    for _ in range(node.level - 1):
                        pkg = pkg.parent
                    try:
                        base = ".".join(pkg.relative_to(root).parts + (node.module,)) if pkg != root else node.module
                    except ValueError:
                        base = node.module
                names = [base] + [f"{base}.{a.name}" for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level:
                # `from . import utils` / `from . import __version__`: a sibling module of this
                # file, or just a name defined in the package. Never a pip package.
                pkg = here.parent
                for _ in range(node.level - 1):
                    pkg = pkg.parent
                for a in node.names:
                    for cand in (pkg / f"{a.name}.py", pkg / a.name / "__init__.py"):
                        if cand.is_file():
                            sibling.append(cand.resolve())
                            break
                continue
            else:
                continue
            wanted.extend(names)
        for f in sibling:
            if f not in seen:
                seen.add(f)
                try:
                    queue.append((ast.parse(f.read_text(errors="ignore")), f))
                except (SyntaxError, ValueError, OSError):
                    continue
        for dotted in wanted:
            top = dotted.split(".")[0]
            if top in stdlib or top in PY2_STDLIB or _is_dunder(top):
                continue
            f = _local_file(dotted, bases) if top in local or any((b / top).exists() or (b / f"{top}.py").exists()
                                                                  for b in bases) else None
            if f is None:
                if top not in local and here != script.resolve():
                    found.setdefault(dotted, here.name)
                continue
            f = f.resolve()
            if f in seen:
                continue
            seen.add(f)
            try:
                queue.append((ast.parse(f.read_text(errors="ignore")), f))
            except (SyntaxError, ValueError, OSError):
                continue
    return found


def detect(tree: ast.Module, script: Path) -> tuple[list[Dependency], list[str], list[Finding]]:
    """Returns (dependencies, system_tools, findings)."""
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    local = _local_modules(script) if script.exists() else set()

    roots: dict[str, None] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)) and _other_os_only(node):
            continue  # only needed on Windows/macOS
        if isinstance(node, ast.Import):
            for a in node.names:
                if not _is_dunder(a.name.split(".")[0]) or a.name.split(".")[0] in stdlib:
                    roots[a.name] = None
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            if not _is_dunder(node.module.split(".")[0]) or node.module.split(".")[0] in stdlib:
                roots[node.module] = None

    direct = set(roots)
    via: dict[str, str] = {}
    if script.exists():
        try:
            via = _imports_of_local_files(tree, script, local)
        except Exception:  # noqa: BLE001  never let this extra look-up break the analysis
            via = {}
        for full in via:
            roots.setdefault(full, None)

    deps: list[Dependency] = []
    seen = set()
    for full in roots:
        root = full.split(".")[0]
        # some mappings are keyed on a dotted name (google.generativeai)
        key = full if full in IMPORT_TO_PIP else root
        if key in seen:
            continue
        seen.add(key)
        if root in stdlib or root in PY2_STDLIB:
            deps.append(Dependency(root, None, "stdlib"))
        elif root in local:
            deps.append(Dependency(root, None, "local", "part of the same project"))
        else:
            note = f"used by {via[full]}" if full in via and full not in direct else ""
            deps.append(Dependency(key, IMPORT_TO_PIP.get(key, key), "third-party", note))

    # requirements.txt wins: it has the real pip names
    def norm(n: str) -> str:
        return re.sub(r"[-_.]+", "-", n).lower()
    reqs = (_read_requirements(script) + _read_setup(project_root(script))) if script.exists() else []
    for pkg in dict.fromkeys(reqs):
        if pkg in stdlib or pkg.lower() in {"argparse", "typing", "enum34", "dataclasses",
                                            "futures", "pathlib", "asyncio", "uuid", "json"}:
            continue  # old backports of things Python 3 already has
        if not any((d.pip_name and norm(d.pip_name) == norm(pkg)) or norm(d.import_name) == norm(pkg)
                   for d in deps):
            deps.append(Dependency(pkg, pkg, "third-party", "from the project's requirements"))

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
