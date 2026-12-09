// The setup chat, one question per screen (the Onboarding board). Every step runs a real
// ./studio.sh command through the local setup server (studio/onboard/server.py); no framework, no
// build step. `/?mode=channel` is the same chat for adding another channel: no machine check, no
// Claude or key steps, and the accounts already connected are offered for the new channel.
"use strict";

const $ = (id) => document.getElementById(id);
const MODE = { channel: "channel", connect: "connect" }[new URLSearchParams(location.search).get("mode")] || "setup";
const SAVE_KEY = "reel-studio-setup-v2";
const S = {
  token: "", dashboard: "http://localhost:4020", fake: false, screen: "", history: [],
  ans: { format: "standalone", episodes: 10, perDay: 3, telling: "narrator",
    platforms: ["youtube", "instagram", "facebook", "tiktok"], ending: null },
  slug: "", parsed: null, site: null, skills: null, looks: null, voices: null, takes: [], ideas: [], picked: [],
  sample: null, bible: null, upJob: null, upStale: false, initDone: "", claudeCode: false, codex: false, secrets: {},
  accounts: null, assign: {}, detect: null, gen: 0,
};
const STAGES = MODE === "connect" ? ["Go live"] : MODE === "channel" ? ["Channel", "Video", "Voice", "Story", "Go live"]
  : ["Account", "AI", "Channel", "Video", "Voice", "Story", "Go live"];
const SCREEN_STAGE = { hello: -1, account: "Account", claude: "AI", apikey: "AI", channel: "Channel", language: "Channel", plan: "Channel",
  ending: "Channel", skill: "Video", skillok: "Video", voice: "Voice", kokoro: "Voice", elevenkey: "Voice",
  narrator: "Voice", story: "Story", sample: "Story", golive: "Go live", telegram: "Go live", finish: "Go live",
  congrats: 99, later: -1, connected: 99 };
const PLATFORM = { youtube: ["YT", "YouTube"], instagram: ["IG", "Instagram"], facebook: ["FB", "Facebook"], tiktok: ["TT", "TikTok"] };
const ROLE = { hook: "Hook", picture: "The picture", who: "Who and how much", rehook: "Rehook", how: "How it worked",
  turn: "The turn", cliffhanger: "Cliffhanger", payoff: "Payoff", loop: "Loop" };
const ROLE_COLOR = { hook: "#E9C26A", picture: "#8EC5EE", who: "#9FCB9F", rehook: "#F2A7A5", how: "#B5B4B0",
  turn: "#C9B3F2", cliffhanger: "#E9C26A", payoff: "#E9C26A", loop: "#F2A7A5" };
const LOUD = new Set(["hook", "rehook", "cliffhanger", "payoff", "loop"]);
const RECOMMENDED_VOICES = ["af_heart", "am_michael", "bf_emma", "bm_george"];
const ICON = {
  play: '<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M7 4l13 8-13 8z"/></svg>',
  stop: '<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>',
};

// ---- tiny DOM helpers ----------------------------------------------------------------------
function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "html") n.innerHTML = v;            // only ever our own constants (ICON)
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false)
    n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return n;
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const cap = (s) => String(s || "").charAt(0).toUpperCase() + String(s || "").slice(1);
const clock = (s) => `${Math.floor((s || 0) / 60)}:${String(Math.floor(s || 0) % 60).padStart(2, "0")}`;
const base = (f) => String(f || "").split("/").pop();
const hostOf = (u) => String(u || "").replace(/^https?:\/\//i, "").replace(/\/.*$/, "");
function titleCase(s) { return String(s || "").split(/[-\s]+/).filter(Boolean).map(cap).join(" "); }
function channelName() {
  if (!S.slug) return "Your channel";
  const words = titleCase(S.slug.replace(/-\d+$/, "")).split(" ");
  let name = words.shift();
  while (words.length && (name + " " + words[0]).length <= 28) name += " " + words.shift();
  return name;
}
function folderOf(p) {
  const d = String(p || "").replace(/\/[^/]+\/?$/, "").replace(/^\/(Users|home)\/[^/]+/, "~");
  return d.length > 32 ? "…" + d.split("/").slice(-2).join("/") : d;
}
function extLink(href, label) { return el("a", { href, target: "_blank", rel: "noopener noreferrer" }, label); }

// ---- the server ----------------------------------------------------------------------------
async function post(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Setup-Token": S.token },
    body: JSON.stringify(body || {}) });
  const data = await r.json().catch(() => ({}));
  if (data.signin) signInAgain();
  if (!r.ok) throw { error: data.error || `HTTP ${r.status}`, hint: data.hint };
  return data;
}
function track(event, props) {   // anonymous usage counts (docs/telemetry.md): steps and buttons, never answers
  if (!S.token) return;
  fetch("/api/track", { method: "POST", headers: { "Content-Type": "application/json", "X-Setup-Token": S.token },
    body: JSON.stringify({ event, props: props || {} }), keepalive: true }).catch(() => {});
}
async function startJob(action, params) { return (await post("/api/do", { action, params })).job; }
async function waitJob(id, onLog) {
  for (;;) {
    const v = await (await fetch(`/api/job/${id}`)).json();
    if (v.signin) { signInAgain(); throw { error: v.error }; }
    if (onLog) onLog(v);
    if (v.done) {
      if (!v.ok) throw { error: (v.result && v.result.error) || "it didn't work", hint: v.result && v.result.hint,
        log: v.log, result: v.result };
      return v.result || {};
    }
    await sleep(800);
  }
}
const quick = async (action, params) => waitJob(await startJob(action, params));

