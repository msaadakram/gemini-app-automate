"""Read and write the local Gemini cookie store securely."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def load_cookie_mapping(path: Path) -> dict[str, str]:
    """Load cookies from the JSON formats accepted by the project CLI."""
    data: Any = json.loads(path.read_text(encoding="utf-8"))

    if isinstance(data, dict) and "cookies" in data:
        data = data["cookies"]

    if isinstance(data, dict):
        cookies = {
            str(name): str(value)
            for name, value in data.items()
            if isinstance(name, str) and isinstance(value, str) and value
        }
    elif isinstance(data, list):
        cookies = {
            str(item["name"]): str(item["value"])
            for item in data
            if isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and isinstance(item.get("value"), str)
            and item["value"]
        }
    else:
        raise ValueError(f"Unsupported cookie format in {path}")

    if "__Secure-1PSID" not in cookies:
        raise ValueError(f"Missing __Secure-1PSID in {path}")

    return cookies


def write_cookie_mapping(path: Path, cookies: dict[str, str]) -> None:
    """Atomically persist cookies with owner-only permissions."""
    payload = {
        "updated_at": datetime.now(tz=UTC).isoformat(),
        "cookies": dict(sorted(cookies.items())),
    }
    content = json.dumps(payload, indent=2, ensure_ascii=False)
    path.parent.mkdir(parents=True, exist_ok=True)

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            descriptor = -1
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
        path.chmod(0o600)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary_name)
