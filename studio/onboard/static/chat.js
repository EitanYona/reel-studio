// The setup chat: Rocco asks one question at a time; every step runs a real ./studio.sh command
// through the local setup server (studio/onboard/server.py). No framework, no build step.
//
// The thread reads top to bottom. The answer buttons for the current question sit in the thread,
// right under Rocco's latest message; the text box at the bottom shows only when typing is an option.
"use strict";

const $ = (id) => document.getElementById(id);
const thread = $("thread");
const scroller = document.querySelector(".scroll");
const S = { ans: {}, token: "", dashboard: "http://localhost:4020", lastWho: "", lastCC: null,
  upJob: null, initDone: false, slug: "", shown: [], set: [], idea: "", bible: null, postiz: "none",
  busy: false, looks: [], voices: [], samples: null, audio: null, upStale: false };
const STEPS = ["hello", "connect", "about", "audience", "language", "format", "telling", "length", "pace", "post",
  "look", "voice", "ideas", "bible", "sample", "done"];
const LANGS = { english: "en", hebrew: "he", spanish: "es", french: "fr", german: "de", portuguese: "pt", italian: "it",
  arabic: "ar", russian: "ru", japanese: "ja", chinese: "zh", hindi: "hi", dutch: "nl", turkish: "tr", polish: "pl",
  korean: "ko", greek: "el", swedish: "sv", ukrainian: "uk", indonesian: "id", "עברית": "he", "español": "es" };
const PLAY = '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M7 4l13 8-13 8z"/></svg>';
const STOP = '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>';
const RECOMMENDED_VOICES = ["af_heart", "am_michael", "bf_emma"];
const NUMBERS = { one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10,
  twenty: 20, thirty: 30 };
const SVG = {
  check: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12l5 5L20 7"/></svg>',
  warn: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" aria-hidden="true"><path d="M12 7v6M12 17h.01"/></svg>',
  lock: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>',
  star: '<svg class="star" width="15" height="15" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2l2.4 6.9L21 9.6l-5.2 4.3L17.6 21 12 17l-5.6 4 1.8-7.1L3 9.6l6.6-.7z"/></svg>',
  pencil: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16v4z"/><path d="M14 6l4 4"/></svg>',
  arrow: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
  bulb: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#6A45F5" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" style="flex:none;margin-top:2px"><path d="M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.7V17h8v-2.3A7 7 0 0 0 12 2z"/></svg>',
};

// ---- tiny DOM helpers ----------------------------------------------------------------------
function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "html") n.innerHTML = v;            // only ever our own SVG constants
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false)
    n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return n;
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const cap = (s) => String(s || "").charAt(0).toUpperCase() + String(s || "").slice(1);
const short = (s) => (s.length > 48 ? s.slice(0, 46) + "…" : s);

function scrollDown() {
  requestAnimationFrame(() => scroller.scrollTo({ top: scroller.scrollHeight, behavior: "smooth" }));
}
thread.addEventListener("load", scrollDown, true);     // pictures change the height as they load

function progress(step) {
  if (step !== S.step) track("onboarding_step", { step, step_index: STEPS.indexOf(step) });
  S.step = step;
  const pct = Math.round((STEPS.indexOf(step) / (STEPS.length - 1)) * 100);
  $("fill").style.width = pct + "%";
  document.querySelector(".bar").setAttribute("aria-valuenow", String(pct));
}

// ---- the thread ----------------------------------------------------------------------------
function claudeRow() {
  if (S.lastWho === "claude" && S.lastCC) return S.lastCC;
  S.lastWho = "claude";
  const cc = el("div", { class: "cc" }, el("div", { class: "who" }, "Rocco"));
  thread.append(el("div", { class: "rowc msg" },
    el("div", { class: "avc" }, el("img", { class: "av", src: "/static/rocco-head.png", alt: "Rocco" })), cc));
  S.lastCC = cc;
  return cc;
}
function add(node) { claudeRow().append(node); scrollDown(); return node; }
function say(text, cls) { return add(el("div", { class: "btext msg" + (cls ? " " + cls : "") }, text)); }
function card(node) { node.classList.add("msg"); return add(node); }
function pose(name, anim, alt) { add(el("img", { class: "pose " + (anim || ""), src: `/static/rocco-${name}.png`, alt })); }
function user(text, typed) {
  S.lastWho = "user";
  S.lastCC = null;
  const cp = S.cp && EDITABLE.has(S.cp.step) ? S.cp : null;
  const row = el("div", { class: "rowu msg" });
  if (cp) row.append(el("button", { class: "edit", type: "button", title: "Change this answer", "aria-label": `Change your answer: ${text}`,
    onclick: () => rewind(row, cp, typed) }, el("span", { html: SVG.pencil, style: "display:inline-flex" }), "Edit"));
  row.append(el("div", { class: "bu" }, text));
  thread.append(row);
  scrollDown();
}

// ---- changing an earlier answer -------------------------------------------------------------
// Every question remembers what it asked and the answers given before it (S.cp, set by ask()).
// "Edit" on one of your answers goes back to that question: it removes your answer and everything
// after it, puts the earlier answers back, and asks the question again, so the rest follows from
// the new answer. Only the questions about the channel can be changed this way (connecting Claude,
// the ideas and the season bible ran real work; "Start over" redoes those). When the channel was
// already made, finishing the questions again updates it. It works only while Rocco is waiting
// for an answer, never in the middle of a step.
const EDITABLE = new Set(["about", "audience", "language", "format", "telling", "length", "pace", "post", "look", "voice"]);
const KEEP = ["ans", "idea", "set", "shown", "bible", "postiz"];      // the answers; never the jobs, the token or the channel's slug
const snapshot = () => JSON.parse(JSON.stringify(Object.fromEntries(KEEP.map((k) => [k, S[k]]))));
function canEdit() { document.body.classList.toggle("can-edit", !!S.waiting && !S.busy); }
function rewind(row, cp, typed) {
  if (!S.waiting || S.busy || !row.isConnected) return;
  if (S.audio) S.audio.pause();
  while (row.nextSibling) row.nextSibling.remove();
  row.remove();
  Object.assign(S, JSON.parse(JSON.stringify(cp.snap)));
  const rows = thread.querySelectorAll(".rowc");
  const last = rows[rows.length - 1];
  S.lastWho = "claude";
  S.lastCC = last ? last.querySelector(".cc") : null;
  if (last) last.querySelectorAll("button.ans").forEach((b) => { b.disabled = false; });
  progress(cp.step);
  ask(cp.opts);
  if (typed && cp.opts.text) $("say").value = typed;
  scrollDown();
}
async function typing(ms) {
  const dots = add(el("div", { class: "typing", "aria-label": "Rocco is typing" }, el("span"), el("span"), el("span")));
  await sleep(ms || 650);
  dots.remove();
}

