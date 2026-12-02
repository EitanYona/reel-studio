// Reel Studio dashboard, laid out like an editing suite: channels are bins, videos are clips, the
// posting schedule is a timeline with a playhead at "now", and the production line runs along the bottom.
// Read-only: it only GETs /api/status, /api/videos/<id> and /media.
// All text goes in through textContent (h() below), never innerHTML; styles go through the CSSOM.
"use strict";

const REFRESH_MS = 5000;
const WINDOW_BEFORE_H = 24, WINDOW_AFTER_H = 48;           // the timeline: one day back, two ahead
const DEFAULT_STAGES = ["script", "review", "voice", "render", "publish"];
const STAGE_WORDS = { script: "Script", review: "Review", voice: "Voice", render: "Render", publish: "Publish" };
const ST = {   // clip states: word and colour variable
  prod: ["In production", "var(--prod)"], ready: ["Ready", "var(--ready)"], sched: ["Scheduled", "var(--sched)"],
  live: ["Posted", "var(--live)"], bad: ["Needs you", "var(--bad)"],
};
const KIND_WORDS = {
  parked: "Parked", failed: "Failed", post_failed: "Post failed", post_missing: "Post missing in Postiz",
  post_late: "Post is late", stalled: "Queue stalled", topics_low: "Running out of topics", topics_out: "Out of topics",
};
const PLAT_WORDS = { published: "posted", queued: "queued", failed: "failed", missing: "missing", unknown: "unknown", draft: "draft" };

const state = { data: null, video: null, error: null, lastOk: null, sel: null, ch: null, station: "all", tab: "log" };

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

// ---------- time and money ----------
const pad = (n) => String(n).padStart(2, "0");
function clock(iso) { const d = new Date(iso); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; }
function dayName(d) { return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric" }); }
function when(iso, now = Date.now()) {
  const d = new Date(iso), t = new Date(now);
  const days = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - new Date(t.getFullYear(), t.getMonth(), t.getDate())) / 864e5);
  const day = days === 0 ? "Today" : days === 1 ? "Tomorrow" : days === -1 ? "Yesterday" : dayName(d);
  return `${day} ${clock(iso)}`;
}
function rel(iso, now = Date.now()) {
  const m = Math.round((new Date(iso).getTime() - now) / 60000), a = Math.abs(m);
  const s = a < 1 ? "now" : a < 60 ? `${a} min` : a < 1440 ? `${Math.floor(a / 60)} h ${a % 60 ? (a % 60) + " min" : ""}`.trim() : `${Math.round(a / 1440)} d`;
  return s === "now" ? "now" : m > 0 ? `in ${s}` : `${s} ago`;
}
const money = (x) => `$${(+x || 0).toFixed(2)}`;
function secs(n) { if (n == null) return ""; return n < 60 ? `${n} s` : `${Math.floor(n / 60)} min ${n % 60 ? (n % 60) + " s" : ""}`.trim(); }

// ---------- data shaping ----------
function chColor(slug) {
  let x = 0; for (const c of slug) x = (x * 31 + c.charCodeAt(0)) % 360;
  return { a: `hsl(${x} 62% 50%)`, b: `hsl(${(x + 40) % 360} 58% 18%)` };
}
function items(d) {
  const map = new Map();
  const put = (v, key) => {
    if (!v.id) return;
    const old = map.get(v.id);
    if (old) { if (key === "bad") old.issue = v; return; }
    map.set(v.id, { ...v, st: key, issue: key === "bad" ? v : null });
  };
  d.production.forEach((v) => put(v, "prod"));
  d.ready.forEach((v) => put(v, "ready"));
  d.scheduled.forEach((v) => put(v, "sched"));
  d.live.forEach((v) => put(v, "live"));
  d.attention.forEach((v) => put(v, "bad"));
  return [...map.values()];
}
function stations(d) {
  const seen = [];
  for (const v of d.production) for (const s of v.stages || []) if (!seen.includes(s)) seen.push(s);
  const stages = seen.length ? seen : DEFAULT_STAGES;
  return [
    ...stages.map((s) => ({ key: s, label: STAGE_WORDS[s] || s, color: "var(--prod)", test: (v) => v.st === "prod" && v.stage === s,
      busy: d.production.some((v) => v.stage === s && v.job && v.job.status === "running") })),
    { key: "ready", label: "Ready", color: "var(--ready)", test: (v) => v.st === "ready" },
    { key: "sched", label: "Scheduled", color: "var(--sched)", test: (v) => v.st === "sched" },
    { key: "live", label: "Posted", color: "var(--live)", test: (v) => v.st === "live" },
    { key: "bad", label: "Needs you", color: "var(--bad)", test: (v) => !!v.issue },
  ];
}
function stateOf(v) { return v.issue ? "bad" : v.st; }
function channelOf(slug) { return (state.data.channels || []).find((c) => c.slug === slug); }
function pace(c) {
  const f = c.formats || [];
  return { made: f.reduce((a, x) => a + (x.made_today || 0), 0), per: f.reduce((a, x) => a + (+x.per_day || 0), 0),
    slots: [...new Set(f.flatMap((x) => x.slots || []))], plats: [...new Set(f.flatMap((x) => x.platforms || []))] };
}

