"""Analytics: how every posted video and every connected account is doing.

Read only from the accounts reel-studio posts to itself (studio/connect, the `accounts` table), with
the access those accounts were given at sign-in. Read every hour; the latest reading of each day is kept: `account_stats` per account and
`target_stats` per live post target (migration 012). What an account's access can't read yet is
written down in raw.missing, so the page can say "reconnect to see this" instead of showing a zero.

collect() reads the platforms; maybe_collect() runs it about once an hour from the orchestrator.
overview() and post_stats() are what the dashboard and `studio analytics show` print.
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)

LOOKBACK_DAYS = 120          # posts older than this are no longer read
EVERY_MINUTES = 59           # maybe_collect: a new run once the last one is this old (ticks are 60 s)
YT_API = "https://www.googleapis.com/youtube/v3"
YTA_API = "https://youtubeanalytics.googleapis.com/v2/reports"
YTA_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"
DEEP_PER_RUN = 60            # YouTube drop-off, sources and countries: read once a day per video, this many a run

# What each platform needs beyond the scopes reel-studio asks for today, and what it unlocks.
NEEDS = {
    "youtube": (YTA_SCOPE, "average % watched, subscribers gained, drop-off, traffic sources and countries"),
    "instagram": ("instagram_manage_insights", "views, reach, saves, shares and watch time"),
    "facebook": ("read_insights", "views, reach, shares, watch time and drop-off"),
    "tiktok": ("video.list", "views, likes, comments, shares and followers"),
}
TT_API = "https://open.tiktokapis.com/v2"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _int(v: Any) -> int | None:
    try:
        return None if v is None else int(v)
    except (TypeError, ValueError):
        return None


# ---------- reading the platforms ----------

def _get(http, url: str, params: dict[str, Any], headers: dict[str, str] | None = None) -> dict[str, Any]:
    from studio.connect import AccountExpired, TargetError
    r = http.get(url, params=params, headers=headers or {})
    if r.status_code == 401:
        raise AccountExpired(r.text[:300])
    if r.status_code >= 400:
        try:
            err = r.json().get("error")
            msg = err.get("message") if isinstance(err, dict) else str(err)
            if isinstance(err, dict) and err.get("code") == 190:
                raise AccountExpired(msg)
        except ValueError:
            msg = r.text[:300]
        raise TargetError(f"{r.status_code}: {msg}")
    return r.json() if r.content else {}


def _youtube(http, acc, secret, targets) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    h = {"Authorization": f"Bearer {secret['access_token']}"}
    ch = _get(http, f"{YT_API}/channels", {"part": "statistics", "id": acc["remote_id"]}, h)
    st = ((ch.get("items") or [{}])[0]).get("statistics", {})
    account = {"followers": _int(st.get("subscriberCount")), "views": _int(st.get("viewCount")),
               "videos": _int(st.get("videoCount")), "raw": {"statistics": st}}
    out: dict[int, dict[str, Any]] = {}
    by_vid = {t["remote_id"]: t["id"] for t in targets}
    ids = list(by_vid)
    for i in range(0, len(ids), 50):
        res = _get(http, f"{YT_API}/videos", {"part": "statistics", "id": ",".join(ids[i:i + 50])}, h)
        for item in res.get("items", []):
            s = item.get("statistics", {})
            out[by_vid[item["id"]]] = {"views": _int(s.get("viewCount")), "likes": _int(s.get("likeCount")),
                                       "comments": _int(s.get("commentCount")), "raw": {"statistics": s}}
    if YTA_SCOPE in (acc.get("scopes") or []) and out:
        try:
            _yt_analytics(http, h, [t for t in targets if t["id"] in out], out)
        except Exception as e:  # noqa: BLE001 - the basic numbers still count
            account["raw"]["analytics_error"] = str(e)[:300]
    return account, out


def _yta(http, h: dict[str, str], **params: Any) -> list[dict[str, Any]]:
    r = _get(http, YTA_API, {"ids": "channel==MINE", "endDate": _now().date().isoformat(), **params}, h)
    cols = [c["name"] for c in r.get("columnHeaders") or []]
    return [dict(zip(cols, row)) for row in r.get("rows") or []]


def _start(t: dict[str, Any]) -> str:
    p = t.get("posted")
    return (p.date() if isinstance(p, datetime) else p or _now().date() - timedelta(days=LOOKBACK_DAYS)).isoformat()


def _yt_analytics(http, h: dict[str, str], targets: list[dict[str, Any]], out: dict[int, dict[str, Any]]) -> None:
    """YouTube Analytics (yt-analytics.readonly). Every run: average % watched, average seconds, subscribers
    gained and minutes watched for all videos in one report. Once a day per video (kept in raw.deep and carried
    over between runs): drop-off curve, traffic sources, top countries and age groups. YouTube's numbers here
    run two to three days behind the view counter."""
    by_vid = {t["remote_id"]: t for t in targets}
    ids = list(by_vid)
    start = min(_start(t) for t in targets)
    for i in range(0, len(ids), 200):
        rows = _yta(http, h, startDate=start, dimensions="video", filters="video==" + ",".join(ids[i:i + 200]),
                    metrics="views,averageViewPercentage,averageViewDuration,subscribersGained,estimatedMinutesWatched",
                    sort="-views", maxResults=200)
        for r in rows:
            t = by_vid.get(r.get("video"))
            if t:
                out[t["id"]]["raw"]["watch"] = {
                    "avg_pct": r.get("averageViewPercentage"), "avg_secs": _int(r.get("averageViewDuration")),
                    "subs_gained": _int(r.get("subscribersGained")), "minutes": _int(r.get("estimatedMinutesWatched"))}
    today = _now().date().isoformat()
    fresh = 0
    for t in targets:
        old = (t.get("today") or {}).get("deep")
        if old and old.get("day") == today:
            out[t["id"]]["raw"]["deep"] = old
            continue
        if fresh >= DEEP_PER_RUN:
            if old:
                out[t["id"]]["raw"]["deep"] = old
            continue
        fresh += 1
        f, st = f"video=={t['remote_id']}", _start(t)
        deep: dict[str, Any] = {"day": today}
        reports = {
            "retention": dict(dimensions="elapsedVideoTimeRatio", metrics="audienceWatchRatio"),
            "sources": dict(dimensions="insightTrafficSourceType", metrics="views", sort="-views"),
            "countries": dict(dimensions="country", metrics="views", sort="-views", maxResults=5),
            "ages": dict(dimensions="ageGroup", metrics="viewerPercentage", sort="ageGroup"),
        }
        for key, q in reports.items():
            try:
                rows = _yta(http, h, startDate=st, filters=f, **q)
            except Exception as e:  # noqa: BLE001 - one report's trouble leaves the others
                deep.setdefault("errors", {})[key] = str(e)[:200]
                continue
            dim, met = q["dimensions"], q["metrics"]
            deep[key] = [[r.get(dim), round(r[met], 4) if isinstance(r.get(met), float) else r.get(met)] for r in rows]
        out[t["id"]]["raw"]["deep"] = deep


def _instagram(http, acc, secret, targets) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    from studio.connect.meta import GRAPH
    tok = secret["access_token"]
    me = _get(http, f"{GRAPH}/{acc['remote_id']}", {"fields": "followers_count,media_count", "access_token": tok})
    account = {"followers": _int(me.get("followers_count")), "videos": _int(me.get("media_count")), "raw": me}
    insights = NEEDS["instagram"][0] in (acc.get("scopes") or [])
    learned: dict[str, list[str]] = {}
    out: dict[int, dict[str, Any]] = {}
    for t in targets:
        try:
            m = _get(http, f"{GRAPH}/{t['remote_id']}", {"fields": "like_count,comments_count", "access_token": tok})
        except Exception as e:  # noqa: BLE001 - one deleted post must not stop the rest
            out[t["id"]] = {"raw": {"error": str(e)[:300]}}
            continue
        row = {"likes": _int(m.get("like_count")), "comments": _int(m.get("comments_count")), "raw": {"media": m}}
        if insights:
            try:
                vals = _metrics(http, f"{GRAPH}/{t['remote_id']}/insights", tok,
                                ["views", "reach", "saved", "shares", "ig_reels_avg_watch_time",
                                 "ig_reels_video_view_total_time"], learned)
                row.update(views=_int(vals.get("views")), reach=_int(vals.get("reach")),
                           saves=_int(vals.get("saved")), shares=_int(vals.get("shares")))
                row["raw"]["insights"] = vals
                if vals.get("ig_reels_avg_watch_time") is not None:   # milliseconds
                    row["raw"]["watch"] = {"avg_secs": round(vals["ig_reels_avg_watch_time"] / 1000, 1),
                                           "minutes": _int((vals.get("ig_reels_video_view_total_time") or 0) / 60000)}
            except Exception as e:  # noqa: BLE001
                row["raw"]["insights_error"] = str(e)[:300]
        out[t["id"]] = row
    return account, out


def _facebook(http, acc, secret, targets) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    from studio.connect.meta import GRAPH
    tok, page = secret["access_token"], secret.get("page_id") or acc["remote_id"]
    me = _get(http, f"{GRAPH}/{page}", {"fields": "followers_count,fan_count", "access_token": tok})
    account = {"followers": _int(me.get("followers_count") or me.get("fan_count")), "raw": me}
    insights = NEEDS["facebook"][0] in (acc.get("scopes") or [])
    learned: dict[str, list[str]] = {}
    out: dict[int, dict[str, Any]] = {}
    for t in targets:
        try:
            v = _get(http, f"{GRAPH}/{t['remote_id']}",
                     {"fields": "likes.summary(true).limit(0),comments.summary(true).limit(0)", "access_token": tok})
        except Exception as e:  # noqa: BLE001
            out[t["id"]] = {"raw": {"error": str(e)[:300]}}
            continue
        row = {"likes": _int(((v.get("likes") or {}).get("summary") or {}).get("total_count")),
               "comments": _int(((v.get("comments") or {}).get("summary") or {}).get("total_count")),
               "raw": {"video": v}}
        if insights:
            try:
                vals = _metrics(http, f"{GRAPH}/{t['remote_id']}/video_insights", tok,
                                ["blue_reels_play_count", "fb_reels_total_plays", "total_video_views",
                                 "post_impressions_unique", "total_video_impressions_unique",
                                 "post_video_avg_time_watched", "total_video_avg_time_watched",
                                 "post_video_view_time", "post_video_followers", "post_video_social_actions",
                                 "post_video_retention_graph", "total_video_retention_graph"], learned)
                social = vals.get("post_video_social_actions") or {}
                row.update(views=_int(_first(vals, "blue_reels_play_count", "fb_reels_total_plays", "total_video_views")),
                           reach=_int(_first(vals, "post_impressions_unique", "total_video_impressions_unique")),
                           shares=_int(social.get("SHARE")) if isinstance(social, dict) else None)
                graph = _first(vals, "post_video_retention_graph", "total_video_retention_graph")
                row["raw"]["insights"] = {k: v for k, v in vals.items() if not k.endswith("retention_graph")}
                avg = _first(vals, "post_video_avg_time_watched", "total_video_avg_time_watched")
                if avg is not None or vals.get("post_video_followers") is not None:
                    row["raw"]["watch"] = {"avg_secs": round(avg / 1000, 1) if avg is not None else None,
                                           "subs_gained": _int(vals.get("post_video_followers")),
                                           "minutes": _int((vals.get("post_video_view_time") or 0) / 60000) or None}
                curve = _curve(graph)
                if curve:
                    row["raw"]["deep"] = {"day": _now().date().isoformat(), "retention": curve}
            except Exception as e:  # noqa: BLE001
                row["raw"]["insights_error"] = str(e)[:300]
        out[t["id"]] = row
    return account, out


def _first(vals: dict[str, Any], *keys: str) -> Any:
    return next((vals[k] for k in keys if vals.get(k) is not None), None)


def _curve(graph: Any) -> list[list[float]] | None:
    """Facebook's retention graph ({"0": 1.0, ..., "40": 0.2}, share still watching at each 1/40 of the
    video) as [[ratio, share], ...] like YouTube's."""
    if isinstance(graph, dict) and graph:
        pts = sorted((int(k), float(v)) for k, v in graph.items() if str(k).isdigit() and v is not None)
        last = max(k for k, _ in pts) or 1
        return [[round(k / last, 4), round(v, 4)] for k, v in pts]
    return None


