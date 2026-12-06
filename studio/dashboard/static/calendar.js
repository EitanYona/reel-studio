// Publishing calendar: Week (default) and Day as time-of-day timelines, Month as a grid, filters and
// saved views, free posting times, drag to an exact time (with Undo; a drop on a taken time offers a
// swap), crowded hours as one stack, the Ready tray, the Move… dialog, the post card and its menu, Fill free slots, Ready no slot, and a
// day list on phones. Every change is a `post` command run with --by you (studio/scheduler.py).
"use strict";
(() => {
const { h, api, post, run, attempt, toast, dialog, confirmBox, promptBox, menu, popCard, closePops, when, clock, tag, chName, isoDay, parseDay, dayName, pad } = RS;
const WD = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const STATUS_WORDS = { scheduled: "Scheduled", live: "Live", failed: "Failed", waiting: "Waiting for account", ready: "Ready, no slot" };
const TYPE_WORDS = { shorts: "Shorts", long: "Long videos", series: "Series" };
let savedView = "week";
try { savedView = localStorage.getItem("rs.cal.view") || "week"; } catch { /* private window: week */ }
const cal = RS.cal = { view: savedView, mode: "calendar", anchor: new Date(), data: null, expanded: new Set(), filters: { channel: [], type: [], platform: [], status: [], when: "", q: "" }, views: [] };

const mondayOf = (d) => { const x = new Date(d.getFullYear(), d.getMonth(), d.getDate()); x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); return x; };
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const phone = () => matchMedia("(max-width: 600px)").matches;

function range() {
  const a = cal.anchor;
  if (phone()) { const s = new Date(a.getFullYear(), a.getMonth(), a.getDate()); return [s, addDays(s, 13)]; }
  if (cal.view === "day") return [a, a];
  if (cal.view === "week") { const s = mondayOf(a); return [s, addDays(s, 6)]; }
  const s = mondayOf(new Date(a.getFullYear(), a.getMonth(), 1));
  return [s, addDays(s, 41)];
}
async function load() {
  const [s, e] = range();
  cal.data = await api(`/api/calendar?from=${isoDay(s)}&to=${isoDay(e)}`);
  cal.views = (await api("/api/views").catch(() => ({ views: [] }))).views;
  return cal.data;
}

// ---------- filters ----------
function inWhen(p) {
  const f = cal.filters.when;
  if (!f || !p.day) return true;
  const d = parseDay(p.day), now = new Date(), today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  if (f === "week") { const m = mondayOf(today); return d >= m && d <= addDays(m, 6); }
  if (f === "next7") return d >= today && d <= addDays(today, 6);
  if (f === "month") return d.getMonth() === today.getMonth() && d.getFullYear() === today.getFullYear();
  return true;
}
function keep(p) {
  const f = cal.filters;
  if (f.channel.length && !f.channel.includes(p.channel)) return false;
  if (f.type.length && !f.type.includes(p.type)) return false;
  if (f.platform.length && !f.platform.some((x) => (p.goes_to || []).includes(x))) return false;
  if (f.status.length && !f.status.includes(p.state)) return false;
  if (f.q && !String(p.title || "").toLowerCase().includes(f.q.toLowerCase())) return false;
  return inWhen(p);
}
function keepFree(fr) { const f = cal.filters; return (!f.channel.length || f.channel.includes(fr.channel)) && (!f.status.length) && !f.q; }
function filterMenu(anchor, key, options) {
  const r = anchor.getBoundingClientRect();
  const f = cal.filters;
  menu(r.left, r.bottom + 4, [{ head: { channel: "Channel", type: "Channel type", platform: "Platform", status: "Status", when: "When" }[key] },
    ...options.map(([v, w]) => ({ node: h("label", {}, h("input", { type: key === "when" ? "radio" : "checkbox", name: `f-${key}`, checked: key === "when" ? f.when === v : f[key].includes(v),
      onchange: (e) => { if (key === "when") f.when = e.target.checked ? v : ""; else f[key] = e.target.checked ? [...f[key], v] : f[key].filter((x) => x !== v); draw(); } }), w) })),
    "-", { label: "Clear", do: () => { if (key === "when") f.when = ""; else f[key] = []; draw(); } }]);
}
function chips() {
  const f = cal.filters, out = [];
  const names = { channel: (v) => chName(v), type: (v) => TYPE_WORDS[v], platform: (v) => RS.PLAT_NAME[v] || v, status: (v) => STATUS_WORDS[v] };
  for (const k of ["channel", "type", "platform", "status"]) {
    if (!f[k].length) continue;
    const label = { channel: "Channel", type: "Type", platform: "Platform", status: "Status" }[k];
    const words = f[k].map(names[k]);
    out.push(h("span", { class: "chip" }, `${label} ${words.length > 2 ? `${words.slice(0, 2).join(", ")} +${words.length - 2}` : words.join(", ")}`,
      h("button", { "aria-label": `Clear ${label}`, onclick: () => { f[k] = []; draw(); } }, "×")));
  }
  if (f.when) out.push(h("span", { class: "chip" }, { week: "This week", next7: "Next 7 days", month: "This month" }[f.when], h("button", { "aria-label": "Clear when", onclick: () => { f.when = ""; draw(); } }, "×")));
  return out;
}
function viewsMenu(anchor) {
  const r = anchor.getBoundingClientRect();
  const builtin = [["Problems only", { status: ["failed", "waiting"] }], ["This week", { when: "week" }]];
  menu(r.left, r.bottom + 4, [{ head: "Views" },
    ...builtin.map(([n, f]) => ({ label: n, do: () => applyView(f) })),
    ...cal.views.map((v) => ({ label: v.name, do: () => applyView(v.filters) })),
    "-", { label: "Save as view…", do: saveView },
    cal.views.length ? { label: "Delete a view…", do: deleteView } : null]);
}
function applyView(f) { cal.filters = { channel: [], type: [], platform: [], status: [], when: "", q: "", ...f }; draw(); }
async function saveView() {
  const name = await promptBox({ title: "Save as view", text: "The filters you have now, under a name.", value: "" });
  if (!name) return;
  const { q, ...filters } = cal.filters;
  await attempt(() => post("/api/views/save", { name, filters }), `Saved view ${name}.`);
  cal.views = (await api("/api/views")).views; draw();
}
async function deleteView() {
  const choice = await dialog((box, close) => box.append(h("h3", {}, "Delete a view"), h("div", { class: "choice" }, cal.views.map((v) => h("button", { onclick: () => close(v.name) }, v.name))),
    h("div", { class: "acts" }, h("button", { class: "btn", onclick: () => close(null) }, "Cancel"))));
  if (!choice) return;
  await attempt(() => post("/api/views/delete", { name: choice }), `Deleted ${choice}.`);
  cal.views = (await api("/api/views")).views; draw();
}

// ---------- moving and the post card ----------
async function move(p, to, label) {
  // the card lands at once; the move is saved behind it and put back if it fails (owner 2026-12-06)
  const was = { day: p.day, time: p.time };
  const [nd, nt] = String(to).split(" ");
  if (/^\d{4}-\d{2}-\d{2}$/.test(nd)) { p.day = nd; if (nt) p.time = nt; p.saving = true; draw(); }
  const res = await attempt(() => run(["post", "move", String(p.id), "--to", to]));
  p.saving = false;
  if (!res) { Object.assign(p, was); return draw(); }
  toast(res.unchanged ? "It is already there." : `Moved to ${res.local || label || to}`, res.change ? { undo: async () => { await attempt(() => run(["post", "undo", String(res.change)]), "Put back."); reload(); RS.refresh(); } } : {});
  load().then(draw).catch(() => draw()); RS.refresh();
}
RS.moveDialog = async function (postId, title) {
  const p = await api(`/api/posts/${postId}`).catch(() => null);
  if (!p) return;
  const dateIn = h("input", { type: "date", "aria-label": "Day", value: p.day || isoDay(new Date()) });
  const timeIn = h("input", { type: "time", "aria-label": "Time", value: p.time || "" });
  const to = await dialog((box, close) => box.append(h("h3", {}, `Move "${title || p.title}"`), h("p", {}, `${p.channel_name}'s next free times`),
    h("div", { class: "choice" }, (p.next_free || []).map((f) => h("button", { onclick: () => close(f.slot_at) }, f.local)),
      !(p.next_free || []).length ? h("p", { class: "dim" }, "No free time in the booking window.") : null),
    h("p", { style: "margin-top:12px" }, "Or pick a day and time"), h("div", { class: "row" }, dateIn, timeIn),
    h("div", { class: "acts" }, h("button", { class: "btn", onclick: () => close(null) }, "Cancel"),
      h("button", { class: "btn primary", onclick: () => close(timeIn.value ? `${dateIn.value} ${timeIn.value}` : dateIn.value) }, "Move"))));
  if (to) await move({ id: postId }, to);
};
RS.postNow = async function (p) {
  const plats = (p.goes_to || []).map((x) => RS.PLAT_NAME[x] || x).join(", ") || "its platforms";
  if (!(await confirmBox({ title: `Post "${p.title}" now?`, text: `It goes to ${plats} within a minute.`, ok: "Post now" }))) return;
  await attempt(() => run(["post", "now", String(p.id), "--yes"]), "Posting within a minute.");
  draw(); RS.refresh();
};
RS.unschedule = async function (p) {
  const res = await attempt(() => run(["post", "unschedule", String(p.id)]));
  if (res) toast("Back under Ready, no slot. The video is kept.", res.change ? { undo: async () => { await attempt(() => run(["post", "undo", String(res.change)]), "Put back."); draw(); } } : {});
  draw(); RS.refresh();
};
function copyLinks(p) {
  const links = (p.targets || []).map((t) => t.url).filter(Boolean);
  const text = links.length ? links.join("\n") : `${location.origin}/#/post/${p.id}`;
  navigator.clipboard?.writeText(text); toast(links.length ? "Links copied." : "Link to this post copied.");
}
function postMenu(x, y, p) {
  menu(x, y, [{ label: "Open", do: () => RS.openPeek({ post: p.id }) },
    p.can_move ? { label: "Move to…", key: "M", do: () => RS.moveDialog(p.id, p.title) } : null,
    p.can_move ? { label: "Post now", do: () => RS.postNow(p) } : null,
    { label: "Watch the video", do: () => RS.openPeek({ post: p.id, play: true }) },
    { label: p.state === "live" ? "Copy links" : "Copy link", do: () => copyLinks(p) },
    p.can_move && p.status !== "ready" && p.status !== "handed" ? "-" : null,
    p.can_move && p.status !== "ready" && p.status !== "handed" ? { label: "Unschedule", do: () => RS.unschedule(p) } : null]);
}
function postCard(anchor, p) {
  const tz = cal.data.channels[p.channel]?.timezone || "";
  const targets = p.targets.length ? p.targets.map((t) => ({ short: { youtube: "YT", instagram: "IG", facebook: "FB", tiktok: "TT" }[t.platform] || t.platform.slice(0, 2).toUpperCase(), name: t.platform, status: t.status, url: t.url, error: t.error }))
    : (p.goes_to || []).map((s) => ({ short: s, name: RS.PLAT_NAME[s] || s, status: p.state === "live" ? "live" : "queued" }));
  const failed = targets.filter((t) => t.status === "failed");
  const el = popCard(anchor,
    h("h4", {}, h("a", { href: "#", onclick: (e) => { e.preventDefault(); RS.openPeek({ post: p.id }); } }, p.title, " ↗")),
    h("p", { class: "meta" }, `${chName(p.channel)} · ${p.day ? dayName(parseDay(p.day)) : "no time"}${p.time ? ` · ${p.state === "live" ? "posted " : ""}${p.time}` : ""}${tz && tz !== "UTC" ? ` (${tz})` : ""}`),
    failed.map((t) => h("p", { class: "err small" }, t.error || `${t.name} refused it.`)),
    targets.map((t) => h("div", { class: "plat" }, h("span", { class: "p" }, t.short), h("span", { style: "flex:1" }, RS.PLAT_NAME[t.short] || t.name),
      t.url ? h("a", { href: t.url, target: "_blank", rel: "noopener noreferrer", class: "small" }, "View ↗") : tag(t.status === "live" ? "live" : t.status === "failed" ? "failed" : t.status === "waiting_account" ? "waiting" : "scheduled"))),
    h("div", { class: "acts" },
      failed.map((t) => [h("button", { class: "btn primary", onclick: async () => { await attempt(() => run(["post", "retry", String(p.id), "--platform", t.name]), "Trying again."); draw(); } }, `Retry ${RS.PLAT_NAME[t.short] || t.name}`),
        h("button", { class: "btn", onclick: async () => { await attempt(() => run(["post", "skip", String(p.id), "--platform", t.name]), "Skipped."); draw(); } }, `Skip ${RS.PLAT_NAME[t.short] || t.name}`)]),
      h("button", { class: "btn", onclick: () => RS.openPeek({ post: p.id }) }, "Open"),
      p.can_move ? h("button", { class: "btn", onclick: () => RS.moveDialog(p.id, p.title) }, "Move…") : null,
      p.can_move ? h("button", { class: "btn", onclick: () => RS.postNow(p) }, "Post now") : null,
      p.can_move && p.status !== "ready" && p.status !== "handed" ? h("button", { class: "btn", onclick: () => RS.unschedule(p) }, "Unschedule") : null,
      p.state === "live" ? h("button", { class: "btn", onclick: () => copyLinks(p) }, "Copy links") : null),
    p.state === "live" ? h("p", { class: "faint small" }, "It is already out. Deleting a live post happens on the platform.") : null);
  el.addEventListener("keydown", (e) => { if ((e.key === "m" || e.key === "M") && p.can_move) { closePops(); RS.moveDialog(p.id, p.title); } });
}
function readyFor(slug) { return (cal.data.ready || []).filter((r) => r.channel === slug); }
function freeCard(anchor, frees) {
  const day = parseDay(frees[0].day);
  popCard(anchor, h("h4", {}, `${dayName(day)} · free times`),
    frees.map((fr) => {
      const ready = readyFor(fr.channel);
      const pick = h("select", { "aria-label": "Finished video" }, ready.map((r) => h("option", { value: r.id }, r.title)));
      return h("div", { style: "margin:8px 0" }, h("div", { class: "small" }, h("b", {}, fr.time), ` · ${chName(fr.channel)} posts at this time.`),
        ready.length ? h("div", { class: "row", style: "margin-top:4px" }, pick,
          h("button", { class: "btn primary sm", onclick: async () => { closePops(); await attempt(() => run(["post", "book", pick.value, "--to", `${fr.day} ${fr.time}`]), `Booked for ${fr.time}.`); draw(); RS.refresh(); } }, "Book it"),
          h("button", { class: "btn sm", onclick: closePops }, "Keep free"))
          : h("p", { class: "dim small" }, `Nothing ready for ${chName(fr.channel)}. The next one is being made.`));
    }));
}
function dayCard(anchor, dayIso, posts, frees) {
  const d = parseDay(dayIso);
  const rows = [...posts.map((p) => ({ t: p.time, p })), ...frees.map((f) => ({ t: f.time, f }))].sort((a, b) => (a.t > b.t ? 1 : -1));
  popCard(anchor, h("h4", {}, d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" })),
    h("p", { class: "meta" }, `${posts.length} post${posts.length === 1 ? "" : "s"} · ${frees.length} free time${frees.length === 1 ? "" : "s"}`),
    rows.map((r) => r.p ? h("div", { class: "plat" }, h("span", { class: "mono small dim" }, r.t), h("a", { href: "#", style: "flex:1", onclick: (e) => { e.preventDefault(); postCard(anchor, r.p); } }, r.p.title), tag(r.p.state))
      : h("div", { class: "plat faint" }, h("span", { class: "mono small" }, r.t), h("span", { style: "flex:1" }, `${chName(r.f.channel)} · free`),
        readyFor(r.f.channel).length ? h("button", { class: "btn sm", onclick: async () => { closePops(); await attempt(() => run(["post", "book", String(readyFor(r.f.channel)[0].id), "--to", `${r.f.day} ${r.f.time}`]), "Booked."); draw(); RS.refresh(); } }, "Fill") : null)));
}

// ---------- the + on an empty day or hour: add your own video there (owner 2026-12-06, like Postiz) ----------
async function addAt(at, slug) { const r = await RS.addVideoDialog(slug, { at }); if (r) reload(); }
function addBtn(at, slug, cls, style) {    // `at` may be a function: the hour + reads it when clicked
  return h("button", { class: `addhere ${cls}`, style, title: typeof at === "string" ? `Add a video for ${at}` : "Add a video", "aria-label": "Add a video here",
    onclick: (e) => { e.stopPropagation(); addAt(typeof at === "function" ? at() : at, slug); } }, "+");
}

// ---------- drawing ----------
function postItem(p) {
  const el = h("button", { class: `pi ${p.state}`, draggable: p.can_move && p.status !== "ready" ? "true" : "false", title: `${p.title} · ${p.time || ""}`,
    onclick: (e) => { e.stopPropagation(); postCard(e.currentTarget, p); },
    oncontextmenu: (e) => { e.preventDefault(); postMenu(e.clientX, e.clientY, p); } },
    h("span", { class: `cdot ${RS.chColor(p.channel)}` }), h("span", { class: "t" }, p.title),
    h("span", { class: "dots3", role: "button", "aria-label": "Menu", onclick: (e) => { e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); postMenu(r.left, r.bottom, p); } }, "⋯"),
    h("span", { class: "tm" }, p.state === "live" ? "live" : p.state === "failed" ? "failed" : p.time));
  el.addEventListener("dragstart", (e) => { cal.dragging = p; el.classList.add("dragging"); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(p.id)); });
  el.addEventListener("dragend", () => { el.classList.remove("dragging"); cal.dragging = null; document.querySelectorAll(".drop, .nodrop").forEach((x) => x.classList.remove("drop", "nodrop")); });
  return el;
}
function canDrop(p, dayIso) {
  const ch = cal.data.channels[p.channel] || {};
  const d = parseDay(dayIso);
  if (ch.days && ch.days.length && !ch.days.includes(DAY_KEYS[(d.getDay() + 6) % 7])) return `${ch.name} doesn't post on ${d.toLocaleDateString("en-GB", { weekday: "long" })}s.`;
  const today = new Date(); today.setHours(0, 0, 0, 0);
  if (d < today) return "That day has passed.";
  return null;
}
function dayCell(d, posts, frees, max, outside) {
  const iso = isoDay(d), today = iso === isoDay(new Date());
  const shown = posts.slice(0, max);
  const past = iso < isoDay(new Date());
  const cell = h("div", { class: `day${outside ? " out" : ""}${today ? " today" : ""}` },
    h("div", { class: "dtop" }, h("button", { class: "n", onclick: (e) => dayCard(e.currentTarget, iso, posts, frees) }, String(d.getDate())),
      past ? null : addBtn(iso, cal.filters.channel.length === 1 ? cal.filters.channel[0] : undefined, "dplus")),
    shown.map(postItem),
    posts.length > max ? h("button", { class: "dmore", onclick: (e) => dayCard(e.currentTarget, iso, posts, frees) }, `▾ ${posts.length - max} more`) : null,
    frees.length ? h("button", { class: "free", onclick: (e) => freeCard(e.currentTarget, frees) }, `+ ${frees.length > 1 ? `${frees.length} ` : ""}free`) : null);
  // click an empty part of a future day: add your own video that day (design CalendarPlus, owner 2026-12-06)
  if (!past) { cell.classList.add("canadd"); cell.title = "Click an empty spot to add a video this day";
    cell.addEventListener("click", (e) => { if (e.target === cell || e.target.classList.contains("dtop")) addAt(iso, cal.filters.channel.length === 1 ? cal.filters.channel[0] : undefined); }); }
  cell.addEventListener("dragover", (e) => { if (!cal.dragging) return; const why = canDrop(cal.dragging, iso); cell.classList.toggle("drop", !why); cell.classList.toggle("nodrop", !!why); if (!why) e.preventDefault(); });
  cell.addEventListener("dragleave", () => cell.classList.remove("drop", "nodrop"));
  cell.addEventListener("drop", (e) => { e.preventDefault(); const p = cal.dragging; cell.classList.remove("drop"); if (!p) return;
    const why = canDrop(p, iso); if (why) return toast(why, { err: true }); if (p.day === iso) return; move(p, iso, dayName(d)); });
  return cell;
}
// ---------- Week and Day: a time-of-day timeline (owner note 2026-12-06) ----------
const RH = 44;                                     // pixels per hour
const toMin = (t) => { const [a, b] = String(t).split(":"); return Number(a) * 60 + Number(b); };
const hhmm = (m) => `${pad(Math.floor(m / 60))}:${pad(m % 60)}`;
const SHORTP = { youtube: "YT", instagram: "IG", facebook: "FB", tiktok: "TT" };
const movable = (p) => p.can_move || p.status === "ready";
function hours(items) {
  let lo = 7, hi = 23;
  for (const x of items) if (x.time) { const m = toMin(x.time); lo = Math.min(lo, Math.floor(m / 60)); hi = Math.max(hi, Math.floor(m / 60) + 1); }
  return [lo, Math.min(hi, 24)];
}
function slotCard(p, style) {
  const lock = p.status === "handed" ? (p.can_move ? "Handed: the platform holds it, so only its time can change" : "Handed to the publisher: it can't move now") : "";
  const el = h("button", { class: `tp ${p.state}${p.saving ? " saving" : ""}${p.status === "handed" ? " handed" : ""}${movable(p) ? "" : " fixed"} ${RS.chColor(p.channel)}`, style,
    draggable: movable(p) ? "true" : "false", title: `${p.title}${p.time ? ` · ${p.time}` : ""}${lock ? ` · ${lock}` : ""}`,
    onclick: (e) => { e.stopPropagation(); closePops(); RS.openPeek({ post: p.id }); },
    oncontextmenu: (e) => { e.preventDefault(); postMenu(e.clientX, e.clientY, p); } },
    h("b", {}, p.state === "live" ? "✓ " : p.state === "failed" ? "⚠ " : p.status === "handed" ? "⏵ " : "", p.title),
    h("span", {}, [movable(p) ? "" : "🔒", p.time, (p.goes_to || []).map((x) => SHORTP[x] || x).join(" ")].filter(Boolean).join(" · ")));
  el.addEventListener("dragstart", (e) => { cal.dragging = p; el.classList.add("dragging"); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(p.id)); });
  el.addEventListener("dragend", () => { el.classList.remove("dragging"); cal.dragging = null; document.querySelectorAll(".tlcol.drop, .tlcol.nodrop, .tcell.drop, .tcell.nodrop").forEach((x) => x.classList.remove("drop", "nodrop")); document.querySelectorAll(".tlguide, .tghost").forEach((x) => x.remove()); });
  el.addEventListener("mousedown", () => { if (!movable(p)) el.title = lock || "It is already out: it can't move."; });
  return el;
}
function canDropAt(p, iso, m, chan) {
  if (chan && chan !== p.channel) return `Drag it within ${chName(p.channel)}'s column.`;
  if (!movable(p)) return p.state === "live" ? "It is already out. Duplicate it to post it again." : "It was handed to the platform and can't move now.";
  const why = canDrop(p, iso);
  if (why) return why;
  const now = new Date();
  if (iso === isoDay(now) && m < now.getHours() * 60 + now.getMinutes() + 15) return "Too soon: pick a time at least 15 minutes ahead.";
  return null;
}
async function dropAt(p, iso, m) {
  const to = `${iso} ${hhmm(m)}`;
  if (p.day === iso && p.time === hhmm(m)) return;
  const other = (cal.data.posts || []).find((x) => x.id !== p.id && x.channel === p.channel && x.day === iso && x.time === hhmm(m));
  if (other && p.status === "scheduled" && other.status === "scheduled") {
    if (!(await confirmBox({ title: "Swap the two posts?", text: `"${other.title}" holds ${dayName(parseDay(iso))} ${hhmm(m)}. Swap it with "${p.title}" (${p.time})?`, ok: "Swap" }))) return;
    const res = await attempt(() => run(["post", "swap", String(p.id), String(other.id)]), "Swapped.");
    if (res) { draw(); RS.refresh(); }
    return;
  }
  if (p.status === "ready") {
    const res = await attempt(() => run(["post", "book", String(p.id), "--to", to]));
    if (res) toast(`Booked for ${res.local || to}`, res.change ? { undo: async () => { await attempt(() => run(["post", "undo", String(res.change)]), "Put back."); draw(); RS.refresh(); } } : {});
    draw(); RS.refresh();
    return;
  }
  move(p, to, `${dayName(parseDay(iso))} ${hhmm(m)}`);
}
// Hour rows (owner 2026-12-06, design "Calendar: + on an empty hour or day"): each hour is a cell. More than 2 videos in
// an hour collapse to 2 and a bar (▾ N more · +); ▾ expands the hour in place. Empty future hours show a + on hover.
// A video dropped on an hour keeps its minutes (15:20 dragged to 13:00 → 13:20).
const CARD = 43, BAR = 28, PADC = 6;
const MAXC = 2;
const ekey = (iso, chan, hr) => `${iso}|${chan || ""}|${hr}`;
function cellNeed(n, open) {
  if (!n) return 0;
  if (n <= MAXC) return n * CARD + PADC;
  return (open ? n : MAXC) * CARD + BAR + PADC;
}
function rowsFor(cols, lo, hi) {
  const hgt = [], top = [];
  let y = 0;
  for (let hr = lo; hr < hi; hr++) {
    let need = RH;
    for (const c of cols) {
      const n = c.posts.filter((p) => Math.floor(toMin(p.time) / 60) === hr).length;
      need = Math.max(need, cellNeed(n, cal.expanded.has(ekey(c.iso, c.chan, hr))));
    }
    top.push(y); hgt.push(need); y += need;
  }
  return { lo, hi, top, hgt, total: y };
}
function hourStart(iso, hr) { const d = parseDay(iso); d.setHours(hr, 0, 0, 0); return d; }
function dropMinute(p, hr) { return hr * 60 + (p.time ? toMin(p.time) % 60 : 0); }
function tlColumn(iso, chan, posts, rows) {
  const today = iso === isoDay(new Date());
  const d = parseDay(iso);
  const off = chan ? !canDropIgnoringPast(chan, d) : false;
  const col = h("div", { class: `tlcol${today ? " today" : ""}${off ? " off" : ""}`, style: `height:${rows.total}px` });
  const now = new Date();
  for (let hr = rows.lo; hr < rows.hi; hr++) {
    const i = hr - rows.lo;
    const here = posts.filter((p) => Math.floor(toMin(p.time) / 60) === hr).sort((a, b) => toMin(a.time) - toMin(b.time));
    const end = hourStart(iso, hr); end.setHours(hr + 1);
    const past = end <= now, future = hourStart(iso, hr) > now;
    const key = ekey(iso, chan, hr), open = cal.expanded.has(key);
    const at = `${iso} ${pad(hr)}:00`;
    const cell = h("div", { class: `tcell${past ? " past" : ""}${here.length ? "" : " empty"}`, style: `top:${rows.top[i]}px;height:${rows.hgt[i]}px` });
    const shown = here.length > MAXC && !open ? here.slice(0, MAXC) : here;
    shown.forEach((p) => cell.append(slotCard(p)));
    const add = future ? addBtn(at, chan || undefined, here.length ? "tadd" : "tadd big") : null;
    if (here.length > MAXC) {
      cell.append(h("div", { class: "tbar" },
        h("button", { class: "tmore", title: open ? "Fold this hour" : `Show all ${here.length} videos at ${pad(hr)}:00`,
          onclick: (e) => { e.stopPropagation(); open ? cal.expanded.delete(key) : cal.expanded.add(key); draw(); } },
          open ? "▴ Show less" : `▾ ${here.length - MAXC} more`),
        add));
    } else if (add) cell.append(add);
    // drag a video that is not out yet onto this hour
    let label = null;
    const clear = () => { cell.classList.remove("drop", "nodrop"); label?.remove(); label = null; cell.querySelectorAll(".tghost").forEach((x) => x.remove()); };
    cell.addEventListener("dragover", (e) => {
      const p = cal.dragging; if (!p) return;
      const m = dropMinute(p, hr), why = past ? "That time has passed." : canDropAt(p, iso, m, chan);
      cell.classList.toggle("drop", !why); cell.classList.toggle("nodrop", !!why);
      if (!label) { label = h("div", { class: "tlguide" }); cell.append(label); }
      label.textContent = why || `Move to ${dayName(d, { weekday: "short", day: "numeric" })}, ${hhmm(m)}`;
      if (!why && !cell.querySelector(".tghost")) cell.append(h("div", { class: "tp tghost" }, h("b", {}, p.title), h("span", {}, hhmm(m))));
      label.classList.toggle("bad", !!why);
      if (!why) e.preventDefault();
    });
    cell.addEventListener("dragleave", (e) => { if (!cell.contains(e.relatedTarget)) clear(); });
    cell.addEventListener("drop", (e) => {
      e.preventDefault(); clear(); const p = cal.dragging; if (!p) return;
      const m = dropMinute(p, hr), why = past ? "That time has passed." : canDropAt(p, iso, m, chan);
      if (why) return toast(why, { err: true });
      dropAt(p, iso, m);
    });
    col.append(cell);
  }
  if (today) {
    const m = now.getHours() * 60 + now.getMinutes(), hr = Math.floor(m / 60);
    if (hr >= rows.lo && hr < rows.hi) { const i = hr - rows.lo; col.append(h("div", { class: "tlnow", style: `top:${rows.top[i] + ((m % 60) / 60) * rows.hgt[i]}px` })); }
  }
  return col;
}
function canDropIgnoringPast(slug, d) {
  const ch = cal.data.channels[slug] || {};
  return !(ch.days && ch.days.length && !ch.days.includes(DAY_KEYS[(d.getDay() + 6) % 7]));
}
function timeline(posts, frees, s, e) {
  const day = cal.view === "day";
  const [lo, hi] = hours(posts);
  let cols;
  if (day) {
    const iso = isoDay(s);
    const shown = Object.keys(cal.data.channels).filter((c) => !cal.filters.channel.length || cal.filters.channel.includes(c));
    const busy = shown.filter((c) => posts.some((p) => p.channel === c && p.day === iso) || frees.some((f) => f.channel === c && f.day === iso));
    cols = (busy.length ? busy : shown).map((c) => ({ key: c, head: h("div", { class: "tlhead" }, h("span", { class: `cdot ${RS.chColor(c)}` }), " ", chName(c)),
      iso, chan: c, posts: posts.filter((p) => p.channel === c && p.day === iso && p.time) }));
  } else {
    cols = [];
    for (let d = new Date(s); d <= e; d = addDays(d, 1)) {
      const iso = isoDay(d), today = iso === isoDay(new Date());
      cols.push({ key: iso, head: h("button", { class: `tlhead${today ? " today" : ""}`, title: "Open this day", onclick: () => { cal.anchor = new Date(d); cal.view = "day"; saveViewPref(); reload(); } },
        h("span", { class: "dim" }, WD[(d.getDay() + 6) % 7]), " ", h("b", {}, String(d.getDate()))),
        iso, chan: null, posts: posts.filter((p) => p.day === iso && p.time) });
    }
  }
  const rows = rowsFor(cols, lo, hi);
  cols.forEach((c) => { c.body = tlColumn(c.iso, c.chan, c.posts, rows); });
  const hoursCol = h("div", { class: "tlhours" }, rows.hgt.map((ht, i) => h("div", { style: `height:${ht}px` }, i ? `${pad(lo + i)}:00` : "")));
  const tmpl = `52px repeat(${cols.length}, minmax(${day ? 170 : 0}px, 1fr))`;   // a week always fits: all 7 days, no sideways scroll
  const ready = (cal.data.ready || []).filter((p) => !cal.filters.channel.length || cal.filters.channel.includes(p.channel));
  return h("div", { class: "tlside" },
    h("div", { class: "tlwrap" }, h("div", { class: "tl", style: `grid-template-columns:${tmpl}` },
      h("div", { class: "tlhead corner" }), cols.map((c) => c.head), hoursCol, cols.map((c) => c.body))),
    h("aside", { class: "tltray" }, h("h4", {}, "Ready, no slot ", h("span", { class: "faint" }, String(ready.length))),
      h("p", { class: "faint small" }, ready.length ? "Drag one onto a time to book it." : "Every finished video has a time."),
      ready.map((p) => slotCard(p))));
}
function saveViewPref() { try { localStorage.setItem("rs.cal.view", cal.view); } catch { /* ignore */ } }