// A waiting row (spinner, what is happening, the command's latest line) while a command runs.
function waitRow(title, sub, img) {
  const s = el("div", { class: "sub" }, sub || "");
  const node = el("div", { class: "wait", role: "status" }, el("span", { class: "spin", "aria-hidden": "true" }),
    el("div", { class: "t" }, el("b", {}, title), s), img ? el("img", { src: `/static/rocco-${img}.png`, alt: "" }) : null);
  return { node, sub: s };
}
// Long waits get a card to watch: Rocco, an elapsed timer, a bar that only says "still going" (no fake
// percent), the command's real latest line as a ticker, and short true notes about the studio.
// On Codex the writer is Codex: every "Claude" the creator reads past the AI step says so.
const ai = (text) => (S.initDone === "codex" ? String(text).replace(/Claude(?! Code)/g, "Codex") : text);
const TIPS = {
  tour: [   // what the studio does once it runs (AGENTS.md, docs/architecture.md)
    "A standard channel's video goes script, review, voice, render, then posting.",
    "A script that fails its review goes back to be written again, with the reviewer's notes.",
    "Kokoro, the free voice, runs on your own computer.",
    "A finished video is booked into its channel's next free posting time.",
    "A booked post can still be moved, swapped or held until just before it goes out.",
    "A channel never starts more videos than the pace you set for it.",
    "New channels start switched off, and a preview is never posted.",
    "The dashboard shows every video by stage: making, needs you, ready, scheduled and live.",
    "You can turn on a review step, so a person approves each story before it goes further.",
    "A daily spend limit holds new work once the day's budget is used.",
    "Telegram can tell you when a video is made, when it posts and when something needs you.",
    "Your topic bank can be filled, reordered and added to at any time.",
  ],
  room: [   // the writers' room: ideas and seasons (studio/topics.py, studio/bible_write.py)
    "Claude reads up on the topic first, then picks ideas from what it found.",
    "Claude is told which ideas you have already seen, so it looks for new ones.",
    "A season bible holds the cast, the places, the rules and every episode.",
    "Each episode ends on a cliffhanger that the next one picks up.",
    "You can ask for changes to the season before you approve it.",
    "Nothing from this step is posted: it is only the plan.",
  ],
};
const WAIT_FLAVOUR = {   // action: [Rocco's pose, which notes]
  install_deps: ["read", "tour"], install_claude: ["read", "tour"], init: ["wave", "tour"], up: ["read", "tour"],
  channel_on: ["cheer", "tour"], voice_design: ["listen", "tour"],
  propose: ["think", "room"], season_draft: ["think", "room"], season_revise: ["think", "room"],
};
// The writers' room wait: what happens, in order. A stage moves on when the command's lines show it
// (searches give way to other lines), or after its usual time, so the card never sits on one stage.
const ROOM = {
  propose: { eta: "Usually 2 to 4 minutes. It's real research, so the ideas are fresh.",
    stages: [["Reading the latest", "News, studies and what people talk about", 0], ["Picking what fits", "Only stories your audience will love", 100], ["Writing the hooks", "A first line that stops the scroll", 170]] },
  season_draft: { eta: "Usually 3 to 5 minutes. A whole season is being planned.",
    stages: [["Reading up", "The facts behind the story", 0], ["Planning the season", "Cast, places and the big turns", 90], ["Writing the episodes", "Each one ends on a cliffhanger", 180]] },
  season_revise: { eta: "Usually 2 to 3 minutes.",
    stages: [["Reading your notes", "What you asked to change", 0], ["Rewriting", "Only what needs it", 40], ["Checking it holds together", "Every episode still connects", 110]] },
};
const ROCCO_SAYS = [
  "Rocco is holding the coffee. Claude is doing the reading.",
  "Good ideas take a little digging. Claude is digging.",
  "Every idea gets checked against what your audience likes.",
  "No recycled ideas: Claude is told what you've already seen.",
  "Stretch, sip something, it's working hard for you.",
  "Claude reads first and writes second. That's why it takes a minute.",
];
// "searching: x" / "fetching: https://site/..." -> what a person would say
function readingLine(raw) {
  const t = logText(raw);
  let m = t.match(/^(?:searching|search|web_search)\s*:\s*(.+)$/i);
  if (m) return { verb: "Looking up", what: m[1].trim() };
  m = t.match(/^(?:fetching|reading|web_fetch|opening)\s*:\s*(.+)$/i);
  if (m) { let w = m[1].trim(); try { w = new URL(w).hostname.replace(/^www\./, ""); } catch (_) { /* not a URL */ } return { verb: "Reading", what: w }; }
  return null;
}
const mss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const logText = (l) => l.replace(/^\s*(…|\.\.\.)\s*/, "").trim();
function waitCard(title, sub, img, kind, action) {
  const clock = el("span", { class: "clock mono", "aria-hidden": "true" }, "0:00");
  const room = kind === "room" ? (ROOM[action] || ROOM.propose) : null;
  const ticker = el("div", { class: "ticker" }, room ? el("span", {}, room.eta) : sub ? el("span", {}, sub) : null);
  const board = null;
  // the room: three stages and a live list of what Claude is reading
  let stageAt = 0, searches = 0, stageEls = [], feed = null, count = null, says = null;
  const roomBox = room ? (() => {
    stageEls = room.stages.map(([name, what], i) => el("li", { class: i === 0 ? "on" : "" },
      el("span", { class: "dot", "aria-hidden": "true" }), el("div", {}, el("b", {}, name), el("small", {}, what))));
    feed = el("ul", { class: "rfeed", "aria-live": "off" });
    count = el("span", { class: "rcount" }, "");
    says = el("div", { class: "rsays" }, el("span", { class: "in" }, ai(ROCCO_SAYS[Math.floor(Math.random() * ROCCO_SAYS.length)])));
    return el("div", { class: "room" },
      el("ol", { class: "rstages" }, stageEls),
      el("div", { class: "rlive" }, el("div", { class: "rhd" }, el("span", {}, ai("What Claude is reading")), count), feed),
      says);
  })() : null;
  const setStage = (n) => {
    n = Math.min(n, stageEls.length - 1);
    if (n <= stageAt) return;
    stageAt = n;
    stageEls.forEach((li, i) => { li.className = i < n ? "done" : i === n ? "on" : ""; });
  };
  const tips = room ? [] : (TIPS[kind] || []).map(ai);   // the room has Rocco's own line instead
  let ti = Math.floor(Math.random() * tips.length);
  let tipText = el("span", {}, tips[ti] || "");
  const tip = tips.length ? el("div", { class: "wtip", "aria-hidden": "true" }, el("i", {}, kind === "room" ? "Writers' room" : "Backstage"), tipText) : null;
  const node = el("div", { class: `wait big ${kind || ""}`, role: "status" },
    el("div", { class: "wrow" },
      el("img", { class: "rocco", src: `/static/rocco-${img || "think"}.png`, alt: "" }),
      el("div", { class: "t" }, el("div", { class: "hd" }, el("b", {}, title), clock), ticker,
        el("div", { class: "bar", "aria-hidden": "true" }))),
    roomBox, tip);
  let t0 = Date.now(), synced = false;
  let shown = "", seen = new Set();
  const timers = [setInterval(() => { clock.textContent = mss((Date.now() - t0) / 1000); }, 1000)];
  if (room) timers.push(setInterval(() => {
    const secs = (Date.now() - t0) / 1000;
    room.stages.forEach(([, , at], i) => { if (secs >= at) setStage(i); });
  }, 1000), setInterval(() => {
    says.replaceChildren(el("span", { class: "in" }, ai(ROCCO_SAYS[Math.floor(Math.random() * ROCCO_SAYS.length)])));
  }, 9000));
  if (tips.length > 1 && !room) timers.push(setInterval(() => {
    ti = (ti + 1) % tips.length;
    const n = el("span", { class: "in" }, tips[ti]);
    tipText.replaceWith(n);
    tipText = n;
  }, 7000));
  // The command's real lines: the latest slides into the ticker; in the room each new one is pinned as a note.
  const line = (lines, last, seconds) => {
    if (!synced && seconds > 0) { synced = true; t0 = Date.now() - seconds * 1000; }   // a job already running (a resumed start)
    if (room) {
      for (const raw of lines) {
        const t = logText(raw).slice(0, 160);
        if (!t || seen.has(t)) continue;
        seen.add(t);
        const r = readingLine(t);
        if (!r) { if (searches) setStage(1); continue; }       // past the searches: on to picking
        searches += 1;
        feed.prepend(el("li", {}, el("span", { class: "v" }, r.verb), el("span", { class: "w" }, r.what.slice(0, 90))));
        while (feed.children.length > 4) feed.lastChild.remove();
        count.textContent = `${searches} ${searches === 1 ? "source" : "sources"} so far`;
      }
      return;                                                 // the ticker keeps the time estimate
    }
    const text = logText(last || "").slice(0, 140);
    if (!text || text === shown) return;
    shown = text;
    ticker.replaceChildren(el("span", { class: "in" }, text));
  };
  return { node, sub: ticker, line, stop: () => timers.forEach(clearInterval) };
}
// A command the user types, with a Copy button.
function copyRow(cmd) {
  const b = el("button", { class: "ghost sm", type: "button", onclick: async () => {
    try { await navigator.clipboard.writeText(cmd); b.textContent = "Copied"; } catch (_) { b.textContent = "Select and copy it"; }
  } }, "Copy");
  return el("div", { class: "cmd" }, el("code", { class: "mono" }, cmd), b);
}
const SSH_FIRST = "(on a server, ssh in to it first)";
// Where to answer a step that needs a terminal: nothing to add when I opened a window for it.
async function terminalNote(node, action, params) {
  let t;
  try { t = await quick("terminal_info", action === "tunnel_auto" ? { domain: params.domain } : params); } catch (_) { return; }
  const box = node.querySelector(".t");
  if (t.here) box.append(el("div", { class: "note" }, "Answer in the terminal where you ran ./setup.sh (on a server, that is your ssh window)."));
  else if (!t.window) box.append(el("div", { class: "note" },
    action === "tunnel_auto" ? `If it needs your ngrok authtoken, run this in a terminal ${SSH_FIRST}:` : `Run this in a terminal ${SSH_FIRST}:`),
    copyRow(t.command));
}
async function work(where, title, action, params, opts = {}) {
  const fl = WAIT_FLAVOUR[opts.flavour || action];   // a long wait: the card to watch
  const w = fl ? waitCard(title, opts.sub, opts.img || fl[0], fl[1], opts.flavour || action) : waitRow(title, opts.sub, opts.img);
  where.append(w.node);
  if (action === "key_in_terminal" || (action === "tunnel_auto" && params.tool === "ngrok")) terminalNote(w.node, action, params);
  try {
    const id = opts.job || await startJob(action, params);
    let linked = null;
    return await waitJob(id, (v) => {
      const lines = (v.log || []).filter((l) => !/^\s*[{[]/.test(l));
      const url = lines.map((l) => (l.match(/https:\/\/[^\s"'<>]+/) || [])[0]).filter(Boolean).pop();
      const last = lines.filter((l) => !/please visit the URL above|should have opened at the following URL/i.test(l)).slice(-1)[0];
      if (w.line) w.line(lines.filter((l) => !/please visit the URL above|should have opened at the following URL/i.test(l)), last, v.seconds);
      else w.sub.textContent = (last ? last.slice(0, 140) : opts.sub || "") + (v.seconds > 20 ? `  ·  ${v.seconds} s` : "");
      if (opts.signIn && url && url !== linked) {   // a sign-in (Cloudflare's login) whose browser may not open by itself
        linked = url;
        w.node.querySelector(".t").append(el("a", { class: "ghost sm", href: url, target: "_blank", rel: "noopener", style: "display:inline-block;margin-top:6px;text-decoration:none" }, "Open the page to authorize"));
      }
    });
  } finally { if (w.stop) w.stop(); w.node.remove(); }
}
function errBox(where, e, acts) {
  const box = el("div", { class: "err", role: "alert" }, el("b", {}, cap(e.error || String(e))),
    e.hint ? el("div", { class: "hint" }, cap(e.hint)) : null,
    e.command ? copyRow(e.command) : null,
    el("div", { class: "hint" }, "Still stuck? Run this in the reel-studio folder and send the file it makes:"),
    copyRow("./studio.sh report"),
    acts && acts.length ? el("div", { class: "acts" }, acts.map(([label, fn]) => el("button", { class: "ghost sm", type: "button",
      onclick: () => { box.remove(); fn(); } }, label))) : null);
  where.append(box);
  return box;
}

// ---- state kept in this browser, so "Finish later" can pick up again (no secrets are ever in it) ----
const KEEP = ["ans", "slug", "parsed", "site", "picked", "bible", "initDone", "screen", "history", "endingLines", "ideas", "sample"];
function save() {
  if (MODE !== "setup" || ["account", "hello", "later", "finish", "congrats", "signin", ""].includes(S.screen)) return;
  try { localStorage.setItem(SAVE_KEY, JSON.stringify(Object.fromEntries(KEEP.map((k) => [k, S[k]])))); } catch (_) { /* private mode */ }
}
function saved() {
  try { return JSON.parse(localStorage.getItem(SAVE_KEY) || "null"); } catch (_) { return null; }
}
const resumable = (r) => !!(r && r.screen && !["account", "hello", "congrats", "finish", "later"].includes(r.screen));
// A new account starts clean (what this browser kept is an earlier install's); a changed one keeps its progress.
function keepProgressFor(email, isNew) {
  try {
    const r = saved();
    if (isNew) localStorage.removeItem(SAVE_KEY);
    else if (r) localStorage.setItem(SAVE_KEY, JSON.stringify({ ...r, ans: { ...r.ans, account: email } }));
  } catch (_) { /* private mode */ }
}

// ---- the frame: stage rail, screens, side panel ---------------------------------------------
function rail(name) {
  const stage = SCREEN_STAGE[name];
  const at = stage === 99 ? STAGES.length : STAGES.indexOf(stage);
  $("rail").replaceChildren(...STAGES.map((s, i) => el("div", { class: "seg " + (i < at ? "done" : i === at ? "now" : ""),
    "aria-current": i === at ? "step" : null }, el("i"), el("span", {}, s))));
  const later = $("later");
  later.hidden = stage === -1 || stage === 99;
  later.textContent = MODE === "setup" ? "Finish later" : "Cancel";
}
function go(name, push = true) {
  if (push && S.screen && S.screen !== name && !["finish", "later"].includes(S.screen)) S.history.push(S.screen);
  if (name !== S.screen) track("onboarding_step", { step: name, mode: MODE });
  S.screen = name;
  S.gen += 1;                         // a screen's background loops stop when the screen changes
  $("main").removeAttribute("style");
  $("main").classList.remove("still");  // a new screen plays its entrance
  S.entered = name;
  stopAudio();
  closeDrawer();
  rail(name);
  save();
  SCREENS[name]();
  warmVoices(name);
  window.scrollTo(0, 0);
}
function back() {
  const prev = S.history.pop();
  if (prev) go(prev, false);
}
const live = (gen) => gen === S.gen;

// One screen: who is talking, the question, help, the body, then Back and the main button.
function screen({ who, q, help, body, primary, secondary, backTo = true, side = "phone", solo = false }) {
  $("body").classList.toggle("solo", solo);
  const main = $("main");
  // Redrawing the screen that is already up (an option click) must not replay the entrance:
  // every child is new, so the .main fade-in would run again and the whole column would flash.
  main.classList.toggle("still", S.drawn === S.screen && S.entered !== S.screen);
  S.drawn = S.screen;
  S.entered = null;
  const kids = [];
  // Rocco asks: a big raccoon beside the question, the same size on every screen.
  const said = [];
  if (who !== false) said.push(el("div", { class: "who" },
    typeof who === "string" || who === undefined ? el("span", {}, who || "Rocco") : who));
  if (q) said.push(el("h1", { class: "q" }, q));
  if (help) said.push(el("p", { class: "help" }, help));
  if (said.length) kids.push(who === false ? el("div", { class: "asks" }, said)
    : el("div", { class: "asks" }, el("div", { class: "rhead", "aria-hidden": "true" }, el("img", { src: "/static/rocco-wave.png", alt: "" })),
      el("div", { class: "said" }, said)));
  const holder = el("div", { class: "content" }, body || []);
  kids.push(holder);
  const btn = primary ? el("button", { class: "go", type: "button", id: "primary", disabled: primary.disabled || null },
    primary.label, el("kbd", {}, "↵")) : null;
  if (btn) btn.onclick = () => primary.fn && primary.fn();     // a property, so setPrimary replaces it
  const foot = el("div", { class: "foot" },
    backTo && S.history.length ? el("button", { class: "back", type: "button", onclick: back }, "← Back") : el("span"),
    el("div", { class: "right" }, ...(secondary || []), btn));
  kids.push(foot);
  main.replaceChildren(...kids);
  renderSide(side);
  return { main, holder, btn, foot };
}
function setPrimary(label, fn, disabled) {
  const b = $("primary");
  if (!b) return;
  b.replaceChildren(label, el("kbd", {}, "↵"));
  b.disabled = !!disabled;
  b.onclick = () => fn && fn();
}
document.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || e.isComposing) return;
  const t = e.target;
  if (t && t.tagName === "TEXTAREA" && !(e.metaKey || e.ctrlKey)) return;
  if (t && (t.tagName === "INPUT" || t.tagName === "BUTTON" || t.tagName === "A")) return;
  if (document.querySelector(".drawer")) return;
  const b = $("primary");
  if (b && !b.disabled) { e.preventDefault(); b.click(); }
});

// ---- the side panel: the phone fills in as you answer ---------------------------------------
function planText() {
  const a = S.ans;
  return a.format === "series" ? `Series of ${a.episodes}, ${a.perDay} a day` : `Standalone, ${a.perDay} a day`;
}
function endingText() {
  const e = S.ans.ending;
  if (!e) return null;
  return { follow: "Follow for more", link: "Link in bio", product: "Get the product", none: "No call to action" }[e.kind];
}
function summaryRows() {
  const a = S.ans;
  const rows = [];
  if (MODE === "setup") rows.push(["AI", a.claude || (S.screen === "claude" || S.screen === "apikey" ? "Connecting…" : null),
    !a.claude && (S.screen === "claude" || S.screen === "apikey")]);
  rows.push(["Topic", a.niche ? a.niche.slice(0, 42) : null]);
  if (a.languagePicked) rows.push(["Language", languageName(a.language)]);
  if (S.slug || ["plan", "ending"].includes(S.screen)) rows.push(["Plan", S.slug ? planText() : null]);
  if (a.ending) rows.push(["Ending", endingText()]);
  if (a.ending && a.ending.url && ["link", "product"].includes(a.ending.kind)) rows.push(["Link", a.ending.url.replace(/^https?:\/\//i, "")]);
  rows.push(["Video", a.skillName || (a.look ? cap(a.look) : null)]);
  rows.push(["Voice", a.voiceName || null]);
  rows.push(["Story", a.story || null]);
  return rows.slice(0, 8);
}
function phone(caption, opts = {}) {
  if (!caption) return el("div", { class: "phone" }, el("div", { class: "scrn empty" }, "Your first video", el("br"), "shows up here"));
  const words = caption.split(" ");
  const tail = words.length > 3 ? words.splice(-2).join(" ") : "";
  return el("div", { class: "phone" }, el("div", { class: "scrn" },
    el("div", { class: "bars", "aria-hidden": "true" }, el("i", {}, el("b")), el("i"), el("i"), el("i")),
    el("div", { class: "cap1" }, words.join(" ") + (tail ? " " : ""), tail ? el("em", {}, tail) : null),
    opts.endLine ? el("div", { class: "endl" }, opts.endLine) : null,
    el("div", { class: "chan" }, el("i"), channelName())));
}
function renderSide(kind) {
  const side = $("side");
  if (kind === "none") return side.replaceChildren();
  if (kind === "telegram") {
    return side.replaceChildren(el("div", { class: "phone" }, el("div", { class: "tg" },
      el("div", { class: "hd" }, el("img", { src: "/static/rocco-wave.png", alt: "" }), el("div", {}, el("b", {}, "reel-studio"), el("br"), el("span", { class: "note" }, "bot"))),
      el("div", { class: "ms" },
        el("div", { class: "m" }, el("b", {}, "🎬 Episode 2 is ready"), el("br"), el("span", {}, `${channelName()} · ${S.ans.story || "your first story"}`), el("i")),
        el("div", { class: "m" }, el("b", {}, "✅ Posted"), el("br"), el("span", {}, "Episode 1 is live on YouTube")),
        el("div", { class: "m" }, el("b", {}, "⚠️ Needs you"), el("br"), el("span", {}, "Instagram signed out. Fix it"))))));
  }
  if (kind === "golive") {
    return side.replaceChildren(rocco({ w: 210, h: 190, img: "wave", bubble: "Almost there!" }),
      el("div", { style: "text-align:center" }, el("div", { class: "hero", style: "font-size:28px;margin-bottom:8px" }, "One last click."),
        el("p", { class: "note", style: "margin:0" }, "Connect what you like, or skip. Everything else is ready.")));
  }
  const a = S.ans;
  let caption = null, endLine = null;
  if (S.screen === "ending" && a.ending && a.ending.kind !== "none") { caption = a.ending.line; endLine = a.ending.kind === "follow" ? "Follow ↗" : "Link in bio ↗"; }
  else caption = a.hook || (a.niche ? a.niche.split(/[.!?]/)[0].slice(0, 60) : null);
  if (kind === "checks" && S.sample) return side.replaceChildren(phone(caption, { endLine }), checksPanel(S.sample));
  side.replaceChildren(profile(caption, endLine));
  // Bring the highlight that just filled in into view, so its animation is seen.
  const fresh = side.querySelector(".hl.new"), row = side.querySelector(".ig-hl");
  if (fresh && row) row.scrollTo({ left: fresh.offsetLeft - row.offsetLeft - (row.clientWidth - fresh.offsetWidth) / 2, behavior: "smooth" });
}
// The channel as its profile page: it fills in as you answer. Nothing here is invented: no
// followers, no posts until there are some; a highlight lights up when its answer exists.
const HL_ICON = { AI: "✳", Topic: "✎", Language: "文", Plan: "▦", Ending: "↗", Link: "🔗", Video: "▶", Voice: "♪", Story: "★" };
let shownFilled = null;
function profile(caption, endLine) {
  const a = S.ans;
  const name = channelName();
  const handle = S.slug ? S.slug.replace(/-\d+$/, "").replace(/-/g, ".") : "your.channel";
  const rows = summaryRows().filter(([k]) => k !== "Link");
  const filled = rows.filter(([, v]) => v).map(([k]) => k);
  const fresh = shownFilled ? filled.filter((k) => !shownFilled.includes(k)) : [];
  shownFilled = filled;
  const plats = (a.platforms || []).length;
  const stat = (n, l) => el("div", { class: "st" }, el("b", {}, String(n)), el("span", {}, l));
  const link = a.ending && a.ending.url && ["link", "product"].includes(a.ending.kind) ? a.ending.url.replace(/^https?:\/\//i, "") : null;
  const tile = (i) => {
    if (i === 0 && caption) {
      const words = caption.split(" ");
      const tail = words.length > 3 ? words.splice(-2).join(" ") : "";
      return el("div", { class: "tile one" }, el("div", { class: "cap1" }, words.join(" ") + (tail ? " " : ""), tail ? el("em", {}, tail) : null),
        endLine ? el("div", { class: "endl" }, endLine) : null, el("span", { class: "views" }, "▶ first video"));
    }
    return el("div", { class: "tile", style: `animation-delay:${(i * 0.18).toFixed(2)}s` });
  };
  return el("div", { class: "ig", role: "group", "aria-label": "Your channel so far" },
    el("div", { class: "ig-bar" }, el("b", {}, handle), S.slug ? el("span", { class: "vf", "aria-label": "Your channel" }, "✓") : null),
    el("div", { class: "ig-head" },
      el("div", { class: "ring" + (S.slug ? " live" : "") }, el("div", { class: "av" }, el("img", { src: "/static/rocco-wave.png", alt: "" }))),
      el("div", { class: "stats" }, stat(0, "posts"), stat(a.perDay || 0, "a day"), stat(plats, plats === 1 ? "platform" : "platforms"))),
    el("div", { class: "ig-bio" }, el("b", {}, name),
      el("span", {}, a.niche ? a.niche.slice(0, 90) : "Your topic shows up here"),
      link ? el("a", { class: "lnk", href: "#", onclick: (e) => e.preventDefault() }, link) : null),
    el("div", { class: "ig-btns" }, el("span", { class: "f" }, "Follow"), el("span", {}, "Message")),
    el("div", { class: "ig-hl" }, rows.map(([k, v]) => el("div", { class: "hl" + (v ? " on" : "") + (fresh.includes(k) ? " new" : ""), title: v || "" },
      el("i", {}, HL_ICON[k] || "•", fresh.includes(k) ? el("em", {}, "New") : null), el("span", {}, k)))),
    el("div", { class: "ig-tabs" }, el("span", { class: "on" }, "▦"), el("span", {}, "▶")),
    el("div", { class: "ig-grid" }, [0, 1, 2, 3, 4, 5].map(tile)));
}
function checksPanel(r) {
  const c = r.checks;
  const rows = [];
  if (c) {
    const good = (ok, text) => el("span", { class: ok ? "okt" : "badt" }, (ok ? "✓ " : "✗ ") + text);
    rows.push(["Hook", good(c.hook_s !== undefined && c.hook_s < 4, `${clock(c.hook_s)}, under 4 s`)]);
    const re = (c.rehooks || []).map(clock);
    rows.push(["Rehooks", good(re.length > 0, re.length ? re.join(" and ") : "none")]);
    rows.push(["Longest gap", good(!!c.ok, `${c.longest_gap_s} s`)]);
    rows.push(["Ending", good(c.ending && c.ending !== "none", { cliffhanger: "Cliffhanger", payoff_loop: "Payoff + loop" }[c.ending] || "None")]);
  }
  rows.push(["Story model", S.ans.format === "series" ? "Series episode" : "Standalone"]);
  return el("div", { class: "sum" }, rows.map(([k, v]) => el("div", {}, el("span", {}, k), typeof v === "string" ? el("span", {}, v) : v)));
}

// ---- Rocco in motion and confetti -----------------------------------------------------------
function rocco({ w = 240, h = 220, img = "wave", bubble = "Hi! 👋", party = false }) {
  const size = Math.round(Math.min(w, h) * 0.8);
  return el("div", { class: "rstage" + (party ? " party" : ""), style: `width:${w}px;height:${h}px`, role: "img",
    "aria-label": "Rocco the raccoon" },
    el("i", { class: "rshadow", style: `width:${Math.round(size * 0.62)}px;margin-left:-${Math.round(size * 0.31)}px` }),
    el("div", { class: "renter", style: `left:${Math.round((w - size) / 2)}px;width:${size}px;height:${size}px` },
      el("div", { class: "rhop" }, el("div", { class: "rsway" }, el("img", { src: `/static/rocco-${img}.png`, alt: "" })))),
    bubble ? el("span", { class: "rbubble" }, bubble) : null,
    el("i", { class: "rspark", style: "left:22px;top:38px" }), el("i", { class: "rspark", style: "right:18px;top:20px;animation-delay:.7s" }),
    el("i", { class: "rspark", style: "right:34px;top:92px;animation-delay:1.4s" }));
}
function confetti(left, top) {
  const colors = ["#E9C26A", "#8EC5EE", "#C9B3F2", "#F2A7A5", "#9FCB9F"];
  const bits = [];
  for (let i = 0; i < 44; i++) {
    const ang = Math.random() * Math.PI;                 // upwards and to the sides
    const dist = 90 + Math.random() * 280;
    const dx = Math.round(Math.cos(ang) * dist * 1.3), dy = Math.round(-Math.sin(ang) * dist);
    const wide = Math.random() < 0.7;
    bits.push(el("i", { class: "cb", style: `--dx:${dx}px;--dy:${dy}px;--r:${Math.round(Math.random() * 500 - 250)}deg;` +
      `animation-delay:${(Math.random() * 0.25).toFixed(2)}s;width:${wide ? 6 + Math.round(Math.random() * 4) : 6}px;` +
      `height:${wide ? 3 + Math.round(Math.random()) : 12}px;background:${colors[i % colors.length]}` }));
  }
  return el("div", { class: "burst", style: `left:${left};top:${top}`, "aria-hidden": "true" }, bits);
}

// ---- audio (voice samples and takes) -------------------------------------------------------
let audio = null, playingRow = null;
function stopAudio() {
  if (audio) { audio.removeEventListener("ended", stopAudio); audio.pause(); audio = null; }
  if (playingRow) { playingRow.classList.remove("playing"); const b = playingRow.querySelector(".play"); if (b) b.innerHTML = ICON.play; playingRow = null; }
}
function playFile(row, file) {
  const same = playingRow === row;
  stopAudio();
  if (same) return;
  audio = voiceAudio[file] || new Audio(`/voice/${encodeURIComponent(base(file))}`);
  audio.currentTime = 0;
  playingRow = row;
  row.classList.add("playing");
  row.querySelector(".play").innerHTML = ICON.stop;
  audio.addEventListener("ended", stopAudio);
  audio.play().catch(stopAudio);
}
function wave() { return el("span", { class: "wave", "aria-hidden": "true" }, [6, 12, 18, 10, 14, 7, 16, 9].map((h) => el("i", { style: `height:${h}px` }))); }

// The free narrator's voices and their samples, fetched once in the background as soon as the voice
// screen shows: one `voices sample` for all six (each `studio` command starts a container, so one call
// instead of one per play button), and each MP3 loaded by the browser so play starts at once.
let kokoroList = null, kokoroSamples = null, kokoroFailed = false;
const voiceFiles = {}, voiceAudio = {};
function kokoroVoices() {
  if (!kokoroList) kokoroList = (S.voices ? Promise.resolve(S.voices) : quick("voices", {}).then((r) => (S.voices = r.voices || [])))
    .catch((e) => { kokoroList = null; throw e; });
  return kokoroList;
}
function shownVoices(all) {
  return (all || []).filter((v) => RECOMMENDED_VOICES.includes(v.id)).concat((all || []).filter((v) => !RECOMMENDED_VOICES.includes(v.id))).slice(0, 6);
}
function preloadKokoro() {
  if (kokoroSamples) return kokoroSamples;
  kokoroSamples = kokoroVoices().then((all) => {
    const ids = shownVoices(all).map((v) => v.id);
    return ids.length ? quick("voice_sample", { voices: ids }) : { samples: [] };
  }).then((r) => {
    for (const s of r.samples || []) {
      if (!s.file) continue;
      voiceFiles[s.voice] = s.file;
      const au = new Audio(`/voice/${encodeURIComponent(base(s.file))}`);
      au.preload = "auto";
      voiceAudio[s.file] = au;
    }
    return voiceFiles;
  }).catch((e) => { kokoroSamples = null; kokoroFailed = true; throw e; });
  return kokoroSamples;
}
// Called on every screen from the ending on: the samples are made while the user is still a few screens
// away, so every play button on the voices screen plays at once. An early failure (the studio still
// starting) is not final: the next screen tries again.
const WARM_FROM = ["ending", "skill", "skillok", "voice", "kokoro"];
function warmVoices(name) {
  if (!WARM_FROM.includes(name) || (S.ans.language || "en").slice(0, 2) !== "en" || kokoroSamples) return;
  preloadKokoro().catch(() => { kokoroFailed = false; });
}
async function voiceFile(id) {           // the preloaded sample, or one made now when the preload failed
  if (!kokoroFailed) { try { await preloadKokoro(); } catch (_) { /* made below */ } }
  if (voiceFiles[id]) return voiceFiles[id];
  const f = (((await quick("voice_sample", { voices: [id] })).samples || [])[0] || {}).file;
  if (f) voiceFiles[id] = f;
  return f;
}

// ---- background start of the studio ---------------------------------------------------------
function startUp() {
  if (S.upJob || MODE !== "setup") return;
  startJob("up_all", {}).then((id) => { S.upJob = id; }).catch(() => { S.upJob = null; });
}
async function init(llm) {
  if (S.initDone === llm) return;
  await quick("init", { llm });
  S.initDone = llm;
}

// ---- the channel, made once and updated by every screen that changes it ---------------------
function channelParams() {
  const a = S.ans;
  return { slug: S.slug || undefined, niche: a.niche, idea: a.text || a.niche, audience: a.audience || "everyone",
    language: a.language || "en", telling: a.telling, format: a.format === "series" ? "series" : "shorts",
    per_day: a.perDay, episodes: a.format === "series" ? a.episodes : undefined, platforms: a.platforms,
    look: a.look || undefined, skill: a.skill || undefined, voice: a.voice || undefined, up_later: MODE === "setup" || undefined };
}
// ---- the head start: from the end of the channel chat, the slow work runs while the user answers ----
// The channel is made, Claude researches the niche and proposes the first ideas, then writes the first
// video's script, all in the background. Each screen takes what is ready, waits on what still runs (with
// its card) and falls back to running it itself if the head start failed.
const PRE = { chan: null, ideas: null, sample: null };
function preStart() {
  if (MODE !== "setup" || PRE.ideas || S.ideas.length) return;
  const cur = {};
  const run = async (action, params) => { cur.id = null; const id = await startJob(action, params); cur.id = id; return waitJob(id); };
  PRE.chan = S.slug ? Promise.resolve() : run("channel_create", channelParams()).then((r) => {
    S.slug = r.channel || S.slug;
    S.endingLines = r.ending_lines || S.endingLines;
    skillChannelMade();
    save();
  });
  const ideas = { t0: Date.now(), cur, promise: (async () => {
    await PRE.chan;
    await run("research", { slug: S.slug });
    const r = await run("propose", { slug: S.slug, count: 2, avoid: [] });   // two first ideas: the rest come once the studio runs
    return (r.ideas || []).filter((x) => x && x.topic);
  })() };
  PRE.ideas = ideas;
  ideas.promise.then((fresh) => {
    if (!S.ideas.length && fresh.length) {
      S.ideas = fresh;
      S.picked = S.ans.format === "series" ? [fresh[0].topic] : fresh.slice(0, 2).map((x) => x.topic);
      save();
    }
    preSample();
  }).catch(() => { if (PRE.ideas === ideas) PRE.ideas = null; });
}
// The first video's script, for the idea at the top of the list (a series waits for its season instead).
function preSample() {
  if (MODE !== "setup" || S.ans.format === "series" || !S.picked.length || PRE.sample || S.sample || !S.slug) return;
  const topic = S.picked[0];
  const cur = {};
  const job = { topic, t0: Date.now(), cur, promise: (async () => {
    const id = await startJob("sample", { slug: S.slug, topic, standalone: true });
    cur.id = id;
    return waitJob(id);
  })() };
  PRE.sample = job;
  job.promise.catch(() => { if (PRE.sample === job) PRE.sample = null; });
}
// Wait on a head start with the same card a screen's own run shows, fed by whichever job it runs now.
async function waitPre(where, pre, title, flavour, opts = {}) {
  const fl = WAIT_FLAVOUR[flavour];
  const w = fl ? waitCard(title, opts.sub, opts.img || fl[0], fl[1], flavour) : waitRow(title, opts.sub, opts.img);
  where.append(w.node);
  let on = true;
  (async () => {
    while (on) {
      if (pre.cur.id) {
        try {
          const v = await (await fetch(`/api/job/${pre.cur.id}`)).json();
          const lines = (v.log || []).filter((l) => !/^\s*[{[]/.test(l));
          if (w.line) w.line(lines, lines.slice(-1)[0], (Date.now() - pre.t0) / 1000);
          else w.sub.textContent = (lines.slice(-1)[0] || opts.sub || "").slice(0, 140);
        } catch (_) { /* the next poll */ }
      }
      await sleep(1000);
    }
  })();
  try { return await pre.promise; } finally { on = false; if (w.stop) w.stop(); w.node.remove(); }
}
// a skill renders on agent workers, which up starts only for a skill channel: if the studio began
// starting before this channel had its skill, start it again at the end (as for a new key)
function skillChannelMade() { if (MODE === "setup" && S.ans.skill && S.upJob) S.upStale = true; }
async function saveChannel(where, title) {
  if (PRE.chan && !S.slug) { try { await PRE.chan; } catch (_) { /* made below */ } }
  const r = await work(where, title || (S.slug ? "Saving the channel" : "Making your channel"), "channel_create", channelParams());
  S.slug = r.channel || S.slug;
  S.endingLines = r.ending_lines || S.endingLines;
  skillChannelMade();
  save();
  renderSide("phone");
  return r;
}
async function readText(where) {          // `channel parse`: the box, read as topic, audience, tone, avoid
  const text = S.ans.text.trim();
  if (S.parsed && S.parsed.text === text) return S.parsed;
  const r = await work(where, "Reading it", "channel_parse", { text });
  S.parsed = { ...r, text };
  S.ans.niche = r.niche || text.slice(0, 280);
  S.ans.audience = r.audience || "everyone";
  if (!S.ans.languagePicked && r.language && /^[a-z]{2}(-[A-Za-z]{2,4})?$/.test(r.language)) S.ans.language = r.language;
  save();
  renderSide("phone");
  return S.parsed;
}

// =================================== the screens ===============================================
const SCREENS = {};

// 01 Hello: Rocco pops in; the machine check runs under the button.
SCREENS.hello = () => {
  const checks = el("div", { class: "chk", "aria-live": "polite" }, el("span", {}, el("span", { class: "spin", style: "display:inline-block;vertical-align:-3px;margin-right:8px" }), "Checking this machine…"));
  const resume = saved();
  const canResume = resumable(resume);
  const btn = el("button", { class: "go", type: "button", id: "primary", disabled: true, style: "margin-bottom:40px" },
    "Get started", el("kbd", {}, "↵"));
  btn.onclick = () => helloNext();
  $("body").classList.add("solo");
  $("main").replaceChildren(el("div", { class: "center" },
    rocco({ w: 240, h: 220, img: "wave", bubble: "Hi! 👋" }),
    el("div", { class: "hero", style: "font-size:56px;margin-bottom:12px" }, "Let's build your studio."),
    el("p", { class: "help", style: "margin:0 auto 32px;text-align:center" }, "I'm Rocco. Five short steps, about five minutes.", el("br"),
      "You'll see a sample before anything is made, and nothing posts until you say so."),
    el("div", { style: "display:flex;gap:10px;justify-content:center" }, btn,
      canResume ? el("button", { class: "ghost", type: "button", style: "margin-bottom:40px", onclick: () => pickUp(resume) }, "Pick up where you left off") : null),
    checks));
  renderSide("none");
  checkMac(checks, btn);
};
const DOCKER_SAYS = { ok: "Docker running", missing: "Docker isn't installed", stopped: "Docker isn't running",
  no_compose: "Docker Compose is missing", no_permission: "Docker needs a new login", wsl_off: "Docker isn't connected to WSL" };
// Whatever is missing is installed right here, without asking (once per visit; "Check again" retries).
async function checkMac(checks, btn, installError) {
  const gen = S.gen;
  let d;
  try { d = await quick("detect", {}); } catch (e) {
    checks.replaceChildren(el("span", { class: "no" }, el("b", {}, "✗"), e.error || "The check didn't run"));
    btn.disabled = false;
    return;
  }
  if (!live(gen)) return;
  S.detect = d;
  S.claudeCode = !!d.claude_on_path;
  S.codex = !!d.codex_on_path;
  const state = d.docker_state || (d.docker_running ? "ok" : "stopped");
  const item = (ok, text) => el("span", { class: ok ? "" : "no" }, el("b", {}, ok ? "✓" : "✗"), text);
  checks.replaceChildren(item(state === "ok", DOCKER_SAYS[state] || "Docker isn't ready"),
    item(d.claude_on_path, d.claude_on_path ? "Claude Code found" : "Claude Code isn't installed"),
    item((d.ram_gb || 0) >= 4, `${d.ram_gb || "?"} GB for Docker`));
  if (installError === undefined && (state !== "ok" || !d.claude_on_path)) {
    btn.disabled = true;
    const box = el("div", { style: "width:100%;text-align:left" });
    checks.append(box);
    let failed = null;
    try {
      await work(box, "Installing what's missing", "install_deps", {},
        { sub: d.platform === "mac" ? "If a Docker window opens, accept its terms there." : "A few minutes the first time." });
    } catch (e) { failed = e; }
    if (live(gen)) await checkMac(checks, btn, failed);
    return;
  }
  if (d.env_file) { try { S.secrets = (await quick("auth_status", {})).secrets || {}; } catch (_) { S.secrets = {}; } }
  if (!live(gen)) return;
  btn.disabled = false;
  if (installError) {
    const box = el("div", { style: "width:100%;text-align:left" });
    checks.append(box);
    errBox(box, installError);
  }
  if (state !== "ok") {
    btn.replaceChildren("Check again", el("kbd", {}, "↵"));
    btn.onclick = () => SCREENS.hello();
    if (!installError && d.docker_hint) checks.append(el("div", { class: "note", style: "width:100%" }, cap(d.docker_hint)));
  }
}
function helloNext() {
  if (S.secrets.CLAUDE_CODE_OAUTH_TOKEN) {      // signed in before: nothing to do at the Claude step
    S.ans.claude = "Claude Code";
    S.initDone = "claude-code";
    startUp();
    return go("channel");
  }
  if (S.secrets.ANTHROPIC_API_KEY) {            // connected before: nothing to do at the Claude step
    S.ans.claude = "API key";
    S.initDone = "anthropic";
    startUp();
    return go("channel");
  }
  go("claude");
}
function afterAccount() {
  go("hello");
}
function pickUp(r) {
  for (const k of KEEP) if (r[k] !== undefined) S[k] = r[k];
  S.ans = { ...S.ans, ...(r.ans || {}) };
  if (S.ans.claude) startUp();
  const to = S.screen;
  S.screen = "";
  go(to, false);
}

// 01 Your account, the first screen (like signing up): the email and password that open the studio on its own address (and sign in there).
// The studio isn't running yet: the setup server keeps only the email and a hash (.studio-account) and
// `./studio.sh up` saves it. The password never stays in this page or in its saved state.
SCREENS.account = () => {
  const gen = S.gen;
  const field = (label, attrs) => {
    const input = el("input", { ...attrs, "aria-label": label });
    return [input, el("label", {}, label, input)];
  };
  const [email, emailRow] = field("Email", { type: "email", autocomplete: "username", placeholder: "you@example.com", value: S.ans.account || "" });
  const [pw, pwRow] = field("Password", { type: "password", autocomplete: "new-password", placeholder: "At least 10 characters" });
  const [pw2, pw2Row] = field("Password again", { type: "password", autocomplete: "new-password" });
  const resume = saved();
  const canResume = !S.history.length && resumable(resume);
  if (!S.history.length) track("onboarding_started", {});
  const note = S.ans.account ? el("p", { class: "note" }, "Type a new password to change it, or go on.") : null;
  const btn = el("button", { class: "go", type: "button", id: "primary" }, S.ans.account ? "Continue" : "Create my account", el("kbd", {}, "↵"));
  btn.onclick = () => submit();
  const holder = el("div", { class: "msgs" });
  $("body").classList.add("solo");
  $("main").replaceChildren(el("div", { class: "center" }, el("form", { class: "signup" },
    el("img", { class: "rocco", src: "/static/rocco-wave.png", alt: "" }),
    el("h1", {}, S.ans.account ? "Your studio account" : "Create your studio account"),
    el("p", { class: "lead" }, "You'll sign in with it to open your studio from anywhere, on your phone too."),
    note,
    holder, emailRow, pwRow, pw2Row, btn,
    el("p", { class: "fine" }, "Your password stays on this computer, saved only as a hash."),
    canResume ? el("button", { class: "linkish", type: "button", onclick: () => pickUp(resume) }, "Pick up where you left off") : null)));
  renderSide("none");
  // An account that exists is shown with Continue; the password boxes only on request, so it never reads as "make it again".
  const keepAccount = (emails, said, rest) => {
    const form = $("main").querySelector("form.signup");
    const rows = [note, emailRow, pwRow, pw2Row].filter(Boolean);
    const keep = el("button", { class: "go", type: "button" }, "Continue", el("kbd", {}, "↵"));
    const other = el("button", { class: "linkish", type: "button" }, "Use another email or a new password");
    const box = el("div", { class: "note", role: "status" }, said, el("b", {}, emails.join(", ")), rest);
    keep.onclick = () => { S.ans.account = emails[0]; afterAccount(); };
    other.onclick = () => { box.remove(); keep.remove(); other.remove(); rows.forEach((n) => { n.hidden = false; }); btn.hidden = false; btn.disabled = false; email.focus(); };
    rows.forEach((n) => { n.hidden = true; });
    btn.hidden = true;
    btn.disabled = true;                 // Enter on the page must not send the empty form
    form.querySelector("h1").textContent = "Your studio account";
    btn.before(box, keep, other);
    keep.focus();
  };
  if (S.ans.account) keepAccount([S.ans.account], "Your account: ", ". It's already made.");
  else {
    setTimeout(() => email.focus(), 0);
    // The studio already has an account (made in the dashboard before this chat): keep it, don't make a second.
    // Nor ask again for the one this chat made before a restart (kept in .studio-account).
    quick("account_state", {}).then((r) => {
      const running = (r && r.emails) || [];
      const emails = running.length ? running : r && r.held ? [r.held] : [];
      if (!emails.length || !live(gen) || S.ans.account) return;
      keepAccount(emails, running.length ? "Your studio already has an account: " : "You already made your account: ",
        running.length ? ". Sign in with it on your studio's address; there's no need to make another."
          : ". It is saved on this computer and goes into your studio when it starts.");
    }).catch(() => { /* the stack isn't running yet: the form is right */ });
  }
  async function submit() {
    holder.querySelectorAll(".err").forEach((n) => n.remove());
    const e = email.value.trim(), p1 = pw.value, p2 = pw2.value;
    if (S.ans.account && !p1 && !p2 && e.toLowerCase() === S.ans.account) return afterAccount();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(e)) { errBox(holder, { error: "That doesn't look like an email address." }); return email.focus(); }
    if (p1.length < 10) { errBox(holder, { error: "The password needs at least 10 characters." }); return pw.focus(); }
    if (p1 !== p2) { errBox(holder, { error: "The two passwords are not the same." }); return pw2.focus(); }
    setPrimary("Saving…", null, true);
    try {
      const r = await post("/api/signup", { email: e, password: p1 });     // saved and signed in
      showSignOut();
      pw.value = ""; pw2.value = "";
      if (!live(gen)) return;
      const isNew = !S.ans.account;
      S.ans.account = r.email || e.toLowerCase();
      keepProgressFor(S.ans.account, isNew);
      afterAccount();
    } catch (err) {
      if (!live(gen)) return;
      errBox(holder, err);
      setPrimary("Create my account", () => submit());
    }
  }
};

// 02 Connect Claude: the user's own Claude Code login, or an API key typed in the Terminal.
SCREENS.claude = () => {
  let pick = S.ans.claudeWay || "code";
  const opt = (id, title, sub, badge, disabled) => el("button", { class: "opt" + (pick === id ? " sel" : ""), type: "button",
    disabled: disabled || null, "aria-pressed": String(pick === id), onclick: () => { pick = id; S.ans.claudeWay = id; S.gen += 1; SCREENS.claude(); } },
    el("span", { class: "r" }), el("div", {}, el("b", {}, title), el("small", {}, sub)), badge ? el("span", { class: "badge" }, badge) : null);
  const { holder } = screen({ q: "How should I reach the AI that writes your videos?",
    help: "It writes every script and makes skill videos. Whatever you pick stays on this computer.",
    body: [el("div", { class: "opts" },
      opt("code", "Use my Claude Code", S.claudeCode
        ? "Uses your Claude plan. You approve one sign-in in your browser; I never see the token."
        : "Its install didn't finish. I'll try again, then you log in with your Claude plan.",
        "Recommended", false),
      opt("codex", "Use my Codex", S.codex
        ? "Uses your ChatGPT plan. You sign in once with codex login; I never see the token."
        : "Uses your ChatGPT plan. I'll install Codex, then you sign in once with codex login.", "New"),
      opt("key", "Use an API key", "Pay as you go. You paste it in the terminal on this page; it is saved on this computer only.", null))],
    primary: { label: { code: "Use my Claude Code", codex: "Use my Codex", key: "Use an API key" }[pick],
      fn: () => (pick === "key" ? go("apikey") : pick === "codex" ? (S.codex ? useCodex(holder) : installCodex(holder))
        : S.claudeCode ? useClaudeCode(holder) : installClaudeCode(holder)) } });
};
async function installClaudeCode(holder) {
  const gen = S.gen;
  holder.querySelectorAll(".wait,.err").forEach((n) => n.remove());
  setPrimary("Installing…", null, true);
  try {
    await work(holder, "Installing Claude Code", "install_claude", {}, { sub: "From claude.ai. About a minute." });
    if (!live(gen)) return;
    S.claudeCode = true;
    return useClaudeCode(holder);
  } catch (e) {
    if (!live(gen)) return;
    errBox(holder, e, [["Try again", () => installClaudeCode(holder)], ["Use an API key", () => go("apikey")]]);
    setPrimary("Use my Claude Code", () => installClaudeCode(holder));
  }
}
async function useClaudeCode(holder) {
  const gen = S.gen;
  holder.querySelectorAll(".wait,.err,.tpan").forEach((n) => n.remove());
  setPrimary("Checking…", null, true);
  try {
    await startJob("init", { llm: "claude-code" });     // not waited for: what needs it waits on the server
    S.initDone = "claude-code";
    // One sign-in covers everything (owner 2026-12-07): `claude setup-token` runs in the Terminal, the user
    // approves it in the browser, and the token is saved in .env by the CLI. The video workers of a skill
    // channel need it, and with it every Claude job works. The page never sees the token.
    if (!S.secrets.CLAUDE_CODE_OAUTH_TOKEN) {
      try {
        // in the page's own terminal (term.js); the user's Terminal window stays as the fallback
        await termWait(holder, "claude_new", {}, () => work(holder, "Sign in to Claude in your browser", "key_in_terminal",
          { which: "claude_new" }, { sub: "Approve it once; I save the token myself" }));
        if (!live(gen)) return;
        S.secrets.CLAUDE_CODE_OAUTH_TOKEN = true;
      } catch (err) {
        if (!live(gen)) return;
        // The studio itself couldn't get ready (the image, `init`): say so, don't fall back quietly.
        if (/could not get ready/i.test(`${err && err.error} ${err && err.hint}`)) {
          holder.querySelectorAll(".wait,.tpan").forEach((n) => n.remove());
          errBox(holder, err, [["Try again", () => useClaudeCode(holder)]]);
          setPrimary("Use my Claude Code", () => useClaudeCode(holder));
          return;
        }
        holder.querySelectorAll(".wait,.err,.tpan").forEach((n) => n.remove());   // no token: Claude Code here still works
      }
    }
    if (S.secrets.CLAUDE_CODE_OAUTH_TOKEN) { S.ans.claude = "Claude Code"; startUp(); return go("channel"); }
    for (let i = 0; i < 40 && live(gen); i++) {
      const r = await work(holder, i ? "Checking again" : "Asking your Claude Code for one word", "claude_check", {});
      if (!live(gen)) return;
      if (r.signed_in) { S.ans.claude = "Claude Code"; startUp(); return go("channel"); }
      if (i === 0) await showClaudeSignIn(holder, r.detail);
      else holder.querySelector(".claude-why")?.replaceChildren(r.detail || "");   // the latest reason, not the first
      await sleep(15000);
    }
  } catch (e) {
    if (!live(gen)) return;
    errBox(holder, e, [["Try again", () => useClaudeCode(holder)], ["Use an API key", () => go("apikey")]]);
    setPrimary("Use my Claude Code", () => useClaudeCode(holder));
  }
}
async function installCodex(holder) {
  const gen = S.gen;
  holder.querySelectorAll(".wait,.err").forEach((n) => n.remove());
  setPrimary("Installing…", null, true);
  try {
    await work(holder, "Installing Codex", "install_codex", {}, { sub: "OpenAI's package, with npm. About a minute." });
    if (!live(gen)) return;
    S.codex = true;
    return useCodex(holder);
  } catch (e) {
    if (!live(gen)) return;
    errBox(holder, e, [["Try again", () => installCodex(holder)], ["Use my Claude Code", () => { S.ans.claudeWay = "code"; go("claude", false); }]]);
    setPrimary("Use my Codex", () => installCodex(holder));
  }
}
// Codex: the user's own `codex login` on this computer; the stack reaches it through the bridge.
async function useCodex(holder) {
  const gen = S.gen;
  holder.querySelectorAll(".wait,.err").forEach((n) => n.remove());
  setPrimary("Checking…", null, true);
  try {
    await startJob("init", { llm: "codex" });
    S.initDone = "codex";
    for (let i = 0; i < 40 && live(gen); i++) {
      const r = await work(holder, i ? "Checking again" : "Checking your Codex login", "codex_check", {});
      if (!live(gen)) return;
      if (r.signed_in) { S.ans.claude = "Codex"; startUp(); return go("channel"); }
      if (i === 0) showCodexSignIn(holder, r.detail);
      else holder.querySelector(".claude-why")?.replaceChildren(r.detail || "");
      await sleep(15000);
    }
  } catch (e) {
    if (!live(gen)) return;
    errBox(holder, e, [["Try again", () => useCodex(holder)], ["Use my Claude Code", () => { S.ans.claudeWay = "code"; go("claude", false); }]]);
    setPrimary("Use my Codex", () => useCodex(holder));
  }
}
function showCodexSignIn(holder, detail) {
  const win = S.detect?.platform === "mac";
  holder.append(el("div", { class: "wait" }, el("span", { class: "spin" }), el("div", { class: "t" },
    el("b", {}, "Codex isn't signed in yet"),
    el("div", { class: "note" }, `Open a second terminal ${SSH_FIRST}, run this, and sign in with your ChatGPT account. I check again every 15 seconds.`),
    copyRow("codex login"),
    el("div", { class: "note claude-why" }, detail || ""),
    win ? el("div", { style: "display:flex;gap:8px;margin-top:8px" },
      el("button", { class: "ghost sm", type: "button", onclick: async (e) => {
        e.target.disabled = true;
        try { await quick("open_codex", {}); } catch (err) { errBox(holder, err); }
        e.target.disabled = false;
      } }, "Open a Terminal for me")) : null), el("img", { src: "/static/rocco-read.png", alt: "" })));
  setPrimary("Waiting…", null, true);
}
async function showClaudeSignIn(holder, detail) {
  let t = { window: false, claude: "claude" };
  try { t = await quick("terminal_info", {}); } catch (_) { /* the command without its path */ }
  holder.append(el("div", { class: "wait" }, el("span", { class: "spin" }), el("div", { class: "t" },
    el("b", {}, "Claude Code isn't signed in yet"),
    el("div", { class: "note" }, `Open a second terminal ${SSH_FIRST}, run this, and log in with your Claude account. I check again every 15 seconds.`),
    copyRow(t.claude),
    el("div", { class: "note claude-why" }, detail || ""),
    t.window ? el("div", { style: "display:flex;gap:8px;margin-top:8px" },
      el("button", { class: "ghost sm", type: "button", onclick: async (e) => {
        e.target.disabled = true;
        try { await quick("open_claude", {}); } catch (err) { errBox(holder, err); }
        e.target.disabled = false;
      } }, "Open a Terminal for me")) : null), el("img", { src: "/static/rocco-read.png", alt: "" })));
  setPrimary("Waiting…", null, true);
}

// 02b / 02c The API key goes in the Terminal; a refused key says why, in plain words.
SCREENS.apikey = (failed) => {
  const gen = S.gen;
  const steps = el("div", { class: "steps" },
    el("div", { class: "stp done" }, el("span", { class: "n" }, "✓"), el("span", {}, "Open ", extLink("https://console.anthropic.com/settings/keys", "console.anthropic.com → API keys"), " and create a key")),
    el("div", { class: "stp done" }, el("span", { class: "n" }, "✓"), el("span", {}, "Copy it. It starts with sk-ant-")),
    el("div", { class: "stp" }, el("span", { class: "n" }, "3"), el("span", {}, "Paste it in the terminal below and press Return")));
  const term = el("div", { class: "term" }, el("div", { class: "tb" }, "Terminal · reel-studio"),
    el("pre", {}, el("span", { class: "p" }, "$ "), "./studio.sh auth key\nAnthropic API key (hidden as you type):",
      failed ? "\n✗ That key was refused. Try again:" : ""));
  term.hidden = true;        // the picture of the Terminal: shown only when the user picks their own window
  const { holder } = screen({ who: "Rocco · Using an API key",
    q: failed ? "That key didn't work." : "Paste your key in the terminal.",
    help: failed ? "Nothing was saved. Copy the whole key again from console.anthropic.com and paste it in the terminal."
      : "It goes straight to the studio's own command on this computer. It is hidden, and never kept by this page.",
    body: failed ? [errBodies(failed), term] : [steps, term],
    secondary: S.claudeCode ? [el("button", { class: "ghost", type: "button", onclick: () => { S.ans.claudeWay = "code"; go("claude", false); } }, "Use my Claude Code instead")] : [],
    primary: { label: failed ? "Try again" : "Waiting…", disabled: !failed, fn: () => SCREENS.apikey() } });
  if (failed) return;
  (async () => {
    try {
      await work(holder, "Getting the studio ready", "init", { llm: "anthropic" }, { sub: "The first time takes a minute." });
      S.initDone = "anthropic";
      await termWait(holder, "anthropic", {}, () => {
        term.hidden = false;
        return work(holder, "Waiting for the Terminal…", "key_in_terminal", { which: "anthropic" },
          { sub: "I'll move on as soon as the key works.", img: "read" });
      });
      if (!live(gen)) return;
      S.ans.claude = "API key";
      startUp();
      go("channel");
    } catch (e) { if (live(gen)) SCREENS.apikey(e); }
  })();
};
function errBodies(e) {
  const said = String(e.error || "");
  return el("div", { class: "err", role: "alert" }, el("b", {}, cap(said)),
    e.hint ? el("div", { class: "hint" }, cap(e.hint)) : null,
    e.command ? copyRow(e.command) : null);
}

// 03 Your channel: one box, Rephrase, a side chat with Claude, a website, and how I read it.
SCREENS.channel = () => {
  const a = S.ans;
  a.text = a.text || "";
  const undo = [];
  const ta = el("textarea", { id: "about", "aria-label": "About your channel", rows: 4,
    placeholder: "Strange true stories from history that sound made up but aren't. For grown-ups. Dry humour. No modern wars." });
  ta.value = a.text;
  ta.addEventListener("input", () => { a.text = ta.value; a.fromChat = false; fromChat.hidden = true; if (readAs) readAs.remove(); setPrimary("Continue", next, !ta.value.trim()); });
  const refine = async (style, chip) => {
    if (!ta.value.trim()) return ta.focus();
    chip.disabled = true;
    try {
      const r = await quick("idea_refine", { text: ta.value.trim(), style });
      undo.push(ta.value);
      ta.value = a.text = r.text || ta.value;
      undoBtn.disabled = false;
    } catch (e) { errBox(holder, e); }
    chip.disabled = false;
  };
  const undoBtn = el("button", { class: "chip undo", type: "button", disabled: true, onclick: () => {
    if (undo.length) ta.value = a.text = undo.pop();
    undoBtn.disabled = !undo.length;
  } }, "↶ Undo");
  const reph = el("div", { class: "reph" }, el("span", { class: "lbl" }, "✎ Rephrase"),
    [["clearer", "Clearer"], ["shorter", "Shorter"], ["punchier", "Punchier"], ["detail", "More detail"], ["spelling", "Fix spelling"]]
      .map(([k, l]) => { const c = el("button", { class: "chip", type: "button", onclick: () => refine(k, c) }, l); return c; }), undoBtn);
  const fromChat = el("div", { class: "note okt", hidden: !a.text || null }, "✓ Your channel: ", a.text);
  // the website
  const siteIn = el("input", { class: "inp", type: "url", placeholder: "yoursite.com", "aria-label": "Website",
    value: (S.site && S.site.url) || "" });
  const siteState = el("span", { class: "note" });
  const siteInfo = el("div", { class: "note", style: "grid-column:2" });
  const showSite = () => {
    if (!S.site || !S.site.summary) return;
    siteState.className = "note okt";
    siteState.textContent = `✓ Read ${S.site.pages_read || 0} pages`;
    const promote = (S.site.summary.promote || []).join(" and ");
    siteInfo.replaceChildren(promote && !S.site.noPromote ? `Promotes ${promote}. Captions can link there. ` : "Read for background only. ",
      el("button", { class: "link", type: "button", onclick: () => readSite(!S.site.noPromote) }, S.site.noPromote ? "Promote it" : "Don't promote"));
  };
  const readSite = async (noPromote) => {
    if (!siteIn.value.trim()) return;
    if (!ta.value.trim()) { siteState.textContent = "Write a line about the channel first."; return ta.focus(); }
    siteState.className = "note"; siteState.textContent = "";
    try {
      await readText(holder);
      if (!S.slug) await saveChannel(holder);
      const r = await work(holder, `Reading ${hostOf(siteIn.value)}`, "channel_website", { slug: S.slug, url: siteIn.value.trim(), no_promote: !!noPromote },
        { sub: "A few pages: what the channel promotes and where captions can link." });
      S.site = { ...r, url: siteIn.value.trim(), noPromote: !!noPromote };
      save();
      showSite();
    } catch (e) { errBox(holder, e); }
  };
  const site = el("div", { class: "site" }, el("span", { class: "lbl" }, "Website ", el("span", { class: "note" }, "· optional")),
    el("div", { class: "box" }, siteIn, el("button", { class: "ghost sm", type: "button", onclick: () => readSite(false) }, "Read it"), siteState), siteInfo);
  siteIn.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); readSite(false); } });
  let readAs = null;
  const showReadAs = () => {
    if (!S.parsed || S.parsed.text !== ta.value.trim()) return false;
    readAs = el("div", { class: "readas" }, "I read it as: ", el("b", {}, S.parsed.read_as || [S.parsed.niche, S.parsed.audience].filter(Boolean).join(" · ")),
      S.site && S.site.summary && !S.site.noPromote && (S.site.summary.promote || []).length ? el("b", {}, ` · promote ${S.site.summary.promote[0]}`) : null,
      ". ", el("button", { class: "link", type: "button", onclick: () => { const i = holder.querySelector(".cchat .inp"); if (i) i.focus(); } }, ai("Fix that with Claude")));
    holder.append(readAs);
    return true;
  };
  const next = async () => {
    if (!ta.value.trim()) return ta.focus();
    a.text = ta.value.trim();
    setPrimary("Reading…", null, true);
    try {
      const fresh = !(S.parsed && S.parsed.text === a.text);
      await readText(holder);
      if (fresh) { if (readAs) readAs.remove(); showReadAs(); setPrimary("Looks right", next); return; }
      preStart();
      go("language");
    } catch (e) { errBox(holder, e); setPrimary("Continue", next); }
  };
  // the board: the chat with Claude only (no free-text box, rephrase chips or website row on this screen)
  const { holder } = screen({ q: "Tell me about your channel.", help: ai("Chat it out with Claude: topic, audience, tone, what to avoid. It asks for whatever is missing."),
    body: [chatPanel(ta, async (text) => {           // "Use this": take Claude's draft and move on
      ta.value = a.text = text;
      a.fromChat = true;
      S.parsed = null;
      save();
      setPrimary("Reading…", null, true);
      try { await readText(holder); preStart(); go("language"); }
      catch (e) { errBox(holder, e); setPrimary("Continue", next); }
    }), fromChat],
    primary: { label: "Continue", fn: next, disabled: !a.text.trim() } });
  if (showReadAs()) setPrimary("Looks right", next);
};

// The side chat: Claude asks, you answer, it ends in a draft you can use. Nothing is saved until "Use this".
const OPENER = "What do you end up watching at 1 a.m. when you should be asleep?";
const OPENER_REPLIES = ["Strange history", "Space and science", "True crime", "Money stories"];
let drawerTurns = null;
function closeDrawer() { $("drawer-root").replaceChildren(); }
function chatPanel(ta, onUse) {
  drawerTurns = drawerTurns || [{ role: "claude", text: OPENER, suggestions: OPENER_REPLIES }];
  const msgs = el("div", { class: "msgs", "aria-live": "polite" });
  let letters = [];
  // A one-line box that wraps and grows with its text (up to the CSS max-height), in either direction.
  const fit = () => {
    input.style.height = "auto";
    input.style.height = `${input.scrollHeight + input.offsetHeight - input.clientHeight}px`;   // + the border
    input.style.overflowY = input.scrollHeight > input.clientHeight ? "auto" : "hidden";
  };
  const input = el("textarea", { class: "inp", rows: 1, dir: "auto", placeholder: ai("Reply to Claude…"), "aria-label": ai("Reply to Claude"), oninput: fit,
    onkeydown: (e) => {
      const k = e.key.length === 1 ? "abcdef".indexOf(e.key.toLowerCase()) : -1;
      if (k >= 0 && k < letters.length && !input.value && !e.metaKey && !e.ctrlKey && !e.altKey) { e.preventDefault(); say(letters[k]); return; }
      if (e.key !== "Enter" || e.shiftKey || e.isComposing || e.keyCode === 229) return;   // 229: Safari ending an IME word
      e.preventDefault();
      input.form.requestSubmit();
    } });
  const draw = () => {
    msgs.replaceChildren(...drawerTurns.map((t) => t.draft ? el("div", { class: "draft" }, el("div", {}, t.text), el("div", { style: "margin-top:6px" }, t.draft),
      el("div", { class: "acts" }, el("button", { class: "go", type: "button", onclick: (e) => {
        if (onUse) { e.currentTarget.disabled = true; onUse(t.draft); return; }
        ta.value = S.ans.text = t.draft;
        S.ans.fromChat = true;
        S.parsed = null;
        save();
        SCREENS.channel();
      } }, "Use this"), el("button", { class: "ghost sm", type: "button", onclick: () => { input.value = "Make it darker"; fit(); input.focus(); } }, "Make it darker")))
      : el("div", { class: "bub " + t.role + (t.error ? " err" : ""), role: t.error ? "alert" : null, dir: "auto" }, t.text)));
    // One-click answers, only under the latest question.
    const last = drawerTurns[drawerTurns.length - 1];
    const replies = (Array.isArray(last.suggestions) ? last.suggestions : []).filter((s) => typeof s === "string" && s.trim());
    // Answers as a lettered list (A, B, C, D), like a multiple-choice question; the letter key picks one
    // while the reply box is empty
    if (last.role === "claude" && replies.length) msgs.append(el("div", { class: "replies abcd", role: "group", "aria-label": "Suggested answers" },
      replies.slice(0, 6).map((s, i) => el("button", { class: "opt-abc", type: "button", dir: "auto", onclick: () => { input.focus(); say(s); } },
        el("kbd", { "aria-hidden": "true" }, "ABCDEF"[i]), el("span", {}, s)))));
    letters = last.role === "claude" ? replies.slice(0, 6) : [];
    msgs.scrollTop = msgs.scrollHeight;
  };
  const send = (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    fit();
    say(text);
  };
  const say = async (text) => {
    drawerTurns.push({ role: "user", text });
    draw();
    const w = waitRow(ai("Claude is thinking"));
    msgs.append(w.node);
    try {
      const r = await quick("idea_chat", { language: S.ans.languagePicked ? S.ans.language : undefined, turns: drawerTurns.filter((t) => !t.error).map((t) => ({ role: t.role, text: t.draft ? `${t.text}\n${t.draft}` : t.text })) });
      drawerTurns.push(r.draft ? { role: "claude", text: r.reply || "Here's a draft for your channel:", draft: r.draft } : { role: "claude", text: r.reply || "Tell me more.", suggestions: r.suggestions });
    } catch (err) {
      // Claude not connected (the fake LLM): say so with the fix. Error bubbles are never sent back as Claude turns.
      const off = /isn't connected/i.test(err.error || "");
      drawerTurns.push({ role: "claude", error: true, text: off
        ? `${err.error}. Nothing here was answered by Claude. To connect it, run: ${err.hint || "./studio.sh auth claude-code"}`
        : `That didn't work: ${err.error || err}.${err.hint ? ` ${err.hint}.` : ""} Try again.` });
    }
    w.node.remove();
    draw();
  };
  const panel = el("div", { class: "cchat", role: "group", "aria-label": ai("Work it out with Claude") },
    el("div", { class: "hd" }, el("span", {}, el("b", {}, "✳"), ai("Claude")), el("span", { class: "note" }, ai("On your Claude account · nothing is saved until you press Use this"))),
    msgs, el("form", { onsubmit: send }, input, el("button", { class: "send", type: "submit", "aria-label": "Send" }, "↑")));
  draw();
  setTimeout(() => { if (!S.ans.text) input.focus({ preventScroll: true }); }, 60);
  return panel;
}

// 3b The narrator's language: asked outright, prefilled with the guess. Everything the channel makes follows it.
const LANGUAGES = { en: "English", he: "Hebrew", ar: "Arabic", es: "Spanish", pt: "Portuguese", fr: "French", de: "German",
  it: "Italian", nl: "Dutch", ru: "Russian", uk: "Ukrainian", pl: "Polish", tr: "Turkish", fa: "Persian", hi: "Hindi" };
const isEnglish = (code) => !code || code.startsWith("en");
const languageName = (code) => LANGUAGES[String(code || "en").split("-")[0]] || code;
function setLanguage(code) {
  const a = S.ans;
  if (code !== (a.language || "en")) {          // what was picked for the old language goes
    if (!isEnglish(code) && /^[ab][fm]_/.test(a.voice || "")) { delete a.voice; delete a.voiceName; }
    delete a.voiceWay;
    delete a.story;
    S.ideas = []; S.picked = []; S.sample = null;
    PRE.ideas = null; PRE.sample = null;         // the head start was for the old language
  }
  a.language = code;
}
SCREENS.language = () => {
  const a = S.ans;
  const guess = (S.parsed && S.parsed.language) || "en";
  const now = a.language || guess;
  const top = [...new Set([guess, "en", "he", now])];
  const pick = (code) => { setLanguage(code); save(); SCREENS.language(); };
  const other = el("select", { class: "inp", "aria-label": "Another language", onchange: (e) => { if (e.target.value) pick(e.target.value); } },
    el("option", { value: "" }, "Another language…"),
    Object.entries(LANGUAGES).filter(([k]) => !top.includes(k)).map(([k, name]) => el("option", { value: k }, name)));
  const { holder } = screen({ q: "What language should the narrator speak?",
    help: "Topics, scripts, on-screen text, captions and hashtags all follow it.",
    body: [el("div", { class: "opts" }, top.map((k) => el("button", { class: "opt compact" + (now === k ? " sel" : ""), type: "button",
      "aria-pressed": String(now === k), onclick: () => pick(k) }, el("span", { class: "r" }), el("div", {}, el("b", {}, languageName(k))),
      k === guess ? el("span", { class: "badge" }, "From what you wrote") : null))),
    el("div", { style: "margin-top:10px" }, other),
    isEnglish(now) ? null : el("div", { class: "tip" }, el("b", {}, "VOICE"), `The free narrator speaks English only, so ${languageName(now)} needs an ElevenLabs voice.`)],
    primary: { label: `Use ${languageName(now)}`, fn: async () => {
      setLanguage(now);
      a.languagePicked = true;
      setPrimary("Saving…", null, true);
      try { await saveChannel(holder); go("plan"); } catch (e) { errBox(holder, e); setPrimary("Try again", () => SCREENS.language()); }
    } } });
};

// 04 The plan: five questions folded into one card with good defaults.
SCREENS.plan = () => {
  const a = S.ans;
  const seg = (key, opts, after) => el("div", { class: "seg2", role: "group" }, opts.map(([v, l]) =>
    el("button", { class: a[key] === v ? "on" : "", type: "button", "aria-pressed": String(a[key] === v),
      onclick: () => { a[key] = v; if (after) after(); SCREENS.plan(); } }, l)));
  // Posts to: separate pills, each toggles on its own (white ring when on), as on the board.
  const plats = el("div", { class: "pills", role: "group", "aria-label": "Posts to" }, Object.entries(PLATFORM).map(([k, [, name]]) => {
    const on = a.platforms.includes(k);
    return el("button", { class: "pill" + (on ? " on" : ""), type: "button", "aria-pressed": String(on), onclick: () => {
      a.platforms = on ? a.platforms.filter((x) => x !== k) : [...a.platforms, k];
      if (!a.platforms.length) a.platforms = [k];
      save();
      SCREENS.plan();
    } }, name);
  }));
  // Stacked choices that redraw in place; the slider updates without a redraw so a drag isn't cut.
  const pick = (key, opts, cls = "opts") => el("div", { class: cls, role: "group" }, opts.map(([v, l, sub]) =>
    el("button", { class: "opt compact" + (a[key] === v ? " sel" : ""), type: "button", "aria-pressed": String(a[key] === v),
      onclick: () => { a[key] = v; save(); SCREENS.plan(); } }, el("span", { class: "r" }), el("div", {}, el("b", {}, l), sub ? el("small", {}, sub) : null))));
  const num = el("b", { class: "big" }, String(a.perDay));
  const unit = el("span", { class: "note" }, a.perDay === 1 ? "video a day" : "videos a day");
  const slider = el("input", { id: "perday", type: "range", min: 1, max: 6, step: 1, value: a.perDay, class: "slide", "aria-label": "Videos per day",
    style: `--p:${((a.perDay - 1) / 5) * 100}%`,
    oninput: (e) => {
      a.perDay = Number(e.target.value);
      e.target.style.setProperty("--p", `${((a.perDay - 1) / 5) * 100}%`);
      num.textContent = String(a.perDay);
      num.classList.remove("bump"); void num.offsetWidth; num.classList.add("bump");
      unit.textContent = a.perDay === 1 ? "video a day" : "videos a day";
      save();
      renderSide("phone");
    } });
  const body = el("div", { class: "plan2" },
    el("div", { class: "lab" }, "Format"),
    pick("format", [["standalone", "Standalone", "Each video stands on its own"], ["series", "Series", "One story, told in episodes"]]),
    a.format === "series" ? el("div", { class: "row" }, el("span", { class: "note" }, "Episodes"),
      seg("episodes", [[6, "6"], [10, "10"], [20, "20"], [30, "30"]])) : null,
    el("div", { class: "pdhead" }, el("label", { class: "lab", for: "perday" }, "Per day"), el("div", { class: "pdv" }, num, unit)),
    slider,
    el("div", { class: "ticks", "aria-hidden": "true" }, [1, 2, 3, 4, 5, 6].map((n) => el("span", {}, String(n)))),
    el("div", { class: "lab" }, "Told by"),
    pick("telling", [["narrator", "A narrator", "One voice tells it"], ["dialogue", "The characters", "They speak in their own voices"],
      ["both", "Both", "A narrator and the characters"]], "opts tell3"),
    el("div", { class: "lab" }, "Posts to"), plats);
  const tone = S.parsed && S.parsed.tone ? ` · suggested for ${S.parsed.niche ? S.parsed.niche.toLowerCase().slice(0, 40) : "you"}` : "";
  const { holder } = screen({ who: "Rocco" + tone, q: "Here's the plan I'd run.", help: "Change any line, or keep it as it is.",
    body: [body],
    primary: { label: "Use this plan", fn: async () => {
      setPrimary("Saving…", null, true);
      try { await saveChannel(holder); go("ending"); } catch (e) { errBox(holder, e); setPrimary("Use this plan", () => SCREENS.plan()); }
    } } });
};

// 4b How every video ends: four choices, each with the line the narrator would say.
SCREENS.ending = () => {
  const a = S.ans;
  const sug = S.site && S.site.suggested_ending;
  const series = a.format === "series";
  const local = !isEnglish(a.language) && S.endingLines;      // the narrator's own language
  const lines = {
    follow: local ? local.follow : series ? "Follow, part two is tomorrow." : "Follow for one more tomorrow.",
    link: (sug && sug.kind === "link" && sug.line) || (local ? local.link : "The whole story is at my link. Link in bio."),
    product: (sug && sug.kind === "product" && sug.line) || (local ? local.product : "Want more like this? The app is free, link in bio."),
    none: "Ends on the story and loops back to the start.",
  };
  if (!a.ending) a.ending = { kind: sug ? sug.kind : "follow", mode: "voice+screen", line: "", url: (sug && sug.url) || "", own: false };
  const e = a.ending;
  if (!e.own) e.line = e.kind === "none" ? "" : lines[e.kind];
  const opt = (k, title, badge) => el("button", { class: "opt" + (e.kind === k ? " sel" : ""), type: "button", "aria-pressed": String(e.kind === k),
    onclick: () => { e.kind = k; e.own = false; SCREENS.ending(); } }, el("span", { class: "r" }),
    el("div", {}, el("b", {}, title), el("span", { class: "q2" }, `“${lines[k]}”`)), badge ? el("span", { class: "badge" }, badge) : null);
  const own = el("input", { class: "inp", placeholder: "Your own last line", value: e.own ? e.line : "", "aria-label": "Your own last line",
    hidden: !e.own || null, oninput: (ev) => { e.line = ev.target.value; e.own = true; renderSide("phone"); } });
  const url = el("input", { class: "inp", placeholder: "https://yoursite.com/newsletter", value: e.url || "", "aria-label": "The link",
    oninput: (ev) => { e.url = ev.target.value.trim(); } });
  const { holder } = screen({ who: sug ? `Rocco · suggested from ${hostOf(S.site.url)}` : "Rocco",
    q: "How should every video end?", help: `The last two seconds.${series ? " In a series it comes after the cliffhanger." : ""}`,
    body: [el("div", { class: "opts" }, opt("follow", "Follow for more", "Most growth"),
      opt("link", "Go to your link", sug && sug.kind === "link" ? "From your website" : null),
      opt("product", "Get the app or product", sug && sug.kind === "product" ? "From your website" : null),
      opt("none", "No call to action")),
    e.kind !== "none" ? el("div", { class: "row", style: "margin-top:14px;justify-content:flex-start" },
      el("div", { class: "seg2", role: "group" }, [["voice+screen", "Voice + on screen"], ["screen", "On screen only"]].map(([v, l]) =>
        el("button", { class: e.mode === v ? "on" : "", type: "button", onclick: () => { e.mode = v; SCREENS.ending(); } }, l))),
      el("button", { class: "link", type: "button", onclick: () => { e.own = true; own.hidden = false; own.focus(); } }, "✎ Write your own line")) : null,
    e.kind !== "none" ? own : null,
    ["link", "product"].includes(e.kind) ? el("div", { style: "margin-top:10px" }, url) : null],
    primary: { label: "Use this ending", fn: async () => {
      setPrimary("Saving…", null, true);
      try {
        await work(holder, "Saving the ending", "channel_ending", { slug: S.slug, kind: e.kind, mode: e.kind === "none" ? undefined : e.mode,
          line: e.kind === "none" ? undefined : (e.line || undefined), url: ["link", "product"].includes(e.kind) && e.url ? e.url : undefined });
        save();
        go("skill");
      } catch (err) { errBox(holder, err); setPrimary("Use this ending", () => SCREENS.ending()); }
    } } });
  renderSide("phone");
};

// 05 Your video skill: your own Claude Code skill first; built-in looks as the fallback.
SCREENS.skill = () => {
  const a = S.ans;
  const gen = S.gen;
  const list = el("div", { class: "opts" });
  const pasted = el("input", { class: "inp", placeholder: "~/my-skill · github.com/…", "aria-label": "A skill folder or GitHub link",
    value: a.skillPasted || "" });
  const looks = el("div", { class: "looks" });
  const draw = () => {
    const sk = S.skills || [];
    list.replaceChildren(...sk.map((s, i) => el("button", { class: "opt compact" + (a.skill === s.path ? " sel" : ""), type: "button",
      onclick: () => { a.skill = s.path; a.skillName = s.name; a.look = null; pasted.value = a.skillPasted = ""; draw(); } }, el("span", { class: "r" }),
      el("div", {}, el("b", {}, s.name, " ", el("span", { class: "note mono" }, folderOf(s.path))), el("small", {}, s.description || "")),
      i === 0 ? el("span", { class: "badge" }, "Found on this machine") : null)));
    if (S.skills && !sk.length) list.replaceChildren(el("div", { class: "note" }, "I found no video skills in ~/.claude/skills. Paste one below, or start with a look."));
    looks.replaceChildren(...(S.looks || []).map((l) => {
      const pal = l.palette || ["#222", "#eee", l.accent || "#888"];
      return el("button", { class: "lk" + (a.look === l.name && !a.skill ? " sel" : ""), type: "button", title: l.description || "",
        onclick: () => { a.look = l.name; a.skill = null; a.skillName = null; pasted.value = ""; draw(); } },
        el("i", { style: `background:${pal[0]};color:${pal[1]}` }, el("span", { style: `border-bottom:2px solid ${pal[2]}` }, "Aa")), el("span", {}, cap(l.name)));
    }));
    setPrimary(a.skill ? "Use my skill" : a.look ? "Use this look" : "Pick one", next, !a.skill && !a.look);
    renderSide("phone");
  };
  // A pasted link wins at once, as you type or paste it: it takes over from a picked look or skill
  const takePasted = () => {
    const v = pasted.value.trim();
    a.skillPasted = v;
    if (v) { a.skill = v; a.skillName = v.replace(/\/+$/, "").replace(/\.git$/, "").split(/[/#]/).filter(Boolean).pop(); a.look = null; draw(); }
  };
  pasted.addEventListener("input", takePasted);
  pasted.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); takePasted(); if (a.skill) next(); } });
  const next = async () => {
    if (pasted.value.trim() && a.skill !== pasted.value.trim()) takePasted();
    if (a.skill) return go("skillok");
    setPrimary("Saving…", null, true);
    try { await saveChannel(holder); go("voice"); } catch (e) { errBox(holder, e); draw(); }
  };
  const { holder } = screen({ q: "Who makes the videos?", help: "Your own Claude Code skill makes videos nobody else has. I found these on this machine.",
    body: [list, el("div", { class: "lab" }, "Or paste a skill folder or a GitHub link"), pasted,
      el("div", { class: "lab" }, "No skill yet? Start with a built-in look"), looks],
    primary: { label: "Pick one", disabled: true, fn: next } });
  draw();
  (async () => {
    if (!S.skills) {
      try { S.skills = (await work(holder, "Looking for your skills", "skills_list", {})).skills || []; } catch (_) { S.skills = []; }
      if (live(gen)) { if (!a.skill && !a.look && S.skills.length) { a.skill = S.skills[0].path; a.skillName = S.skills[0].name; } draw(); }
    }
    if (!S.looks) {
      try { S.looks = (await quick("looks", {})).looks || []; } catch (_) { S.looks = []; }
      if (live(gen)) draw();
    }
  })();
};

// 06 Skill connected: a quick check that it will run, and what it needs.
SCREENS.skillok = () => {
  const a = S.ans;
  const gen = S.gen;
  const { holder } = screen({ q: `Checking ${a.skillName}…`, help: "I'll hand it each script and it renders the video. Here's what I check.",
    body: [], primary: { label: "Continue", disabled: true } });
  (async () => {
    let r;
    try {
      r = await work(holder, "Checking the skill", "skill_check", { skill: a.skill, format: "shorts" });
    } catch (e) {
      if (!live(gen)) return;
      const checks = e.result && e.result.checks;
      if (!checks) {
        errBox(holder, e, [["Check again", () => SCREENS.skillok()], ["Pick another", back]]);
        return;
      }
      r = e.result;
    }
    if (!live(gen)) return;
    const checks = r.checks || [];
    // only the required checks block; the others are notes (a ✗ there would read as a failure)
    const ok = r.passed !== undefined ? !!r.passed : checks.filter((c) => c.required !== false).every((c) => c.ok);
    const LABEL = { skill_md: "The skill", agent_workers: "Video workers", agent_login: "Workers' login", format: "Video shape", follows_folder: "Changes" };
    $("main").querySelector(".q").textContent = ok ? `${a.skillName} is ready.` : `${a.skillName} needs a look.`;
    holder.append(el("div", { class: "plan" }, checks.map((c) => {
      const note = !c.ok && c.required === false;
      const mark = c.ok ? el("span", { class: "okt" }, "✓") : note ? el("span", { class: "note", title: "Good to know, not a problem" }, "i")
        : el("span", { class: "badt" }, "✗");
      const fix = c.fix && !c.ok ? el("div", { class: "note" }, note ? "" : "Fix: ", el("code", {}, c.fix)) : null;
      return el("div", { class: "pl", style: "grid-template-columns:120px 1fr auto" },
        el("span", {}, LABEL[c.name] || c.name), el("span", {}, c.detail || "", fix), mark);
    })),
      el("p", { class: "note", style: "margin-top:14px" }, "Your skill can be swapped any time in the channel settings. Built-in looks stay one click away."));
    if (ok) setPrimary("Continue", async () => {
      setPrimary("Saving…", null, true);
      try { await saveChannel(holder, "Connecting the skill"); go("voice"); } catch (e) { errBox(holder, e); setPrimary("Continue", () => SCREENS.skillok()); }
    });
    else if (checks.some((c) => c.name === "agent_login" && !c.ok)) {
      // The video workers run the skill with `claude` inside their own container: your Claude Code login on
      // this computer can't reach them, so they need a token of their own, saved in .env (it survives restarts).
      // `claude setup-token` makes it in the Terminal and the CLI saves it: the token never reaches this page.
      // On Codex the workers run `codex` instead and sign in with a Codex API key, typed in the Terminal.
      const codex = S.initDone === "codex";
      const label = codex ? "Add a Codex key" : "Sign in to Claude";
      holder.append(el("div", { class: "tip" }, el("b", {}, "ONE MORE STEP"), codex
        ? "The video workers run Codex in their own container, so they need a Codex API key. Create one at platform.openai.com and paste it in the Terminal. It never comes to this page."
        : "The video workers need their own Claude sign-in. Press the button, approve it in your browser, and paste the code in the terminal if it asks. I save it myself."));
      const signIn = async () => {
        holder.querySelectorAll(".err").forEach((n) => n.remove());
        setPrimary(codex ? "Waiting for the key…" : "Waiting for the sign-in…", null, true);
        try {
          const which = codex ? "codex_key" : "claude_new";
          await termWait(holder, which, {}, () => work(holder, codex ? "Paste your Codex key in the Terminal" : "Sign in to Claude in your browser",
            "key_in_terminal", { which }, { sub: codex ? "It stays hidden; I move on once it's saved" : "Approve it once; I save the token myself" }));
          if (live(gen)) SCREENS.skillok();
        } catch (e) {
          if (!live(gen)) return;
          errBox(holder, e, [["Check again", () => SCREENS.skillok()]]);
          setPrimary(label, signIn);
        }
      };
      setPrimary(label, signIn);
    }
    else setPrimary("Check again", () => SCREENS.skillok());
  })();
};

// 07 The voice: ElevenLabs or the free narrator, with the trade-off said up front.
SCREENS.voice = () => {
  const a = S.ans;
  const english = isEnglish(a.language);
  let pick = a.voiceWay || (english ? "kokoro" : "eleven");
  if (!english) pick = "eleven";
  if (english) preloadKokoro().catch(() => { /* tried again on the voices screen */ });
  const opt = (id, title, sub, badge, disabled) => el("button", { class: "opt" + (pick === id ? " sel" : ""), type: "button", disabled: disabled || null,
    onclick: () => { a.voiceWay = id; SCREENS.voice(); } }, el("span", { class: "r" }), el("div", {}, el("b", {}, title), el("small", {}, sub)),
    el("span", { class: "badge" }, badge));
  screen({ q: "Who narrates your videos?", help: `The narrator speaks ${languageName(a.language)}. You can change the voice later, per channel.`,
    body: [el("div", { class: "opts" },
      opt("eleven", "A voice made for you, with ElevenLabs", "Describe the voice, pick from three takes. Paid, with your own ElevenLabs account.", "Any language"),
      opt("kokoro", "The free narrator", english ? "Kokoro, runs with your studio. Stock voices, English only." : "Kokoro speaks English only, and this channel isn't in English.", "Free", !english)),
    el("div", { class: "tip" }, el("b", {}, "TIP"), "Making videos in Spanish, Hebrew or French? ElevenLabs is the only way.")],
    primary: { label: "Continue", fn: async () => {
      a.voiceWay = pick;
      if (pick === "kokoro") return go("kokoro");
      if (!S.secretsChecked) { try { S.secrets = (await quick("auth_status", {})).secrets || {}; } catch (_) { /* ask for it */ } S.secretsChecked = true; }
      go(S.secrets.ELEVENLABS_API_KEY ? "narrator" : "elevenkey");
    } } });
};

// 07 (free): pick a Kokoro voice, with a play button each.
SCREENS.kokoro = () => {
  const a = S.ans;
  const gen = S.gen;
  const list = el("div", { class: "opts" });
  const draw = () => {
    const vs = shownVoices(S.voices);
    list.replaceChildren(...vs.map((v) => {
      const row = el("div", { class: "voice" + (a.voice === v.id ? " sel" : "") });
      const ready = !!voiceFiles[v.id] || kokoroFailed;
      const play = el("button", { class: "play" + (ready ? "" : " loading"), type: "button", "aria-label": ready ? `Play ${v.name}` : `Play ${v.name} (loading)`,
        "aria-busy": ready ? null : "true", html: ICON.play, onclick: async (e) => {
        e.stopPropagation();
        if (playingRow === row) return stopAudio();
        play.disabled = true;
        try {
          const f = await voiceFile(v.id);
          if (f && live(gen)) playFile(row, f);
        } catch (err) { errBox(holder, err); }
        play.disabled = false;
      } });
      row.append(play, el("button", { class: "link tx", type: "button", style: "text-align:left;color:inherit;font-size:14px", onclick: () => {
        a.voice = v.id; a.voiceName = `${v.name} (free)`; draw(); } }, el("b", { style: "font-weight:500" }, v.name), el("small", {}, v.description || "")), wave());
      return row;
    }));
    setPrimary(a.voice && !/^[A-Za-z0-9]{16,40}$/.test(a.voice) ? `Use ${a.voiceName.replace(" (free)", "")}` : "Pick a voice", next, !(a.voice && !/^[A-Za-z0-9]{16,40}$/.test(a.voice)));
    renderSide("phone");
  };
  const next = async () => {
    setPrimary("Saving…", null, true);
    try { await saveChannel(holder, "Saving the voice"); go("story"); } catch (e) { errBox(holder, e); draw(); }
  };
  const { holder } = screen({ q: "Pick the free narrator's voice.", help: "Press play to hear each one. Kokoro runs with your studio and costs nothing.",
    body: [list], primary: { label: "Pick a voice", disabled: true, fn: next } });
  draw();
  (async () => {
    if (!S.voices) {
      const w = waitRow("Getting the voices");
      holder.append(w.node);
      try { await kokoroVoices(); } catch (e) { w.node.remove(); errBox(holder, e, [["Try again", () => SCREENS.kokoro()]]); return; } finally { w.node.remove(); }
      if (live(gen)) draw();
    }
    const pending = shownVoices(S.voices).some((v) => !voiceFiles[v.id]);
    const w = pending ? waitRow("Getting the voices ready to play") : null;
    if (w) holder.append(w.node);
    try { await preloadKokoro(); } catch (_) { /* each play button makes its own sample then */ } finally { if (w) w.node.remove(); }
    if (!live(gen)) return;
    if (!playingRow) return draw();
    list.querySelectorAll(".play.loading").forEach((b) => { b.classList.remove("loading"); b.removeAttribute("aria-busy"); });
  })();
};

// 08 ElevenLabs key: three numbered steps; the key goes in the Terminal, never the browser.
SCREENS.elevenkey = () => {
  const gen = S.gen;
  const mock = el("div", { class: "term" }, el("div", { class: "tb" }, "Terminal · reel-studio"),
    el("pre", {}, el("span", { class: "p" }, "$ "), "./studio.sh auth elevenlabs\nElevenLabs API key (hidden): "));
  mock.hidden = true;        // the picture of the Terminal: shown only when the user picks their own window
  const { holder } = screen({ q: "Connect your ElevenLabs account.",
    help: "Takes a minute. No account yet? Sign up at elevenlabs.io, the free plan works for a test.",
    body: [el("div", { class: "steps" },
      el("div", { class: "stp done" }, el("span", { class: "n" }, "1"), el("span", {}, "Open ", extLink("https://elevenlabs.io/app/settings/api-keys", "elevenlabs.io → Developers → API keys"))),
      el("div", { class: "stp done" }, el("span", { class: "n" }, "2"), el("span", {}, "Create a key with these on: Text to Speech, Voices (read) and Voice Generation. Copy it.")),
      el("div", { class: "stp" }, el("span", { class: "n" }, "3"), el("span", {}, "Paste it in the terminal below, then press Return"))),
    mock],
    primary: { label: "Waiting…", disabled: true } });
  (async () => {
    try {
      const params = { language: S.ans.language || undefined };
      await termWait(holder, "elevenlabs", params, () => {
        mock.hidden = false;
        return work(holder, "Waiting for the Terminal…", "key_in_terminal", { which: "elevenlabs", ...params },
          { sub: "This moves on by itself once the key works.", img: "read" });
      });
      if (!live(gen)) return;
      S.secrets.ELEVENLABS_API_KEY = true;
      if (S.upJob) S.upStale = true;      // .env changed after the studio began starting: start it again at the end
      go("narrator");
    } catch (e) {
      if (!live(gen)) return;
      errBox(holder, e, [["Try again", () => SCREENS.elevenkey()], isEnglish(S.ans.language)
        ? ["Use the free narrator", () => { S.ans.voiceWay = "kokoro"; go("kokoro"); }] : ["Change the language", () => go("language")]]);
    }
  })();
};

// 09 Make the narrator: describe it, hear three takes, keep one.
SCREENS.narrator = () => {
  const a = S.ans;
  const gen = S.gen;
  const desc = el("textarea", { rows: 2, "aria-label": "Describe the voice", placeholder: "A man in his fifties, warm and gravelly, telling a story by a fire" });
  desc.value = a.describe || "";
  const takes = el("div", { class: "opts" });
  const tabs = el("div", { class: "tabs3" });
  let sel = a.take ?? null;
  const drawTabs = () => tabs.replaceChildren(...["1 · Describe it", "2 · Listen to three", "3 · Keep one"].map((t, i) =>
    el("span", { class: (i === 0 && !S.takes.length) || (i === 1 && S.takes.length && sel === null) || (i === 2 && sel !== null) ? "on" : "" }, t)));
  const draw = () => {
    takes.replaceChildren(...S.takes.map((p, i) => {
      const row = el("div", { class: "voice" + (sel === i ? " sel" : "") });
      row.append(el("button", { class: "play", type: "button", "aria-label": `Play take ${i + 1}`, html: ICON.play, onclick: () => playFile(row, p.file) }),
        el("button", { class: "link tx", type: "button", style: "text-align:left;color:inherit;font-size:14px", onclick: () => { sel = i; a.take = i; draw(); } },
          el("b", { style: "font-weight:500" }, `Take ${i + 1}`), el("small", {}, p.seconds ? `${Math.round(p.seconds)} s` : "")), wave());
      return row;
    }));
    if (S.takes.length) takes.append(el("button", { class: "ghost sm", type: "button", style: "align-self:flex-start", onclick: () => design() }, "↻ Three more takes"));
    drawTabs();
    if (sel !== null && S.takes[sel]) setPrimary(`Use take ${sel + 1}`, keep);
    else setPrimary(S.takes.length ? "Pick a take" : "Make three takes", S.takes.length ? null : () => design(), !!S.takes.length);
  };
  const design = async () => {
    const d = desc.value.trim();
    if (d.length < 20) { desc.focus(); return errBox(holder, { error: "Say a little more about the voice", hint: "At least a few words: age, warmth, pace, accent." }); }
    a.describe = d;
    setPrimary("Making takes…", null, true);
    try {
      const r = await work(holder, "ElevenLabs is making three takes", "voice_design", { describe: d }, { sub: "About half a minute." });
      if (!live(gen)) return;
      S.takes = S.takes.concat(r.previews || []);
    } catch (e) { errBox(holder, e); }
    draw();
  };
  const keep = async () => {
    const p = S.takes[sel];
    const name = (a.describe.replace(/[^\w ,.'-]+/g, " ").trim().slice(0, 40) || `Voice ${sel + 1}`).replace(/^-+/, "");
    setPrimary("Saving…", null, true);
    try {
      const r = await work(holder, "Saving the voice to your ElevenLabs library", "voice_save", { id: p.id, name, describe: a.describe });
      a.voice = r.voice_id;
      a.voiceName = `${(r.name || name).split(",")[0].slice(0, 24)}, take ${sel + 1}`;
      await saveChannel(holder, "Saving the voice");
      go("story");
    } catch (e) { errBox(holder, e); draw(); }
  };
  const { holder } = screen({ who: el("span", {}, "Rocco ", el("span", { class: "okt" }, "✓ ElevenLabs connected")),
    q: "What should your narrator sound like?", help: "This voice reads every video. Say it in your own words; ElevenLabs makes three versions to listen to.",
    body: [tabs, el("div", { class: "field" }, desc), el("div", { style: "height:14px" }), takes], primary: { label: "Make three takes", fn: () => design() } });
  draw();
};

// 10 / 10b The first story: a series picks one story; standalone ticks several videos.
SCREENS.story = () => {
  const a = S.ans;
  const gen = S.gen;
  const series = a.format === "series";
  const list = el("div", { class: "opts" });
  const own = el("input", { class: "inp", placeholder: series ? "Or write your own story" : "Or write your own idea", "aria-label": "Your own idea", hidden: true });
  const queued = el("span", { class: "note" });
  if (!S.picked) S.picked = [];
  const draw = () => {
    list.replaceChildren(...S.ideas.map((x) => {
      const on = S.picked.includes(x.topic);
      return el("button", { class: "opt compact" + (on ? " sel" : ""), type: "button", "aria-pressed": String(on), onclick: () => {
        S.picked = series ? [x.topic] : (on ? S.picked.filter((t) => t !== x.topic) : [...S.picked, x.topic]);
        draw();
      } }, el("span", { class: series ? "r" : "c" }, !series && on ? "✓" : ""), el("div", {}, el("b", {}, x.topic), el("small", {}, x.why || "")));
    }));
    a.story = S.picked[0] || null;
    const days = Math.max(1, Math.ceil(S.picked.length / (a.perDay || 1)));
    queued.textContent = !series && S.picked.length ? `Queued ${S.picked.length} video${S.picked.length > 1 ? "s" : ""}, ${days} day${days > 1 ? "s" : ""}` : "";
    setPrimary(series ? "Write the sample" : "Write a sample of the first", next, !S.picked.length);
    renderSide("phone");
  };
  const more = async (count) => {
    try {
      const r = await work(holder, ai("Claude is digging up story ideas"), "propose", { slug: S.slug, count, avoid: S.ideas.map((x) => x.topic).slice(-40) },
        { sub: S.ideas.length ? "" : "I read up on the topic first. This can take a minute." });
      if (!live(gen)) return;
      const fresh = (r.ideas || []).filter((x) => x && x.topic);
      S.ideas = series ? fresh.concat(S.ideas.filter((x) => S.picked.includes(x.topic))) : S.ideas.concat(fresh);
      if (series && !S.picked.length && fresh[0]) S.picked = [fresh[0].topic];
      if (!series && !S.picked.length) S.picked = fresh.slice(0, 2).map((x) => x.topic);
      save();
      draw();
    } catch (e) { if (live(gen)) errBox(holder, e, [["Try again", () => more(count)]]); }
  };
  own.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || !own.value.trim()) return;
    e.preventDefault();
    const t = own.value.trim().slice(0, 300);
    S.ideas.unshift({ topic: t, why: "Your own idea" });
    S.picked = series ? [t] : [t, ...S.picked];
    own.value = ""; own.hidden = true;
    draw();
  });
  const next = async () => {
    setPrimary("Saving…", null, true);
    try {
      const keep = series ? [S.picked[0], ...S.ideas.map((x) => x.topic).filter((t) => t !== S.picked[0])] : S.picked;
      await work(holder, "Saving the ideas", "topics_add", { slug: S.slug, topics: keep.slice(0, 10) });
      // only the four first ideas during setup: the topic bank fills up later, once the channel runs
      S.sample = null;
      if (PRE.sample && PRE.sample.topic !== S.picked[0]) PRE.sample = null;   // they picked another first idea
      preSample();
      if (series) {
        const r = await work(holder, "Planning the season", "season_draft", { slug: S.slug, premise: S.picked[0] },
          { sub: "The cast, the places and every episode's cliffhanger. A few minutes." });
        S.bible = { title: (r.bible || {}).title, logline: (r.bible || {}).logline, premise: (r.bible || {}).premise,
          episodes: [].concat(...((r.bible || {}).arcs || []).map((x) => x.episodes || [])).map((e) => e.title), file: r.file };
      }
      save();
      go("sample");
    } catch (e) { errBox(holder, e); draw(); }
  };
  const { holder } = screen({ who: "Rocco · read up on the topic for you", q: series ? "Pick the first story." : "Your first videos.",
    help: series ? `Or write your own. It becomes a ${a.episodes}-episode series.` : "Each one stands on its own. Tick the ones you like; I'll keep finding more.",
    body: [list, el("div", { class: "row", style: "margin-top:12px;justify-content:flex-start" },
      el("button", { class: "link", type: "button", onclick: () => { own.hidden = false; own.focus(); } }, "+ Write my own"),
      el("span", { class: "note" }, "·"),
      el("button", { class: "link", type: "button", onclick: () => more(2) }, series ? "↻ Two others" : "↻ More ideas"), queued), own],
    primary: { label: "Write the sample", disabled: true, fn: next } });
  if (S.ideas.length) draw();
  else if (PRE.ideas) (async () => {
    try { await waitPre(holder, PRE.ideas, ai("Claude is digging up story ideas"), "propose"); }
    catch (_) { if (live(gen)) more(2); return; }
    if (!live(gen)) return;
    if (S.ideas.length) draw(); else more(2);
  })();
  else more(2);
};

// 11 / 11b The sample: every line tagged with its job, a timeline, and the checks on the right.
SCREENS.sample = () => {
  const a = S.ans;
  const gen = S.gen;
  const series = a.format === "series";
  const { holder } = screen({ q: "Writing the sample…", help: series ? "Episode one, line by line." : "The first video, line by line.",
    body: [], side: "checks", primary: { label: "Looks good", disabled: true } });
  const show = (r) => {
    const rows = r.rows || [];
    const total = Math.max(r.seconds || 0, rows.length ? rows[rows.length - 1].at + 3 : 0) || 1;
    a.hook = rows.length ? rows[0].say.replace(/^"|"$/g, "") : a.hook;
    const title = series ? `Episode one, ${(S.bible && S.bible.title) || a.story}.` : `${a.story}, in ${total} seconds.`;
    $("main").querySelector(".q").textContent = title;
    $("main").querySelector(".help").textContent = series
      ? `${total} seconds. Hook in the first breath, a rehook every time attention dips, a cliffhanger into episode two.`
      : "Hook in the first breath, a rehook when attention dips, a payoff whose last line leads back into the first.";
    const bar = el("div", { class: "tl", "aria-hidden": "true" }, rows.map((x, i) => el("i", { title: ROLE[x.role] || x.role,
      style: `flex:${Math.max(1, ((rows[i + 1] ? rows[i + 1].at : total) - x.at))};background:${ROLE_COLOR[x.role] || "#B5B4B0"};opacity:${LOUD.has(x.role) ? 1 : 0.45}` })));
    holder.replaceChildren(bar, el("div", { class: "tlx mono" }, el("span", {}, "0:00"), el("span", {}, clock(total / 2)), el("span", {}, clock(total))),
      el("div", {}, rows.map((x) => el("div", { class: "ln" }, el("span", { class: "tm" }, x.time || clock(x.at)),
        el("span", { class: "tag r-" + x.role }, ROLE[x.role] || cap(x.role)), el("span", { class: "say" }, x.say)))),
      series && S.bible && S.bible.episodes && S.bible.episodes.length ? el("details", { class: "season" },
        el("summary", {}, `The season: ${S.bible.title || a.story}, ${S.bible.episodes.length} episodes`),
        el("ol", {}, S.bible.episodes.map((t) => el("li", {}, t)))) : null);
    const foot = $("main").querySelector(".foot");
    foot.firstChild.replaceWith(el("span", { class: "row", style: "gap:8px" },
      el("button", { class: "back", type: "button", onclick: change }, "Change something"), el("span", { class: "note" }, "·"),
      el("button", { class: "back", type: "button", onclick: () => { S.sample = null; SCREENS.sample(); } }, "Write another")));
    setPrimary("Looks good", approve);
    renderSide("checks");
  };
  // "Change something": the lines become editable in place. Save keeps the edits as they are; a note
  // for Claude changes only that and keeps the other lines (the writer gets the sample as its draft).
  const editBase = () => {
    const rows = S.sample.rows || [], lines = (S.sample.script && S.sample.script.lines) || [];
    return rows.map((x, i) => ({ ...(lines.length === rows.length ? lines[i] : {}), say: x.say, screen: x.screen || "", beat: x.beat || "", role: x.role }));
  };
  const change = () => {
    if ($("main").querySelector(".edit-sample")) return;
    const base = editBase();
    const fit = (t) => { t.style.height = "auto"; t.style.height = `${t.scrollHeight}px`; };
    const boxes = [];
    holder.querySelectorAll(".ln").forEach((ln, i) => {
      const say = ln.querySelector(".say");
      if (!say || !base[i]) return;
      const t = el("textarea", { class: "say-edit", rows: 1, "aria-label": `Line ${i + 1}, ${ROLE[base[i].role] || base[i].role}` });
      t.value = base[i].say;
      t.addEventListener("input", () => fit(t));
      say.replaceWith(t);
      boxes.push([i, t]);
      setTimeout(() => fit(t), 0);
    });
    const ask = el("input", { class: "inp", placeholder: ai("Or tell Claude what to change. For example: a stronger hook"), "aria-label": ai("What Claude should change") });
    const edited = () => {
      const lines = base.map((b) => ({ ...b }));
      for (const [i, t] of boxes) lines[i].say = t.value.trim();
      return { title: (S.sample.script && S.sample.script.title) || undefined, lines };
    };
    const run = async (withClaude) => {
      const script = edited();
      if (!script.lines.some((l) => l.say)) return errBox(holder, { error: "Keep at least one line." });
      if (withClaude && !ask.value.trim()) return ask.focus();
      box.remove();
      try {
        const topic = series ? ((S.bible && (S.bible.logline || S.bible.premise)) || a.story) : a.story;
        const r = await work(holder, withClaude ? ai("Claude is changing just that") : "Saving your edits", "sample",
          { slug: S.slug, topic, standalone: !series || undefined, script, change: withClaude ? ask.value.trim() : undefined },
          withClaude ? { sub: "The other lines stay as they are.", img: "clap" } : {});
        if (!live(gen)) return;
        S.sample = r;
        save();
        save();
        show(r);
      } catch (err) { errBox(holder, err); holder.append(box); }
    };
    const box = el("form", { class: "edit-sample", onsubmit: (e) => { e.preventDefault(); run(!!ask.value.trim()); } },
      el("p", { class: "note" }, "Click any line to change its words. Empty a line to remove it."),
      el("div", { class: "row", style: "flex-wrap:nowrap;gap:8px" }, ask, el("button", { class: "ghost sm", type: "button", onclick: () => run(true) }, ai("Ask Claude"))),
      el("div", { class: "row", style: "gap:8px;margin-top:10px" },
        el("button", { class: "go sm", type: "button", onclick: () => run(false) }, "Save my edits"),
        el("button", { class: "back", type: "button", onclick: () => show(S.sample) }, "Cancel"),
        series ? el("button", { class: "back", type: "button", onclick: () => { box.remove(); reviseSeason(); } }, "Rewrite the whole season instead") : null));
    holder.append(box);
    if (boxes[0]) boxes[0][1].focus();
  };
  const reviseSeason = () => {
    const notes = el("input", { class: "inp", placeholder: "What should change in the season? For example: make the major the hero", "aria-label": "What should change" });
    const row = el("form", { class: "row", style: "margin-top:14px;flex-wrap:nowrap", onsubmit: async (e) => {
      e.preventDefault();
      if (!notes.value.trim()) return;
      row.remove();
      try {
        const r = await work(holder, "Rewriting the season", "season_revise", { slug: S.slug, notes: notes.value.trim() }, { sub: "A few minutes." });
        S.bible = { ...S.bible, title: (r.bible || {}).title || S.bible.title, logline: (r.bible || {}).logline };
        S.sample = null;
        SCREENS.sample();
      } catch (err) { errBox(holder, err); }
    } }, notes, el("button", { class: "ghost sm", type: "submit" }, "Rewrite"));
    holder.append(row);
    notes.focus();
  };
  const approve = async () => {
    setPrimary("Saving…", null, true);
    try {
      if (series) await work(holder, "Approving the season", "season_approve", { slug: S.slug });
      else quick("sample_keep", { slug: S.slug }).catch(() => { /* the first video writes its own script then */ });
      save();
      go("golive");
    } catch (e) { errBox(holder, e); setPrimary("Looks good", approve); }
  };
  if (S.sample) return show(S.sample);
  if (!series && PRE.sample && PRE.sample.topic === a.story) {
    const pre = PRE.sample;
    (async () => {
      try {
        const r = await waitPre(holder, pre, "Writing the first video", null, { sub: "Line by line, with each line's job.", img: "clap" });
        if (!live(gen)) return;
        S.sample = r;
        save();
        show(r);
      } catch (_) { if (PRE.sample === pre) PRE.sample = null; if (live(gen)) SCREENS.sample(); }
    })();
    return;
  }
  (async () => {
    try {
      const topic = series ? ((S.bible && (S.bible.logline || S.bible.premise)) || a.story) : a.story;
      const r = await work(holder, series ? "Writing episode one" : "Writing the first video", "sample", { slug: S.slug, topic, standalone: !series || undefined },
        { sub: "Line by line, with each line's job.", img: "clap" });
      if (!live(gen)) return;
      S.sample = r;
      save();
      show(r);
    } catch (e) { if (live(gen)) errBox(holder, e, [["Try again", () => SCREENS.sample()]]); }
  })();
};

// 12 Go live: accounts connected right here.
SCREENS.golive = () => {
  const gen = S.gen;
  const body = el("div", { class: "opts", style: "gap:8px" });
  const { holder } = screen({ q: "Connect where your videos go.",
    help: "Sign in to each account once. reel-studio posts on the schedule you set, and only approved videos go out.",
    body: [body], side: "golive",
    secondary: [el("button", { class: "ghost", type: "button", onclick: () => next(true) }, "Skip for now")],
    primary: { label: "Continue", disabled: true, fn: () => next(false) } });
  const next = async (skip) => {
    setPrimary("Saving…", null, true);
    quick("tunnel_stop", {}).catch(() => {});      // the sign-in address is only needed on this screen
    try {
      if (!skip && S.accounts && S.slug) for (const acc of S.accounts) {
        if (S.assign[acc.id] && !(acc.channels || []).includes(S.slug))
          await work(holder, `Posting to ${acc.handle || acc.platform} from this channel`, "account_assign", { id: acc.id, slugs: [S.slug] });
      }
      go(MODE === "connect" ? "connected" : MODE === "channel" ? "finish" : "telegram");
    } catch (e) { errBox(holder, e); setPrimary("Continue", () => next(false)); }
  };
  const draw = () => {
    const byPlat = {};
    for (const acc of S.accounts) (byPlat[acc.platform] = byPlat[acc.platform] || []).push(acc);
    body.replaceChildren(...Object.entries(PLATFORM).map(([plat, [ic, name]]) => {
      const accs = (byPlat[plat] || []).filter((x) => x.status !== "disconnected");
      if (!accs.length) {
        const row = el("div", { class: "acct", "data-plat": plat }, el("span", { class: "ic" }, ic), el("div", { class: "tx" }, el("b", { style: "font-weight:500" }, name)));
        row.append(el("div", { class: "end" }, el("button", { class: "ghost sm", type: "button", onclick: () => connect(plat, row) }, "Connect")));
        return row;
      }
      return el("div", {}, accs.map((acc) => {
        if (S.assign[acc.id] === undefined) S.assign[acc.id] = true;
        return el("div", { class: "acct" }, el("span", { class: "ic" }, ic), el("div", { class: "tx" }, el("b", { style: "font-weight:500" }, name), el("span", {}, ` · ${acc.handle || ""}`)),
          el("div", { class: "end" }, acc.status && acc.status !== "ok" ? el("span", { class: "badt" }, cap(acc.status)) : el("span", { class: "okt" }, "✓ Connected"),
            S.slug && el("label", {}, el("input", { type: "checkbox", checked: S.assign[acc.id] || null, onchange: (e) => { S.assign[acc.id] = e.target.checked; } }), "Use for this channel")));
      }));
    }));
    body.append(el("p", { class: "note", style: "margin:6px 0 0" }, "Skip and videos wait in Ready. Connect any time from Settings."));
    setPrimary("Continue", () => next(false));
  };
  const connect = async (plat, row) => {
    const end = row.querySelector(".end");
    end.replaceChildren(el("span", { class: "spin" }), el("span", { class: "note" }, "Checking the sign-in address"));
    const chk = await connectCheck(plat);
    if (!live(gen)) return;
    if (chk.error && !chk.checks) { errBox(holder, chk); draw(); return; }
    if (!chk.ready) {
      connectSetup(body, plat, chk, () => {
        draw();
        const again = [...body.querySelectorAll(".acct")].find((x) => x.dataset.plat === plat);
        if (again) connect(plat, again);
      }, draw);
      return;
    }
    end.replaceChildren(el("span", { class: "spin" }), el("span", { class: "note" }, "Waiting for you in the browser"));
    try {
      let r = await quick("account_connect", { platform: plat, slug: S.slug || undefined });
      if (r.candidates && r.candidates.length) {
        end.replaceChildren(el("span", { class: "note" }, "Which one?"), ...r.candidates.map((c) => el("button", { class: "ghost sm", type: "button", onclick: async () => {
          end.replaceChildren(el("span", { class: "spin" }));
          try { r = await quick("account_pick", { pending: r.pending, remote_id: c.id }); S.accounts.push(r.account); draw(); } catch (e) { errBox(holder, e); draw(); }
        } }, c.name || c.handle || c.id)));
        return;
      }
      if (r.account) S.accounts.push(r.account);
      if (live(gen)) draw();
    } catch (e) { if (live(gen)) { errBox(holder, e); draw(); } }
  };
  (async () => {
    try {
      const r = await work(holder, "Looking at your accounts", "account_list", {});
      if (!live(gen)) return;
      S.accounts = r.accounts || [];
      draw();
    } catch (_) { if (live(gen)) noAccountsPanel(body); }
  })();
};
// ---- before a sign-in: the sign-in address (tunnel) and the user's own developer app ----
// `connect check` fails while something is missing; its checks still come back in the error's result.
async function connectCheck(plat) {
  try { return await quick("connect_check", { platform: plat }); }
  catch (e) { return e.result && e.result.checks ? e.result : e; }
}
const APP_GUIDE = {
  meta: { name: "Facebook and Instagram", url: "https://developers.facebook.com/apps", steps: [
    "Create app → Other → Business.",
    "Add the Facebook Login product.",
    "Facebook Login → Settings → Valid OAuth Redirect URIs: paste the address above, then Save changes.",
    "App settings → Basic: keep the App ID and App Secret open for the next button."],
    note: "Instagram must be a Professional account (Business or Creator) linked to your Facebook Page." },
  youtube: { name: "YouTube", url: "https://console.cloud.google.com", steps: [
    "Create a project and enable YouTube Data API v3.",
    "OAuth consent screen: External, add yourself as a test user, then Publish app.",
    "Credentials → Create OAuth client ID → Web application. Authorized redirect URIs: paste the address above.",
    "Keep the client id and secret open for the next button."] },
  tiktok: { name: "TikTok", url: "https://developers.tiktok.com", steps: [
    "Create an app. Add Login Kit (Web) and Content Posting API with Direct Post on.",
    "Login Kit → Web → Redirect URI: paste the address above.",
    "Keep the Client key and Client secret open for the next button."],
    note: "Until TikTok audits your app, posts are private." },
};
function connectSetup(body, plat, chk, ready, cancel) {
  const holder = $("main").querySelector(".content");
  const app = { facebook: "meta", instagram: "meta" }[plat] || plat;
  const guide = APP_GUIDE[app];
  const ok = (name) => (chk.checks || []).some((c) => c.name === name && c.ok && !c.warning);
  const hasAddr = ok("tunnel address"), reaches = ok("tunnel reaches this studio");
  const hasApp = ok(`${app} app keys saved`) && (app !== "meta" || ok("meta app keys valid"));
  const recheck = async () => {
    const r = await work(holder, "Checking again", "connect_check", { platform: plat }).catch((e) => e.result || e);
    if (r && r.ready) return ready();
    if (r && r.checks) return connectSetup(body, plat, r, ready, cancel);
    errBox(holder, r || {});
  };
  const run = async (title, action, params, sub) => {
    try { await work(holder, title, action, params, { sub, img: "read", signIn: action === "tunnel_auto" }); await recheck(); }
    catch (e) { errBox(holder, e); }
  };
  const row = (...kids) => el("div", { style: "display:flex;gap:8px;align-items:center;flex-wrap:wrap" }, ...kids);
  const note = (...kids) => el("p", { class: "note", style: "margin:0" }, ...kids);
  const section = (n, done, title, ...kids) => el("div", { class: "acct", style: "display:block" },
    el("div", { style: "display:flex;justify-content:space-between;align-items:center;gap:8px" },
      el("b", { style: "font-weight:500" }, `${n}. ${title}`),
      el("span", { class: done ? "okt" : "badt" }, done ? "✓ Done" : "To do")),
    done ? null : el("div", { style: "margin-top:10px;display:grid;gap:8px" }, ...kids));

  // 1. the address
  let addr;
  if (!hasAddr) {
    let tool = "ngrok";
    const inp = el("input", { class: "inp", style: "flex:1;min-width:220px", "aria-label": "Your address" });
    const hint = note();
    const tabs = row(
      el("button", { class: "ghost sm", type: "button", "data-t": "ngrok", onclick: () => pick("ngrok") }, "ngrok (no domain needed)"),
      el("button", { class: "ghost sm", type: "button", "data-t": "cloudflare", onclick: () => pick("cloudflare") }, "My domain on Cloudflare"));
    const pick = (t) => {
      tool = t;
      inp.placeholder = t === "ngrok" ? "your-name.ngrok-free.app" : "studio.yourdomain.com";
      hint.replaceChildren(...(t === "ngrok"
        ? ["Free. Sign up, then copy your free static domain from ",
           el("a", { href: "https://dashboard.ngrok.com/domains", target: "_blank", rel: "noopener" }, "dashboard.ngrok.com/domains"),
           ". The first time, the Terminal asks for your ngrok authtoken (it stays hidden)."]
        : ["Pick a subdomain of your domain. The first time, a browser window asks you to authorize Cloudflare."]));
      tabs.querySelectorAll("button").forEach((b) => { b.style.borderColor = b.dataset.t === t ? "currentColor" : ""; });
    };
    pick("ngrok");
    const make = el("button", { class: "ghost sm", type: "button", onclick: () => {
      const v = inp.value.trim();
      if (!v) { inp.focus(); return; }
      if (make.disabled) return;
      make.disabled = true; make.textContent = "Making…";
      run("Making your sign-in address", "tunnel_auto", tool === "ngrok" ? { tool, domain: v } : { tool, hostname: v },
        tool === "ngrok" ? "Installing ngrok if needed" : "Authorize Cloudflare in the browser window that opens")
        .finally(() => { make.disabled = false; make.textContent = "Make it"; });
    } }, "Make it");
    addr = section(1, false, "A sign-in address for this computer", tabs, hint, row(inp, make),
      note("The platforms don't accept localhost: they send each sign-in back to this address. With your own domain on Cloudflare it is also where you open your studio from anywhere, with your account."));
  } else if (!reaches) {
    const c = (chk.checks || []).find((x) => x.name === "tunnel reaches this studio") || {};
    addr = section(1, false, "Start the sign-in address", note(cap(c.detail || "The address doesn't answer yet.")),
      row(el("button", { class: "ghost sm", type: "button",
        onclick: () => run("Starting the sign-in address", "tunnel_start", {}, "Waiting until it answers") }, "Start it")));
  } else addr = section(1, true, "A sign-in address for this computer");

  // 2. the app
  const uri = chk.redirect_uri;
  const copy = el("button", { class: "ghost sm", type: "button", onclick: () => {
    navigator.clipboard.writeText(uri).then(() => { copy.textContent = "Copied"; setTimeout(() => { copy.textContent = "Copy"; }, 1500); }).catch(() => {});
  } }, "Copy");
  const appSec = hasApp ? section(2, true, `Your own ${guide.name} app`) : section(2, false, `Your own ${guide.name} app`,
    uri ? row(el("code", { style: "overflow-wrap:anywhere;flex:1" }, uri), copy) : note("The redirect address shows here after step 1."),
    el("ol", { style: "margin:0;padding-left:20px;display:grid;gap:4px" }, guide.steps.map((t) => el("li", {}, t))),
    guide.note ? note(guide.note) : null,
    row(el("a", { class: "ghost sm", href: guide.url, target: "_blank", rel: "noopener", style: "text-decoration:none" }, `Open ${guide.url.replace("https://", "")}`),
      el("button", { class: "ghost sm", type: "button", disabled: uri ? null : true,
        onclick: () => run("Waiting for the keys in the Terminal", "key_in_terminal", { which: app }, "Paste them there; the secret stays hidden") }, "Paste the keys in the Terminal")));

  const prompt = `/connect ${PLATFORM[plat][1]}: set up direct posting in this reel-studio folder. Make the sign-in address${hasAddr ? " (already saved: check it reaches the studio)" : " (I'll tell you whether to use ngrok or my Cloudflare domain)"}, then my own ${guide.name} app, then sign in and connect my account to a channel. Do the clicking in the browser; I sign in and paste secrets only into hidden Terminal prompts.`;
  const copyPrompt = el("button", { class: "ghost sm", type: "button", onclick: () => {
    navigator.clipboard.writeText(prompt).then(() => { copyPrompt.textContent = "Copied: paste it into Claude Code"; setTimeout(() => { copyPrompt.textContent = "Copy a prompt for Claude Code"; }, 2500); }).catch(() => {});
  } }, "Copy a prompt for Claude Code");
  body.replaceChildren(
    el("p", { class: "help", style: "margin:0 0 4px" }, `Before ${PLATFORM[plat][1]}: two things, once, about 10 minutes. reel-studio runs on your computer, so it posts through your own app.`),
    row(note("Rather have Claude do it? Open Claude Code in the reel-studio folder and paste this."), copyPrompt),
    addr, appSec,
    row(el("span", { style: "flex:1" }),
      el("button", { class: "ghost sm", type: "button", onclick: cancel }, "Not now"),
      el("button", { class: "ghost sm", type: "button", onclick: () => recheck() }, "Check again")));
}

// When accounts can't be listed here: go on, videos wait in Ready until an account is connected.
function noAccountsPanel(body) {
  body.replaceChildren(el("p", { class: "small" }, "Accounts can't be connected right now. Videos wait in Ready; connect any time with ./studio.sh account connect."));
  setPrimary("Continue", () => { save(); go(MODE === "channel" ? "finish" : "telegram"); });
}

// 12b Updates on Telegram: three switches, a QR code, and the page waits for Start.
SCREENS.telegram = () => {
  const gen = S.gen;
  const ev = S.ans.events || (S.ans.events = { made: true, posted: true, problem: true });
  const switches = el("div", {}, [["made", "🎬 A new video is made, with the video itself"], ["posted", "✅ A video was posted"], ["problem", "⚠️ Something needs you"]].map(([k, l]) =>
    el("div", { class: "sw" }, el("span", {}, l), el("div", { class: "tgl", role: "group", "aria-label": l }, [[true, "On"], [false, "Off"]].map(([v, t]) =>
      el("button", { class: ev[k] === v ? "on" : "", type: "button", "aria-pressed": String(ev[k] === v), onclick: (e) => {
        ev[k] = v;
        for (const b of e.target.parentNode.children) { const on = b === e.target; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); }
      } }, t))))));
  const link = el("div");
  const { holder } = screen({ q: "Want updates on your phone?", help: "I'll message you on Telegram. Only three kinds of message, never summaries or tips.",
    body: [switches, link], side: "telegram",
    secondary: [el("button", { class: "ghost", type: "button", onclick: () => go("finish") }, "Skip")],
    primary: { label: "Finish setup", fn: async () => {
      setPrimary("Saving…", null, true);
      try { if (S.ans.tgLinked || S.ans.tgBot) await work(holder, "Saving your choices", "notify_events", ev); } catch (e) { errBox(holder, e); }
      go("finish");
    } } });
  if (S.tgStatus === undefined) {
    link.replaceChildren(el("div", { class: "wait", style: "margin-top:18px" }, el("span", { class: "spin" }), el("span", {}, "Checking Telegram…")));
    (async () => {
      let st = null;
      try { st = await quick("notify_status", {}); } catch (_) { st = null; }
      if (!live(gen)) return;
      S.tgStatus = st || {};
      if (st && st.events) for (const k of ["made", "posted", "problem"]) if (typeof st.events[k] === "boolean") ev[k] = st.events[k];
      const tg = (st && st.telegram) || {};
      if (tg.linked) { S.ans.tgLinked = true; S.ans.tgChat = tg.chat || ""; }
      if (tg.bot) { S.ans.tgBot = true; S.ans.tgFather = true; }
      SCREENS.telegram();
    })();
    return;
  }
  link.replaceChildren(tgSteps(gen, holder));
};

// The Telegram guided steps: BotFather, paste the token, open your bot. Each lights up when the one before is done.
function tgSteps(gen, holder) {
  const box = el("div", { class: "tgsteps", style: "margin-top:20px" });
  let linking = false;
  const cur = () => S.ans.tgLinked ? 4 : S.ans.tgBot ? 3 : S.ans.tgFather ? 2 : 1;
  const tokenSaved = () => { S.ans.tgBot = true; S.ans.tgFather = true; if (S.upJob) S.upStale = true; render(); };
  const terminalButton = () => el("button", { class: "ghost sm", type: "button", onclick: async (e) => {
    e.target.disabled = true;
    try { await work(holder, "Waiting for the bot token in the Terminal…", "key_in_terminal", { which: "telegram" }, { img: "read" }); if (live(gen)) tokenSaved(); }
    catch (err) { errBox(holder, err); e.target.disabled = false; }
  } }, "Paste it in the Terminal");
  const pasteBody = () => {
    if (typeof window.termPanel === "function") {
      const slot = el("div", { class: "tgterm" });
      try {
        slot.append(window.termPanel({ which: "telegram", onDone: () => { if (live(gen)) tokenSaved(); },
          onFallback: () => { if (live(gen)) slot.replaceChildren(terminalButton()); } }));
      } catch (_) { slot.replaceChildren(terminalButton()); }
      return slot;
    }
    return terminalButton();
  };
  const linkBody = () => {
    const out = el("div", { class: "tgact" }, el("div", { class: "wait", style: "padding:8px 12px" }, el("span", { class: "spin" }), el("span", {}, "Making your link…")));
    if (linking) return out;
    linking = true;
    (async () => {
      try {
        const r = await quick("telegram_link", {});
        if (!live(gen)) return;
        const bot = r.bot ? "@" + String(r.bot).replace(/^@/, "") : "your bot";
        const state = el("div", { class: "wait", style: "margin-top:10px;padding:8px 12px" }, el("span", { class: "spin" }), el("span", {}, "Waiting for you to press Start…"));
        out.replaceChildren(
          r.url ? el("a", { class: "go tgopen", href: r.url, target: "_blank", rel: "noopener noreferrer" }, "Open your bot ↗") : el("span"),
          el("p", { class: "note", style: "margin:8px 0 0" }, `or open Telegram and send /start to ${bot}`), state);
        const w = await quick("telegram_wait", {});
        if (!live(gen)) return;
        if (w.linked) { S.ans.tgLinked = true; S.ans.tgChat = w.chat || ""; S.ans.tgLinkedNow = true; render(); }
        else { linking = false; state.replaceChildren(el("span", {}, "No Start yet. "), el("button", { class: "link", type: "button", onclick: () => render() }, "Try again")); }
      } catch (e) { linking = false; if (live(gen)) errBox(holder, e, [["Try again", () => render()]]); }
    })();
    return out;
  };
  const STEPS = [
    ["Open @BotFather", "In Telegram, send /newbot, pick a name, and copy the token it gives you.", () => el("div", { class: "tgact" },
      el("a", { class: "go tgopen", href: "https://t.me/BotFather", target: "_blank", rel: "noopener noreferrer",
        onclick: () => setTimeout(() => { if (live(gen) && cur() === 1) { S.ans.tgFather = true; render(); } }, 400) }, "Open @BotFather ↗"),
      el("button", { class: "link", type: "button", style: "margin-left:12px", onclick: () => { S.ans.tgFather = true; render(); } }, "I have the token"))],
    ["Paste the token", "It stays on this computer, never in this chat.", () => el("div", { class: "tgact" }, pasteBody())],
    ["Open your bot", "Press Start in Telegram and you're linked. Nothing to copy.", linkBody],
  ];
  function render() {
    if (!live(gen)) return;
    const c = cur();
    box.replaceChildren(...STEPS.map(([t, sub, body], i) => {
      const n = i + 1, st = n < c ? "done" : n === c ? "cur" : "next";
      return el("div", { class: "tgs " + st, style: `animation-delay:${i * 0.08}s` },
        el("span", { class: "tgn" }, st === "done" ? "✓" : String(n)),
        el("div", { class: "tgb" }, el("b", {}, t), st === "next" ? null : el("div", { class: "note" }, st === "done" ? "Done" : sub),
          st === "cur" ? body() : null));
    }), ...(c === 4 ? [el("p", { class: "okt tgdone" }, `✓ Linked${S.ans.tgChat ? " to " + S.ans.tgChat : ""}. Your next video will arrive there.`)] : []));
  }
  render();
  return box;
}

// Finishing: start the studio (first setup) and switch the channel on, then celebrate.
SCREENS.finish = () => {
  const gen = S.gen;
  const { holder } = screen({ q: MODE === "channel" ? "Putting the channel on the floor…" : "Starting your studio…",
    help: MODE === "channel" ? "One moment." : "The dashboard opens first. The voice and the workers keep starting behind it.", body: [], backTo: false, side: "phone" });
  (async () => {
    try {
      if (MODE === "setup") {
        if (S.upStale) {
          if (S.upJob) { try { await work(holder, "Finishing the first start", null, null, { job: S.upJob, flavour: "up" }); } catch (_) { /* started again below */ } }
          S.upJob = null; S.upStale = false;
        }
        if (!S.upJob) S.upJob = await startJob("up", {});
        try { await work(holder, "Starting the studio", null, null, { job: S.upJob, flavour: "up", sub: "The database and the dashboard." }); } catch (e) { S.upJob = null; throw e; }
        await work(holder, "Switching your channel on", "channel_on", { slug: S.slug });
        // after channel_on, so the two don't start the same containers at once; the dashboard shows its progress
        await work(holder, "Starting the voice and the workers", "up_rest", {});
        try { S.status = await quick("status", {}); } catch (_) { S.status = null; }
        try { S.address = (await quick("studio_address", {})).url || null; } catch (_) { S.address = null; }
      }
      if (!live(gen)) return;
      track("onboarding_completed", { mode: MODE });
      go("congrats");
    } catch (e) { if (live(gen)) errBox(holder, e, [["Try again", () => SCREENS.finish()]]); }
  })();
};

// 13 Congrats: a confetti burst from behind Rocco every five seconds; he cheers and hops.
SCREENS.congrats = () => {
  const a = S.ans;
  $("body").classList.add("solo");
  renderSide("none");
  try { localStorage.removeItem(SAVE_KEY); } catch (_) { /* nothing kept */ }
  const finish = async (hash) => {
    if (!(await reachable(S.dashboard))) return cantReach(() => finish(hash));   // setup stays up meanwhile
    try { await post("/api/finish", { setup: MODE === "setup" }); } catch (_) { /* already stopped */ }
    if (MODE === "setup") S.left = true;
    location.replace(S.dashboard + "/" + (hash || ""));   // replace: Back from the floor doesn't return here
  };
  const channel = MODE === "channel";
  // The first video's real stage, from `status`, polled while this screen is up. Before a story exists: "Starting".
  const PIPE = [["Script", ["outline", "script"]], ["Review", ["review"]], ["Voice", ["voice"]], ["Video", ["render"]], ["Post", ["publish"]]];
  const pipe = el("div", { class: "cgpipe" });
  const pipeNote = el("div", { class: "note" });
  const drawPipe = () => {
    const story = S.status && (S.status.stories || []).find((x) => x.channel === S.slug && x.status === "active" && !x.preview);
    const at = story ? PIPE.findIndex(([, st]) => st.includes(String(story.stage || ""))) : -1;
    pipe.replaceChildren(...PIPE.map(([t], i) => el("div", { class: i < at ? "done" : i === at ? "now" : "" },
      el("i"), el("span", {}, i === at ? el("span", { class: "spin" }) : null, t))));
    pipeNote.textContent = story ? (story.topic ? `“${story.topic}”` : "") : "Starting up. This updates by itself.";
  };
  drawPipe();
  const poll = async () => {
    if (S.screen !== "congrats" || !pipe.isConnected) return;
    try { S.status = await quick("status", {}); drawPipe(); } catch (_) { /* try again next time */ }
    setTimeout(poll, 10000);
  };
  if (!channel) setTimeout(poll, 4000);
  const hero = el("div", { class: "cghead" },
    el("img", { class: "cgrocco", src: "/static/rocco-cheer.png", alt: "Rocco cheering" }),
    el("div", { class: "cgr1" },
      el("div", { class: "cglive" }, el("span", { class: "livedot" }), channel ? "New channel" : "Live"),
      el("h1", { class: "cgtitle" }, channel ? `${channelName()} is ready!` : "Your studio is live!"),
      el("p", { class: "help", style: "margin:0;font-size:16px;color:var(--soft)" }, channel
        ? "It stays off until you switch it on. Nothing posts until you say so."
        : `${channelName()} is on. From now on reel-studio makes, checks and posts your videos by itself.`)));
  const making = channel ? null : el("div", { class: "cgcard", role: "status" },
    el("div", { class: "cgcardhd" }, el("b", {}, a.format === "series" ? "Episode one is being made" : "Your first video is being made"),
      el("span", { class: "note" }, "Posts at the first posting time")),
    pipe, pipeNote);
  const foot = el("div", { class: "cgfoot" },
    el("span", { class: "note" }, channel ? "" : a.tgLinked ? "You can close this page. Telegram tells you when the video is made." : "You can close this page. The dashboard shows every video."),
    el("div", { style: "display:flex;gap:10px" },
      channel ? el("button", { class: "ghost", type: "button", onclick: async (e) => {
        e.target.disabled = true;
        try { await quick("channel_on", { slug: S.slug }); e.target.textContent = "✓ It's on"; } catch (err) { e.target.disabled = false; e.target.textContent = cap(err.error || "That didn't work"); }
      } }, "Switch it on now") : el("button", { class: "ghost", type: "button", onclick: () => finish("#/floor") }, "Watch it being made"),
      el("button", { class: "go cgbig", type: "button", id: "primary", onclick: () => finish("#/floor") }, channel ? "Back to the floor" : "Go to the Factory floor", el("kbd", {}, "↵"))));
  const col = el("div", { class: "cgcol" }, hero, making, foot);
  const wrap = el("div", { class: "cgwrap" }, confetti("40%", "40%"), col);
  $("main").style.padding = "0";
  $("main").replaceChildren(wrap);
  $("body").classList.remove("solo");
  renderSide("phone");
  [["30%", "34%", 1600], ["52%", "30%", 3200]].forEach(([l, t, ms]) => setTimeout(() => { if (S.screen === "congrats" && wrap.isConnected) wrap.prepend(confetti(l, t)); }, ms));
};

// Can this browser open the dashboard? Not when the studio runs on a server and only setup's port was
// brought over SSH: then the page says how to bring the dashboard's port too, and tries again.
async function reachable(url) {
  if (S.fake) return true;
  try {
    await fetch(url + "/", { mode: "no-cors", cache: "no-store", signal: AbortSignal.timeout(5000) });
    return true;
  } catch (_) { return false; }
}
function cantReach(retry) {
  const where = $("main").querySelector(".cgcol") || $("main");
  where.querySelectorAll(".err").forEach((n) => n.remove());
  errBox(where, { error: `Your browser can't open ${S.dashboard} yet`,
    hint: "Your studio runs on a server. On your own computer, run this in a new terminal and leave it open, then try again.",
    command: S.ssh || `ssh -L ${S.dashboard.split(":").pop()}:localhost:${S.dashboard.split(":").pop()} <you>@<your server>` },
  [["Try again", retry]]);
}

// Finish later: answers stay in this browser; ./setup.sh picks them up again.
function finishLater() {
  if (MODE === "channel") { location.href = S.dashboard; return; }
  save();
  const at = S.screen;
  rail("later");
  $("body").classList.add("solo");
  renderSide("none");
  $("main").replaceChildren(el("div", { class: "center" },
    rocco({ w: 200, h: 190, img: "wave", bubble: "See you soon" }),
    el("div", { class: "hero", style: "font-size:40px;margin-bottom:10px" }, "Saved. Finish any time."),
    el("p", { class: "help", style: "text-align:center;margin:0 auto 24px" }, "Your answers stay in this browser. Run ./setup.sh again and press Pick up where you left off. Nothing is made or posted meanwhile."),
    el("button", { class: "go", type: "button", id: "primary", onclick: () => { S.screen = ""; go(at, false); } }, "Keep going now", el("kbd", {}, "↵"))));
}

// The end of /?mode=connect: accounts connected from the setup chat after setup.
SCREENS.connected = () => {
  screen({ q: "Connected.", help: "Your videos post to these accounts on your schedule. Meta asks you to sign in again in about 60 days: open this page again then.",
    body: [], backTo: false, side: "golive",
    primary: { label: "Open the dashboard", fn: () => { location.href = S.dashboard; } } });
};

// The studio has an account and this browser has no session (none yet, signed out, or 24 hours passed).
SCREENS.signin = () => {
  const field = (label, attrs) => {
    const input = el("input", { ...attrs, "aria-label": label });
    return [input, el("label", {}, label, input)];
  };
  const [email, emailRow] = field("Email", { type: "email", autocomplete: "username", placeholder: "you@example.com", value: S.ans.account || "" });
  const [pw, pwRow] = field("Password", { type: "password", autocomplete: "current-password" });
  const holder = el("div", { class: "msgs" });
  const btn = el("button", { class: "go", type: "submit", id: "primary" }, "Sign in", el("kbd", {}, "↵"));
  const submit = async (ev) => {
    ev.preventDefault();
    if (btn.disabled) return;
    holder.replaceChildren();
    if (!email.value.trim() || !pw.value) return errBox(holder, { error: "Enter your email and password." });
    btn.disabled = true;
    try {
      await post("/api/login", { email: email.value.trim(), password: pw.value });
      location.reload();
    } catch (e) {
      btn.disabled = false;
      errBox(holder, e);
    }
  };
  $("body").classList.add("solo");
  $("main").replaceChildren(el("div", { class: "center" }, el("form", { class: "signup", onsubmit: submit },
    el("img", { class: "rocco", src: "/static/rocco-wave.png", alt: "" }),
    el("h1", {}, "Sign in to your studio"),
    el("p", { class: "lead" }, "You stay signed in for 24 hours."),
    holder, emailRow, pwRow, btn,
    // not in the database yet: `users password` can't reach it, so it is made again
    el("p", { class: "fine" }, S.waiting ? "Forgot the password? In the studio folder: rm .studio-account .studio-signin, then reload and create the account again."
      : "Forgot the password? In the studio folder: ./studio.sh users password <email>"))));
  $("signout").hidden = true;
  $("later").hidden = true;
  $("rail").replaceChildren();
  renderSide("none");
  setTimeout(() => (email.value ? pw : email).focus(), 0);
};
function signInAgain() {
  if (S.screen === "signin") return;
  S.screen = "signin";
  S.gen++;
  stopAudio();
  closeDrawer();
  SCREENS.signin();
}
function showSignOut() { $("signout").hidden = false; }
async function signOut() {
  try { await post("/api/logout", {}); } catch (_) { /* gone anyway */ }
  location.reload();
}

// ---- start --------------------------------------------------------------------------------
// Back from the floor into a page the browser kept: setup is over, so on to the floor again.
window.addEventListener("pageshow", (e) => { if (e.persisted && S.left) location.replace(S.dashboard + "/#/floor"); });
(async () => {
  $("later").addEventListener("click", finishLater);
  $("signout").addEventListener("click", signOut);
  let h;
  try {
    h = await (await fetch("/api/hello")).json();
    S.token = h.token;
    S.fake = !!h.fake;
    S.dashboard = h.dashboard || S.dashboard;
    S.ssh = h.ssh || "";
    if (h.finished && MODE === "setup") { location.replace(S.dashboard + "/#/floor"); return; }   // setup is over
    track("$pageview", { path: "/", mode: MODE });
    document.addEventListener("click", (e) => {
      const t = e.target.closest && e.target.closest("button, a");
      if (t) track("click", { tag: t.tagName.toLowerCase(), target: t.id || (t.classList[0] || ""), step: S.screen || "" });
    }, true);
  } catch (_) {
    $("main").replaceChildren(el("div", { class: "err" }, el("b", {}, "I can't reach the setup server."), el("div", { class: "hint" }, "Is ./setup.sh still running?")));
    return;
  }
  S.waiting = !!h.waiting;
  if (h.account && !h.signed_in) {          // signed out: nothing but the sign-in screen
    renderSide("none");
    return signInAgain();
  }
  if (h.signed_in) {
    showSignOut();
    if (h.email) S.ans.account = h.email;   // the first screen shows the account, not "create"
  }
  if (MODE === "connect") {
    const ch = new URLSearchParams(location.search).get("channel") || "";
    if (/^[a-z0-9][a-z0-9-]{0,29}$/.test(ch)) S.slug = ch;     // which channel posts to what is connected
    S.history = [];
    go("golive", false);
  } else if (MODE === "channel") {
    S.ans.claude = "Connected";
    S.history = [];
    track("onboarding_started", { mode: MODE });
    go("channel", false);
  } else if (!h.signed_in) go("account", false);   // also: add a channel or connect with no account yet -> the first screen
  else {                                // a refresh: back to the step they were on, never the account form
    const r = saved();
    if (!resumable(r) || (r.ans || {}).account !== h.email) return go("hello", false);
    if (r.screen === "claude" || r.screen === "apikey") {     // normally learned on the welcome screen
      try { S.claudeCode = !!(await quick("detect", {})).claude_on_path; } catch (_) { /* the screen offers to install it */ }
    }
    pickUp(r);
  }
})();
