"""Helpers for reading and writing values in the project's .env file.

The UI's Alchemy API Key input writes through here so the key persists
across browser profiles, clear-cache events, and CLI invocations of
`python manage.py scan-wallet`. `.env` is the canonical secret location
for this tool — same security posture as the existing config.
"""

import os
import re

from dotenv import load_dotenv

ENV_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    '.env',
)


def _key_pattern(key: str) -> re.Pattern:
    return re.compile(rf'^\s*{re.escape(key)}\s*=', re.IGNORECASE)


def upsert_env_var(key: str, value: str) -> None:
    """Add or update a single `key=value` line in .env.

    - Preserves every other line in the file (comments, blank lines, order).
    - Creates the file if it doesn't exist yet.
    - Idempotent: writing the same value twice is fine.
    """
    lines: list[str] = []
    if os.path.isfile(ENV_PATH):
        with open(ENV_PATH, 'r', encoding='utf-8') as f:
            lines = f.readlines()

    new_line = f'{key}={value}\n'
    pattern = _key_pattern(key)

    found = False
    for i, ln in enumerate(lines):
        if pattern.match(ln):
            lines[i] = new_line
            found = True
            break

    if not found:
        if lines and not lines[-1].endswith('\n'):
            lines[-1] += '\n'
        lines.append(new_line)

    # Write atomically-ish: write to a temp file, then replace. Avoids a
    # half-written .env if the process dies mid-write.
    tmp_path = ENV_PATH + '.tmp'
    with open(tmp_path, 'w', encoding='utf-8') as f:
        f.writelines(lines)
    os.replace(tmp_path, ENV_PATH)


def read_env_var(key: str) -> str:
    """Read a key from .env. Reloads from disk so a freshly-written value
    is visible even within the same process."""
    load_dotenv(ENV_PATH, override=True)
    return os.getenv(key, '') or ''
