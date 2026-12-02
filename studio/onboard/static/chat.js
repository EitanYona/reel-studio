// The setup chat: Rocco asks one question at a time; every step runs a real ./studio.sh command
// through the local setup server (studio/onboard/server.py). No framework, no build step.
"use strict";

const $ = (id) => document.getElementById(id);
const thread = $("thread");
const S = { ans: {}, token: "", dashboard: "http://localhost:4020", lastWho: "", upJob: null,
  slug: "", shown: [], idea: "", bible: null, postiz: "none", busy: false };
const STEPS = ["hello", "connect", "about", "audience", "format", "length", "pace", "look", "voice",
  "ideas", "bible", "sample", "done"];
const RECOMMENDED_VOICES = ["af_heart", "am_michael", "bf_emma"];
const SVG = {
  check: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12l5 5L20 7"/></svg>',
  warn: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" aria-hidden="true"><path d="M12 7v6M12 17h.01"/></svg>',
  lock: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>',
  star: '<svg class="star" width="15" height="15" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2l2.4 6.9L21 9.6l-5.2 4.3L17.6 21 12 17l-5.6 4 1.8-7.1L3 9.6l6.6-.7z"/></svg>',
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
    else if (k === "style") n.setAttribute("style", v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false)
    n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return n;
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function progress(step) {
  const pct = Math.round((STEPS.indexOf(step) / (STEPS.length - 1)) * 100);
  $("fill").style.width = pct + "%";
  document.querySelector(".bar").setAttribute("aria-valuenow", String(pct));
}

// ---- the thread ----------------------------------------------------------------------------
function claudeRow() {
  const first = S.lastWho !== "claude";
  S.lastWho = "claude";
  const cc = el("div", { class: "cc" }, first ? el("div", { class: "who" }, "Rocco") : null);
  const row = el("div", { class: "rowc msg" },
    el("div", { class: "avc" }, first ? el("img", { class: "av", src: "/static/rocco-head.png", alt: "Rocco" }) : null), cc);
  thread.append(row);
  return cc;
}
function say(text, cls) { const n = el("div", { class: "btext" + (cls ? " " + cls : "") }, text); claudeRow().append(n); return n; }
function card(node) { claudeRow().append(node); return node; }
function pose(name, anim, alt) {
  claudeRow().append(el("img", { class: "pose " + (anim || ""), src: `/static/rocco-${name}.png`, alt }));
}
function user(text) {
  S.lastWho = "user";
  thread.append(el("div", { class: "rowu msg" }, el("div", { class: "bu" }, text)));
}
async function typing(ms) {
  const row = el("div", { class: "rowc msg" }, el("div", { class: "avc" }),
    el("div", { class: "cc" }, el("div", { class: "typing", "aria-label": "Rocco is typing" }, el("span"), el("span"), el("span"))));
  thread.append(row);
  await sleep(ms || 700);
  row.remove();
}

// ---- the composer: suggestion chips plus free text -----------------------------------------
let onText = null;
function ask({ chips = [], placeholder = "Or type your own answer", text = null, password = false } = {}) {
  const box = $("chips");
  box.replaceChildren(...chips.map((c) => el("button", {
    class: "chip" + (c.rec ? " r" : ""), type: "button",
    onclick: () => { if (S.busy) return; clearAsk(); user(c.label); c.pick(); },
  }, c.rec ? el("span", { html: SVG.star, style: "display:inline-flex" }) : null, c.label)));
  const input = $("say");
  input.type = password ? "password" : "text";
  input.placeholder = placeholder;
  input.value = "";
  input.disabled = !text;
  onText = text;
  $("comp").hidden = false;
  if (text) setTimeout(() => input.focus(), 50);
}
function clearAsk() { $("chips").replaceChildren(); $("say").value = ""; $("say").disabled = true; onText = null; }
$("form").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const v = $("say").value.trim();
  if (!v || !onText || S.busy) return;
  const fn = onText, secret = $("say").type === "password";
  clearAsk();
  user(secret ? "•••••••• (saved, never shown)" : v);
  fn(v);
});
$("restart").addEventListener("click", () => location.reload());

