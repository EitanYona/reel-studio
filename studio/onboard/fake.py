"""Fake mode (`./setup.sh --fake` or SETUP_FAKE=1): the whole chat can be clicked through with no
Docker, no Claude and no credits. Each action is still checked by actions.build, then, instead of
running the command, a job waits a moment, prints a few log lines and returns a canned result in
the same shape as the real `--json` output. The example channel is dinosaurs for kids."""
from __future__ import annotations

import hashlib
import itertools
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List

from studio.onboard import actions

SCALE = 1.0          # tests set this to 0 so jobs finish at once
# Fake voice samples go under a temp folder, never the repo's previews/ (a real run must not find them).
ROOT = Path(tempfile.gettempdir()) / "reel-studio-setup-fake"
VOICE_DIR = "previews/voices"                    # where the voice samples go (served at /voice/<name>.mp3)

SLOW = {"research": 3.0, "season_draft": 3.0, "season_revise": 3.0, "sample": 3.0, "up": 4.0,
        "voice_sample": 2.5, "voice_design": 3.0}

LOGS = {
    "detect": ["looking for Docker", "checking memory and CPUs", "looking for Claude Code"],
    "init": ["writing .env", "choosing Kokoro for the voice", "done"],
    "claude_login": ["Opening Claude in your browser. Approve it there, then come back.",
                     "got the sign-in", "saved it"],
    "up": ["building the image (cached)", "starting postgres, worker, dashboard", "waiting for health checks"],
    "looks": ["reading the looks"],
    "voices": ["reading the Kokoro voices"],
    "channel_create": ["writing channels/<slug>/channel.yaml", "checking the config"],
    "research": ["searching the web for what is new", "reading three articles", "picking what kids would like"],
    "propose": ["thinking of ideas", "dropping ones already in the bank"],
    "season_draft": ["writing the premise", "planning two arcs of five episodes", "checking the cliffhangers"],
    "season_revise": ["reading your notes", "rewriting the season", "checking the cliffhangers"],
    "sample": ["writing the script", "timing the lines", "checking the hook"],
    "voice_sample": ["warming up Kokoro", "reading a short line in each voice"],
    "save_eleven": ["saving the ElevenLabs key in .env", "switching the voice to ElevenLabs"],
    "voice_design": ["sending your description to ElevenLabs", "making three voices"],
    "voice_save": ["saving the voice in your ElevenLabs library"],
}

LOOKS = [
    {"name": "paper", "description": "Light paper, ink cards, calm and friendly", "accent": "#e4572e",
     "palette": ["#f6f1e7", "#1d1d1b", "#e4572e"]},
    {"name": "midnight", "description": "Dark navy with a bright lime accent", "accent": "#c6f432",
     "palette": ["#0d1321", "#f0f4f8", "#c6f432"]},
    {"name": "ocean", "description": "Deep blues and soft aqua", "accent": "#3ddbd9",
     "palette": ["#0b2545", "#eef4ed", "#3ddbd9"]},
    {"name": "ember", "description": "Warm charcoal with orange glow", "accent": "#ff8c42",
     "palette": ["#1f1a17", "#fff3e6", "#ff8c42"]},
    {"name": "forest", "description": "Mossy greens and cream", "accent": "#a7c957",
     "palette": ["#1b3a2b", "#f2e8cf", "#a7c957"]},
]

VOICES = [
    {"id": "af_heart", "name": "Heart", "description": "American woman, warm"},
    {"id": "am_michael", "name": "Michael", "description": "American man, steady"},
    {"id": "bf_emma", "name": "Emma", "description": "British woman, warm"},
    {"id": "af_bella", "name": "Bella", "description": "American woman, bright"},
    {"id": "bm_george", "name": "George", "description": "British man, storyteller"},
    {"id": "am_puck", "name": "Puck", "description": "American man, playful"},
]

TRENDING = [
    {"what": "A new baby dinosaur found curled inside its egg",
     "why": "kids love baby animals, and the picture is easy to draw",
     "when": "this week", "url": "https://www.nhm.ac.uk/discover/news.html"},
    {"what": "Scientists say some dinosaurs may have been warm-blooded",
     "why": "it changes how kids picture them: fluffy and fast, not slow lizards",
     "when": "last month", "url": "https://www.nature.com/subjects/palaeontology"},
    {"what": "The biggest dinosaur footprints ever found in Australia",
     "why": "a size kids can compare with their own bed",
     "when": "two weeks ago", "url": "https://australian.museum/learn/dinosaurs/"},
]

