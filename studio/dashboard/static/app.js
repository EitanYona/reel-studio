// Reel Studio dashboard: the factory floor. Each channel is a production line (a row); the columns are
// Up next, Making, Ready, Scheduled and Posted; every video sits where it is now. It GETs /api/status,
// /api/videos/<id> and /media; its only writes cancel or bring back an idea (POST /api/topics/...). All text goes in through textContent (h() below), never
// innerHTML; styles go through the CSSOM.
"use strict";

const REFRESH_MS = 5000;
const STAGE_WORDS = { script: "Script", review: "Review", voice: "Voice", render: "Render", publish: "Publish" };
const KIND_WORDS = {
  parked: "Parked", failed: "Failed", post_failed: "Post failed", post_missing: "Post missing in Postiz",
  post_late: "Post is late", stalled: "Queue stalled", topics_low: "Running out of topics", topics_out: "Out of topics",
};
const PLAT_WORDS = { published: "posted", queued: "queued", failed: "failed", missing: "missing", unknown: "unknown", draft: "draft" };
const BUCKET = { production: ["In production", "var(--prod)"], ready: ["Ready", "var(--ready)"], scheduled: ["Scheduled", "var(--sched)"],
  live: ["Posted", "var(--live)"], attention: ["Needs you", "var(--bad)"] };

