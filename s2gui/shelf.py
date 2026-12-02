"""The Tool shelf: a short, curated list of well-known open source tools S2G can fetch in one click."""
from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .envbuilder import data_dir

BUNDLED = Path(__file__).parent / "assets" / "shelf.json"
REMOTE_URL = "https://raw.githubusercontent.com/olaluwa1243/S2G/main/s2gui/assets/shelf.json"
_REPO = re.compile(r"^https://github\.com/[\w.-]+/[\w.-]+/?$")


@dataclass(frozen=True)
class ShelfTool:
    name: str
    category: str
    repo: str
    about: str
    note: str = ""


def cache_path() -> Path:
    return data_dir() / "shelf.json"


def parse(text: str) -> list[ShelfTool]:
    """Read a shelf file. Bad entries (no name, not a github.com repo link) are skipped, never trusted."""
    data = json.loads(text)
    out: list[ShelfTool] = []
    for t in data.get("tools", []):
        if not isinstance(t, dict):
            continue
        name, repo = str(t.get("name", "")).strip(), str(t.get("repo", "")).strip()
        if not name or not _REPO.match(repo):
            continue
        out.append(ShelfTool(name, str(t.get("category", "Other")).strip() or "Other", repo.rstrip("/"),
                             str(t.get("about", "")).strip(), str(t.get("note", "")).strip()))
    return out


def load() -> list[ShelfTool]:
    """The refreshed copy if there is a good one, otherwise the list that ships with the app."""
    for p in (cache_path(), BUNDLED):
        try:
            tools = parse(p.read_text(encoding="utf-8"))
        except (OSError, ValueError, AttributeError):
            continue
        if tools:
            return tools
    return []


def refresh(fetch: Optional[Callable[[str], str]] = None) -> int:
    """Download the newest list. Keeps the old one if anything looks wrong. Returns the number of tools."""
    def _get(url: str) -> str:
        with urllib.request.urlopen(url, timeout=10) as r:  # noqa: S310  fixed https URL
            return r.read(500_000).decode("utf-8")
    text = (fetch or _get)(REMOTE_URL)
    tools = parse(text)
    if not tools:
        raise ValueError("The shelf list was empty or unreadable.")
    cache_path().parent.mkdir(parents=True, exist_ok=True)
    cache_path().write_text(text, encoding="utf-8")
    return len(tools)


def categories(tools: list[ShelfTool]) -> list[str]:
    return sorted({t.category for t in tools})


def search(tools: list[ShelfTool], text: str = "", category: str = "") -> list[ShelfTool]:
    q = text.strip().lower()
    return [t for t in tools if (not category or t.category == category)
            and (not q or q in t.name.lower() or q in t.about.lower() or q in t.category.lower())]
