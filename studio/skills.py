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


# ---------- skills on this computer and the checks before a channel uses one ----------
# Stdlib only: ./studio.sh runs these on the host (python3 -m studio.hostcli), where the user's
# ~/.claude/skills and folders are; `studio skills list` / `channel skill-check` call the same code.

FORMAT_WORDS = {
    "shorts": ("9:16", "vertical", "portrait", "1080x1920", "1080 x 1920", "reel", "short", "tiktok"),
    "series": ("9:16", "vertical", "portrait", "1080x1920", "1080 x 1920", "reel", "short", "tiktok"),
    "long": ("16:9", "landscape", "1920x1080", "1920 x 1080", "widescreen", "youtube video"),
}
LIST_LIMIT = 40


def front_matter(folder: Path) -> dict[str, str]:
    """name: and description: of SKILL.md's front matter (one-line values)."""
    try:
        text = (Path(folder) / "SKILL.md").read_text(errors="replace")
    except OSError:
        return {}
    out: dict[str, str] = {}
    if text.startswith("---"):
        for line in text.split("\n")[1:]:
            if line.strip() == "---":
                break
            m = re.match(r"^(name|description):\s*(.*)$", line)
            if m:
                out[m.group(1)] = m.group(2).strip().strip("'\"")
    return out


def describe(folder: Path) -> str:
    """The front matter's description, else the first plain line of SKILL.md (at most 200 chars)."""
    desc = front_matter(folder).get("description", "")
    if not desc:
        try:
            body = (Path(folder) / "SKILL.md").read_text(errors="replace")
        except OSError:
            body = ""
        if body.startswith("---"):
            body = body.split("\n---", 2)[-1]
        desc = next((l.strip() for l in body.splitlines() if l.strip() and not l.lstrip().startswith(("#", "---"))), "")
    desc = " ".join(desc.split())
    return desc if len(desc) <= 200 else desc[:197].rstrip() + "..."


def list_local(roots: list[Path] | None = None, video_only: bool = True) -> list[dict[str, str]]:
    """Skills in ~/.claude/skills (and the given roots): [{name, path, description}]. video_only
    keeps those whose SKILL.md talks about video (what a channel can use)."""
    if roots is None:
        roots = [Path.home() / ".claude" / "skills"]
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for root in roots:
        try:
            dirs = sorted(Path(root).iterdir())
        except OSError:
            continue
        for d in dirs:
            md = d / "SKILL.md"
            try:
                if not md.is_file():
                    continue
                head = md.read_text(errors="ignore")[:4000].lower()
            except OSError:
                continue
            if video_only and "video" not in head and "reel" not in head and "animation" not in head:
                continue
            path = str(d.resolve())
            if path in seen:
                continue
            seen.add(path)
            out.append({"name": front_matter(d).get("name") or d.name, "path": path, "description": describe(d)})
            if len(out) >= LIST_LIMIT:
                return out
    return out


