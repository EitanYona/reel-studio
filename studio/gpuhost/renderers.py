"""The skills the GPU helper renders for: where their code comes from, how to install it, how to run
the renderer and how to ask its browser which GPU it got. A fixed list, so the helper only ever runs
known renderers from their own repos (never a command the agent chose). Python 3.8+, stdlib only."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# lemo-opuscar: core/render/video.mjs <film> --fps --workers --size --out (silent H.264). Its browser
# launch args pick Metal on macOS. core/audio and core/tts (1.4 GB) are not needed to draw frames.
LEMO_PROBE = """import { chromium } from 'playwright-core';
import { EXE, ARGS } from './core/render/browser.mjs';
const b = await chromium.launch({ executablePath: EXE, args: ARGS });
const p = await b.newPage();
const r = await p.evaluate(() => { const c = document.createElement('canvas'); const g = c.getContext('webgl2') || c.getContext('webgl');
  if (!g) return ''; const e = g.getExtension('WEBGL_debug_renderer_info'); return e ? g.getParameter(e.UNMASKED_RENDERER_WEBGL) : g.getParameter(g.RENDERER); });
console.log(JSON.stringify({ gpu: r, browser: b.version() })); await b.close();
"""

RENDERERS: Dict[str, Dict[str, Any]] = {
    "lemo-opuscar": {
        "repo": "https://github.com/lemomo-ai/lemo-opuscar",
        "sparse": ["/*", "!/core/audio/", "!/core/tts/"],
        "install": [["npm", "install", "--no-audit", "--no-fund", "--loglevel=error"],
                    ["npx", "--yes", "playwright-core", "install", "chromium-headless-shell"]],
        "render": ["node", "core/render/video.mjs", "{film}", "--fps", "{fps}", "--workers", "{workers}",
                   "--size", "{size}", "--out", "{out}"],
        "probe": LEMO_PROBE,
        "needs": ["git", "node", "npm", "npx", "ffmpeg"],
        # The browser's GPU backend (lemo-opuscar: LEMO_ANGLE -> --use-angle=...). None = the renderer's
        # own choice (Metal on macOS). Headless Chrome on Linux often lands on software GL by default,
        # so the probe also tries Vulkan and desktop GL there (WSL2: Mesa's D3D12 driver behind them);
        # on Windows, Direct3D 11. The first one that reports a hardware GPU is used for every render.
        "gpu_env": "LEMO_ANGLE",
        "backends": {"darwin": [None], "win32": [None, "d3d11"], "linux": [None, "vulkan", "gl", "gles"]},
    },
}

SOFTWARE = re.compile(r"swiftshader|llvmpipe|softpipe|software|microsoft basic render", re.I)
SHA = re.compile(r"^[0-9a-f]{7,40}$")


def hardware(gpu: str) -> bool:
    """Is this WebGL renderer string a real graphics chip (not software rendering)?"""
    return bool(gpu and gpu.strip()) and not SOFTWARE.search(gpu)


def missing(name: str) -> List[str]:
    return [p for p in RENDERERS[name]["needs"] if not shutil.which(p)]


def home(root: Path, name: str) -> Path:
    return Path(root) / "renderers" / name


def _run(cmd: List[str], cwd: Optional[Path] = None, timeout: float = 900,
         environ: Optional[Dict[str, str]] = None) -> str:
    p = subprocess.run(cmd, cwd=str(cwd) if cwd else None, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, timeout=timeout, env=environ)
    if p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:4])} failed: {(p.stderr or p.stdout).strip()[-400:]}")
    return p.stdout.strip()


def commit(root: Path, name: str) -> str:
    d = home(root, name)
    if not (d / ".git").is_dir():
        return ""
    try:
        return _run(["git", "-C", str(d), "rev-parse", "HEAD"], timeout=30)
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return ""


def _deps_stamp(d: Path) -> str:
    f = d / "package.json"
    return f.read_text() if f.is_file() else ""


def install(root: Path, name: str, at: str = "") -> str:
    """Clone (sparse, shallow) or update the renderer, at `at` (a commit) or the default branch's tip,
    then install its packages and browser when package.json changed. Returns the commit."""
    spec = RENDERERS[name]
    d = home(root, name)
    if at and not SHA.match(at):
        raise ValueError(f"not a commit: {at!r}")
    if not (d / ".git").is_dir():
        if d.exists():
            shutil.rmtree(d)
        d.parent.mkdir(parents=True, exist_ok=True)
        _run(["git", "clone", "-q", "--depth", "1", "--filter=blob:none", "--no-checkout", spec["repo"], str(d)])
        _run(["git", "-C", str(d), "sparse-checkout", "set", "--no-cone", *spec["sparse"]], timeout=60)
        _run(["git", "-C", str(d), "checkout", "-q"])
    before = _deps_stamp(d)
    head = commit(root, name)
    if at and not head.startswith(at):
        _run(["git", "-C", str(d), "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", at])
        _run(["git", "-C", str(d), "checkout", "-q", "--detach", "FETCH_HEAD"])
    elif not at:
        _run(["git", "-C", str(d), "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", "HEAD"])
        _run(["git", "-C", str(d), "checkout", "-q", "--detach", "FETCH_HEAD"])
    stamp = d / ".reel-studio-deps"
    now = _deps_stamp(d)
    if now != before or not stamp.is_file() or stamp.read_text() != now:
        for cmd in spec["install"]:
            _run(cmd, cwd=d, timeout=1800)
        stamp.write_text(now)
    return commit(root, name)


def backends(name: str, platform: Optional[str] = None) -> List[Optional[str]]:
    """The GPU backends to try for this renderer on this OS, best first."""
    plat = platform or sys.platform
    table = RENDERERS[name].get("backends") or {}
    key = "linux" if plat.startswith("linux") else plat
    return list(table.get(key) or [None])


def probe(root: Path, name: str, timeout: float = 90, platform: Optional[str] = None,
          run_once=None) -> Dict[str, Any]:
    """Launch the renderer's own browser the way it renders, once per GPU backend this OS may use,
    and read the WebGL renderer string. Returns the first hardware one (with its `backend`), else the
    last answer with `tried`."""
    once = run_once or _probe_once
    tried, last = [], {"gpu": "", "hardware": False}
    for b in backends(name, platform):
        last = once(root, name, b, timeout)
        tried.append(f"{b or 'default'}: {last.get('gpu') or last.get('error') or 'no WebGL'}"[:160])
        if last.get("hardware"):
            return dict(last, backend=b)
    return dict(last, backend=None, tried=tried)


def _probe_once(root: Path, name: str, backend: Optional[str], timeout: float) -> Dict[str, Any]:
    d = home(root, name)
    f = d / ".reel-studio-probe.mjs"
    f.write_text(RENDERERS[name]["probe"])
    try:
        out = _run(["node", f.name], cwd=d, timeout=timeout, environ=env(name, backend))
        data = json.loads(out.splitlines()[-1])
    except (RuntimeError, OSError, ValueError, IndexError, subprocess.TimeoutExpired) as exc:
        return {"gpu": "", "hardware": False, "error": str(exc)[-300:]}
    gpu = str(data.get("gpu") or "")
    return {"gpu": gpu, "browser": data.get("browser"), "hardware": hardware(gpu)}


def render_command(name: str, film: Path, out: Path, fps: float, size: str, workers: int) -> List[str]:
    vals = {"film": str(film), "out": str(out), "fps": f"{fps:g}", "size": size, "workers": str(workers)}
    return [a.format(**vals) for a in RENDERERS[name]["render"]]


def skills_in(channels: Path) -> List[str]:
    """Renderer names used by channels/*/<skill folder>/SKILL.md (the `name:` in its front matter)."""
    found = []
    for f in sorted(Path(channels).glob("*/*/SKILL.md")):
        text = f.read_text(errors="replace")
        m = re.search(r"^name:\s*['\"]?([A-Za-z0-9_.-]+)", text, re.M) if text.startswith("---") else None
        n = (m.group(1) if m else f.parent.name).lower()
        if n in RENDERERS and n not in found:
            found.append(n)
    return found


def env(name: str = "", backend: Optional[str] = None) -> Dict[str, str]:
    """The renderer's environment: the user's, with the GPU backend the probe picked (and nothing of
    the user's that would pick another or a different browser)."""
    e = dict(os.environ)
    e.pop("PLAYWRIGHT_CHROME", None)
    var = RENDERERS.get(name, {}).get("gpu_env") if name else None
    for v in {r.get("gpu_env") for r in RENDERERS.values()} - {None}:
        e.pop(v, None)
    if var and backend:
        e[var] = backend
    return e
