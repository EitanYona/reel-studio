// Reel Studio dashboard: the factory floor. Each channel is a production line (a row); the stages are
// stations (columns); every video sits at the station it is at now. Read-only: it only GETs
// /api/status, /api/videos/<id> and /media. All text goes in through textContent (h() below), never
// innerHTML; styles go through the CSSOM.
"use strict";

const REFRESH_MS = 5000;
const DEFAULT_STAGES = ["script", "review", "voice", "render", "publish"];
const STAGE_WORDS = { script: "Script", review: "Review", voice: "Voice", render: "Render", publish: "Publish" };
const KIND_WORDS = {
  parked: "Parked", failed: "Failed", post_failed: "Post failed", post_missing: "Post missing in Postiz",
  post_late: "Post is late", stalled: "Queue stalled", topics_low: "Running out of topics", topics_out: "Out of topics",
};
const PLAT_WORDS = { published: "posted", queued: "queued", failed: "failed", missing: "missing", unknown: "unknown", draft: "draft" };
const BUCKET = { production: ["In production", "var(--prod)"], ready: ["Ready", "var(--ready)"], scheduled: ["Scheduled", "var(--sched)"],
  live: ["Posted", "var(--live)"], attention: ["Needs you", "var(--bad)"] };

const state = { data: null, video: null, error: null, lastOk: null, sel: null, ch: null };

// ---------- tiny DOM helper ----------
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style") el.style.cssText = v;   // CSSOM: allowed by the page's CSP, a style attribute is not
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const $ = (id) => document.getElementById(id);
const go = (hash) => { if (location.hash === hash) route(); else location.hash = hash; };

