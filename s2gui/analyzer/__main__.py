"""Dev tool: python -m s2gui.analyzer script.py [--json]"""
from __future__ import annotations

import json
import sys

from . import analyze

BADGE = {"low": "🟢 LOW", "medium": "🟡 MEDIUM", "high": "🔴 HIGH", "critical": "⛔ CRITICAL"}
BUG_ICON = {"error": "❌", "warning": "⚠️ ", "info": "ℹ️ "}


def show(path: str) -> None:
    r = analyze(path)
    print(f"\n━━━━ S2G Health Report: {r.script} ━━━━")
    print(f"Ready to run : {'YES' if r.can_run else 'NO, fix the errors below first'}")
    print(f"Risk level   : {BADGE[r.risk_level]}")
    print(f"Interface    : {r.interface}    Python ≥ {r.min_python}")

    print(f"\n📝 Form fields ({len(r.inputs)})")
    for f in r.inputs:
        extra = []
        if f.required:
            extra.append("required")
        if f.default not in (None, ""):
            extra.append(f"default={f.default!r}")
        if f.choices:
            extra.append(f"choices={f.choices}")
        if f.multiple:
            extra.append("repeats" if f.source == "input()" else "multiple")
        how = f.flag or (f"position {f.position}" if f.position is not None else "")
        print(f"   [{f.widget:<8}] {f.label:<28} ({f.source} {how}) {' '.join(extra)}")

    pkgs = r.pip_packages
    print(f"\n📦 Will install: {', '.join(pkgs) if pkgs else 'nothing, only built-in modules'}")
    if r.system_tools:
        print(f"🔧 Also needs (not installable by pip): {', '.join(r.system_tools)}")

    print(f"\n🐛 Bugs ({len(r.bugs)})")
    for b in r.bugs:
        loc = f"line {b.line}: " if b.line else ""
        print(f"   {BUG_ICON[b.severity]} {loc}{b.message}")
    print(f"\n🔐 Security ({len(r.security)})")
    for s in r.security:
        loc = f"line {s.line}: " if s.line else ""
        print(f"   {BADGE[s.severity]:<12} {loc}{s.message}")
        if s.code:
            print(f"                  › {s.code}")
    print()


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print("usage: python -m s2gui.analyzer script.py [--json]")
        sys.exit(1)
    for p in args:
        if "--json" in sys.argv:
            print(json.dumps(analyze(p).to_dict(), indent=2, default=str))
        else:
            show(p)


if __name__ == "__main__":
    main()
