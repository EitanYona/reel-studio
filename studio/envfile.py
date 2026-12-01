"""Read and update a .env file without disturbing the rest of it.

- `read(path)` returns {KEY: value} for active `KEY=value` lines (the last one wins).
- `set_keys(path, values)` replaces the first active line of each key in place (dropping any
  later duplicates) and appends keys that are not there yet; comments, blank lines and other
  keys stay as they are. The file is written atomically with mode 600.
Values are never logged or returned in messages: callers report key names only.
"""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


def _unquote(raw: str) -> str:
    v = raw.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    if " #" in v:                      # trailing comment after an unquoted value
        v = v.split(" #", 1)[0].rstrip()
    return v


def parse(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        m = _LINE.match(line)
        if m:
            out[m.group(1)] = _unquote(m.group(2))
    return out


def read(path: str | Path) -> dict[str, str]:
    p = Path(path)
    return parse(p.read_text()) if p.is_file() else {}


def is_set(env: dict[str, str], key: str) -> bool:
    return bool((env.get(key) or "").strip())


def check_value(key: str, value: str) -> None:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        raise ValueError(f"bad .env key {key!r}")
    if "\n" in value or "\r" in value:
        raise ValueError(f"{key}: the value must be on one line")


def render(text: str, values: dict[str, str]) -> str:
    """`text` with `values` applied (see module doc)."""
    for k, v in values.items():
        check_value(k, v)
    lines = text.splitlines()
    done: set[str] = set()
    out: list[str] = []
    for line in lines:
        m = None if line.lstrip().startswith("#") else _LINE.match(line)
        key = m.group(1) if m else None
        if key in values:
            if key in done:
                continue                   # a later duplicate would override: drop it
            out.append(f"{key}={values[key]}")
            done.add(key)
        else:
            out.append(line)
    for k, v in values.items():
        if k not in done:
            out.append(f"{k}={v}")
    return "\n".join(out) + "\n"


def write_text(path: str | Path, text: str) -> None:
    """Atomic write, mode 600 (also tightens an existing file)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".env.", dir=p.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def set_keys(path: str | Path, values: dict[str, str], *, only_missing: bool = False) -> list[str]:
    """Set keys in the file. only_missing=True leaves keys that already have a value alone.
    Returns the keys whose value changed (or were added)."""
    p = Path(path)
    text = p.read_text() if p.is_file() else ""
    have = parse(text)
    todo = {k: v for k, v in values.items()
            if have.get(k) != v and not (only_missing and is_set(have, k))}
    if todo or not p.is_file():
        write_text(p, render(text, todo))
    elif (p.stat().st_mode & 0o777) != 0o600:
        os.chmod(p, 0o600)
    return list(todo)
