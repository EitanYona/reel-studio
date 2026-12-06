"""`video add`: a video someone made themselves, added by hand (owner 2026-12-06).

It becomes a finished story like any made here: one artifact per pipeline step before publish (so
the pipeline sees every step done), the video artifact holds final.mp4, cover.jpg and post.txt, and
the script artifact holds the title and caption. Then it is booked like `post add` (or kept Ready).
A manual story is marked meta.manual, so it never counts toward the channel's daily pace."""
from __future__ import annotations

import json
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from studio import pipeline
from studio.cli_common import CliError

MAX_BYTES = 1024 * 1024 * 1024          # 1 GB, about what the platforms take for a Short or a long video
VIDEO_TYPES = (".mp4", ".mov", ".m4v", ".webm")


def probe(video: Path) -> dict[str, Any]:
    """seconds, width, height and whether it has sound (ffprobe); raises CliError when it isn't a video."""
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
                        "-of", "json", str(video)], capture_output=True, text=True, timeout=120, check=False)
    try:
        data = json.loads(r.stdout or "{}")
    except ValueError:
        data = {}
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    try:
        secs = float((data.get("format") or {}).get("duration"))
    except (TypeError, ValueError):
        secs = 0.0
    if v is None or secs <= 0:
        raise CliError(f"{video.name} is not a video ffprobe can read", "send an MP4 (H.264 and AAC works everywhere)")
    return {"seconds": round(secs, 2), "width": int(v.get("width") or 0), "height": int(v.get("height") or 0),
            "sound": any(s.get("codec_type") == "audio" for s in streams)}


def _mp4(src: Path, tmp: Path) -> Path:
    """final.mp4: an .mp4 as it is; another container is copied into MP4 without re-encoding when it can be."""
    if src.suffix.lower() == ".mp4":
        return src
    dest = tmp / "final.mp4"
    for codec in (["-c", "copy"], ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac"]):
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), *codec, "-movflags", "+faststart", str(dest)],
                           capture_output=True, text=True, timeout=1800, check=False)
        if r.returncode == 0:
            return dest
    raise CliError(f"could not turn {src.name} into an MP4", (r.stderr or "").strip()[-200:])


def _cover(video: Path, at: float, dest: Path) -> bool:
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0.0, at):.2f}", "-i", str(video),
                        "-frames:v", "1", "-q:v", "3", str(dest)], capture_output=True, timeout=120, check=False)
    return r.returncode == 0 and dest.exists()


def warnings_for(info: dict[str, Any], fmt: str | None) -> list[str]:
    """Things worth knowing, never a refusal: a finished video goes out (owner 2026-11-28)."""
    out: list[str] = []
    tall = info["height"] > info["width"]
    if fmt in ("shorts", "series"):
        if not tall:
            out.append(f"it is {info['width']}x{info['height']}, not vertical: Shorts and Reels show it with bars")
        if info["seconds"] > 180:
            out.append(f"it is {info['seconds']:.0f} s: YouTube Shorts take 3 minutes at most, Reels 90 s for reach")
    elif fmt == "long" and tall:
        out.append("it is vertical, and this is the channel's long format")
    if not info["sound"]:
        out.append("it has no sound")
    return out


