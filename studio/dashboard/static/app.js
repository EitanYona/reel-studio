// reel-studio dashboard: the shell (sidebar, top bar, router), shared helpers, and the Factory floor
// (Lines, Needs you, Up next, Table). calendar.js draws the Publishing calendar; peek.js the side
// peek, the channel page and Settings. Every change goes through the server's write API with the
// page's per-run key (X-Studio-Token), and through the same commands as ./studio.sh.
"use strict";

const RS = window.RS = { token: null, data: null, error: null, ui: {}, peekList: [], timers: {}, setup: null };
const REFRESH_MS = 15000;
const STAGE_WORDS = { outline: "Outline", script: "Script", review: "Review", voice: "Voice", render: "Pictures and render", publish: "Publish" };
const STATE_TAG = { scheduled: ["queued", "gray"], live: ["live", "green"], failed: ["failed", "red"], waiting: ["waits", "yellow"],
  ready: ["ready", "blue"], making: ["making", "purple"], needs_you: ["needs you", "yellow"], stopped: ["stopped", "gray"] };
const PLAT_NAME = { YT: "YouTube", IG: "Instagram", FB: "Facebook", TT: "TikTok", X: "X" };

// ---------- DOM and formatting ----------
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style") el.style.cssText = v;          // CSSOM: allowed by the CSP, a style attribute is not
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    if (kid instanceof Promise) {          // a part that loads its own data (Up next, Table): a placeholder until then
      const ph = h("div", {}, h("p", { class: "dim" }, "Loading…"));
      kid.then((n) => ph.replaceWith(n || "")).catch((e) => ph.replaceWith(h("p", { class: "err" }, e.message)));
      el.append(ph);
      continue;
    }
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const $ = (id) => document.getElementById(id);
const pad = (n) => String(n).padStart(2, "0");
const money = (x) => `$${(+x || 0).toFixed(2)}`;
const isoDay = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const parseDay = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
function clock(iso) { const d = new Date(iso); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; }
function dayName(d, opts) { return d.toLocaleDateString("en-GB", opts || { weekday: "short", day: "numeric", month: "short" }); }
function when(iso) {
  if (!iso) return "—";
  const d = new Date(iso), t = new Date();
  const days = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - new Date(t.getFullYear(), t.getMonth(), t.getDate())) / 864e5);
  const day = days === 0 ? "Today" : days === 1 ? "Tomorrow" : days === -1 ? "Yesterday" : d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric" });
  return `${day} ${clock(iso)}`;
}
function ago(iso) {
  const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.floor(m / 60)} h ago` : `${Math.floor(m / 1440)} d ago`;
}
function len(s) { if (s == null) return "—"; s = Math.round(s); return `${Math.floor(s / 60)}:${pad(s % 60)}`; }
function tag(state) { const [w, c] = STATE_TAG[state] || [state, "gray"]; return h("span", { class: `tag ${c}` }, w); }
function chName(slug) { const c = (RS.data?.channels || []).find((x) => x.slug === slug); return c ? c.name : slug; }
function chColor(slug) { const i = (RS.data?.channels || []).findIndex((x) => x.slug === slug); return `c${(i < 0 ? 0 : i) % 8}`; }
const icon = (d) => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("width", "15"); s.setAttribute("height", "15"); s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", "none");
  s.setAttribute("stroke", "currentColor"); s.setAttribute("stroke-width", "2.2"); s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round");
  s.setAttribute("aria-hidden", "true"); for (const p of d.split("|")) { const e = document.createElementNS("http://www.w3.org/2000/svg", "path"); e.setAttribute("d", p); s.append(e); } return s; };
const ICONS = { chart: "M4 20V11|M10 20V5|M16 20v-6|M21 20H3", floor: "M3 20V10l6 4v-4l6 4V5h6v15z", cal: "M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z|M3 10h18M8 3v4M16 3v4",
  link: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1|M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1", out: "M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4|M10 17l5-5-5-5|M15 12H3", gear: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z|M19 12a7 7 0 0 0-.1-1l2-1.6-2-3.4-2.4 1a7 7 0 0 0-1.7-1L14.5 3h-5l-.3 2.6a7 7 0 0 0-1.7 1l-2.4-1-2 3.4L5.1 11a7 7 0 0 0 0 2l-2 1.6 2 3.4 2.4-1a7 7 0 0 0 1.7 1l.3 2.6h5l.3-2.6a7 7 0 0 0 1.7-1l2.4 1 2-3.4-2-1.6c.1-.3.1-.7.1-1z" };

// ---------- talking to the server ----------
function signedOut(r) {        // the 24-hour session ended: sign in again, then back to this screen
  if (r.status === 401) location.replace("/login?next=" + encodeURIComponent("/" + location.hash));
  return r;
}
async function api(path) {
  const r = signedOut(await fetch(path, { cache: "no-store" }));
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(data.error || `HTTP ${r.status}`), { data });
  return data;
}
async function hello() {
  const d = await api("/api/hello");
  RS.token = d.token; RS.setup = d.setup; RS.user = d.user || null;
}
async function signOut() {      // ends the session at once (studio/dashboard/auth.py)
  try { await fetch("/auth/logout", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }); } catch (e) { /* gone anyway */ }
  location.replace("/login");
}
async function post(path, body, raw) {
  if (!RS.token) await hello();
  const send = () => fetch(path, { method: "POST", headers: raw ? { "Content-Type": raw.type || "application/octet-stream", "X-Studio-Token": RS.token }
    : { "Content-Type": "application/json", "X-Studio-Token": RS.token }, body: raw ? raw : JSON.stringify(body || {}) });
  let r = await send();
  if (r.status === 403) { await hello(); r = await send(); }          // the server restarted: a new key
  signedOut(r);
  const data = await r.json().catch(() => ({ ok: false, error: `HTTP ${r.status}` }));
  if (!r.ok || data.ok === false) throw Object.assign(new Error(data.error || `HTTP ${r.status}`), { data });
  return data;
}
const run = (argv) => post("/api/run", { argv });
function shellArgs(cmd) {      // "./studio.sh story redo 12 --notes \"x y\"" -> ["story", "redo", "12", "--notes", "x y"]
  const out = []; let cur = "", q = null, has = false;
  for (const ch of cmd.replace(/^\.\/studio\.sh\s+/, "")) {
    if (q) { if (ch === q) q = null; else cur += ch; }
    else if (ch === '"' || ch === "'") { q = ch; has = true; }
    else if (/\s/.test(ch)) { if (cur || has) out.push(cur); cur = ""; has = false; }
    else cur += ch;
  }
  if (cur || has) out.push(cur);
  return out;
}
async function attempt(fn, okText) {
  try { const res = await fn(); if (okText) toast(typeof okText === "function" ? okText(res) : okText); return res; }
  catch (e) { toast(e.message + (e.data?.hint ? ` · ${e.data.hint}` : ""), { err: true }); return null; }
}

// ---------- toast, dialogs, menus, cards ----------
function toast(text, opts = {}) {
  document.querySelectorAll(".toast").forEach((t) => t.remove());
  const el = h("div", { class: `toast${opts.err ? " err" : ""}`, role: "status" }, h("span", {}, text),
    opts.undo ? h("button", { onclick: () => { el.remove(); opts.undo(); } }, "Undo") : null,
    h("button", { "aria-label": "Close", onclick: () => el.remove() }, "×"));
  document.body.append(el);
  setTimeout(() => el.remove(), opts.err ? 9000 : 6000);
}
function dialog(build) {
  return new Promise((resolve) => {
    const close = (v) => { veil.remove(); document.removeEventListener("keydown", key, true); resolve(v); };
    const key = (e) => { if (e.key === "Escape" && [...document.querySelectorAll(".veil")].pop() === veil) { e.stopImmediatePropagation(); close(null); } };  // only the top one
    const box = h("div", { class: "dialog", role: "dialog", "aria-modal": "true" });
    const veil = h("div", { class: "veil", onclick: (e) => { if (e.target === veil) close(null); } }, box);
    build(box, close);
    document.body.append(veil);
    document.addEventListener("keydown", key, true);
    (box.querySelector("[autofocus]") || box.querySelector("button"))?.focus();
  });
}
function confirmBox({ title, text, ok = "OK", danger = false }) {
  return dialog((box, close) => box.append(h("h3", {}, title), text ? h("p", {}, text) : null,
    h("div", { class: "acts" }, h("button", { class: "btn", autofocus: true, onclick: () => close(false) }, "Cancel"),
      h("button", { class: `btn ${danger ? "danger" : "primary"}`, onclick: () => close(true) }, ok))));
}
function promptBox({ title, text, label, value = "", ok = "Save", multiline = false }) {
  return dialog((box, close) => {
    const input = multiline ? h("textarea", { autofocus: true, "aria-label": label || title }, value)
      : h("input", { autofocus: true, value, "aria-label": label || title, style: "width:100%" });
    input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !multiline) close(input.value); });
    box.append(h("h3", {}, title), text ? h("p", {}, text) : null, input,
      h("div", { class: "acts" }, h("button", { class: "btn", onclick: () => close(null) }, "Cancel"),
        h("button", { class: "btn primary", onclick: () => close(input.value) }, ok)));
  });
}
function closePops() { document.querySelectorAll(".menu, .card-pop").forEach((m) => m.remove()); document.querySelectorAll(".sel").forEach((e) => e.classList.remove("sel")); }
function place(el, x, y) {
  document.body.append(el);
  const r = el.getBoundingClientRect();
  el.style.left = `${Math.max(8, Math.min(x, innerWidth - r.width - 8))}px`;
  el.style.top = `${Math.max(8, Math.min(y, innerHeight - r.height - 8))}px`;
}
function menu(x, y, items) {
  closePops();
  const el = h("div", { class: "menu", role: "menu" }, items.filter(Boolean).map((it) => it === "-" ? h("div", { class: "sep" })
    : it.head ? h("div", { class: "mh" }, it.head) : it.node ? it.node
    : h("button", { role: "menuitem", disabled: it.disabled, onclick: (e) => { e.stopPropagation(); closePops(); it.do(); } }, h("span", {}, it.label), it.key ? h("kbd", {}, it.key) : "")));
  place(el, x, y);
  el.querySelector("button")?.focus();
  return el;
}
function popCard(anchor, ...kids) {
  closePops();
  anchor.classList.add("sel");
  const r = anchor.getBoundingClientRect();
  const el = h("div", { class: "card-pop", role: "dialog" }, ...kids);
  place(el, r.right + 8 + 320 > innerWidth ? r.left - 328 : r.right + 8, r.top);
  return el;
}
document.addEventListener("click", (e) => { if (!e.target.closest(".menu, .card-pop, .veil, .sel")) closePops(); });   // .sel: the card that just opened one
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePops(); });

// ---------- actions (needs, cards) ----------
async function doAction(a, need) {
  if (a.do === "open") return openRef(a.open);
  if (a.do === "dismiss") { await attempt(() => post("/api/needs/dismiss", { key: need.key }), "Hidden until tomorrow."); return refresh(); }
  if (a.do === "terminal" && !a.api) return showCommand(a);
  if (a.confirm && !(await confirmBox({ title: `${a.label}?`, text: need ? need.what : "", ok: a.label }))) return;
  if (a.api) {
    const res = await attempt(() => post(a.api, a.body || {}), a.do === "terminal" ? null : (r) => r?.note || "Done.");
    if (res && res.url) { window.open(res.url, "_blank", "noopener"); toast("Sign in in the new window. This page picks it up when you are done."); }
    if (a.open) openRef(a.open);
    return refresh();
  }
  let cmd = a.command;
  if (a.do === "prompt") {
    const v = await promptBox({ title: a.label, text: a.prompt, multiline: !a.template, value: a.template ? String(need?.limit_usd ? need.limit_usd * 2 : "") : "" });
    if (v === null || v === "") return;
    cmd = a.template ? a.template.replace("{value}", v) : cmd.replace('"..."', JSON.stringify(v));
  }
  if (a.open) openRef(a.open);
  if (!cmd) return;
  await attempt(() => run(shellArgs(cmd)), (r) => r.note || "Done.");
  refresh();
}
function showCommand(a) {
  dialog((box, close) => box.append(h("h3", {}, a.label),
    h("p", {}, "This one asks for a key or opens a sign-in, so it runs in a terminal, in the reel-studio folder:"),
    h("pre", { class: "mono", style: "background:#111;border:1px solid #2F2F2F;border-radius:6px;padding:8px 10px;white-space:pre-wrap" }, a.command),
    h("div", { class: "acts" }, h("button", { class: "btn", onclick: () => { navigator.clipboard?.writeText(a.command); toast("Copied."); } }, "Copy command"),
      h("button", { class: "btn primary", onclick: () => close(true) }, "Done"))));
}
// Accounts are set per channel (each channel's Settings › Connections). Given an account id or a channel
// slug, the link opens the channel that uses it; otherwise the first channel.
RS.connHref = function (key) {
  const chans = RS.data?.channels || [];
  let slug = chans.some((c) => c.slug === key) ? key : null;
  if (!slug && key != null) slug = (RS.data?.accounts || []).find((a) => String(a.id) === String(key))?.channels?.map((x) => x.slug || x.channel || x)[0] || null;
  slug = slug || chans[0]?.slug;
  return slug ? `#/channel/${slug}/connections` : "#/settings/channels";
};
function openRef(ref) {
  if (!ref) return;
  const [kind, id] = ref.split(":");
  if (kind === "video") RS.openPeek?.({ video: +id });
  else if (kind === "post") RS.openPeek?.({ post: +id });
  else if (kind === "upnext") location.hash = `#/floor/upnext`;
  else if (kind === "account") location.hash = RS.connHref(id);
}

