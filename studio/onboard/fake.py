"""Fake mode (`./setup.sh --fake` or SETUP_FAKE=1): the whole chat can be clicked through with no
Docker, no Claude and no credits. Each action is still checked by actions.build, then, instead of
running the command, a job waits a moment, prints a few log lines and returns a canned result in
the same shape as the real `--json` output (docs/plans/build-contracts.md for the commands other
work packages add). The example channel is strange true stories from history."""
from __future__ import annotations

import hashlib
import itertools
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List

from studio.ending import default_lines
from studio.onboard import actions

SCALE = 1.0          # tests set this to 0 so jobs finish at once
# Fake voice samples go under a temp folder, never the repo's previews/ (a real run must not find them).
ROOT = Path(tempfile.gettempdir()) / "reel-studio-setup-fake"
VOICE_DIR = "previews/voices"                    # where the voice samples go (served at /voice/<name>.mp3)

SLOW = {"research": 3.0, "season_draft": 3.0, "season_revise": 3.0, "sample": 3.0, "up": 4.0,
        "voice_sample": 2.5, "voice_design": 3.0, "channel_website": 2.5, "channel_parse": 1.2,
        "idea_chat": 1.5, "idea_refine": 1.0, "account_connect": 3.0, "telegram_wait": 4.0,
        "key_in_terminal": 2.0, "skill_check": 1.5}

LOGS = {
    "detect": ["looking for Docker", "checking memory and CPUs", "looking for Claude Code"],
    "init": ["writing .env", "choosing Kokoro for the voice", "done"],
    "claude_check": ["asking your Claude Code for one word"],
    "open_claude": ["Opened Claude Code in a Terminal window"],
    "codex_check": ["asking `codex login status`"],
    "open_codex": ["Opened `codex login` in a Terminal window"],
    "install_codex": ["npm install -g @openai/codex", "Codex is installed"],
    "install_claude": ["Installing Claude Code with Anthropic's installer (claude.ai)", "Claude Code is installed"],
    "install_deps": ["Installing Claude Code with Anthropic's installer (claude.ai)", "Docker is ready"],
    "up": ["building the image (cached)", "starting postgres, worker, dashboard", "waiting for health checks"],
    "looks": ["reading the looks"],
    "skills_list": ["looking in ~/.claude/skills"],
    "skill_check": ["reading SKILL.md", "checking the agent workers", "checking the format"],
    "voices": ["reading the Kokoro voices"],
    "channel_parse": ["reading what you wrote"],
    "idea_refine": ["rewriting it"],
    "idea_chat": ["Claude is thinking"],
    "channel_website": ["reading the home page", "reading five more pages", "writing the brief"],
    "channel_ending": ["saving the ending"],
    "channel_create": ["writing channels/<slug>/channel.yaml", "checking the config"],
    "research": ["searching the web for what is new", "reading three articles"],
    "propose": ["thinking of ideas", "dropping ones already in the bank"],
    "season_draft": ["writing the premise", "planning two arcs of five episodes", "checking the cliffhangers"],
    "season_revise": ["reading your notes", "rewriting the season", "checking the cliffhangers"],
    "sample": ["writing the script", "timing the lines", "checking the hook"],
    "voice_sample": ["warming up Kokoro", "reading a short line in each voice"],
    "key_in_terminal": ["Waiting for your key in the Terminal", "saved in .env (fake: no prompt was shown)"],
    "voice_design": ["sending your description to ElevenLabs", "making three voices"],
    "voice_save": ["saving the voice in your ElevenLabs library"],
    "account_connect": ["opened the sign-in page in your browser", "waiting for you to allow it"],
    "telegram_wait": ["waiting for Start in Telegram"],
    "connect_check": ["checking the sign-in address", "checking your app's keys"],
    "tunnel_auto": ["installing ngrok", "saving the address"],
    "tunnel_start": ["starting the tunnel", "waiting until it answers"],
}

# Direct Connect in fake mode: nothing is set up until the panel's buttons are pressed.
CONNECT = {"addr": False, "running": False, "app": set()}