// ---------- pieces ----------
function thumb(v, cls) {
  const col = chColor(v.channel);
  const el = h("span", { class: `thumb ${cls || ""}`, style: `background:linear-gradient(160deg,${col.a},${col.b})` },
    v.cover ? h("img", { src: v.cover, alt: "", loading: "lazy" }) : h("span", { class: "mono-l" }, (v.channel_name || "?")[0]));
  return el;
}
function swatch(slug) { return h("span", { class: "swatch", style: `background:${chColor(slug).a}` }); }
function lamp(c) { return h("span", { class: `lamp ${c.enabled ? "on" : ""}`, title: c.enabled ? "On" : "Off" }); }
function go(hash) { if (location.hash === hash) route(); else location.hash = hash; }

// ---------- top bar ----------
function topBar(d) {
  const on = d.channels.filter((c) => c.enabled);
  const auto = $("auto");
  auto.className = `auto ${on.length ? "on" : ""}`;
  auto.textContent = on.length ? `Autopilot on · ${on.length} of ${d.channels.length} channel${d.channels.length === 1 ? "" : "s"}` : "Autopilot off · no channel is on";
  $("svc").replaceChildren(...d.services.map((s) => h("span", { class: `sv ${s.state}`, title: `${s.name}: ${s.note}` }, s.name)));
  const b = d.spend.budget;
  $("spend").replaceChildren("Spend ", h("b", { class: "mono" }, money(d.spend.today)), b ? ` / ${money(b)}` : "",
    b ? h("span", { class: "meter" }, h("i", { style: `width:${Math.min(100, d.spend.today / b * 100)}%` })) : null);
}

// ---------- bin (left) ----------
function bin(d, all, st) {
  const pick = st.find((s) => s.key === state.station);
  const shown = (v) => !pick || pick.test(v);
  const folders = d.channels.map((c) => {
    const list = all.filter((v) => v.channel === c.slug && shown(v));
    const p = pace(c);
    return h("div", { class: "folder" },
      h("button", { class: `fh ${state.ch === c.slug ? "on" : ""}`, onclick: () => go(state.ch === c.slug ? "#/" : `#/channel/${c.slug}`) },
        swatch(c.slug), h("span", { class: "fn" }, c.name), lamp(c),
        h("span", { class: "n mono" }, c.enabled ? `${p.made}/${p.per || "–"}` : "off")),
      list.length ? list.map((v) => h("button", { class: `clip ${state.sel === v.id ? "on" : ""}`, onclick: () => go(`#/video/${v.id}`) },
        thumb(v), h("span", { class: "cb" }, h("span", { class: "ct" }, v.title),
          h("span", { class: "tag", style: `--k:${ST[stateOf(v)][1]}` }, tagText(v)))))
        : h("div", { class: "empty" }, c.enabled ? (pick ? `Nothing at ${pick.label.toLowerCase()}` : "No videos yet") : "Channel is off"));
  });
  $("bin").replaceChildren(h("div", { class: "ph" }, "Media pool", h("span", { class: "x" }, pick ? pick.label : "All stages")), ...folders);
}
function tagText(v) {
  if (v.issue) return KIND_WORDS[v.issue.kind] || "Needs you";
  if (v.st === "prod") return `${STAGE_WORDS[v.stage] || v.stage || "Starting"}${v.job && v.job.status === "running" ? " · running" : ""}`;
  if (v.st === "ready") return v.slot_at ? `Ready · ${when(v.slot_at)}` : "Ready";
  if (v.slot_at) return `${ST[v.st][0]} · ${when(v.slot_at)}`;
  return ST[v.st][0];
}

