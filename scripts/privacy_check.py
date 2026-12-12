#!/usr/bin/env python3
"""Block personal data from entering the repository.

Complements a secrets scanner (Betterleaks/Gitleaks) with checks those tools do not do:

- Swedish personal identity numbers (personnummer / samordningsnummer), Luhn-validated
  so dates and ids do not trigger it.
- Real-looking email addresses (example/test domains and known no-reply addresses are allowed).
- A private denylist of exact strings that must never be committed: children's names,
  real ids, school names, client ids. The list lives OUTSIDE the repo, by default
  ``~/.config/vklass-mcp/private-strings.txt`` (one string per line, ``#`` comments), or the
  path in ``$VKLASS_PRIVATE_STRINGS``. Matches are reported by entry number, never echoed.

Usage:
  privacy_check.py --staged            # pre-commit: added lines in the staged diff
  privacy_check.py --history main..HEAD  # added lines in every commit of a range
  privacy_check.py --all               # every tracked file as it is now

A line containing ``privacy-check: allow`` is skipped. Exit code 1 means findings.
Standard library only.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

ALLOW_MARKER = "privacy-check: allow"
SKIP_FILES = re.compile(r"(^|/)(uv\.lock|.*\.(png|jpg|jpeg|gif|ico|pdf|lock))$")
DEFAULT_DENYLIST = Path.home() / ".config" / "vklass-mcp" / "private-strings.txt"

_PNR = re.compile(r"(?<![\w-])(?:(?:19|20)(\d{2})|(\d{2}))(\d{2})(\d{2})([-+]?)(\d{4})(?![\w-])")
_EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
_ALLOWED_EMAIL_DOMAINS = re.compile(
    r"(^|\.)(example\.(com|org|net|se)|[a-z0-9-]+\.(test|invalid|example|localhost)|"
    r"users\.noreply\.github\.com)$",
    re.IGNORECASE,
)
_ALLOWED_EMAILS = {"noreply@anthropic.com"}
_IPV4 = re.compile(r"\d{1,3}(\.\d{1,3}){3}")

Line = tuple[str, str, int, str]  # (where, path, line number, text)


def luhn_ok(digits: str) -> bool:
    total = 0
    for index, char in enumerate(digits):
        value = int(char) * (2 if index % 2 == 0 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def looks_like_personnummer(match: re.Match[str]) -> bool:
    year2 = match.group(1) or match.group(2)
    month, day, last4 = int(match.group(3)), int(match.group(4)), match.group(6)
    if not 1 <= month <= 12:
        return False
    if not (1 <= day <= 31 or 61 <= day <= 91):  # 61-91: samordningsnummer
        return False
    return luhn_ok(f"{year2}{match.group(3)}{match.group(4)}{last4}")


def load_denylist() -> list[str]:
    path = Path(os.environ.get("VKLASS_PRIVATE_STRINGS") or DEFAULT_DENYLIST)
    if not path.is_file():
        return []
    entries = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        entry = raw.strip()
        if entry and not entry.startswith("#") and len(entry) >= 3:
            entries.append(entry.casefold())
    return entries


def scan(lines: Iterable[Line], denylist: list[str]) -> list[str]:
    findings = []
    for where, path, number, text in lines:
        if ALLOW_MARKER in text or SKIP_FILES.search(path):
            continue
        location = f"{where}{path}:{number}"
        for match in _PNR.finditer(text):
            if looks_like_personnummer(match):
                findings.append(f"{location}: possible personal identity number")
        for match in _EMAIL.finditer(text):
            address = match.group(0)
            if address.lower() in _ALLOWED_EMAILS or _IPV4.fullmatch(match.group(1)):
                continue  # user@<ip> is an SSH target, not an email
            if not _ALLOWED_EMAIL_DOMAINS.search(match.group(1)):
                findings.append(f"{location}: email address on domain {match.group(1)}")
        folded = text.casefold()
        for index, entry in enumerate(denylist, 1):
            if entry in folded:
                findings.append(f"{location}: private denylist entry #{index}")
    return findings


def _git(*args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed git subcommands, no shell
        ["git", *args],  # noqa: S607 - git from PATH, like the hook itself
        check=True,
        capture_output=True,
        text=True,
        errors="replace",
    ).stdout


def added_lines_from_patch(patch: str, where: str = "") -> Iterator[Line]:
    """Yield added lines of a unified diff with their new-file line numbers."""

    path, number, label = "", 0, where
    for line in patch.splitlines():
        if line.startswith("commit "):
            label = f"{line.split()[1][:8]}:"
        elif line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("@@"):
            hunk = re.search(r"\+(\d+)", line)
            number = int(hunk.group(1)) if hunk else 0
        elif line.startswith("+") and path:
            yield (label, path, number, line[1:])
            number += 1
        elif not line.startswith("-"):
            number += 1


def staged_lines() -> Iterator[Line]:
    yield from added_lines_from_patch(_git("diff", "--cached", "--no-color", "-U0"), "staged:")


def history_lines(revision_range: str) -> Iterator[Line]:
    yield from added_lines_from_patch(
        _git("log", "-p", "--no-color", "-U0", "--format=commit %H", revision_range)
    )


def tracked_lines() -> Iterator[Line]:
    for path in _git("ls-files").splitlines():
        if SKIP_FILES.search(path):
            continue
        try:
            text = Path(path).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            yield ("", path, number, line)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true", help="added lines in the staged diff")
    mode.add_argument("--history", metavar="RANGE", help="added lines in a commit range")
    mode.add_argument("--all", action="store_true", help="all tracked files")
    args = parser.parse_args(argv)

    denylist = load_denylist()
    if args.staged:
        lines: Iterable[Line] = staged_lines()
    elif args.history:
        lines = history_lines(args.history)
    else:
        lines = tracked_lines()
    findings = scan(lines, denylist)

    if not denylist:
        print(
            f"privacy-check: private denylist is missing or empty (fill in {DEFAULT_DENYLIST} "
            "or set $VKLASS_PRIVATE_STRINGS); names and ids are not being checked.",
            file=sys.stderr,
        )
    if findings:
        print("privacy-check: possible personal data found:", file=sys.stderr)
        for finding in findings:
            print(f"  {finding}", file=sys.stderr)
        print(
            f"Remove it, or mark a known-safe line with '{ALLOW_MARKER}'.",
            file=sys.stderr,
        )
        return 1
    print(f"privacy-check: clean ({len(denylist)} denylist entries)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
