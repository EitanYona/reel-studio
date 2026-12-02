// Reel Studio status dashboard. Read-only: it only GETs /api/status, /api/videos/<id> and /media.
// All text goes in through textContent (h() below), never innerHTML.
"use strict";

const REFRESH_MS = 5000;
const STAGE_WORDS = { script: "Writing", review: "Review", voice: "Voice", render: "Rendering", publish: "Publishing" };
const BUCKET_WORDS = { production: "In production", ready: "Ready", scheduled: "Scheduled", live: "Live", attention: "Needs attention" };
const KIND_WORDS = {
  parked: "Parked", failed: "Failed", post_failed: "post failed", post_missing: "post missing in Postiz",
  post_late: "still queued", stalled: "Queue stalled", topics_low: "Running out of topics", topics_out: "Out of topics",
};

const state = { data: null, video: null, error: null, q: "", channel: "", lastOk: null, timer: null };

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
const svg = (inner, size = 15) => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("width", size); s.setAttribute("height", size); s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor"); s.setAttribute("stroke-width", "2");
  s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round"); s.setAttribute("aria-hidden", "true");
  for (const d of inner) { const p = document.createElementNS("http://www.w3.org/2000/svg", "path"); p.setAttribute("d", d); s.append(p); }
  return s;
};
const ICON = {
  warn: ["M12 3l9.5 17h-19z", "M12 10v4", "M12 17.5v.01"],
  back: ["M15 18l-6-6 6-6"],
  down: ["M12 4v11m0 0l-4-4m4 4l4-4M5 20h14"],
};

// ---------- time ----------
const minute = 60000;
function rel(iso, now = Date.now()) {
  const ms = new Date(iso).getTime() - now;
  const future = ms >= 0;
  let m = Math.round(Math.abs(ms) / minute);
  if (m < 1) return future ? "now" : "just now";
  let s;
  if (m < 60) s = `${m} min`;
  else if (m < 60 * 24) { const hh = Math.floor(m / 60), mm = m % 60; s = mm ? `${hh} h ${mm} min` : `${hh} h`; }
  else { const d = Math.round(m / 1440); s = d === 1 ? "1 day" : `${d} days`; }
  return future ? `in ${s}` : `${s} ago`;
}
function clock(iso) {
  const d = new Date(iso), now = new Date();
  const t = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  const sameDay = d.toDateString() === now.toDateString();
  if (sameDay) return t;
  const tomorrow = new Date(now); tomorrow.setDate(now.getDate() + 1);
  const yesterday = new Date(now); yesterday.setDate(now.getDate() - 1);
  if (d.toDateString() === tomorrow.toDateString()) return `Tomorrow ${t}`;
  if (d.toDateString() === yesterday.toDateString()) return `Yesterday ${t}`;
  return `${d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })} ${t}`;
}
function countdown(iso, now = Date.now()) {
  let s = Math.max(0, Math.round((new Date(iso).getTime() - now) / 1000));
  const hh = Math.floor(s / 3600); s -= hh * 3600;
  const mm = Math.floor(s / 60); s -= mm * 60;
  const pad = (n) => String(n).padStart(2, "0");
  return hh ? `${hh}:${pad(mm)}:${pad(s)}` : `${pad(mm)}:${pad(s)}`;
}
const money = (n) => `$${(n || 0).toFixed(2)}`;

// ---------- pieces ----------
function artClass(seed) {
  let x = 0;
  for (const c of String(seed)) x = (x * 31 + c.charCodeAt(0)) >>> 0;
  return `art-${x % 7}`;
}
function cover(v, small) {
  const kids = [];
  if (v.cover) kids.push(h("img", { src: v.cover, alt: "", loading: "lazy" }));
  if (v.episode) kids.push(h("span", { class: "ep" }, `E${v.episode}`));
  return h("div", { class: `cover${small ? " s" : ""} ${v.cover ? "" : artClass(v.channel + ":" + (v.topic || v.title || ""))}` }, kids);
}
function plats(list) {
  return h("div", { class: "plats" }, (list || []).map((p) =>
    h("span", { class: `plat p-${p.state}`, title: `${p.name}: ${p.state}${p.error ? " · " + p.error : ""}` }, p.label)));
}
function channelLine(v) {
  return h("span", { class: "ch" }, v.channel_name + (v.format && v.format !== "shorts" ? ` · ${v.format}` : ""));
}
function link(v, cls, kids) { return h("a", { href: `#/video/${v.id}`, class: cls }, kids); }