def _metrics(http, url: str, tok: str, names: list[str], learned: dict[str, list[str]]) -> dict[str, Any]:
    """Meta insights in one call. If Meta refuses the set (a metric this media type or API version doesn't
    have), each metric on its own once, and the ones it accepted go in `learned` for the account's other
    videos in this run, so a refused metric costs extra calls on the first video only."""
    def ask(ms: list[str]) -> dict[str, Any]:
        ins = _get(http, url, {"metric": ",".join(ms), "access_token": tok})
        return {d["name"]: (d.get("values") or [{}])[0].get("value") for d in ins.get("data", [])}
    key = ",".join(names)
    try:
        return ask(learned.get(key) or names)
    except Exception:  # noqa: BLE001
        out: dict[str, Any] = {}
        ok, errors = [], []
        for m in names:
            try:
                out.update(ask([m]))
                ok.append(m)
            except Exception as e:  # noqa: BLE001
                errors.append(str(e))
        if not out:
            raise RuntimeError(errors[0] if errors else "no insights")
        learned[key] = ok
        return out


_TT_VIDEO = __import__("re").compile(r"/video/(\d+)")


def _tiktok(http, acc, secret, targets) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """TikTok Display API: followers (user.info.stats) and each video's views, likes, comments and shares
    (video.list). Videos are found by the id in the post's TikTok address."""
    tok = secret["access_token"]
    h = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8"}
    scopes = acc.get("scopes") or []

    def call(method: str, path: str, **kw: Any) -> dict[str, Any]:
        from studio.connect import AccountExpired, TargetError
        r = http.request(method, f"{TT_API}{path}", headers=h, **kw)
        try:
            body = r.json()
        except ValueError:
            raise TargetError(f"TikTok {path}: {r.status_code}") from None
        e = body.get("error") or {}
        code = e.get("code", "ok") if isinstance(e, dict) else "ok"
        if r.status_code == 401 or code == "access_token_invalid":
            raise AccountExpired(e.get("message", "") if isinstance(e, dict) else "")
        if r.status_code >= 400 or code != "ok":
            raise TargetError(f"TikTok {path}: {code}: {e.get('message', '') if isinstance(e, dict) else ''}")
        return body.get("data") or {}

    account: dict[str, Any] = {"raw": {}}
    if "user.info.stats" in scopes:
        u = call("GET", "/user/info/", params={"fields": "follower_count,likes_count,video_count"}).get("user") or {}
        account.update(followers=_int(u.get("follower_count")), videos=_int(u.get("video_count")), raw={"user": u})
    out: dict[int, dict[str, Any]] = {}
    if "video.list" not in scopes:
        return account, out
    by_vid: dict[str, int] = {}
    for t in targets:
        m = _TT_VIDEO.search(t.get("url") or "")
        if m:
            by_vid[m.group(1)] = t["id"]
    ids = list(by_vid)
    for i in range(0, len(ids), 20):
        d = call("POST", "/video/query/", params={"fields": "id,view_count,like_count,comment_count,share_count,duration"},
                 json={"filters": {"video_ids": ids[i:i + 20]}})
        for v in d.get("videos") or []:
            tid = by_vid.get(str(v.get("id")))
            if tid:
                out[tid] = {"views": _int(v.get("view_count")), "likes": _int(v.get("like_count")),
                            "comments": _int(v.get("comment_count")), "shares": _int(v.get("share_count")),
                            "raw": {"video": v}}
    return account, out


