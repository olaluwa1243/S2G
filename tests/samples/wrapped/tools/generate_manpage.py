"""Builds the man page from the parser. Usage: python tools/generate_manpage.py"""
import argparse
from wrapcli.cli import build_parser

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('-o', '--output', default='man/tool.1')
    a = ap.parse_args()
    print(build_parser().format_help()[:40])