// ---------- viewer (centre) ----------
function viewer(d, all) {
  const v = state.sel ? state.video : null;
  const key = v ? `v${v.id}|${v.video}|${v.cover}|${v.bucket}` : state.sel ? `wait${state.sel}` : `m${state.ch || ""}`;
  const pane = $("view");
  if (pane.dataset.key === key && v && v.video) return;   // keep the player playing through refreshes
  pane.dataset.key = key;
  if (state.sel && !v) return pane.replaceChildren(h("div", { class: "ph" }, "Viewer"), h("div", { class: "stage" }, h("span", { class: "dim" }, "Loading…")));
  if (v) return pane.replaceChildren(...clipView(v));
  pane.replaceChildren(...monitor(d, all));
}
function clipView(v) {
  const wide = v.format === "long", col = chColor(v.channel);
  const media = v.video ? h("video", { src: v.video, poster: v.cover || null, controls: true, preload: "metadata", playsinline: true })
    : v.cover ? h("img", { src: v.cover, alt: "" }) : null;
  const cur = (v.steps || []).find((s) => s.state === "current");
  const frame = h("div", { class: `frame ${wide ? "wide" : ""}`, style: `background:linear-gradient(160deg,${col.a},${col.b})` },
    media,
    !v.video ? h("div", { class: "shade" }) : null,
    !v.video ? h("div", { class: "notyet" }, h("b", {}, v.title),
      h("span", {}, v.bucket === "production" ? `Being made · ${STAGE_WORDS[cur && cur.stage] || (cur && cur.stage) || "starting"}` : "No video file"),
      v.bucket === "production" ? h("span", { class: "belt" }) : null) : null,
    !wide ? h("span", { class: "safe", "aria-hidden": "true" }) : null,
    h("span", { class: "badge", style: `--k:${ST[{ production: "prod", ready: "ready", scheduled: "sched", live: "live", attention: "bad" }[v.bucket] || "prod"][1]}` },
      { production: "IN PRODUCTION", ready: "READY", scheduled: "SCHEDULED", live: "POSTED", attention: "NEEDS YOU" }[v.bucket] || v.bucket));
  return [
    h("div", { class: "ph" }, "Viewer", h("span", { class: "x" }, `${v.channel_name} · ${wide ? "16:9" : "9:16"}${v.seconds ? ` · ${Math.round(v.seconds)} s` : ""}`)),
    h("div", { class: "stage" }, h("div", { class: "vt" }, h("b", {}, v.title), v.episode ? h("span", {}, `Episode ${v.episode}`) : null), frame),
    h("div", { class: "trans" },
      h("a", { class: `btn ${v.video ? "" : "off"}`, href: v.video ? `${v.video}?download=1` : null, download: true }, "Download video"),
      h("a", { class: `btn ${v.cover ? "" : "off"}`, href: v.cover ? `${v.cover}?download=1` : null, download: true }, "Cover"),
      h("span", { class: "grow" }),
      h("button", { class: "btn", onclick: () => go(state.ch ? `#/channel/${state.ch}` : "#/") }, "Close")),
  ];
}
function monitor(d, all) {
  const c = state.ch ? channelOf(state.ch) : null;
  const list = c ? all.filter((v) => v.channel === c.slug) : all;
  const chans = c ? [c] : d.channels;
  const made = chans.reduce((a, x) => a + pace(x).made, 0), per = chans.filter((x) => x.enabled).reduce((a, x) => a + pace(x).per, 0);
  const next = list.filter((v) => v.slot_at && new Date(v.slot_at) > Date.now() && v.st !== "live").sort((a, b) => a.slot_at.localeCompare(b.slot_at))[0];
  const posted = list.filter((v) => v.st === "live").length;
  const onLine = list.filter((v) => v.st === "prod");
  const running = onLine.filter((v) => v.job && v.job.status === "running");
  const tiles = [
    ["Made today", `${made}`, per ? `of ${per} at this pace` : c && !c.enabled ? "channel is off" : "no pace set"],
    ["On the line", `${onLine.length}`, running.length ? `${running.length} working now` : "nothing running"],
    ["Next post", next ? clock(next.slot_at) : "–", next ? `${rel(next.slot_at)} · ${next.channel_name}` : "nothing booked"],
    ["Posted, 24 h", `${posted}`, `${list.filter((v) => v.issue).length} need you`],
  ];
  const head = c ? h("div", { class: "mhead" }, h("span", { class: "big-sw", style: `background:linear-gradient(140deg,${chColor(c.slug).a},${chColor(c.slug).b})` }, c.name[0]),
      h("div", {}, h("h1", {}, c.name), h("p", {}, [c.enabled ? "On air" : "Off", c.kind === "series" ? "Series" : null, c.niche].filter(Boolean).join(" · "))))
    : h("div", { class: "mhead" }, h("div", {}, h("h1", {}, "The factory"), h("p", {}, `${d.channels.filter((x) => x.enabled).length} channels on autopilot. Pick a clip or a track to look closer.`)));
  const working = running.length ? h("div", { class: "now" }, h("div", { class: "nowt" }, "Working now"),
    running.map((v) => h("button", { class: "nowr", onclick: () => go(`#/video/${v.id}`) }, thumb(v, "s"),
      h("span", { class: "cb" }, h("span", { class: "ct" }, v.title), h("span", { class: "dim" }, `${v.channel_name} · ${STAGE_WORDS[v.stage] || v.stage} · since ${v.job.since ? clock(v.job.since) : "now"}`)),
      h("span", { class: "belt" })))) : null;
  const groups = (d.upnext || []).filter((g) => !c || g.channel === c.slug);
  const queue = groups.length ? h("div", { class: "now" }, h("div", { class: "nowt" }, "Next into the factory"),
    groups.map((g) => h("div", { class: "qg" },
      h("div", { class: "qh" }, swatch(g.channel), h("b", {}, g.channel_name), h("span", { class: "dim" }, `${g.left} topics · ${g.why}`)),
      h("ol", { class: "qt" }, g.topics.slice(0, c ? 8 : 3).map((t) => h("li", {}, t)))))) : null;
  return [h("div", { class: "ph" }, "Monitor", h("span", { class: "x" }, c ? "channel" : "all channels")),
    h("div", { class: "monitor" }, head, h("div", { class: "tiles" }, tiles.map(([l, v, s]) => h("div", { class: "tile" }, h("span", { class: "tl-l" }, l), h("b", { class: "mono" }, v), h("span", { class: "dim" }, s)))), working, queue,
      c && c.enabled === false ? h("p", { class: "hint" }, "Turn it on with ", h("code", {}, `./studio.sh channel on ${c.slug}`)) : null)];
}