function jobText(v) {
  const j = v.job || {}, stage = STAGE_WORDS[v.stage] || v.stage || "Next step";
  if (j.status === "running") return { text: `${stage} · ${rel(j.since).replace(" ago", "")}`, tone: "now" };
  if (j.status === "waiting") return { text: `Waiting: ${j.reason}${j.run_after ? " · " + rel(j.run_after) : ""}`, tone: "wait" };
  if (j.status === "retrying") return { text: `${stage} · retry ${j.attempt} of ${j.max_attempts} ${rel(j.run_after)}`, tone: "wait" };
  if (j.status === "queued") return { text: `${stage} · queued`, tone: "now" };
  return { text: `${stage} · next check`, tone: "now" };
}
function segs(v, tone) {
  const n = Math.max(1, (v.stages || []).length);
  return h("div", { class: "seg", "aria-hidden": "true" }, Array.from({ length: n }, (_, i) =>
    h("span", { class: i < v.stage_index ? "done" : i === v.stage_index ? tone : "" })));
}

// ---------- filters ----------
function matches(v) {
  if (state.channel && v.channel !== state.channel) return false;
  if (!state.q) return true;
  const hay = `${v.title || ""} ${v.topic || ""} ${v.channel_name || ""}`.toLowerCase();
  return hay.includes(state.q);
}

// ---------- overview ----------
function column(name, color, items, render, emptyText) {
  return h("div", { class: "col" },
    h("div", { class: "colhead" }, h("span", { class: "dot", style: `background:${color}` }), name, h("span", { class: "count" }, items.length)),
    items.length ? items.map(render) : h("div", { class: "empty" }, emptyText));
}