READERS = {"youtube": _youtube, "instagram": _instagram, "facebook": _facebook, "tiktok": _tiktok}


def missing(acc: dict[str, Any]) -> dict[str, str] | None:
    """What this account's access can't read yet: {scope, unlocks}, or None."""
    need = NEEDS.get(acc["platform"])
    if need and need[0] not in (acc.get("scopes") or []):
        # ready: the sign-in asks for it now, so reconnecting unlocks it (Meta/TikTok: analytics access on)
        from studio.connect import APP_OF, analytics_on
        return {"scope": need[0].rsplit("/", 1)[-1], "unlocks": need[1],
                "ready": analytics_on(APP_OF.get(acc["platform"], acc["platform"]))}
    return None


def collect(conn: psycopg.Connection, store=None, http=None, env: dict[str, str] | None = None,
            account: int | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Read every connected account (or one) and its live posts; save today's reading.
    Returns {accounts: [{id, platform, handle, ok, posts, error?, missing?}], posts}."""
    from studio.connect import AccountExpired, http_client
    from studio.connect import accounts as A
    from studio.connect.store import TokenStore
    now = now or _now()
    day = now.date()
    store = store or TokenStore()
    own_http = http is None
    http = http or http_client()
    run = conn.execute("insert into analytics_runs default values returning id").fetchone()["id"]
    where = "status = 'connected'" + (" and id = %s" if account else "")
    accs = conn.execute(f"select * from accounts where {where} order by id",
                        (account,) if account else ()).fetchall()
    report, total = [], 0
    try:
        for acc in accs:
            item: dict[str, Any] = {"id": acc["id"], "platform": acc["platform"], "handle": acc["handle"]}
            gap = missing(acc)
            if gap:
                item["missing"] = gap
            reader = READERS.get(acc["platform"])
            if reader is None:
                item.update(ok=False, posts=0, error=f"{acc['platform']} needs {gap['scope']}" if gap else "no reader")
                conn.execute("insert into account_stats (account_id, day, raw) values (%s, %s, %s)"
                             " on conflict (account_id, day) do update set raw = excluded.raw, taken = now()",
                             (acc["id"], day, Jsonb({"missing": gap})))
                report.append(item)
                continue
            targets = conn.execute(
                "select t.id, t.remote_id, t.url, coalesce(p.posted_at, p.slot_at, t.updated_at) as posted, s.raw as today"
                " from post_targets t join posts p on p.id = t.post_id"
                " left join target_stats s on s.target_id = t.id and s.day = %s"
                " where t.account_id = %s and t.status = 'live' and t.remote_id is not null"
                " and coalesce(p.posted_at, p.slot_at, t.updated_at) >= %s",
                (day, acc["id"], now - timedelta(days=LOOKBACK_DAYS))).fetchall()
            try:
                secret = A.fresh_secret(conn, store, http, acc, env, now)
                a, per = reader(http, acc, secret, targets)
            except AccountExpired as e:
                item.update(ok=False, posts=0, error=f"sign in again: {e}")
                report.append(item)
                continue
            except Exception as e:  # noqa: BLE001 - one account's trouble must not stop the others
                log.warning("analytics: account %s: %s", acc["id"], e)
                item.update(ok=False, posts=0, error=str(e)[:300])
                report.append(item)
                continue
            raw = dict(a.get("raw") or {})
            if gap:
                raw["missing"] = gap
            conn.execute(
                "insert into account_stats (account_id, day, followers, views, videos, raw)"
                " values (%s, %s, %s, %s, %s, %s) on conflict (account_id, day) do update set"
                " followers = excluded.followers, views = excluded.views, videos = excluded.videos,"
                " raw = excluded.raw, taken = now()",
                (acc["id"], day, a.get("followers"), a.get("views"), a.get("videos"), Jsonb(raw)))
            for tid, s in per.items():
                conn.execute(
                    "insert into target_stats (target_id, day, views, likes, comments, shares, saves, reach, raw)"
                    " values (%s, %s, %s, %s, %s, %s, %s, %s, %s) on conflict (target_id, day) do update set"
                    " views = excluded.views, likes = excluded.likes, comments = excluded.comments,"
                    " shares = excluded.shares, saves = excluded.saves, reach = excluded.reach,"
                    " raw = excluded.raw, taken = now()",
                    (tid, day, s.get("views"), s.get("likes"), s.get("comments"), s.get("shares"), s.get("saves"),
                     s.get("reach"), Jsonb(s.get("raw") or {})))
            item.update(ok=True, posts=len(per))
            problems = [e for e in [raw.get("analytics_error")] if e]
            problems += sorted({e for st in per.values() for e in ((st.get("raw") or {}).get("deep") or {}).get("errors", {}).values()})
            if problems:  # e.g. the YouTube Analytics API is not turned on in the Google project
                item["analytics_errors"] = problems[:3]
            total += len(per)
            report.append(item)
    finally:
        if own_http:
            http.close()
        result = {"accounts": report, "posts": total}
        conn.execute("update analytics_runs set finished_at = now(), result = %s where id = %s",
                     (Jsonb(result), run))
    return result


_thread: threading.Thread | None = None


def maybe_collect(conn: psycopg.Connection, settings: dict[str, Any], now: datetime | None = None) -> bool:
    """From the orchestrator tick: start a background run when the last one is EVERY_MINUTES old.
    Never waits. False when nothing was started."""
    global _thread
    if _thread is not None and _thread.is_alive():
        return False
    now = now or _now()
    last = conn.execute("select max(started_at) as t from analytics_runs").fetchone()["t"]
    if last and now - last < timedelta(minutes=EVERY_MINUTES):
        return False
    if not conn.execute("select 1 from accounts where status = 'connected' limit 1").fetchone():
        return False

    def run() -> None:
        from studio import db
        try:
            with db.connect(settings) as c:
                res = collect(c)
            log.info("analytics: %s posts read from %s accounts", res["posts"], len(res["accounts"]))
        except Exception:
            log.exception("analytics collect failed")

    _thread = threading.Thread(target=run, name="analytics", daemon=True)
    _thread.start()
    return True


# ---------- reading what was saved ----------

LATEST = ("select distinct on (target_id) target_id, day, taken, views, likes, comments, shares, saves, reach"
          " from target_stats order by target_id, day desc")


def _sum(rows: list[dict[str, Any]], key: str) -> int | None:
    vals = [r[key] for r in rows if r.get(key) is not None]
    return sum(vals) if vals else None


def videos(conn: psycopg.Connection, days: int = 30, channel: str | None = None, platform: str | None = None,
           now: datetime | None = None) -> list[dict[str, Any]]:
    """Every post with a live target in the window, newest first, numbers per platform and summed."""
    now = now or _now()
    where, params = ["t.status = 'live'", "coalesce(p.posted_at, p.slot_at) >= %s"], [now - timedelta(days=days)]
    if channel:
        where.append("p.channel = %s")
        params.append(channel)
    if platform:
        where.append("t.platform = %s")
        params.append(platform)
    rows = conn.execute(
        "select p.id as post_id, p.story_id, p.channel, coalesce(p.posted_at, p.slot_at) as posted,"
        " coalesce(p.title, (select a.meta->>'title' from artifacts a where a.story_id = s.id"
        "  and a.files ? 'script.json' order by a.id desc limit 1), s.topic) as title,"
        " t.id as target_id, t.platform, t.url, a.handle, l.day, l.taken, l.views, l.likes, l.comments, l.shares,"
        " l.saves, l.reach"
        " from post_targets t join posts p on p.id = t.post_id join stories s on s.id = p.story_id"
        " join accounts a on a.id = t.account_id"
        f" left join ({LATEST}) l on l.target_id = t.id"
        f" where {' and '.join(where)} order by posted desc, p.id desc, t.platform", params).fetchall()
    out: dict[int, dict[str, Any]] = {}
    for r in rows:
        v = out.setdefault(r["post_id"], {"post_id": r["post_id"], "story_id": r["story_id"], "title": r["title"],
                                          "channel": r["channel"], "posted": r["posted"].isoformat(),
                                          "platforms": []})
        v["platforms"].append({k: r[k] for k in ("target_id", "platform", "url", "handle", "views", "likes",
                                                 "comments", "shares", "saves", "reach")}
                              | {"read": r["day"].isoformat() if r["day"] else None,
                                 "updated": r["taken"].isoformat() if r["taken"] else None})
    for v in out.values():
        for k in ("views", "likes", "comments", "shares", "saves"):
            v[k] = _sum(v["platforms"], k)
        eng = sum(x or 0 for x in (v["likes"], v["comments"], v["shares"], v["saves"]))
        v["engagement"] = round(100 * eng / v["views"], 2) if v["views"] else None
    return list(out.values())


def account_rows(conn: psycopg.Connection, channel: str | None = None) -> list[dict[str, Any]]:
    """Each connected account: followers now and a week ago, and what its access can't read."""
    where, params = "a.status <> 'disconnected'", []
    if channel:
        where += " and exists (select 1 from channel_accounts c where c.account_id = a.id and c.channel = %s)"
        params.append(channel)
    accs = conn.execute(f"select * from accounts a where {where} order by platform, handle", params).fetchall()
    out = []
    for a in accs:
        st = conn.execute("select day, taken, followers, views, videos from account_stats where account_id = %s"
                          " order by day desc limit 1", (a["id"],)).fetchone()
        week = conn.execute("select followers from account_stats where account_id = %s and day <= %s"
                            " and followers is not null order by day desc limit 1",
                            (a["id"], (st["day"] if st else date.today()) - timedelta(days=7))).fetchone()
        chans = [r["channel"] for r in conn.execute(
            "select channel from channel_accounts where account_id = %s and enabled order by channel", (a["id"],))]
        out.append({"id": a["id"], "platform": a["platform"], "handle": a["handle"], "status": a["status"],
                    "avatar_url": a.get("avatar_url"), "channels": chans,
                    "followers": st["followers"] if st else None, "views": st["views"] if st else None,
                    "videos": st["videos"] if st else None, "read": st["day"].isoformat() if st else None,
                    "updated": st["taken"].isoformat() if st else None,
                    "followers_week": (st["followers"] - week["followers"])
                    if st and st["followers"] is not None and week else None,
                    "missing": missing(a)})
    return out


def overview(conn: psycopg.Connection, channels: dict[str, dict[str, Any]] | None = None, days: int = 30,
             channel: str | None = None, platform: str | None = None,
             now: datetime | None = None) -> dict[str, Any]:
    """Everything the Analytics page shows: totals, views by posting day and platform, per channel,
    per platform, every video and every account."""
    now = now or _now()
    vids = videos(conn, days, channel, platform, now)
    flat = [p | {"channel": v["channel"], "posted": v["posted"]} for v in vids for p in v["platforms"]]
    totals = {k: _sum(vids, k) for k in ("views", "likes", "comments", "shares", "saves")}
    totals["videos"] = len(vids)
    totals["engagement"] = (round(100 * sum((totals[k] or 0) for k in ("likes", "comments", "shares", "saves"))
                                  / totals["views"], 2) if totals["views"] else None)
    totals["avg_views"] = round(totals["views"] / len(vids)) if vids and totals["views"] else None

    daily: dict[str, dict[str, int]] = {}
    start = (now - timedelta(days=days - 1)).date()
    for i in range(days):
        daily[(start + timedelta(days=i)).isoformat()] = {}
    for p in flat:
        d = p["posted"][:10]
        if d in daily and p["views"] is not None:
            daily[d][p["platform"]] = daily[d].get(p["platform"], 0) + p["views"]

    def group(key: str) -> list[dict[str, Any]]:
        g: dict[str, list[dict[str, Any]]] = {}
        for p in flat:
            g.setdefault(p[key], []).append(p)
        rows = []
        for name, ps in g.items():
            r = {key: name, "videos": len({(p["posted"], p.get("target_id")) for p in ps})}
            r |= {k: _sum(ps, k) for k in ("views", "likes", "comments")}
            r["avg_views"] = round(r["views"] / r["videos"]) if r["views"] and r["videos"] else None
            if key == "channel" and channels and name in channels:
                r["name"] = channels[name].get("name") or name
            rows.append(r)
        return sorted(rows, key=lambda r: -(r["views"] or 0))

    last = conn.execute("select started_at, finished_at, result from analytics_runs"
                        " order by id desc limit 1").fetchone()
    return {"days": days, "channel": channel, "platform": platform, "totals": totals,
            "daily": [{"day": d, **v} for d, v in daily.items()],
            "by_channel": group("channel"), "by_platform": group("platform"),
            "videos": vids, "accounts": account_rows(conn, channel),
            "every_minutes": EVERY_MINUTES + 1,
            "last_run": {"at": last["started_at"].isoformat(),
                         "done": last["finished_at"].isoformat() if last["finished_at"] else None,
                         "result": last["result"]} if last else None}


def post_stats(conn: psycopg.Connection, post_id: int) -> dict[str, Any]:
    """One post: each platform's latest numbers, its daily readings, and the channel's typical
    video on that platform (average of its other posts' latest views)."""
    p = conn.execute("select id, channel, coalesce(posted_at, slot_at) as posted from posts where id = %s",
                     (post_id,)).fetchone()
    if p is None:
        return {"post_id": post_id, "platforms": []}
    ts = conn.execute("select t.id, t.platform, t.url, t.status, a.handle, a.scopes, a.platform as aplat"
                      " from post_targets t join accounts a on a.id = t.account_id"
                      " where t.post_id = %s order by t.platform", (post_id,)).fetchall()
    out = []
    for t in ts:
        hist = conn.execute("select day, taken, views, likes, comments, shares, saves, reach, raw from target_stats"
                            " where target_id = %s order by day", (t["id"],)).fetchall()
        avg = conn.execute(
            f"select round(avg(l.views)) as v from ({LATEST}) l join post_targets x on x.id = l.target_id"
            " join posts q on q.id = x.post_id where q.channel = %s and x.platform = %s and x.post_id <> %s"
            " and l.views is not null", (p["channel"], t["platform"], post_id)).fetchone()["v"]
        last = hist[-1] if hist else {}
        out.append({"platform": t["platform"], "handle": t["handle"], "url": t["url"], "status": t["status"],
                    **{k: last.get(k) for k in ("views", "likes", "comments", "shares", "saves", "reach")},
                    "read": last["day"].isoformat() if last else None,
                    "updated": last["taken"].isoformat() if last else None,
                    "typical_views": int(avg) if avg is not None else None,
                    "watch": (last.get("raw") or {}).get("watch") if last else None,
                    "deep": (last.get("raw") or {}).get("deep") if last else None,
                    "history": [{"day": h["day"].isoformat(), "views": h["views"], "likes": h["likes"],
                                 "comments": h["comments"]} for h in hist],
                    "missing": missing({"platform": t["aplat"], "scopes": t["scopes"]})})
    return {"post_id": post_id, "channel": p["channel"],
            "posted": p["posted"].isoformat() if p["posted"] else None, "platforms": out}