def _connect_check(plat: str) -> Dict[str, Any]:
    app = {"facebook": "meta", "instagram": "meta"}.get(plat, plat)
    url = "https://my-studio.ngrok-free.app" if CONNECT["addr"] else ""
    checks = [{"name": "tunnel address", "ok": CONNECT["addr"], "warning": False, "detail": url or "not saved",
               "fix": "" if CONNECT["addr"] else "./studio.sh tunnel auto"}]
    if CONNECT["addr"]:
        checks.append({"name": "tunnel reaches this studio", "ok": CONNECT["running"], "warning": False,
                       "detail": f"{url} reaches the sign-in port" if CONNECT["running"] else f"{url} is not reachable",
                       "fix": "" if CONNECT["running"] else "./studio.sh tunnel start"})
    has = app in CONNECT["app"]
    checks.append({"name": f"{app} app keys saved", "ok": has, "warning": False, "detail": "saved" if has else "not saved",
                   "fix": "" if has else f"./studio.sh auth {app}-app"})
    if has and app == "meta":
        checks.append({"name": "meta app keys valid", "ok": True, "warning": False, "detail": "app accepts the keys", "fix": ""})
    bad = [c for c in checks if not c["ok"]]
    res = {"app": app, "ready": not bad, "checks": checks, "redirect_uri": f"{url}/oauth/{app}/callback" if url else None,
           "next": bad[0]["fix"] if bad else f"./studio.sh account connect {plat}"}
    return res if not bad else {"ok": False, "error": f"{bad[0]['name']}: {bad[0]['detail']}", "hint": bad[0]["fix"], **res}

LOOKS = [
    {"name": "midnight", "description": "Dark navy with a bright lime accent", "accent": "#c6f432",
     "palette": ["#0d1321", "#f0f4f8", "#c6f432"]},
    {"name": "archive", "description": "Old paper, ink and sepia photos", "accent": "#b5651d",
     "palette": ["#efe6d2", "#2a2523", "#b5651d"]},
    {"name": "paper", "description": "Light paper, ink cards, calm and friendly", "accent": "#e4572e",
     "palette": ["#f6f1e7", "#1d1d1b", "#e4572e"]},
    {"name": "neon", "description": "Black with pink and cyan glow", "accent": "#ff45a8",
     "palette": ["#0b0b10", "#f5f5ff", "#ff45a8"]},
]

VOICES = [
    {"id": "af_heart", "name": "Heart", "description": "American woman, warm"},
    {"id": "am_michael", "name": "Michael", "description": "American man, steady"},
    {"id": "bf_emma", "name": "Emma", "description": "British woman, warm"},
    {"id": "af_bella", "name": "Bella", "description": "American woman, bright"},
    {"id": "bm_george", "name": "George", "description": "British man, storyteller"},
    {"id": "am_puck", "name": "Puck", "description": "American man, playful"},
]

SKILLS = [
    {"name": "stickman-discovery", "path": "~/.claude/skills/stickman-discovery",
     "description": "Flat 2D cast in lit 3D sets, narrated"},
    {"name": "cartoon-3d-short", "path": "~/.claude/skills/cartoon-3d-short",
     "description": "Cartoon characters in a colourful 3D town"},
]

TRENDING = [
    {"what": "A shipwreck from 1840 found in Lake Michigan", "why": "a mystery with a picture",
     "when": "this week", "url": "https://www.nps.gov/"},
]

IDEAS = [
    ("The Great Emu War", "1932. Soldiers with machine guns against 20,000 emus. The emus won."),
    ("The Dancing Plague of 1518", "One woman starts dancing in Strasbourg. A month later, four hundred join her."),
    ("The Boston Molasses Flood", "A tank bursts and a wave of syrup runs down the street at 35 miles an hour."),
    ("The Pig War", "1859. Britain and America nearly go to war over one pig."),
    ("Survived both bombs", "Tsutomu Yamaguchi was in Hiroshima, then took the train home to Nagasaki."),
    ("The Great Stink", "London, 1858. The Thames smells so bad that Parliament finally acts."),
    ("Truth or Consequences", "A town in New Mexico renamed itself after a radio quiz show."),
    ("The man who sold the Eiffel Tower", "Twice. To scrap dealers who believed him."),
    ("The cursed Hope diamond", "Every owner had bad luck, or did they?"),
    ("The Kentucky meat shower", "1876. Flakes of meat fall from a clear sky."),
    ("The war that lasted 38 minutes", "Britain against Zanzibar, 1896. Over before breakfast."),
    ("Mike the headless chicken", "He lived eighteen months and went on tour."),
]

