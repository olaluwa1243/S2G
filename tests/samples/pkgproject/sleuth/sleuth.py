"""Sherlock-style tool: only works when run as part of its package."""
import argparse
import os
import sys

try:
    from sleuth.__init__ import import_check  # noqa: F401
except ImportError:
    print("Did you run sleuth with `python sleuth/sleuth.py`? Run it as a package.")
    sys.exit(1)
from .sites import SITES

GREETING = "Looking up"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("username")
    p.add_argument("--site", choices=SITES)
    a = p.parse_args()
    print(GREETING, a.username, "on", a.site or ", ".join(SITES), "| cwd:", os.path.basename(os.getcwd()))


if __name__ == "__main__":
    main()
