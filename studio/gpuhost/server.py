"""The GPU render helper's HTTP server and command line (python3 -m studio.gpuhost ...).

  GET  /health                      {"ok", "renderers": {name: {"commit", "gpu", "hardware", ...}}}
  POST /render?renderer=N&fps=30&size=1080x1920&workers=2[&commit=SHA]
                                    body: the film folder as a .tar.gz; answer: the video (video/mp4),
                                    or {"error", "log"} with 400/500

Every request carries X-GPU-Token (the token file ./studio.sh writes, mode 600). It listens on
127.0.0.1 only; Docker Desktop forwards host.docker.internal there. One render at a time. The film is
unpacked into a fresh folder (no absolute paths, no "..", no links) and only the renderer's own fixed
command runs on it, from the helper's checkout of that renderer.

  serve   --port 4031 --root .gpu-render     run the server (./studio.sh up starts it)
  prepare --root .gpu-render --channels channels   install/update the renderers the channels' skills
                                                   need and probe their GPU (one JSON line)
Python 3.8+, standard library only (this runs on the host's own python3)."""
from __future__ import annotations

import argparse
import io
import json
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from studio.gpuhost import renderers

MAX_BODY = 1024 * 1024 * 1024        # 1 GB film folder
MAX_FILES = 20000
RENDER_TIMEOUT = 45 * 60
LOG_LINES = 30


class BadRequest(ValueError):
    pass


def safe_extract(data: bytes, dest: Path) -> None:
    """Unpack a .tar.gz into dest: regular files and folders only, every path inside dest."""
    dest = Path(dest).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        tf = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
    except (tarfile.TarError, OSError) as exc:
        raise BadRequest(f"not a .tar.gz: {exc}") from exc
    with tf:
        members = tf.getmembers()
        if len(members) > MAX_FILES:
            raise BadRequest(f"too many files ({len(members)} > {MAX_FILES})")
        for m in members:
            name = m.name
            while name.startswith("./"):
                name = name[2:]
            if not name or name == ".":
                continue
            if m.name.startswith("/") or ".." in Path(m.name).parts:
                raise BadRequest(f"unsafe path in the film: {m.name}")
            target = (dest / name).resolve()
            if dest != target and dest not in target.parents:
                raise BadRequest(f"unsafe path in the film: {m.name}")
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                total += m.size
                if total > MAX_BODY * 4:
                    raise BadRequest("the film unpacks to more than 4 GB")
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(m)
                with open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
            else:
                raise BadRequest(f"only files and folders are allowed in the film: {m.name}")


def render_params(q: Dict[str, List[str]]) -> Dict[str, Any]:
    one = {k: (v[0] if v else "") for k, v in q.items()}
    name = one.get("renderer", "")
    if name not in renderers.RENDERERS:
        raise BadRequest(f"unknown renderer {name!r}; known: {', '.join(renderers.RENDERERS)}")
    try:
        fps = float(one.get("fps") or 30)
        workers = int(one.get("workers") or 2)
    except ValueError as exc:
        raise BadRequest(f"bad fps/workers: {exc}") from exc
    if not 1 <= fps <= 120 or not 1 <= workers <= 8:
        raise BadRequest("fps must be 1-120 and workers 1-8")
    size = one.get("size") or "1080x1920"
    if not re.match(r"^\d{2,5}x\d{2,5}$", size):
        raise BadRequest("size must look like 1080x1920")
    at = one.get("commit") or ""
    if at and not renderers.SHA.match(at):
        raise BadRequest("commit must be a git commit id")
    return {"renderer": name, "fps": fps, "workers": workers, "size": size, "commit": at}


