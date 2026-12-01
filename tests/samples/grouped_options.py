"""A scanner with grouped options, like sqlmap/dirsearch."""
import argparse
from argparse import SUPPRESS

parser = argparse.ArgumentParser()
parser.add_argument("-v", dest="verbose", type=int, default=1, help="Verbosity level")

target = parser.add_argument_group("Target", "Where to point it")
target.add_argument("-u", "--url", dest="url", help="Target URL")
target.add_argument("-l", "--list", dest="url_list", help="File with targets")

request = parser.add_argument_group("Request", "How to connect")
request.add_argument("--proxy", help="Use a proxy to connect")
request.add_argument("--proxy-cred", dest="proxy_cred", help="Proxy credentials")
request.add_argument("--timeout", type=int, default=30, help="Seconds before giving up")
request.add_argument("--user-agent", dest="agent", help="HTTP User-Agent")

output = parser.add_argument_group("Output")
output.add_argument("-o", "--output", help="Save report to this file")
output.add_argument("--format", choices=["text", "json"], default="text", help="Report format")

parser.add_argument("--dev-dump", dest="dev_dump", action="store_true", help=SUPPRESS)
parser.add_argument("--selftest", action="store_true", help=argparse.SUPPRESS)

args = parser.parse_args()
print(args)
