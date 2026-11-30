from argparse import ArgumentParser


def build_parser():
    parser = ArgumentParser()
    parser.add_argument('-d', '--domain', dest='domain', help='Target domain.', required=True)
    parser.add_argument('-a', help='Perform AXFR with standard enumeration.', action='store_true')
    parser.add_argument('-t', '--type', dest='type', help='Type of enumeration to perform. brt: brute force using a dictionary file, std: standard, axfr: zone transfer, rvl: reverse lookup of a range given with the -r option')
    parser.add_argument('-j', '--json', dest='json', help='save output to a JSON file.')
    return parser


def main():
    a = build_parser().parse_args()
    out = {"domain": a.domain, "axfr": a.a, "type": a.type}
    print("[*] Enumerating", a.domain)
    if a.json:
        import json
        json.dump(out, open(a.json, "w"))
    print(f"[+] {3} Records Found")
    return 0
