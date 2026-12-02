"""Postgres connection and migrations."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

MIGRATIONS = Path(__file__).parent / "migrations"


def connect(settings_or_url: dict[str, Any] | str, autocommit: bool = True,
            read_only: bool = False) -> psycopg.Connection:
    """read_only: every statement on this connection runs read-only (the dashboard)."""
    url = settings_or_url if isinstance(settings_or_url, str) else settings_or_url.get("database_url")
    if not url:
        raise ValueError("database_url is empty: set DATABASE_URL")
    extra = {"options": "-c default_transaction_read_only=on"} if read_only else {}
    return psycopg.connect(url, autocommit=autocommit, row_factory=dict_row, **extra)


def migrate(conn: psycopg.Connection) -> list[str]:
    """Apply studio/migrations/*.sql in name order, once each. Returns the names applied."""
    conn.execute("create table if not exists schema_migrations ("
                 "name text primary key, applied_at timestamptz not null default now())")
    done = {r["name"] for r in conn.execute("select name from schema_migrations")}
    applied = []
    for file in sorted(MIGRATIONS.glob("*.sql")):
        if file.name in done:
            continue
        with conn.transaction():
            conn.execute(file.read_text())
            conn.execute("insert into schema_migrations (name) values (%s)", (file.name,))
        applied.append(file.name)
    return applied