IDEAS = [
    ("Mary Anning, the girl who found a sea dragon", "a real child hero, and the fossil is still in a museum"),
    ("Why T. rex had tiny arms", "every kid asks it, and the answer surprises adults too"),
    ("How big was the biggest dinosaur egg?", "easy to compare with a football"),
    ("The dinosaur that had feathers like a chicken", "links dinosaurs to birds kids see every day"),
    ("What did dinosaurs eat for breakfast?", "a funny question with a real science answer"),
    ("The day the asteroid hit", "big, dramatic and true"),
    ("How do we know what colour dinosaurs were?", "a detective story inside a fossil"),
    ("Stegosaurus had a brain the size of a walnut", "a funny fact that sticks"),
    ("The longest neck in history", "Argentinosaurus next to a school bus"),
    ("Baby dinosaurs in nests", "parents and babies, an easy feeling to share"),
    ("Could a dinosaur swim?", "the Spinosaurus surprise"),
    ("The dinosaur named after a dragon from Harry Potter", "Dracorex, a name kids will repeat"),
    ("Why we have no dinosaur bones from Antarctica... or do we?", "a twist at the end"),
    ("How fossils are made, in one minute", "turns bones into stone with a simple picture"),
    ("The fastest dinosaur ever", "a race with a cheetah"),
]

BIBLE = {
    "title": "The Fossil Girl",
    "premise": "Young Mary Anning hunts fossils on the stormy cliffs of Lyme Regis to keep her poor "
               "family fed, and finds creatures nobody has ever seen.",
    "logline": "A twelve-year-old girl with a hammer finds a sea dragon, and the grown-up scientists "
               "won't believe her.",
    "cast": [
        {"name": "Mary Anning", "role": "the hero, a brave and curious girl who sells fossils by the sea"},
        {"name": "Joseph Anning", "role": "her older brother, who spots the first skull"},
        {"name": "Elizabeth Philpot", "role": "a fossil collector who becomes Mary's friend and teacher"},
    ],
    "rules": ["Every episode ends on a question a kid wants answered",
              "Only true events, told simply",
              "No scary deaths on screen; danger is the storm and the cliffs"],
    "arcs": [
        {"title": "The Sea Dragon", "episodes": [
            {"title": "The Cliff After the Storm", "cliffhanger": "Joseph finds a skull with a long, toothy snout."},
            {"title": "A Crocodile in the Rock?", "cliffhanger": "The rest of the body is missing."},
            {"title": "A Year of Digging", "cliffhanger": "Mary's hammer hits something huge."},
            {"title": "The Ichthyosaur", "cliffhanger": "A rich man offers to buy it, but is it a fair price?"},
            {"title": "Sold to the Museum", "cliffhanger": "Nobody writes Mary's name on the label."},
        ]},
        {"title": "Nobody Believes Her", "episodes": [
            {"title": "The Landslide", "cliffhanger": "Mary's dog Tray is caught under the falling rocks."},
            {"title": "The Long Neck", "cliffhanger": "A famous scientist says her plesiosaur is fake."},
            {"title": "The Letter from Paris", "cliffhanger": "The scientists meet to decide who is right."},
            {"title": "Proved Right", "cliffhanger": "Mary finds bones with wings."},
            {"title": "The Flying Dragon", "cliffhanger": "Will the world finally remember her name?"},
        ]},
    ],
}

SCRIPT = {
    "title": "Mary Anning, the girl who found a sea dragon",
    "lines": [
        {"beat": "Hook", "say": "Two hundred years ago, a twelve year old girl found a dragon in a cliff.",
         "screen": "A small girl with a hammer looks up at a huge stormy cliff"},
        {"beat": "The picture", "say": "Its skull was as long as she was tall, with rows of pointy teeth.",
         "screen": "The skull pokes out of the rock next to Mary, same height"},
        {"beat": "Who and how much", "say": "Her name was Mary Anning, and her family sold fossils to buy bread.",
         "screen": "Mary at a little seaside table with shells and fossils for sale"},
        {"beat": "Rehook", "say": "But this was no crocodile. Nobody had ever seen this animal before.",
         "screen": "Grown-ups in top hats scratch their heads around the skeleton"},
        {"beat": "The turn", "say": "It was an ichthyosaur, a giant fish lizard that swam in the sea with the dinosaurs.",
         "screen": "The bones turn into a swimming ichthyosaur in a blue sea"},
        {"beat": "Cliffhanger", "say": "So why did the scientists of London refuse to write her name down?",
         "screen": "A museum label with an empty space where her name should be"},
    ],
}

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


