"""Save a run's output in the file type the person picks (pure, no GUI)."""
from __future__ import annotations

import csv
import html as _html
import io
import json
import re
import time
from pathlib import Path
from typing import Optional

# key -> (label, extension)
FORMATS: dict[str, tuple[str, str]] = {
    "txt": ("Plain text", ".txt"),
    "md": ("Markdown", ".md"),
    "html": ("Web page", ".html"),
    "json": ("JSON", ".json"),
    "csv": ("Spreadsheet (CSV)", ".csv"),
}
DEFAULT_FORMAT = "txt"


def filters() -> str:
    """Qt file-dialog filter string, one entry per format."""
    return ";;".join(f"{label} (*{ext})" for label, ext in FORMATS.values())


def format_from_filter(selected: str, path: str = "") -> str:
    """Work out the format from the dialog's chosen filter, or the file's own extension."""
    ext = Path(path).suffix.lower()
    for key, (_, e) in FORMATS.items():
        if ext == e:
            return key
    for key, (label, _) in FORMATS.items():
        if selected.startswith(label):
            return key
    return DEFAULT_FORMAT


def with_extension(path: str, fmt: str) -> str:
    ext = FORMATS[fmt][1]
    return path if path.lower().endswith(ext) else path + ext


def default_name(tool: str, fmt: str = DEFAULT_FORMAT, now: Optional[float] = None) -> str:
    safe = re.sub(r"[^\w.-]+", "-", tool).strip("-") or "output"
    return f"{safe}-output-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}{FORMATS[fmt][1]}"


def _meta_lines(meta: dict) -> list[tuple[str, str]]:
    out = []
    for key, label in (("tool", "Tool"), ("when", "Run at"), ("seconds", "Took"),
                       ("exit_code", "Exit code"), ("command", "Command")):
        v = meta.get(key)
        if v not in (None, ""):
            out.append((label, f"{v:.1f}s" if key == "seconds" and isinstance(v, (int, float)) else str(v)))
    return out


def _rows(text: str) -> list[list[str]]:
    """Split output into table rows when it looks like a table, else one column per line."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []
    for sep in ("\t", ",", "|"):
        counts = [ln.count(sep) for ln in lines]
        if counts[0] > 0 and sum(c == counts[0] for c in counts) >= 0.8 * len(lines):
            return [[c.strip() for c in ln.strip("|").split(sep)] for ln in lines]
    split = [re.split(r"\s{2,}", ln.strip()) for ln in lines]
    if len(split[0]) > 1 and sum(len(r) == len(split[0]) for r in split) >= 0.8 * len(split):
        return split
    return [[ln] for ln in lines]


def render(text: str, fmt: str, meta: Optional[dict] = None) -> str:
    meta = meta or {}
    info = _meta_lines(meta)
    if fmt == "txt":
        return text if text.endswith("\n") or not text else text + "\n"
    if fmt == "md":
        head = "".join(f"- **{k}:** {v}\n" for k, v in info)
        title = f"# {meta.get('tool', 'Output')}\n\n" if info else ""
        return f"{title}{head}{chr(10) if head else ''}```text\n{text.rstrip()}\n```\n"
    if fmt == "html":
        rows = "".join(f"<tr><th>{_html.escape(k)}</th><td>{_html.escape(v)}</td></tr>" for k, v in info)
        return ("<!doctype html><meta charset='utf-8'>"
                f"<title>{_html.escape(str(meta.get('tool', 'Output')))}</title>"
                "<style>body{font-family:system-ui;margin:2em;max-width:60em}"
                "pre{background:#111;color:#ddd;padding:1em;overflow:auto;border-radius:6px}"
                "th{text-align:left;padding-right:1em;color:#666}</style>"
                f"<h1>{_html.escape(str(meta.get('tool', 'Output')))}</h1>"
                f"<table>{rows}</table><pre>{_html.escape(text)}</pre>\n")
    if fmt == "json":
        data = {k: v for k, v in meta.items() if v not in (None, "")}
        data["output"] = text
        data["lines"] = text.splitlines()
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        rows = _rows(text)
        if rows and all(len(r) == 1 for r in rows):
            w.writerow(["line", "text"])
            for i, r in enumerate(rows, 1):
                w.writerow([i, r[0]])
        else:
            w.writerows(rows)
        return buf.getvalue()
    raise ValueError(f"unknown format: {fmt}")


def save(path: str, text: str, fmt: str, meta: Optional[dict] = None) -> str:
    """Write the file (adds the right extension) and return its final path."""
    final = with_extension(path, fmt)
    Path(final).write_text(render(text, fmt, meta), encoding="utf-8")
    return final