// ---------- inspector (right) ----------
function inspector(d) {
  const tabs = [["log", "Factory log"], ["video", "Video"], ["channel", "Channel"]];
  const usable = { log: true, video: !!state.sel, channel: !!(state.ch || state.sel) };
  if (!usable[state.tab]) state.tab = "log";
  const bar = h("div", { class: "itabs" }, tabs.map(([k, l]) => h("button", { class: state.tab === k ? "on" : "", disabled: !usable[k], onclick: () => { state.tab = k; render(); } }, l)));
  let body;
  if (state.tab === "video" && state.video) body = videoInfo(state.video);
  else if (state.tab === "channel") body = channelInfo(channelOf(state.ch || (state.video && state.video.channel)));
  else body = factoryLog(d);
  $("insp").replaceChildren(h("div", { class: "ph" }, "Inspector"), bar, ...[body].flat().filter(Boolean));
}
function sec(title, ...kids) { return h("div", { class: "sec" }, h("h4", {}, title), ...kids); }
function kv(pairs) { return h("div", { class: "kv" }, pairs.filter(Boolean).map(([k, v]) => [h("span", {}, k), h("span", {}, v)])); }
function videoInfo(v) {
  const issue = v.bucket === "attention" ? (v.note || (v.platforms || []).find((p) => p.error)?.error || "Stopped") : null;
  return [
    issue ? h("div", { class: "alert" }, issue) : null,
    sec("Clip", kv([["Title", v.title], ["Channel", v.channel_name], v.episode ? ["Episode", String(v.episode)] : null,
      ["Topic", v.topic], v.slot_at ? ["Slot", when(v.slot_at)] : null, v.seconds ? ["Length", `${Math.round(v.seconds)} s`] : null,
      ["AI cost", h("span", { class: "mono" }, money(v.cost))]])),
    sec("Pipeline", h("div", { class: "pipe" }, (v.steps || []).map((s) => h("div", { class: s.state === "done" ? "d" : s.state === "current" ? (v.status === "active" ? "c" : "x") : "", title: s.cost ? money(s.cost) : "" }, STAGE_WORDS[s.stage] || s.stage))),
      v.job && v.job.reason ? h("p", { class: "dim" }, v.job.reason) : null),
    (v.platforms || []).length ? sec("Platforms", h("div", { class: "pills" }, v.platforms.map((p) => h("span", { class: `pf ${p.state === "published" ? "ok" : ["failed", "missing"].includes(p.state) ? "bad" : ""}`, title: p.error || "" },
      p.url ? h("a", { href: p.url, target: "_blank", rel: "noopener noreferrer" }, `${p.name} ${PLAT_WORDS[p.state] || p.state}`) : `${p.name} ${PLAT_WORDS[p.state] || p.state}`)))) : null,
    v.caption ? sec("Caption", h("p", { class: "cap" }, v.caption)) : null,
  ];
}
function channelInfo(c) {
  if (!c) return h("div", { class: "sec dim" }, "No channel");
  const p = pace(c);
  const s = c.season;
  return [
    sec(c.name, kv([["Status", c.enabled ? h("span", { class: "onair" }, "On air") : h("span", {}, "Off · ", h("code", {}, `channel on ${c.slug}`))],
      ["Kind", c.kind === "series" ? "Series" : "Videos"], ["Formats", c.formats.map((f) => f.format || "default").join(", ")],
      ["Today", `${p.made} of ${p.per || "–"} made`], ["This week", `${c.formats.reduce((a, f) => a + (f.made_week || 0), 0)} made`],
      ["Slots", p.slots.join(", ") || "–"], c.look ? ["Look", c.look] : null, c.skill ? ["Made by", c.skill] : null,
      ["Spend, 7 d", h("span", { class: "mono" }, money(c.spend_week))]]),
      p.per ? h("div", { class: "meter wide" }, h("i", { style: `width:${Math.min(100, p.made / p.per * 100)}%` })) : null),
    s ? sec(`Season ${s.n}${s.title ? " · " + s.title : ""}`, h("div", { class: "eps" }, s.episodes.map((e) => h("span", { class: `ep ${e.state}`, title: `${e.n}. ${e.title} (${e.state})` }, String(e.n)))),
      h("p", { class: "dim" }, `${s.posted} of ${s.total} posted`))
      : c.topics_left != null ? sec("Topic bank", kv([["Unused", `${c.topics_left} topics`], p.per ? ["Lasts", `about ${Math.round(c.topics_left / p.per)} days`] : null])) : null,
    sec("Platforms", h("div", { class: "pills" }, p.plats.length ? p.plats.map((x) => h("span", { class: "pf" }, x)) : h("span", { class: "dim" }, "None set"))),
  ];
}
function factoryLog(d) {
  const list = (d.activity || []).filter((a) => !state.ch || a.channel === state.ch);
  if (!list.length) return h("div", { class: "sec dim" }, "Nothing happened in the last 24 hours.");
  return h("ol", { class: "log" }, list.map((a) => h("li", { class: a.status },
    h("span", { class: "lt mono" }, clock(a.at)),
    h("button", { class: "lb", onclick: () => go(`#/video/${a.id}`) },
      h("span", {}, h("b", {}, STAGE_WORDS[a.stage] || a.stage), " ",
        a.status === "running" ? "started" : a.status === "failed" ? `failed${a.attempt > 1 ? ` (try ${a.attempt})` : ""}` : `done${a.seconds ? ` in ${secs(a.seconds)}` : ""}`),
      h("span", { class: "dim" }, `${a.title} · ${a.channel_name}`),
      a.error ? h("span", { class: "err" }, a.error) : null))));
}

