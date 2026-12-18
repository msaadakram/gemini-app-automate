#!/usr/bin/env python3
"""Import a fresh Gemini browser cookie export into cookies.json."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path
from typing import Any

from cookie_store import write_cookie_mapping


def parse_cookie_export(content: str) -> dict[str, str]:
    """Parse a browser JSON export, nested JSON export, or raw Cookie header."""
    data: Any = None
    with contextlib.suppress(json.JSONDecodeError):
        data = json.loads(content)

    if isinstance(data, dict) and "cookies" in data:
        data = data["cookies"]

    if isinstance(data, dict):
        return {
            str(name): str(value)
            for name, value in data.items()
            if isinstance(name, str) and isinstance(value, str) and value
        }

    if isinstance(data, list):
        cookies: dict[str, str] = {}
        for item in data:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            value = item.get("value")
            if isinstance(name, str) and isinstance(value, str) and value:
                cookies[name] = value
        return cookies

    if data is None:
        header = content.strip()
        if not header:
            raise ValueError("No cookie data was provided")
        cookies = {}
        for pair in header.split(";"):
            name, separator, value = pair.strip().partition("=")
            if separator and name:
                cookies[name] = value
        return cookies

    raise ValueError("Unsupported cookie export format")


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = argparse.ArgumentParser(
        description="Import browser-exported Gemini cookies into a local cookies.json file."
    )
    parser.add_argument(
        "source",
        nargs="?",
        default="/dev/stdin",
        help="Cookie export file, or /dev/stdin for interactive input (default)",
    )
    parser.add_argument(
        "--target",
        default="cookies.json",
        help="Destination cookie file (default: cookies.json)",
    )
    return parser


def main() -> int:
    """Import and validate cookies."""
    args = build_parser().parse_args()
    source = Path(args.source)
    try:
        content = source.read_text(encoding="utf-8")
        cookies = parse_cookie_export(content)
        if "__Secure-1PSID" not in cookies:
            raise ValueError("The export does not contain __Secure-1PSID")
        write_cookie_mapping(Path(args.target), cookies)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2

    print(f"Imported {len(cookies)} cookies into {args.target}")
    print("__Secure-1PSID: present")
    print(f"__Secure-1PSIDTS: {'present' if '__Secure-1PSIDTS' in cookies else 'missing'}")
    print("Run the inspect command to verify the new session.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