// ---------- usage counts (docs/telemetry.md): only the page's shape ----------
function track(event, props) { post("/api/track", { event, props: props || {} }).catch(() => {}); }

// ---------- sidebar and top bar ----------
function sidebar() {
  const d = RS.data, route = RS.route || [];
  const on = (r) => route[0] === r ? "nav on" : "nav";
  const needs = d?.figures?.needs || 0;
  const flagWord = { off: "off", account_signed_out: "signed out", ideas_low: "few ideas", story_failed: "failed", review: "review", spend_limit: "limit" };
  const side = $("side");
  side.replaceChildren(h("div", { style: "display:contents" },
    h("a", { class: "brand", href: "#/floor" }, h("span", { class: "r" }, "r"), h("b", {}, "reel-studio")),
    h("a", { class: on("floor"), href: "#/floor" }, icon(ICONS.floor), h("span", { class: "grow" }, "Factory floor"), needs ? h("span", { class: "flag" }, String(needs)) : null),
    h("a", { class: on("calendar"), href: "#/calendar" }, icon(ICONS.cal), h("span", { class: "grow" }, "Publishing calendar")),
    h("a", { class: on("analytics"), href: "#/analytics" }, icon(ICONS.chart), h("span", { class: "grow" }, "Analytics")),
    h("span", { class: "head" }, "Channels"),
    (d?.channels || []).map((c, i) => h("a", { class: `${route[0] === "channel" && route[1] === c.slug ? "nav on" : "nav"} chan`, href: `#/channel/${c.slug}` },
      h("span", { class: `cdot c${i % 8}` }), h("span", { class: "grow" }, c.name),
      (c.flags || []).length ? h("span", { class: `flag${c.flags.some((f) => ["account_signed_out", "story_failed"].includes(f)) ? " red" : ""}` },
        flagWord[c.flags.find((f) => f !== "off") || c.flags[0]] || "") : null)),
    h("a", { class: "nav chan", href: RS.setup || "http://localhost:4019/?mode=channel", target: "_blank", rel: "noopener",
      title: "Opens the setup chat (./setup.sh --gui) to add a channel" }, h("span", { class: "grow faint" }, "+ New channel")),
    h("a", { class: `${route[0] === "settings" && route[1] !== "connections" ? "nav on" : "nav"} side-foot`, href: "#/settings/general" }, icon(ICONS.gear), h("span", { class: "grow" }, "Settings")),
    RS.user ? h("button", { class: "nav signout", type: "button", title: `Signed in as ${RS.user}`, onclick: signOut },
      icon(ICONS.out), h("span", { class: "grow" }, "Sign out")) : null));
}
function topbar(crumbs) {
  const d = RS.data;
  const dots = (d?.services || []).map((s) => {
    const name = s.name, bad = s.state === "down", warn = s.state === "warn";
    return h("button", { class: `sdot${bad ? " bad" : warn ? " warn" : ""}`, onclick: (e) => popCard(e.currentTarget,
      h("h4", {}, `${name} · ${bad ? "not working" : warn ? "stuck" : "working"}`),
      h("p", { class: "meta" }, s.note),
      bad || warn ? [h("p", { class: "mono small" }, "./studio.sh doctor"),
        h("div", { class: "acts" }, h("button", { class: "btn", onclick: () => { navigator.clipboard?.writeText("./studio.sh doctor"); toast("Copied."); } }, "Copy command"),
          h("button", { class: "btn", onclick: () => { closePops(); refresh(); } }, "Check again"))] : null) }, h("i"), name);
  });
  // a new install opens the dashboard before the voice and the workers are up (setup's `up --fast`, then `up --rest`)
  const starting = RS.host?.starting ? h("span", { class: "sdot warn", title: "Videos wait in line until then" }, h("i"), "Still starting the voice and the workers")
    : RS.host?.up_failed ? h("span", { class: "sdot bad", title: "Its log: .channel-host/up.log" }, h("i"), "Starting the studio hit a problem: ./studio.sh doctor says what to fix") : null;
  return h("div", { class: "crumbs" }, h("span", {}, crumbs), h("span", { class: "sp" }), starting, h("div", { class: "dots" }, dots),
    h("span", { class: "mono small" }, new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })));
}

