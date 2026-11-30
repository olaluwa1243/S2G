"""A network audit tool with lots of options (modeled on a real pentest script). Stdlib only."""
import argparse
import json

p = argparse.ArgumentParser(description="Audit the local network")
p.add_argument("target_ip", help="Host or CIDR range to audit")
p.add_argument("-o", "--output", help="Where to write the report")
p.add_argument("-a", "--active", action="store_true", help="Run active probes (needs an allowlist)")
p.add_argument("--allowlist", help="File of hosts you're allowed to probe")
p.add_argument("--mdns-timeout", type=float, default=3.0, help="Seconds to listen for mDNS")
p.add_argument("--ble-timeout", type=float, default=5.0, help="Seconds to scan BLE")
p.add_argument("--from-json", help="Load a previous scan instead of scanning")
p.add_argument("--format", choices=["text", "json", "csv"], default="text")
p.add_argument("--max-hosts", type=int, default=256)
p.add_argument("--no-oui", action="store_true", help="Skip MAC OUI vendor lookup")
p.add_argument("--verbose", action="store_true")
args = p.parse_args()

result = {"target": args.target_ip, "mode": "active" if args.active else "passive",
          "mdns_timeout": args.mdns_timeout, "format": args.format}
for i in range(3):
    print(f"scan {i + 1}/3\r", end="", flush=True)
print()
print(json.dumps(result) if args.format == "json" else f"Audited {args.target_ip} ({result['mode']})")