BIBLE = {
    "title": "The Great Emu War",
    "premise": "In 1932 the Australian army sends soldiers with machine guns to fight twenty thousand emus "
               "eating the wheat of Western Australia, and loses.",
    "logline": "In 1932, Australia declared war. On birds.",
    "cast": [
        {"name": "Major Meredith", "role": "the officer sure it will take a week"},
        {"name": "The farmers", "role": "veterans whose wheat is being eaten"},
        {"name": "The emus", "role": "twenty thousand of them, fast and organised"},
    ],
    "rules": ["Only true events, told simply", "Dry humour, never mocking real people"],
    "arcs": [
        {"title": "The first campaign", "episodes": [
            {"title": "War on birds", "cliffhanger": "So the army tried again. With more guns."},
            {"title": "The ambush at the dam", "cliffhanger": "The guns jam at the worst moment."},
            {"title": "The truck", "cliffhanger": "The emus are faster than the truck."},
            {"title": "The count", "cliffhanger": "Parliament hears about it."},
            {"title": "Retreat", "cliffhanger": "The farmers ask for help again."},
        ]},
        {"title": "The second campaign", "episodes": [
            {"title": "Back in the field", "cliffhanger": "A new plan, the same birds."},
            {"title": "The numbers", "cliffhanger": "Ten bullets per bird."},
            {"title": "The newspapers", "cliffhanger": "The world is laughing."},
            {"title": "The end of the war", "cliffhanger": "Who won?"},
            {"title": "Fences", "cliffhanger": "What finally worked."},
        ]},
    ],
}

SAMPLE_SERIES = {
    "title": "The Great Emu War, episode one",
    "rows": [
        {"role": "hook", "start": 0, "say": "In 1932, Australia declared war. On birds."},
        {"role": "picture", "start": 4, "say": "Twenty thousand emus flatten the wheat fields."},
        {"role": "who", "start": 11, "say": "Major Meredith arrives with two machine guns."},
        {"role": "rehook", "start": 19, "say": "He thought it would take a week. He was very wrong."},
        {"role": "how", "start": 24, "say": "The emus split up and run at thirty miles an hour."},
        {"role": "turn", "start": 34, "say": "The guns jam. Thousands of rounds, a handful of birds."},
        {"role": "rehook", "start": 42, "say": "And the emus? They came back the next morning."},
        {"role": "cliffhanger", "start": 46, "say": "So the army tried again. With more guns."},
    ],
    "seconds": 50,
    "checks": {"hook_s": 0, "rehooks": [19, 42], "longest_gap_s": 23, "ending": "cliffhanger", "ok": True},
}

SAMPLE_STANDALONE = {
    "title": "The Pig War",
    "rows": [
        {"role": "hook", "start": 0, "say": "In 1859, Britain and America nearly went to war. Over a pig."},
        {"role": "picture", "start": 4, "say": "A pig wanders into a farmer's potato patch on San Juan Island."},
        {"role": "who", "start": 10, "say": "Lyman Cutlar shoots it and offers the owner ten dollars."},
        {"role": "rehook", "start": 17, "say": "The owner wanted a hundred. Then the warships came."},
        {"role": "how", "start": 23, "say": "Both countries claim the island. Hundreds of soldiers face off."},
        {"role": "turn", "start": 33, "say": "The commanders refuse to fire. The pig stays the only casualty."},
        {"role": "payoff", "start": 40, "say": "Twelve years of standoff, one pig, and a patch of potatoes."},
        {"role": "loop", "start": 45, "say": "And it started with a pig."},
    ],
    "seconds": 47,
    "checks": {"hook_s": 0, "rehooks": [17], "longest_gap_s": 23, "ending": "payoff_loop", "ok": True},
}

