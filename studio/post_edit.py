"""A post's own platforms and per-platform settings, its preview, and duplicating it
(`post platforms`, `post settings`, `post preview`, `post duplicate`; owner note 2026-12-06:
everything the calendar does is a command Claude can run).

The overrides live in post.json next to the video (like captions.json):
  {"platforms": ["youtube", "tiktok"] | null, "settings": {"youtube": {"title": ..., "privacy": ...}}}
The publish stage reads it (stages._with_post): it keeps only those platforms and turns the plain
settings here into each publisher's own keys (provider_settings)."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from studio.cli_common import CliError

PLATFORMS = ("youtube", "instagram", "facebook", "tiktok")
YT_PRIVACY = ("public", "unlisted", "private")
TT_PRIVACY = {"everyone": "PUBLIC_TO_EVERYONE", "friends": "MUTUAL_FOLLOW_FRIENDS",
              "followers": "FOLLOWER_OF_CREATOR", "only-me": "SELF_ONLY"}
# what `post settings` takes, per platform
FIELDS = {"youtube": ("title", "privacy", "tags", "made_for_kids"),
          "tiktok": ("privacy", "comments", "duet", "stitch"),
          "facebook": ("title",), "instagram": ()}


def _art(conn, row: dict[str, Any]) -> dict[str, Any]:
    from studio.cli_posts import video_artifact
    return video_artifact(conn, row["story_id"])


def read(conn, storage, row: dict[str, Any]) -> dict[str, Any]:
    from studio.cli_posts import _local
    art = _art(conn, row)
    data: dict[str, Any] = {}
    if "post.json" in (art.get("files") or []):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                data = json.loads(_local(storage, art["key_prefix"] + "post.json", Path(tmp)).read_text())
            except (OSError, ValueError):
                data = {}
    if not isinstance(data, dict):
        data = {}
    return {"platforms": data.get("platforms"), "settings": data.get("settings") or {}}


def write(conn, storage, row: dict[str, Any], data: dict[str, Any]) -> None:
    from studio.cli_posts import _set_files
    art = _art(conn, row)
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "post.json"
        f.write_text(json.dumps(data, ensure_ascii=False))
        storage.put(art["key_prefix"] + "post.json", f)
    _set_files(conn, art, "post.json")


def _need_ours(conn, row: dict[str, Any]) -> None:
    """Ours, or handed but not live yet (studio/release.py): the change is then sent to the platforms."""
    from studio import release
    release.need_open(conn, row)


def channel_platforms(conf: dict[str, Any]) -> list[str]:
    return [str(p.get("platform") or "").lower() for p in conf.get("platforms") or [] if isinstance(p, dict)]


def set_platforms(conn, storage, row: dict[str, Any], conf: dict[str, Any], *, add: list[str] | None = None,
                  remove: list[str] | None = None, only: list[str] | None = None) -> dict[str, Any]:
    """Which of the channel's platforms this post goes to. `only` replaces the list; `add`/`remove` change it."""
    _need_ours(conn, row)
    have = channel_platforms(conf)
    data = read(conn, storage, row)
    cur = list(data["platforms"]) if data["platforms"] is not None else list(have)
    for p in (only or []) + (add or []):
        if p not in have:
            raise CliError(f"channel {row['channel']} doesn't post to {p}", f"it posts to: {', '.join(have) or 'nothing'}")
        if row["status"] == "handed" and p not in cur:
            raise CliError(f"post #{row['id']} was already uploaded, so {p} can't be added now",
                           "after the upload a platform can only be taken off; duplicate the post to send it there too")
    if only is not None:
        cur = [p for p in have if p in only]
    for p in add or []:
        if p not in cur:
            cur.append(p)
    cur = [p for p in cur if p not in (remove or [])]
    if not cur:
        raise CliError("a post has to go somewhere", "to drop it: ./studio.sh post delete " + str(row["id"]))
    data["platforms"] = None if sorted(cur) == sorted(have) else [p for p in have if p in cur]
    write(conn, storage, row, data)
    return {"platforms": data["platforms"] or have, "own": data["platforms"] is not None}


def _onoff(v: str | None, name: str) -> bool | None:
    if v is None:
        return None
    t = str(v).strip().lower()
    if t in ("on", "yes", "true", "1"):
        return True
    if t in ("off", "no", "false", "0"):
        return False
    raise CliError(f"--{name} takes on or off, not {v!r}")


def set_settings(conn, storage, row: dict[str, Any], platform: str, values: dict[str, Any],
                 clear: bool = False) -> dict[str, Any]:
    """Plain per-platform settings (FIELDS). None leaves a field; "" removes it; clear drops them all."""
    _need_ours(conn, row)
    if platform not in FIELDS:
        raise CliError(f"unknown platform {platform}", "youtube, tiktok, facebook or instagram")
    data = read(conn, storage, row)
    cur = {} if clear else dict(data["settings"].get(platform) or {})
    for k, v in values.items():
        if v is None:
            continue
        if k not in FIELDS[platform]:
            raise CliError(f"{platform} has no setting {k.replace('_', '-')}",
                           f"{platform} takes: {', '.join(f.replace('_', '-') for f in FIELDS[platform]) or 'none yet'}")
        if v == "":
            cur.pop(k, None)
            continue
        if k == "title":
            v = str(v).strip()
            if len(v) > (100 if platform == "youtube" else 255):
                raise CliError(f"a {platform} title can be at most {100 if platform == 'youtube' else 255} characters")
        elif k == "privacy" and platform == "youtube":
            if v not in YT_PRIVACY:
                raise CliError(f"YouTube privacy is one of {', '.join(YT_PRIVACY)}")
        elif k == "privacy" and platform == "tiktok":
            if v not in TT_PRIVACY:
                raise CliError(f"TikTok privacy is one of {', '.join(TT_PRIVACY)}")
        elif k == "tags":
            v = [t.strip() for t in str(v).split(",") if t.strip()]
            if len(",".join(v)) > 500:
                raise CliError("YouTube tags can be at most 500 characters together")
        else:
            v = _onoff(v, k.replace("_", "-"))
        cur[k] = v
    data["settings"] = {**data["settings"], platform: cur}
    if not cur:
        data["settings"].pop(platform, None)
    write(conn, storage, row, data)
    return {"platform": platform, "settings": cur}


