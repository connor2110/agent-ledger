#!/usr/bin/env python3
"""Fail if a file that git would publish contains something private.

Checks every tracked file, plus untracked files that are not gitignored (so a
new file is caught before its first commit), for:

* an email address,
* a private or carrier-grade-NAT IPv4 address (10/8, 172.16/12, 192.168/16,
  100.64/10, 169.254/16),
* any word listed in ``.private-words`` (one per line, ``#`` comments allowed,
  matched case-sensitively as a substring). That file is gitignored and stays
  local: it is the list of things that must never appear in this repo.

Usage: python scripts/check_public.py [--root DIR] [--words FILE]
Exit code 0 when clean, 1 when something was found.
"""

from __future__ import annotations

import argparse
import ipaddress
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
IPV4 = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\d.])")
# (first octet, second octet, prefix length). Written as numbers so this file
# does not trip its own address check.
PRIVATE_NETS = [
    ipaddress.IPv4Network(((a << 24) | (b << 16), prefix))
    for a, b, prefix in ((10, 0, 8), (172, 16, 12), (192, 168, 16), (100, 64, 10), (169, 254, 16))
]
WORDS_FILE = ".private-words"


def load_words(path: Path) -> list[str]:
    if not path.exists():
        return []
    words = []
    for line in path.read_text(encoding="utf-8").splitlines():
        w = line.strip()
        if w and not w.startswith("#"):
            words.append(w)
    return words


def git_files(root: Path) -> list[str]:
    def run(*args: str) -> list[str]:
        out = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
        ).stdout
        return [line for line in out.split("\0") if line]

    tracked = run("ls-files", "-z", "--cached")
    untracked = run("ls-files", "-z", "--others", "--exclude-standard")
    return sorted(set(tracked) | set(untracked))


def is_private_ip(groups: tuple[str, ...]) -> bool:
    if any(int(g) > 255 for g in groups):
        return False
    ip = ipaddress.ip_address(".".join(groups))
    return any(ip in net for net in PRIVATE_NETS)


def scan_text(text: str, words: Iterable[str]) -> list[tuple[int, str]]:
    """Return ``(line_number, finding)`` pairs for one file's text."""
    words = list(words)
    found: list[tuple[int, str]] = []
    for n, line in enumerate(text.splitlines(), 1):
        for m in EMAIL.finditer(line):
            found.append((n, f"email address {m.group(0)!r}"))
        for m in IPV4.finditer(line):
            if is_private_ip(m.groups()):
                found.append((n, f"private IPv4 {m.group(0)!r}"))
        for w in words:
            if w in line:
                found.append((n, f"private word {w!r}"))
    return found


def scan(root: Path, words: list[str], files: Iterable[str] | None = None) -> list[str]:
    problems: list[str] = []
    for rel in files if files is not None else git_files(root):
        if rel == WORDS_FILE:
            continue
        path = root / rel
        if not path.is_file():
            continue
        # The path itself is published too.
        for _, finding in scan_text(rel, words):
            problems.append(f"{rel}: in file name: {finding}")
        data = path.read_bytes()
        if b"\0" in data[:8192]:
            continue  # binary
        for n, finding in scan_text(data.decode("utf-8", errors="replace"), words):
            problems.append(f"{rel}:{n}: {finding}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    ap.add_argument("--words", type=Path, help=f"word list (default ROOT/{WORDS_FILE})")
    args = ap.parse_args(argv)
    root = args.root.resolve()
    words_path = args.words or root / WORDS_FILE
    words = load_words(words_path)
    problems = scan(root, words)
    note = f"{len(words)} private words" if words else f"no {WORDS_FILE}: words not checked"
    if problems:
        for p in problems:
            print(p)
        print(f"check_public: {len(problems)} problem(s) ({note})", file=sys.stderr)
        return 1
    print(f"check_public: clean ({note})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