function overview(d) {
  const now = Date.now();
  const prod = d.production.filter(matches), ready = d.ready.filter(matches);
  const sched = d.scheduled.filter(matches), live = d.live.filter(matches);
  const att = d.attention.filter((a) => !state.channel || !a.channel || a.channel === state.channel)
    .filter((a) => !state.q || matches(a));
  const up = d.upnext.filter((g) => !state.channel || g.channel === state.channel);
  const upCount = up.reduce((n, g) => n + g.left, 0);
  const next = sched.find((v) => new Date(v.slot_at).getTime() > now) || null;
  const date = new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
  const chCount = state.channel ? 1 : d.channels.length;

  const svcBad = d.services.filter((s) => s.state !== "ok");
  const budget = d.spend.budget;
  const pct = budget ? Math.min(100, (d.spend.today / budget) * 100) : 0;

  return [
    h("div", { class: "pagehead" },
      h("div", { class: "stack" }, h("span", { class: "eyebrow" }, date),
        h("h1", {}, `Today across ${chCount} channel${chCount === 1 ? "" : "s"}`)),
      h("span", { class: "muted", style: "font-size:13px" }, "View only")),

    h("section", { class: "tiles", "aria-label": "Summary" },
      next
        ? link(next, "tile row", [cover(next),
            h("div", { class: "stack", style: "gap:4px;min-width:0" },
              h("span", { class: "eyebrow" }, "Next to go live"),
              h("span", { class: "big", style: "color:var(--sched)", "data-rel": next.slot_at }, rel(next.slot_at).replace("in ", "")),
              h("span", { style: "font-size:13px;color:var(--text-2);line-height:1.35" }, `${clock(next.slot_at)} · ${next.title}`))])
        : h("div", { class: "tile" }, h("span", { class: "eyebrow" }, "Next to go live"),
            h("span", { class: "headline" }, "Nothing scheduled"),
            h("span", { class: "muted", style: "font-size:13px" }, ready.length ? `${ready.length} ready, waiting for a slot` : "Finished videos show up here")),
      h("div", { class: "tile" }, h("span", { class: "eyebrow" }, "Now"),
        h("div", { class: "nums" },
          h("div", {}, h("span", { class: "big" }, live.length), h("small", {}, "live, last 24 h")),
          h("div", {}, h("span", { class: "big" }, sched.length), h("small", {}, "scheduled")),
          h("div", {}, h("span", { class: "big" }, prod.length), h("small", {}, "in production")))),
      h("div", { class: "tile" }, h("span", { class: "eyebrow" }, "AI spend today"),
        h("div", { style: "display:flex;align-items:baseline;gap:6px" },
          h("span", { class: "big" }, money(d.spend.today)),
          budget ? h("span", { class: "mono muted", style: "font-size:14px" }, `/ ${money(budget)}`) : h("span", { class: "muted", style: "font-size:13px" }, "no daily limit")),
        budget ? h("div", { class: `bar${pct >= 100 ? " over" : ""}` }, h("span", { style: `width:${pct.toFixed(1)}%` })) : null),
      h("div", { class: "tile" }, h("span", { class: "eyebrow" }, "System"),
        h("span", { class: "headline" },
          h("span", { class: "dot", style: `width:9px;height:9px;background:${svcBad.length ? "var(--warn)" : "var(--live)"}` }),
          svcBad.length ? `${svcBad.length} need${svcBad.length === 1 ? "s" : ""} a look` : "All services running"),
        h("div", { class: "svc" }, d.services.map((s) =>
          h("span", { title: s.note }, h("span", { class: "dot", style: `background:${s.state === "ok" ? "var(--live)" : "var(--warn)"}` }), `${s.name} · ${s.note}`))))),

    att.length ? h("section", { class: "attention", "aria-label": "Needs attention" },
      h("div", { class: "head" }, h("span", { style: "color:#fb8a6b;display:flex" }, svg(ICON.warn, 18)),
        h("h2", {}, "Needs attention"), h("span", { class: "count", style: "margin-left:0;background:rgba(251,113,79,0.15);color:var(--warn-soft)" }, att.length)),
      h("div", { class: "alist" }, att.map(alertCard))) : null,

    h("section", { class: "board", "aria-label": "Videos by status" },
      column("Up next", "var(--next)", up, topicGroup, "No topic lists yet"),
      column("In production", "var(--prod)", prod, prodCard, "Nothing in production"),
      column("Ready", "var(--ready)", ready, readyCard, "No finished videos waiting"),
      column("Scheduled", "var(--sched)", sched, schedCard, "Nothing scheduled"),
      column("Live · last 24 h", "var(--live)", live, liveCard, "Nothing went live in the last 24 hours")),

    d.postiz.enabled ? h("div", { class: "legend" },
      h("span", {}, h("span", { class: "plat p-published" }, "IG"), "published"),
      h("span", {}, h("span", { class: "plat p-queued" }, "IG"), "queued in Postiz"),
      h("span", {}, h("span", { class: "plat p-failed" }, "IG"), "failed"),
      h("span", {}, h("span", { class: "plat p-unknown" }, "IG"), "Postiz status unavailable")) : null,
  ];
}

