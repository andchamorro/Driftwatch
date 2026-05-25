"""Tokenize and parse ":" command lines."""

from __future__ import annotations

import shlex


def tokenize(line: str) -> list[str]:
    """Split a command line into tokens, handling quotes.

    Returns an empty list for blank input.
    Strips a leading ':' if present (allows both ':cmd' and 'cmd' forms).
    """
    line = line.strip()
    if line.startswith(":"):
        line = line[1:]
    if not line:
        return []
    try:
        return shlex.split(line)
    except ValueError:
        # Unterminated quote — return raw words so completion still works.
        return line.split()