// ---------- timeline (bottom) ----------
function timeline(d, all) {
  const now = Date.now(), hour = 36e5;
  const start = Math.floor((now - WINDOW_BEFORE_H * hour) / hour) * hour, span = (WINDOW_BEFORE_H + WINDOW_AFTER_H) * hour;
  const pct = (t) => `${((t - start) / span * 100).toFixed(3)}%`;
  const ticks = [];
  for (let t = start; t <= start + span; t += hour) {
    const dt = new Date(t);
    if (dt.getHours() === 0) ticks.push(h("span", { class: "tick day", style: `left:${pct(t)}` }, dayName(dt)));
    else if (dt.getHours() % 3 === 0) ticks.push(h("span", { class: "tick", style: `left:${pct(t)}` }, pad(dt.getHours())));
  }
  const tracks = d.channels.map((c, i) => {
    const mine = all.filter((v) => v.channel === c.slug);
    const clips = mine.filter((v) => v.slot_at && new Date(v.slot_at) >= start && new Date(v.slot_at) < start + span);
    const loose = mine.filter((v) => v.st === "prod" && !v.slot_at).length;
    const p = pace(c);
    return h("div", { class: `track ${state.ch && state.ch !== c.slug ? "dim" : ""}` },
      h("button", { class: `thd ${state.ch === c.slug ? "on" : ""}`, onclick: () => go(state.ch === c.slug ? "#/" : `#/channel/${c.slug}`) },
        h("span", { class: "v mono" }, `V${i + 1}`), swatch(c.slug),
        h("span", { class: "tn" }, h("span", { class: "nm" }, c.name), h("span", { class: "dim" }, c.enabled ? `${p.made}/${p.per || "–"} today${loose ? ` · ${loose} on the line` : ""}` : "off"))),
      h("div", { class: `lane ${c.enabled ? "" : "off"}` },
        !c.enabled && !clips.length ? h("span", { class: "offt" }, "Track off · the channel is not producing") : null,
        clips.map((v) => h("button", { class: `tclip ${stateOf(v)} ${state.sel === v.id ? "on" : ""}`, title: `${v.title} · ${tagText(v)}`,
          style: `left:${pct(new Date(v.slot_at).getTime())};--k:${ST[stateOf(v)][1]};--cc:${chColor(c.slug).a}`, onclick: () => go(`#/video/${v.id}`) },
          thumb(v, "t"), h("span", { class: "cl" }, v.episode ? `Ep ${v.episode}` : clock(v.slot_at))))));
  });
  $("tl").replaceChildren(
    h("div", { class: "ph" }, "Timeline · posting schedule", h("span", { class: "x" }, "one track per channel · click a clip or a track")),
    h("div", { class: "tlwrap" }, h("div", { class: "tlin" },
      h("div", { class: "ruler" }, h("span", { class: "lab" }, "Tracks"), h("div", { class: "scale" }, ticks,
        h("span", { class: "play head", id: "playhead", style: `left:${pct(now)}` }, clock(new Date(now).toISOString())))),
      tracks,
      h("div", { class: "plays" }, h("span", { class: "play", style: `left:${pct(now)}` })))));
}

