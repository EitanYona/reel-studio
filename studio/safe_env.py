"""Environment for subprocesses that run channel code or tool-using agents.

Agents with a Bash tool and channel scripts can read their environment, so they get the
worker's environment minus every secret they don't need: the database, storage, publishing,
notification and third-party keys. Claude's own credential stays, because the Claude Code
CLI needs it to run at all.
"""
from __future__ import annotations

import os

_DROP_EXACT = {"DATABASE_URL", "TEST_DATABASE_URL", "POSTGRES_PASSWORD", "OPENAI_API_KEY"}
_DROP_PREFIXES = ("S3_", "POSTIZ_", "TELEGRAM_", "SMTP_", "NOTIFY_", "AWS_", "PG")


def safe_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if k not in _DROP_EXACT and not k.startswith(_DROP_PREFIXES)}
    env.update(extra or {})
    return env