function topicGroup(g) {
  return h("div", { class: "topicgroup" },
    h("div", { class: "top-row" }, h("span", { class: "ch" }, g.channel_name + (g.format ? ` · ${g.format}` : "")),
      h("span", { class: `left${g.enabled && g.days_left < 2 ? " low" : ""}` },
        g.left ? `${g.left} left${g.days_left < 2 ? ` · about ${g.days_left} day${g.days_left === 1 ? "" : "s"}` : ""}` : "none left")),
    h("span", { class: "why" }, g.why),
    g.topics.length ? h("ol", { class: "topics" }, g.topics.map((t, i) =>
      h("li", {}, h("span", { class: "n" }, String(i + 1).padStart(2, "0")), t))) : null,
    g.left > g.topics.length ? h("span", { class: "more" }, `+ ${g.left - g.topics.length} more`) : null);
}
function prodCard(v) {
  const s = jobText(v);
  return link(v, "vcard", [cover(v), h("div", { class: "vbody" }, channelLine(v), h("span", { class: "vt" }, v.title),
    segs(v, s.tone), h("span", { class: "state", style: s.tone === "wait" ? "color:var(--sched-soft)" : "color:var(--prod-soft)", "data-job": v.id }, s.text))]);
}
function readyCard(v) {
  return link(v, "vcard", [cover(v), h("div", { class: "vbody" }, channelLine(v), h("span", { class: "vt" }, v.title),
    h("span", { class: "state", style: "margin-top:auto" }, v.waiting),
    h("span", { class: "muted", style: "font-size:12px" }, `Finished ${clock(v.finished)}`))]);
}
function schedCard(v) {
  const soon = new Date(v.slot_at).getTime() - Date.now() < 60 * minute;
  return link(v, "vcard", [cover(v), h("div", { class: "vbody" },
    h("div", { class: "when" }, h("span", { class: "t mono" }, clock(v.slot_at)),
      h("span", { class: `rel${soon ? " soon" : ""}`, "data-rel": v.slot_at }, rel(v.slot_at))),
    h("span", { class: "vt" }, v.title), channelLine(v), plats(v.platforms))]);
}
function liveCard(v) {
  return link(v, "vcard", [cover(v), h("div", { class: "vbody" },
    h("span", { class: "mono muted", style: "font-size:13px" }, clock(v.slot_at)),
    h("span", { class: "vt" }, v.title), channelLine(v), plats(v.platforms))]);
}
function alertCard(a) {
  const kind = a.platform ? `${a.platform} ${KIND_WORDS[a.kind] || a.kind}` : (KIND_WORDS[a.kind] || a.kind);
  const body = h("div", { class: "vbody" },
    h("div", { style: "display:flex;align-items:center;gap:8px" }, h("span", { class: "kind" }, kind),
      a.when ? h("span", { class: "muted", style: "font-size:12px;margin-left:auto" }, clock(a.when)) : null),
    h("span", { class: "vt" }, a.title), a.channel_name && a.id ? channelLine(a) : null,
    a.reason ? h("span", { class: "why" }, a.reason) : null);
  return a.id ? link(a, "vcard alert", [cover(a, true), body]) : h("div", { class: "vcard alert" }, body);
}