// ---------- time and money ----------
const pad = (n) => String(n).padStart(2, "0");
function clock(iso) { const d = new Date(iso); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; }
function when(iso, now = Date.now()) {
  const d = new Date(iso), t = new Date(now);
  const days = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - new Date(t.getFullYear(), t.getMonth(), t.getDate())) / 864e5);
  const day = days === 0 ? "today" : days === 1 ? "tomorrow" : days === -1 ? "yesterday" : d.toLocaleDateString(undefined, { weekday: "short", day: "numeric" });
  return `${day} ${clock(iso)}`;
}
function ago(iso, now = Date.now()) {
  const m = Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000));
  return m < 1 ? "just now" : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60 ? (m % 60) + " min" : ""}`.trim();
}
const money = (x) => `$${(+x || 0).toFixed(2)}`;
function secs(n) { if (n == null) return ""; return n < 60 ? `${n} s` : `${Math.floor(n / 60)} min ${n % 60 ? (n % 60) + " s" : ""}`.trim(); }
function chColor(slug) {
  let x = 0; for (const c of slug) x = (x * 31 + c.charCodeAt(0)) % 360;
  return { a: `hsl(${x} 62% 50%)`, b: `hsl(${(x + 40) % 360} 58% 18%)` };
}

// ---------- shaping: where each video is ----------
function placed(d) {
  // every video once, at the station it is at; a failed post marks the video, it does not move it
  const map = new Map();
  const put = (v, at) => { if (v.id && !map.has(v.id)) map.set(v.id, { ...v, at, issue: null }); };
  d.production.forEach((v) => put(v, v.stage || "script"));
  d.ready.forEach((v) => put(v, "ready"));
  d.scheduled.forEach((v) => put(v, "sched"));
  d.live.forEach((v) => put(v, "live"));
  d.attention.forEach((a) => {
    if (!a.id) return;
    if (map.has(a.id)) map.get(a.id).issue = a;
    else map.set(a.id, { ...a, at: a.stage || "script", issue: a });
  });
  return [...map.values()];
}
function stationList(d) {
  const seen = [];
  for (const c of d.channels) for (const s of c.stages || []) if (!seen.includes(s)) seen.push(s);
  for (const v of d.production) for (const s of v.stages || []) if (!seen.includes(s)) seen.push(s);
  const stages = seen.length ? seen : DEFAULT_STAGES;
  return [
    { key: "next", label: "Up next", color: "var(--mute)" },
    ...stages.map((s) => ({ key: s, label: STAGE_WORDS[s] || s, color: "var(--prod)", work: true })),
    { key: "ready", label: "Ready", color: "var(--ready)" },
    { key: "sched", label: "Scheduled", color: "var(--sched)" },
    { key: "live", label: "Posted · 24 h", color: "var(--live)" },
  ];
}
const running = (v) => v.job && v.job.status === "running";
function pace(c) {
  const f = c.formats || [];
  return { made: f.reduce((a, x) => a + (x.made_today || 0), 0), per: f.reduce((a, x) => a + (+x.per_day || 0), 0),
    slots: [...new Set(f.flatMap((x) => x.slots || []))], plats: [...new Set(f.flatMap((x) => x.platforms || []))] };
}

// ---------- top bar ----------
function topBar(d) {
  const on = d.channels.filter((c) => c.enabled);
  const auto = $("auto");
  auto.className = `auto ${on.length ? "on" : ""}`;
  auto.textContent = on.length ? `Autopilot on · ${on.length} of ${d.channels.length} line${d.channels.length === 1 ? "" : "s"} on` : "Autopilot off · every line is off";
  $("svc").replaceChildren(...d.services.map((s) => h("span", { class: `sv ${s.state}`, title: `${s.name}: ${s.note}` }, s.name)));
  const b = d.spend.budget;
  $("spend").replaceChildren("Spend today ", h("b", { class: "mono" }, money(d.spend.today)), b ? ` of ${money(b)}` : "",
    b ? h("span", { class: "meter" }, h("i", { style: `width:${Math.min(100, d.spend.today / b * 100)}%` })) : null);
}

// ---------- the floor ----------
function thumb(v) {
  const col = chColor(v.channel);
  return h("span", { class: "thumb", style: `background:linear-gradient(160deg,${col.a},${col.b})` },
    v.cover ? h("img", { src: v.cover, alt: "", loading: "lazy" }) : null);
}
function card(v) {
  const run = running(v);
  let meta;
  if (v.issue) meta = h("span", { class: "why" }, `${KIND_WORDS[v.issue.kind] || "Needs you"}${v.issue.platform ? " · " + v.issue.platform : ""}`);
  else if (v.at === "ready") meta = v.slot_at ? `takes ${when(v.slot_at)}` : (v.waiting || "waiting for a slot");
  else if (v.at === "sched") meta = `goes out ${when(v.slot_at)}`;
  else if (v.at === "live") meta = `posted ${when(v.slot_at)}`;
  else if (run) meta = `working · ${ago(v.job.since)}`;
  else meta = v.job && v.job.status === "retrying" ? "retrying" : v.job && v.job.status === "waiting" ? "waiting" : "queued";
  return h("button", { class: `card ${v.issue ? "bad" : ""} ${run ? "run" : ""} ${state.sel === v.id ? "on" : ""}`, title: v.title, onclick: () => go(`#/video/${v.id}`) },
    thumb(v),
    h("span", { class: "cb" }, h("span", { class: "ct" }, v.episode ? `Ep ${v.episode} · ${v.title}` : v.title), h("span", { class: "cm" }, meta)),
    run ? h("span", { class: "belt", "aria-hidden": "true" }) : null);
}
function nextCell(d, c) {
  if (!c.enabled) return h("div", { class: "nx off" }, h("b", {}, "Line stopped"), h("span", { class: "dim" }, "Turn it on with"), h("code", {}, `./studio.sh channel on ${c.slug}`));
  if (c.season) {
    const nx = c.season.episodes.find((e) => e.state === "todo");
    return h("div", { class: "nx" }, h("b", {}, nx ? `Ep ${nx.n}` : "Season done"), h("span", {}, nx ? nx.title : `Season ${c.season.n} is all made`),
      h("span", { class: "dim" }, `Season ${c.season.n} · ${c.season.posted}/${c.season.total} posted`));
  }
  const g = (d.upnext || []).filter((x) => x.channel === c.slug);
  const first = g.flatMap((x) => x.topics)[0];
  const left = g.reduce((a, x) => a + x.left, 0);
  return h("div", { class: `nx ${left < 3 ? "low" : ""}` }, h("b", {}, `${left} topic${left === 1 ? "" : "s"}`), first ? h("span", {}, first) : null,
    g[0] ? h("span", { class: "dim" }, g[0].why) : null);
}
function floor(d) {
  const st = stationList(d), all = placed(d);
  const lines = state.ch ? d.channels.filter((c) => c.slug === state.ch) : d.channels;
  const grid = h("div", { class: "grid", style: `grid-template-columns:144px repeat(${st.length}, minmax(86px, 1fr))` });
  // station headers
  grid.append(h("div", { class: "corner" }, h("span", {}, "Line"), h("span", { class: "dim" }, "station →")));
  st.forEach((s, i) => {
    const here = all.filter((v) => v.at === s.key && lines.some((c) => c.slug === v.channel));
    const busy = here.some(running);
    const n = s.key === "next" ? lines.reduce((a, c) => a + (c.topics_left || 0), 0) : here.length;
    grid.append(h("div", { class: `stn ${busy ? "busy" : ""}`, style: `--k:${s.color}` },
      h("span", { class: "sn" }, h("span", { class: "idx mono" }, String(i).padStart(2, "0")), s.label),
      h("b", { class: "mono" }, String(n)),
      h("span", { class: "sl" }, s.key === "next" ? "topics waiting" : busy ? "working now" : s.work ? "idle" : ""),
      i < st.length - 1 ? h("span", { class: "arrow", "aria-hidden": "true" }) : null));
  });
  // one row per channel
  for (const c of lines) {
    const p = pace(c), col = chColor(c.slug);
    const mine = all.filter((v) => v.channel === c.slug);
    const ls = lineState(d, c, mine);
    grid.append(h("button", { class: `line ${c.enabled ? "" : "stopped"} ${state.ch === c.slug ? "on" : ""}`, onclick: () => go(state.ch === c.slug ? "#/" : `#/channel/${c.slug}`) },
      h("span", { class: "lh" }, h("span", { class: "sw", style: `background:linear-gradient(140deg,${col.a},${col.b})` }, c.name[0]),
        h("span", { class: "ln" }, h("b", {}, c.name), h("span", { class: `lamp ${ls.cls}` }, ls.text))),
      ls.why ? h("span", { class: "lwhy" }, ls.why) : null,
      h("span", { class: "pace" }, h("span", { class: "dim" }, "Today"), h("b", { class: "mono" }, `${p.made}/${p.per || "–"}`),
        h("span", { class: "bar" }, h("i", { style: `width:${p.per ? Math.min(100, p.made / p.per * 100) : 0}%` }))),
      h("span", { class: "dim small" }, [c.kind === "series" ? "Series" : null, p.slots.length ? `slots ${p.slots.join(", ")}` : null].filter(Boolean).join(" · "))));
    st.forEach((s) => {
      const here = mine.filter((v) => v.at === s.key);
      grid.append(h("div", { class: `cell ${c.enabled ? "" : "stopped"} ${s.work && here.some(running) ? "hot" : ""}` },
        s.key === "next" ? nextCell(d, c) : here.length ? here.map(card) : h("span", { class: "none" }, "·")));
    });
  }
  const totals = { work: all.filter((v) => !["ready", "sched", "live"].includes(v.at) && !v.issue).length, run: all.filter(running).length,
    issues: all.filter((v) => v.issue).length + d.attention.filter((a) => !a.id).length };
  const c = state.ch ? d.channels.find((x) => x.slug === state.ch) : null;
  const says = roccoSays(d, lines, all, totals);
  $("floor").replaceChildren(
    h("div", { class: "fhead" },
      h("div", { class: "hello" },
        h("img", { class: `pose ${says.pose}`, src: `/static/rocco-${says.pose}.png`, alt: "" }),
        h("div", { class: "say" },
          h("span", { class: "who" }, "Rocco"),
          h("h1", {}, c ? c.name : "Factory floor"),
          h("p", {}, says.text),
          c ? h("button", { class: "chip", onclick: () => go("#/") }, "Show every channel") : null)),
      h("div", { class: "kpis" },
        kpi("On the line", totals.work, `${totals.run} working now`, "var(--prod)"),
        kpi("Ready to go out", all.filter((v) => v.at === "ready").length, "waiting for a slot", "var(--ready)"),
        kpi("Scheduled", all.filter((v) => v.at === "sched").length, nextPost(all), "var(--sched)"),
        kpi("Needs you", totals.issues, totals.issues ? "see the red cards" : "all clear", "var(--bad)"))),
    ...[issuesBox(d)].filter(Boolean),
    h("div", { class: "gridwrap" }, grid));
}
// what Rocco says above the floor: one or two plain sentences, and a pose that matches
function roccoSays(d, lines, all, totals) {
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const mine = all.filter((v) => lines.some((c) => c.slug === v.channel));
  const run = mine.filter(running);
  const off = lines.filter((c) => !c.enabled).map((c) => c.name);
  const ready = mine.filter((v) => v.at === "ready").length, sched = mine.filter((v) => v.at === "sched").length;
  const parts = [];
  let pose = "wave";
  if (totals.issues) { parts.push(`${plural(totals.issues, "thing needs", "things need")} you: see the red cards.`); pose = "read"; }
  if (run.length) {
    const names = [...new Set(run.map((v) => `${(STAGE_WORDS[v.at] || v.at).toLowerCase()} for ${(d.channels.find((c) => c.slug === v.channel) || {}).name || v.channel}`))];
    parts.push(`I'm working on the ${names.join(", the ")} now.`);
    if (pose === "wave") pose = "think";
  } else parts.push("Nothing is being made this minute.");
  if (ready || sched) {
    parts.push([ready ? `${plural(ready, "video is", "videos are")} ready and waiting for a slot` : null,
      sched ? `${plural(sched, "is", "are")} scheduled` : null].filter(Boolean).join(", and ") + ".");
    if (pose === "wave") pose = "cheer";
  }
  if (off.length) parts.push(`${off.join(" and ")} ${off.length === 1 ? "is" : "are"} off.`);
  return { text: parts.join(" "), pose };
}
// what the line is doing right now: off, working (a job runs), queued (a video waits for a worker) or idle (and why)
function lineState(d, c, mine) {
  if (!c.enabled) return { cls: "", text: "Off", why: null };
  const run = mine.filter(running);
  if (run.length) return { cls: "on", text: `Working · ${[...new Set(run.map((v) => STAGE_WORDS[v.at] || v.at))].join(", ")}`, why: null };
  const made = mine.filter((v) => !["ready", "sched", "live"].includes(v.at) && !v.issue);
  if (made.length) return { cls: "wait", text: "Queued", why: made[0].job && made[0].job.reason ? made[0].job.reason : "waiting for a free worker" };
  const g = (d.upnext || []).find((x) => x.channel === c.slug);
  return { cls: "idle", text: "Idle", why: g ? g.why : c.season ? "waiting for the next episode to start" : null };
}
function kpi(label, n, sub, k) { return h("div", { class: "kpi", style: `--k:${k}` }, h("span", { class: "kl" }, label), h("b", { class: "mono" }, String(n)), h("span", { class: "dim" }, sub)); }
function nextPost(all) {
  const n = all.filter((v) => v.at === "sched" && v.slot_at).sort((a, b) => a.slot_at.localeCompare(b.slot_at))[0];
  return n ? `next ${when(n.slot_at)}` : "nothing booked";
}
function issuesBox(d) {
  const general = d.attention.filter((a) => !a.id && (!state.ch || !a.channel || a.channel === state.ch));
  if (!general.length) return null;
  return h("div", { class: "issues" }, general.map((a) => h("div", { class: "issue" }, h("b", {}, a.title), h("span", {}, a.reason))));
}

