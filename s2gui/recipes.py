"""Recipes: ready-made chains that fit onto whichever tools you have pinned.

A recipe says what each step is for ("find subdomains") and how to hand data along, but not which
tool does it. You pick one of your saved apps per step, S2G finds the right input and output
field on it, and the result is an ordinary saved chain. Nothing runs when you add a recipe.

Your own recipes: drop a .json file shaped like assets/recipes.json into S2G's data folder under
`recipes/`. Bad entries are skipped, never trusted.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import chains as ch
from . import convert

BUNDLED = Path(__file__).parent / "assets" / "recipes.json"
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")


_DB_LIKE = re.compile(r"db|sql|database", re.I)


def pick_out_field(slot: "Slot", names: list[str], outs: list[str], inf: str) -> str:
    """The output field to use: one the recipe prefers by name, else the first that isn't a database."""
    cands = [o for o in outs if o != inf]
    for want in slot.out_prefer:
        for o in cands:
            if _norm(o) == _norm(want):
                return o
    for o in cands:
        if not _DB_LIKE.search(o):
            return o
    return ""


@dataclass
class Slot:
    """One step that needs a tool of yours."""
    role: str
    label: str
    keywords: list[str]
    in_aliases: list[str]
    in_value: str
    out_value: str = ""
    out_prefer: list[str] = field(default_factory=list)


@dataclass
class Recipe:
    id: str
    name: str
    icon: str
    about: str
    params: dict[str, str]
    steps: list[dict]                     # raw, in order: tool steps and convert steps
    source: str = "built-in"

    @property
    def slots(self) -> list[Slot]:
        out = []
        for s in self.steps:
            if "role" in s:
                out.append(Slot(s["role"], s.get("label") or s["role"], [k.lower() for k in s.get("keywords", [])],
                                [a.lower() for a in (s.get("in") or {}).get("aliases", [])],
                                (s.get("in") or {}).get("value", ""), (s.get("out") or {}).get("value", ""),
                                [x.lower() for x in (s.get("out") or {}).get("prefer", [])]))
        return out


# ── loading ───────────────────────────────────────────────────────────────────────────

def _valid_step(s) -> bool:
    if not isinstance(s, dict):
        return False
    if "convert" in s:
        return s["convert"] in convert.KINDS and isinstance(s.get("from"), str)
    return bool(re.fullmatch(r"[a-z][a-z0-9_]*", str(s.get("role", "")))) and \
        isinstance((s.get("in") or {}).get("aliases"), list) and isinstance((s.get("in") or {}).get("value"), str)


def parse(text: str, source: str = "built-in") -> list[Recipe]:
    out: list[Recipe] = []
    for r in json.loads(text).get("recipes", []):
        if not isinstance(r, dict) or not _ID.match(str(r.get("id", ""))) or not str(r.get("name", "")).strip():
            continue
        steps = r.get("steps")
        if not isinstance(steps, list) or not steps or not all(_valid_step(s) for s in steps):
            continue
        roles = [s["role"] for s in steps if "role" in s]
        if not roles or len(roles) != len(set(roles)):
            continue
        params = {str(k): str(v) for k, v in (r.get("params") or {}).items()} if isinstance(r.get("params"), dict) else {}
        out.append(Recipe(r["id"], str(r["name"]).strip(), str(r.get("icon") or "🔗"), str(r.get("about") or "").strip(),
                          params, steps, source))
    return out


def user_dir() -> Path:
    from .envbuilder import data_dir
    return data_dir() / "recipes"