QR_SIZE = 25


def qr_svg(seed: str) -> str:
    """A QR-looking picture (not a real code) so the Telegram screen can be clicked through."""
    h = hashlib.sha256(seed.encode()).digest() * 20
    cells = []
    finders = ((0, 0), (QR_SIZE - 7, 0), (0, QR_SIZE - 7))
    for y in range(QR_SIZE):
        for x in range(QR_SIZE):
            box = next(((x - x0, y - y0) for x0, y0 in finders if 0 <= x - x0 < 7 and 0 <= y - y0 < 7), None)
            if box:
                fx, fy = box
                on = fx in (0, 6) or fy in (0, 6) or (2 <= fx <= 4 and 2 <= fy <= 4)
            else:
                on = (h[y * QR_SIZE + x] & 1) == 1
            if on:
                cells.append(f'<rect x="{x}" y="{y}" width="1" height="1"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-2 -2 {QR_SIZE + 4} {QR_SIZE + 4}" '
            f'shape-rendering="crispEdges"><rect x="-2" y="-2" width="{QR_SIZE + 4}" height="{QR_SIZE + 4}" '
            f'fill="#fff"/><g fill="#000">{"".join(cells)}</g></svg>')


def silent_mp3(seconds: float = 1.0) -> bytes:
    """A valid, silent MP3: MPEG-1 Layer III frames, 128 kb/s, 44.1 kHz, mono, all-zero data."""
    frame = b"\xff\xfb\x90\xc4" + bytes(413)        # 417 bytes = 144 * 128000 / 44100
    return frame * max(1, int(seconds * 44100 / 1152))


def write_voice(name: str) -> str:
    """Write previews/voices/<name>.mp3 (a silent stand-in) and return its path from the repo root."""
    rel = f"{VOICE_DIR}/{name}.mp3"
    path = ROOT / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(silent_mp3())
    return rel


def fake_skill(name: str) -> str:
    """A stand-in skill folder (with a SKILL.md) under the temp folder, so the real parameter checks
    in actions.build accept the path the fake skill list gives."""
    d = ROOT / "skills" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: a stand-in video skill\n---\n")
    return str(d.resolve())


_takes = itertools.count()


def _design(describe: str) -> Dict[str, Any]:
    tag = hashlib.sha1(describe.encode()).hexdigest()[:8] + str(next(_takes))
    previews = []
    for i, secs in enumerate((6.4, 7.1, 5.8)):
        pid = f"fake{tag}{i}"
        previews.append({"id": pid, "file": write_voice(f"design-{pid}"), "seconds": secs})
    return {"ok": True, "text": "Gather round. This one is true, and it is stranger than you think.",
            "previews": previews}


_ideas = itertools.cycle(range(len(IDEAS)))
_lock = threading.Lock()
_calls: Dict[str, int] = {}


def _count(name: str) -> int:
    with _lock:
        _calls[name] = _calls.get(name, 0) + 1
        return _calls[name]


def _slug_from(argv: List[str]) -> str:
    try:
        return argv[argv.index("create") + 1]
    except (ValueError, IndexError):
        return "strange-history"


def _propose(params: Dict[str, Any]) -> Dict[str, Any]:
    count = int(params.get("count") or 3)
    avoid = {str(a).strip().lower() for a in (params.get("avoid") or [])}
    ideas = []
    with _lock:
        for _ in range(len(IDEAS)):
            if len(ideas) == count:
                break
            topic, why = IDEAS[next(_ideas)]
            if topic.lower() not in avoid:
                ideas.append({"topic": topic, "why": why})
    return {"ok": True, "ideas": ideas, "added": len(ideas) if params.get("add") else 0}


def _parse(text: str) -> Dict[str, Any]:
    low = text.lower()
    avoid = "modern wars" if "war" in low else ""
    language = "he" if any("\u0590" <= c <= "\u05ff" for c in text) else "en"
    return {"ok": True, "niche": "Strange true stories from history", "audience": "grown-ups who like a good yarn",
            "tone": "dry, funny", "avoid": avoid, "language": language, "idea": text[:600],
            "read_as": " · ".join(x for x in ("true history stories", "for grown-ups", "dry, funny",
                                              f"avoid {avoid}" if avoid else "") if x)}