def _docker_status() -> tuple[bool, str]:
    """Can this computer run the agent workers (Docker running)? (ok, detail)."""
    exe = shutil.which("docker")
    if not exe:
        return False, "Docker is not installed"
    try:
        proc = subprocess.run([exe, "info", "--format", "{{.ServerVersion}}"], capture_output=True,
                              text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False, "Docker did not answer"
    if proc.returncode != 0:
        return False, "Docker is installed but not running"
    try:
        ps = subprocess.run([exe, "ps", "-q", "--filter", "label=com.docker.compose.service=worker-agent"],
                            capture_output=True, text=True, timeout=20)
        running = bool(ps.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        running = False
    return True, ("agent workers are running" if running
                  else "Docker is ready; ./studio.sh up starts the agent workers")


AGENT_LOGIN_KEYS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")
AGENT_LOGIN_FIX = ("run ./studio.sh auth claude --create in a terminal (approve the Claude sign-in in the"
                   " browser; the token is saved by itself), or ./studio.sh auth key for an API key")


def agent_login(env: Any) -> bool:
    """Do the agent workers have a Claude login of their own? A skill render runs `claude -p` with
    tools inside the agent worker. The Claude bridge (your own `claude` login on this computer) can't
    do that, so the workers need CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY in .env, which survives
    restarts. `env` is os.environ (inside the stack) or envfile.read(".env") (on the host)."""
    if (env.get("LLM_PROVIDER") or "").strip("'\" ") == "codex":     # the workers run `codex` instead
        return bool((env.get("CODEX_API_KEY") or "").strip())
    return any((env.get(k) or "").strip() for k in AGENT_LOGIN_KEYS)


def _agent_login_status(env_file: str | Path = ".env") -> tuple[bool, str]:
    """(ok, detail) for the agent_login check, from .env (only whether the keys are set)."""
    from studio import envfile
    path = Path(env_file)
    if not path.is_file():
        return False, "no .env yet, so the agent workers have no Claude login (./studio.sh init writes it)"
    env = envfile.read(path)
    if agent_login(env):
        return True, "the agent workers have a login of their own (a token or an API key in .env)"
    if env.get("LLM_PROVIDER") == "codex":
        return False, "the agent workers need a Codex API key: ./studio.sh auth codex-key"
    return False, ("the agent workers need a Claude token of their own: your `claude` login on this computer"
                   " can't run a skill")


def check(source: str, fmt: str = "shorts", docker: Any = None, fetched: Path | None = None,
          login: Any = None) -> dict[str, Any]:
    """The checks before a channel makes its videos with this skill:
    skill_md (SKILL.md readable), agent_workers (Docker can run them), agent_login (the workers have
    a Claude token or key in .env), format (the skill speaks of the format's shape), follows_folder
    (whether later edits of the source reach the next video).
    Returns {passed, skill: {name, path, description} | None, checks: [{name, ok, detail, fix, required}]}."""
    if fmt not in FORMAT_WORDS:
        raise SkillError(f"unknown format {fmt!r}", "shorts, long or series")
    source = (source or "").strip()
    if not source:
        raise SkillError("give the skill: a folder with SKILL.md or a git URL")
    source, _style = resolve_pages(source)
    checks: list[dict[str, Any]] = []
    folder: Path | None = None
    skill = None
    with tempfile.TemporaryDirectory(prefix="skill-check-") as tmp:
        try:
            _, _, sub = parse_source(source)
            root = Path(fetched) if fetched else fetch(source, Path(tmp) / "src")
            folder = pick(root, sub, source)
            text = (folder / "SKILL.md").read_text(errors="replace")
            if not text.strip():
                raise SkillError(f"{folder / 'SKILL.md'} is empty")
            skill = {"name": skill_name(folder), "path": str(folder) if not is_url(source) else source,
                     "description": describe(folder)}
            checks.append({"name": "skill_md", "ok": True, "required": True,
                           "detail": f"SKILL.md of {skill['name']!r} is readable", "fix": ""})
        except (SkillError, OSError) as e:
            text = ""
            checks.append({"name": "skill_md", "ok": False, "required": True, "detail": str(e),
                           "fix": getattr(e, "hint", "") or "give the folder that holds SKILL.md, or its git URL"})
        ok, detail = (docker or _docker_status)()
        checks.append({"name": "agent_workers", "ok": ok, "required": True, "detail": detail,
                       "fix": "" if ok else "install and start Docker Desktop, then run ./studio.sh up"})
        ok, detail = (login or _agent_login_status)()
        checks.append({"name": "agent_login", "ok": ok, "required": True, "detail": detail,
                       "fix": "" if ok else AGENT_LOGIN_FIX})
        low = text.lower()
        words = [w for w in FORMAT_WORDS[fmt] if w in low]
        other = [w for f, ws in FORMAT_WORDS.items() if f != fmt and not (f == "series" and fmt == "shorts")
                 and not (f == "shorts" and fmt == "series") for w in ws if w in low]
        shape = "9:16 (1080x1920), under 60 s" if fmt != "long" else "16:9 (1920x1080), several minutes"
        if not text:
            fok, fdetail = False, "can't tell without a SKILL.md"
        elif words:
            fok, fdetail = True, f"it mentions {words[0]}; reel-studio asks it for {shape}"
        elif other:
            fok, fdetail = False, f"it speaks of {other[0]}, not {shape}"
        else:
            fok, fdetail = True, f"it doesn't say which shape it makes; reel-studio asks it for {shape} on every video"
        checks.append({"name": "format", "ok": fok, "required": False, "detail": fdetail,
                       "fix": "" if fok else f"make one preview (./studio.sh preview <channel>) and check the shape"})
        follows = not is_url(source)
        checks.append({
            "name": "follows_folder", "ok": False, "required": False,
            "detail": ("The channel keeps its own copy of this skill. When you change the skill"
                       + (" here" if follows else " in its repo") + ", run this once and the next video uses it:"),
            "fix": "./studio.sh channel create <slug> --skill " + source + " --update"})
    passed = all(c["ok"] for c in checks if c["required"])
    return {"passed": passed, "skill": skill, "format": fmt, "checks": checks}
