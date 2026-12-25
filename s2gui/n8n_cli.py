"""`s2g serve` (the local trigger) and `s2g n8n ...` (set up n8n for it)."""
from __future__ import annotations

import json
import sys

from . import n8n, trigger


def add_parsers(sub) -> None:
    sub.add_parser("serve", help="let n8n or scripts run your chains (this computer only, needs the token)")
    p = sub.add_parser("n8n", help="set up free self-hosted n8n next to S2G")
    p.add_argument("action", choices=["setup", "start", "stop", "status", "token", "template"])
    p.add_argument("chain", nargs="?", help="(template) the chain to make a workflow for")
    p.add_argument("--mode", choices=["docker", "node"], help="(setup) force how n8n is run")
    p.add_argument("--port", type=int, help="(template) the trigger's port (default: the saved one)")


def cmd_n8n(a) -> int:
    if a.cmd == "serve":
        return trigger.serve_forever()
    say = print
    if a.action == "setup":
        return 0 if n8n.install(say, a.mode) else 1
    if a.action == "start":
        return 0 if n8n.start(say) else 1
    if a.action == "stop":
        return 0 if n8n.stop(say) else 1
    if a.action == "token":
        print(trigger.token())
        return 0
    if a.action == "status":
        kind = n8n.installed()
        print(f"n8n: {'running' if n8n.is_up() else 'stopped'}"
              f" ({kind or 'not installed'})  {n8n.URL}")
        print(f"Trigger port: {trigger.port()}   Token: s2g n8n token")
        return 0
    if a.action == "template":
        from . import chain_cli
        if not a.chain:
            print("❌ Which chain? s2g n8n template NAME")
            return 1
        c = chain_cli.find_chain(a.chain)
        if c is None or isinstance(c, list):
            print("❌ Couldn't pick one chain from that name. See them: s2g chain list")
            return 1
        json.dump(n8n.workflow_template(c, a.port or trigger.port(), trigger.token()), sys.stdout,
                  indent=2, ensure_ascii=False)
        print()
        return 0
    return 1
