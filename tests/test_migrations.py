"""Upgrade path: migrations are add-only, so any older install can run `studio migrate`."""
import re
from pathlib import Path

MIGRATIONS = sorted((Path(__file__).resolve().parent.parent / "studio" / "migrations").glob("*.sql"))
DESTRUCTIVE = re.compile(r"\b(drop\s+(table|column|index|schema|type|constraint)|rename\s+(to|column)"
                         r"|alter\s+column|truncate|delete\s+from)\b", re.IGNORECASE)


def test_migrations_are_numbered_in_order():
    nums = [int(p.name.split("_")[0]) for p in MIGRATIONS]
    assert nums == list(range(1, len(nums) + 1))


def test_migrations_are_add_only_and_rerunnable():
    for p in MIGRATIONS:
        sql = re.sub(r"--[^\n]*", "", p.read_text())
        # Relaxing NOT NULL is safe for older code (it always writes the column), so it is allowed.
        sql = re.sub(r"\balter\s+column\s+\w+\s+drop\s+not\s+null\b", "", sql, flags=re.IGNORECASE)
        assert not DESTRUCTIVE.search(sql), f"{p.name}: destructive statement; migrations must be add-only"
        for stmt in re.findall(r"\bcreate\s+(?:unique\s+)?(?:table|index)\b[^;]*", sql, re.IGNORECASE):
            assert "if not exists" in stmt.lower(), f"{p.name}: use IF NOT EXISTS: {stmt[:60]}"
        for stmt in re.findall(r"\badd\s+column\b[^,;]*", sql, re.IGNORECASE):
            assert "if not exists" in stmt.lower(), f"{p.name}: use ADD COLUMN IF NOT EXISTS"