// ---------- Factory floor ----------
function roccoSays(d) {
  const f = d.figures || {};
  const parts = [];
  if (f.planned_today) parts.push(`${f.made_today} of ${f.planned_today} made today.`);
  const busy = (d.production || []).find((v) => v.job && v.job.status === "running");
  if (busy) parts.push(`${busy.title} is at ${(STAGE_WORDS[busy.stage] || busy.stage).toLowerCase()}.`);
  const stuck = (d.production || []).find((v) => jobNow(v).cls === "stuck");
  if (stuck) parts.push(`${stuck.title} is stuck at ${(STAGE_WORDS[stuck.stage] || stuck.stage).toLowerCase()}: ${jobNow(stuck).word}.`);
  const n = d.needs || [];
  if (n.length === 1) parts.push(`One thing needs you: ${n[0].title.toLowerCase()}.`);
  else if (n.length > 1) parts.push(`${n.length} things need you: ${n.slice(0, 2).map((x) => x.title.toLowerCase()).join(n.length > 2 ? ", " : " and ")}${n.length > 2 ? " and more" : ""}.`);
  else if (!f.lines_on) parts.push("Every line is off. Turn one on and I start making videos.");
  else if (!stuck) parts.push("Nothing needs you. I'm taking five until the next video is done.");
  // Pose follows the state; only poses that exist in static/ (no nap or fix art yet).
  const pose = n.length || stuck ? "read" : !f.lines_on ? "wave" : busy ? "think" : "cheer";
  return h("div", { class: "rocco" }, h("img", { src: `/static/rocco-${pose}.png`, alt: "" }),
    h("div", {}, h("span", { class: "rocco-label" }, "Rocco says"), h("p", {}, parts.join(" "))));
}
function figures(d) {
  const f = d.figures || {};
  const fig = (label, big, small, onclick, alert) => h("button", { class: `fig${alert ? " fig-hot" : ""}`, onclick }, h("span", {}, label), h("b", {}, big, small ? h("small", {}, small) : null));
  return h("div", { class: "figs" },
    fig("Autopilot", `${f.lines_on} of ${f.lines}`, "lines on", () => (location.hash = "#/floor/lines")),
    fig("Made today", `${f.made_today}`, f.planned_today ? `of ${f.planned_today}` : "", () => (location.hash = "#/floor/table")),
    fig(f.plan ? "Plan used" : "Spend today", f.plan ? (f.plan.windows.length ? `${Math.max(...f.plan.windows.map((w) => w.percent))}%` : "–") : money(f.spend_today),
      f.plan ? (f.plan.stop_percent != null ? `stops at ${f.plan.stop_percent}%` : "no limit") : f.budget_today != null ? `of ${money(f.budget_today)}` : "no limit", (e) => spendCard(e.currentTarget, d)),
    fig("Needs you", `${f.needs}`, "", () => (location.hash = "#/floor/needs"), f.needs > 0));
}
/* A Claude subscription has no dollar limit: show how much of the plan is used instead. */
function planText(plan) {
  const used = (plan.windows || []).map((w) => `${w.percent}% ${w.name}`).join(", ") || "not known yet";
  return `${used}${plan.stop_percent != null ? `, stops at ${plan.stop_percent}%` : ", no limit"}`;
}
function spendCard(anchor, d) {
  const plan = d.figures.plan;
  popCard(anchor, h("h4", {}, plan ? "Claude plan used" : "Spend today"), h("p", { class: "meta" }, plan ? planText(plan) : `${money(d.figures.spend_today)}${d.figures.budget_today != null ? ` of ${money(d.figures.budget_today)}` : ", no daily limit"}`),
    plan ? null : h("div", { class: "kv" }, (d.channels || []).map((c) => [h("span", {}, c.name), h("span", {}, `${money(c.spend_week)} this week`)])),
    h("div", { class: "acts" }, h("button", { class: "btn", onclick: () => (plan ? setPlanLimit() : setBudget()) }, plan ? "Set when to stop" : "Set the daily limit")));
}
async function setBudget(slug) {
  const v = await promptBox({ title: slug ? `Daily limit for ${chName(slug)}` : "Daily spend limit", text: "US dollars a day, or off. Videos wait until midnight once it is reached.", value: slug ? "" : String(RS.data?.figures?.budget_today ?? "") });
  if (v === null || v === "") return;
  await attempt(() => run(["budget", "set", "--daily", v, ...(slug ? ["--channel", slug] : [])]), `Daily limit: ${v}.`);
  refresh();
}
async function setPlanLimit() {
  const v = await promptBox({ title: "Stop making videos at", text: "Percent of your Claude plan's usage, e.g. 40, or off. Videos wait until your usage resets.", value: String(RS.data?.figures?.plan?.stop_percent ?? "") });
  if (v === null || v === "") return;
  await attempt(() => run(["budget", "set", "--plan-percent", v]), `Plan limit: ${v}.`);
  refresh();
}
function gettingStarted(d) {
  if (RS.ui.getting_started_hidden) return null;
  const any = (k) => (d[k] || []).length > 0;
  const steps = [
    ["Turn a line on", (d.figures?.lines_on || 0) > 0, "#/floor/lines"],
    ["Watch your first video", any("ready") || any("scheduled") || any("live"), "#/floor/table"],
    ["Book a post on the calendar", any("scheduled") || any("live"), "#/calendar"],
    ["Connect an account", (d.needs || []).every((n) => n.kind !== "account_signed_out") && !!RS.ui.connected_once, RS.connHref()],
  ];
  if (steps.every((s) => s[1])) return null;
  return h("div", { class: "gs" }, h("div", { class: "row" }, h("b", {}, "Getting started"), h("span", { class: "dim small" }, `${steps.filter((s) => s[1]).length} of ${steps.length}`),
    h("span", { style: "flex:1" }), h("button", { class: "btn ghost sm", onclick: async () => { await post("/api/ui", { key: "getting_started_hidden", value: true }); RS.ui.getting_started_hidden = true; render(); } }, "Hide")),
    h("ol", {}, steps.map(([t, done, href]) => h("li", { class: done ? "done" : "" }, h("i"), done ? t : h("a", { href }, t)))));
}
function floorPage(tab) {
  const d = RS.data;
  const needsN = (d.needs || []).length;
  const tabs = [["lines", "Lines"], ["needs", "Needs you"], ["upnext", "Up next"], ["table", "Table"]];
  const body = tab === "needs" ? needsTab(d) : tab === "upnext" ? upnextTab() : tab === "table" ? tableTab() : linesTab(d);
  return h("div", {}, topbar("Factory floor"),
    h("div", { class: "page wide" },
      h("div", { class: "titlerow" }, h("h1", { class: "title" }, "Factory floor"), h("button", { class: "btn", onclick: () => RS.addVideoDialog() }, "Add video")),
      h("p", { class: "lede" }, "Each channel is a line. Every video sits where it is now, from the next idea to posted."),
      roccoSays(d), figures(d), gettingStarted(d),
      h("div", { class: "tabs", role: "tablist" }, tabs.map(([k, w]) => h("a", { href: `#/floor/${k}`, role: "tab", class: tab === k ? "on" : "", "aria-selected": String(tab === k) },
        w, k === "needs" && needsN ? h("span", { class: "count" }, String(needsN)) : null))),
      body));
}