def _chat(turns: List[Dict[str, Any]]) -> Dict[str, Any]:
    mine = [t for t in turns if t.get("role") == "user"]
    if len(mine) == 1:
        return {"ok": True, "reply": "Weird as in funny, or weird as in dark?", "draft": None,
                "suggestions": ["Funny", "Dark", "A bit of both"]}
    if len(mine) == 2:
        return {"ok": True, "reply": "Who is watching: kids, teens, or grown-ups?", "draft": None,
                "suggestions": ["Kids", "Teens", "Grown-ups"]}
    return {"ok": True, "reply": "Here's a draft for your channel:",
            "draft": "Strange true stories from history that sound made up but aren't. For grown-ups who like "
                     "a good yarn. Dry humour, never mocking real people. No wars after 1945.", "suggestions": []}


REFINED = {
    "clearer": "True stories from history that sound made up. For grown-ups. Dry humour, never mocking real "
               "people. No wars after 1945.",
    "shorter": "Strange true history, told dry. For grown-ups. No modern wars.",
    "punchier": "History's strangest true stories. Dry, funny, never cruel. No modern wars.",
    "detail": "Strange true stories from history that sound made up but aren't: odd laws, strange wars, "
              "accidental inventions. For grown-ups who like a good yarn. Dry humour, never mocking real "
              "people. No wars after 1945.",
}


