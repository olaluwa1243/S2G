"""Describe what you want in plain English; AI drafts a chain from the apps you have pinned.

The AI only ever proposes. Its answer is parsed as data, checked against your real apps and
fields (the same checks a chain gets before it runs), given one chance to repair its own mistakes,
and then shown to you. Nothing is saved or run until you say so. What goes to the AI: your
apps' names and field names, never the values you saved in them.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import ai
from . import chains as ch
from . import convert

MAX_APPS = 40
MAX_FIELDS = 14

SYSTEM = (
    "You turn a person's goal into a chain of their saved command line tools. A chain runs the "
    "tools one after another. Reply with ONE JSON object and nothing else (no prose, no code "
    "fences).\n"
    "Shape: {\"name\": \"short name\", \"description\": \"one line\", \"params\": {\"target\": \"\"}, "
    "\"steps\": [{\"app\": \"EXACT app name\", \"set\": {\"field\": \"value\"}}]}\n"
    "Rules:\n"
    "- Use ONLY apps from the list, spelled exactly. Use ONLY the field names listed for that app.\n"
    "- \"params\" are things the person types each run (a domain, a target). Name them in lowercase "
    "letters, digits and _. Use \"\" as the value to make a parameter required, or a default.\n"
    "- Put a parameter into a field as {name}, for example \"domain\": \"{target}\".\n"
    "- {work} is this run's results folder. Any field that saves a file MUST be set to a path under "
    "{work}, for example \"{work}/subs.txt\".\n"
    "- {prev} is the newest file the previous step saved. Use it to hand one tool's file to the "
    "next tool's input field. Never use {prev} in step 1.\n"
    "- When the next tool needs a DIFFERENT kind of input than the previous tool saved (for example a "
    "list of hostnames out of a JSON file), put a converter step between them: "
    "{\"app\": \"convert:hosts\", \"set\": {\"from\": \"{prev}\", \"to\": \"{work}/hosts.txt\"}}. "
    "Converters (use exactly these): " + "; ".join(f"convert:{k} = {v[1]}" for k, v in convert.KINDS.items()) +
    ". json, csv and regex also need \"arg\". A converter writes one value per line, so the next "
    "tool should take it as a file of targets/hosts/urls/wordlist, using {prev}.\n"
    "- Fill every field marked required. Leave other fields out unless the goal needs them.\n"
    "- Keep it as short as the goal allows. Do not invent tools or fields.\n"
    "- If the goal can't be done with the listed apps, reply {\"error\": \"what is missing\"}."
)


@dataclass
class Draft:
    chain: Optional[dict] = None      # the proposed chain (None when the AI could not make one)
    problems: list[str] = field(default_factory=list)   # what is still wrong with it
    warnings: list[str] = field(default_factory=list)
    raw: str = ""                     # the AI's last answer, for the editable box
    error: str = ""                   # the AI said it can't be done, or nothing usable came back

    @property
    def ok(self) -> bool:
        return self.chain is not None and not self.problems and not self.error


def app_catalog(limit: int = MAX_APPS) -> list[dict]:
    """Names, fields and choices of your saved apps. Never the values saved in them."""
    from .analyzer import analyze
    from .analyzer.inputs import is_output
    from .gui import store
    out = []
    for a in store.apps()[:limit]:
        script = Path(a["script"])
        if not script.is_file():
            continue
        try:
            report = analyze(str(script))
        except Exception:
            continue
        if not report.can_run:
            continue
        fields = [f for f in report.inputs
                  if f.source not in ("input()", "constant") and f.widget != "password"]
        fields.sort(key=lambda f: (not f.required, f.widget not in ("file", "folder"), f.name))
        items = []
        for f in fields[:MAX_FIELDS]:
            d: dict = {"name": f.name, "type": f.widget}
            if f.required:
                d["required"] = True
            if f.choices:
                d["choices"] = [str(c) for c in f.choices][:12]
            if f.widget in ("file", "folder", "text") and not f.choices and is_output(f):
                d["saves_a_file"] = True
            if f.help:
                d["help"] = re.sub(r"\s+", " ", f.help)[:80]
            items.append(d)
        entry = {"app": a["name"], "fields": items}
        if len(fields) > MAX_FIELDS:
            entry["more_fields_not_shown"] = len(fields) - MAX_FIELDS
        out.append(entry)
    return out


def build_prompt(goal: str, catalog: list[dict], previous: str = "", problems: Optional[list[str]] = None) -> str:
    text = "My saved apps:\n" + json.dumps(catalog, indent=1, ensure_ascii=False) + f"\n\nMy goal: {goal.strip()}\n"
    if previous and problems:
        text += ("\nYour last answer was:\n" + previous.strip() + "\n\nIt has these problems:\n"
                 + "\n".join(f"- {p}" for p in problems) + "\nReply with the corrected JSON only.\n")
    return text


def extract_json(text: str) -> dict:
    """The AI's answer as data. Tolerates code fences and a little chatter around the object."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the answer")
    data = json.loads(t[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("the answer isn't an object")
    return data


def check(data: dict) -> tuple[list[str], list[str]]:
    """(problems, warnings) for a chain dict, using the same checks as a real run."""
    from . import chain_cli
    try:
        chain = ch.from_dict(data)
    except ch.ChainError as e:
        return [str(e)], []
    problems = list(ch.check_references(chain))
    if problems:
        return problems, []
    params = {k: (v or f"<{k}>") for k, v in chain.params.items()}
    found, prepared = chain_cli.preflight(chain, params, Path("/tmp/s2g-draft"), trust_all=True)
    return found, [w for p in prepared for w in p.warnings]


def draft(cfg, goal: str, *, ask: Optional[Callable] = None, catalog: Optional[list[dict]] = None,
          retries: int = 1) -> Draft:
    """Ask the AI for a chain, check it, and give it `retries` chances to fix what is wrong."""
    ask = ask or ai.ask
    goal = goal.strip()
    if not goal:
        return Draft(error="Say what you want to happen first.")
    cat = app_catalog() if catalog is None else catalog
    if not cat:
        return Draft(error="You have no saved apps to chain yet. Pin a couple of tools first "
                           "(open one and click Pin as app).")
    prompt = build_prompt(goal, cat)
    last = Draft()
    for attempt in range(retries + 1):
        try:
            raw = ask(cfg, prompt, system=SYSTEM, max_tokens=1200)
        except ai.AIError as e:
            return Draft(raw=last.raw, error=str(e))
        last = Draft(raw=raw)
        try:
            data = extract_json(raw)
        except (ValueError, json.JSONDecodeError) as e:
            last.problems = [f"The answer wasn't valid JSON ({e})."]
        else:
            if data.get("error"):
                return Draft(raw=raw, error=str(data["error"]))
            last.chain = data
            last.problems, last.warnings = check(data)
        if not last.problems:
            return last
        prompt = build_prompt(goal, cat, raw, last.problems)
    return last