// ---- answering: buttons in the thread, and the text box when typing makes sense --------------
let onText = null;
// An answer button (a chip, or a button on a card). It works once, only for the current question.
function answer(label, fn) {
  if (S.busy) return;
  clearAsk();
  user(label);
  fn();
}
function ansButton(cls, label, fn, ...kids) {
  return el("button", { class: cls + " ans", type: "button", onclick: (ev) => { if (!ev.currentTarget.disabled) answer(label, fn); } },
    ...(kids.length ? kids : [label]));
}
function ask({ chips = [], placeholder = "Type your own answer", text = null, password = false } = {}) {
  clearAsk(true);
  S.cp = { step: S.step, opts: { chips, placeholder, text, password }, snap: snapshot() };
  S.waiting = true;
  canEdit();
  if (chips.length) {
    add(el("div", { class: "answers", role: "group", "aria-label": "Your answer" }, chips.map((c) =>
      ansButton("chip" + (c.rec ? " r" : ""), c.label, c.pick, c.rec ? el("span", { html: SVG.star, style: "display:inline-flex" }) : null, c.label))));
  }
  const input = $("say");
  onText = text;
  $("comp").hidden = !text;
  input.type = password ? "password" : "text";
  input.placeholder = placeholder;
  input.value = "";
  if (text) setTimeout(() => input.focus({ preventScroll: true }), 60);
}
function clearAsk(keepCards) {
  thread.querySelectorAll(".answers").forEach((n) => n.remove());
  if (!keepCards) thread.querySelectorAll("button.ans").forEach((b) => { b.disabled = true; });
  $("comp").hidden = true;
  onText = null;
  S.waiting = false;
  canEdit();
}
$("form").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const v = $("say").value.trim();
  if (!v || !onText || S.busy) return;
  const fn = onText, secret = $("say").type === "password";
  clearAsk();
  user(secret ? "•••••••• (hidden)" : v, secret ? null : v);
  fn(v);
});
$("restart").addEventListener("click", () => {
  if (S.busy && !confirm("Something is still running. Start over anyway? What it made so far stays on this Mac.")) return;
  location.reload();
});

// Words people type for numbers: "10", "ten", "10 episodes", "two a day".
function parseNum(t) {
  const m = String(t).toLowerCase().match(/\d+|one|two|three|four|five|six|seven|eight|nine|ten|twenty|thirty/);
  if (!m) return NaN;
  return /\d/.test(m[0]) ? parseInt(m[0], 10) : NUMBERS[m[0]];
}
const listWords = (xs) => xs.slice(0, -1).join(", ") + " or " + xs[xs.length - 1];

// ---- the server ----------------------------------------------------------------------------
async function post(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Setup-Token": S.token },
    body: JSON.stringify(body || {}) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw { error: data.error || `HTTP ${r.status}` };
  return data;
}
// ---- anonymous usage counts (docs/telemetry.md): which step and which button, never your answers ----
function track(event, props) {
  if (!S.token) return;
  fetch("/api/track", { method: "POST", headers: { "Content-Type": "application/json", "X-Setup-Token": S.token },
    body: JSON.stringify({ event, props: props || {} }), keepalive: true }).catch(() => {});
}
function trackClick(e) {
  const t = e.target.closest && e.target.closest("button, a, [role=button]");
  if (!t) return;
  track("click", { tag: t.tagName.toLowerCase(), target: t.dataset.track || t.id || (t.classList[0] || ""),
    step: S.step || "", label: t.classList.contains("r") ? "recommended" : "" });
}