// Lines: one row per channel, columns from the next idea to posted.
function linesTab(d) {
  const cols = ["Up next", "Making", "Ready", "Scheduled", "Posted, 24 h"];
  const rows = (d.channels || []).map((c, i) => {
    const mine = (k) => (d[k] || []).filter((v) => v.channel === c.slug);
    const up = (d.upnext || []).filter((g) => g.channel === c.slug);
    const fm = c.formats?.[0] || {};
    const meta = [fm.per_day ? `${fm.per_day} a day` : fm.per_week ? `${fm.per_week} a week` : null, fm.format, c.kind === "series" ? "series" : null].filter(Boolean).join(" · ");
    const cell = (items, fn, max = 4) => h("td", {}, items.slice(0, max).map(fn), items.length > max ? h("span", { class: "more" }, `+ ${items.length - max} more`) : null);
    const ideas = c.kind === "series" ? (c.season?.episodes || []).filter((e) => e.state === "todo").map((e) => ({ topic: `Ep ${e.n} · ${e.title}`, series: true }))
      : up.flatMap((g) => g.topics.map((t) => ({ topic: t, channel: c.slug })));
    const off = !c.enabled;
    return h("tr", {},
      h("td", {}, h("div", { class: "lname" }, h("span", { class: `cdot c${i % 8}` }), h("a", { href: `#/channel/${c.slug}` }, c.name)),
        h("div", { class: "lmeta" }, meta || "—"), off ? h("span", { class: "tag gray" }, "off") : h("span", { class: "tag green" }, "on")),
      off ? h("td", { colspan: "5" }, h("div", { class: "off-note" }, `${c.name} is off. `, h("code", {}, `./studio.sh channel on ${c.slug}`), " or ",
        h("button", { class: "btn sm", onclick: () => lineOn(c.slug, true) }, "Turn on"), " ", h("button", { class: "btn sm ghost", onclick: (e) => offCard(e.currentTarget, c, ideas.length) }, "What happens?")))
      : [cell(ideas, (t, n) => h("button", { class: "item", onclick: (e) => ideaCard(e.currentTarget, c, t, n) }, h("span", { class: "t" }, t.topic), h("span", { class: "m" }, n === 0 ? "next" : `idea ${n + 1}`)), 3),
        cell(mine("production"), (v) => { const now = jobNow(v); return h("button", { class: `item making ${now.cls}`, title: now.tip, onclick: (e) => makingCard(e.currentTarget, v) }, h("span", { class: "t" }, v.title),
          h("span", { class: "m" }, h("span", { class: "live-dot", "aria-hidden": "true" }), (STAGE_WORDS[v.stage] || v.stage).toLowerCase(), now.word ? `· ${now.word}` : ""),
          h("span", { class: "bar" }, h("i", { style: `width:${Math.round(((v.stage_index || 0) + (v.job?.status === "running" ? .5 : 0)) / Math.max(1, (v.stages || []).length) * 100)}%` }))); }),
        cell(mine("ready").concat(mine("attention").filter((v) => v.id)), (v) => h("button", { class: "item", onclick: (e) => v.kind ? needCardFor(e.currentTarget, v) : RS.openPeek({ video: v.id }) },
          h("span", { class: "t" }, v.title), h("span", { class: "m" }, v.kind ? tag("needs_you") : "ready", v.waiting && !v.kind ? `· ${v.waiting}` : ""))),
        cell(mine("scheduled"), (v) => h("button", { class: "item", onclick: () => RS.openPeek({ video: v.id }) }, h("span", { class: "t" }, v.title), h("span", { class: "m" }, when(v.slot_at)))),
        cell(mine("live"), (v) => h("button", { class: "item live", onclick: () => RS.openPeek({ video: v.id }) }, h("span", { class: "t" }, v.title), h("span", { class: "m" }, `live · ${clock(v.slot_at)}`)), 3)]);
  });
  return h("div", {}, h("div", { class: "board" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Line"), cols.map((c) => h("th", {}, c)))),
    h("tbody", {}, rows.length ? rows : h("tr", {}, h("td", { colspan: "6" }, h("div", { class: "empty" }, "No channels yet. ", h("a", { href: RS.setup, target: "_blank" }, "Add one in the setup chat."))))))),
    factoryLog(d));
}
async function lineOn(slug, on) {
  await attempt(() => run(["channel", on ? "on" : "off", slug]), on ? `${chName(slug)} is on.` : `${chName(slug)} is off.`);
  refresh();
}
function offCard(anchor, c, ideas) {
  const fm = c.formats?.[0] || {};
  popCard(anchor, h("h4", {}, `${c.name} is off`), h("p", { class: "meta" }, `Nothing is made or posted. ${ideas} ideas wait.${fm.per_day ? ` Turning it on starts ${fm.per_day} videos a day.` : ""}`),
    h("div", { class: "acts" }, h("button", { class: "btn primary", onclick: () => lineOn(c.slug, true) }, "Turn on"),
      h("a", { class: "btn", href: `#/channel/${c.slug}` }, "Channel settings")),
    h("p", { class: "faint small" }, `Same as ./studio.sh channel on ${c.slug}.`));
}
function ideaCard(anchor, c, t, n) {
  if (t.series) return popCard(anchor, h("h4", {}, t.topic), h("p", { class: "meta" }, `${c.name} · a series keeps its episode order.`));
  popCard(anchor, h("h4", {}, t.topic), h("p", { class: "meta" }, `${c.name} · idea ${n + 1} in line`),
    h("div", { class: "acts" }, h("button", { class: "btn primary", onclick: () => makeNow(c, t.topic) }, "Make it now"),
      n > 0 ? h("button", { class: "btn", onclick: async () => { await attempt(() => post("/api/topics/move", { channel: c.slug, topic: t.topic, to: 1 }), "It is made next."); closePops(); refresh(); } }, "Make it next") : null,
      h("button", { class: "btn", onclick: async () => { if (await confirmBox({ title: "Remove this idea?", text: t.topic, ok: "Remove" })) { await attempt(() => post("/api/topics/cancel", { channel: c.slug, topic: t.topic }), "Removed."); closePops(); refresh(); } } }, "Remove")),
    h("p", { class: "faint small" }, "Ideas can't go on the calendar: only finished videos get a time."));
}
// Start a video on this idea right away (./studio.sh story add), without waiting for the line's next
// turn. It counts toward the line's pace like any video the line starts, so a later one waits.
async function makeNow(c, topic) {
  const fm = c.formats?.[0] || {};
  const pace = fm.per_day ? `${fm.per_day} a day` : fm.per_week ? `${fm.per_week} a week` : null;
  if (!(await confirmBox({ title: "Make it now?", ok: "Make it now",
    text: `"${topic}" starts now and goes to Making.${pace ? ` It counts toward the line's pace (${pace}), so the line starts one fewer later.` : ""}` }))) return;
  const r = await attempt(() => run(["story", "add", c.slug, topic]), "Started. It's in Making now.");
  if (!r) return;
  closePops();   // refresh() skips the redraw while a card is open: the video would not show in Making
  await refresh();
  if (c.skill && typeof agentCheck === "function") agentCheck();   // a skill line renders on agent workers
}
// What a video in Making is doing this minute, for its card: a worker is on it (run), it waits for
// a free worker (line), or something holds it (wait). The card's dot and bar show it at a glance.
function jobNow(v) {
  const j = v.job || {};
  if (j.status === "running") return { cls: "run", word: `working${j.since ? ` · ${took(j.since)}` : ""}`, tip: "A worker is making this step now" };
  if (j.status === "retrying") return { cls: "wait", word: "retrying", tip: j.reason || "The last try failed; it tries again" };
  if (j.status === "waiting") return { cls: "wait", word: "waiting", tip: j.reason || "Waiting before the next step" };
  if (j.status === "queued" && j.role === "agent" && RS.host && RS.host.ok !== false && !RS.host.agent_workers)
    return { cls: "stuck", word: RS.host.starting ? "workers starting" : "no worker running", tip: "This step renders on agent workers, and none are running", agent: !RS.host.starting };
  const mins = j.since ? (Date.now() - new Date(j.since).getTime()) / 60000 : 0;
  if (j.status === "queued" && mins >= 10) return { cls: "stuck", word: `in line ${took(j.since)}`, tip: "No worker has picked this up yet. Is its worker running?" };
  if (j.status === "queued") return { cls: "line", word: "in line", tip: "Waiting for a free worker" };
  return { cls: "line", word: "", tip: null };
}
function took(iso) {
  const m = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 60000));
  return m < 1 ? "just started" : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}
function makingCard(anchor, v) {
  const stages = v.stages || [];
  popCard(anchor, h("h4", {}, h("a", { href: "#", onclick: (e) => { e.preventDefault(); RS.openPeek({ video: v.id }); } }, v.title)),
    h("p", { class: "meta" }, `${chName(v.channel)} · started ${clock(v.started)}`),
    h("div", {}, stages.map((s, i) => h("div", { class: "plat" }, h("span", { class: "p" }, i < v.stage_index ? "✓" : i === v.stage_index ? "•" : ""),
      h("span", { class: i > v.stage_index ? "faint" : "" }, STAGE_WORDS[s] || s), h("span", { class: "dim small" },
        i < v.stage_index ? "done" : i === v.stage_index ? (v.job?.reason || jobNow(v).word || "next") : "")))),
    jobNow(v).cls === "stuck" ? h("p", { class: "stuck-note" }, jobNow(v).tip, ".") : null,
    h("div", { class: "acts" }, jobNow(v).agent ? h("button", { class: "btn", onclick: async () => { closePops(); await attempt(() => post("/api/host/up", {}), "Starting the agent workers. This takes a few minutes."); refresh(); } }, "Start the agent workers") : null,
      h("button", { class: "btn", onclick: () => RS.openPeek({ video: v.id, focus: "script" }) }, "Read the script"),
      h("button", { class: "btn", onclick: () => stopVideo(v.id, v.title) }, "Stop making it")));
}
async function stopVideo(id, title) {
  const pre = await attempt(() => run(["story", "stop", String(id), "--dry-run"]));
  if (!pre) return;
  if (!(await confirmBox({ title: `Stop making "${title}"?`, text: `${money(pre.spent_usd)} was already spent on it. The idea is not made again.`, ok: "Stop it", danger: true }))) return;
  await attempt(() => run(["story", "stop", String(id)]), "Stopped.");
  refresh();
}
async function bookStory(storyId, when) {
  await attempt(() => run(["post", "book", `story:${storyId}`, "--to", when]), (r) => `Booked for ${r.local || "the next free time"}.`);
  refresh();
}
RS.bookStory = bookStory;
// A finished video that never got a post (a look test, or made while posting was off): `post add`.
async function postStory(storyId, title) {
  const pick = await dialog((box, close) => box.append(h("h3", {}, `Post "${title}"?`),
    h("p", {}, "This video was never booked. When should it go out?"),
    h("div", { class: "choice" }, h("button", { autofocus: true, onclick: () => close("next") }, "The next free posting time"),
      h("button", { onclick: () => close("now") }, "Now (within a minute)")),
    h("div", { class: "acts" }, h("button", { class: "btn", onclick: () => close(null) }, "Cancel"))));
  if (!pick) return null;
  const res = await attempt(() => post(`/api/stories/${storyId}/post`, { when: pick }),
    (r) => pick === "now" ? "Posting within a minute." : `Booked for ${r.local || "the next free time"}.`);
  refresh();
  return res;
}
RS.postStory = postStory;
// A video you made yourself (`video add`; owner 2026-12-06): pick the file, the channel, a title and when.
function sendVideo(q, file, onProgress) {
  return new Promise(async (resolve, reject) => {
    if (!RS.token) await hello();
    const x = new XMLHttpRequest();
    x.open("POST", `/api/videos/upload?${new URLSearchParams(q)}`);
    x.setRequestHeader("Content-Type", file.type || "application/octet-stream");
    x.setRequestHeader("X-Studio-Token", RS.token);
    x.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    x.onload = () => { let d = {}; try { d = JSON.parse(x.responseText); } catch (e) { d = { error: `HTTP ${x.status}` }; }
      if (x.status === 413) d = { error: "Too big for this address: its tunnel takes about 100 MB at most", hint: "add it from this computer at localhost:4020, or with ./studio.sh video add" };
      if (x.status === 524 || x.status === 504) d = { error: "The upload took too long for this address", hint: "check the Table before trying again (it may have been added), or add it at localhost:4020" };
      if (x.status >= 400 || d.ok === false) reject(Object.assign(new Error(d.error || `HTTP ${x.status}`), { data: d })); else resolve(d); };
    x.onerror = () => reject(new Error("the upload stopped: check the connection and try again"));
    x.send(file);
  });
}
RS.addVideoDialog = async function (slug, opts = {}) {   // opts.at "YYYY-MM-DD[ HH:MM]": the calendar's + on a day or an hour
  const chans = (RS.data?.channels || []).filter((c) => c.kind !== "series");
  if (!chans.length) { toast("Make a channel first: a video added by hand goes to one of them.", { err: true }); return null; }
  let file = null;
  const res = await dialog((box, close) => {
    box.classList.add("wide");
    const pickIn = h("input", { type: "file", accept: "video/mp4,video/quicktime,video/webm,.mp4,.mov,.m4v,.webm", class: "hidden" });
    const fileName = h("span", { class: "dim" }, "Drop a video here or choose one");
    const drop = h("button", { class: "drop", type: "button", onclick: () => pickIn.click() }, icon("M12 16V4|M7 9l5-5 5 5|M4 20h16"), fileName,
      h("span", { class: "faint small" }, "MP4, MOV or WebM, 1 GB at most"));
    const chanIn = h("select", { "aria-label": "Channel" }, chans.map((c) => h("option", { value: c.slug, selected: c.slug === slug }, c.name)));
    const fmtIn = h("select", { "aria-label": "Format" });
    const fmtRow = h("label", { class: "field" }, "Format", fmtIn);
    const fillFormats = () => { const c = chans.find((x) => x.slug === chanIn.value) || chans[0];
      const fs = (c.formats || []).map((f) => f.format).filter(Boolean);
      fmtIn.replaceChildren(...fs.map((f) => h("option", { value: f }, f === "long" ? "Long (16:9)" : "Shorts (9:16)")));
      fmtRow.classList.toggle("hidden", fs.length < 2); };
    chanIn.onchange = fillFormats; fillFormats();
    const titleIn = h("input", { "aria-label": "Title", maxlength: "100", placeholder: "What the video is called on YouTube and here" });
    const capIn = h("textarea", { "aria-label": "Caption", placeholder: "Caption and hashtags. Each platform can get its own later, in the post." });
    const [atDay, atTime] = String(opts.at || "").split(" ");
    const dateIn = h("input", { type: "date", "aria-label": "Day", value: atDay || "" });
    const timeIn = h("input", { type: "time", "aria-label": "Time", value: atTime || "" });
    let when = opts.at ? "pick" : "next";
    const whenBtns = [["next", "The next free posting time"], ["pick", "A day and time I pick"], ["ready", "Keep it Ready, no time yet"]]
      .map(([k, w]) => h("button", { type: "button", class: k === when ? "on" : "", onclick: (e) => { when = k; whenBtns.forEach((b) => b.classList.toggle("on", b === e.currentTarget)); pickRow.classList.toggle("hidden", k !== "pick"); } }, w));
    const pickRow = h("div", { class: `row${when === "pick" ? "" : " hidden"}`, style: "margin-top:6px" }, dateIn, timeIn);
    const bar = h("i"); const prog = h("div", { class: "progress hidden" }, bar);
    const msg = h("span", { class: "faint small", role: "status" });
    const ok = h("button", { class: "btn primary", disabled: true }, "Add video");
    const setFile = (f) => { if (!f) return; file = f; fileName.textContent = `${f.name} · ${(f.size / 1048576).toFixed(1)} MB`; fileName.className = "";
      if (!titleIn.value) titleIn.value = f.name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").trim().slice(0, 100);
      ok.disabled = false; };
    pickIn.onchange = (e) => setFile(e.target.files[0]);
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); setFile(e.dataTransfer.files[0]); });
    ok.onclick = async () => {
      if (!titleIn.value.trim()) { titleIn.focus(); msg.textContent = "Give it a title."; return; }
      let at = when;
      if (when === "pick") { if (!dateIn.value) { dateIn.focus(); msg.textContent = "Pick a day."; return; } at = timeIn.value ? `${dateIn.value} ${timeIn.value}` : dateIn.value; }
      ok.disabled = true; prog.classList.remove("hidden"); msg.textContent = "Uploading…";
      try {
        const r = await sendVideo({ channel: chanIn.value, format: fmtRow.classList.contains("hidden") ? "" : fmtIn.value, title: titleIn.value.trim(), caption: capIn.value, when: at, name: file.name },
          file, (f) => { bar.style.width = `${Math.round(f * 100)}%`; msg.textContent = f < 1 ? `Uploading… ${Math.round(f * 100)}%` : "Checking the video…"; });
        close(r);
      } catch (e) { ok.disabled = false; prog.classList.add("hidden"); msg.textContent = e.message + (e.data?.hint ? ` · ${e.data.hint}` : ""); msg.className = "small err-text"; }
    };
    box.append(h("h3", {}, "Add a video"), h("p", {}, "A video you made yourself. It takes a posting time like any other, and you can change its caption, settings and platforms until it goes live."),
      drop, pickIn,
      h("div", { class: "fields" }, h("label", { class: "field" }, "Channel", chanIn), fmtRow),
      h("label", { class: "field" }, "Title", titleIn), h("label", { class: "field" }, "Caption", capIn),
      h("div", { class: "field" }, "When", h("div", { class: "choice" }, whenBtns), pickRow),
      prog, h("div", { class: "acts" }, msg, h("button", { class: "btn", onclick: () => close(null) }, "Cancel"), ok));
  });
  if (!res) return null;
  toast(res.post ? `Added. It posts ${res.local}.` : "Added under Ready, with no time.");
  (res.warnings || []).forEach((w, i) => setTimeout(() => toast(`Note: ${w}`), 2500 * (i + 1)));
  refresh();
  RS.openPeek(res.post ? { post: res.post } : { video: res.story });
  return res;
};
function needCardFor(anchor, v) {
  const n = (RS.data.needs || []).find((x) => x.story_id === v.id);
  if (!n) return RS.openPeek({ video: v.id });
  popCard(anchor, h("h4", {}, n.title), h("p", { class: "meta" }, n.what), h("div", { class: "acts" }, n.actions.map((a) => actionButton(a, n))));
}
function factoryLog(d) {
  const ev = d.activity || [];
  return h("div", { class: "log" }, h("h2", { class: "sub" }, "Log ", h("span", { class: "dim small" }, "Last 24 hours")),
    ev.length ? ev.slice(0, 30).map((e) => h("a", { class: "l", href: "#", onclick: (x) => { x.preventDefault(); if (e.id) RS.openPeek({ video: e.id }); } },
      h("span", { class: "w mono small" }, clock(e.at || e.when || e.finished_at || d.now)),
      h("span", {}, `${e.text || `${STAGE_WORDS[e.stage] || e.stage} ${e.status === "running" ? "working on" : e.status === "failed" ? "failed on" : "done for"} "${e.title || e.topic || ""}"`}`, e.error ? h("span", { class: "err small" }, ` · ${e.error}`) : null)))
      : h("p", { class: "dim" }, "Quiet. Nothing ran in the last day."));
}

