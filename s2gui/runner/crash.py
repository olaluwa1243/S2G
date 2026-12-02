"""Turns Python tracebacks into plain English. s2gui.ai can go further with the AI you pick."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


@dataclass
class Crash:
    error_type: str
    detail: str
    line: Optional[int]
    file: Optional[str]
    explanation: str
    suggestion: str = ""


_TB_FILE = re.compile(r'File "([^"]+)", line (\d+)')
_LAST = re.compile(r"^(\w+(?:\.\w+)*(?:Error|Exception|Interrupt|Exit|Warning)?):?\s?(.*)$")


def parse_traceback(stderr: str, script_name: str = "") -> Optional[Crash]:
    if "Traceback (most recent call last)" not in stderr:
        return None
    tb = stderr[stderr.rfind("Traceback (most recent call last)"):]
    lines = [l for l in tb.strip().splitlines() if l.strip()]
    last = lines[-1].strip()
    m = _LAST.match(last)
    etype, detail = (m.group(1), m.group(2)) if m else ("Error", last)

    file = line = None
    # deepest frame that belongs to the user's script (not a library)
    for fm in _TB_FILE.finditer(tb):
        f, ln = fm.group(1), int(fm.group(2))
        if not script_name or f.endswith(script_name) or f.endswith(f".s2g_run_{script_name}"):
            file, line = f, ln
    explanation, suggestion = explain(etype.split(".")[-1], detail)
    return Crash(etype, detail, line, file, explanation, suggestion)


def explain(etype: str, detail: str) -> tuple[str, str]:
    d = detail
    if "NVML" in etype or "NVML" in d or "libnvidia" in d or "libcuda" in d:
        return ("The script wants an NVIDIA graphics card (GPU) and its driver, and this computer doesn't have one "
                "that's usable. The tool has no fallback for that, so it stopped.",
                "It will only work on a computer with an NVIDIA GPU and its driver installed. "
                "If you do have one, install the NVIDIA driver and try again.")
    m_lib = re.search(r"(lib[\w.+-]+\.so[\d.]*): cannot open shared object file", d)
    if m_lib:
        return (f'The script needs a system library, "{m_lib.group(1)}", that this computer doesn\'t have.',
                "Install the program or driver that provides it (search for the file name), then run it again.")
    if etype in ("ModuleNotFoundError", "ImportError"):
        mod = re.search(r"'([^']+)'", d)
        name = mod.group(1) if mod else "a module"
        return (f'The script needs "{name}", which isn\'t installed.',
                f'Add "{name}" as an extra package and rebuild the environment.')
    if etype == "FileNotFoundError":
        f = re.search(r"'([^']+)'", d)
        name = f.group(1) if f else "a file"
        return (f'The script couldn\'t find "{name}".',
                "Check the file/folder you picked, or that the file is in the same folder as the script.")
    if etype == "PermissionError":
        return ("The script isn't allowed to open or change a file.",
                "Pick a location you own (like your home folder) instead of a system folder.")
    if etype == "IsADirectoryError":
        return ("The script expected a file but got a folder.", "Pick a single file instead.")
    if etype == "NotADirectoryError":
        return ("The script expected a folder but got a file.", "Pick a folder instead.")
    if etype == "ValueError" and "invalid literal for int" in d:
        return ("The script expected a whole number but got text.", "Type a number like 5, not words.")
    if etype == "ValueError" and "could not convert string to float" in d:
        return ("The script expected a number but got text.", "Type a number like 2.5.")
    if etype == "KeyboardInterrupt":
        return ("The script was stopped.", "")
    if etype in ("ConnectionError", "ConnectionRefusedError", "ConnectTimeout", "ReadTimeout",
                 "MaxRetryError", "NewConnectionError", "gaierror", "TimeoutError"):
        return ("The script couldn't connect to the internet or a server.",
                "Check your connection. The website it talks to might also be down.")
    if etype == "NameError":
        n = re.search(r"'([^']+)'", d)
        return (f'The script uses "{n.group(1) if n else "something"}" but never defined it. That\'s a bug in the script.',
                "This needs a code fix. The health report usually spots these ahead of time.")
    if etype == "KeyError":
        return (f"The script looked for {d or 'a key'} in some data and it wasn't there.",
                "The input data might be in a different format than the script expects.")
    if etype == "IndexError":
        return ("The script tried to read an item that doesn't exist (a list was shorter than expected).",
                "Often means a required input was left empty or a file had fewer rows than expected.")
    if etype == "MemoryError":
        return ("Your computer ran out of memory.", "Try a smaller file, or close other apps.")
    if etype == "UnicodeDecodeError":
        return ("The script couldn't read a file's text (wrong encoding, or it's not a text file).",
                "Make sure you picked the right kind of file.")
    if etype in ("JSONDecodeError",):
        return ("The script expected JSON data but got something else.", "Check the input file or the website response.")
    if etype == "SystemExit":
        return ("The script stopped itself.", "")
    return (f"The script crashed with {etype}: {d}", "")


def is_local_module(crash, local_names) -> bool:
    """A 'missing module' that's actually part of the project itself (never pip-install those)."""
    if not crash or not crash.error_type.endswith(("ModuleNotFoundError", "ImportError")):
        return False
    m = re.search(r"'([^']+)'", crash.detail)
    return bool(m and m.group(1).split(".")[0] in local_names)


def localize(crash, local_names) -> None:
    if is_local_module(crash, local_names):
        name = re.search(r"'([^']+)'", crash.detail).group(1)
        crash.explanation = (f'"{name}" is part of this project\'s own code, but Python couldn\'t '
                             f'find it from where this script runs.')
        crash.suggestion = ("This file probably isn't the tool's real starting point. Go back and pick "
                            "another script from this project (S2G's picker lists them best first).")
