"""Every chain run keeps its own folder. This reads them back: a list of past runs, and what changed between two."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

RUN_FILE = "run.json"
STAMP = re.compile(r"\d{8}-\d{6}")
SKIP = {"chain.log", RUN_FILE, "report.md", "report.html"}
MAX_FILES = 200
MAX_ITEMS = 40          # per side, per file, when printed


@dataclass
class Run:
    path: Path
    name: str
    when: float
    status: str = "?"
    seconds: float = 0.0
    params: dict = field(default_factory=dict)
    steps: int = 0
    warns: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        t = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.when))
        flag = {"ok": "ok", "failed": "failed", "stopped": "stopped"}.get(self.status, self.status)
        if self.status == "ok" and self.warns:
            flag = "ok, looked empty"
        return f"{t}  {flag}"


def write_run(work: Path, chain_name: str, params: dict, result, warns: dict[int, str], when: Optional[float] = None) -> None:
    """Remember how this run went, next to its files."""
    data = {"chain": chain_name, "when": when or time.time(), "status": result.status,
            "seconds": round(result.seconds, 1), "params": dict(params),
            "steps": [{"i": s.index, "app": s.app, "status": s.status, "seconds": round(s.seconds or 0, 1),
                       "files": [Path(f).name for f in s.files], "warn": warns.get(s.index, "")} for s in result.steps]}
    (work / RUN_FILE).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def runs_dir(chain_name: str) -> Path:
    from .chain_cli import _slug
    from .envbuilder import data_dir
    return data_dir() / "chain-runs" / _slug(chain_name)


def _load(d: Path) -> Run:
    when = d.stat().st_mtime
    try:
        when = time.mktime(time.strptime(d.name, "%Y%m%d-%H%M%S"))
    except ValueError:
        pass
    run = Run(d, d.name, when)
    try:
        j = json.loads((d / RUN_FILE).read_text(encoding="utf-8"))
        run.when = float(j.get("when") or when)
        run.status = j.get("status", "?")
        run.seconds = float(j.get("seconds") or 0)
        run.params = j.get("params") or {}
        run.steps = len(j.get("steps") or [])
        run.warns = [s["warn"] for s in j.get("steps", []) if s.get("warn")]
    except (OSError, ValueError):
        if (d / "chain.log").is_file():
            run.status = "?"
    return run


def list_runs(chain_name: str) -> list[Run]:
    """Newest first."""
    base = runs_dir(chain_name)
    if not base.is_dir():
        return []
    runs = [_load(d) for d in base.iterdir() if d.is_dir() and STAMP.fullmatch(d.name)]
    return sorted(runs, key=lambda r: r.name, reverse=True)


def pick(runs: list[Run], key: str) -> Optional[Run]:
    """'last', 'prev', a folder name, or the start of one."""
    key = (key or "").strip().lower()
    if key in ("last", "latest", "new", ""):
        return runs[0] if runs else None
    if key in ("prev", "previous", "old"):
        return runs[1] if len(runs) > 1 else None
    hits = [r for r in runs if r.name.startswith(key)]
    return hits[0] if len(hits) == 1 else None


def _items(path: Path) -> Optional[set[str]]:
    """The set of values in a result file: one per line, or every text value in a JSON file."""
    try:
        if path.stat().st_size > 5_000_000:
            return None
        from . import convert
        text = convert.read_text(path)
    except Exception:
        return None
    if path.suffix.lower() == ".json":
        try:
            out: set[str] = set()

            def walk(x):
                if isinstance(x, dict):
                    for v in x.values():
                        walk(v)
                elif isinstance(x, list):
                    for v in x:
                        walk(v)
                elif x is not None:
                    out.add(str(x))
            walk(json.loads(text))
            return out
        except ValueError:
            pass
    return {ln.strip() for ln in text.splitlines() if ln.strip()}


def _files(d: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for p in sorted(d.rglob("*")):
        if len(out) >= MAX_FILES:
            break
        if p.is_file() and p.name not in SKIP and not p.name.startswith("."):
            out[str(p.relative_to(d))] = p
    return out


def diff(old: Path, new: Path) -> list[dict]:
    """One entry per result file: what is new, what is gone, how many stayed."""
    a, b = _files(old), _files(new)
    out = []
    for name in sorted(set(a) | set(b)):
        if name not in b:
            out.append({"file": name, "state": "gone", "added": [], "removed": [], "same": 0})
            continue
        if name not in a:
            items = _items(b[name]) or set()
            out.append({"file": name, "state": "new", "added": sorted(items), "removed": [], "same": 0})
            continue
        ia, ib = _items(a[name]), _items(b[name])
        if ia is None or ib is None:
            continue                      # binary or too big: skip quietly
        out.append({"file": name, "state": "changed" if ia != ib else "same",
                    "added": sorted(ib - ia), "removed": sorted(ia - ib), "same": len(ia & ib)})
    return out


def summary(d: list[dict]) -> tuple[int, int]:
    """(things added, things removed) across every file."""
    return sum(len(x["added"]) for x in d), sum(len(x["removed"]) for x in d)


def format_diff(d: list[dict], old_label: str = "before", new_label: str = "now") -> str:
    add, rem = summary(d)
    lines = [f"Comparing {old_label}  ->  {new_label}", ""]
    if not d:
        return "\n".join(lines + ["No result files to compare."])
    for x in d:
        if x["state"] == "same":
            lines.append(f"= {x['file']}: no change ({x['same']} item(s))")
            continue
        if x["state"] == "gone":
            lines.append(f"- {x['file']}: not produced this time")
            continue
        head = "+ new file" if x["state"] == "new" else f"~ {x['same']} unchanged"
        lines.append(f"{x['file']}: {head}, {len(x['added'])} new, {len(x['removed'])} gone")
        for sym, items in (("+", x["added"]), ("-", x["removed"])):
            for it in items[:MAX_ITEMS]:
                lines.append(f"    {sym} {it[:160]}")
            if len(items) > MAX_ITEMS:
                lines.append(f"    {sym} ... and {len(items) - MAX_ITEMS} more")
    lines += ["", f"Total: {add} new, {rem} gone."]
    return "\n".join(lines)