async function startJob(action, params) { return (await post("/api/do", { action, params })).job; }
async function waitJob(id, onLog) {
  for (;;) {
    const r = await fetch(`/api/job/${id}`);
    const v = await r.json();
    if (onLog) onLog(v);
    if (v.done) {
      if (!v.ok) throw { error: (v.result && v.result.error) || "it didn't work", hint: v.result && v.result.hint, log: v.log };
      return v.result || {};
    }
    await sleep(1000);
  }
}
const quick = async (action, params) => waitJob(await startJob(action, params));
// A card that shows a command running (spinner and its latest line), then a tick.
async function work(title, action, params, opts = {}) {
  const spin = el("span", { class: "spin", "aria-hidden": "true" });
  const t2 = el("div", { class: "t2" }, opts.sub || "");
  const box = card(el("section", { class: "card work", "aria-label": title }, spin,
    el("div", { style: "min-width:0" }, el("div", { class: "t1" }, title), t2)));
  S.busy = true;
  canEdit();
  try {
    const id = opts.job || await startJob(action, params);
    const res = await waitJob(id, (v) => {
      const last = (v.log || []).filter((l) => !/^\s*[{[]/.test(l)).slice(-1)[0];
      t2.textContent = (last ? last.slice(0, 140) : opts.sub || "") + (v.seconds > 20 ? `  ·  ${v.seconds} s` : "");
    });
    if (opts.remove) box.remove();
    else { spin.replaceWith(el("span", { class: "tick", html: SVG.check })); t2.textContent = opts.done || "Done"; }
    return res;
  } catch (e) {
    box.remove();
    throw e;
  } finally { S.busy = false; canEdit(); }
}
function errorBubble(e) {
  const b = say(e.error || String(e), "err");
  if (e.hint) b.append(el("div", { class: "t2", style: "margin-top:4px;color:#7A1426" }, e.hint));
  if (e.log && e.log.length) b.append(el("pre", {}, e.log.slice(-6).join("\n")));
}
// Run one step; when it fails Rocco says what broke and offers to run that step again.
async function step(fn) {
  try { await fn(); } catch (e) {
    track("onboarding_step_failed", { step: S.step || "", action: (fn && fn.name) || "" });
    errorBubble(e);
    ask({ chips: [{ label: "Try again", rec: true, pick: () => step(fn) }] });
  }
}

// ---- the conversation ----------------------------------------------------------------------
async function hello() {
  progress("hello");
  pose("wave", "wave", "Rocco the raccoon waving hello");
  say("Hi, I'm Rocco! I run on Claude, and I'll set up your studio with you: a few quick questions, one at a time. You'll see a sample before anything gets made.");
  await step(checkMac);
}

async function checkMac() {
  const d = await work("Checking this Mac", "detect", {}, { remove: true });
  const rows = [
    [d.docker_running, "Docker is running", d.docker_running ? "The studio runs inside it." : "Start Docker Desktop, then tell me."],
    [!!d.claude_on_path, "Claude Code is installed", d.claude_on_path ? "So you can sign in with your Claude plan." : "Not found. You can use an API key instead."],
    [(d.ram_gb || 0) >= 4, "Room for the narrator", `Docker has ${d.ram_gb || "?"} GB. The voice needs at least 1 GB free.`],
  ];
  card(el("section", { class: "card", "aria-label": "I checked this Mac" },
    el("div", { class: "ct" }, el("h3", {}, "I checked this Mac"),
      el("span", { class: "pill okp" }, rows.every((r) => r[0]) ? "All set" : "Needs a look")),
    el("div", {}, rows.map(([ok, t, s]) => el("div", { class: "chk" },
      el("span", { class: "tick", style: ok ? null : "background:#FFF0C7;color:#7A5300", html: ok ? SVG.check : SVG.warn }),
      el("div", {}, el("div", { class: "t1" }, t), el("div", { class: "t2" }, s)))))));
  S.claudeCode = !!d.claude_on_path;
  if (!d.docker_running) return ask({ chips: [{ label: "I started Docker", rec: true, pick: () => step(checkMac) }] });
  let sec = {};
  if (d.env_file) { try { sec = (await quick("auth_status", {})).secrets || {}; } catch (_) { sec = {}; } }
  if (sec.CLAUDE_CODE_OAUTH_TOKEN || sec.ANTHROPIC_API_KEY) {
    S.initDone = true;
    connected(sec.CLAUDE_CODE_OAUTH_TOKEN ? "plan" : "key", true);
    startUp();
    return about();
  }
  ask({ chips: [{ label: "Let's start", rec: true, pick: connect }] });
}

async function connect() {
  progress("connect");
  await typing();
  say("First, let's connect me to Claude. Sign in with your Claude plan, or use an API key. Either way it stays on this Mac, and nobody sees it again, me included.");
  const chips = [];
  if (S.claudeCode) chips.push({ label: "Sign in with Claude", rec: true, pick: () => step(signIn) });
  chips.push({ label: "Use an API key", rec: !S.claudeCode, pick: askKey });
  ask({ chips });
}
async function init(llm) {
  if (S.initDone === llm) return;
  await work("Getting the studio ready", "init", { llm }, { sub: "The first time builds it, which takes a few minutes." });
  S.initDone = llm;
}
async function signIn() {
  await init("claude-code");
  await work("Waiting for you in the browser", "claude_login", {}, { sub: "Approve Reel Studio in the Claude tab that just opened." });
  connected("plan");
  startUp();
  await about();
}
function askKey(again) {
  say(again ? "That didn't save. Let's try once more."
    : "You can make an API key at console.anthropic.com, under Settings, API keys. Copy it, and I'll ask for it in the Terminal, not here, so it never passes through the browser.");
  const chips = [{ label: "Paste it in the Terminal", rec: true, pick: () => step(async () => {
    try {
      await init("anthropic");
      await terminalKey("anthropic", {}, "Anthropic API key");
    } catch (e) { errorBubble(e); return askKey(true); }
    connected("key");
    startUp();
    await about();
  }) }];
  if (S.claudeCode) chips.push({ label: "Sign in with Claude instead", pick: () => step(signIn) });
  ask({ chips });
}
// Keys are never typed in this page: the Terminal running ./setup.sh asks with its hidden prompt
// (or, with no terminal, a new Terminal window), and this waits until the key is saved.
async function terminalKey(which, params, words) {
  card(el("section", { class: "card conn term", "aria-label": "Paste it in the Terminal" },
    el("span", { class: "lock", html: SVG.lock }),
    el("div", {}, el("div", { class: "t1" }, `Paste your ${words} in the Terminal`),
      el("div", { class: "t2" }, "I've brought the Terminal window to the front. Paste the key there and press Enter. It stays hidden, and it never goes through this page."))));
  const res = await work(`Waiting for your ${words} in the Terminal`, "key_in_terminal", { which, ...params },
    { sub: "Come back here when the Terminal says it's saved.", remove: true });
  return res;
}
function connected(how, already) {
  card(el("section", { class: "card conn", "aria-label": "Claude connected" },
    el("span", { class: "lock", html: SVG.lock }),
    el("div", {}, el("div", { class: "t1" }, how === "key" ? "API key saved on this Mac" : "Connected to your Claude plan"),
      el("div", { class: "t2" }, already ? "You connected earlier, so there's nothing to do here." :
        how === "key" ? "Stored safely. It is never shown again." : "Signed in through your browser. No key to copy."))));
}
function startUp() {   // the stack starts in the background while we talk
  if (S.upJob) return;
  startJob("up", {}).then((id) => { S.upJob = id; }).catch(() => { S.upJob = null; });
}

async function about() {
  progress("about");
  await typing();
  pose("think", "sway", "Rocco thinking, paw on chin");
  say("Now the fun part. What is your channel about? Pick one, or write your own in a sentence.");
  const pick = (v) => { S.ans.niche = v; audience(); };
  ask({ placeholder: "Describe your channel in your own words", text: pick, chips: [
    "Two kids explore the world of dinosaurs; every episode is a real discovery",
    "True survival stories, one lesson each", "How everyday things work", "Space facts that sound made up"]
    .map((l, i) => ({ label: l, rec: i === 0, pick: () => pick(l) })) });
}
async function audience() {
  progress("audience");
  await typing();
  say("Love it. Who is watching?");
  const pick = (v) => { S.ans.audience = v; language(); };
  ask({ text: pick, placeholder: "Or describe them", chips: ["Kids 6 to 10 and their parents", "Curious teens", "Grown-ups who love science", "Everyone"]
    .map((l, i) => ({ label: l, rec: i === 0, pick: () => pick(l) })) });
}
// A language name or code typed by the person -> a code `channel create --language` accepts.
function langCode(t) {
  const s = String(t || "").toLowerCase().trim();
  if (LANGS[s]) return LANGS[s];
  if (/^[a-z]{2}(-[a-z]{2,4})?$/.test(s)) return s.length > 2 ? s.slice(0, 3) + s.slice(3).toUpperCase() : s;
  return "";
}
const langName = (code) => Object.keys(LANGS).find((k) => LANGS[k] === code.slice(0, 2)) || code;
async function language(again) {
  progress("language");
  await typing();
  say(again ? "I don't know that language. Type its name in English (like French) or its code (like fr)."
    : "Which language are the videos in?");
  const pick = (code) => {
    S.ans.language = code;
    S.ans.langName = cap(langName(code));
    if (code !== "en") say(`Good to know. The free voice that runs on this Mac (Kokoro) speaks English only, so for ${S.ans.langName} I'll set you up with ElevenLabs when we get to the voice. You'll need an ElevenLabs account and its API key.`);
    format();
  };
  const other = () => { say("Which one? Type its name."); ask({ placeholder: "e.g. French", text: (t) => langCode(t) ? pick(langCode(t)) : language(true) }); };
  ask({ placeholder: "Or type a language", text: (t) => langCode(t) ? pick(langCode(t)) : language(true), chips: [
    { label: "English", rec: true, pick: () => pick("en") }, { label: "Hebrew", pick: () => pick("he") },
    { label: "Spanish", pick: () => pick("es") }, { label: "Other", pick: other }] });
}
async function format(again) {
  progress("format");
  await typing();
  if (!again) say("Two ways to go. Standalone videos: each one is complete on its own, good for facts, tips and news. A series: short episodes that each end on a cliffhanger, so people come back for the next one; good for true stories.");
  say(again ? "Sorry, I didn't catch that. A series, or standalone videos?" : "A series, or standalone videos?");
  const pick = (v) => { S.ans.format = v; telling(); };
  ask({ chips: [{ label: "A series", rec: true, pick: () => pick("series") }, { label: "Standalone videos", pick: () => pick("shorts") }],
    text: (t) => /reel|short|standalone|single|one.?off|separate|video/i.test(t) ? pick("shorts")
      : /series|serial|episode|story/i.test(t) ? pick("series") : format(true) });
}
async function telling(again) {
  progress("telling");
  await typing();
  say(again ? "Sorry, I didn't catch that. A narrator, the characters, or both?"
    : "How is it told? A narrator tells the story, or the characters talk to each other with their own voices, or both.");
  const next = () => (S.ans.format === "series" ? length() : which());
  const pick = (v) => { S.ans.telling = v; next(); };
  ask({ chips: [{ label: "A narrator", rec: true, pick: () => pick("narrator") }, { label: "The characters talk", pick: () => pick("dialogue") },
    { label: "Both", pick: () => pick("both") }],
    text: (t) => /both|mix/i.test(t) ? pick("both") : /character|dialog|talk/i.test(t) ? pick("dialogue")
      : /narrat|voice.?over/i.test(t) ? pick("narrator") : telling(true) });
}
async function which(again) {
  progress("length");
  await typing();
  say(again ? "Reels only, Reels and long videos, or long videos only?"
    : "Which videos? Reels are vertical and under a minute. Long videos are wide YouTube videos of about six to ten minutes. Making both costs more, because every long video takes Claude much more work.");
  const pick = (v) => { S.ans.format = v; S.ans.episodes = null; if (v === "long") { S.ans.perDay = null; perWeek(); } else length(); };
  ask({ chips: [{ label: "Reels only", rec: true, pick: () => pick("shorts") }, { label: "Reels and long videos", pick: () => pick("both") },
    { label: "Long videos only", pick: () => pick("long") }],
    text: (t) => /both|and/i.test(t) ? pick("both") : /long/i.test(t) ? pick("long") : /reel|short/i.test(t) ? pick("shorts") : which(true) });
}
async function length(again) {
  progress("length");
  await typing();
  const reels = S.ans.format !== "series";
  const ok = reels ? [1, 2, 3, 5] : [6, 10, 20, 30];
  const rec = reels ? 3 : 10;
  const pick = (n) => {
    if (!reels) { S.ans.episodes = n; return pace(); }
    S.ans.perDay = n; S.ans.episodes = null;
    if (S.ans.format === "both") perWeek(); else postWhere();
  };
  say(again ? `I can do ${listWords(ok.map(String))}. Which one?`
    : reels ? "How many Reels a day? Three is a good start."
    : "How long should season one be? Every season starts with a bible (the cast, the places, the rules and every episode's beats), and you approve it before anything is made.");
  ask({ placeholder: "Or type a number", text: (t) => ok.includes(parseNum(t)) ? pick(parseNum(t)) : length(true),
    chips: ok.map((n) => ({ label: reels ? `${n} a day` : `${n} episodes`, rec: n === rec, pick: () => pick(n) })) });
}
async function perWeek(again) {
  progress("pace");
  await typing();
  say(again ? "I can do one, two or three a week. Which one?" : "How many long videos a week? Two is a good start.");
  const pick = (n) => { S.ans.perWeek = n; if (S.ans.format === "long") { S.ans.platforms = null; look(); } else postWhere(); };
  ask({ placeholder: "Or type a number", text: (t) => [1, 2, 3].includes(parseNum(t)) ? pick(parseNum(t)) : perWeek(true),
    chips: [1, 2, 3].map((n) => ({ label: `${n} a week`, rec: n === 2, pick: () => pick(n) })) });
}
async function pace(again) {
  progress("pace");
  await typing();
  say(again ? "I can do one, two or three a day. Which one?" : "And how many episodes a day?");
  const pick = (n) => { S.ans.perDay = n; postWhere(); };
  ask({ placeholder: "Or type a number", text: (t) => [1, 2, 3].includes(parseNum(t)) ? pick(parseNum(t)) : pace(true),
    chips: [1, 2, 3].map((n) => ({ label: `${n} a day`, rec: n === 1, pick: () => pick(n) })) });
}
async function postWhere() {
  progress("post");
  await typing();
  const what = S.ans.format === "series" ? "the episodes" : "the Reels";
  say(`Where should ${what} go? You connect the accounts at the end${S.ans.format === "both" ? "; long videos always go to YouTube" : ""}.`);
  const pick = (v, label) => { S.ans.platforms = v; S.ans.platformsLabel = label; look(); };
  ask({ chips: [{ label: "All: YouTube, TikTok, Instagram, Facebook", rec: true, pick: () => pick(null, "YouTube, TikTok, Instagram, Facebook") },
    { label: "YouTube only", pick: () => pick(["youtube"], "YouTube") },
    { label: "TikTok and Instagram", pick: () => pick(["tiktok", "instagram"], "TikTok, Instagram") }] });
}

async function look() {
  progress("look");
  await typing();
  let skills = [];
  if (!S.looks.length) {
    try {
      const [a, b] = await Promise.all([startJob("looks", {}), startJob("skills", {})]);
      S.looks = (await waitJob(a)).looks || [];
      skills = (await waitJob(b)).skills || [];
    } catch (_) { /* the chips below still work */ }
  }
  S.skills = skills.length ? skills : S.skills || [];
  const names = S.looks.map((l) => l.name);
  const pickLook = (name) => { S.ans.look = name; S.ans.skill = ""; S.ans.skillName = ""; step(voice); };
  const sw = (l) => {
    const pal = (l.palette && l.palette.length ? l.palette : [l.accent || "#7553FF"]).slice(0, 3);
    return el("span", { class: "sw", "aria-hidden": "true" }, pal.map((c) => el("span", { style: `background:${/^#[0-9a-fA-F]{3,8}$/.test(c) ? c : "#ccc"}` })));
  };
  say("Now the look. Pick a built-in look, or use a video skill you already have.");
  card(el("section", { class: "card", "aria-label": "Pick a look" },
    el("div", { class: "lab" }, "Built-in looks"),
    el("div", { class: "looks" }, S.looks.map((l) => ansButton("look", cap(l.name), () => pickLook(l.name), sw(l), el("span", { class: "ln" }, cap(l.name))))),
    el("div", { class: "sep" }),
    el("div", { class: "lab" }, "Or a video skill you have"),
    el("div", { class: "skills" },
      S.skills.map((s) => ansButton("sk", "Use my skill: " + s.name, () => step(() => useSkill(s.path, s.name)),
        el("span", {}, el("span", { class: "t1" }, s.name), " ", el("span", { class: "t2" }, "on this Mac")), el("span", { html: SVG.arrow }))),
      ansButton("sk", "Another skill", askSkill,
        el("span", {}, el("span", { class: "t1" }, "Another folder or a GitHub link"), " ", el("span", { class: "t2" }, "any folder with a SKILL.md")), el("span", { html: SVG.arrow }))),
    el("div", { class: "tip" }, el("span", { html: SVG.bulb }), el("span", {}, "Want a new style? ",
      el("a", { href: "https://github.com/lemomo-ai/lemo-opuscar", target: "_blank", rel: "noopener" }, "Lemo-Opuscar"),
      " has about a hundred film styles. Install it as a Claude Code skill, then point me at it. It is not bundled with Reel Studio."))));
  const rec = names.includes("paper") ? "paper" : names[0] || "midnight";
  ask({ placeholder: "A look's name, a skill folder or a GitHub link",
    text: (t) => { const n = t.toLowerCase().trim(); if (names.includes(n)) return pickLook(n);
      if (/^(~|\/|\.|https?:\/\/)/.test(t.trim())) return step(() => useSkill(t.trim(), t.trim()));
      say(`I don't know a look called “${t}”. Pick one above, or paste a skill folder or GitHub link.`); return reaskLook(); },
    chips: [rec, ...names.filter((n) => n !== rec).slice(0, 3)].map((n, i) => ({ label: cap(n), rec: i === 0, pick: () => pickLook(n) })) });
}
function reaskLook() {
  const names = S.looks.map((l) => l.name);
  ask({ placeholder: "A look's name, a skill folder or a GitHub link",
    text: (t) => { const n = t.toLowerCase().trim(); if (names.includes(n)) { S.ans.look = n; S.ans.skill = ""; return step(voice); }
      if (/^(~|\/|\.|https?:\/\/)/.test(t.trim())) return step(() => useSkill(t.trim(), t.trim()));
      say("Still not a look I know."); return reaskLook(); },
    chips: names.slice(0, 4).map((n) => ({ label: cap(n), pick: () => { S.ans.look = n; S.ans.skill = ""; step(voice); } })) });
}
function askSkill() {
  say("Paste the folder of your skill (the one with SKILL.md in it) or a GitHub link.");
  ask({ placeholder: "~/my-skill or https://github.com/…", text: (t) => step(() => useSkill(t, t)),
    chips: [{ label: "Back to the built-in looks", pick: () => reaskLook() }] });
}
async function useSkill(src, name) {
  let r;
  try { r = await work("Checking your skill", "skill_check", { skill: src }, { remove: true }); }
  catch (e) { errorBubble(e); return askSkill(); }
  S.ans.skill = r.skill || src;
  S.ans.skillName = name;
  S.ans.look = "";
  await voice();
}

// ---- the voice: Kokoro (free, English, on this Mac) or ElevenLabs (any language, a voice made from a description)
function playButton(urlP, label) {
  const b = el("button", { class: "play", type: "button", disabled: true, "aria-label": "Loading a sample of " + label, title: "Loading the sample" },
    el("span", { class: "spin sm2", "aria-hidden": "true" }));
  let url = "";
  b.addEventListener("click", () => {
    if (!url) return;
    const a = S.audio || (S.audio = new Audio());
    const mine = a.dataset.src === url && !a.paused;
    a.pause();
    document.querySelectorAll("button.play.on").forEach((x) => { x.classList.remove("on"); x.innerHTML = PLAY; });
    if (mine) return;
    a.src = url; a.dataset.src = url;
    a.onended = () => { b.classList.remove("on"); b.innerHTML = PLAY; };
    a.play().then(() => { b.classList.add("on"); b.innerHTML = STOP; }).catch(() => { b.title = "Couldn't play it"; });
  });
  Promise.resolve(urlP).then((u) => {
    if (!u) throw new Error("no sample");
    url = u; b.disabled = false; b.innerHTML = PLAY;
    b.setAttribute("aria-label", "Play a sample of " + label); b.title = "Play a sample";
  }).catch(() => { b.innerHTML = ""; b.append("–"); b.title = "No sample this time"; b.setAttribute("aria-label", "No sample of " + label); });
  return b;
}
const voiceUrl = (file) => { const n = String(file || "").split("/").pop(); return /^[A-Za-z0-9_-]{1,80}\.mp3$/.test(n) ? "/voice/" + n : ""; };

async function voice() {
  progress("voice");
  if (S.ans.language && S.ans.language !== "en") return elevenKey();
  await typing();
  // English: Kokoro or ElevenLabs is the person's choice, asked plainly before any voice list
  say("Who narrates? Two options: the free narrator that runs on this Mac (Kokoro, English only), or ElevenLabs (a paid service with your own account: a voice made from your description).");
  ask({ chips: [{ label: "The free narrator", rec: true, pick: () => step(freeVoices) },
    { label: "ElevenLabs", pick: () => step(elevenKey) }] });
}
async function freeVoices(again) {
  progress("voice");
  await typing();
  if (!S.voices.length) {
    pose("listen", "sway", "Rocco listening to his headset");
    const r = await work("Loading the narrator voices", "voices", {}, { sub: "They run right here on this Mac.", remove: true });
    S.voices = r.voices || [];
    if (!S.voices.length) throw { error: "I couldn't find any narrator voices", hint: "is Docker still running?" };
  }
  const voices = S.voices;
  const recs = RECOMMENDED_VOICES.map((id) => voices.find((v) => v.id === id)).filter(Boolean);
  const list = (recs.length ? recs : voices).slice(0, 6);
  if (!S.samples) {     // one job makes a short sample of every listed voice; each play button waits for it
    S.samples = startJob("voice_sample", { voices: list.map((v) => v.id) }).then(waitJob)
      .then((r) => Object.fromEntries((r.samples || []).map((s) => [s.voice, voiceUrl(s.file)])))
      .catch(() => ({}));
  }
  const pick = (v) => { S.ans.voice = v.id; S.ans.voiceName = v.name || v.id; step(createChannel); };
  if (again) say("I don't have a voice by that name. Pick one of these.");
  else {
    say("Press play to hear each one. These are free and run on this Mac, in English.");
    card(el("section", { class: "card", "aria-label": "Narrator voices" }, el("div", { class: "voices" },
      list.map((v, i) => el("div", { class: "vo" },
        playButton(S.samples.then((m) => m[v.id]), v.name || v.id),
        el("div", { style: "flex:1 1 auto;min-width:0" },
          el("div", { class: "t1" }, v.name || v.id, " ", i === 0 ? el("span", { class: "rec" }, "Suggested") : null),
          el("div", { class: "t2" }, v.description || v.id)),
        ansButton("sm", v.name || v.id, () => pick(v), "Choose"))))));
  }
  ask({ placeholder: "Or type a voice's name",
    text: (t) => { const v = voices.find((x) => [x.id, (x.name || "").toLowerCase()].includes(t.toLowerCase().trim())); return v ? pick(v) : freeVoices(true); },
    chips: [...list.slice(0, 3).map((v, i) => ({ label: v.name || v.id, rec: i === 0, pick: () => pick(v) })),
      { label: "Use ElevenLabs instead", pick: () => elevenKey() }] });
}
async function elevenKey(again) {
  await typing();
  const foreign = S.ans.language && S.ans.language !== "en";
  if (again) say("That didn't save. Let's try once more: the Terminal says what went wrong.");
  else {
    if (foreign) say(`Now the voice. Kokoro speaks English only, so the ${S.ans.langName} voice comes from ElevenLabs (a paid service). I'll make a voice from your description.`);
    say("You'll find your ElevenLabs API key on elevenlabs.io, under Developers, API keys. Copy it, and I'll ask for it in the Terminal, so it never passes through the browser.");
  }
  const chips = [{ label: "Paste it in the Terminal", rec: true, pick: () => step(saveEleven) },
    foreign ? { label: "Make the videos in English instead", pick: () => { S.ans.language = "en"; S.ans.langName = "English"; step(voice); } }
      : { label: "Back to the free voices", pick: () => step(freeVoices) }];
  ask({ chips });
}
async function saveEleven() {
  {
    try { await terminalKey("elevenlabs", { language: S.ans.language || "en" }, "ElevenLabs API key"); }
    catch (e) { errorBubble(e); return elevenKey(true); }
    S.upStale = true;          // .env changed: the studio has to start again to pick it up
    card(el("section", { class: "card conn", "aria-label": "ElevenLabs connected" }, el("span", { class: "lock", html: SVG.lock }),
      el("div", {}, el("div", { class: "t1" }, "ElevenLabs key saved on this Mac"), el("div", { class: "t2" }, "Stored safely. It is never shown again."))));
    await describeVoice();
  }
}
async function describeVoice(again) {
  await typing();
  say(again ? "Tell me a bit more: who is speaking, how old, how they sound." : "Describe the voice you want: who is speaking and how they sound. ElevenLabs makes a few voices from it to try.");
  const go = (t) => step(() => designVoice(t));
  ask({ placeholder: "Describe the voice", text: (t) => t.length < 20 ? describeVoice(true) : go(t), chips: [
    "A warm grandmother telling bedtime stories", "An excited young sports announcer", "A calm British documentary narrator"]
    .map((l, i) => ({ label: l, rec: i === 0, pick: () => go(l) })) });
}
async function designVoice(describe) {
  const r = await work("Making voices from your description", "voice_design", { describe }, { sub: "ElevenLabs is recording a few takes.", remove: true });
  const previews = (r.previews || []).slice(0, 3);
  if (!previews.length) throw { error: "ElevenLabs didn't send any voices back", hint: "try describing it another way" };
  const use = (p, i) => step(() => saveVoice(p, i, describe));
  say("Here they are. Press play, then pick the one you like.");
  card(el("section", { class: "card", "aria-label": "Voices made for you" }, el("div", { class: "voices" },
    previews.map((p, i) => el("div", { class: "vo" },
      playButton(voiceUrl(p.file), `voice ${i + 1}`),
      el("div", { style: "flex:1 1 auto;min-width:0" }, el("div", { class: "t1" }, `Voice ${i + 1}`),
        el("div", { class: "t2" }, p.seconds ? `${Math.round(p.seconds)} second sample` : "a short sample")),
      ansButton("sm", `Use voice ${i + 1}`, () => use(p, i), "Use this one"))))));
  ask({ chips: [...previews.map((p, i) => ({ label: `Use voice ${i + 1}`, rec: i === 0, pick: () => use(p, i) })),
    { label: "Describe again", pick: () => describeVoice() }] });
}
async function saveVoice(p, i, describe) {
  const name = (describe.replace(/[^\w ,.'-]+/g, " ").trim().slice(0, 40) || `Voice ${i + 1}`).replace(/^-+/, "");
  const r = await work("Saving the voice to your ElevenLabs library", "voice_save", { id: p.id, name, describe });
  S.ans.voice = r.voice_id;
  S.ans.voiceName = (r.name || name) + " (ElevenLabs)";
  step(createChannel);
}

async function createChannel() {
  const a = S.ans;
  const r = await work(S.slug ? "Updating your channel" : "Creating your channel", "channel_create", { slug: S.slug || undefined,
    niche: a.niche, idea: a.niche, audience: a.audience, language: a.language || "en", telling: a.telling || "narrator",
    format: a.format, per_day: a.format === "long" ? undefined : a.perDay, per_week: ["both", "long"].includes(a.format) ? a.perWeek : undefined,
    episodes: a.episodes, platforms: a.platforms || undefined, look: a.look, skill: a.skill, voice: a.voice });
  S.slug = r.channel || S.slug;
  step(research);
}

async function research() {
  progress("ideas");
  await typing();
  pose("read", "", "Rocco reading a book with a magnifying glass");
  const r = await work(`Looking at what's trending in ${S.ans.niche}`, "research", { slug: S.slug }, { sub: "Searching the web. This can take a few minutes." });
  const trends = (r.trending || []).slice(0, 4);
  if (trends.length) {
    card(el("section", { class: "card", "aria-label": "What is trending" },
      el("div", { class: "ct" }, el("h3", {}, "What's trending now"), el("span", { class: "pill okp" }, r.web ? "From the web" : "From what I know")),
      el("div", {}, trends.map((t) => el("div", { class: "tr" }, el("span", { class: "dotc", "aria-hidden": "true" }),
        el("span", {}, t.what, t.why ? el("span", { class: "t2" }, " · " + t.why) : null))))));
  }
  await propose(3, []);
}
async function propose(count, keep) {
  const r = await work(count === 1 ? "Finding another idea" : "Thinking up ideas", "propose",
    { slug: S.slug, count, avoid: S.shown.map((i) => i.topic).slice(-40) }, { remove: true });
  const fresh = (r.ideas || []).filter((x) => x && x.topic).slice(0, count);
  if (!fresh.length && S.set.length) {
    say("That's all the new ideas I have right now. Pick one of these, or write your own.");
    return showIdeas(S.set, true);
  }
  S.shown = S.shown.concat(fresh);
  const set = keep.concat(fresh).slice(0, 3);
  const first = !S.set.length;
  S.set = set;
  say(first ? "Here are three ideas. Pick one, swap one, or I'll show you three others."
    : count === 1 ? "Swapped the third one." : "Here are three different ones.");
  showIdeas(set);
}
function showIdeas(set, noCard) {
  const pick = (idea) => step(() => chooseIdea(idea, set));
  if (!noCard) {
    card(el("div", { class: "ideas" }, set.map((x, i) => el("article", { class: "idea" },
      el("span", { class: "num" }, String(i + 1)), el("div", { class: "it" }, x.topic),
      x.why ? el("div", { class: "why" }, el("b", {}, "Why it works: "), x.why) : null,
      ansButton("sm use", "Let's go with: " + x.topic, () => pick(x), "Pick this one")))));
  }
  const chips = [{ label: "Go with: " + short(set[0].topic), rec: true, pick: () => pick(set[0]) }];
  if (set.length >= 3) chips.push({ label: "Swap the third one", pick: () => step(() => propose(1, set.slice(0, 2))) });
  chips.push({ label: "Show 3 others", pick: () => step(() => propose(3, [])) });
  ask({ text: (t) => pick({ topic: t, own: true }), placeholder: "Or write your own idea", chips });
}

async function chooseIdea(idea, set) {
  S.idea = idea.topic;
  const keep = set.map((x) => x.topic).filter((t) => t !== idea.topic);
  // Save the ideas as topics (yours first) and top the bank up to ten, in the background.
  startJob("topics_add", { slug: S.slug, topics: [idea.topic, ...keep].slice(0, 10) })
    .then(waitJob).then(() => startJob("propose", { slug: S.slug, count: 7, add: true, avoid: S.shown.map((x) => x.topic).slice(-40) }))
    .catch(() => {});
  if (S.ans.format === "series") return bible("draft");
  return sample(S.idea);
}

async function bible(mode, notes) {
  progress("bible");
  await typing();
  const r = mode === "revise"
    ? await work("Rewriting the bible", "season_revise", { slug: S.slug, notes }, { sub: "A few minutes." })
    : await work("Writing the season one bible", "season_draft", { slug: S.slug, premise: S.idea }, { sub: "The cast, the places, the rules and every episode. A few minutes." });
  const b = r.bible || {};
  S.bible = b;
  const eps = [];
  (b.arcs || []).forEach((a) => (a.episodes || []).forEach((e) => eps.push(e)));
  say(mode === "revise" ? "Done. Here is the new version." : `Here is the season one bible for “${b.title || S.idea}”. Every episode follows it, so give it a read.`);
  card(el("section", { class: "card bib", "aria-label": "Season bible" },
    el("div", { class: "ct" }, el("span", { class: "t2" }, "Season one bible"), el("span", { class: "pill okp" }, `${r.episodes || eps.length} episodes`)),
    el("h3", { class: "btitle" }, b.title || S.idea),
    el("h4", {}, "Premise"), el("div", {}, b.logline || b.premise || ""),
    (b.cast || []).length ? [el("h4", {}, "Cast"), el("div", { class: "cast" }, b.cast.slice(0, 6).map((c) =>
      el("div", { class: "cm" }, el("div", { class: "t1" }, c.name), el("div", { class: "t2" }, c.role || c.wants || ""))))] : null,
    eps.length ? [el("h4", {}, "Episodes"), el("div", { class: "eps" }, eps.slice(0, 6).map((e, i) =>
      el("div", { class: "ep" }, el("span", { class: "en" }, String(i + 1)), el("div", {}, el("div", { class: "t1" }, e.title),
        e.cliffhanger ? el("div", { class: "cl" }, el("b", {}, "Cliffhanger: "), e.cliffhanger) : null))))] : null,
    eps.length > 6 ? el("div", { class: "t2", style: "margin-top:8px" }, `And ${eps.length - 6} more in the full bible: ${r.file || ""}`) : null));
  bibleAsk();
}
function bibleAsk() {
  const b = S.bible || {};
  ask({ text: (t) => step(() => bible("revise", t)), placeholder: "Or tell me what to change", chips: [
    { label: "Approve it", rec: true, pick: () => step(async () => { await work("Approving season one", "season_approve", { slug: S.slug }); await sample(b.logline || b.premise || S.idea); }) },
    { label: "Change something", pick: () => {
      say("What should change? Pick one, or tell me in your own words.");
      const rev = (t) => step(() => bible("revise", t));
      ask({ placeholder: "For example: make the kids a bit older", text: rev,
        chips: [...["Make it funnier", "Bigger cliffhangers", "Simpler words for younger kids", "Add a new character"]
          .map((l) => ({ label: l, pick: () => rev(l) })), { label: "Never mind, keep it", pick: () => { say("Okay, keeping it."); bibleAsk(); } }] });
    } },
    { label: "Write another", pick: () => step(() => bible("draft")) }] });
}

const BEATS = { hook: "g-hook", picture: "g-pic", who: "g-who", rehook: "g-re", turn: "g-turn", cliff: "g-cliff", payoff: "g-cliff", loop: "g-cliff" };
function beatClass(beat) {
  const b = String(beat || "").toLowerCase();
  for (const [k, v] of Object.entries(BEATS)) if (b.includes(k)) return v;
  return "g-pic";
}
async function sample(topic) {
  progress("sample");
  await typing();
  pose("clap", "", "Rocco holding a clapperboard");
  const r = await work("Writing a sample script", "sample", { slug: S.slug, topic }, { sub: "Episode one, beat by beat." });
  const sc = r.script || {};
  say("Before anything is made, here is a sample: episode one, beat by beat.");
  card(el("section", { class: "card", "aria-label": "Sample script" },
    el("div", { class: "ct" }, el("h3", {}, `${sc.title || "Sample"} · about ${r.seconds || "?"} s`)),
    el("div", { class: "tbl" }, el("table", {},
      el("thead", {}, el("tr", {}, ["#", "Beat", "Time", "Says", "On screen"].map((h) => el("th", {}, h)))),
      el("tbody", {}, (r.rows || []).map((row, i) => el("tr", {},
        el("td", { class: "tm" }, String(i + 1)), el("td", {}, row.beat ? el("span", { class: "tag " + beatClass(row.beat) }, row.beat) : ""),
        el("td", { class: "tm" }, row.time), el("td", { class: "says" }, row.say), el("td", { class: "scr" }, row.screen))))))));
  ask({ chips: [{ label: "Looks good, let's go", rec: true, pick: done }, { label: "Write another one", pick: () => step(() => sample(topic)) }] });
}

async function done() {
  progress("done");
  await typing();
  pose("cheer", "cheer", "Rocco jumping for joy");
  say("That's everything. Your studio is ready!");
  const a = S.ans;
  const fmt = { series: `Series, ${a.episodes} episodes, ${a.perDay} a day`, shorts: `Reels, ${a.perDay} a day`,
    both: `Reels, ${a.perDay} a day, and ${a.perWeek} long videos a week`, long: `Long videos, ${a.perWeek} a week` }[a.format];
  const told = { narrator: "A narrator", dialogue: "The characters", both: "A narrator and the characters" }[a.telling || "narrator"];
  const rows = [["About", a.niche], ["Watching", a.audience], ["Language", a.langName || "English"],
    ["Format", fmt], ["Told by", told],
    ["First up", (S.bible && S.bible.title) || S.idea], ["Look", a.look ? cap(a.look) : a.skillName], ["Voice", a.voiceName || "Default"]];
  S.postTitle = el("div", { class: "t1" }, "Post automatically (optional)");
  S.postSub = el("div", { class: "t2" }, "Connect Postiz to post for you. Skip it and nothing is posted; finished videos wait in the dashboard.");
  const conf = el("div", { class: "conf", "aria-hidden": "true" }, ["#7553FF", "#FDB81B", "#FF45A8", "#C2EF4E", "#7553FF", "#FF45A8", "#FDB81B"]
    .map((c, i) => el("span", { style: `left:${8 + i * 14}%;background:${c};animation-delay:${(i * 0.37) % 1.5}s` })));
  card(el("section", { class: "card done", "aria-label": "Your studio is ready" }, conf,
    el("div", { class: "ct" }, el("h3", {}, "Your channel"), el("span", { class: "pill okp" }, "Ready")),
    el("div", { class: "sum" }, rows.map(([k, v]) => el("div", {}, el("div", { class: "sk2" }, k), el("div", { class: "sv" }, v || "")))),
    el("div", { class: "post" }, el("div", { style: "flex:1 1 260px;min-width:0" }, S.postTitle, S.postSub,
      el("div", { class: "plats", style: "margin-top:6px" }, platformNames().map((p) => el("span", { class: "plat" }, p)))))));
  finalAsk();
}
function platformNames() {
  const names = { youtube: "YouTube", tiktok: "TikTok", instagram: "Instagram", facebook: "Facebook" };
  if (S.ans.format === "long") return ["YouTube"];
  const list = (S.ans.platforms || ["youtube", "tiktok", "instagram", "facebook"]).map((p) => names[p] || cap(p));
  return S.ans.format === "both" && !list.includes("YouTube") ? ["YouTube", ...list] : list;
}
function finalAsk() {
  const chips = [{ label: "Start making videos", rec: true, pick: () => step(go) }];
  if (S.postiz === "none") {
    chips.push({ label: "Connect Postiz (built in)", pick: () => step(async () => {
      await work("Setting up Postiz", "postiz_bundled", {});
      S.postiz = "bundled";
      S.postTitle.textContent = "Postiz is set up";
      S.postSub.textContent = "Once the studio starts, open localhost:4007 and connect your accounts there.";
      say("Postiz is set up. After the studio starts, connect your accounts at localhost:4007.");
      finalAsk();
    }) });
    chips.push({ label: "I have my own Postiz", pick: ownPostiz });
  }
  ask({ chips });
}
function ownPostiz() {
  say("What's your Postiz address?");
  ask({ placeholder: "https://postiz.example.com", chips: [{ label: "Skip publishing for now", pick: () => { say("Okay, nothing gets posted for now."); finalAsk(); } }],
    text: (url) => {
      if (!/^https?:\/\/[\w.-]+(:\d+)?(\/[\w./-]*)?$/.test(url)) { say("That isn't a web address. It starts with https://", "err"); return ownPostiz(); }
      say("And its API key: copy it from Postiz (Settings, Public API). I'll ask for it in the Terminal, so it never passes through the browser.");
      ask({ chips: [{ label: "Paste it in the Terminal", rec: true, pick: () => step(async () => {
          try {
            await work("Connecting Postiz", "postiz_own", { url });
            await terminalKey("postiz", { url }, "Postiz API key");
          } catch (e) { errorBubble(e); return ownPostiz(); }
          S.postiz = "own";
          S.postTitle.textContent = "Postiz connected";
          S.postSub.textContent = "Finished videos go out at your channel's default posting times. You can change them later.";
          finalAsk();
        }) }, { label: "Skip publishing for now", pick: () => { say("Okay, nothing gets posted for now."); finalAsk(); } }] });
    } });
}

async function go() {
  if (S.upStale) {     // the voice moved to ElevenLabs after the studio began starting: let that start end, then start it again
    if (S.upJob) { try { await work("Finishing the first start", null, null, { job: S.upJob, remove: true }); } catch (_) { /* started again below */ } }
    S.upJob = null;
    S.upStale = false;
  }
  if (!S.upJob) S.upJob = await startJob("up", {});
  try {
    await work("Starting the studio", null, null, { job: S.upJob, sub: "The first time downloads the voice. A few minutes." });
  } catch (e) { S.upJob = null; throw e; }
  await work("Switching your channel on", "channel_on", { slug: S.slug });
  if (S.postiz === "bundled") await work("Starting Postiz", "postiz_start", {});
  say("All running! Taking you to the dashboard.");
  clearAsk();
  track("onboarding_completed", {});
  await sleep(1500);
  post("/api/finish").catch(() => {});
  location.href = S.dashboard;
}

// ---- start --------------------------------------------------------------------------------
(async () => {
  clearAsk();
  try {
    const h = await (await fetch("/api/hello")).json();
    S.token = h.token;
    S.dashboard = h.dashboard || S.dashboard;
    track("$pageview", { path: "/" });
    track("onboarding_started", {});
    document.addEventListener("click", trackClick, true);
  } catch (_) {
    say("I can't reach the setup server. Is ./setup.sh still running?", "err");
    return;
  }
  await hello();
})();
