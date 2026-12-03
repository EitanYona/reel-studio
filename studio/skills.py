"""A channel's own Claude Code skill for the look of its videos (`channel create --skill`).

The user brings any skill: a local folder with a SKILL.md, or a git URL. reel-studio bundles none.
`./studio.sh` fetches the source on the host (copy or `git clone --depth 1`) and passes the fetched
folder as --skill-from; this module picks the skill folder in it and copies it to
channels/<slug>/skill/. The render stage then gives it to `claude -p` (see stages.render_with_skill).

Picking: SKILL.md at the root wins; else the only folder below that has one; several: an error that
lists them (choose with `URL#subdir` or a path to the subfolder); none: an error with a hint.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

SKILL_DIR = "skill"                     # channels/<slug>/skill/
SKIP = {".git", "node_modules", "__pycache__", ".venv"}
EXAMPLES = ("a folder of your own with a SKILL.md",
            "https://github.com/<owner>/<repo> (a repo of one skill)",
            "https://github.com/<owner>/<repo>#skills/<name> (one skill of a collection)")
_PAGES = re.compile(r"^https?://([A-Za-z0-9-]+)\.github\.io(?:/([\w.-]+))?(/[^?#]*)?/?(?:[?#].*)?$")
_TREE = re.compile(r"^(https://github\.com/[^/]+/[^/#]+?)(?:\.git)?/tree/([^/#]+)(?:/([^#]*))?$")


class SkillError(ValueError):
    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


def is_url(source: str) -> bool:
    return bool(re.match(r"^(https?://|git@|ssh://)", source))


def resolve_pages(source: str) -> tuple[str, str | None]:
    """A GitHub Pages address (https://<owner>.github.io/<repo>/...) -> (its repo on github.com, the
    page's last folder as the style to use, or None). Anything else comes back as it is, with None.
    E.g. https://lemomo-ai.github.io/lemo-opuscar/styles/scifi-toon/ ->
    (https://github.com/lemomo-ai/lemo-opuscar, "scifi-toon")."""
    m = _PAGES.match(source.strip())
    if not m:
        return source, None
    owner, repo, rest = m.group(1), m.group(2), m.group(3) or ""
    if not repo or repo.endswith((".html", ".htm")):
        rest, repo = f"/{repo or ''}{rest}", f"{owner}.github.io"     # the owner's own site repo
    parts = [x for x in rest.split("/") if x and not x.endswith((".html", ".htm"))]
    return f"https://github.com/{owner}/{repo}", (parts[-1] if parts else None)


def parse_source(source: str) -> tuple[str, str | None, str]:
    """(where, ref, subdir): `URL#sub/dir`, GitHub `.../tree/<ref>/<path>`, or a local path."""
    source = source.strip()
    where, _, sub = source.partition("#") if is_url(source) else (source, "", "")
    ref = None
    m = _TREE.match(where)
    if m:
        where, ref, tree_sub = m.group(1), m.group(2), (m.group(3) or "")
        sub = "/".join(p for p in (tree_sub.strip("/"), sub.strip("/")) if p)
    sub = sub.strip("/")
    if ".." in Path(sub).parts:
        raise SkillError(f"bad skill subfolder {sub!r}")
    return where, ref, sub


def find_skills(root: Path) -> list[Path]:
    """Folders under root (root included) that hold a SKILL.md, nearest first."""
    root = Path(root)
    if (root / "SKILL.md").is_file():
        return [root]
    found = []
    for f in sorted(root.rglob("SKILL.md")):
        rel = f.relative_to(root)
        if any(part in SKIP or part.startswith(".") and part not in (".claude",) for part in rel.parts[:-1]):
            continue
        found.append(f.parent)
    # a skill folder may hold examples with their own SKILL.md: keep the outermost ones
    return [d for d in found if not any(o != d and o in d.parents for o in found)]


def pick(root: Path, sub: str = "", source: str = "") -> Path:
    root = Path(root)
    shown = source or str(root)
    base = root / sub if sub else root
    if sub and not base.is_dir():
        raise SkillError(f"{shown}: no folder {sub!r} in it", "check the part after # (a path inside the repo)")
    found = find_skills(base)
    if not found:
        raise SkillError(f"{shown}: no SKILL.md found, so it is not a Claude Code skill",
                         "a skill is a folder with a SKILL.md at its root (or a repo/plugin with one in a"
                         " subfolder); e.g. " + "; ".join(EXAMPLES))
    if len(found) > 1 and is_url(source):
        # a repo with one main skill and helpers (e.g. plugin/skills/<repo> and tools/x): the skill
        # named after the repo is the one meant
        repo = re.sub(r"\.git$", "", source.split("#")[0].rstrip("/").rsplit("/", 1)[-1]).lower()
        named = [d for d in found if d.name.lower() == repo]
        if len(named) == 1:
            return named[0]
    if len(found) > 1:
        subs = [str(d.relative_to(root)) for d in found]
        if is_url(source):
            hint = f"pick one: --skill '{source.split('#')[0]}#{subs[0]}' (the part after # is the folder)"
        else:
            hint = f"pick one: --skill {(Path(shown) / subs[0]).as_posix()} (the path to that skill's folder)"
        raise SkillError(f"{shown} has {len(found)} skills: {', '.join(subs)}", hint)
    return found[0]


def skill_name(folder: Path) -> str:
    """The `name:` in SKILL.md's front matter, else the folder name (safe as a folder name)."""
    try:
        text = (Path(folder) / "SKILL.md").read_text(errors="replace")
    except OSError:
        text = ""
    name = ""
    if text.startswith("---"):
        for line in text.split("\n")[1:]:
            if line.strip() == "---":
                break
            m = re.match(r"^name:\s*['\"]?([^'\"#]+?)['\"]?\s*$", line)
            if m:
                name = m.group(1)
                break
    name = re.sub(r"[^a-z0-9-]+", "-", (name or Path(folder).name).lower()).strip("-")
    return name or "video-look"


def fetch(source: str, into: Path) -> Path:
    """Inside the container, without ./studio.sh: a local path as is, or a git clone into `into`."""
    where, ref, _ = parse_source(source)
    if not is_url(where):
        path = Path(where).expanduser()
        if not path.is_dir():
            raise SkillError(f"skill folder not found: {where}",
                             "give a folder that holds SKILL.md (./studio.sh copies folders from your computer)")
        return path
    if not shutil.which("git"):
        raise SkillError("git is not installed here, so the skill URL cannot be cloned",
                         "run it through ./studio.sh, which clones on your computer")
    args = ["git", "clone", "-q", "--depth", "1"] + (["--branch", ref] if ref else []) + [where, str(into)]
    proc = subprocess.run(args, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise SkillError(f"git clone {where} failed: {(proc.stderr or proc.stdout).strip()[-300:]}",
                         "check the URL (and that the repo is public, or your git can read it)")
    return into


def _copytree(src: Path, dest: Path) -> None:
    shutil.copytree(src, dest, symlinks=False,
                    ignore=shutil.ignore_patterns(*SKIP), dirs_exist_ok=False)


def install(source: str, dest: Path, fetched: Path | None = None) -> dict[str, Any]:
    """Copy the skill picked from `source` (already fetched at `fetched`, else fetched here) to
    dest. Returns {"name", "path", "backup"}: a dest that was there is moved to `backup` (the
    caller deletes it on success or puts it back with restore())."""
    dest = Path(dest)
    _, _, sub = parse_source(source)
    with tempfile.TemporaryDirectory(prefix="skill-") as tmp:
        root = Path(fetched) if fetched else fetch(source, Path(tmp) / "src")
        if not root.is_dir():
            raise SkillError(f"skill folder not found: {root}")
        folder = pick(root, sub, source)
        name = skill_name(folder)
        staged = dest.with_name(dest.name + ".new")
        shutil.rmtree(staged, ignore_errors=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        _copytree(folder, staged)
    old = dest.with_name(dest.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if dest.exists():
        dest.rename(old)
    staged.rename(dest)
    return {"name": name, "path": dest, "backup": old if old.exists() else None}


def restore(dest: Path, backup: Path | None) -> None:
    shutil.rmtree(dest, ignore_errors=True)
    if backup and Path(backup).exists():
        Path(backup).rename(dest)


def entry_skill(entry: dict[str, Any]) -> str | None:
    return entry.get("skill") if isinstance(entry, dict) else None


def channel_skills(ch: dict[str, Any]) -> list[str]:
    """Skill folders (relative to the channel) its render stages use, in every format."""
    pipes = [ch.get("pipeline") or []] + [(f or {}).get("pipeline") or []
                                         for f in (ch.get("formats") or {}).values()]
    out = [entry_skill(e) for p in pipes for e in p if entry_skill(e)]
    return list(dict.fromkeys(out))
