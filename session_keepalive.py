#!/usr/bin/env python3
"""Keep a Gemini web session alive and persist rotated cookies."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import signal
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cookie_store import load_cookie_mapping, write_cookie_mapping
from gemini_webapi import GeminiClient
from gemini_webapi.constants import COOKIE_1PSID, AccountStatus
from gemini_webapi.exceptions import AuthError
from gemini_webapi.utils.rotate_1psidts import extract_cookie_value, rotate_1psidts


def persist_cookie_mapping(path: Path, cookies: Any) -> None:
    """Persist rotated session cookies back to the local cookie file."""
    values = {
        str(cookie.name): str(cookie.value)
        for cookie in cookies.jar
        if getattr(cookie, "name", None) and getattr(cookie, "value", None)
    }
    if not values:
        return

    write_cookie_mapping(path, values)


def process_is_running(pid: int) -> bool:
    """Check whether a PID belongs to a running process."""
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return False
    return True


def read_existing_pid(path: Path) -> int | None:
    """Read a valid PID from the PID file."""
    try:
        pid = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return pid if pid > 0 else None


async def run_keepalive(args: argparse.Namespace) -> int:
    """Initialize Gemini and keep its session and cookie file refreshed."""
    cookie_path = Path(args.cookies)
    cookies = load_cookie_mapping(cookie_path)
    client = GeminiClient(cookies=cookies)

    try:
        await client.init(timeout=args.timeout, auto_refresh=False)
        if client.account_status != AccountStatus.AVAILABLE:
            print(
                "Gemini authentication is unavailable. Export fresh cookies and restart.",
                file=sys.stderr,
            )
            return 2

        base_psid = extract_cookie_value(client.cookies, COOKIE_1PSID)
        session = client.client
        if session is None:
            raise RuntimeError("Gemini client did not create an HTTP session")

        if args.once:
            new_token = await rotate_1psidts(
                session,
                base_psid=base_psid,
                verbose=args.verbose,
            )
            persist_cookie_mapping(cookie_path, client.cookies)
            print(f"Cookie rotation completed: {'yes' if new_token else 'no new token'}")
            return 0

        pid_path = Path(args.pid_file)
        pid_path.write_text(str(os.getpid()), encoding="utf-8")
        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, stop_event.set)

        print(
            f"Gemini session keepalive started (PID {os.getpid()}); "
            f"rotating every {args.interval} seconds"
        )
        next_rotation = 0.0

        while not stop_event.is_set():
            await asyncio.sleep(min(args.heartbeat, args.interval))
            if stop_event.is_set():
                break

            try:
                await client._sync_activity()
                if client.account_status != AccountStatus.AVAILABLE:
                    raise AuthError("Gemini session is no longer authenticated")

                current_time = time.monotonic()
                if current_time >= next_rotation:
                    await rotate_1psidts(
                        session,
                        base_psid=base_psid,
                        verbose=args.verbose,
                    )
                    next_rotation = current_time + args.interval
                    print(f"Cookies refreshed at {datetime.now(tz=UTC).isoformat()}")

                persist_cookie_mapping(cookie_path, client.cookies)
            except AuthError:
                print(
                    "Cookie refresh failed: Google invalidated the session. "
                    "Import fresh cookies, then restart the keepalive process.",
                    file=sys.stderr,
                )
                return 2
            except Exception as error:
                print(f"Keepalive warning: {error}", file=sys.stderr)

        print("Gemini session keepalive stopped.")
        return 0
    finally:
        await client.close()
        if not args.once:
            pid_path = Path(args.pid_file)
            if read_existing_pid(pid_path) == os.getpid():
                with contextlib.suppress(OSError):
                    pid_path.unlink()


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = argparse.ArgumentParser(
        description="Keep the Gemini session alive and save rotated cookies."
    )
    parser.add_argument("--cookies", default="cookies.json", help="Cookie JSON file")
    parser.add_argument("--pid-file", default=".gemini-session.pid", help="PID file")
    parser.add_argument(
        "--interval",
        type=float,
        default=300,
        help="Seconds between cookie rotations (default: 300)",
    )
    parser.add_argument(
        "--heartbeat",
        type=float,
        default=60,
        help="Seconds between activity heartbeats (default: 60)",
    )
    parser.add_argument("--timeout", type=float, default=60, help="Request timeout in seconds")
    parser.add_argument("--once", action="store_true", help="Refresh cookies once and exit")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    return parser


def main() -> int:
    """Run the keepalive helper."""
    args = build_parser().parse_args()
    if args.interval < 60:
        print("Error: --interval must be at least 60 seconds", file=sys.stderr)
        return 2
    if args.heartbeat < 30:
        print("Error: --heartbeat must be at least 30 seconds", file=sys.stderr)
        return 2

    pid_path = Path(args.pid_file)
    if not args.once:
        existing_pid = read_existing_pid(pid_path)
        if existing_pid and process_is_running(existing_pid):
            print(f"Keepalive is already running (PID {existing_pid}).")
            return 0

    try:
        return asyncio.run(run_keepalive(args))
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
