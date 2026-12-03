"""`gpu-render`: send a film folder to the host's GPU render helper and get the video back.

  gpu-render check                       is a hardware GPU reachable? (JSON; exit 0 yes, 1 no)
  gpu-render RENDERER FILM_DIR [--fps 30] [--size 1080x1920] [--workers 2] [--out FILE] [--repo DIR]

The second form takes the same options as the renderer itself (lemo-opuscar: core/render/video.mjs)
and writes the same silent video to --out (default FILM_DIR/out/video.mp4). --repo is the agent's
own checkout of the renderer: its commit is sent so the helper draws with the same toolkit version.
GPU_RENDER_URL and GPU_RENDER_TOKEN come from the agent worker's environment (./studio.sh up sets
them when the helper on the host has a GPU). Exit 3 = no helper here: render on the CPU instead."""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

SKIP = {"out", "node_modules", ".git", "__pycache__"}


def _conf() -> Optional[tuple]:
    url, token = os.environ.get("GPU_RENDER_URL", "").rstrip("/"), os.environ.get("GPU_RENDER_TOKEN", "")
    return (url, token) if url and token else None


def health(timeout: float = 5) -> Optional[Dict[str, Any]]:
    conf = _conf()
    if not conf:
        return None
    req = urllib.request.Request(conf[0] + "/health", headers={"X-GPU-Token": conf[1]})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except (urllib.error.URLError, OSError, ValueError):
        return None


def available(renderer: str, timeout: float = 5) -> bool:
    """Can `renderer` be drawn on a hardware GPU through the helper right now?"""
    h = health(timeout)
    info = ((h or {}).get("renderers") or {}).get(renderer) or {}
    return bool(info.get("hardware"))


def pack(film: Path) -> bytes:
    """The film folder as .tar.gz, without its output, packages and git data."""
    buf = io.BytesIO()
    film = Path(film)
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=3) as tf:
        for p in sorted(film.rglob("*")):
            rel = p.relative_to(film)
            if rel.parts[0] in SKIP or p.is_symlink():
                continue
            if p.is_file():
                tf.add(str(p), arcname=str(rel), recursive=False)
    return buf.getvalue()


def repo_commit(repo: Optional[str]) -> str:
    if not repo:
        return ""
    try:
        p = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return p.stdout.strip() if p.returncode == 0 else ""


def render(renderer: str, film: Path, out: Path, fps: float = 30, size: str = "1080x1920", workers: int = 2,
           repo: Optional[str] = None, timeout: float = 50 * 60) -> None:
    conf = _conf()
    if not conf:
        raise LookupError("no GPU helper here (GPU_RENDER_URL is not set): render on the CPU")
    q = {"renderer": renderer, "fps": f"{fps:g}", "size": size, "workers": str(workers)}
    c = repo_commit(repo)
    if c:
        q["commit"] = c
    body = pack(film)
    req = urllib.request.Request(conf[0] + "/render?" + urllib.parse.urlencode(q), data=body, method="POST",
                                 headers={"X-GPU-Token": conf[1], "Content-Type": "application/gzip"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
    except urllib.error.HTTPError as exc:
        try:
            err = json.loads(exc.read() or b"{}")
        except ValueError:
            err = {}
        raise RuntimeError(f"GPU render failed: {err.get('error') or exc}\n{err.get('log', '')}".strip()) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(f"GPU helper unreachable: {exc}") from exc
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["check"]:
        h = health()
        ok = any(r.get("hardware") for r in ((h or {}).get("renderers") or {}).values())
        print(json.dumps({"ok": ok, "helper": h} if h else {"ok": False, "error": "no GPU helper reachable"}))
        return 0 if ok else 1
    ap = argparse.ArgumentParser(prog="gpu-render", description=__doc__.split("\n\n")[0])
    ap.add_argument("renderer")
    ap.add_argument("film")
    ap.add_argument("--fps", type=float, default=30)
    ap.add_argument("--size", default="1080x1920")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--out")
    ap.add_argument("--repo", help="your checkout of the renderer (its commit is used on the host)")
    a = ap.parse_args(argv)
    film = Path(a.film)
    if not film.is_dir():
        print(f"gpu-render: no folder {film}", file=sys.stderr)
        return 2
    out = Path(a.out) if a.out else film / "out" / "video.mp4"
    try:
        render(a.renderer, film, out, a.fps, a.size, a.workers, a.repo)
    except LookupError as exc:
        print(f"gpu-render: {exc}", file=sys.stderr)
        return 3
    except RuntimeError as exc:
        print(f"gpu-render: {exc}\n(render it here on the CPU instead)", file=sys.stderr)
        return 1
    print(f"gpu-render: wrote {out} ({out.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