// Needs you: one card per case, each with its fixes.
function actionButton(a, n) {
  return h("button", { class: `btn${a.primary ? " primary" : ""}`, title: a.command || "", onclick: () => doAction(a, n) }, a.label);
}
function needsTab(d) {
  const items = d.needs || [];
  if (!items.length) return h("div", { class: "empty" }, h("img", { src: "/static/rocco-cheer.png", alt: "" }), h("b", {}, "Nothing needs you."), "I'm taking five. New things show up here and on the tab.");
  const color = { Account: "red", "Post failed": "red", Review: "blue", Approve: "purple", Making: "red", Budget: "yellow", Claude: "yellow", Ideas: "orange" };
  return h("div", {}, h("p", { class: "hint" }, "Each case says what happened and gives the one fix."),
    h("div", { class: "needs" }, items.map((n) => h("div", { class: "need" },
      h("div", {}, h("h3", {}, n.title, h("span", { class: `tag ${color[n.tag] || "gray"}` }, n.tag)), h("p", {}, n.what)),
      h("div", { class: "acts" }, n.actions.map((a) => actionButton(a, n)))))));
}

// Up next: the idea queue of each line, drag to reorder.
async function upnextTab() {
  const box = h("div", {}, h("p", { class: "dim" }, "Loading the queue…"));
  const data = await api("/api/upnext").catch((e) => ({ error: e.message }));
  if (data.error) { box.replaceChildren(h("p", { class: "err" }, data.error)); return box; }
  const lines = data.lines || [];
  const pick = h("select", { "aria-label": "Line" }, lines.filter((l) => !l.series).map((l) => h("option", { value: l.channel }, l.name)));
  const input = h("input", { placeholder: "Add an idea: “why the sky on Mars is blue at sunset”", "aria-label": "New idea" });
  const add = async () => { if (!input.value.trim()) { input.focus(); toast("Type an idea in the box first."); return; } await attempt(() => post("/api/topics/add", { channel: pick.value, topic: input.value, to: 1 }), "Added. It is made next."); input.value = ""; rerender(); };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") add(); });
  const rerender = async () => { const fresh = await upnextTab(); box.replaceWith(fresh); };
  box.replaceChildren(h("div", { style: "display:contents" },
    h("div", { class: "addidea" }, input, pick, h("button", { class: "btn primary", onclick: add }, "Add"),
      h("button", { class: "btn", onclick: async () => { const r = await attempt(() => post("/api/topics/find", { channel: pick.value })); if (r) toast(r.note); } }, "Find more")),
    h("p", { class: "hint" }, "Drag ⋮⋮ to change the order. The top one is made next. A series keeps its episode order."),
    lines.map((l, li) => {
      const list = h("div", {});
      let dragged = null;
      l.ideas.forEach((t, i) => {
        const row = h("div", { class: "idea", draggable: l.series ? "false" : "true" },
          h("span", { class: "grip", "aria-hidden": "true" }, l.series ? "" : "⋮⋮"),
          h("span", {}, t.topic, i === 0 ? h("span", { class: "tag green", style: "margin-left:8px" }, "next") : null),
          h("span", { class: `tag ${t.source === "you" ? "blue" : t.source === "season" ? "purple" : "gray"}` }, t.source === "you" ? "You" : t.source === "season" ? `Season ${l.season || ""}` : "Rocco"),
          l.series ? h("span") : h("button", { class: "x", title: "Remove", "aria-label": `Remove ${t.topic}`, onclick: async () => { await attempt(() => post("/api/topics/cancel", { channel: l.channel, topic: t.topic }), "Removed."); rerender(); } }, "×"));
        if (!l.series) {
          row.addEventListener("dragstart", (e) => { dragged = i; row.classList.add("drag"); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", t.topic); });
          row.addEventListener("dragend", () => row.classList.remove("drag"));
          row.addEventListener("dragover", (e) => { e.preventDefault(); row.classList.add("over"); });
          row.addEventListener("dragleave", () => row.classList.remove("over"));
          row.addEventListener("drop", async (e) => { e.preventDefault(); row.classList.remove("over"); if (dragged === null || dragged === i) return;
            await attempt(() => post("/api/topics/move", { channel: l.channel, topic: l.ideas[dragged].topic, to: i + 1 }), "Order saved."); rerender(); });
        }
        list.append(row);
      });
      return h("div", { class: "queue" }, h("div", { class: "qh" }, h("span", { class: `cdot c${li % 8}` }), l.name,
        h("span", { class: "dim" }, l.series ? (l.left ? `season ${l.season || ""} · ${l.left} to make` : "end of season") : `${l.left} idea${l.left === 1 ? "" : "s"}${l.enabled ? "" : " · line is off"}`)),
        l.ideas.length ? list : h("div", { class: "idea" }, h("span"), h("span", { class: "dim" }, l.series ? "Nothing left this season." : "No ideas. Add one above, or Find more."), h("span"), h("span")));
    })));
  return box;
}

// Table: every video, filter and sort.
RS.table = { stage: "", channel: "", week: false, sort: "post_time", dir: -1 };
async function tableTab() {
  const box = h("div", {}, h("p", { class: "dim" }, "Loading…"));
  const t = RS.table;
  const q = new URLSearchParams();
  if (t.stage) q.set("stage", t.stage);
  if (t.channel) q.set("channel", t.channel);
  if (t.week) { const d = new Date(); d.setDate(d.getDate() - 7); q.set("since", isoDay(d)); }
  const data = await api(`/api/videos?${q}`).catch((e) => ({ error: e.message }));
  if (data.error) { box.replaceChildren(h("p", { class: "err" }, data.error)); return box; }
  const rows = (data.videos || []).slice().sort((a, b) => {
    const x = a[t.sort] ?? "", y = b[t.sort] ?? "";
    return (x > y ? 1 : x < y ? -1 : 0) * t.dir;
  });
  RS.peekList = rows.map((v) => (v.post_id ? { post: v.post_id } : { video: v.id }));
  const redo = async () => box.replaceWith(await tableTab());
  const stageSel = h("select", { class: "dd", "aria-label": "Stage", onchange: (e) => { t.stage = e.target.value; redo(); } },
    [["", "Stage: any"], ["making", "Making"], ["needs_you", "Needs you"], ["ready", "Ready"], ["scheduled", "Scheduled"], ["live", "Live"], ["stopped", "Stopped"]]
      .map(([v, w]) => h("option", { value: v, selected: t.stage === v }, w)));
  const chSel = h("select", { class: "dd", "aria-label": "Channel", onchange: (e) => { t.channel = e.target.value; redo(); } },
    h("option", { value: "" }, "Channel: all"), (RS.data.channels || []).map((c) => h("option", { value: c.slug, selected: t.channel === c.slug }, c.name)));
  const col = (k, w, cls) => h("th", { class: cls, onclick: () => { t.dir = t.sort === k ? -t.dir : -1; t.sort = k; redo(); } }, w, t.sort === k ? (t.dir < 0 ? " ↓" : " ↑") : "");
  const total = rows.reduce((a, v) => a + (v.cost || 0), 0);
  box.replaceChildren(h("div", { class: "filters" }, stageSel, chSel,
    h("button", { class: `dd${t.week ? " on" : ""}`, onclick: () => { t.week = !t.week; redo(); } }, t.week ? "This week ✓" : "This week")),
    h("div", { class: "tblwrap" }, h("table", { class: "tbl" }, h("thead", {}, h("tr", {}, col("title", "Title"), col("channel", "Channel"), col("stage", "Stage"),
      col("post_time", "Post time"), h("th", {}, "Goes to"), col("length_s", "Length", "num"), col("cost", "Cost", "num"))),
      h("tbody", {}, rows.map((v, i) => h("tr", { tabindex: "0", onclick: () => RS.openPeek(RS.peekList[i]), onkeydown: (e) => { if (e.key === "Enter") RS.openPeek(RS.peekList[i]); } },
        h("td", {}, v.title), h("td", {}, chName(v.channel)), h("td", {}, tag(v.stage)), h("td", {}, v.post_time ? when(v.post_time) : "—"),
        h("td", { class: "mono small" }, (v.goes_to || []).join(" ") || "—"), h("td", { class: "num" }, len(v.length_s)), h("td", { class: "num" }, v.cost ? money(v.cost) : "—")))))),
    h("div", { class: "tfoot" }, h("span", {}, `${rows.length} videos · click a row to open it in the side peek`), h("span", {}, `${money(total)}${t.week ? " this week" : ""}`)));
  return box;
}

// ---------- router ----------
function parseRoute() { return (location.hash.replace(/^#\/?/, "") || "floor").split("/").filter(Boolean); }
async function render() {
  RS.route = parseRoute();
  sidebar();
  const [page, a] = RS.route;
  const main = $("main");
  if (!RS.data) { main.replaceChildren(h("div", { class: "page" }, RS.error ? h("div", { class: "alert" }, `Can't reach the studio: ${RS.error}`) : h("p", { class: "dim" }, "Loading…"))); return; }
  let el;
  if (page === "calendar") el = RS.calendarPage ? await RS.calendarPage() : h("p", {}, "…");
  else if (page === "channel") el = RS.channelPage ? await RS.channelPage(a, RS.route[2]) : null;
  else if (page === "analytics") el = RS.analyticsPage ? await RS.analyticsPage() : null;
  else if (page === "settings") el = RS.settingsPage ? await RS.settingsPage(a || "general") : null;
  else if (page === "post" || page === "video") el = RS.fullPage ? await RS.fullPage(page, +a) : null;
  else el = floorPage(["lines", "needs", "upnext", "table"].includes(a) ? a : "lines");
  main.replaceChildren(el || h("div", { class: "page" }, h("p", {}, "Not found.")));
  RS.afterRender?.();
}
async function refresh() {
  try {
    const d = await api("/api/status");
    RS.data = d; RS.error = null; RS.ui = d.ui || {};
    RS.host = await api("/api/host").catch(() => null);   // the helper on this computer: is the studio still starting?
  } catch (e) { RS.error = e.message; }
  const busy = document.querySelector(".menu, .card-pop, .veil, input:focus, textarea:focus, select:focus, .dragging");
  if (!busy && RS.route?.[0] !== "calendar") await render(); else sidebar();     // the calendar reloads itself (onRefresh)
  RS.onRefresh?.();
  firstVisit();
}
let welcomed = false;
async function firstVisit() {
  if (welcomed || !RS.data || RS.ui.first_visit_done) return;
  welcomed = true;
  await dialog((box, close) => box.append(
    h("div", { style: "text-align:center" }, h("img", { src: "/static/rocco-wave.png", alt: "", style: "width:96px;height:96px" })),
    h("h3", { style: "text-align:center" }, "Welcome to your studio"),
    h("p", {}, "The Factory floor shows every video on its way, from idea to posted. The Publishing calendar shows when each one goes out, and you can move them there."),
    h("p", {}, "When something needs you, it shows under Needs you with the one thing to do. Everything here is also a ./studio.sh command."),
    h("div", { class: "acts" }, h("button", { class: "btn primary", autofocus: true, onclick: () => close(true) }, "Show me the floor"))));
  await post("/api/ui", { key: "first_visit_done", value: true }).catch(() => {});
  RS.ui.first_visit_done = true;
}

window.addEventListener("hashchange", () => { closePops(); render(); track("view", { path: parseRoute()[0] || "floor" }); });
document.addEventListener("DOMContentLoaded", async () => {
  await hello().catch(() => {});
  await refresh();
  RS.timers.refresh = setInterval(refresh, REFRESH_MS);
});
Object.assign(RS, { h, icon, topbarFor: topbar, api, post, run, attempt, toast, dialog, confirmBox, promptBox, menu, popCard, closePops, refresh, render, money, when, clock, len, tag, chName, chColor, isoDay, parseDay, dayName, pad, doAction, actionButton, stopVideo, setPlanLimit, planText, setBudget, lineOn, PLAT_NAME, STAGE_WORDS, showCommand });