class Helper:
    def __init__(self, root: Path, token: str, render_fn=None):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.token = token
        self.lock = threading.Lock()
        self.status: Dict[str, Dict[str, Any]] = {}
        self._render_fn = render_fn          # tests: (params, film_dir, out_path) -> log text

    def health(self, reprobe: bool = False) -> Dict[str, Any]:
        out = {}
        for name in renderers.RENDERERS:
            if not (renderers.home(self.root, name) / ".git").is_dir() and not self._render_fn:
                continue
            if reprobe or name not in self.status:
                info = {"commit": renderers.commit(self.root, name)}
                info.update({"gpu": "test", "hardware": True} if self._render_fn else renderers.probe(self.root, name))
                self.status[name] = info
            out[name] = self.status[name]
        return {"ok": True, "renderers": out}

    def render(self, params: Dict[str, Any], body: bytes) -> bytes:
        with self.lock:                                  # one render at a time: they share the GPU
            work = Path(tempfile.mkdtemp(prefix="render-", dir=str(self.root)))
            try:
                film, out = work / "film", work / "video.mp4"
                safe_extract(body, film)
                if self._render_fn:
                    log = self._render_fn(params, film, out)
                else:
                    log = self._run(params, film, out)
                if not out.is_file() or out.stat().st_size == 0:
                    raise RuntimeError("the renderer wrote no video\n" + log)
                return out.read_bytes()
            finally:
                shutil.rmtree(work, ignore_errors=True)

    def _run(self, params: Dict[str, Any], film: Path, out: Path) -> str:
        name = params["renderer"]
        if params["commit"] and not renderers.commit(self.root, name).startswith(params["commit"]):
            renderers.install(self.root, name, params["commit"])   # the agent's version of the toolkit
        cmd = renderers.render_command(name, film, out, params["fps"], params["size"], params["workers"])
        p = subprocess.run(cmd, cwd=str(renderers.home(self.root, name)), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=RENDER_TIMEOUT,
                           env=renderers.env(name, (self.health().get("renderers", {}).get(name) or {}).get("backend")))
        log = "\n".join(l for l in (p.stdout + "\n" + p.stderr).splitlines() if l.strip())
        log = "\n".join(log.splitlines()[-LOG_LINES:])
        if p.returncode != 0:
            raise RuntimeError(f"the renderer exited with {p.returncode}\n{log}")
        return log


def make_handler(helper: Helper):
    class Handler(BaseHTTPRequestHandler):
        server_version = "reel-studio-gpu"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

        def _json(self, data: Any, code: int = 200) -> None:
            body = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            if secrets.compare_digest(self.headers.get("X-GPU-Token") or "", helper.token):
                return True
            self._json({"error": "bad token"}, 403)
            return False

        def do_GET(self) -> None:  # noqa: N802
            if not self._authorized():
                return
            u = urlparse(self.path)
            if u.path == "/health":
                return self._json(helper.health(reprobe="probe" in parse_qs(u.query)))
            return self._json({"error": "not found"}, 404)

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorized():
                return
            u = urlparse(self.path)
            if u.path != "/render":
                return self._json({"error": "not found"}, 404)
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= MAX_BODY:
                    raise BadRequest("send the film folder as a .tar.gz of at most 1 GB")
                params = render_params(parse_qs(u.query))
                body = self.rfile.read(size)
                video = helper.render(params, body)
            except BadRequest as exc:
                return self._json({"error": str(exc)}, 400)
            except Exception as exc:  # noqa: BLE001 - the agent reads this and renders on the CPU
                text = str(exc)
                return self._json({"error": text.splitlines()[0][:300], "log": text[-4000:]}, 500)
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(video)))
            self.end_headers()
            self.wfile.write(video)

    return Handler


def serve(port: int, root: Path, token: str, bind: str = "127.0.0.1") -> None:
    helper = Helper(root, token)
    helper.health()                                     # probe once at start (slow part)
    srv = ThreadingHTTPServer((bind, port), make_handler(helper))
    srv.daemon_threads = True
    print(json.dumps({"listening": f"{bind}:{port}", **helper.health()}), flush=True)
    srv.serve_forever()


def prepare(root: Path, channels: Path) -> Dict[str, Any]:
    """Install/update every renderer the channels' skills need and probe each one's GPU."""
    out: Dict[str, Any] = {"ok": True, "renderers": {}}
    for name in renderers.skills_in(channels):
        miss = renderers.missing(name)
        if miss:
            out["renderers"][name] = {"hardware": False, "error": "missing on this computer: " + ", ".join(miss)}
            continue
        try:
            c = renderers.install(root, name)
        except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
            out["renderers"][name] = {"hardware": False, "error": str(exc)[-300:]}
            continue
        out["renderers"][name] = {"commit": c, **renderers.probe(root, name)}
    out["hardware"] = any(r.get("hardware") for r in out["renderers"].values())
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m studio.gpuhost")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=4031)
    s.add_argument("--bind", default="127.0.0.1")
    s.add_argument("--root", default=".gpu-render")
    s.add_argument("--token-file", default=".gpu-render/token")
    p = sub.add_parser("prepare")
    p.add_argument("--root", default=".gpu-render")
    p.add_argument("--channels", default="channels")
    args = ap.parse_args(argv)
    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    if args.cmd == "prepare":
        print(json.dumps(prepare(root, Path(args.channels))))
        return 0
    token = Path(args.token_file).read_text().strip()
    if len(token) < 16:
        print("error: the token file is empty or too short", file=sys.stderr)
        return 2
    try:
        serve(args.port, root, token, args.bind)
    except OSError as exc:
        print(f"error: port {args.port}: {exc}", file=sys.stderr)
        return 1
    return 0