def result(name: str, params: Dict[str, Any], spec: actions.Spec) -> Dict[str, Any]:
    p = params if isinstance(params, dict) else {}
    s = p.get("slug") or "strange-history"
    if name == "detect":
        return {"ok": True, "platform": "mac", "docker_state": "ok", "docker_hint": "", "docker": True, "docker_running": True, "compose_version": "2.29.1",
                "ram_gb": 8, "cpus": 8, "claude_on_path": os.environ.get("SETUP_FAKE_CLAUDE") != "0",
                "codex_on_path": os.environ.get("SETUP_FAKE_CODEX") == "1", "env_file": False, "image_built": False,
                "stack_running": False}
    if name == "auth_status":
        return {"ok": True, "secrets": {}}
    if name == "claude_check":       # signed out the first time, so the waiting screen can be seen
        signed = _count(name) > 1
        return {"ok": True, "signed_in": signed,
                "detail": "Claude Code answered" if signed else "claude is not logged in"}
    if name == "codex_check":        # signed out the first time, like claude_check
        signed = _count(name) > 1
        return {"ok": True, "signed_in": signed, "installed": True,
                "detail": "your own Codex login works" if signed else "codex is not signed in (Not logged in)"}
    if name in ("open_claude", "open_codex"):
        return {"ok": True, "opened": True}
    if name in ("install_claude", "install_deps", "install_codex"):
        return {"ok": True}
    if name == "up":
        return {"ok": True, "checks": [], "fast": True}
    if name in ("up_rest", "up_all"):
        return {"ok": True, "background": True}
    if name == "status":
        return {"ok": True, "stories": [], "jobs": [], "failed": [], "next_posts": [], "channels": []}
    if name == "looks":
        return {"ok": True, "looks": LOOKS}
    if name == "skills_list":
        return {"ok": True, "skills": [dict(x, path=fake_skill(x["name"])) for x in SKILLS]}
    if name == "skill_check":       # no agent login until the token is pasted, so that step can be seen
        login = "claude" in CONNECT["app"] or os.environ.get("SETUP_FAKE_AGENT_LOGIN") == "1"
        return {"ok": True, "passed": login, "checks": [
            {"name": "skill_md", "ok": True, "required": True, "detail": "Found and readable", "fix": ""},
            {"name": "agent_workers", "ok": True, "required": True, "detail": "Agent workers, started with the studio",
             "fix": ""},
            {"name": "agent_login", "ok": login, "required": True,
             "detail": ("the agent workers have a Claude login (a token or an API key in .env)" if login else
                        "the agent workers need a Claude token of their own: your `claude` login on this computer"
                        " can't run a skill"),
             "fix": "" if login else "run ./studio.sh auth claude --create in a terminal"},
            {"name": "format", "ok": True, "required": False, "detail": "9:16, under 60 seconds", "fix": ""},
            {"name": "follows_folder", "ok": True, "required": False,
             "detail": "Follows the folder: edit the skill, the next video uses it", "fix": ""}]}
    if name == "voices":
        return {"ok": True, "voices": VOICES}
    if name == "channel_parse":
        return _parse(str(p.get("text") or ""))
    if name == "idea_refine":
        style = p.get("style")
        txt = str(p.get("text") or "")
        return {"ok": True, "text": REFINED.get(style) or txt.replace(" dont ", " don't ").strip()}
    if name == "idea_chat":
        return _chat(p.get("turns") or [])
    if name == "channel_website":
        url = str(spec.argv[4]) if len(spec.argv) > 4 else "https://strangehistory.co"
        host = url.split("//", 1)[-1].split("/", 1)[0]
        return {"ok": True, "pages_read": 6, "brief_file": f"channels/{s}/website.md",
                "summary": {"topic": "strange true history", "audience": "grown-ups", "tone": "dry",
                            "avoid": "", "promote": ["a weekly newsletter", "a book"],
                            "links": [f"https://{host}/newsletter"]},
                "suggested_ending": {"kind": "link", "line": "The whole story is in my newsletter. Link in bio.",
                                     "url": f"https://{host}/newsletter"}}
    if name == "channel_ending":
        return {"ok": True, "ending": {"kind": p.get("kind"), "line": p.get("line") or "",
                                       "mode": p.get("mode") or "voice+screen", "url": p.get("url") or ""}}
    if name == "channel_create":
        return {"ok": True, "channel": _slug_from(spec.argv), "created": "--update" not in spec.argv,
                "enabled": False, "format": p.get("format"), "look": p.get("look") or "midnight",
                "ending_lines": default_lines(p.get("language"))}
    if name == "research":
        return {"ok": True, "web": True, "trending": TRENDING}
    if name == "propose":
        return _propose(p)
    if name == "topics_add":
        return {"ok": True, "channel": s, "added": len(p.get("topics") or [])}
    if name in ("season_draft", "season_revise"):
        return {"ok": True, "channel": s, "season": 1, "file": f"channels/{s}/seasons/season-1.yaml",
                "episodes": 10, "bible": BIBLE}
    if name == "season_approve":
        return {"ok": True, "channel": s, "season": 1, "approved": True}
    if name == "sample" and isinstance(p.get("script"), dict):   # the sample edited by hand, maybe + a change
        lines = [ln for ln in p["script"].get("lines") or [] if isinstance(ln, dict) and str(ln.get("say") or "").strip()]
        change = str(p.get("change") or "").strip()
        if change and lines:                                       # stand-in for Claude: only the first line changes
            lines[0] = {**lines[0], "say": f"{lines[0]['say']} ({change})"}
        rows, t = [], 0
        for ln in lines:
            rows.append({"role": ln.get("role") or "picture", "beat": ln.get("beat") or "", "say": ln["say"],
                         "screen": ln.get("screen") or "", "at": t, "time": f"0:{t:02d}"})
            t += max(1, round(len(ln["say"].split()) / 2.6))
        return {"ok": True, "channel": s, "script": {"title": p["script"].get("title") or "", "lines": lines},
                "seconds": t, "rows": rows, "checks": {"hook_s": 3, "rehooks": [], "longest_gap_s": 8,
                                                       "ending": "payoff_loop", "seconds": t, "ok": True}}
    if name == "sample":
        base = SAMPLE_STANDALONE if p.get("standalone") else SAMPLE_SERIES    # the real command reads the channel
        return {"ok": True, "channel": s, "script": {"title": base["title"]}, "seconds": base["seconds"],
                "rows": [dict(r) for r in base["rows"]], "checks": dict(base["checks"])}
    if name == "channel_on":
        return {"ok": True, "channel": s, "enabled": True}
    if name == "voice_sample":
        return {"ok": True, "provider": "kokoro",
                "samples": [{"voice": v, "file": write_voice(f"kokoro-{v}")} for v in p.get("voices") or []]}
    if name == "voice_design":
        return _design(str(p.get("describe") or ""))
    if name == "voice_save":
        vid = "Fk" + hashlib.sha1(str(p.get("id")).encode()).hexdigest()[:18]
        return {"ok": True, "voice_id": vid, "name": p.get("name") or "My voice"}
    if name == "key_in_terminal":
        if p.get("which") in ("meta", "youtube", "tiktok", "claude"):
            CONNECT["app"].add(p["which"])
        if p.get("which") == "claude_new":
            CONNECT["app"].add("claude")
        return {"ok": True, "where": "this terminal"}
    if name == "connect_check":
        return _connect_check(str(p.get("platform")))
    if name == "studio_address":
        return {"ok": True, "url": "https://studio.example.com" if CONNECT.get("tool") == "cloudflare" else None}
    if name == "account_state":
        return {"ok": True, "emails": [CONNECT["account"]] if CONNECT.get("account") else []}
    if name == "terminal_info":
        return {"ok": True, "window": True, "here": False, "claude": "claude", "command": "./studio.sh auth key"}
    if name == "account_held":
        return {"ok": True, "held": bool(CONNECT.get("account"))}
    if name == "tunnel_auto":
        CONNECT["addr"] = True
        CONNECT["tool"] = p.get("tool")
        return {"ok": True, "url": "https://my-studio.ngrok-free.app", "tool": p.get("tool")}
    if name == "tunnel_start":
        CONNECT["running"] = True
        return {"ok": True, "reachable": True}
    if name == "tunnel_stop":
        CONNECT["running"] = False
        return {"ok": True, "stopped": True}
    if name == "account_list":
        return {"ok": True, "accounts": [
            {"id": "acc1", "platform": "youtube", "handle": "Strange History", "kind": "channel",
             "status": "ok", "expires_at": None, "channels": []}]}
    if name == "account_connect":
        plat = p.get("platform")
        if plat == "facebook":
            return {"ok": True, "pending": "pend1", "candidates": [
                {"id": "pg101", "name": "Strange History"}, {"id": "pg102", "name": "My other Page"}]}
        handle = {"instagram": "@strange.history", "tiktok": "@strangehistory"}.get(plat, "Strange History")
        return {"ok": True, "account": {"id": f"acc-{plat}", "platform": plat, "handle": handle,
                                        "kind": "account", "status": "ok", "channels": [s] if p.get("slug") else []}}
    if name == "account_pick":
        return {"ok": True, "account": {"id": "acc-facebook", "platform": "facebook", "handle": "Strange History",
                                        "kind": "page", "status": "ok", "channels": []}}
    if name == "account_assign":
        return {"ok": True, "channels": p.get("slugs") or []}
    if name == "notify_status":
        return {"ok": True, "telegram": {"linked": False, "chat": None, "bot": None},
                "events": {"made": True, "posted": True, "problem": True}}
    if name == "notify_events":
        return {"ok": True, "events": {k: p.get(k, True) for k in ("made", "posted", "problem")}}
    if name == "telegram_link":
        return {"ok": True, "url": "https://t.me/my_studio_bot?start=FAKEcode123", "qr_svg": qr_svg("fake"),
                "bot": "my_studio_bot", "expires_at": "2026-12-05T12:15:00Z"}
    if name == "telegram_wait":
        return {"ok": True, "linked": True, "chat": "Me"}
    return {"ok": True}          # init and the rest


def job(name: str, params: Dict[str, Any], spec: actions.Spec) -> Callable[[Callable[[str], None]], Dict[str, Any]]:
    """The function a fake Job runs: wait, log a few lines, return the canned result."""
    def run(note: Callable[[str], None]) -> Dict[str, Any]:
        lines = LOGS.get(name) or ["working", "done"]
        total = SLOW.get(name, 1.0) * SCALE
        for line in lines:
            time.sleep(total / len(lines))
            note(line.replace("<slug>", _slug_from(spec.argv)))
        data = result(name, params, spec)
        if spec.parse:
            data = spec.parse(data)
        return data
    return run