def _design(describe: str) -> Dict[str, Any]:
    tag = hashlib.sha1(describe.encode()).hexdigest()[:10]
    previews = []
    for i, secs in enumerate((6.4, 7.1, 5.8)):
        pid = f"fake{tag}{i}"
        previews.append({"id": pid, "file": write_voice(f"design-{pid}"), "seconds": secs})
    return {"ok": True, "text": "Once upon a time, in a little house at the edge of the woods, "
                                "there lived a curious girl who loved to ask questions.",
            "previews": previews}


_ideas = itertools.cycle(range(len(IDEAS)))
_ideas_lock = threading.Lock()


def _slug_from(argv: List[str]) -> str:
    try:
        return argv[argv.index("create") + 1]
    except (ValueError, IndexError):
        return "dinosaurs-for-kids"


def _propose(params: Dict[str, Any]) -> Dict[str, Any]:
    count = int(params.get("count") or 3)
    avoid = {str(a).strip().lower() for a in (params.get("avoid") or [])}
    ideas = []
    with _ideas_lock:
        for _ in range(len(IDEAS)):
            if len(ideas) == count:
                break
            topic, why = IDEAS[next(_ideas)]
            if topic.lower() not in avoid:
                ideas.append({"topic": topic, "why": why})
    return {"ok": True, "ideas": ideas, "added": len(ideas) if params.get("add") else 0}


def result(name: str, params: Dict[str, Any], spec: actions.Spec) -> Dict[str, Any]:
    p = params if isinstance(params, dict) else {}
    s = p.get("slug") or "dinosaurs-for-kids"
    if name == "detect":
        return {"ok": True, "docker": True, "docker_running": True, "compose_version": "2.29.1",
                "ram_gb": 8, "cpus": 8, "claude_on_path": True, "env_file": False, "image_built": False,
                "stack_running": False}
    if name == "auth_status":
        return {"ok": True, "secrets": {}}
    if name == "claude_login":
        return {"ok": True, "how": "plan"}
    if name == "up":
        return {"ok": True, "checks": []}
    if name == "looks":
        return {"ok": True, "looks": LOOKS}
    if name == "skills":
        return {"ok": True, "skills": [{"name": "directing-stickman-videos",
                                        "path": "~/.claude/skills/directing-stickman-videos"}]}
    if name == "voices":
        return {"ok": True, "voices": VOICES}
    if name == "channel_create":
        return {"ok": True, "channel": _slug_from(spec.argv), "created": True, "enabled": False,
                "format": p.get("format"), "look": p.get("look") or "midnight"}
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
    if name == "sample":
        return {"ok": True, "channel": s, "script": {"title": SCRIPT["title"],
                                                     "lines": [dict(x) for x in SCRIPT["lines"]]}}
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
    if name == "save_eleven":
        return {"ok": True, "saved": ["ELEVENLABS_API_KEY", "TTS_PROVIDER"], "changed": ["TTS_PROVIDER"]}
    return {"ok": True}          # init, save_key, postiz_*


def job(name: str, params: Dict[str, Any], spec: actions.Spec) -> Callable[[Callable[[str], None]], Dict[str, Any]]:
    """The function a fake Job runs: wait, log a few lines, return the canned result."""
    def run(note: Callable[[str], None]) -> Dict[str, Any]:
        lines = LOGS.get(name) or ["working", "done"]
        total = SLOW.get(name, 1.5) * SCALE
        for line in lines:
            time.sleep(total / len(lines))
            note(line.replace("<slug>", _slug_from(spec.argv)))
        data = result(name, params, spec)
        if spec.parse:
            data = spec.parse(data)
        return data
    return run