// ---------- one video ----------
function videoPage(v) {
  const now = Date.now();
  const wide = v.format === "long";
  const media = v.video
    ? h("video", { src: v.video, poster: v.cover || null, controls: true, preload: "metadata", playsinline: true })
    : v.cover ? h("img", { src: v.cover, alt: "" }) : null;
  const poster = h("div", { class: `poster${wide ? " wide" : ""} ${v.cover || v.video ? "" : artClass(v.channel + ":" + v.topic)}` },
    media,
    !v.video ? h("div", { class: "shade" }) : null,
    !v.video && v.episode ? h("span", { class: "badge l" }, `Episode ${v.episode}`) : null,
    !v.video ? h("span", { class: "notyet" }, v.bucket === "production" ? "The video is not rendered yet" : "") : null,
    !v.video && !v.cover ? h("p", { class: "ptitle" }, v.title) : null);

  const dl = (href, label) => h("a", { class: `btn${href ? "" : " disabled"}`, href: href ? `${href}?download=1` : null, download: true }, svg(ICON.down), label);

  const goes = v.slot_at ? h("section", { class: "panel" },
    h("div", { class: "row" },
      h("div", { class: "stack" },
        h("span", { class: "eyebrow" }, `${new Date(v.slot_at).getTime() > now ? "Goes live" : "Slot was"} ${clock(v.slot_at)}`),
        new Date(v.slot_at).getTime() > now
          ? h("span", { class: "countdown", "data-countdown": v.slot_at }, countdown(v.slot_at))
          : h("span", { class: `countdown${v.bucket === "live" ? " live" : ""}` }, v.bucket === "live" ? "Live" : rel(v.slot_at))),
      h("span", { class: "muted", style: "font-size:12px" },
        v.postiz.enabled ? (v.postiz.ok ? `Postiz checked ${rel(v.postiz.checked_at)}` : v.postiz.ok === null ? "Postiz not checked yet" : "Postiz status unavailable") : "")),
    v.platforms.length ? h("div", { class: "pgrid" }, v.platforms.map((p) => h("div", { class: "pbox" },
      h("span", { class: "name" }, p.name),
      h("span", { class: `pill p-${p.state}`, style: "align-self:flex-start" }, stateWord(p.state)),
      p.error ? h("span", { class: "err" }, p.error) : null,
      p.url ? h("a", { href: p.url, target: "_blank", rel: "noopener noreferrer" }, "Open the post") : null))) : null)
    : h("section", { class: "panel" }, h("h2", {}, "Where it is now"),
        h("p", { class: "caption", style: "font-size:14px;color:var(--muted)" }, whereNow(v)));

  const steps = h("section", { class: "panel" },
    h("div", { class: "row" }, h("h2", {}, "Production"), h("span", { class: "muted", style: "font-size:13px" },
      "AI cost ", h("span", { class: "mono", style: "color:var(--text)" }, money(v.cost)))),
    h("ol", { class: "timeline" }, v.steps.map((s) => h("li", {},
      h("div", { class: "rail" }, h("span", { class: `knot ${s.state === "current" && v.status !== "active" ? "bad" : s.state}` }), h("span", { class: "wire" })),
      h("div", { class: "step" },
        h("div", { class: "what" }, h("span", { class: "name" }, s.stage), h("span", { class: "sub" }, stepText(v, s))),
        h("span", { class: "at mono" }, s.at ? clock(s.at) : ""),
        h("span", { class: "usd mono" }, s.cost ? money(s.cost) : ""))))));

  return h("div", { class: "stack", style: "gap:24px", "data-video": String(v.id), "data-media": `${v.video}|${v.cover}` },
    h("a", { class: "back", href: "#/" }, svg(ICON.back), "Status"),
    h("div", { class: "detail" },
      h("section", { class: "media" }, poster, h("div", { class: "btns" }, dl(v.video, "Video"), dl(v.cover, "Cover"))),
      h("div", { class: "info" },
        h("div", { class: "stack", style: "gap:12px" },
          h("div", { class: "meta" }, h("span", { class: `pill b-${v.bucket}` }, BUCKET_WORDS[v.bucket] || v.bucket),
            [v.channel_name, v.episode ? `Episode ${v.episode}` : null, v.format, v.seconds ? `${Math.round(v.seconds)} s` : null].filter(Boolean).join(" · ")),
          h("h1", {}, v.title),
          v.title !== v.topic ? h("p", { class: "lede" }, `Topic: ${v.topic}`) : null,
          v.note && v.status !== "active" ? h("p", { class: "lede", style: "color:var(--warn-soft)" }, v.note) : null),
        goes, steps,
        v.caption ? h("section", { class: "panel" }, h("h2", {}, "Caption"), h("p", { class: "caption" }, v.caption)) : null)));
}
function stateWord(s) {
  return { published: "Published", queued: "Queued in Postiz", failed: "Failed", missing: "Not found in Postiz",
    unknown: "Status unavailable", draft: "Draft in Postiz" }[s] || s;
}
function stepText(v, s) {
  if (s.state === "current") {
    if (v.status !== "active") return v.note || "Stopped here";
    return jobText({ ...v, stage: s.stage }).text;
  }
  if (s.state === "done") {
    const m = s.meta || {};
    if (s.stage === "review") return m.passed === false ? `Failed, round ${s.version}` : `Passed${s.version > 1 ? ` on round ${s.version}` : ""}`;
    if (s.stage === "publish") return m.posted === false ? `Not posted${m.reason ? ": " + m.reason : ""}` : "Sent to Postiz";
    return s.version > 1 ? `Done, version ${s.version}` : "Done";
  }
  return "Not started";
}
function whereNow(v) {
  if (v.bucket === "attention") return v.note || "Stopped. See the step marked in orange.";
  if (v.bucket === "ready") return v.job && v.job.reason ? `Finished. Waiting: ${v.job.reason}` : "Finished, waiting for its slot.";
  if (v.bucket === "production") return jobText({ ...v, stage: (v.job && v.job.stage) || (v.steps.find((s) => s.state === "current") || {}).stage }).text;
  return "";
}

