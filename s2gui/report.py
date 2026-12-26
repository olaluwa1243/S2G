"""A readable report for every chain run: what ran, how it went, and what each step found."""
from __future__ import annotations

import html
import time
from pathlib import Path
from typing import Optional

PREVIEW_LINES = 12
PREVIEW_BYTES = 3000
TEXT_EXT = {".txt", ".json", ".xml", ".csv", ".log", ".md", ".html", ".yml", ".yaml", ".lst", ""}
ICON = {"ok": "✅", "failed": "💥", "skipped": "⏭️", "stopped": "⏹️"}


def _peek(path: Path) -> tuple[Optional[int], list[str]]:
    """(line count, first lines) for a small text file; (None, []) for anything else."""
    if path.suffix.lower() not in TEXT_EXT or not path.is_file():
        return None, []
    try:
        with open(path, "rb") as f:
            head = f.read(PREVIEW_BYTES * 4)
            if b"\x00" in head:
                return None, []
            total = head.count(b"\n") + (0 if head.endswith(b"\n") or not head else 1)
            rest = f.read()
            total += rest.count(b"\n")
    except OSError:
        return None, []
    lines = head.decode("utf-8", "replace").splitlines()[:PREVIEW_LINES]
    return total, [ln[:200] for ln in lines]


def build(chain_name: str, params: dict, result, work: Path, when: Optional[float] = None) -> dict:
    """Plain data first, so Markdown and HTML say the same thing."""
    when = when or time.time()
    steps = []
    for s in result.steps:
        files = []
        for f in s.files:
            p = Path(f)
            n, first = _peek(p)
            files.append({"name": p.name, "lines": n, "preview": first})
        steps.append({"index": s.index, "app": s.app, "status": s.status, "seconds": round(s.seconds, 1),
                      "note": s.note, "warn": getattr(s, "warn", ""), "files": files})
    return {"chain": chain_name, "status": result.status, "seconds": round(result.seconds, 1),
            "when": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(when)),
            "params": dict(params), "work": str(work), "steps": steps}


def markdown(d: dict) -> str:
    out = [f"# {d['chain']}", "",
           f"- **Result:** {ICON.get(d['status'], '')} {d['status']} in {d['seconds']}s",
           f"- **Run:** {d['when']}"]
    if d["params"]:
        out.append("- **Parameters:** " + ", ".join(f"`{k}` = `{v}`" for k, v in d["params"].items()))
    out += [f"- **Results folder:** `{d['work']}`", "", "## Steps", ""]
    for s in d["steps"]:
        out.append(f"### {s['index']}. {s['app']}  {ICON.get(s['status'], '')} {s['status']}"
                   + (f" ({s['seconds']}s)" if s["status"] != "skipped" else ""))
        if s["note"] and s["status"] != "ok":
            out.append(f"_{s['note']}_")
        if s.get("warn"):
            out.append(f"**Looked empty:** {s['warn']}.")
        for f in s["files"]:
            n = f" ({f['lines']} lines)" if f["lines"] is not None else ""
            out.append(f"- `{f['name']}`{n}")
            if f["preview"]:
                out += ["", "```"] + f["preview"] + (["…"] if (f["lines"] or 0) > len(f["preview"]) else []) + ["```"]
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def page(d: dict) -> str:
    e = html.escape
    rows = []
    for s in d["steps"]:
        files = ""
        for f in s["files"]:
            n = f" <span class=m>({f['lines']} lines)</span>" if f["lines"] is not None else ""
            files += f"<div class=f><code>{e(f['name'])}</code>{n}"
            if f["preview"]:
                more = "\n…" if (f["lines"] or 0) > len(f["preview"]) else ""
                files += f"<pre>{e(chr(10).join(f['preview']) + more)}</pre>"
            files += "</div>"
        note = f"<div class=m>{e(s['note'])}</div>" if s["note"] and s["status"] != "ok" else ""
        if s.get("warn"):
            note += f"<div class=w>&#9888; Looked empty: {e(s['warn'])}</div>"
        took = f" <span class=m>{s['seconds']}s</span>" if s["status"] != "skipped" else ""
        rows.append(f"<section class='step {e(s['status'])}'><h3>{s['index']}. {e(s['app'])} "
                    f"<span class=chip>{ICON.get(s['status'], '')} {e(s['status'])}</span>{took}</h3>{note}{files}</section>")
    params = "".join(f"<code>{e(k)}={e(str(v))}</code> " for k, v in d["params"].items()) or "none"
    return f"""<!doctype html><html lang=en><meta charset=utf-8><title>{e(d['chain'])} report</title>
<style>
body{{font:15px/1.5 system-ui,sans-serif;background:#0d1117;color:#e6edf3;max-width:900px;margin:32px auto;padding:0 16px}}
h1{{margin:0 0 4px}} .m{{color:#8b949e;font-size:13px}} code,pre{{font-family:ui-monospace,Menlo,monospace}}
code{{background:#161b22;padding:1px 6px;border-radius:5px}} pre{{background:#010409;border:1px solid #30363d;
border-radius:8px;padding:10px;overflow:auto;font-size:13px}}
.step{{border:1px solid #30363d;border-radius:10px;padding:10px 16px;margin:12px 0;background:#161b22}}
.w{{color:#d29922;margin:4px 0}} .step.failed{{border-color:#f85149}} .step.ok{{border-color:#238636}} h3{{margin:6px 0}}
.chip{{font-size:12px;border:1px solid #30363d;border-radius:99px;padding:1px 8px;margin-left:6px}}
</style><h1>{e(d['chain'])}</h1>
<div class=m>{ICON.get(d['status'], '')} {e(d['status'])} in {d['seconds']}s &middot; {e(d['when'])}</div>
<p>Parameters: {params}<br><span class=m>Folder: {e(d['work'])}</span></p>{''.join(rows)}
<p class=m>Made by S2G</p></html>"""


def write(chain_name: str, params: dict, result, work: Path) -> tuple[Path, Path]:
    d = build(chain_name, params, result, work)
    md, ht = work / "report.md", work / "report.html"
    md.write_text(markdown(d), encoding="utf-8")
    ht.write_text(page(d), encoding="utf-8")
    return md, ht