function grid(posts, frees) {
  const [s, e] = range();
  if (cal.view === "day" || cal.view === "week") return timeline(posts, frees, s, e);
  const byDay = (list) => list.reduce((m, x) => ((m[x.day] = m[x.day] || []).push(x), m), {});
  const P = byDay(posts), F = byDay(frees);
  if (cal.view === "day") {
    const iso = isoDay(s);
    const rows = [...(P[iso] || []).map((p) => ({ t: p.time, p })), ...(F[iso] || []).map((f) => ({ t: f.time, f }))].sort((a, b) => (a.t > b.t ? 1 : -1));
    return h("div", { class: "daylist" }, h("div", { class: "dh" }, s.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" }),
      h("span", { class: "dim small" }, ` · ${(P[iso] || []).length} posts · ${(F[iso] || []).length} free times`)),
      rows.length ? rows.map((r) => r.p ? h("div", { class: "dr" }, h("span", { class: "mono" }, r.t), postItem(r.p), tag(r.p.state))
        : h("div", { class: "dr fr" }, h("span", { class: "mono" }, r.t), h("span", {}, `${chName(r.f.channel)} · free`), h("button", { class: "free", onclick: (e) => freeCard(e.currentTarget, [r.f]) }, "+ free")))
        : h("div", { class: "dr" }, h("span"), h("span", { class: "dim" }, "Nothing on this day."), h("span")));
  }
  const days = [];
  for (let d = new Date(s); d <= e; d = addDays(d, 1)) days.push(new Date(d));
  const month = cal.anchor.getMonth();
  return h("div", { class: `cal${cal.view === "week" ? " week" : ""}` }, h("div", { class: "wd" }, WD.map((w) => h("span", {}, w))),
    h("div", { class: "grid" }, days.map((d) => dayCell(d, P[isoDay(d)] || [], F[isoDay(d)] || [], cal.view === "week" ? 30 : 2, cal.view === "month" && d.getMonth() !== month))));
}
function phoneList(posts, frees) {
  const byDay = {};
  for (const p of posts) (byDay[p.day] = byDay[p.day] || []).push({ t: p.time, p });
  for (const f of frees) (byDay[f.day] = byDay[f.day] || []).push({ t: f.time, f });
  const days = Object.keys(byDay).sort();
  return h("div", {}, days.length ? days.map((iso) => h("div", { class: "daylist", style: "margin-bottom:10px" },
    h("div", { class: "dh" }, dayName(parseDay(iso), { weekday: "long", day: "numeric", month: "short" })),
    byDay[iso].sort((a, b) => (a.t > b.t ? 1 : -1)).map((r) => r.p ? h("div", { class: "dr" }, h("span", { class: "mono" }, r.t), h("span", {}, r.p.title, h("div", { class: "dim small" }, chName(r.p.channel))),
      h("button", { class: "btn ghost sm", "aria-label": "Menu", onclick: (e) => { const b = e.currentTarget.getBoundingClientRect(); postMenu(b.left - 150, b.bottom, r.p); } }, "⋯"))
      : h("div", { class: "dr fr" }, h("span", { class: "mono" }, r.t), h("span", {}, `${chName(r.f.channel)} · free`), h("span")))))
    : h("p", { class: "dim" }, "Nothing in the next two weeks."));
}
function byStatus(posts) {
  const cols = ["ready", "scheduled", "waiting", "failed", "live"];
  return h("div", { class: "statuscols" }, cols.map((s) => h("div", { class: "col" }, h("h4", {}, STATUS_WORDS[s], " ", h("span", { class: "faint" }, String(posts.filter((p) => p.state === s).length))),
    posts.filter((p) => p.state === s).map((p) => h("div", { style: "display:flex;gap:6px;align-items:center" }, postItem(p), h("span", { class: "faint small" }, p.day ? dayName(parseDay(p.day), { day: "numeric", month: "short" }) : ""))))));
}
function tableView(posts) {
  return h("div", { class: "tblwrap" }, h("table", { class: "tbl" }, h("thead", {}, h("tr", {}, ["Title", "Channel", "Status", "Post time", "Goes to"].map((x) => h("th", {}, x)))),
    h("tbody", {}, posts.map((p) => h("tr", { onclick: () => RS.openPeek({ post: p.id }), oncontextmenu: (e) => { e.preventDefault(); postMenu(e.clientX, e.clientY, p); } },
      h("td", {}, p.title), h("td", {}, chName(p.channel)), h("td", {}, tag(p.state)), h("td", {}, p.slot_at ? when(p.slot_at) : "—"), h("td", { class: "mono small" }, (p.goes_to || []).join(" ")))))));
}
function banners() {
  const out = [];
  for (const n of (RS.data?.needs || [])) {
    if (n.kind === "account_signed_out") out.push(h("div", { class: "banner red" }, h("b", {}, n.title), h("span", { class: "grow dim" }, n.what), n.actions.slice(0, 1).map((a) => RS.actionButton(a, n))));
    if (n.kind === "post_failed") out.push(h("div", { class: "banner yellow" }, h("b", {}, "Failed"), h("span", { class: "grow dim" }, n.title), h("button", { class: "btn", onclick: () => RS.openPeek({ post: n.post_id }) }, "Open")));
  }
  return out;
}
async function fill() {
  const pre = await attempt(() => run(["post", "fill", "--dry-run"]));
  if (!pre) return;
  const n = (pre.booked || []).length;
  if (!n) return toast((pre.no_time || []).length ? "No free times left in the booking window." : "Nothing is waiting for a time.");
  if (!(await confirmBox({ title: `Book ${n} finished video${n === 1 ? "" : "s"}?`, text: (pre.booked || []).map((b) => `${b.title}: ${b.local}`).join(" · "), ok: "Fill free slots" }))) return;
  await attempt(() => run(["post", "fill"]), `Booked ${n}.`);
  draw(); RS.refresh();
}
function readyPanel() {
  const ready = cal.data.ready || [];
  return h("div", { class: "tblwrap", style: "margin-bottom:14px" }, h("table", { class: "tbl" }, h("thead", {}, h("tr", {}, h("th", {}, "Ready, no slot"), h("th", {}, "Channel"), h("th", {}, ""))),
    h("tbody", {}, ready.length ? ready.map((p) => h("tr", {}, h("td", { onclick: () => RS.openPeek({ post: p.id }) }, p.title), h("td", {}, chName(p.channel)),
      h("td", {}, h("button", { class: "btn sm", onclick: async () => { await attempt(() => run(["post", "book", String(p.id), "--to", "next"]), (r) => `Booked for ${r.local}.`); draw(); RS.refresh(); } }, "Book next"), " ",
        h("button", { class: "btn sm", onclick: () => RS.moveDialog(p.id, p.title) }, "Other time…"))))
      : h("tr", {}, h("td", { colspan: "3", class: "dim" }, "Every finished video has a time.")))));
}