const state = { focus: null, data: null, video: null, error: null, lastOk: null, sel: null, ch: null, next: null, ideaErr: null };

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
function dur(n) {
  if (n == null) return "";
  if (n < 60) return `${n} s`;
  const m = Math.floor(n / 60);
  if (n < 3600) return m < 5 && n % 60 ? `${m} min ${n % 60} s` : `${m} min`;
  return `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
}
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
// the floor has five columns; every working step (script, review, voice, render, publish) is one "Making"
// column, and the card says which step the video is at
function stationList() {
  return [
    { key: "next", label: "Up next", color: "var(--mute)" },
    { key: "make", label: "Making", color: "var(--prod)", work: true },
    { key: "ready", label: "Ready", color: "var(--ready)" },
    { key: "sched", label: "Scheduled", color: "var(--sched)" },
    { key: "live", label: "Posted", color: "var(--live)" },
  ];
}
const running = (v) => v.job && v.job.status === "running";
const column = (v) => ["ready", "sched", "live"].includes(v.at) ? v.at : "make";
const hasScript = (v) => v.at !== "script" || (v.job && v.job.status === "done");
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
  else if (run) meta = `${STAGE_WORDS[v.at] || v.at} · working ${ago(v.job.since)}`;
  else meta = `${STAGE_WORDS[v.at] || v.at} · ${v.job && v.job.status === "retrying" ? "retrying" : v.job && v.job.status === "waiting" ? "waiting" : "queued"}`;
  const btn = h("button", { class: `card ${v.issue ? "bad" : ""} ${run ? "run" : ""} ${state.sel === v.id ? "on" : ""}`, title: v.title, onclick: () => go(`#/video/${v.id}`) },
    thumb(v),
    h("span", { class: "cb" }, h("span", { class: "ct" }, v.episode ? `Ep ${v.episode} · ${v.title}` : v.title), h("span", { class: "cm" }, meta)),
    run ? h("span", { class: "belt", "aria-hidden": "true" }) : null);
  if (!hasScript(v)) return btn;
  return h("div", { class: "cardw" }, btn,
    h("button", { class: "sbtn", onclick: () => go(`#/video/${v.id}/script`) }, "📄 Read the script"));
}
function nextCell(d, c) {
  if (!c.enabled) return h("div", { class: "nx off" }, h("b", {}, "Line stopped"), h("span", { class: "dim" }, "Turn it on with"), h("code", {}, `./studio.sh channel on ${c.slug}`));
  if (c.season) {
    const nx = c.season.episodes.find((e) => e.state === "todo");
    return h("button", { class: "nx", onclick: () => go(`#/next/${c.slug}`), title: "See the season's episodes" },
      h("b", {}, nx ? `Ep ${nx.n}` : "Season done"), h("span", {}, nx ? nx.title : `Season ${c.season.n} is all made`),
      h("span", { class: "dim" }, `Season ${c.season.n} · ${c.season.posted}/${c.season.total} posted`), h("span", { class: "more" }, "See them →"));
  }
  const g = (d.upnext || []).filter((x) => x.channel === c.slug);
  const first = g.flatMap((x) => x.topics)[0];
  const left = g.reduce((a, x) => a + x.left, 0);
  return h("button", { class: `nx ${left < 3 ? "low" : ""}`, onclick: () => go(`#/next/${c.slug}`), title: "See the ideas waiting" },
    h("b", {}, `${left} idea${left === 1 ? "" : "s"}`), first ? h("span", {}, first) : null,
    g[0] ? h("span", { class: "dim" }, g[0].why) : null, left ? h("span", { class: "more" }, "See them →") : null);
}
function floor(d) {
  const st = stationList(), all = placed(d);
  const lines = state.ch ? d.channels.filter((c) => c.slug === state.ch) : d.channels;
  const grid = h("div", { class: "grid", style: "grid-template-columns:170px minmax(160px, 1.2fr) minmax(190px, 1.5fr) minmax(190px, 1.5fr) minmax(120px, 1fr) minmax(120px, 1fr)" });
  // station headers
  grid.append(h("div", { class: "corner" }, h("span", {}, "Line"), h("span", { class: "dim" }, "station →")));
  st.forEach((s, i) => {
    const here = all.filter((v) => column(v) === s.key && lines.some((c) => c.slug === v.channel));
    const busy = here.some(running);
    const n = s.key === "next" ? lines.reduce((a, c) => a + (c.topics_left || 0), 0) : here.length;
    grid.append(h("div", { class: `stn ${busy ? "busy" : ""}`, style: `--k:${s.color}` },
      h("span", { class: "sn" }, h("span", { class: "idx mono" }, String(i).padStart(2, "0")), s.label),
      h("b", { class: "mono" }, String(n)),
      h("span", { class: "sl" }, s.key === "next" ? "ideas waiting" : s.key === "live" ? "last 24 h" : busy ? "working now" : s.work ? "idle" : "")));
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
    if (!c.enabled && !mine.length) {          // a stopped, empty line: one calm banner across the stations
      grid.append(h("div", { class: "cell stopped span", style: `grid-column: span ${st.length}` },
        h("div", { class: "offnote" }, h("b", {}, "Line stopped"), h("span", { class: "dim" }, "Nothing is made on this line until you turn it on:"),
          h("code", {}, `./studio.sh channel on ${c.slug}`))));
      continue;
    }
    st.forEach((s) => {
      const here = mine.filter((v) => column(v) === s.key);
      grid.append(h("div", { class: `cell ${c.enabled ? "" : "stopped"} ${s.work && here.some(running) ? "hot" : ""}` },
        s.key === "next" ? nextCell(d, c) : here.map(card)));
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
function showFocus(el) {               // opened with "Read the script": open that section and scroll to it
  if (state.focus !== "script" || !state.video) return;
  const box = el.querySelector('details[data-k="script"]');
  if (box) { box.open = true; box.scrollIntoView({ block: "start", behavior: "smooth" }); }
  state.focus = null;
}
function closeHash() { return state.ch ? `#/channel/${state.ch}` : "#/"; }
function nextDrawer(el) {
  const d = state.data, c = d && d.channels.find((x) => x.slug === state.next);
  if (!c) { el.replaceChildren(h("div", { class: "dpad dim" }, "Loading…")); return; }
  const key = `next|${c.slug}|${JSON.stringify(d.upnext)}|${JSON.stringify(c.season)}|${state.ideaErr}`;
  if (el.dataset.key === key) return;
  el.dataset.key = key;
  const g = (d.upnext || []).filter((x) => x.channel === c.slug);
  const topics = [...new Set(g.flatMap((x) => x.topics))], left = Math.max(0, ...g.map((x) => x.left));
  const gone = [...new Set(g.flatMap((x) => x.cancelled || []))];
  const eps = c.season ? c.season.episodes : null;
  el.replaceChildren(
    h("div", { class: "dhead" }, h("span", { class: "pill", style: "--k:var(--brand)" }, "Up next"), h("span", { class: "dim" }, c.name),
      h("button", { class: "x", onclick: () => go(closeHash()), "aria-label": "Close" }, "✕")),
    h("div", { class: "dbody" },
      h("div", { class: "hello inset" }, h("img", { class: "pose think", src: "/static/rocco-think.png", alt: "" }),
        h("div", { class: "say" }, h("span", { class: "who" }, "Rocco"),
          h("p", {}, eps ? `Season ${c.season.n}: ${c.season.posted} of ${c.season.total} episodes posted. The script of each one is written when it starts, and you can read it in its card.`
            : left ? `${left} idea${left === 1 ? " is" : "s are"} waiting. ${g[0] ? g[0].why + "." : ""} Want to check one first? "Write the script" writes it now, and that same script is used when the idea goes on the line.`
            : "No ideas left. Add some with ./studio.sh topics generate."))),
      eps ? sec("Episodes", h("ol", { class: "ideas" }, eps.map((e) => h("li", { class: e.state },
        h("span", { class: "num" }, String(e.n)), h("span", {}, e.title), h("span", { class: "dim small" }, { todo: "to make", made: "made", posted: "posted" }[e.state] || e.state)))))
        : sec(left > topics.length ? `Next ${topics.length} of ${left} ideas` : "Ideas waiting", topics.length
          ? h("ol", { class: "ideas" }, topics.map((t, i) => ideaRow(c.slug, t, i, g.find((x) => x.topics.includes(t)) || g[0])))
          : h("p", { class: "dim" }, "None.")),
      !eps && gone.length ? sec("Cancelled", h("ol", { class: "ideas gone" }, gone.map((t) => h("li", {},
        h("span", { class: "num" }, "✕"), h("span", {}, t),
        h("button", { class: "mini", onclick: (e) => ideaPost("restore", c.slug, t, e.currentTarget) }, "Bring back"))))) : null,
      state.ideaErr ? h("p", { class: "err" }, state.ideaErr) : null));
}
// one waiting idea: its script (write it now, or read it once written) and Cancel; both ask once inline
function ideaRow(slug, t, i, g) {
  const sc = ((g && g.scripts) || {})[t.toLowerCase()];
  const li = h("li", {}, h("span", { class: "num" }, String(i + 1)), h("span", {}, t));
  const script = !sc || sc.state === "failed"
    ? h("button", { class: "mini pri", onclick: () => askWrite() }, sc ? "Script failed · try again" : "Write the script")
    : sc.state === "writing" ? h("span", { class: "mini wait" }, "Writing the script…")
    : h("button", { class: "mini pri", onclick: () => go(`#/video/${sc.id}/script`) }, "📄 Read the script");
  const tools = h("span", { class: "itools" }, i === 0 ? h("span", { class: "dim small" }, "next") : null,
    script, h("button", { class: "mini", onclick: () => ask() }, "Cancel"));
  function askWrite() {
    tools.replaceChildren(h("span", { class: "small" }, "Uses one Claude call. Write it?"),
      h("button", { class: "mini pri", onclick: (e) => ideaPost("script", slug, t, e.currentTarget, g && g.format) }, "Write it"),
      h("button", { class: "mini", onclick: () => { tools.replaceChildren(...keep); } }, "Not now"));
  }
  function ask() {
    tools.replaceChildren(h("span", { class: "small" }, "Cancel it?"),
      h("button", { class: "mini bad", onclick: (e) => ideaPost("cancel", slug, t, e.currentTarget) }, "Yes, cancel"),
      h("button", { class: "mini", onclick: () => { tools.replaceChildren(...keep); } }, "Keep it"));
  }
  const keep = [...tools.childNodes];
  li.append(tools);
  return li;
}
async function ideaPost(what, slug, topic, btn, format) {
  const doing = { cancel: ["Cancelling…", "cancel"], restore: ["Bringing back…", "bring back"], script: ["Starting…", "write the script of"] }[what];
  if (btn) { btn.disabled = true; btn.textContent = doing[0]; }
  state.ideaErr = null;
  try {
    const res = await fetch(`/api/topics/${what}`, { method: "POST", headers: { "Content-Type": "application/json", "X-Studio": "1" },
      body: JSON.stringify({ channel: slug, topic, format: format || null }) });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
  } catch (e) { state.ideaErr = `Couldn't ${doing[1]} it: ${e.message || e}`; }
  delete $("drawer").dataset.key;
  await load();
}
function drawer() {
  const el = $("drawer");
  if (state.next) { el.hidden = false; nextDrawer(el); return; }
  if (!state.sel) { el.hidden = true; el.replaceChildren(); delete el.dataset.key; return; }
  el.hidden = false;
  const v = state.video;
  if (!v) { if (!el.dataset.key) el.replaceChildren(h("div", { class: "dpad dim" }, "Loading…")); return; }
  const key = `${v.id}|${v.video}|${v.cover}`;
  const media = el.querySelector(".dbody");     // the drawer of this video is already up
  const body = videoBody(v);
  if (el.dataset.key === key && media) {          // keep the player playing, the voice playing and open sections open
    const old = el.querySelector(".dbody");
    if ([...old.querySelectorAll("audio")].some((a) => !a.paused)) return;
    const open = new Set([...old.querySelectorAll("details[open]")].map((x) => x.dataset.k));
    const shut = new Set([...old.querySelectorAll("details:not([open])")].map((x) => x.dataset.k));
    body.querySelectorAll("details").forEach((x) => { if (open.has(x.dataset.k)) x.open = true; else if (shut.has(x.dataset.k)) x.open = false; });
    old.replaceWith(body); showFocus(el); return;
  }
  el.dataset.key = key;
  const col = chColor(v.channel), wide = v.format === "long";
  el.replaceChildren(
    h("div", { class: "dhead" }, v.script_only ? h("span", { class: "pill", style: "--k:var(--brand)" }, "Script preview")
      : h("span", { class: "pill", style: `--k:${(BUCKET[v.bucket] || BUCKET.production)[1]}` }, (BUCKET[v.bucket] || [v.bucket])[0]),
      h("span", { class: "dim" }, v.channel_name), h("button", { class: "x", onclick: () => go(closeHash()), "aria-label": "Close" }, "✕")),
    ...(v.script_only ? [] : [h("div", { class: `dmedia ${wide ? "wide" : ""}`, style: `background:linear-gradient(160deg,${col.a},${col.b})` },
      v.video ? h("video", { src: v.video, poster: v.cover || null, controls: true, preload: "metadata", playsinline: true })
        : v.cover ? h("img", { src: v.cover, alt: "" }) : h("span", { class: "notyet" }, v.bucket === "production" ? "Not rendered yet" : "No video file"))]),
    body);
  showFocus(el);
}
// every step of the video: when it waited, when it worked, and what it made (script, review, voice)
function timeline(v) {
  const steps = (v.steps || []).filter((s) => !v.script_only || s.state !== "todo");   // a script preview runs the writing steps only
  const work = steps.reduce((a, s) => a + (s.run_s || 0), 0), wait = steps.reduce((a, s) => a + (s.wait_s || 0), 0);
  const last = steps.map((s) => s.finished_at).filter(Boolean).sort().pop();
  const total = last && v.created_at ? Math.round((new Date(last) - new Date(v.created_at)) / 1000) : null;
  const items = [h("li", { class: "done start" }, h("span", { class: "dot" }), h("span", { class: "sname" }, "Started"),
    h("span", { class: "dim" }, v.created_at ? clock(v.created_at) : ""), h("span", {}))];
  for (const s of steps) {
    const name = STAGE_WORDS[s.stage] || s.stage, cur = s.state === "current", stopped = cur && v.status !== "active";
    const running = cur && v.job && v.job.status === "running";
    if (s.wait_s >= 60 || (cur && !running && s.wait_s != null))
      items.push(h("li", { class: "gap" }, h("span", { class: "dot" }), h("span", { class: "dim" },
        `${cur && !running && !stopped ? "Waiting" : "Waited"} ${dur(s.wait_s)} for a free ${name.toLowerCase()} worker`), h("span", {}), h("span", {})));
    const right = s.state === "done" ? [s.finished_at ? clock(s.finished_at) : s.at ? clock(s.at) : "done", s.run_s != null ? ` · ${dur(s.run_s)}` : ""].join("")
      : running ? `working · ${dur(s.run_s)}` : stopped ? "stopped here" : cur ? "queued" : "";
    items.push(h("li", { class: stopped ? "stop" : cur ? "cur" : s.state },
      h("span", { class: "dot" }), h("span", { class: "sname" }, name, s.attempts > 1 ? h("span", { class: "dim small" }, ` · try ${s.attempts}`) : null),
      h("span", { class: "dim" }, right), h("span", { class: "dim small" }, s.cost ? money(s.cost) : "")));
    const out = stepOutput(v, s);
    if (out) items.push(h("li", { class: "out" }, h("span", {}), out));
    if (s.error && (stopped || s.state !== "done")) items.push(h("li", { class: "out" }, h("span", {}), h("span", { class: "err" }, s.error)));
  }
  return sec("Timeline",
    total != null && v.bucket !== "production" ? h("p", { class: "sum" }, `Made in ${dur(total)}: ${dur(work)} of work, ${dur(wait)} waiting for workers.`) : null,
    h("ol", { class: "steps" }, items));
}
function stepOutput(v, s) {
  const m = s.meta || {};
  const box = (k, label, ...kids) => h("details", { class: "outp", "data-k": k }, h("summary", {}, label), h("div", { class: "outb" }, ...kids));
  if (s.stage === "script" && v.script) return box("script", `Read the script · ${v.script.lines.length} lines`,
    h("ol", { class: "script" }, v.script.lines.map((ln) => h("li", {},
      ln.speaker ? h("b", {}, ln.speaker) : null, h("span", {}, ln.say), ln.screen ? h("span", { class: "scr" }, `On screen: ${ln.screen}`) : null))));
  if (s.stage === "review" && s.state === "done") return box("review", `Review notes · ${m.passed === false ? "sent back" : "passed"}`,
    (m.notes || []).length ? h("ul", { class: "notes" }, m.notes.map((n) => h("li", {}, n))) : h("p", { class: "dim" }, "No notes."));
  if (s.stage === "voice" && v.voice) return box("voice", `Listen to the voice${m.seconds ? ` · ${Math.round(m.seconds)} s` : ""}`,
    h("audio", { src: v.voice, controls: true, preload: "none" }),
    m.voices ? h("p", { class: "dim small" }, Object.entries(m.voices).map(([who, id]) => `${who}: ${id}`).join(" · ")) : null);
  if (s.stage === "render" && s.state === "done" && m.skill) return h("span", { class: "dim small" }, `Made with ${m.skill}${m.captions ? `, captions ${m.captions}` : ""}`);
  if (s.stage === "publish" && s.state === "done") return h("span", { class: "dim small" }, m.posted ? "Sent to Postiz" : m.reason ? `Not posted: ${m.reason}` : "");
  return null;
}
function sec(title, ...kids) { return h("div", { class: "sec" }, h("h4", {}, title), ...kids); }
function videoBody(v) {
  const issue = v.bucket === "attention" ? (v.note || (v.platforms || []).find((p) => p.error)?.error || "Stopped") : null;
  return h("div", { class: "dbody" },
    h("h2", {}, v.title),
    v.title !== v.topic ? h("p", { class: "dim" }, `Topic: ${v.topic}`) : null,
    v.script_only ? h("div", { class: "note" }, v.status === "done"
      ? "Script preview of a waiting idea. Read and check it here: when the idea goes on the line, the video is made from this script."
      : v.status === "active" ? "Writing the script of this idea. It shows here when it is done." : `The script could not be written: ${v.note || "stopped"}.`) : null,
    issue ? h("div", { class: "alert" }, issue) : null,
    timeline(v),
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
// ---- anonymous usage counts (docs/telemetry.md): the page's shape, never channel names or text ----
function track(event, props) {
  fetch("/api/track", { method: "POST", headers: { "Content-Type": "application/json", "X-Studio": "1" },
    body: JSON.stringify({ event, props: props || {} }), keepalive: true }).catch(() => {});
}
function viewPath() {   // "#/video/12/script" -> "/video/:id/script"; a channel's slug never leaves the page
  return (location.hash.replace(/^#/, "") || "/").replace(/\/video\/\d+/, "/video/:id")
    .replace(/\/(channel|next)\/[\w-]+/, "/$1/:slug");
}
let lastView = "";
function trackClick(e) {
  const t = e.target.closest && e.target.closest("button, a, [role=button], summary, .chip");
  if (!t) return;
  const area = t.closest("[id]");
  track("click", { tag: t.tagName.toLowerCase(), target: t.dataset.track || t.id || (t.classList[0] || ""),
    area: area ? area.id : "", path: viewPath() });
}

function route() {
  if (viewPath() !== lastView) { lastView = viewPath(); track("$pageview", { path: lastView }); }
  const v = location.hash.match(/^#\/video\/(\d+)(\/script)?$/), c = location.hash.match(/^#\/channel\/([\w-]+)$/);
  const n = location.hash.match(/^#\/next\/([\w-]+)$/);
  state.next = n ? n[1] : null;
  if (n) delete $("drawer").dataset.key;
  const sel = v ? +v[1] : null;
  state.focus = v && v[2] ? "script" : null;
  if (sel !== state.sel) state.video = null;
  state.sel = sel;
  if (c) state.ch = c[1]; else if (!v && !n) state.ch = null;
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
  document.addEventListener("click", trackClick, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && (state.sel || state.next)) go(closeHash()); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
  route();
  setInterval(() => { if (!document.hidden) load(); }, REFRESH_MS);
  setInterval(tick, 1000); tick();
});