def add_video(conn, settings: dict[str, Any], channels: dict[str, dict[str, Any]], storage, slug: str, file: Path,
              *, title: str, caption: str = "", fmt: str | None = None, when: str | None = "next",
              by: str = "you", dry_run: bool = False) -> dict[str, Any]:
    """Add `file` to channel `slug` as a finished video. when: None keeps it Ready (no time),
    otherwise "next", "now" or anything `post move --to` takes."""
    from studio import cli_posts, scheduler
    channel = channels.get(slug)
    if channel is None:
        raise CliError(f"unknown channel: {slug}", f"channels: {', '.join(channels) or 'none'}")
    formats = list(channel.get("formats") or [])
    if fmt is None:
        fmt = formats[0] if formats else None
    elif formats and fmt not in formats:
        raise CliError(f"channel {slug} makes {', '.join(formats)}, not {fmt}", "--format " + formats[0])
    view = pipeline.story_channel(channels, {"channel": slug, "format": fmt})
    if view is None:
        raise CliError(f"channel {slug} has no {fmt} format in its config")
    if view.get("planner") == "serial":
        raise CliError("a series channel posts its episodes in order, so a video can't be added to it by hand",
                       "add it to a Shorts or long channel")
    title = (title or "").strip()
    if not title:
        raise CliError("give the video a title (--title)")
    if not file.is_file():
        raise CliError(f"no file at {file}")
    if file.suffix.lower() not in VIDEO_TYPES:
        raise CliError(f"{file.name} is not a video file", "send .mp4, .mov, .m4v or .webm")
    if file.stat().st_size > MAX_BYTES:
        raise CliError(f"{file.name} is {file.stat().st_size / 1e9:.1f} GB; 1 GB at most")
    info = probe(file)
    warns = warnings_for(info, fmt)
    res: dict[str, Any] = {"channel": slug, "format": fmt, "title": title, **info, "warnings": warns}
    if dry_run:
        return {**res, "dry_run": True}

    steps = [e for e in view.get("pipeline") or [] if e["role"] != "publish" and e.get("handler", e["stage"]) != "publish"]
    kinds = [pipeline.artifact_kind(e) for e in steps]
    for k in ("video", "script"):      # the publish step reads these two, whatever the steps are called
        if k not in kinds:
            kinds.insert(0, k)
    kinds = list(dict.fromkeys(kinds))
    meta = {"manual": True, "approved": True, "added_by": by}
    script = {"title": title, "caption": caption.strip(), "hashtags": [], "lines": [], "manual": True}
    now = datetime.now(UTC)
    from studio.orchestrator import sync_channels
    sync_channels(conn, {slug: channel})      # a channel new since the last tick has no row yet (stories FK)
    with tempfile.TemporaryDirectory(prefix="studio-manual-") as tmpd:
        tmp = Path(tmpd)
        video = _mp4(file, tmp)
        (tmp / "script.json").write_text(json.dumps(script, ensure_ascii=False))
        (tmp / "post.txt").write_text(caption.strip())
        has_cover = _cover(video, min(1.0, info["seconds"] / 2), tmp / "cover.jpg")
        with conn.transaction():
            sid = conn.execute("insert into stories (channel, topic, status, stage, note, format, meta, source)"
                               " values (%s, %s, 'done', 'done', 'added by hand', %s, %s, 'user') returning id",
                               (slug, title, fmt, Jsonb(meta))).fetchone()["id"]
            n = len(kinds)
            for i, kind in enumerate(kinds):      # in pipeline order, each a second newer than the one before
                prefix = f"stories/{sid}/{kind}/1/"
                files: dict[str, Path] = {}
                ameta: dict[str, Any] = {"manual": True, "passed": True}
                if kind == "script":
                    files["script.json"] = tmp / "script.json"
                if kind == "video":
                    files.update({"final.mp4": video, "post.txt": tmp / "post.txt"})
                    if has_cover:
                        files["cover.jpg"] = tmp / "cover.jpg"
                    ameta.update(seconds=info["seconds"], width=info["width"], height=info["height"])
                for name, path in files.items():
                    storage.put(prefix + name, path)
                conn.execute("insert into artifacts (story_id, kind, key_prefix, files, meta, created_at)"
                             " values (%s, %s, %s, %s, %s, %s)",
                             (sid, kind, prefix, Jsonb(list(files)), Jsonb(ameta), now - timedelta(seconds=n - i)))
    res["story"] = sid
    if when is None:
        res["post"] = None
        return res
    try:
        booked = cli_posts.add_post(conn, settings, channels, str(sid), when, by=by)
    except (scheduler.SchedulerError, CliError) as e:
        res["post"] = None
        hint = getattr(e, "hint", "")
        res["warnings"].append(f"kept as Ready, not booked: {e}" + (f" ({hint})" if hint else ""))
        return res
    return {**res, "post": booked.get("post"), "local": booked.get("local"), "change": booked.get("change"),
            "warnings": warns + list(booked.get("warnings") or [])}