// ---------- factory log ----------
function factoryLog(d) {
  const list = (d.activity || []).filter((a) => !state.ch || a.channel === state.ch);
  $("log").replaceChildren(h("div", { class: "lhd" }, h("b", {}, "Factory log"), h("span", { class: "dim" }, "last 24 h")),
    list.length ? h("ol", { class: "log" }, list.map((a) => h("li", { class: a.status },
      h("span", { class: "lt mono" }, clock(a.at)),
      h("button", { class: "lb", onclick: () => go(`#/video/${a.id}`) },
        h("span", {}, h("b", {}, STAGE_WORDS[a.stage] || a.stage), " ",
          a.status === "running" ? "started" : a.status === "failed" ? `failed${a.attempt > 1 ? ` (try ${a.attempt})` : ""}` : `done${a.seconds ? ` in ${secs(a.seconds)}` : ""}`),
        h("span", { class: "dim" }, `${a.title} · ${a.channel_name}`),
        a.error ? h("span", { class: "err" }, a.error) : null))))
      : h("p", { class: "dim pad calm" }, h("img", { src: "/static/rocco-head.png", alt: "" }), "All quiet: nothing happened in the last 24 hours."));
}

// ---------- one video: side drawer ----------
function drawer() {
  const el = $("drawer");
  if (!state.sel) { el.hidden = true; el.replaceChildren(); delete el.dataset.key; return; }
  el.hidden = false;
  const v = state.video;
  if (!v) { if (!el.dataset.key) el.replaceChildren(h("div", { class: "dpad dim" }, "Loading…")); return; }
  const key = `${v.id}|${v.video}|${v.cover}`;
  const media = el.querySelector(".dmedia");
  const body = videoBody(v);
  if (el.dataset.key === key && media) { el.querySelector(".dbody").replaceWith(body); return; }   // keep the player playing
  el.dataset.key = key;
  const col = chColor(v.channel), wide = v.format === "long";
  el.replaceChildren(
    h("div", { class: "dhead" }, h("span", { class: "pill", style: `--k:${(BUCKET[v.bucket] || BUCKET.production)[1]}` }, (BUCKET[v.bucket] || [v.bucket])[0]),
      h("span", { class: "dim" }, v.channel_name), h("button", { class: "x", onclick: () => go(state.ch ? `#/channel/${state.ch}` : "#/"), "aria-label": "Close" }, "✕")),
    h("div", { class: `dmedia ${wide ? "wide" : ""}`, style: `background:linear-gradient(160deg,${col.a},${col.b})` },
      v.video ? h("video", { src: v.video, poster: v.cover || null, controls: true, preload: "metadata", playsinline: true })
        : v.cover ? h("img", { src: v.cover, alt: "" }) : h("span", { class: "notyet" }, v.bucket === "production" ? "Not rendered yet" : "No video file")),
    body);
}
function sec(title, ...kids) { return h("div", { class: "sec" }, h("h4", {}, title), ...kids); }
function videoBody(v) {
  const issue = v.bucket === "attention" ? (v.note || (v.platforms || []).find((p) => p.error)?.error || "Stopped") : null;
  return h("div", { class: "dbody" },
    h("h2", {}, v.title),
    v.title !== v.topic ? h("p", { class: "dim" }, `Topic: ${v.topic}`) : null,
    issue ? h("div", { class: "alert" }, issue) : null,
    sec("Stations", h("ol", { class: "steps" }, (v.steps || []).map((s) => h("li", { class: s.state === "current" ? (v.status === "active" ? "cur" : "stop") : s.state },
      h("span", { class: "dot" }), h("span", { class: "sname" }, STAGE_WORDS[s.stage] || s.stage),
      h("span", { class: "dim" }, s.state === "done" ? (s.at ? clock(s.at) : "done") : s.state === "current" ? (v.status === "active" ? "here now" : "stopped here") : ""),
      h("span", { class: "mono dim" }, s.cost ? money(s.cost) : ""))))),
    sec("Details", h("div", { class: "kv" }, [["Channel", v.channel_name], v.episode ? ["Episode", String(v.episode)] : null,
      v.slot_at ? ["Slot", when(v.slot_at)] : null, v.seconds ? ["Length", `${Math.round(v.seconds)} s`] : null, ["AI cost", money(v.cost)]]
      .filter(Boolean).map(([k, x]) => [h("span", {}, k), h("span", {}, x)]))),
    (v.platforms || []).length ? sec("Platforms", h("div", { class: "pills" }, v.platforms.map((p) => h("span", { class: `pf ${p.state === "published" ? "ok" : ["failed", "missing"].includes(p.state) ? "bad" : ""}`, title: p.error || "" },
      p.url ? h("a", { href: p.url, target: "_blank", rel: "noopener noreferrer" }, `${p.name} ${PLAT_WORDS[p.state] || p.state}`) : `${p.name} ${PLAT_WORDS[p.state] || p.state}`)))) : null,
    h("div", { class: "dl" }, v.video ? h("a", { class: "btn", href: `${v.video}?download=1`, download: true }, "Download video") : null,
      v.cover ? h("a", { class: "btn", href: `${v.cover}?download=1`, download: true }, "Cover") : null),
    v.caption ? sec("Caption", h("p", { class: "cap" }, v.caption)) : null);
}