// ---- the server ----------------------------------------------------------------------------
async function post(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Setup-Token": S.token },
    body: JSON.stringify(body || {}) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw { error: data.error || `HTTP ${r.status}` };
  return data;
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
    await sleep(1200);
  }
}
// A card that shows a command running (spinner, its last line of output) and then a tick.
async function work(title, action, params, opts = {}) {
  const spin = el("span", { class: "spin", "aria-hidden": "true" });
  const t2 = el("div", { class: "t2" }, opts.sub || "");
  const box = card(el("section", { class: "card work", "aria-label": title }, spin, el("div", { style: "min-width:0" }, el("div", { class: "t1" }, title), t2)));
  S.busy = true;
  try {
    const id = opts.job || await startJob(action, params);
    const res = await waitJob(id, (v) => {
      const last = (v.log || []).filter((l) => !/^\s*[{[]/.test(l)).slice(-1)[0];
      t2.textContent = (last ? last.slice(0, 140) : opts.sub || "") + (v.seconds > 20 ? `  ·  ${v.seconds} s` : "");
    });
    spin.replaceWith(el("span", { class: "tick", html: SVG.check }));
    t2.textContent = opts.done || "Done";
    return res;
  } catch (e) {
    box.remove();
    throw e;
  } finally { S.busy = false; }
}
// Run one step; on failure Rocco says what broke and offers to try again.
async function step(fn) {
  try { await fn(); } catch (e) {
    const b = say(e.error || String(e), "err");
    if (e.hint) b.append(el("div", { class: "t2", style: "margin-top:4px;color:#7A1426" }, e.hint));
    if (e.log && e.log.length) b.append(el("pre", {}, e.log.slice(-6).join("\n")));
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
  const d = await work("Checking this Mac", "detect", {});
  const rows = [
    [d.docker_running, "Docker is running", d.docker_running ? "The studio runs inside it." : "Start Docker Desktop, then tell me."],
    [!!d.claude_on_path, "Claude Code is installed", d.claude_on_path ? "So you can sign in with your Claude plan." : "Not found. You can use an API key instead."],
    [(d.ram_gb || 0) >= 4, "Room for the narrator", `Docker has ${d.ram_gb || "?"} GB. The voice needs at least 1 GB free.`],
  ];
  card(el("section", { class: "card", "aria-label": "I checked this Mac" },
    el("div", { class: "ct" }, el("h3", {}, "I checked this Mac"),
      el("span", { class: "pill okp" }, rows.every((r) => r[0]) ? "All set" : "Needs a look")),
    el("div", {}, rows.map(([ok, t, s]) => el("div", { class: "chk" },
      el("span", { class: "tick", style: ok ? "" : "background:#FFF0C7;color:#7A5300", html: ok ? SVG.check : SVG.warn }),
      el("div", {}, el("div", { class: "t1" }, t), el("div", { class: "t2" }, s)))))));
  S.claudeCode = !!d.claude_on_path;
  if (!d.docker_running) {
    return ask({ chips: [{ label: "I started Docker", rec: true, pick: () => step(checkMac) }] });
  }
  let auth = {};
  try { auth = d.env_file ? await (async () => (await waitJob(await startJob("auth_status", {}))))() : {}; } catch (_) { auth = {}; }
  const sec = auth.secrets || {};
  if (sec.CLAUDE_CODE_OAUTH_TOKEN || sec.ANTHROPIC_API_KEY) {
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
async function signIn() {
  await work("Getting the studio ready", "init", { llm: "claude-code" }, { sub: "The first time builds it, which takes a few minutes." });
  await work("Waiting for you in the browser", "claude_login", {}, { sub: "Approve Reel Studio in the Claude tab that just opened." });
  connected("plan");
  startUp();
  await about();
}
function askKey() {
  say("Paste your Anthropic API key below. You can make one at console.anthropic.com, under Settings, API keys.");
  ask({ placeholder: "sk-ant-api…", password: true, text: (key) => step(async () => {
    await work("Getting the studio ready", "init", { llm: "anthropic" }, { sub: "The first time builds it, which takes a few minutes." });
    await work("Saving your key", "save_key", { key });
    connected("key");
    startUp();
    await about();
  }) });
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
  say("Now the fun part. What is your channel about? One sentence is plenty.");
  const pick = (v) => { S.ans.niche = v; audience(); };
  ask({ placeholder: "Describe your channel in your own words", text: pick, chips: [
    { label: "Two kids explore the world of dinosaurs; every episode is a real discovery", rec: true, pick: () => pick("Two kids explore the world of dinosaurs; every episode is a real discovery") },
    { label: "True survival stories, one lesson each", pick: () => pick("True survival stories, one lesson each") },
    { label: "How everyday things work", pick: () => pick("How everyday things work") }] });
}
async function audience() {
  progress("audience");
  await typing();
  say("Love it. Who is watching?");
  const pick = (v) => { S.ans.audience = v; format(); };
  ask({ text: pick, chips: ["Kids 6 to 10 and their parents", "Curious teens", "Grown-ups who love science"]
    .map((l, i) => ({ label: l, rec: i === 0, pick: () => pick(l) })) });
}
async function format() {
  progress("format");
  await typing();
  say("For a story like this, I'd make it a series: short episodes that each end on a cliffhanger, so people come back for the next one. Standalone Reels suit one-off facts better.");
  say("A series, or standalone Reels?");
  const pick = (v) => { S.ans.format = v; length(); };
  ask({ text: (t) => pick(/reel|short/i.test(t) ? "shorts" : "series"), chips: [
    { label: "A series", rec: true, pick: () => pick("series") },
    { label: "Standalone Reels", pick: () => pick("shorts") }] });
}
async function length() {
  progress("length");
  await typing();
  const num = (t, ok, fb) => { const n = parseInt(t, 10); return ok.includes(n) ? n : fb; };
  if (S.ans.format === "shorts") {
    say("How many Reels a day? Three is a good start.");
    const pick = (n) => { S.ans.perDay = n; look(); };
    return ask({ text: (t) => pick(num(t, [1, 2, 3, 5], 3)), chips: [1, 2, 3, 5].map((n) => ({ label: `${n} a day`, rec: n === 3, pick: () => pick(n) })) });
  }
  say("How long should season one be? Every season starts with a bible (the cast, the places, the rules and every episode's beats), and you approve it before anything is made.");
  const pick = (n) => { S.ans.episodes = n; pace(); };
  ask({ text: (t) => pick(num(t, [6, 10, 20, 30], 10)), chips: [6, 10, 20, 30].map((n) => ({ label: `${n} episodes`, rec: n === 10, pick: () => pick(n) })) });
}
async function pace() {
  progress("pace");
  await typing();
  say("And how many episodes a day?");
  const pick = (n) => { S.ans.perDay = n; look(); };
  ask({ text: (t) => pick([1, 2, 3].includes(parseInt(t, 10)) ? parseInt(t, 10) : 1),
    chips: [1, 2, 3].map((n) => ({ label: `${n} a day`, rec: n === 1, pick: () => pick(n) })) });
}

async function look() {
  progress("look");
  await typing();
  let looks = [], skills = [];
  try {
    const [a, b] = await Promise.all([startJob("looks", {}), startJob("skills", {})]);
    looks = ((await waitJob(a)).looks || []);
    skills = ((await waitJob(b)).skills || []);
  } catch (_) { /* the chips below still work */ }
  say("Now the look. Pick a built-in look, or use a video skill you already have.");
  const pickLook = (name) => { S.ans.look = name; S.ans.skill = ""; step(voice); };
  const pickSkill = (path, label) => { S.ans.skill = path; S.ans.look = ""; S.ans.skillName = label; step(voice); };
  const choose = (fn, label) => () => { if (S.busy || $("chips").childElementCount === 0) return; clearAsk(); user(label); fn(); };
  const sw = (l) => {
    const pal = (l.palette && l.palette.length ? l.palette : [l.accent || "#7553FF"]).slice(0, 3);
    return el("span", { class: "sw", "aria-hidden": "true" }, pal.map((c) => el("span", { style: `background:${/^#[0-9a-fA-F]{3,8}$/.test(c) ? c : "#ccc"}` })));
  };
  card(el("section", { class: "card", "aria-label": "Pick a look" },
    el("div", { class: "lab" }, "Built-in looks"),
    el("div", { class: "looks" }, looks.map((l) => el("button", { class: "look", type: "button", title: l.description || "",
      onclick: choose(() => pickLook(l.name), cap(l.name)) }, sw(l), el("span", { class: "ln" }, cap(l.name))))),
    el("div", { class: "sep" }),
    el("div", { class: "lab" }, "Or a video skill you have"),
    el("div", { class: "skills" },
      skills.map((s) => el("button", { class: "sk", type: "button", onclick: choose(() => pickSkill(s.path, s.name), "Use my skill: " + s.name) },
        el("span", {}, el("span", { class: "t1" }, s.name), " ", el("span", { class: "t2" }, "on this Mac")), el("span", { html: SVG.arrow }))),
      el("button", { class: "sk", type: "button", onclick: choose(askSkill, "Another skill") },
        el("span", {}, el("span", { class: "t1" }, "Another folder or a GitHub link"), " ", el("span", { class: "t2" }, "any folder with a SKILL.md")), el("span", { html: SVG.arrow }))),
    el("div", { class: "tip" }, el("span", { html: SVG.bulb }), el("span", {}, "Want a new style? ",
      el("a", { href: "https://github.com/lemomo-ai/lemo-opuscar", target: "_blank", rel: "noopener" }, "Lemo-Opuscar"),
      " has about a hundred film styles. Install it as a Claude Code skill, then point me at it. It is not bundled with Reel Studio."))));
  const names = looks.map((l) => l.name);
  const rec = names.includes("paper") ? "paper" : names[0] || "midnight";
  ask({ text: (t) => { const n = t.toLowerCase().trim(); names.includes(n) ? pickLook(n) : (S.ans.skill = t, S.ans.skillName = t, voice()); },
    placeholder: "A look's name, a skill folder or a GitHub link",
    chips: [{ label: cap(rec), rec: true, pick: () => pickLook(rec) },
      ...names.filter((n) => n !== rec).slice(0, 2).map((n) => ({ label: cap(n), pick: () => pickLook(n) }))] });
}
function askSkill() {
  say("Paste the folder of your skill (the one with SKILL.md in it) or a GitHub link.");
  ask({ placeholder: "~/my-skill or https://github.com/…", text: (t) => { S.ans.skill = t; S.ans.skillName = t; S.ans.look = ""; step(voice); } });
}
const cap = (s) => String(s || "").charAt(0).toUpperCase() + String(s || "").slice(1);

async function voice() {
  progress("voice");
  await typing();
  pose("listen", "sway", "Rocco listening to his headset");
  const r = await work("Loading the narrator voices", "voices", {}, { sub: "They run right here on this Mac." });
  const voices = r.voices || [];
  if (!voices.length) throw { error: "I couldn't find any narrator voices", hint: "is Docker still running?" };
  const recs = RECOMMENDED_VOICES.map((id) => voices.find((v) => v.id === id)).filter(Boolean);
  const list = (recs.length ? recs : voices).slice(0, 6);
  say("Who narrates? You'll hear the voice in your sample video.");
  const pick = (v) => { S.ans.voice = v.id; S.ans.voiceName = v.name || v.id; step(createChannel); };
  card(el("section", { class: "card", "aria-label": "Narrator voices" }, el("div", { class: "voices" },
    list.map((v, i) => el("div", { class: "vo" },
      el("div", { style: "flex:1 1 auto;min-width:0" },
        el("div", { class: "t1" }, v.name || v.id, " ", i === 0 ? el("span", { class: "rec" }, "Suggested") : null),
        el("div", { class: "t2" }, v.description || v.id)),
      el("button", { class: "sm", type: "button", onclick: () => { if (S.busy || $("chips").childElementCount === 0) return; clearAsk(); user(v.name || v.id); pick(v); } }, "Choose"))))));
  ask({ text: (t) => { const v = voices.find((x) => [x.id, (x.name || "").toLowerCase()].includes(t.toLowerCase())); v ? pick(v) : pick(list[0]); },
    placeholder: "Or type a voice's name",
    chips: list.slice(0, 3).map((v, i) => ({ label: v.name || v.id, rec: i === 0, pick: () => pick(v) })) });
}

async function createChannel() {
  const a = S.ans;
  const r = await work("Creating your channel", "channel_create", { niche: a.niche, audience: a.audience,
    format: a.format, per_day: a.perDay, episodes: a.episodes, look: a.look, skill: a.skill, voice: a.voice });
  S.slug = r.channel;
  step(ideas);
}

async function ideas() {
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
  const r = await work(count === 1 ? "Finding another idea" : "Thinking up ideas for season one", "propose",
    { slug: S.slug, count, avoid: S.shown.map((i) => i.topic) });
  const fresh = (r.ideas || []).slice(0, count);
  const set = keep.concat(fresh).slice(0, 3);
  S.shown = S.shown.concat(fresh);
  say(count === 1 ? "Swapped the third one." : keep.length || S.shown.length > 3 ? "Here are three different ones." : "Here are three ideas. Pick one, swap one, or I'll show you three others.");
  const pick = (idea) => step(() => chooseIdea(idea, set));
  card(el("div", { class: "ideas" }, set.map((x, i) => el("article", { class: "idea" },
    el("span", { class: "num" }, String(i + 1)), el("div", { class: "it" }, x.topic),
    x.why ? el("div", { class: "why" }, el("b", {}, "Why it works: "), x.why) : null,
    el("button", { class: "sm use", type: "button", onclick: () => { if (S.busy || $("chips").childElementCount === 0) return; clearAsk(); user("Let's go with: " + x.topic); pick(x); } }, "Pick this one")))));
  ask({ text: (t) => step(() => chooseIdea({ topic: t }, set)), placeholder: "Or write your own idea", chips: [
    { label: "Go with: " + short(set[0].topic), rec: true, pick: () => pick(set[0]) },
    { label: "Swap one", pick: () => step(() => propose(1, set.slice(0, 2))) },
    { label: "Show 3 others", pick: () => step(() => propose(3, [])) }] });
}
const short = (s) => (s.length > 48 ? s.slice(0, 46) + "…" : s);

async function chooseIdea(idea, set) {
  S.idea = idea.topic;
  // Save the three ideas as topics and top the bank up to ten, in the background.
  startJob("topics_add", { slug: S.slug, topics: set.map((x) => x.topic) })
    .then(waitJob).then(() => startJob("propose", { slug: S.slug, count: 7, add: true, avoid: S.shown.map((x) => x.topic) }))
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
  say(`Here is the season one bible for “${b.title || S.idea}”. Every episode follows it, so give it a read.`);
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
  ask({ text: (t) => step(() => bible("revise", t)), placeholder: "Or tell me what to change", chips: [
    { label: "Approve it", rec: true, pick: () => step(async () => { await work("Approving season one", "season_approve", { slug: S.slug }); await sample(b.logline || b.premise || S.idea); }) },
    { label: "Change something", pick: () => {
      say("What should change? Pick one, or tell me in your own words.");
      const rev = (t) => step(() => bible("revise", t));
      ask({ placeholder: "For example: make the kids a bit older", text: rev,
        chips: ["Make it funnier", "Bigger cliffhangers", "Simpler words for younger kids", "Add a new character"]
          .map((l) => ({ label: l, pick: () => rev(l) })) });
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
  const rows = [["About", a.niche], ["Watching", a.audience],
    ["Format", a.format === "series" ? `Series, ${a.episodes} episodes, ${a.perDay} a day` : `Reels, ${a.perDay} a day`],
    ["First up", (S.bible && S.bible.title) || S.idea], ["Look", a.look ? cap(a.look) : a.skillName], ["Voice", a.voiceName || "Default"]];
  const postTitle = el("div", { class: "t1" }, "Post automatically (optional)");
  const postSub = el("div", { class: "t2" }, "Connect Postiz to post for you. Skip it and nothing is posted; finished videos wait in the dashboard.");
  const conf = el("div", { class: "conf", "aria-hidden": "true" }, ["#7553FF", "#FDB81B", "#FF45A8", "#C2EF4E", "#7553FF", "#FF45A8", "#FDB81B"]
    .map((c, i) => el("span", { style: `left:${8 + i * 14}%;background:${c};animation-delay:${(i * 0.37) % 1.5}s` })));
  card(el("section", { class: "card done", "aria-label": "Your studio is ready" }, conf,
    el("div", { class: "ct" }, el("h3", {}, "Your channel"), el("span", { class: "pill okp" }, "Ready")),
    el("div", { class: "sum" }, rows.map(([k, v]) => el("div", {}, el("div", { class: "sk2" }, k), el("div", { class: "sv" }, v || "")))),
    el("div", { class: "post" }, el("div", { style: "flex:1 1 260px;min-width:0" }, postTitle, postSub,
      el("div", { class: "plats", style: "margin-top:6px" }, ["YouTube", "TikTok", "Instagram", "Facebook"].map((p) => el("span", { class: "plat" }, p)))))));
  const finish = { label: "Start making videos", rec: true, pick: () => step(go) };
  const postiz = (label) => ({ label, pick: () => step(async () => {
    if (/own/i.test(label)) return ownPostiz(postTitle, postSub, finish);
    await work("Setting up Postiz", "postiz_bundled", {});
    S.postiz = "bundled";
    postTitle.textContent = "Postiz is set up";
    postSub.textContent = "Once the studio starts, open localhost:4007 and connect your accounts there.";
    ask({ chips: [finish] });
  }) });
  ask({ chips: [finish, postiz("Connect Postiz (built in)"), postiz("I have my own Postiz")] });
}
function ownPostiz(title, sub, finish) {
  say("What's your Postiz address?");
  ask({ placeholder: "https://postiz.example.com", text: (url) => {
    say("And its API key? It goes straight into this Mac's settings.");
    ask({ placeholder: "Postiz API key", password: true, text: (key) => step(async () => {
      await work("Connecting Postiz", "postiz_own", { url, key });
      S.postiz = "own";
      title.textContent = "Postiz connected";
      sub.textContent = "Finished videos go out on the schedule you picked.";
      ask({ chips: [finish] });
    }) });
  } });
}

async function go() {
  if (!S.upJob) S.upJob = await startJob("up", {});
  await work("Starting the studio", null, null, { job: S.upJob, sub: "The first time downloads the voice. A few minutes." }).catch((e) => { S.upJob = null; throw e; });
  await work("Switching your channel on", "channel_on", { slug: S.slug });
  if (S.postiz === "bundled") await work("Starting Postiz", "postiz_start", {});
  say("All running! Taking you to the dashboard.");
  $("comp").hidden = true;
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
  } catch (_) {
    say("I can't reach the setup server. Is ./setup.sh still running?", "err");
    return;
  }
  await hello();
})();