// ---------- production line (bottom bar) ----------
function productionLine(d, all, st) {
  const count = (s) => all.filter(s.test).length;
  const parts = [h("button", { class: `stn ${state.station === "all" ? "on" : ""}`, style: "--k:var(--ink2)", onclick: () => { state.station = "all"; render(); } },
    h("b", { class: "mono" }, String(all.length)), "All")];
  st.forEach((s, i) => {
    if (i) parts.push(h("span", { class: "arrow", "aria-hidden": "true" }));
    parts.push(h("button", { class: `stn ${state.station === s.key ? "on" : ""} ${s.busy ? "busy" : ""}`, style: `--k:${s.color}`, title: s.busy ? `${s.label}: working now` : s.label,
      onclick: () => { state.station = state.station === s.key ? "all" : s.key; render(); } },
      h("span", { class: "belt" }), h("b", { class: "mono" }, String(count(s))), s.label));
  });
  $("line").replaceChildren(h("span", { class: "lname" }, "Production line"), ...parts);
}

// ---------- render, fetch, tick ----------
function route() {
  const v = location.hash.match(/^#\/video\/(\d+)$/), c = location.hash.match(/^#\/channel\/([\w-]+)$/);
  const sel = v ? +v[1] : null;
  if (sel !== state.sel) { state.video = null; state.tab = sel ? "video" : state.tab === "video" ? "log" : state.tab; }
  state.sel = sel;
  if (c) { state.ch = c[1]; if (state.tab !== "log") state.tab = "channel"; }
  else if (!v) state.ch = null;
  render(); load();
}
function render() {
  const d = state.data;
  if (!d) return;
  const all = items(d), st = stations(d);
  if (state.video && state.sel === state.video.id) state.ch = state.ch || null;
  topBar(d); bin(d, all, st); viewer(d, all); inspector(d); timeline(d, all); productionLine(d, all, st);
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
    const [data, video] = await Promise.all([get("/api/status"), sel ? get(`/api/videos/${sel}`).catch((e) => ({ error: e.message })) : null]);
    state.data = data;
    if (sel && sel === state.sel) state.video = video && !video.error ? video : null;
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
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
  route();
  setInterval(() => { if (!document.hidden) load(); }, REFRESH_MS);
  setInterval(tick, 1000); tick();
});