// ---------- render, fetch, tick ----------
function route() {
  const v = location.hash.match(/^#\/video\/(\d+)$/), c = location.hash.match(/^#\/channel\/([\w-]+)$/);
  const sel = v ? +v[1] : null;
  if (sel !== state.sel) state.video = null;
  state.sel = sel;
  if (c) state.ch = c[1]; else if (!v) state.ch = null;
  render(); load();
}
function render() {
  const d = state.data;
  if (d) { topBar(d); floor(d); factoryLog(d); }
  drawer();
}
function pulse() {
  $("pulse").classList.toggle("off", !!state.error);
  $("pulse-text").textContent = state.error ? "Not updating" : "Live";
  const banner = $("banner");
  banner.hidden = !state.error;
  banner.textContent = state.error ? `Can't load the status (${state.error}). Showing the last data${state.lastOk ? " from " + clock(new Date(state.lastOk).toISOString()) : ""}. Retrying…` : "";
}
let loading = false;
async function load() {
  if (loading) return;
  loading = true;
  try {
    const get = async (url) => {
      const res = await fetch(url, { cache: "no-store" });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.error ? `${res.status}: ${body.error}` : `HTTP ${res.status}`);
      return body;
    };
    const sel = state.sel;
    const [data, video] = await Promise.all([get("/api/status"), sel ? get(`/api/videos/${sel}`).catch(() => null) : null]);
    state.data = data;
    if (sel && sel === state.sel) state.video = video;
    state.error = null; state.lastOk = Date.now();
  } catch (e) {
    state.error = e.message || String(e);
  } finally { loading = false; }
  render(); pulse();
}
function tick() {
  const now = new Date();
  $("clock").textContent = `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
}

document.addEventListener("DOMContentLoaded", () => {
  window.addEventListener("hashchange", route);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && state.sel) go(state.ch ? `#/channel/${state.ch}` : "#/"); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
  route();
  setInterval(() => { if (!document.hidden) load(); }, REFRESH_MS);
  setInterval(tick, 1000); tick();
});