def provider_settings(platform: str, plain: dict[str, Any], provider: str) -> dict[str, Any]:
    """The plain settings in each publisher's own keys (Postiz's API, or our Direct Connect)."""
    s: dict[str, Any] = {}
    postiz = "postiz" in provider.lower()
    if platform == "youtube":
        if plain.get("title"):
            s["title"] = plain["title"]
        if plain.get("privacy"):
            s["type" if postiz else "privacy"] = plain["privacy"]
        if plain.get("tags"):
            s["tags"] = [{"value": t, "label": t} for t in plain["tags"]] if postiz else list(plain["tags"])
        if plain.get("made_for_kids") is not None:
            s["selfDeclaredMadeForKids" if postiz else "made_for_kids"] = (
                ("yes" if plain["made_for_kids"] else "no") if postiz else bool(plain["made_for_kids"]))
    elif platform == "tiktok":
        if plain.get("privacy"):
            s["privacy_level"] = TT_PRIVACY[plain["privacy"]]
        for k in ("comments", "duet", "stitch"):
            if plain.get(k) is not None:
                if postiz:
                    s["comment" if k == "comments" else k] = bool(plain[k])
                else:
                    s["disable_comment" if k == "comments" else f"disable_{k}"] = not plain[k]
    elif platform == "facebook" and plain.get("title") and not postiz:
        s["title"] = plain["title"]
    return s


def apply(platforms: list[dict[str, Any]], data: dict[str, Any], provider: str) -> list[dict[str, Any]]:
    """channel.yaml publish.platforms narrowed to the post's own list, with its settings merged in."""
    keep = data.get("platforms")
    out = []
    for p in platforms:
        name = str(p.get("platform") or "").lower()
        if keep is not None and name not in keep:
            continue
        extra = provider_settings(name, (data.get("settings") or {}).get(name) or {}, provider)
        out.append({**p, "settings": {**(p.get("settings") or {}), **extra}} if extra else p)
    return out


def preview(conn, storage, row: dict[str, Any], conf: dict[str, Any], title: str | None,
            platform: str | None = None) -> dict[str, Any]:
    """What each platform will get: title, caption, settings, cover, time."""
    from studio.cli_posts import captions
    caps = captions(conn, storage, row)
    data = read(conn, storage, row)
    plats = data["platforms"] if data["platforms"] is not None else channel_platforms(conf)
    if platform:
        if platform not in plats:
            raise CliError(f"post #{row['id']} doesn't go to {platform}", f"it goes to: {', '.join(plats)}")
        plats = [platform]
    art = _art(conn, row)
    cover = (art.get("meta") or {}).get("cover") or ("cover.jpg" if "cover.jpg" in (art.get("files") or []) else None)
    out = []
    for p in plats:
        plain = (data["settings"].get(p) or {})
        out.append({"platform": p, "title": plain.get("title") or (title if p in ("youtube", "facebook") else None),
                    "caption": caps["platforms"].get(p) or caps["text"], "own_caption": p in caps["platforms"],
                    "settings": plain})
    return {"post": row["id"], "video": art["key_prefix"] + "final.mp4", "cover": cover, "platforms": out}


def duplicate(conn, storage, row: dict[str, Any]) -> int:
    """A new finished story with copies of this post's files (not its publish result); the caller books it."""
    from psycopg.types.json import Jsonb
    from studio import scheduler
    story = scheduler.get_story(conn, row["story_id"])
    meta = {k: v for k, v in (story.get("meta") or {}).items() if k not in ("preview", "approved", "stopped")}
    meta["duplicate_of"] = story["id"]
    if (story.get("meta") or {}).get("approved"):
        meta["approved"] = True
    arts = [dict(a) for a in conn.execute("select * from artifacts where story_id = %s and not coalesce((meta ? 'posted'), false)"
                                          " order by id", (story["id"],))]
    with conn.transaction():
        new = conn.execute("insert into stories (channel, topic, status, stage, note, format, meta, source)"
                           " values (%s, %s, 'done', null, %s, %s, %s, %s) returning id",
                           (story["channel"], story["topic"], f"copy of story {story['id']}", story.get("format"),
                            Jsonb(meta), story.get("source") or "user")).fetchone()["id"]
        with tempfile.TemporaryDirectory() as tmp:
            for a in arts:
                prefix = f"stories/{new}/{a['kind']}/1/"
                for name in a.get("files") or []:
                    local = Path(tmp) / f"{a['id']}-{name.replace('/', '_')}"
                    storage.get(a["key_prefix"] + name, local)
                    storage.put(prefix + name, local)
                conn.execute("insert into artifacts (story_id, kind, key_prefix, files, meta) values (%s, %s, %s, %s, %s)",
                             (new, a["kind"], prefix, Jsonb(a.get("files") or []), Jsonb(a.get("meta") or {})))
    return new
