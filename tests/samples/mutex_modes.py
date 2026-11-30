"""Audit tool with exclusive modes."""
import argparse

p = argparse.ArgumentParser()
p.add_argument("target")
mode = p.add_mutually_exclusive_group()
mode.add_argument("-p", "--passive", action="store_true", help="Only listen (default)")
mode.add_argument("-a", "--active", action="store_true", help="Send probes")
src = p.add_mutually_exclusive_group()
src.add_argument("--from-json", help="Load a saved scan")
src.add_argument("--live", action="store_true", help="Scan now")
args = p.parse_args()
print("mode:", "active" if args.active else "passive", "| target:", args.target,
      "| json:", args.from_json, "| live:", args.live)