def load() -> list[Recipe]:
    found: list[Recipe] = []
    try:
        found += parse(BUNDLED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    d = user_dir()
    if d.is_dir():
        for p in sorted(d.glob("*.json")):
            try:
                found += parse(p.read_text(encoding="utf-8"), source=p.name)
            except (OSError, ValueError):
                continue
    seen: dict[str, Recipe] = {}
    for r in found:
        seen[r.id] = r        # a user recipe with the same id replaces the built-in one
    return list(seen.values())


def get(recipe_id: str) -> Optional[Recipe]:
    key = recipe_id.strip().lower()
    return next((r for r in load() if r.id == key or r.name.lower() == key), None)


# ── fitting a recipe onto saved apps ──────────────────────────────────────────────────

def _norm(s: str) -> str:
    return s.lower().replace("-", "_")


def guess_app(slot: Slot, apps: list[dict]) -> Optional[dict]:
    """The saved app whose name or script file looks most like what the step needs."""
    best, best_score = None, 0
    for a in apps:
        hay = f"{a.get('name', '')} {Path(a.get('script', '')).name}".lower()
        score = sum(1 for k in slot.keywords if k in hay)
        if score > best_score:
            best, best_score = a, score
    return best


def fields_of(app: dict) -> tuple[list[str], list[str]]:
    """(every field name, the ones that look like outputs) for a saved app's script."""
    from .analyzer import analyze
    from .analyzer.inputs import is_output
    rep = analyze(app["script"])
    names = [f.name for f in rep.inputs]
    outs = [f.name for f in rep.inputs
            if f.widget in ("file", "folder", "text") and not f.choices and is_output(f)]
    return names, outs


# Words in a field's name that say it is a different setting, not a list of targets or a results file.
NOT_A_TARGET_LIST = {"port", "ports", "exclude", "script", "scripts", "extra", "profile", "speed", "timing", "intensity",
                     "version", "proxy", "user", "username", "password", "pass", "token", "key", "wordlist", "cookie",
                     "header", "headers", "agent", "ssl", "interface", "delay", "retries", "threads", "timeout"}


def wrong_kind_of_field(field: str, value: str) -> str:
    """Why a field can't be the place for a result file/list from an earlier step, or '' if it can.
    Guards against `--ports hosts.txt` style mistakes: the value is a path from the chain, the field is a setting."""
    if not any(m in value for m in ("{prev}", "{step", "{work}")):
        return ""
    words = set(re.split(r"[_\-\s]+", field.lower()))
    hit = sorted(words & NOT_A_TARGET_LIST)
    if hit:
        return (f"{field!r} looks like a {hit[0]} setting, not a place for a file of results ({value}). "
                f"Use the field that takes a list of targets (often target_file or hosts_file).")
    return ""


TEXT_WIDGETS = ("text", "file", "folder", "textarea", "password")


def value_fields(app: dict) -> list[str]:
    """Fields that can receive a value like a domain or a file path. Tick boxes, dropdowns and numbers can't,
    so they are never offered as a step's input."""
    from .analyzer import analyze
    rep = analyze(app["script"])
    return [f.name for f in rep.inputs if f.widget in TEXT_WIDGETS]


def input_fields(app: dict, value: str = "{prev}") -> list[str]:
    """value_fields minus the ones that are clearly some other setting for a value like `value`."""
    return [n for n in value_fields(app) if not wrong_kind_of_field(n, value)]


def guess_in_field(slot: Slot, names: list[str], outs: list[str]) -> Optional[str]:
    have = {_norm(n): n for n in names if n not in outs}
    for alias in slot.in_aliases:
        if _norm(alias) in have:
            return have[_norm(alias)]
    return None


@dataclass
class Fit:
    chain: dict = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def fit(recipe: Recipe, choice: dict[str, dict], name: str = "") -> Fit:
    """`choice` maps each role to {"app": saved app name, "in": field name (optional), "out": field name (optional)}.
    Missing fields are guessed. Anything that can't be placed is a problem, never a silent guess."""
    from .__main__ import find_app
    problems: list[str] = []
    steps: list[dict] = []
    for s in recipe.steps:
        if "convert" in s:
            st = {"app": f"convert:{s['convert']}", "set": {"from": s["from"]}}
            if s.get("to"):
                st["set"]["to"] = s["to"]
            if s.get("arg"):
                st["set"]["arg"] = s["arg"]
            steps.append(st)
            continue
        role = s["role"]
        pick = choice.get(role) or {}
        if not pick.get("app"):
            problems.append(f"{s.get('label') or role}: pick one of your saved apps for this step.")
            continue
        app = find_app(pick["app"])
        if not app or isinstance(app, list):
            problems.append(f"{s.get('label') or role}: no single saved app called {pick['app']!r}.")
            continue
        try:
            names, outs = fields_of(app)
        except Exception as e:
            problems.append(f"{s.get('label') or role}: couldn't read {app['name']} ({e}).")
            continue
        slot = next(x for x in recipe.slots if x.role == role)
        inf = pick.get("in") or guess_in_field(slot, names, outs)
        if inf and inf in names and inf not in value_fields(app):
            problems.append(f"{s.get('label') or role}: {inf!r} on {app['name']} is a tick box or a choice, so it "
                            f"can't take a value like {slot.in_value}. Pick a text or file field instead.")
            continue
        if inf and (why := wrong_kind_of_field(inf, slot.in_value)):
            problems.append(f"{s.get('label') or role}: {why}")
            continue
        if not inf or inf not in names:
            problems.append(f"{s.get('label') or role}: which field of {app['name']} takes the input? "
                            f"Its fields: {', '.join(names) or 'none'}.")
            continue
        values = {inf: slot.in_value}
        outf = pick.get("out") or pick_out_field(slot, names, outs, inf)
        if slot.out_value and outf and outf in names and outf != inf:
            values[outf] = slot.out_value
        steps.append({"app": app["name"], "set": values})
    data = {"name": name or recipe.name, "description": recipe.about, "params": dict(recipe.params), "steps": steps}
    if not problems:
        try:
            c = ch.from_dict(data)
            problems += ch.check_references(c)
            data = c.to_dict()
        except ch.ChainError as e:
            problems.append(str(e))
    return Fit(data, problems)
