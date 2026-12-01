"""Per-job workspaces for agent and script steps.

A workspace is a folder laid out like the channel's own project, so its agents and tools run
unchanged:
- every top-level entry of the channel's source checkout (read-only) is symlinked in;
- `copy` paths are real copies (a script that finds its root through its own resolved path);
- `writable` areas are real folders, seeded from the source; only they are captured;
- the story's files (its artifacts, oldest first) are written on top with their times as mtime.
After the job, `capture` returns what changed or disappeared in the writable areas.

`minimal=True` builds only the listed files: a reader that may see one script and nothing else.
`alias` makes the workspace reachable at a fixed absolute path too (paths baked into prompts and
scripts), and `links` adds home-relative links ("~/.claude/skills/x": "skills/x"). Both only in a
container (settings `agent.aliases: true`), never over a real folder.
"""
from __future__ import annotations

import fnmatch
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


@dataclass
class Spec:
    source: Path | None = None
    copy: list[str] = field(default_factory=list)
    writable: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    alias: str | None = None
    links: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_channel(cls, channel: dict[str, Any], values: dict[str, Any]) -> "Spec":
        from studio.stages import fill
        w = channel.get("workspace") or {}
        src = w.get("source")
        if src:
            src = Path(src)
            if not src.is_absolute():
                src = (Path(channel["dir"]) / src).resolve()
        return cls(source=src,
                   copy=[fill(p, values) for p in w.get("copy", [])],
                   writable=[fill(p, values) for p in w.get("writable", [])],
                   exclude=list(w.get("exclude", [])),
                   alias=w.get("alias") or None,
                   links=dict(w.get("links") or {}))


def _materialize(ws: Path, rel: str) -> Path:
    """Make ws/rel a real directory, replacing symlinked parents by real folders of links."""
    cur = ws
    for part in Path(rel).parts:
        nxt = cur / part
        if nxt.is_symlink():
            target = Path(os.readlink(nxt))
            if not target.is_absolute():
                target = (cur / target).resolve()
            nxt.unlink()
            nxt.mkdir()
            if target.is_dir():
                for child in target.iterdir():
                    (nxt / child.name).symlink_to(child)
        elif not nxt.exists():
            nxt.mkdir()
        cur = nxt
    return cur


def _real_copy(ws: Path, rel: str, source: Path) -> None:
    """Replace ws/rel (a link into the source) by a real copy of the source's rel."""
    src = source / rel
    if not src.exists():
        return
    if Path(rel).parent != Path("."):
        _materialize(ws, str(Path(rel).parent))
    dest = ws / rel
    if dest.is_symlink() or dest.is_file():
        dest.unlink()
    elif dest.is_dir():
        shutil.rmtree(dest)
    if src.is_dir():
        shutil.copytree(src, dest, symlinks=True)
    else:
        shutil.copy2(src, dest)


def build(ws: Path, spec: Spec, files: Iterable[tuple[str, Path, float]], *,
          minimal: bool = False, source_files: list[str] | None = None) -> None:
    """files = (relative path, local file, mtime) in the order to apply them (oldest first).
    source_files = glob patterns copied from the source into a minimal workspace (a prompt file)."""
    ws.mkdir(parents=True, exist_ok=True)
    if spec.source and minimal:
        for pattern in source_files or []:
            for src in sorted(spec.source.glob(pattern)) if not pattern.startswith("/") else []:
                if src.is_file():
                    rel = src.relative_to(spec.source).as_posix()
                    if str(Path(rel).parent) != ".":
                        _materialize(ws, str(Path(rel).parent))
                    shutil.copy2(src, ws / rel)
    if spec.source and not minimal:
        for entry in sorted(spec.source.iterdir()):
            if entry.name == ".git":
                continue
            (ws / entry.name).symlink_to(entry)
        for rel in spec.copy:
            _real_copy(ws, rel, spec.source)
        for rel in spec.writable:
            if (spec.source / rel).is_dir():
                _real_copy(ws, rel, spec.source)
    for rel in ([] if minimal else spec.writable):
        _materialize(ws, rel)
    for rel, local, mtime in files:
        parent = Path(rel).parent
        if str(parent) != ".":
            _materialize(ws, str(parent))
        dest = ws / rel
        if dest.is_symlink():
            dest.unlink()
        shutil.copyfile(local, dest)
        os.utime(dest, (mtime, mtime))


def remove(ws: Path, rel: str) -> None:
    p = ws / rel
    if p.is_symlink() or p.is_file():
        p.unlink()


def _excluded(rel: str, patterns: list[str]) -> bool:
    """fnmatch, where * also matches '/': "*/film.js" is film.js at any depth."""
    return any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(rel, p.removeprefix("*/"))
               for p in patterns)


def snapshot(ws: Path, spec: Spec, areas: list[str] | None = None) -> dict[str, tuple[int, int]]:
    """{relative path: (size, mtime_ns)} of the real files in the writable areas (no links)."""
    out: dict[str, tuple[int, int]] = {}
    for area in (areas if areas is not None else spec.writable):
        root = ws / area
        if not root.is_dir() or root.is_symlink():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not (Path(dirpath) / d).is_symlink()]
            for name in filenames:
                p = Path(dirpath) / name
                if p.is_symlink():
                    continue
                rel = p.relative_to(ws).as_posix()
                if _excluded(rel, spec.exclude):
                    continue
                st = p.stat()
                out[rel] = (st.st_size, st.st_mtime_ns)
    return out


def capture(ws: Path, spec: Spec, before: dict[str, tuple[int, int]],
            areas: list[str] | None = None) -> tuple[dict[str, Path], list[str]]:
    """(changed or new files {rel: path}, deleted rel paths) since `before`."""
    after = snapshot(ws, spec, areas)
    changed = {rel: ws / rel for rel, sig in after.items() if before.get(rel) != sig}
    deleted = sorted(rel for rel in before if rel not in after)
    return changed, deleted


def link_aliases(ws: Path, spec: Spec) -> None:
    """Point spec.alias and spec.links at this workspace. Refuses to touch a real folder."""
    pairs = []
    if spec.alias:
        pairs.append((Path(spec.alias), ws))
    for link, rel in spec.links.items():     # an absolute target is used as is (e.g. a python binary)
        pairs.append((Path(os.path.expanduser(link)), Path(rel) if rel.startswith("/") else ws / rel))
    for link, target in pairs:
        if link.exists() and not link.is_symlink():
            raise RuntimeError(f"workspace alias {link} is a real path; refusing to replace it")
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink():
            link.unlink()
        link.symlink_to(target)