// ---------- render, fetch, tick ----------
function route() {
  const m = location.hash.match(/^#\/video\/(\d+)$/);
  return m ? { page: "video", id: m[1] } : { page: "home" };
}
function render() {
  const app = document.getElementById("app");
  const r = route();
  let view;
  if (r.page === "video" && state.video && String(state.video.id) === r.id) {
    // A refresh keeps the player (rebuilding it would stop playback): swap only the info column.
    const old = app.querySelector(`[data-video="${r.id}"]`);
    const fresh = videoPage(state.video);
    if (old && old.dataset.media === fresh.dataset.media) {
      old.querySelector(".info").replaceWith(fresh.querySelector(".info"));
      return;
    }
    app.replaceChildren(fresh);
    return;
  }
  if (r.page === "video") view = state.video && String(state.video.id) === r.id ? videoPage(state.video)
    : h("div", { class: "loading" }, state.error && state.error.includes("404") ? "No such video." : "Loading…");
  else view = state.data ? overview(state.data) : h("div", { class: "loading" }, "Loading…");
  app.replaceChildren(...[view].flat().filter(Boolean));
}
function fillChannels(d) {
  const sel = document.getElementById("channel");
  const want = ["", ...d.channels.map((c) => c.slug)].join("|");
  if (sel.dataset.have === want) return;
  sel.replaceChildren(h("option", { value: "" }, "All channels"), d.channels.map((c) => h("option", { value: c.slug }, c.name)));
  sel.value = state.channel;
  sel.dataset.have = want;
}
function pulse() {
  const el = document.getElementById("pulse"), text = document.getElementById("pulse-text");
  const banner = document.getElementById("banner");
  el.classList.toggle("off", !!state.error);
  const pz = state.data && state.data.postiz;
  const pzText = pz && pz.enabled ? (pz.ok ? ` · Postiz checked ${rel(pz.checked_at)}` : pz.ok === null ? "" : " · Postiz status unavailable") : "";
  text.textContent = state.error ? "Not updating" : `Live${pzText}`;
  banner.hidden = !state.error;
  banner.textContent = state.error ? `Can't load the status (${state.error}). Showing the last data${state.lastOk ? " from " + clock(new Date(state.lastOk).toISOString()) : ""}. Retrying…` : "";
}
async function load() {
  const r = route();
  const url = r.page === "video" ? `/api/videos/${r.id}` : "/api/status";
  try {
    const res = await fetch(url, { cache: "no-store" });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error ? `${res.status}: ${body.error}` : `HTTP ${res.status}`);
    if (r.page === "video") state.video = body; else { state.data = body; fillChannels(body); }
    state.error = null; state.lastOk = Date.now();
  } catch (e) {
    state.error = e.message || String(e);
  }
  render();
  pulse();
}
function schedule() {
  clearInterval(state.timer);
  state.timer = setInterval(() => { if (!document.hidden) load(); }, REFRESH_MS);
}
function tick() {
  const now = Date.now();
  document.querySelectorAll("[data-countdown]").forEach((el) => { el.textContent = countdown(el.dataset.countdown, now); });
  document.querySelectorAll("[data-rel]").forEach((el) => {
    const t = rel(el.dataset.rel, now);
    el.textContent = el.classList.contains("big") ? t.replace("in ", "") : t;
  });
}

document.addEventListener("DOMContentLoaded", () => {
  const q = document.getElementById("q"), ch = document.getElementById("channel");
  q.addEventListener("input", () => { state.q = q.value.trim().toLowerCase(); if (route().page !== "home") location.hash = "#/"; render(); });
  ch.addEventListener("change", () => { state.channel = ch.value; if (route().page !== "home") location.hash = "#/"; render(); });
  window.addEventListener("hashchange", () => { state.video = null; window.scrollTo(0, 0); render(); load(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
  load(); schedule(); setInterval(tick, 1000);
});