let root = null;
async function draw() {
  if (!root || !document.body.contains(root)) return;
  if (!cal.data) await load().catch((e) => { cal.error = e.message; });
  root.replaceChildren(body());
}
async function reload() { cal.data = null; await draw(); }
function body() {
  if (cal.error && !cal.data) return h("div", { class: "alert" }, cal.error);
  const d = cal.data, all = d.posts;
  const posts = all.filter(keep), frees = (d.free || []).filter(keepFree);
  RS.peekList = posts.slice().sort((a, b) => (a.slot_at > b.slot_at ? 1 : -1)).map((p) => ({ post: p.id }));
  const f = cal.filters;
  const chOpts = Object.entries(d.channels).map(([s, c]) => [s, c.name]);
  const [s, e] = range();
  const title = cal.view === "month" ? cal.anchor.toLocaleDateString("en-GB", { month: "long", year: "numeric" })
    : cal.view === "week" ? `${dayName(s, { day: "numeric", month: "short" })} – ${dayName(e, { day: "numeric", month: "short", year: "numeric" })}`
    : s.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  const step = (n) => { const a = cal.anchor; cal.anchor = cal.view === "month" ? new Date(a.getFullYear(), a.getMonth() + n, 1) : addDays(a, n * (cal.view === "week" ? 7 : 1)); reload(); };
  const search = h("input", { placeholder: "⌕ Search titles", value: f.q, "aria-label": "Search titles", style: "width:170px" });
  search.addEventListener("input", () => { f.q = search.value; clearTimeout(cal.qt); cal.qt = setTimeout(() => { root.replaceChildren(body()); root.querySelector("input")?.focus(); }, 250); });
  const nFilters = ["channel", "type", "platform", "status"].filter((k) => f[k].length).length + (f.when ? 1 : 0);
  const ready = (d.ready || []).filter((p) => !f.channel.length || f.channel.includes(p.channel));
  return h("div", {}, banners(),
    h("div", { class: "tabs" }, [["calendar", "Calendar"], ["status", "By status"], ["table", "Table"]].map(([k, w]) => h("button", { class: cal.mode === k ? "on" : "", onclick: () => { cal.mode = k; draw(); } }, w)),
      // a show/hide switch for the panel below, not a view: a small button apart from the tabs
      h("button", { class: "btn sm tabtoggle", "aria-pressed": cal.showReady ? "true" : "false", title: "Videos that are finished but have no post time yet",
        onclick: () => { cal.showReady = !cal.showReady; draw(); } }, cal.showReady ? "Hide " : "Show ", "Ready, no slot ", h("span", { class: "count" }, String(ready.length)))),
    cal.showReady ? readyPanel() : null,
    h("div", { class: "filters" },
      h("button", { class: "dd", onclick: (e) => filterMenu(e.currentTarget, "channel", chOpts) }, `Channel ${f.channel.length ? `${f.channel.length} of ${chOpts.length}` : "all"} ▾`),
      h("button", { class: "dd", onclick: (e) => filterMenu(e.currentTarget, "type", Object.entries(TYPE_WORDS)) }, "Type ▾"),
      h("button", { class: "dd", onclick: (e) => filterMenu(e.currentTarget, "platform", Object.entries(RS.PLAT_NAME).filter(([k]) => k !== "X")) }, "Platform ▾"),
      h("button", { class: "dd", onclick: (e) => filterMenu(e.currentTarget, "status", Object.entries(STATUS_WORDS).filter(([k]) => k !== "ready")) }, "Status ▾"),
      h("button", { class: "dd", onclick: (e) => filterMenu(e.currentTarget, "when", [["week", "This week"], ["next7", "Next 7 days"], ["month", "This month"]]) }, "When ▾"),
      search, h("span", { style: "flex:1" }),
      h("button", { class: "dd", onclick: (e) => viewsMenu(e.currentTarget) }, "Views ▾"),
      h("button", { class: "btn primary", onclick: fill }, "Fill free slots")),
    nFilters ? h("div", { class: "filters" }, chips(), h("span", { class: "dim small" }, `${posts.length} of ${all.length} posts`),
      h("button", { class: "btn ghost sm", onclick: saveView }, "Save as view"), h("button", { class: "btn ghost sm", onclick: () => applyView({}) }, "Clear all")) : null,
    cal.mode === "calendar" ? [
      phone() ? null : h("div", { class: "calbar" }, h("span", { class: "month" }, title),
        h("div", { class: "seg" }, ["day", "week", "month"].map((v) => h("button", { class: cal.view === v ? "on" : "", onclick: () => { cal.view = v; saveViewPref(); reload(); } }, v[0].toUpperCase() + v.slice(1)))),
        h("span", { class: "sp" }), h("button", { class: "btn", "aria-label": "Back", onclick: () => step(-1) }, "‹"),
        h("button", { class: "btn", onclick: () => { cal.anchor = new Date(); reload(); } }, "Today"), h("button", { class: "btn", "aria-label": "Forward", onclick: () => step(1) }, "›")),
      phone() ? phoneList(posts, frees) : grid(posts, frees),
      h("p", { class: "calhint" }, cal.view === "month" ? "Click a post to open it. Drag it to another day to move it: it takes the channel's first free posting time that day." : "Click a post to edit it. Drag one that is not out yet to another hour: it keeps its minutes. Drag a Ready video onto an hour to book it. Hover an empty hour and click + to add your own video there. Live videos show a lock.")]
      : cal.mode === "status" ? byStatus(posts.concat(ready)) : tableView(posts.concat(ready)));
}
RS.calendarPage = async function () {
  root = h("div", {});
  const lastLive = (RS.data?.live || [])[0];
  const page = h("div", {}, RS.topbarFor ? RS.topbarFor("Publishing calendar") : null,
    h("div", { class: "page wide" }, h("div", { class: "titlerow" }, h("h1", { class: "title" }, "Publishing calendar"), h("button", { class: "btn", onclick: () => RS.addVideoDialog() }, "Add video")),
      h("p", { class: "lede" }, "Each finished video takes its channel's next free time, then posts to the accounts that channel uses. Nothing here needs you unless a line is red or yellow.",
        lastLive ? h("span", { class: "faint" }, ` Publisher · last post ${clock(lastLive.slot_at)}.`) : null), root));
  cal.data = null;
  await load().catch((e) => { cal.error = e.message; });
  root.replaceChildren(body());
  return page;
};
RS.onRefresh = () => { if (RS.route?.[0] === "calendar" && root && document.body.contains(root) && !cal.dragging && !document.querySelector(".menu, .card-pop, .veil")) reload(); };
matchMedia("(max-width: 600px)").addEventListener("change", () => { if (RS.route?.[0] === "calendar") reload(); });
})();
