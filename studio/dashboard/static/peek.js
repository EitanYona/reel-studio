// The side peek (a post or a video beside the page; Esc closes, ↑/↓ step, open as full page), the
// cover picker and captions, the channel page and Settings (Connections and the rest).
"use strict";
(() => {
const { h, api, post, run, attempt, toast, dialog, confirmBox, promptBox, menu, popCard, closePops, money, when, clock, len, tag, chName, STAGE_WORDS } = RS;
const PLATFORMS = [["youtube", "YouTube", "Title, privacy"], ["instagram", "Instagram", "Own caption · share to feed"], ["facebook", "Facebook", "Page caption"], ["tiktok", "TikTok", "Own caption"]];
const peek = document.getElementById("peek");
let current = null;

// Voice samples: fetched once per page load, in list order, so Play starts at once.
const voiceSamples = new Map();   // id -> Promise<blob URL>
function loadSample(id) {
  if (!voiceSamples.has(id)) {
    const p = fetch(`/api/voices/${encodeURIComponent(id)}/sample.mp3`).then(async (r) => {
      if (!r.ok) throw new Error((await r.text().catch(() => "")) || `HTTP ${r.status}`);
      return URL.createObjectURL(await r.blob());
    });
    p.catch(() => voiceSamples.delete(id));   // a failed one is tried again on the next click
    voiceSamples.set(id, p);
  }
  return voiceSamples.get(id);
}
async function preloadSamples(ids, alive) {
  for (const id of ids) {
    if (!alive()) return;
    await loadSample(id).catch(() => {});
  }
}

// ---------- the video panel (a story without a post yet) ----------
function sec(title, ...kids) { return h("div", { class: "sec" }, h("h4", {}, title), ...kids); }
function timeline(v) {
  const items = (v.steps || []).filter((s) => !v.script_only || s.state !== "todo").map((s) => {
    const cur = s.state === "current", stopped = cur && v.status !== "active", running = cur && v.job && v.job.status === "running";
    const right = s.state === "done" ? (s.finished_at ? clock(s.finished_at) : "done") : running ? "working" : stopped ? "stopped here" : cur ? (v.job?.reason || "queued") : "";
    return [h("li", { class: stopped ? "stop" : cur ? "cur" : s.state }, h("span", { class: "dot" }), h("span", {}, STAGE_WORDS[s.stage] || s.stage,
      s.attempts > 1 ? h("span", { class: "dim small" }, ` · try ${s.attempts}`) : null), h("span", { class: "dim" }, right), h("span", { class: "dim small" }, s.cost ? money(s.cost) : "")),
      s.error && (stopped || s.state !== "done") ? h("li", { class: "out" }, h("span"), h("span", { class: "err small" }, s.error)) : null];
  });
  return sec("Made", h("ol", { class: "steps" }, items));
}
function scriptBox(v) {
  if (!v.script) return null;
  return h("details", { class: "plat", "data-k": "script" }, h("summary", {}, `Read the script · ${v.script.lines.length} lines`),
    h("div", {}, h("ol", { class: "script" }, v.script.lines.map((ln) => h("li", {}, ln.speaker ? h("b", {}, `${ln.speaker}: `) : null, ln.say, ln.screen ? h("span", { class: "scr" }, `On screen: ${ln.screen}`) : null)))));
}
function videoPanel(v, opts) {
  const held = (RS.data?.needs || []).find((n) => n.story_id === v.id);
  const box = h("div", { class: "peekbody" },
    h("h2", {}, v.title),
    h("div", { class: "props" }, h("span", {}, "Status"), h("span", {}, tag(held ? "needs_you" : v.bucket === "production" ? "making" : v.bucket === "attention" ? "needs_you" : v.bucket || "making")),
      h("span", {}, "Channel"), h("span", {}, v.channel_name), v.episode ? [h("span", {}, "Episode"), h("span", {}, String(v.episode))] : null,
      v.slot_at ? [h("span", {}, "Post time"), h("span", {}, when(v.slot_at))] : null, h("span", {}, "AI cost"), h("span", {}, money(v.cost))),
    held ? h("div", { class: "note" }, h("b", {}, held.title), " ", held.what, h("div", { class: "row", style: "margin-top:8px" }, held.actions.map((a) => RS.actionButton(a.do === "open" && a.command ? { ...a, do: "run", open: null, label: "Approve" } : a, held)))) : null,
    v.bucket === "attention" && !held ? h("div", { class: "alert" }, v.note || "Stopped") : null,
    v.video ? h("div", { class: "player" }, h("video", { src: v.video, poster: v.cover || null, controls: true, preload: "metadata", autoplay: opts.play || null })) : null,
    scriptBox(v), timeline(v),
    v.caption ? sec("Caption", h("p", { style: "white-space:pre-wrap" }, v.caption)) : null,
    h("div", { class: "peekfoot" }, v.video ? h("a", { class: "btn", href: `${v.video}?download=1`, download: true }, "Download") : null,
      v.can_post && !held ? h("button", { class: "btn primary", onclick: async () => { if (await RS.postStory(v.id, v.title)) reopen(); } }, "Post it") : null,
      v.bucket === "ready" && !v.can_post && !held ? h("button", { class: "btn primary", onclick: async () => { await RS.bookStory(v.id, "next"); reopen(); } }, "Book the next free time") : null,
      v.status === "active" ? h("button", { class: "btn", onclick: () => RS.stopVideo(v.id, v.title) }, "Stop making it") : null));
  if (opts.focus === "script") setTimeout(() => { const d = box.querySelector("[data-k=script]"); if (d) { d.open = true; d.scrollIntoView({ block: "start" }); } }, 0);
  return box;
}

// ---------- the post panel ----------
function postPanel(p, opts) {
  const fails = (p.targets || []).filter((t) => t.status === "failed");
  const editable = p.can_edit ?? p.can_move;          // the cover: until the handoff
  const changeable = p.can_change ?? editable;        // caption, settings, platforms, delete: until it is live (owner 2026-12-06)
  const pname = (k) => (PLATFORMS.find(([x]) => x === k || (k || "").startsWith(x)) || [])[1] || k;
  const rel = p.release || { targets: [] };
  const handed = !!(rel.uploaded ?? p.status === "handed");   // a platform already has the video
  const nosend = handed ? ["--no-send"] : [];                  // uploaded: save as you type, send on leaving the field
  const sendNow = () => attempt(() => run(["post", "send", String(p.id)]), (r) => sent(r) || "Saved.");
  const sent = (r) => { const c = (r?.synced?.changed || []).map((x) => pname(x.platform)), k = r?.synced?.kept || [];
    if (k.length) setTimeout(() => toast(k.map((x) => `${pname(x.platform)}: ${x.reason}`).join(" · "), { err: true }), 400);
    return c.length ? `Saved and sent to ${c.join(", ")}.` : null; };
  const v = p.video || {};
  const status = p.targets?.length && fails.length ? `Failed on ${fails.length} of ${p.targets.length}` : null;
  const player = h("video", { src: v.url, poster: v.cover ? `${v.cover}?v=${Date.now()}` : null, controls: true, preload: "metadata", autoplay: opts.play || null });
  const strip = h("div", { class: "frames" }, h("span", { class: "dim small" }, "Loading frames…"));
  const coverNote = h("p", { class: "faint small" }, "Pick a frame or upload your own. Used on YouTube, Instagram and Facebook; TikTok takes a frame of the video only.");
  const loadFrames = async () => {
    const res = await run(["post", "frames", String(p.id), "--count", "6"]).catch((e) => ({ error: e.message }));
    if (res.error) { strip.replaceChildren(h("span", { class: "dim small" }, `No frames: ${res.error}`)); return; }
    const chosen = (res.cover || {}).frame_s;
    const upload = h("input", { type: "file", accept: "image/jpeg,image/png,image/webp", class: "hidden", onchange: async (e) => {
      const f = e.target.files[0]; if (!f) return;
      const ok = await attempt(() => post(`/api/posts/${p.id}/cover-file`, null, f), "Cover saved. TikTok still takes a frame of the video.");
      if (ok) { player.poster = `${v.cover || `/media/${p.story_id}/cover.jpg`}?v=${Date.now()}`; loadFrames(); }
    } });
    strip.replaceChildren(h("div", { style: "display:contents" }, res.frames.map((fr) => h("button", { class: Math.abs((chosen ?? -1) - fr.t) < 0.05 ? "on" : "", title: `Use the frame at ${fr.t} s`, disabled: !editable,
      onclick: async () => { const ok = await attempt(() => run(["post", "cover", String(p.id), "--frame", String(fr.t)]), `Cover: the frame at ${fr.t} s.`);
        if (ok) { player.poster = `/media/${p.story_id}/cover.jpg?v=${Date.now()}`; loadFrames(); } } },
      h("img", { src: fr.url, alt: `Frame at ${fr.t} s`, loading: "lazy" }), h("span", {}, len(fr.t)))),
      editable ? h("button", { class: "add", title: "Upload your own", onclick: () => upload.click() }, "+") : null, upload));
  };
  if (v.url) loadFrames(); else strip.replaceChildren(h("span", { class: "dim small" }, "No video yet."));

  const saveCaption = (platform) => {
    let t = null;
    return (e) => { clearTimeout(t); const text = e.target.value; t = setTimeout(() => {
      attempt(() => run(["post", "caption", String(p.id), "--text", text, ...(platform ? ["--platform", platform] : []), ...nosend]), (r) => sent(r) || (handed ? null : platform ? `Saved the ${platform} caption.` : "Caption saved."));
    }, 900); };
  };
  const plats = (p.platforms || []).map((x) => x.platform);
  const goes = PLATFORMS.filter(([k]) => !plats.length || plats.includes(k) || (k === "instagram" && plats.includes("instagram-standalone")));
  const lockedOn = (k) => { const t = (rel.targets || []).find((x) => x.platform === k || (k === "instagram" && x.platform.startsWith("instagram"))); return !!t && !(t.can || []).includes("caption"); };
  const stateOf = (k) => (p.targets || []).find((t) => t.platform === k)?.status;
  const tz = p.timezone || "UTC";
  const hist = p.history || [];
  // the post's own platforms and settings (post platforms / post settings; owner note 2026-12-06)
  const own = p.own || { platforms: null, settings: {} };
  let ownPlats = own.platforms || plats;
  const setPlat = async (k, on) => {
    const next = on ? [...new Set([...ownPlats, k])] : ownPlats.filter((x) => x !== k);
    if (!on && handed && !(await confirmBox({ title: `Take it off ${pname(k)}?`, text: "It was already uploaded there: it is deleted there before it goes live. It can't be added back to this post.", ok: "Take it off", danger: true }))) { reopen(); return; }
    const res = await attempt(() => run(["post", "platforms", String(p.id), "--only", next.join(",")]), (r) => sent(r) || `Goes to ${r.platforms.join(", ")}.`);
    if (res) ownPlats = res.platforms; else reopen();
  };
  const sset = (plat, flag, val) => attempt(() => run(["post", "settings", String(p.id), "--platform", plat, flag, val]), (r) => sent(r) || "Saved.");
  let typing = null;
  const typed = (plat, flag) => (e) => { clearTimeout(typing); const v = e.target.value;
    typing = setTimeout(() => handed ? attempt(() => run(["post", "settings", String(p.id), "--platform", plat, flag, v, "--no-send"])) : sset(plat, flag, v), 900); };
  const leave = handed ? { onchange: () => setTimeout(sendNow, 950) } : {};
  const S = (k) => (own.settings || {})[k] || {};
  const onoff = (b) => (b ? "on" : "off");
  const pick = (opts, v, on) => h("select", { disabled: !changeable, onchange: (e) => on(e.target.value) }, opts.map(([o, w]) => h("option", { value: o, selected: o === v }, w)));
  const box = (k, flag, label, on) => h("label", { class: "chk" }, h("input", { type: "checkbox", checked: on, disabled: !changeable, onchange: (e) => sset(k, flag, onoff(e.target.checked)) }), label);
  const settingsFor = (k) => {
    if (k === "youtube") return h("div", { class: "setgrid" },
      h("label", {}, "Title", h("input", { value: S(k).title || "", placeholder: p.title, maxlength: "100", disabled: !changeable, oninput: typed(k, "--title"), ...leave })),
      h("label", {}, "Privacy", pick([["public", "Public"], ["unlisted", "Unlisted"], ["private", "Private"]], S(k).privacy || "public", (v) => sset(k, "--privacy", v))),
      h("label", {}, "Tags", h("input", { value: (S(k).tags || []).join(", "), placeholder: "comma separated", disabled: !changeable, oninput: typed(k, "--tags"), ...leave })),
      box(k, "--made-for-kids", "Made for kids", !!S(k).made_for_kids));
    if (k === "tiktok") return h("div", { class: "setgrid" },
      h("label", {}, "Who can watch", pick([["everyone", "Everyone"], ["friends", "Friends"], ["followers", "Followers"], ["only-me", "Only me"]], S(k).privacy || "everyone", (v) => sset(k, "--privacy", v))),
      box(k, "--comments", "Comments", S(k).comments ?? true), box(k, "--duet", "Duet", !!S(k).duet), box(k, "--stitch", "Stitch", !!S(k).stitch));
    if (k === "facebook") return h("div", { class: "setgrid" },
      h("label", {}, "Title", h("input", { value: S(k).title || "", placeholder: p.title, disabled: !changeable, oninput: typed(k, "--title"), ...leave })));
    return null;
  };
  const events = [v.made ? `${clock(v.made)} Made` : null, ...hist.slice(-4).map((x) => `${new Date(x.at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })} ${x.by === "auto" ? "Rocco" : x.by === "claude" ? "Claude" : "You"}: ${x.action}${x.undone ? " (undone)" : ""}`)].filter(Boolean);
  return h("div", { class: "peekbody" },
    h("h2", {}, p.title),
    h("div", { class: "props" },
      h("span", {}, "Status"), h("span", {}, tag(p.state), status ? h("span", { class: "dim small" }, ` ${status}`) : null),
      h("span", {}, "Channel"), h("span", {}, h("a", { href: `#/channel/${p.channel}` }, p.channel_name)),
      p.episode ? [h("span", {}, "Season / episode"), h("span", {}, `${p.season ? `Season ${p.season} · ` : ""}episode ${p.episode}`)] : null,
      h("span", {}, "Post time"), h("span", {}, p.local ? `${p.local} ${tz}` : "no time (Ready, no slot)"),
      h("span", {}, "Posts to"), h("span", {}, (p.platforms || []).map((x, i) => [i ? " · " : "", `${RS.PLAT_NAME[x.short] || x.platform}${stateOf(x.platform) ? ` · ${stateOf(x.platform)}` : ""}`]) || "—"),
      h("span", {}, "Video"), h("span", {}, [len(v.seconds), v.width && v.height ? `${v.width}×${v.height}` : null].filter(Boolean).join(" · "), " · ", h("a", { href: `${v.url}?download=1`, download: true }, "Download")),
      h("span", {}, "Made"), h("span", {}, v.made ? `${when(v.made)} · ${(p.stages || []).filter((s) => s !== "publish").join(", ")}` : "—")),
    fails.map((t) => h("div", { class: "alert" }, h("b", {}, `${t.platform} did not take it. `), t.error || "",
      h("div", { class: "row", style: "margin-top:6px" }, h("button", { class: "btn", onclick: () => attempt(() => run(["post", "retry", String(p.id), "--platform", t.platform]), "Trying again.") }, `Retry ${t.platform}`),
        h("button", { class: "btn", onclick: () => attempt(() => run(["post", "skip", String(p.id), "--platform", t.platform]), "Skipped.") }, `Skip ${t.platform}`)))),
    handed && changeable ? h("div", { class: "note" }, h("b", {}, "Uploaded, not live yet. "),
      "Caption, title and settings changes are sent to each platform, and Delete takes it off them. The cover is fixed now.",
      h("ul", { class: "relist" }, (rel.targets || []).filter((t) => t.status !== "skipped").map((t) => h("li", {}, h("span", {}, pname(t.platform)),
        h("span", { class: (t.can || []).length ? "faint" : "dim" }, (t.can || []).length ? `can change: ${t.can.map((c) => c === "remove" ? "delete" : c).join(", ")}` : (t.why || "fixed")))))) : null,
    h("div", { class: "player" }, player),
    (p.targets || []).some((t) => t.status === "live") && RS.postPerformance ? sec("Performance", RS.postPerformance(p.id)) : null,
    sec("Cover", strip, coverNote),
    sec("Caption", h("p", { class: "faint small", style: "margin:0 0 6px" }, "One text for every platform. Open a platform below to write its own."),
      h("textarea", { "aria-label": "Caption", disabled: !changeable, oninput: saveCaption(null), ...leave }, p.caption?.text || ""),
      goes.map(([k, name, what]) => h("details", { class: "plat" }, h("summary", {}, `${name} `, h("span", { class: "faint small" }, what)),
        h("div", {}, h("textarea", { "aria-label": `${name} caption`, disabled: !changeable || (handed && lockedOn(k)), placeholder: "Empty: it uses the caption above.", oninput: saveCaption(k), ...leave }, (p.caption?.platforms || {})[k] || ""),
          settingsFor(k))))),
    goes.length > 1 ? sec("Goes to", h("div", { class: "goes" }, goes.map(([k, name]) => h("label", {}, h("input", { type: "checkbox", checked: ownPlats.includes(k), disabled: !changeable || (handed && !ownPlats.includes(k)),
      onchange: (e) => setPlat(k, e.target.checked) }), name))), h("p", { class: "faint small" }, !changeable ? "Fixed: it is live." : handed ? "Untick a platform to take it off there before it goes live. Adding one needs a new post (Duplicate)." : "Untick a platform to skip it for this post only.")) : null,
    h("div", { class: "peekfoot" },
      p.can_move ? [h("button", { class: "btn", onclick: () => RS.moveDialog(p.id, p.title).then(reopen) }, "Move to…"),
        h("button", { class: "btn", onclick: () => RS.postNow(p).then(reopen) }, "Post now"),
        editable && p.status !== "ready" ? h("button", { class: "btn", onclick: () => RS.unschedule(p).then(reopen) }, "Unschedule") : null,
        !editable ? h("span", { class: "dim small" }, "Already on the platform, waiting for its time: moving it changes the time there too.") : null]
        : h("span", { class: "dim small" }, changeable ? "Uploaded: its time is fixed now." : (rel.why ? `${rel.why[0].toUpperCase()}${rel.why.slice(1)}.` : "It was handed to the publisher: change it on the platform.")),
      h("button", { class: "btn", title: "A new post with this video, caption and settings", onclick: async () => {
        const r = await attempt(() => run(["post", "duplicate", String(p.id)]), (x) => `Copied: post #${x.post} at ${x.local}.`);
        if (r) { RS.refresh(); RS.openPeek({ post: r.post }); } } }, "Duplicate"),
      changeable ? h("button", { class: "btn", onclick: async () => {
        const where = handed ? (rel.targets || []).filter((t) => (t.can || []).includes("remove")).map((t) => pname(t.platform)).join(", ") : "";
        const stuck = handed ? (rel.targets || []).filter((t) => !["failed", "skipped"].includes(t.status) && !(t.can || []).includes("remove")) : [];
        if (stuck.length) { await confirmBox({ title: `${stuck.map((t) => pname(t.platform)).join(", ")} already ${stuck.length > 1 ? "have" : "has"} it`,
          text: `${stuck[0].why || "It can't be taken back from there."} Delete it there first, then delete it here.`, ok: "OK" }); return; }
        if (!(await confirmBox({ title: `Delete "${p.title}"?`, danger: true, ok: "Delete",
          text: handed ? `It is taken off ${where || "the platforms"} before it goes live, its time is freed and the video stops. This can't be undone.` : "Its time is freed and the video stops. This can't be undone." }))) return;
        if (await attempt(() => run(["post", "delete", String(p.id), "--yes"]), handed ? "Deleted, and taken off the platforms." : "Deleted.")) { closePeek(); RS.refresh(); } } }, "Delete") : null,
      h("span", { class: "sp" }), changeable ? h("span", { class: "faint small" }, handed ? "Edits save as you type and go to the platforms when you leave the field" : "Edits save as you type") : null),
    h("div", { class: "events" }, events.join(" · ")));
}
const reopen = () => current && RS.openPeek(current);

// ---------- open, close, step ----------
async function content(ref) {
  if (ref.post) {
    const p = await api(`/api/posts/${ref.post}`);
    return { el: postPanel(p, ref), title: p.title };
  }
  const v = await api(`/api/videos/${ref.video}`);
  if (v.post_id) return content({ ...ref, post: v.post_id });
  return { el: videoPanel(v, ref), title: v.title };
}
function bar(ref) {
  const i = RS.peekList.findIndex((x) => (ref.post && x.post === ref.post) || (ref.video && x.video === ref.video));
  const step = (n) => { const next = RS.peekList[i + n]; if (next) RS.openPeek(next); };
  const full = ref.post ? `#/post/${ref.post}` : `#/video/${ref.video}`;
  return h("div", { class: "peekbar" }, h("button", { title: "Close (Esc)", "aria-label": "Close", onclick: closePeek }, "»"),
    h("button", { title: "Previous (↑)", "aria-label": "Previous", disabled: i <= 0, onclick: () => step(-1) }, "↑"),
    h("button", { title: "Next (↓)", "aria-label": "Next", disabled: i < 0 || i >= RS.peekList.length - 1, onclick: () => step(1) }, "↓"),
    h("span", { class: "sp" }), h("a", { href: full, onclick: () => closePeek() }, "Open as full page"));
}
RS.openPeek = async function (ref) {
  closePops();
  current = ref;
  peek.hidden = false;
  peek.replaceChildren(bar(ref), h("div", { class: "peekbody" }, h("p", { class: "dim" }, "Loading…")));
  try {
    const { el } = await content(ref);
    if (current !== ref) return;
    peek.replaceChildren(bar(ref), el);
  } catch (e) { peek.replaceChildren(bar(ref), h("div", { class: "peekbody" }, h("div", { class: "alert" }, e.message))); }
};
function closePeek() { peek.hidden = true; peek.replaceChildren(); current = null; }
document.addEventListener("keydown", (e) => {
  if (peek.hidden || document.querySelector(".veil, .menu")) return;
  if (e.target.closest && e.target.closest("input, textarea, select")) return;
  if (e.key === "Escape") closePeek();
  if (e.key === "ArrowUp" || e.key === "ArrowDown") {
    const i = RS.peekList.findIndex((x) => (current.post && x.post === current.post) || (current.video && x.video === current.video));
    const next = RS.peekList[i + (e.key === "ArrowUp" ? -1 : 1)];
    if (i >= 0 && next) { e.preventDefault(); RS.openPeek(next); }
  }
});
RS.fullPage = async function (kind, id) {
  closePeek();
  const ref = kind === "post" ? { post: id } : { video: id };
  try {
    const { el } = await content(ref);
    return h("div", {}, RS.topbarFor(kind === "post" ? "Publishing calendar / Post" : "Factory floor / Video"), h("div", { class: "peek full" }, h("div", { class: "page" }, el)));
  } catch (e) { return h("div", { class: "page" }, h("div", { class: "alert" }, e.message)); }
};

// ---------- channel page: the Visual (a built-in look or a skill) ----------
const shortSource = (src) => String(src || "").replace(/^https?:\/\/(www\.)?github\.com\//, "").replace(/^.*\/\.claude\/skills\//, "~/.claude/skills/");
function lookLabel(lk) {
  if (!lk) return "midnight";
  return lk.kind === "skill" ? `${lk.skill || "skill"}${lk.style ? ` · ${lk.style}` : ""}` : `${lk.colors} (built-in)`;
}
function swatches(lk) {
  return h("span", { class: "swatches", "aria-hidden": "true" }, [...(lk.palette || []).slice(0, 4), lk.accent].map((c) => h("i", { style: `background:${c}` })));
}
async function agentCheck() {   // a skill renders on agent workers: offer to start them when none runs
  const st = await api("/api/host").catch(() => null);
  if (!st || st.ok === false || st.agent_workers) return;
  if (st.starting) { toast("Agent workers are starting. Skill videos render once they're up."); return; }
  const go = await confirmBox({ title: "Start the agent workers?", text: "Videos made by a skill render on agent workers, and none are running. Starting them takes a few minutes (the first time builds their image).", ok: "Start them" });
  if (go) await attempt(() => post("/api/host/up", {}), "Starting the agent workers. This takes a few minutes.");
}
// ---------- channel settings: one window, a tab per area, grouped in the sidebar ----------
// Every change shows at once and saves in the background, one after another (the channel helper
// runs the matching ./studio.sh command). A failed save puts the setting back and says why.
const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const TELL = { narrator: "One narrator tells it", dialogue: "The characters talk, each in their own voice", both: "A narrator plus the characters' voices" };
const PLATS = [["youtube", "YouTube"], ["instagram", "Instagram"], ["facebook", "Facebook"], ["tiktok", "TikTok"]];
const PLAT_NAME = Object.fromEntries(PLATS);
const PLAT_VIA = { youtube: "Google", instagram: "Meta", facebook: "Meta", tiktok: "TikTok" };
const PLAT_COL = { youtube: "#F2A7A5", instagram: "#D9B8C4", facebook: "#8EC5EE", tiktok: "#A7D7D0" };
const plogo = (p) => h("span", { class: "plogo", style: `background:${PLAT_COL[p] || "#C9C8C5"}` }, { youtube: "YT", instagram: "IG", facebook: "FB", tiktok: "TT" }[p] || String(p).slice(0, 2).toUpperCase());
const SETTINGS_NAV = [
  ["Content", [["general", "General", "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z|M4 21a8 8 0 0 1 16 0"],
               ["writing", "Writing", "M4 20h4L19 9l-4-4L4 16z"]]],
  ["Look & sound", [["visual", "Visual", "M12 3a9 9 0 1 0 0 18c1 0 2-1 2-2 0-2 2-2 3-2h1a3 3 0 0 0 3-3 9 9 0 0 0-9-9z"],
                    ["narrator", "Narrator", "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z|M5 11a7 7 0 0 0 14 0M12 18v3"]]],
  ["Publishing", [["posting", "Posting", "M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z|M3 10h18M8 3v4M16 3v4"],
                  ["connections", "Connections", "M15 7h3a5 5 0 0 1 0 10h-3|M9 17H6a5 5 0 0 1 0-10h3|M8 12h8"],
                  ["ending", "Ending & website", "M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1|M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1"]]],
  ["Running", [["production", "Production", "M3 20V10l6 4v-4l6 4V5h6v15z"]]]];
RS.pickVisual = (slug, c) => RS.channelSettings(slug, c, "visual");
RS.channelSettings = async function (slug, c, start, mount) {   // mount: draw inline on the channel page, no popup
  const [data, acc] = await Promise.all([api("/api/looks").catch(() => ({ looks: [], skills: [] })),
    c.can?.accounts ? api("/api/accounts").catch(() => null) : null]);
  let S = c.settings || {};
  let cur = c.look || { kind: "builtin", colors: "midnight" };
  const onCh = (a) => (a.channels || []).some((x) => x === slug || x.slug === slug || x.channel === slug);
  let allAccounts = acc?.accounts || [];
  let accounts = allAccounts.filter(onCh);
  const reloadAccounts = async () => { const r = await api("/api/accounts").catch(() => null); if (r) { allAccounts = r.accounts || []; accounts = allAccounts.filter(onCh); } };
  let localSkills = null;                                   // ~/.claude/skills, asked once per window
  const fmt = c.format;
  const F = () => (S.formats || {})[fmt] || Object.values(S.formats || {})[0] || {};
  const fmtArgs = Object.keys(S.formats || {}).length > 1 && fmt ? ["--format", fmt] : [];
  let visualChanged = false, anyChange = false;
  const build = mount ? (fn) => { fn(mount, () => {}); return Promise.resolve(null); } : dialog;
  const result = await build((box, close) => {
    box.className = mount ? "settings inline" : "dialog settings";
    const status = h("span", { class: "sstatus", role: "status" });
    let current = start, queue = Promise.resolve(), pending = 0;
    const say = (t, cls) => { status.textContent = t; status.className = `sstatus ${cls || ""}`; };
    const pane = h("div", { class: "spane" });
    const typing = () => pane.contains(document.activeElement) && /INPUT|TEXTAREA/.test(document.activeElement.tagName);
    const refresh = async () => { const fresh = await api(`/api/channels/${slug}`).catch(() => null); if (fresh) { c = fresh; S = fresh.settings || S; cur = fresh.look || cur; } };
    // queue one command; the window already shows the new value
    const save = (argv, opts = {}) => {
      pending++; say(opts.wait || "Saving…", "busy");
      if (opts.block) box.classList.add("busy");
      queue = queue.then(async () => {
        let r = null;
        try { r = await run(argv); } catch (e) { toast(e.message + (e.data?.hint ? ` · ${e.data.hint}` : ""), { err: true }); }
        pending--;
        if (opts.block) box.classList.remove("busy");
        if (r) {
          anyChange = true;
          if (r.settings) S = r.settings; else await refresh();
          if (r.look) { cur = r.look; visualChanged = true; if (mount && cur.kind === "skill") agentCheck(); }
          if (!pending) say("Saved", "ok");
        } else { await refresh(); say(pending ? "Saving…" : "Not saved", "err"); }
        if (!typing()) show(current);
        if (opts.after) opts.after(r);
      });
      return queue;
    };
    const edit = (args) => save(["channel", "edit", slug, ...args]);
    const local = (mutate) => { mutate(); show(current); };          // show it now, save after

    // building blocks
    const row = (title, desc, control, extra) => h("div", { class: "srow" }, h("div", { class: "stext" }, h("div", { class: "stitle" }, title, extra || null), desc ? h("div", { class: "sdesc" }, desc) : null), control ? h("div", { class: "sctl" }, control) : null);
    const field = (value, onSave, attrs = {}) => {
      const el = attrs.multiline ? h("textarea", { rows: attrs.rows || 3, "aria-label": attrs.label || "" }, value ?? "") : h("input", { value: value ?? "", "aria-label": attrs.label || "", placeholder: attrs.placeholder || "", style: attrs.width ? `width:${attrs.width}` : "" });
      const commit = () => { if (el.value !== String(value ?? "")) { value = el.value; onSave(el.value); } };
      el.addEventListener("blur", commit);
      el.addEventListener("keydown", (e) => { if (e.key === "Enter" && !attrs.multiline) { e.preventDefault(); el.blur(); } });
      return el;
    };
    const select = (value, options, onChange, label) => {
      const el = h("select", { "aria-label": label || "" }, options.map(([v, t]) => h("option", { value: v, selected: String(v) === String(value) }, t)));
      el.addEventListener("change", () => onChange(el.value));
      return el;
    };
    const toggle = (on, onChange, label) => h("button", { class: `switch${on ? " on" : ""}`, role: "switch", "aria-checked": String(!!on), "aria-label": label || "", onclick: () => onChange(!on) });
    const head = (t, intro) => [h("h2", { class: "shead" }, t), intro ? h("p", { class: "sintro" }, intro) : null];
    const sub = (t, intro) => [h("h3", { class: "ssub" }, t), intro ? h("p", { class: "sintro" }, intro) : null];
    const note = (t) => h("div", { class: "srow" }, h("div", { class: "sdesc" }, t));

    const pages = {};
    pages.general = () => [...head("General", "What the channel is about. The writers and the topic ideas follow these."),
      row("Name", "Shown on the dashboard and in messages.", field(S.name, (v) => { S.name = v; edit(["--name", v]); }, { label: "Name" })),
      row("Niche", "What the videos are about.", field(S.niche, (v) => { S.niche = v; edit(["--niche", v]); }, { label: "Niche" })),
      row("Audience", "Who they are for.", field(S.audience, (v) => { S.audience = v; edit(["--audience", v]); }, { label: "Audience" })),
      row("Language", "A code such as en, he or pt-BR. Scripts, research and voices follow it.", field(S.language, (v) => { S.language = v.trim(); edit(["--language", v.trim()]); }, { label: "Language", width: "90px" })),
      h("div", { class: "srow col" }, h("div", { class: "stext" }, h("div", { class: "stitle" }, "The channel idea"), h("div", { class: "sdesc" }, "In your own words: the tone, what a viewer gets, what to avoid.")),
        field(S.idea, (v) => { S.idea = v; edit(["--idea", v]); }, { multiline: true, rows: 6, label: "Channel idea" }))];

    pages.narrator = () => {
      const list = h("div", {}, note("Loading the voices…"));
      const search = h("input", { placeholder: "Search voices", "aria-label": "Search voices" });
      let rows = [], audio = null;
      const play = (id, btn) => {
        const again = audio?.dataset.id === id;
        if (audio) { audio.pause(); pane.querySelectorAll(".play.on").forEach((b) => b.classList.remove("on")); audio = null; }
        if (again) return;
        const a = new Audio(); a.dataset.id = id; audio = a;
        btn.classList.add("on"); a.onended = () => btn.classList.remove("on");
        loadSample(id).then((url) => { if (audio !== a) return; a.src = url; return a.play(); })
          .catch(() => { if (audio !== a) return; btn.classList.remove("on"); audio = null; toast("Could not play that sample.", { err: true }); });
      };
      const draw = () => {
        const q = search.value.trim().toLowerCase();
        const shown = rows.filter((v) => !q || `${v.id} ${v.name} ${v.description}`.toLowerCase().includes(q));
        list.replaceChildren(...(shown.length ? shown.map((v) => {
          const on = v.id === S.voice?.name;
          const btn = h("button", { class: "btn play", "aria-label": `Play ${v.name}`, onclick: () => play(v.id, btn) }, "▶");
          return row(v.name || v.id, `${v.description || ""}${v.name !== v.id ? ` · ${v.id}` : ""}`, h("span", { class: "row" }, btn,
            on ? h("span", { class: "tag green" }, "In use") : h("button", { class: "btn", onclick: () => local(() => { S.voice = { ...S.voice, name: v.id }; edit(["--voice", v.id]); }) }, "Use")));
        }) : [note("No voice matches.")]));
      };
      search.addEventListener("input", draw);
      api("/api/voices").then((r) => { rows = r.voices || []; draw(); preloadSamples(rows.map((v) => v.id), () => list.isConnected); }).catch((e) => list.replaceChildren(note(e.message)));
      const speeds = [0.8, 0.85, 0.9, 0.95, 1, 1.05, 1.1, 1.15, 1.2, 1.3].map((x) => [x, `${x}×`]);
      return [...head("Narrator", "Who tells the videos and how. New voice-overs follow it; finished videos stay."),
        row("How it's told", TELL[S.telling] || "", select(S.telling, [["narrator", "Narrator"], ["dialogue", "Dialogue"], ["both", "Both"]], (v) => local(() => { S.telling = v; save(["channel", "telling", slug, v]); }), "How it's told")),
        row("Speed", "How fast the narrator speaks.", select(S.voice?.speed ?? 1, speeds, (v) => { S.voice = { ...S.voice, speed: +v }; edit(["--speed", v]); }, "Speed")),
        h("div", { class: "ssubrow" }, h("h3", { class: "ssub" }, "Voice"), search), list];
    };

    pages.writing = () => {
      const f = F();
      const [lo, hi] = f.lines || [4, 7];
      const nums = (n, to) => Array.from({ length: to - n + 1 }, (_, i) => [n + i, String(n + i)]);
      const setLines = (a, b) => { f.lines = [Math.min(a, b), Math.max(a, b)]; edit(["--lines", `${f.lines[0]}-${f.lines[1]}`, ...fmtArgs]); };
      const min = select(lo, nums(1, 20), (v) => setLines(+v, +max.value), "Fewest lines");
      const max = select(hi, nums(1, 30), (v) => setLines(+min.value, +v), "Most lines");
      const cap = f.max_seconds || 60;
      const secs = (list, cur) => [...new Set([...list, cur].filter(Boolean))].sort((x, y) => x - y).map((n) => [n, n % 60 ? `${n} s` : `${n / 60} min`]);
      const capSel = select(cap, secs([30, 45, 55, 60, 90, 120, 180, 300, 600], cap), (v) => {
        f.max_seconds = +v;
        const clip = f.target_seconds && f.target_seconds > +v;
        if (clip) { f.target_seconds = +v; aimSel.value = v; }
        edit(["--max-seconds", v, ...(clip ? ["--target-seconds", v] : []), ...fmtArgs]);
      }, "Longest video");
      const aimSel = select(f.target_seconds || 0, [[0, `Auto (~${Math.round(cap * 0.85)} s)`], ...secs([15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 75, 90, 120, 180, 300, 480], f.target_seconds)],
        (v) => { f.target_seconds = +v || null; edit(["--target-seconds", v, ...fmtArgs]); }, "Aim for");
      const prompt = (role, title, desc) => {
        const ta = h("textarea", { rows: 14, class: "mono", "aria-label": title }, "Loading…");
        let orig = "";
        run(["channel", "prompt", slug, role, ...fmtArgs]).then((r) => { orig = r.text; ta.value = r.text; }).catch((e) => { ta.value = e.message; });
        return h("div", { class: "srow col" }, h("div", { class: "stext" }, h("div", { class: "stitle" }, title), h("div", { class: "sdesc" }, desc)), ta,
          h("div", { class: "row end" },
            h("button", { class: "btn", onclick: async () => { if (await confirmBox({ title: `Reset the ${role} prompt?`, text: "It goes back to the template's text. Your changes are lost.", ok: "Reset", danger: true })) save(["channel", "prompt", slug, role, "--reset", ...fmtArgs]); } }, "Reset to template"),
            h("button", { class: "btn primary", onclick: () => { if (ta.value === orig) { say("No change"); return; } orig = ta.value; save(["channel", "prompt", slug, role, "--set", ta.value, ...fmtArgs]); } }, "Save prompt")));
      };
      return [...head("Writing", "How scripts are written and checked. New scripts follow it."),
        row("Script length", "Lines of narration in each video.", h("span", { class: "row" }, min, h("span", { class: "dim small" }, "to"), max, h("span", { class: "dim small" }, "lines"))),
        row("Video length", "The writer aims for this many seconds. A narration longer than the max is cut.", h("span", { class: "row" }, h("span", { class: "dim small" }, "aim"), aimSel, h("span", { class: "dim small" }, "max"), capSel)),
        row("Review rounds", "How many times the reviewer may send a script back for a rewrite.", select(S.review?.max_rounds ?? 2, [0, 1, 2, 3, 4, 5].map((n) => [n, String(n)]), (v) => { S.review = { ...S.review, max_rounds: +v }; edit(["--review-rounds", v]); }, "Review rounds")),
        prompt("writer", "Writer prompt", "What the writer is told for every script (Markdown)."),
        prompt("reviewer", "Reviewer prompt", "What the reviewer checks before a script is voiced.")];
    };

    // Visual: one page. What it uses now (and a test), then every choice in two plain groups.
    pages.visual = () => {
      const isSkill = cur.kind === "skill";
      const swatch = data.looks.find((l) => l.name === cur.colors) || {};
      const choose = (args, label) => save(["channel", "look", slug, ...args], { block: args.includes("--skill"), wait: args.includes("--skill") ? `Loading ${label}… (a GitHub repo can take a minute)` : "Saving…" });
      const nowCard = h("div", { class: "vnow" },
        h("div", { class: "vprev", style: `background:${isSkill ? "linear-gradient(135deg,#2b2b40,#3b2a2a)" : (swatch.palette || ["#222"])[0]}` },
          isSkill ? h("span", {}, "▶") : h("span", { style: `color:${swatch.text};border-bottom:3px solid ${swatch.accent}` }, "Aa")),
        h("div", { class: "stext" }, h("div", { class: "sdesc up" }, "Now using"),
          h("div", { class: "vname" }, isSkill ? (cur.skill || "a skill") : cur.colors, h("span", { class: `tag ${isSkill ? "blue" : "gray"}` }, isSkill ? "Animated" : "Simple")),
          h("div", { class: "sdesc" }, isSkill ? (cur.description || shortSource(cur.source)) : (swatch.description || ""))),
        h("button", { class: "btn", onclick: () => { close(true); startTest(slug); } }, "Render a test"));
      const out = [...head("Visual", "How the videos are drawn. Pick one; the next videos use it. A test shows it in about ten seconds of video, never posted."), nowCard];
      if (isSkill) {
        out.push(row("Style", "If the skill has several styles, the one this channel uses.", field(cur.style || "", (v) => choose(["--skill-style", v.trim()], "the style"), { label: "Style", placeholder: "the skill's default" })),
          row("Caption colours", "Captions and the cover are drawn in these colours.", select(cur.colors, data.looks.map((l) => [l.name, l.name]), (v) => choose(["--colors", v], v), "Caption colours")));
      }
      out.push(...sub("Simple", "Text cards and captions in a colour set, drawn by reel-studio. Fast and cheap."));
      out.push(...data.looks.map((lk) => {
        const on = !isSkill && cur.colors === lk.name;
        return row(lk.name, lk.description, on ? h("span", { class: "tag green" }, "In use")
          : h("button", { class: "btn", onclick: () => local(() => { cur = { kind: "builtin", colors: lk.name }; choose(["--look", lk.name], lk.name); }) }, "Use"), swatches(lk));
      }));
      out.push(...sub("Animated", "A Claude Code skill draws the whole video: characters, sets, motion. Slower and costs more."));
      const skillList = h("div", {});
      const drawSkills = () => {
        const seen = new Set(), items = [];
        for (const x of data.skills) { seen.add(x.source); items.push({ name: x.name, description: x.description || `Used by ${x.channels.join(", ")}`, source: x.source }); }
        for (const x of localSkills || []) if (!seen.has(x.path)) items.push({ name: x.name, description: x.description, source: x.path });
        skillList.replaceChildren(...items.map((x) => row(x.name, x.description, (isSkill && cur.source === x.source) ? h("span", { class: "tag green" }, "In use")
          : h("button", { class: "btn", onclick: () => choose(["--skill", x.source], x.name) }, "Use"))), localSkills ? null : note("Looking for more on this computer…"));
      };
      drawSkills();
      if (!localSkills) run(["skills", "list"]).then((r) => { localSkills = r.skills || []; drawSkills(); }).catch(() => { localSkills = []; drawSkills(); });
      out.push(skillList);
      const src = h("input", { placeholder: "GitHub address or folder", "aria-label": "Add a skill" });
      const add = () => { const v = src.value.trim(); if (!v) { src.focus(); return; } choose(["--skill", v], "the skill"); };
      src.addEventListener("keydown", (e) => { if (e.key === "Enter") add(); });
      out.push(row("Add a skill", "A Claude Code skill from GitHub or a folder on this computer.", h("span", { class: "row" }, src, h("button", { class: "btn", onclick: add }, "Add"))));
      return out;
    };

    pages.posting = () => {
      const f = F();
      f.days = f.days || [...DAYS];
      f.platforms = f.platforms || [];
      const times = h("span", { class: "row wrap" }, (f.slots || []).map((t) => h("span", { class: "time" }, t, h("button", { "aria-label": `Remove ${t}`, onclick: () => {
          if (f.slots.length < 2) { say("Keep at least one time", "err"); return; }
          local(() => { f.slots = f.slots.filter((x) => x !== t); save(["channel", "slots", slug, "--remove", t, ...fmtArgs]); });
        } }, "×"))),
        h("button", { class: "btn", onclick: async () => { const t = await promptBox({ title: "Add a posting time", text: `HH:MM, in ${f.timezone}.`, value: "12:00" }); if (t) local(() => { f.slots = [...f.slots, t].sort(); save(["channel", "slots", slug, "--add", t, ...fmtArgs]); }); } }, "+ Add time"));
      const dayBtns = h("span", { class: "days" }, DAYS.map((d) => h("button", { class: `dayb${f.days.includes(d) ? " on" : ""}`, "aria-pressed": String(f.days.includes(d)), onclick: () => {
        const next = f.days.includes(d) ? f.days.filter((x) => x !== d) : DAYS.filter((x) => f.days.includes(x) || x === d);
        if (!next.length) { say("Keep at least one day", "err"); return; }
        local(() => { f.days = next; save(["channel", "posting", slug, "--days", next.join(",")]); });
      } }, d.slice(0, 2))));
      return [...head("Posting", "When and where finished videos go. They show as free slots on the calendar."),
        row("Posting times", `In ${f.timezone || "the channel's time zone"}. A finished video takes the next free one.`, times),
        row("Days", "The days this channel posts.", dayBtns),
        row("When a video is finished", f.auto === false ? "It waits under \"Ready, no slot\" until you place it." : "It takes the next free time. You can still move it.",
          select(f.auto === false ? "hold" : "auto", [["auto", "Schedule automatically"], ["hold", "Hold for me"]], (v) => local(() => { f.auto = v === "auto"; save(["channel", "posting", slug, v === "auto" ? "--auto" : "--hold"]); }), "When a video is finished")),
        row("Plans ahead", "How many days of posting times the calendar holds.", select(f.days_ahead ?? 7, [1, 2, 3, 5, 7, 10, 14, 21, 30].map((n) => [n, `${n} day${n > 1 ? "s" : ""}`]), (v) => { f.days_ahead = +v; edit(["--days-ahead", v]); }, "Plans ahead")),
        row("Where it posts", c.can?.accounts ? `${accounts.length ? accounts.map((a) => PLAT_NAME[a.platform] || a.platform).join(", ") : "No account yet"}. Platforms and accounts are under Connections.` : (f.platforms || []).map((p) => PLAT_NAME[p] || p).join(", "),
          h("button", { class: "btn", onclick: () => { pane.scrollTop = 0; show("connections"); } }, "Open Connections"))];
    };

    // ---- Connections: the platforms this channel posts to, one account each ----
    pages.connections = () => {
      const f = F();
      f.platforms = f.platforms || [];
      if (!c.can?.accounts) {                      // no Direct Connect in this build: plain platform switches
        return [...head("Connections", "Where this channel's videos are posted."),
          ...PLATS.map(([id, name]) => row(name, f.platforms.includes(id) ? "Videos go here." : "Not posting here.", toggle(f.platforms.includes(id), (on) => {
            const next = on ? [...f.platforms, id] : f.platforms.filter((x) => x !== id);
            local(() => { f.platforms = next; edit(["--platforms", next.join(","), ...fmtArgs]); });
          }, `Post to ${name}`)))];
      }
      const plats = [...new Set([...f.platforms, ...accounts.map((a) => a.platform)])].filter((p) => PLAT_NAME[p]);
      const rowsFor = (p) => {
        const mine = accounts.filter((a) => a.platform === p);
        const actions = (a) => h("span", { class: "row" },
          a && a.status === "expired" ? h("button", { class: "btn sm primary", onclick: () => accountDo(a, "reconnect") }, "Reconnect") : null,
          h("button", { class: "btn sm", onclick: () => openConnect(p) }, a ? "Change account" : "Pick account"),
          h("button", { class: "btn sm ghost", onclick: () => removePlat(p) }, "Remove"));
        if (!mine.length) return [h("div", { class: "conn" }, plogo(p), h("div", { class: "grow" }, h("div", {}, PLAT_NAME[p]),
          h("div", { class: "sdesc" }, "No account picked, so nothing posts here yet.")), h("span", { class: "tag red" }, "no account"), actions(null))];
        return mine.map((a) => {
          const others = (a.channels || []).length - 1;
          return h("div", { class: "conn" }, plogo(p), h("div", { class: "grow" }, h("div", {}, PLAT_NAME[p], h("span", { class: "mono dim small" }, `  ${a.handle}`)),
            h("div", { class: "sdesc" }, `via ${PLAT_VIA[p]}${others > 0 ? ` · also posts for ${others} other channel${others > 1 ? "s" : ""}` : ""}`)),
            h("span", { class: `tag ${a.status === "connected" ? "green" : a.status === "paused" ? "gray" : "red"}` }, a.status === "expired" ? "signed out" : a.status),
            h("button", { class: `switch${a.status !== "paused" ? " on" : ""}`, role: "switch", "aria-checked": String(a.status !== "paused"), "aria-label": `Post to ${a.handle}`, title: a.status === "paused" ? "Paused: posts wait" : "Posting", onclick: () => pauseAcct(a) }),
            actions(a));
        });
      };
      return [h("div", { class: "conhead" }, h("div", {}, ...head("Connections", `${plats.length} of ${PLATS.length} platforms. Sign in once per login; that login is then ready for every channel.`)),
          h("button", { class: "btn primary", onclick: () => openConnect(null) }, "+ Connect a platform")),
        h("div", { class: "connlist" }, plats.length ? plats.flatMap(rowsFor) : h("div", { class: "conn dim" }, "Not posting anywhere. Finished videos wait unposted until you connect a platform.")),
        h("p", { class: "sintro" }, "Logins live in Settings › Connections. Signing out a login there marks its platforms red on every channel that uses it.")];
    };
    const pauseAcct = (a) => local(() => {
      const on = a.status === "paused";
      a.status = on ? "connected" : "paused";
      post(`/api/accounts/${a.id}/${on ? "resume" : "pause"}`, {}).then(() => { anyChange = true; say("Saved", "ok"); })
        .catch((e) => { a.status = on ? "paused" : "connected"; toast(e.message, { err: true }); show(current); });
    });
    const setPlatforms = (next) => { const f = F(); if (next.join() === (f.platforms || []).join()) return; f.platforms = next; edit(["--platforms", next.join(","), ...fmtArgs]); };
    const removePlat = async (p) => {
      const f = F(), mine = accounts.filter((a) => a.platform === p);
      const next = (f.platforms || []).filter((x) => x !== p);
      say("Saving…", "busy");
      for (const a of mine) await post(`/api/accounts/${a.id}/unassign`, { channel: slug }).catch((e) => toast(e.message, { err: true }));
      anyChange = true;
      await reloadAccounts();
      setPlatforms(next);
      show(current);
    };
    // the modal: pick a platform, then an account from the logins you already have
    const openConnect = (startPlat) => dialog((mbox, mclose) => {
      mbox.className = "dialog connect";
      let plat = startPlat, pick = null, q = "", signing = false, poll = null;
      const done = (v) => { clearInterval(poll); mclose(v); };
      const search = h("input", { type: "search", placeholder: `Search ${PLATS.length} platforms`, "aria-label": "Search platforms", oninput: () => { q = search.value.trim().toLowerCase(); draw(); } });
      const left = h("div", { class: "plist" }), right = h("div", { class: "alist" });
      const goBtn = h("button", { class: "btn primary", onclick: () => connectIt() });
      const draw = () => {
        const taken = new Set(accounts.map((a) => a.platform));
        const avail = PLATS.filter(([id, n]) => (id === startPlat || !taken.has(id)) && (!q || n.toLowerCase().includes(q)));
        const ready = avail.filter(([id]) => allAccounts.some((a) => a.platform === id)), rest = avail.filter(([id]) => !allAccounts.some((a) => a.platform === id));
        const opt = ([id, n]) => { const k = allAccounts.filter((a) => a.platform === id).length;
          return h("button", { class: `opt${plat === id ? " on" : ""}`, onclick: () => { plat = id; pick = null; signing = false; draw(); } }, plogo(id), h("span", { class: "grow" }, n),
            h("span", { class: k ? "small green" : "small dim" }, k ? `${k} account${k > 1 ? "s" : ""} ready` : "sign in")); };
        left.replaceChildren(h("div", { class: "step" }, "1. Platform"), search,
          h("div", { class: "scroll" }, ready.length ? h("div", { class: "grp" }, "Signed in already") : null, ...ready.map(opt),
            rest.length ? h("div", { class: "grp" }, "All platforms") : null, ...rest.map(opt),
            !avail.length ? h("p", { class: "dim small" }, q ? `No platform called “${search.value}”.` : "Every platform is connected.") : null));
        const list = plat ? allAccounts.filter((a) => a.platform === plat) : [];
        const name = (ch) => chName(ch.slug || ch.channel || ch);
        right.replaceChildren(h("div", { class: "step" }, "2. Account"),
          !plat ? h("p", { class: "dim small" }, "Pick a platform on the left.") : h("div", { class: "scroll" },
            h("div", { class: "pname" }, PLAT_NAME[plat]),
            list.length ? h("div", { class: "grp" }, `${PLAT_VIA[plat]} · ${list.length} account${list.length > 1 ? "s" : ""}`) : h("p", { class: "dim small" }, `No ${PLAT_VIA[plat]} login yet. Sign in once and its accounts are ready for every channel.`),
            ...list.map((a) => { const used = (a.channels || []).filter((x) => (x.slug || x.channel || x) !== slug);
              return h("button", { class: `opt${pick?.id === a.id ? " on" : ""}`, onclick: () => { pick = a; draw(); } },
                h("span", { class: "mono grow" }, a.handle),
                onCh(a) ? h("span", { class: "tag blue" }, "this channel") : null,
                a.status === "expired" ? h("span", { class: "tag red" }, "signed out") : null,
                used.length ? h("span", { class: "tag gray" }, `on ${used.map(name).slice(0, 2).join(", ")}${used.length > 2 ? ` +${used.length - 2}` : ""}`) : null); }),
            h("button", { class: "opt link", onclick: () => signIn(false) }, `+ Sign in with ${list.length ? "another" : "a"} ${PLAT_VIA[plat]} account`),
            signing ? h("p", { class: "small yellow" }, `Sign in in the new window. Every account it can post to joins this list, and every other channel's list too.`) : null));
        goBtn.disabled = !pick; goBtn.textContent = pick ? `Connect ${pick.handle}` : "Pick an account";
      };
      const signIn = async (again) => {
        let r = null;
        try { r = await post("/api/accounts/connect", { platform: plat, channel: slug }); }
        catch (e) {
          // first time on this platform: your own developer app is missing, so show the setup guide (as Settings › Connections does)
          if ((e.data?.kind === "no_app" || e.data?.kind === "no_tunnel") && !again) { if (await appGuide(plat, e.data)) return signIn(true); return; }
          toast(e.message + (e.data?.hint ? ` · ${e.data.hint}` : ""), { err: true }); return;
        }
        if (r?.url) window.open(r.url, "_blank", "noopener");
        signing = true; draw();
        const before = new Set(allAccounts.map((a) => a.id));
        clearInterval(poll);
        poll = setInterval(async () => {                     // the new login shows up here by itself
          if (!mbox.isConnected) { clearInterval(poll); return; }
          await reloadAccounts();
          const fresh = allAccounts.find((a) => !before.has(a.id) && a.platform === plat);
          if (fresh) { clearInterval(poll); signing = false; pick = fresh; }
          draw();
        }, 3000);
      };
      const connectIt = async () => {
        if (!pick) return;
        goBtn.disabled = true; goBtn.textContent = "Connecting…";
        try {
          if (!onCh(pick)) await post(`/api/accounts/${pick.id}/assign`, { channels: [slug], include_booked: true });
          for (const a of accounts.filter((a) => a.platform === plat && a.id !== pick.id)) await post(`/api/accounts/${a.id}/unassign`, { channel: slug });
        } catch (e) { toast(e.message + (e.data?.hint ? ` · ${e.data.hint}` : ""), { err: true }); draw(); return; }
        anyChange = true;
        await reloadAccounts();
        const f = F();
        if (!(f.platforms || []).includes(plat)) setPlatforms([...(f.platforms || []), plat]); else say("Saved", "ok");
        done(true); show(current);
      };
      mbox.append(h("header", { class: "shdr" }, h("h3", {}, startPlat ? `${PLAT_NAME[startPlat]} account` : "Connect a platform"), h("button", { class: "x", "aria-label": "Close", onclick: () => done(null) }, "×")),
        h("div", { class: "cbody" }, left, right),
        h("div", { class: "acts" }, h("button", { class: "btn", onclick: () => done(null) }, "Cancel"), goBtn));
      draw();
      setTimeout(() => (plat ? goBtn : search).focus(), 0);
    });

    pages.ending = () => {
      const e = S.ending || { kind: "none" };
      const end = (k, v) => save(["channel", "ending", slug, `--ending${k ? `-${k}` : ""}`, v]);
      const site = S.website;
      const url = h("input", { value: site?.url || "", placeholder: "https://your-site.com", "aria-label": "Website" });
      const on = e.kind && e.kind !== "none";
      return [...head("Ending & website", "How every video ends, and the site the scripts may point to."),
        row("Ending", { follow: "Ask viewers to follow.", link: "Send viewers to a link.", product: "Point to a product.", none: "No special ending." }[e.kind || "none"],
          select(e.kind || "none", [["none", "None"], ["follow", "Follow"], ["link", "Link"], ["product", "Product"]], (v) => local(() => { S.ending = { ...e, kind: v }; end("", v); }), "Ending")),
        on ? row("Last line", "What the narrator says (or the card shows) last.", field(e.line, (v) => { e.line = v; end("line", v); }, { label: "Last line" })) : null,
        on ? row("Shown as", null, select(e.mode || "voice+screen", [["voice+screen", "Voice and end card"], ["screen", "End card only"]], (v) => { e.mode = v; end("mode", v); }, "Shown as")) : null,
        (e.kind === "link" || e.kind === "product") ? row("Link", "Where viewers go. It goes in the caption and on the end card.", field(e.url, (v) => { e.url = v.trim(); end("url", v.trim()); }, { label: "Link", placeholder: "https://" })) : null,
        ...sub("Website"),
        row("Website", site?.brief ? `Read. The writers use ${site.brief}${site.promote === false ? " but don't promote it" : ""}.` : site?.url ? "Noted, not read yet." : "Claude reads a few pages and writes a brief for the writers.",
          h("span", { class: "row" }, url, h("button", { class: "btn", onclick: () => { const v = url.value.trim(); if (!v) { url.focus(); return; } save(["channel", "website", slug, v], { block: true, wait: "Reading the site… (about a minute)" }); } }, site?.brief ? "Read again" : "Read it")))];
    };

    pages.production = () => {
      const f = F();
      const per = fmt === "long" ? "per_week" : "per_day";
      const budget = field(S.budget ?? "", (v) => { if (!(+v > 0)) { say("A number of dollars, e.g. 4", "err"); show(current); return; } S.budget = +v; save(["budget", "set", "--daily", v.trim(), "--channel", slug]); }, { label: "Daily limit", width: "90px" });
      return [...head("Production", "Whether the channel makes videos, how many, and what it may spend."),
        row("Making videos", c.enabled ? "On: it writes and makes videos at its pace." : "Off: nothing new is started. Tests still work.", toggle(c.enabled, (on) => local(() => {
          c.enabled = on; say("Saving…", "busy");
          run(["channel", on ? "on" : "off", slug]).then(() => { anyChange = true; say("Saved", "ok"); }).catch((e) => { c.enabled = !on; toast(e.message, { err: true }); show(current); });
        }), "Making videos")),
        row(fmt === "long" ? "Videos a week" : "Videos a day", "A hard limit: it never starts more.", select(f[per] ?? 1, Array.from({ length: 10 }, (_, i) => [i + 1, String(i + 1)]), (v) => { f[per] = +v; edit([`--${per.replace("_", "-")}`, v, ...fmtArgs]); }, "Pace")),
        row("Daily limit", "US dollars a day. Scripts wait until midnight once it is reached.", h("span", { class: "row" }, h("span", { class: "dim" }, "$"), budget)),
        row("A person approves each video", "Every finished video waits in Needs you until you approve it.", toggle(S.review?.human, (on) => local(() => { S.review = { ...S.review, human: on }; edit([on ? "--human-review" : "--no-human-review"]); }), "Human review"))];
    };

    const nav = h("nav", { class: "snav" });
    const drawNav = () => nav.replaceChildren(...SETTINGS_NAV.flatMap(([group, items]) => [h("div", { class: "sgroup" }, group),
      ...items.map(([k, label, d]) => h("button", { "data-k": k, class: k === current ? "on" : "", onclick: () => { if (k !== current) { pane.scrollTop = 0; show(k); } } }, RS.icon(d), label))]));
    function show(key) {
      if (mount && key !== current && current) { history.replaceState(null, "", `#/channel/${slug}/${key}`); mount.dispatchEvent(new CustomEvent("tab", { detail: key })); }
      current = key; drawNav();
      const top = pane.scrollTop;
      pane.replaceChildren(...pages[key]().filter(Boolean));
      pane.scrollTop = top;
    }
    if (mount) box.append(status, pane);          // the page's tabs are the nav
    else box.append(h("header", { class: "shdr" }, h("h3", {}, c.name, h("span", { class: "dim" }, " · Settings")), status,
      h("button", { class: "x", "aria-label": "Close", onclick: () => close(true) }, "×")),
      h("div", { class: "sbody" }, nav, pane));
    show(start || "general");
  });
  if (mount) return null;
  if (visualChanged && cur.kind === "skill") await agentCheck();
  return anyChange || visualChanged || result;
};

// ---------- channel page: a 10-second test of the visual (a preview story: never posted) ----------
const TEST_KEY = (slug) => `rs.looktest.${slug}`;
const STAGE_SAY = { script: "writing the script", review: "checking the script", voice: "recording the voice", render: "rendering the picture" };
async function startTest(slug) {
  const r = await attempt(() => post(`/api/channels/${slug}/test`, { seconds: 10 }), "Test started. It takes a few minutes and is never posted.");
  if (!r) return;
  localStorage.setItem(TEST_KEY(slug), String(r.story_id));
  if (r.look?.kind === "skill") await agentCheck();
  RS.render();
}
function testPanel(slug) {
  const id = localStorage.getItem(TEST_KEY(slug));
  if (!id) return null;
  const body = h("div", { class: "looktest" }, h("p", { class: "dim small" }, "Loading the test…"));
  const tick = async () => {
    if (!body.isConnected && body.dataset.seen) return;          // left the page: stop
    body.dataset.seen = "1";
    const t = await api(`/api/tests/${id}`).catch(() => null);
    if (!t) { localStorage.removeItem(TEST_KEY(slug)); body.replaceChildren(h("p", { class: "faint small" }, "The last test is gone.")); return; }
    const forget = h("button", { class: "btn sm", onclick: () => { localStorage.removeItem(TEST_KEY(slug)); RS.render(); } }, "Clear");
    body.classList.toggle("has-video", !!t.video);
    if (t.video) {
      body.replaceChildren(h("video", { src: t.video, controls: true, playsinline: true, preload: "metadata" }),
        h("div", {}, h("p", { class: "small" }, `“${t.topic}”`), h("p", { class: "dim small" }, "A short test of this visual (up to 10 seconds). It is not posted unless you post it."),
          t.post ? h("p", { class: "faint small" }, t.post.slot_at ? `Booked as post #${t.post.id} for ${when(t.post.slot_at)}.` : `Booked as post #${t.post.id}.`) : null,
          h("div", { class: "row" }, h("button", { class: "btn sm", onclick: () => startTest(slug) }, "Test again"),
            t.can_post ? h("button", { class: "btn sm", onclick: async () => { if (await RS.postStory(t.story_id, t.topic)) tick(); } }, "Post this video") : null, forget)));
      return;
    }
    if (t.status !== "active") {
      body.replaceChildren(h("p", { class: "small" }, `The test stopped: ${t.note || t.status}`), h("div", { class: "row" }, h("button", { class: "btn sm", onclick: () => startTest(slug) }, "Try again"), forget));
      return;
    }
    body.replaceChildren(h("p", { class: "small" }, `Making the test: ${STAGE_SAY[t.stage] || t.stage || "queued"}…`), h("p", { class: "faint small" }, `“${t.topic}” · this page updates by itself`), forget);
    setTimeout(tick, 5000);
  };
  tick();
  return h("div", {}, h("h2", { class: "sub" }, "Visual test"), body);
}

// ---------- channel page ----------
const SETTING_KEYS = SETTINGS_NAV.flatMap(([, items]) => items.map(([k]) => k));
RS.channelPage = async function (slug, tab) {
  const c = await api(`/api/channels/${slug}`).catch((e) => ({ error: e.message }));
  if (c.error) return h("div", { class: "page" }, h("div", { class: "alert" }, c.error));
  const reload = () => RS.render();
  const open = (k) => RS.channelSettings(slug, c, k).then((r) => { if (r) reload(); });   // settings open in the popup
  if (SETTING_KEYS.includes(tab)) {          // an old #/channel/<slug>/<tab> link opens the popup on that tab
    history.replaceState(null, "", `#/channel/${slug}`);
    setTimeout(() => open(tab), 0);
  }
  const top = (...body) => h("div", {}, RS.topbarFor(h("span", {}, h("a", { href: "#/settings/channels" }, "Channels"), " / ", c.name)),
    h("div", { class: "page" }, h("div", { class: "titlerow" }, h("h1", { class: "title" }, c.name),
        h("button", { class: "btn", onclick: () => open("general") }, RS.icon("M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z|M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"), " Settings")),
      c.niche ? h("p", { class: "lede" }, c.niche) : null, ...body));
  let accounts = null;
  if (c.can.accounts) {
    const res = await api("/api/accounts").catch(() => null);
    accounts = (res?.accounts || []).filter((a) => (a.channels || []).some((x) => x === slug || x.slug === slug || x.channel === slug));
  }
  const S = c.settings || {};
  const f = (S.formats || {})[c.format] || {};
  const days = f.days && f.days.length < 7 ? f.days.map((d) => d[0].toUpperCase() + d.slice(1, 3)).join(" ") : "every day";
  const fm = c.per_day ? `${c.per_day} a day` : "";
  const item = (label, value, tab) => [h("span", {}, label), h("span", {}, value, " ", h("button", { class: "linkish", onclick: () => open(tab) }, "Edit"))];
  const look = c.look?.kind === "skill" ? `${lookLabel(c.look)} · animated` : `${c.look?.colors || "midnight"} · simple`;
  const tabs = h("div", { class: "tabs" }, h("a", { class: tab === "analytics" ? "" : "on", href: `#/channel/${slug}` }, "Overview"),
    h("a", { class: tab === "analytics" ? "on" : "", href: `#/channel/${slug}/analytics` }, "Analytics"));
  if (tab === "analytics") return top(tabs, RS.analyticsView ? RS.analyticsView({ channel: slug }) : null);
  return top(tabs,
      h("div", { class: "props", style: "max-width:720px" },
        ...item("Status", [c.enabled ? "Making videos" : "Off", fm ? ` · ${fm}` : "", c.format ? ` · ${c.format}` : ""].join(""), "production"),
        ...item("Visual", look, "visual"),
        ...item("Narrator", `${S.voice?.name || "default"}${S.voice?.speed && S.voice.speed !== 1 ? ` · ${S.voice.speed}×` : ""} · ${S.telling || "narrator"}`, "narrator"),
        ...item("Posting times", `${c.slots.join(" · ") || "none"} ${c.timezone} · ${days}`, "posting"),
        ...item("Posts to", accounts ? (accounts.map((a) => `${a.platform} · ${a.handle}${a.status === "paused" ? " (off)" : ""}${a.status === "expired" ? " · signed out" : ""}`).join(" · ") || "no account yet")
          : (f.platforms || []).join(" · ") || "nothing", "connections"),
        ...item("Finished videos", c.auto ? "Scheduled automatically" : "Held for you", "posting"),
        ...item("Review", c.review_human ? "A person approves each video" : "Off", "production"),
        ...item("Daily limit", c.budget != null ? money(c.budget) : "none", "production")),
      testPanel(slug),
      h("p", { class: "foot" }, "Change anything in Settings. It saves to ", h("code", {}, c.file), ", so the command line agrees."));
};

// ---------- Settings ----------
const TABS = [["general", "General"], ["connections", "Connections"], ["channels", "Channels"], ["notifications", "Notifications"], ["budget", "Budget"], ["workers", "Workers"]];
RS.settingsPage = async function (tab) {
  const body = tab === "connections" ? await connections() : tab === "channels" ? channelsTab() : tab === "notifications" ? await notifications()
    : tab === "budget" ? budgetTab() : tab === "workers" ? workersTab() : generalTab();
  return h("div", {}, RS.topbarFor("Settings"), h("div", { class: "page" }, h("h1", { class: "title" }, TABS.find((t) => t[0] === tab)?.[1] || "Settings"),
    h("div", { class: "tabs" }, TABS.map(([k, w]) => h("a", { href: `#/settings/${k}`, class: tab === k ? "on" : "" }, w))), body));
};
function generalTab() {
  const d = RS.data || {};
  return h("div", {}, h("div", { class: "props", style: "max-width:640px" }, h("span", {}, "Lines"), h("span", {}, `${d.figures?.lines_on} of ${d.figures?.lines} on`),
    h("span", {}, "Publisher"), h("span", {}, d.postiz?.enabled ? `Postiz · ${d.postiz.ok === false ? "not answering" : "working"}` : "Your connected accounts"),
    h("span", {}, "This page"), h("span", {}, "Only this computer can open it. Every change here is a ./studio.sh command too.")),
    h("p", { class: "foot" }, "The rest of the settings live in studio.yaml and each channel's channel.yaml. ./studio.sh doctor checks them."),
    h("button", { class: "btn", onclick: async () => { await post("/api/ui", { key: "getting_started_hidden", value: false }); RS.ui.getting_started_hidden = false; toast("Getting started is back on the Factory floor."); } }, "Show Getting started again"));
}
function channelsTab() {
  return h("div", { class: "list" }, (RS.data?.channels || []).map((c, i) => h("a", { class: "acct", href: `#/channel/${c.slug}`, style: "text-decoration:none;color:inherit" },
    h("span", { class: `cdot c${i % 8}`, style: "margin-left:10px" }), h("span", {}, c.name, h("span", { class: "dim small" }, ` ${c.niche || ""}`)), c.enabled ? h("span", { class: "tag green" }, "on") : h("span", { class: "tag gray" }, "off"), h("span", { class: "dim" }, "›"))),
    h("div", { class: "acct" }, h("span"), h("a", { href: RS.setup, target: "_blank", rel: "noopener" }, "+ New channel (opens the setup chat)"), h("span"), h("span")));
}
function budgetTab() {
  const f = RS.data?.figures || {};
  return h("div", {}, h("div", { class: "props", style: "max-width:640px" }, h("span", {}, "Spent today"), h("span", {}, money(f.spend_today)),
    h("span", {}, "Daily limit"), h("span", {}, f.budget_today != null ? money(f.budget_today) : "none", " ", h("button", { class: "btn sm", onclick: () => RS.setBudget().then(RS.refresh) }, "Change"))),
    h("h2", { class: "sub" }, "Per channel"), h("div", { class: "list", style: "max-width:640px" }, (RS.data?.channels || []).map((c) => h("div", { class: "acct" }, h("span"), h("span", {}, c.name, h("span", { class: "dim small" }, ` ${money(c.spend_week)} this week`)), h("span"),
      h("button", { class: "btn sm", onclick: () => RS.setBudget(c.slug) }, "Set limit")))),
    h("p", { class: "foot" }, "Same as ./studio.sh budget set --daily USD [--channel slug]. Inside the running stack the settings files are read-only; then run it in a terminal."));
}
function workersTab() {
  return h("div", { class: "list", style: "max-width:640px" }, (RS.data?.services || []).map((s) => h("div", { class: "acct" }, h("span"), h("span", {}, s.name === "Postiz" ? "Publisher (Postiz)" : s.name, h("span", { class: "dim small" }, ` ${s.note}`)),
    h("span", { class: `tag ${s.state === "ok" ? "green" : s.state === "warn" ? "yellow" : "red"}` }, s.state === "ok" ? "working" : s.state === "warn" ? "stuck" : "down"), h("span"))));
}
async function notifications() {
  const c = await api("/api/connections").catch(() => ({}));
  const t = c.telegram, tg = t?.telegram || {};
  const ev = t?.events || {};
  const toggle = (k, on) => attempt(() => run(["notify", "events", `--${k}`, on ? "on" : "off"]), "Saved.").then(() => RS.render());
  const who = tg.chat?.name || (tg.chat?.username ? `@${tg.chat.username}` : "") || "linked";
  const head = tg.linked
    ? h("div", { class: "row" }, h("p", {}, `Telegram · ${who}${tg.bot ? ` · bot @${tg.bot}` : ""}`),
      h("button", { class: "btn sm", onclick: () => attempt(() => post("/api/telegram", { step: "unlink" }), "Telegram unlinked. The bot stays saved, so linking again is one scan.").then((r) => r && settleTelegram(false)) }, "Unlink"))
    : telegramSetup(tg, t);
  return h("div", {}, head,
    h("div", { class: "list", style: "max-width:520px;margin-top:12px" }, [["made", "🎬 A video is made"], ["posted", "✅ A video went up"], ["problem", "⚠️ Something needs you"]].map(([k, w]) => h("div", { class: "acct" }, h("span"), h("span", {}, w), h("span"),
      h("button", { class: `switch${ev[k] ? " on" : ""}`, role: "switch", "aria-checked": String(!!ev[k]), "aria-label": w, onclick: () => toggle(k, !ev[k]) })))),
    tg.linked ? h("div", { class: "row", style: "margin-top:12px" }, h("button", { class: "btn", onclick: () => attempt(() => run(["notify", "test"]), "Sent a test message.") }, "Send a test")) : null);
}
// Telegram setup on the page: paste the token from @BotFather, then scan the QR (or open the link) and
// press Start. The channel helper on this computer writes .env; the stack restarts with it afterwards.
function telegramSetup(tg, t) {
  const box = h("div", { class: "card", style: "max-width:520px;padding:16px" });
  const show = (...kids) => { box.replaceChildren(...kids.filter(Boolean)); };
  const fail = (e) => h("p", { class: "dim small", style: "color:var(--red,#e66)" }, e.message + (e.data?.hint ? ` · ${e.data.hint}` : ""));
  const linkStep = (res) => {
    const qr = h("div", { style: "width:180px;height:180px;background:#fff;padding:8px;border-radius:8px" }); qr.innerHTML = res.qr_svg || "";
    const state = h("p", { class: "dim small" }, "Waiting for you to press Start in Telegram…");
    show(h("p", {}, h("b", {}, "Last step: "), `scan this with your phone, or open the link, and press Start in the chat with @${res.bot}.`),
      h("div", { class: "row", style: "gap:16px;align-items:center;margin:12px 0" }, qr,
        h("a", { class: "btn", href: res.url, target: "_blank", rel: "noopener" }, "Open in Telegram")), state);
    waitForStart(state, box);
  };
  const start = (step, extra) => post("/api/telegram", { step, ...extra }).then(linkStep).catch((e) => { show(...form(e)); });
  const form = (err) => {
    if (tg.token) return [h("p", {}, `Telegram · not linked${tg.error ? ` (${tg.error})` : ""}`),
      h("p", { class: "dim small" }, `Your bot${tg.bot ? ` @${tg.bot}` : ""} is saved. Link it to your chat:`),
      h("div", { class: "row" }, h("button", { class: "btn", onclick: (e) => { e.target.disabled = true; start("start"); } }, "Link Telegram"),
        h("button", { class: "btn sm", onclick: () => { tg = { ...tg, token: false }; show(...form()); } }, "Use another bot")), err ? fail(err) : null];
    const input = h("input", { type: "password", placeholder: "123456789:AA…", "aria-label": "Bot token", autocomplete: "off", style: "flex:1;min-width:0" });
    const go = (e) => { const v = input.value.trim(); if (!v) return input.focus(); e.target.disabled = true; show(h("p", { class: "dim" }, "Saving the bot…")); start("token", { token: v }); };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") go(e); });
    return [h("p", {}, h("b", {}, "Set up Telegram"), h("span", { class: "dim" }, " · get a message when a video is made, goes up, or needs you")),
      h("ol", { class: "small", style: "padding-left:18px;line-height:1.7" },
        h("li", {}, "Open ", h("a", { href: "https://t.me/BotFather", target: "_blank", rel: "noopener" }, "@BotFather"), " in Telegram and send ", h("code", {}, "/newbot"), "."),
        h("li", {}, "Pick any name and a username ending in ", h("code", {}, "bot"), "."),
        h("li", {}, "Copy the token it gives you and paste it here.")),
      h("div", { class: "row", style: "gap:8px" }, input, h("button", { class: "btn", onclick: go }, "Connect")),
      h("p", { class: "dim small" }, "The token is saved in .env on this computer and never shown again."), err ? fail(err) : null];
  };
  if (!t) show(...form(), h("p", { class: "dim small" }, "Couldn't read the Telegram status; if Connect fails, run ./studio.sh up first."));
  else show(...form());
  return box;
}
async function waitForStart(state, box) {
  const until = Date.now() + 15 * 60 * 1000;
  while (box.isConnected && Date.now() < until) {
    try {
      const r = await post("/api/telegram", { step: "wait" });
      if (r.linked) { state.textContent = "Linked. Applying it to the studio…"; toast(`Telegram linked to ${r.chat?.name || "your chat"}.`); return settleTelegram(true); }
    } catch (e) { state.textContent = e.message + (e.data?.hint ? ` · ${e.data.hint}` : ""); return; }
  }
  if (box.isConnected) state.textContent = "The link expired. Reload this tab for a new one.";
}
// After linking or unlinking the stack restarts with the new .env; show the tab once it reports the change.
async function settleTelegram(linked) {
  for (let i = 0; i < 45; i++) {
    await new Promise((r) => setTimeout(r, 2000));
    const c = await api("/api/connections").catch(() => null);
    if (c?.telegram && !!c.telegram.telegram?.linked === linked) break;
  }
  RS.token = null; RS.render();
}
// First "Connect" on a platform with no developer app yet: say why, list the steps, give the command,
// then "I've done it, connect" tries again. (Self-hosted: each user brings their own app per platform.)
const APP_GUIDE = {
  youtube: { name: "YouTube", app: "a Google Cloud project", mins: "about 10 minutes", url: "https://console.cloud.google.com", steps: (cb) => [
    "Create a project and turn on YouTube Data API v3.",
    "OAuth consent screen: choose External, add yourself as a test user, then press Publish app (in Testing, Google signs you out every 7 days).",
    ["Credentials → Create OAuth client ID → Web application. Under Authorized redirect URIs add:", cb],
    "Keep the client ID and secret for the next step."] },
  meta: { name: "Facebook and Instagram", app: "a Meta developer app (one app covers both)", mins: "about 10 minutes", url: "https://developers.facebook.com/apps", steps: (cb) => [
    "Create app → Other → Business, then add the Facebook Login product.",
    ["Facebook Login → Settings → Valid OAuth Redirect URIs:", cb],
    "App settings → Basic: keep the App ID and App Secret for the next step.",
    "Instagram must be a Professional account (Business or Creator) linked to a Facebook Page you manage."] },
  tiktok: { name: "TikTok", app: "a TikTok developer app", mins: "about 15 minutes", url: "https://developers.tiktok.com/apps", steps: (cb) => [
    "Create an app, add Login Kit and Content Posting API (Direct Post).",
    ["Login Kit → Redirect URI:", cb],
    "Keep the Client key and Client secret for the next step. Until TikTok audits your app, posts stay private."] },
};
const copyBtn = (text) => h("button", { class: "btn sm", onclick: () => navigator.clipboard?.writeText(text).then(() => toast("Copied.")) }, "Copy");
const codeLine = (text) => h("div", { class: "row", style: "margin-top:6px" }, h("code", {}, text), copyBtn(text));
// Connect needs two things the user sets up once: a public https address (a tunnel to this computer,
// since no platform accepts localhost) and their own developer app. This shows whichever is missing.
function appGuide(platform, info) {
  const app = info.app || ({ instagram: "meta", facebook: "meta" }[platform] || platform);
  const g = APP_GUIDE[app]; if (!g) { toast(info.error, { err: true }); return Promise.resolve(false); }
  const tunnel = info.needs_tunnel || info.kind === "no_tunnel";
  const cb = info.redirect_uri || `https://<your-address>/oauth/${app}/callback`;
  const cmd = `./studio.sh auth ${app}-app`;
  const tunnelPart = tunnel ? [
    h("h4", {}, "1. A public address for this computer"),
    h("p", {}, `${g.name} sends you back here after you sign in, and it won't accept a localhost address. So this computer needs a real https address: a subdomain you own (or a free fixed ngrok domain) with a tunnel to it. It only has to run while you connect or reconnect.`),
    h("ol", { class: "guide" },
      h("li", {}, "Pick one way to get an address that never changes:",
        h("ul", { class: "guide" },
          h("li", {}, h("b", {}, "Cloudflare"), " (free, needs your own domain on Cloudflare): Zero Trust → Networks → Tunnels → create a tunnel, then add a public hostname like studio.yourdomain.com pointing to:", codeLine("http://localhost:4021")),
          h("li", {}, h("b", {}, "ngrok"), " (no domain needed): sign up, claim your free static domain, then run:", codeLine("ngrok http --url=<your-domain>.ngrok-free.app 4021")))),
      h("li", {}, "Port 4021 only answers the sign-in, so your dashboard is not on the internet. Don't use a trycloudflare.com address: it changes every time."),
      h("li", {}, "Save the address and test it (in a Terminal, in the reel-studio folder):", codeLine("./studio.sh tunnel set https://studio.yourdomain.com"), codeLine("./studio.sh tunnel check"))),
    h("h4", {}, `2. Your own ${g.name} app`)] : [];
  return dialog((box, close) => { box.classList.add("wide"); box.append(...[ 
    h("h3", {}, `Set up ${g.name} first`),
    h("p", {}, `reel-studio runs on your own computer, so it posts through your own app on each platform. It's free and takes ${g.mins}, once.`),
    h("p", {}, h("b", {}, "Easiest:"), " open Claude Code in the reel-studio folder and type ", h("code", {}, "/connect"), ". Claude makes the address and the app with you. Or run ", h("code", {}, "./setup.sh --connect"), " for the same steps in the setup chat, or follow them below."),
    ...tunnelPart,
    info.kind === "no_tunnel" ? h("p", { class: "small" }, `If you already made the ${g.name} app, only check that its redirect address matches the one shown after tunnel set.`) : null,
    h("ol", { class: "guide" },
      h("li", {}, "Open ", h("a", { href: g.url, target: "_blank", rel: "noopener" }, g.url.replace("https://", "")), "."),
      g.steps(cb).map((t) => Array.isArray(t) ? h("li", {}, t[0], codeLine(t[1])) : h("li", {}, t)),
      h("li", {}, "In a Terminal, in the reel-studio folder, run this and paste the two values when it asks (they stay hidden):", codeLine(cmd))),
    h("p", { class: "small dim" }, "The same steps in more detail: docs/providers/direct.md in the reel-studio folder."),
    h("div", { class: "acts" }, h("button", { class: "btn", onclick: () => close(false) }, "Later"),
      h("a", { class: "btn", href: `${location.protocol}//${location.hostname}:4019/?mode=connect`, target: "_blank", rel: "noopener", onclick: () => close(false) }, "Set it up with Claude"),
      h("button", { class: "btn primary", autofocus: true, onclick: () => close(true) }, "I've done it, connect"))].filter(Boolean)); });
}
async function connections() {
  const c = await api("/api/connections").catch((e) => ({ error: e.message }));
  if (c.error) return h("div", { class: "alert" }, c.error);
  const accts = c.accounts;
  const connect = async (platform, again) => {
    let r = null;
    try { r = await post("/api/accounts/connect", { platform }); }
    catch (e) {
      if ((e.data?.kind === "no_app" || e.data?.kind === "no_tunnel") && !again) { if (await appGuide(platform, e.data)) return connect(platform, true); return; }
      toast(e.message + (e.data?.hint ? ` · ${e.data.hint}` : ""), { err: true }); return;
    }
    if (r?.url) { window.open(r.url, "_blank", "noopener"); toast("Sign in in the new window. reel-studio never sees your password."); }
  };
  const acctMenu = (e, a) => { const r = e.currentTarget.getBoundingClientRect(); menu(r.left - 150, r.bottom + 4, [
    { label: "Reconnect", do: () => accountDo(a, "reconnect") },
    { label: a.status === "paused" ? "Resume posting here" : "Pause posting here", do: () => accountDo(a, a.status === "paused" ? "resume" : "pause") },
    { label: "Choose channels…", do: () => chooseChannels(a) }, "-",
    { label: "Disconnect…", do: () => disconnect(a) }]); };
  // the channel's picture comes through the dashboard (the CSP blocks other sites); the platform letters if it fails
  const acctAv = (a) => { const txt = () => h("span", { class: "av" }, String(a.platform).slice(0, 2).toUpperCase());
    if (!a.avatar_url || !a.id) return txt();
    const img = h("img", { class: "av", src: `/api/accounts/${a.id}/avatar?u=${[...a.avatar_url].reduce((n, ch) => (n * 31 + ch.charCodeAt(0)) >>> 0, 7).toString(36)}`, alt: "" });
    img.addEventListener("error", () => img.replaceWith(txt()), { once: true });
    return img; };
  const rows = accts === null ? h("div", { class: "acct" }, h("span"), h("span", { class: "dim" }, "Direct Connect isn't in this build. Posts go through Postiz."), h("span"), h("span"))
    : accts.length ? accts.map((a) => h("div", { class: "acct" }, acctAv(a),
      h("span", {}, a.handle, h("span", { class: "dim small" }, ` ${a.platform} · Posts for ${(a.channels || []).map((x) => chName(x.slug || x.channel || x)).join(", ") || "no channel"}`)),
      h("span", { class: `tag ${a.status === "connected" ? "green" : a.status === "paused" ? "gray" : "red"}` }, a.status === "expired" ? "signed out" : a.status),
      h("span", { class: "row" }, a.status === "expired" ? h("button", { class: "btn sm primary", onclick: () => accountDo(a, "reconnect") }, "Reconnect") : null,
        h("button", { class: "btn sm ghost", "aria-label": "More", onclick: (e) => acctMenu(e, a) }, "⋯"))))
    : h("div", { class: "acct" }, h("span"), h("span", { class: "dim" }, "Nothing connected yet."), h("span"), h("span"));
  const have = new Set((accts || []).map((a) => a.platform));
  return h("div", {}, h("p", { class: "lede" }, "Social accounts your channels post to. Sign-in happens on each platform's own page; reel-studio never sees a password."),
    accts !== null ? h("div", { class: "row", style: "margin-bottom:10px" }, ["youtube", "instagram", "facebook", "tiktok"].map((p) => h("button", { class: "btn", onclick: () => connect(p) }, `Connect ${{ youtube: "YouTube", instagram: "Instagram", facebook: "Facebook", tiktok: "TikTok" }[p]}`))) : null,
    h("h2", { class: "sub" }, `Connected${accts ? ` · ${accts.length}` : ""}`), h("div", { class: "list" }, rows),
    c.accounts_error ? h("p", { class: "err small" }, c.accounts_error) : null,
    c.telegram ? [h("h2", { class: "sub" }, "Telegram"), h("div", { class: "list" }, h("div", { class: "acct" }, h("span", { class: "av" }, "TG"),
      h("span", {}, `Telegram · ${c.telegram.telegram?.chat || "not linked"}`, h("span", { class: "dim small" }, ` · ${Object.values(c.telegram.events || {}).filter(Boolean).length} kinds on`)),
      h("span"), h("a", { class: "btn sm", href: "#/settings/notifications" }, "Settings")))] : null,
    accts !== null && !have.has("tiktok") ? h("p", { class: "foot" }, "TikTok posts stay private until your own TikTok app passes its audit.") : null);
}
async function accountDo(a, what) {
  const r = await attempt(() => post(`/api/accounts/${a.id}/${what}`, {}), what === "pause" ? "Paused. Its posts wait." : what === "resume" ? "Posting there again." : null);
  if (r?.url) { window.open(r.url, "_blank", "noopener"); toast("Sign in in the new window."); }
  RS.render();
}
async function chooseChannels(a) {
  const have = new Set((a.channels || []).map((x) => x.slug || x.channel || x));
  const picked = await dialog((box, close) => {
    const boxes = (RS.data?.channels || []).map((c) => h("label", { style: "display:flex;gap:8px;align-items:center" }, h("input", { type: "checkbox", value: c.slug, checked: have.has(c.slug) }), c.name));
    box.append(h("h3", {}, `Channels that post to ${a.handle}`), h("p", {}, "Ticking a channel books its waiting posts here too, from the next post on."), ...boxes,
      h("div", { class: "acts" }, h("button", { class: "btn", onclick: () => close(null) }, "Cancel"), h("button", { class: "btn primary", onclick: () => close(boxes.map((b) => b.querySelector("input")).filter((i) => i.checked).map((i) => i.value)) }, "Save")));
  });
  if (!picked) return;
  const gone = [...have].filter((s) => !picked.includes(s));
  if (picked.length) await attempt(() => post(`/api/accounts/${a.id}/assign`, { channels: picked, include_booked: true }));
  for (const s of gone) await attempt(() => post(`/api/accounts/${a.id}/unassign`, { channel: s }));
  toast("Saved."); RS.render();
}
async function disconnect(a) {
  const info = await api(`/api/accounts/${a.id}`).catch(() => ({}));
  const n = info.booked ?? 0;
  if (!(await confirmBox({ title: `Disconnect ${a.handle}?`, text: `${n} booked post${n === 1 ? "" : "s"} stop going to ${a.platform}. Reconnecting later picks them back up.`, ok: "Disconnect", danger: true }))) return;
  await attempt(() => post(`/api/accounts/${a.id}/disconnect`, { confirm: true }), "Disconnected.");
  RS.render();
}
})();
