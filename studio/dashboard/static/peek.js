// The side peek (a post or a video beside the page; Esc closes, ↑/↓ step, open as full page), the
// cover picker and captions, the channel page and Settings (Connections and the rest).
"use strict";
(() => {
const { h, api, post, run, attempt, toast, dialog, confirmBox, promptBox, menu, popCard, closePops, money, when, clock, len, tag, chName, STAGE_WORDS } = RS;
const PLATFORMS = [["youtube", "YouTube", "Title, privacy"], ["instagram", "Instagram", "Own caption · share to feed"], ["facebook", "Facebook", "Page caption"], ["tiktok", "TikTok", "Own caption"]];
const peek = document.getElementById("peek");
let current = null;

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
      v.status === "active" ? h("button", { class: "btn", onclick: () => RS.stopVideo(v.id, v.title) }, "Stop making it") : null));
  if (opts.focus === "script") setTimeout(() => { const d = box.querySelector("[data-k=script]"); if (d) { d.open = true; d.scrollIntoView({ block: "start" }); } }, 0);
  return box;
}

// ---------- the post panel ----------
function postPanel(p, opts) {
  const fails = (p.targets || []).filter((t) => t.status === "failed");
  const editable = p.can_move;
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
      attempt(() => run(["post", "caption", String(p.id), "--text", text, ...(platform ? ["--platform", platform] : [])]), platform ? `Saved the ${platform} caption.` : "Caption saved.");
    }, 900); };
  };
  const plats = (p.platforms || []).map((x) => x.platform);
  const goes = PLATFORMS.filter(([k]) => !plats.length || plats.includes(k) || (k === "instagram" && plats.includes("instagram-standalone")));
  const stateOf = (k) => (p.targets || []).find((t) => t.platform === k)?.status;
  const tz = p.timezone || "UTC";
  const hist = p.history || [];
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
    h("div", { class: "player" }, player),
    sec("Cover", strip, coverNote),
    sec("Caption", h("p", { class: "faint small", style: "margin:0 0 6px" }, "One text for every platform. Open a platform below to write its own."),
      h("textarea", { "aria-label": "Caption", disabled: !editable, oninput: saveCaption(null) }, p.caption?.text || ""),
      goes.map(([k, name, what]) => h("details", { class: "plat" }, h("summary", {}, `${name} `, h("span", { class: "faint small" }, what)),
        h("div", {}, h("textarea", { "aria-label": `${name} caption`, disabled: !editable, placeholder: "Empty: it uses the caption above.", oninput: saveCaption(k) }, (p.caption?.platforms || {})[k] || ""))))),
    h("div", { class: "peekfoot" },
      editable ? [h("button", { class: "btn", onclick: () => RS.moveDialog(p.id, p.title).then(reopen) }, "Move to…"),
        h("button", { class: "btn", onclick: () => RS.postNow(p).then(reopen) }, "Post now"),
        p.status !== "ready" ? h("button", { class: "btn", onclick: () => RS.unschedule(p).then(reopen) }, "Unschedule") : null]
        : h("span", { class: "dim small" }, "It was handed to the publisher: change it on the platform."),
      h("span", { class: "sp" }), editable ? h("span", { class: "faint small" }, "Edits save as you type") : null),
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
// ---------- channel settings: one window, a tab per area (General ... Production) ----------
const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const TELL = { narrator: "One narrator tells it", dialogue: "The characters talk, each in their own voice", both: "A narrator plus the characters' voices" };
const PLATS = [["youtube", "YouTube"], ["instagram", "Instagram"], ["facebook", "Facebook"], ["tiktok", "TikTok"]];
RS.pickVisual = (slug, c) => RS.channelSettings(slug, c, c.look?.kind === "skill" ? "current" : "looks");
RS.channelSettings = async function (slug, c, start) {
  const data = await api("/api/looks").catch(() => ({ looks: [], skills: [] }));
  let S = c.settings || {};
  let cur = c.look || { kind: "builtin", colors: "midnight" };
  const fmt = c.format;
  const F = () => (S.formats || {})[fmt] || Object.values(S.formats || {})[0] || {};
  const fmtArgs = Object.keys(S.formats || {}).length > 1 && fmt ? ["--format", fmt] : [];
  let visualChanged = false, anyChange = false;
  const result = await dialog((box, close) => {
    box.className = "dialog settings";
    const status = h("span", { class: "dim small", role: "status" });
    let busy = false, current = start;
    const say = (t) => { status.textContent = t; if (t === "Saved.") setTimeout(() => { if (status.textContent === t) status.textContent = ""; }, 2500); };
    // run one channel command; refresh what the window shows from its answer
    const save = async (argv, okText, opts = {}) => {
      if (busy) return null;
      busy = true; box.classList.add("busy"); say(opts.wait || "Saving…");
      const r = await attempt(() => run(argv), okText);
      busy = false; box.classList.remove("busy");
      if (!r) { say(""); return null; }
      anyChange = true; say("Saved.");
      if (r.settings) S = r.settings;
      else { const fresh = await api(`/api/channels/${slug}`).catch(() => null); if (fresh) { S = fresh.settings || S; c = fresh; } }
      if (r.look) { cur = r.look; visualChanged = true; }
      if (opts.rerender !== false) show(current);
      return r;
    };
    const edit = (args, ok) => save(["channel", "edit", slug, ...args], ok);
    const applyLook = (args, okText) => save(["channel", "look", slug, ...args], okText, { wait: args.includes("--skill") ? "Loading the skill… (a GitHub repo can take a minute)" : "Saving…" });

    // building blocks: a settings row, text that saves when you leave it, a select, a switch
    const row = (title, desc, control, extra) => h("div", { class: "srow" }, h("div", { class: "stext" }, h("div", { class: "stitle" }, title, extra || null), desc ? h("div", { class: "sdesc" }, desc) : null), h("div", { class: "sctl" }, control));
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
    const sub = (t) => h("h3", { class: "ssub" }, t);
    const inUse = () => h("span", { class: "tag green" }, "In use");
    const useBtn = (args, name) => h("button", { class: "btn", onclick: () => applyLook(args, `Visual set to ${name}.`) }, "Use");

    const pages = {};
    pages.general = () => [...head("General", "What the channel is about. The writers and the topic ideas follow these."),
      row("Name", "Shown on the dashboard and in Telegram messages.", field(S.name, (v) => edit(["--name", v]), { label: "Name" })),
      row("Niche", "What the videos are about.", field(S.niche, (v) => edit(["--niche", v]), { label: "Niche" })),
      row("Audience", "Who they are for.", field(S.audience, (v) => edit(["--audience", v]), { label: "Audience" })),
      row("Language", "A code such as en, he or pt-BR. Scripts, research and voices follow it.", field(S.language, (v) => edit(["--language", v.trim()]), { label: "Language", width: "90px" })),
      h("div", { class: "srow col" }, h("div", { class: "stext" }, h("div", { class: "stitle" }, "The channel idea"), h("div", { class: "sdesc" }, "In your own words: the tone, what a viewer gets, what to avoid.")),
        field(S.idea, (v) => edit(["--idea", v]), { multiline: true, rows: 6, label: "Channel idea" }))];

    pages.narrator = () => {
      const list = h("div", {}, h("div", { class: "srow" }, h("div", { class: "sdesc" }, "Loading the voices…")));
      const search = h("input", { placeholder: "Search voices", "aria-label": "Search voices", style: "width:220px" });
      let rows = [];
      let audio = null;
      const play = (id, btn) => {
        if (audio) { audio.pause(); document.querySelectorAll(".settings .play.on").forEach((b) => b.classList.remove("on")); if (audio.dataset.id === id) { audio = null; return; } }
        audio = new Audio(`/api/voices/${encodeURIComponent(id)}/sample.mp3`); audio.dataset.id = id;
        btn.classList.add("on"); audio.onended = () => btn.classList.remove("on");
        audio.play().catch(() => { btn.classList.remove("on"); toast("Could not play that sample.", { err: true }); });
      };
      const draw = () => {
        const q = search.value.trim().toLowerCase();
        const shown = rows.filter((v) => !q || `${v.id} ${v.name} ${v.description}`.toLowerCase().includes(q));
        list.replaceChildren(...shown.map((v) => {
          const on = v.id === S.voice?.name;
          const btn = h("button", { class: "btn play", "aria-label": `Play ${v.name}`, onclick: () => play(v.id, btn) }, "▶");
          return row(v.name || v.id, `${v.description || ""}${v.name !== v.id ? ` · ${v.id}` : ""}`, h("span", { class: "row" }, btn, on ? inUse() : h("button", { class: "btn", onclick: () => edit(["--voice", v.id], `Narrator set to ${v.name || v.id}.`) }, "Use")));
        }));
        if (!shown.length) list.replaceChildren(h("div", { class: "srow" }, h("div", { class: "sdesc" }, "No voice matches.")));
      };
      search.addEventListener("input", draw);
      api("/api/voices").then((r) => { rows = r.voices || []; draw(); }).catch((e) => list.replaceChildren(h("div", { class: "srow" }, h("div", { class: "sdesc" }, e.message))));
      const speeds = [0.8, 0.85, 0.9, 0.95, 1, 1.05, 1.1, 1.15, 1.2, 1.3].map((x) => [x, `${x}×`]);
      return [...head("Narrator", "Who tells the videos and how. New scripts and voice-overs follow it; finished videos stay."),
        row("How it's told", TELL[S.telling] || "", select(S.telling, Object.entries({ narrator: "Narrator", dialogue: "Dialogue", both: "Both" }), (v) => save(["channel", "telling", slug, v], "Saved."), "How it's told")),
        row("Speed", "How fast the narrator speaks.", select(S.voice?.speed ?? 1, speeds, (v) => edit(["--speed", v]), "Speed")),
        h("div", { class: "ssubrow" }, sub("Voice"), search), list];
    };

    pages.writing = () => {
      const f = F();
      const [lo, hi] = f.lines || [4, 7];
      const nums = (n, to) => Array.from({ length: to - n + 1 }, (_, i) => [n + i, String(n + i)]);
      const min = select(lo, nums(1, 20), (v) => edit(["--lines", `${v}-${Math.max(+v, +max.value)}`, ...fmtArgs]), "Fewest lines");
      const max = select(hi, nums(1, 30), (v) => edit(["--lines", `${Math.min(+min.value, +v)}-${v}`, ...fmtArgs]), "Most lines");
      const prompt = (role, title, desc) => {
        const ta = h("textarea", { rows: 14, class: "mono", "aria-label": title }, "Loading…");
        let orig = "";
        run(["channel", "prompt", slug, role, ...fmtArgs]).then((r) => { orig = r.text; ta.value = r.text; }).catch((e) => { ta.value = e.message; });
        return h("div", { class: "srow col" }, h("div", { class: "stext" }, h("div", { class: "stitle" }, title), h("div", { class: "sdesc" }, desc)), ta,
          h("div", { class: "row end" },
            h("button", { class: "btn", onclick: async () => { if (await confirmBox({ title: `Reset the ${role} prompt?`, text: "It goes back to the template's text. Your changes are lost.", ok: "Reset", danger: true })) save(["channel", "prompt", slug, role, "--reset", ...fmtArgs], "Prompt reset."); } }, "Reset to template"),
            h("button", { class: "btn primary", onclick: () => { if (ta.value === orig) { say("No change."); return; } save(["channel", "prompt", slug, role, "--set", ta.value, ...fmtArgs], "Prompt saved."); } }, "Save prompt")));
      };
      return [...head("Writing", "How scripts are written and checked. New scripts follow it."),
        row("Script length", "Lines of narration in each video.", h("span", { class: "row" }, min, h("span", { class: "dim small" }, "to"), max, h("span", { class: "dim small" }, "lines"))),
        row("Review rounds", "How many times the reviewer may send a script back for a rewrite.", select(S.review?.max_rounds ?? 2, [0, 1, 2, 3, 4, 5].map((n) => [n, String(n)]), (v) => edit(["--review-rounds", v]), "Review rounds")),
        prompt("writer", "Writer prompt", "What the writer is told for every script (Markdown)."),
        prompt("reviewer", "Reviewer prompt", "What the reviewer checks before a script is voiced.")];
    };

    pages.posting = () => {
      const f = F();
      const days = f.days || DAYS;
      const times = h("span", { class: "row wrap" }, (f.slots || []).map((t) => h("span", { class: "time" }, t, h("button", { "aria-label": `Remove ${t}`, onclick: () => save(["channel", "slots", slug, "--remove", t, ...fmtArgs], `Removed ${t}.`) }, "×"))),
        h("button", { class: "btn", onclick: async () => { const t = await promptBox({ title: "Add a posting time", text: `HH:MM, in ${f.timezone}.`, value: "12:00" }); if (t) save(["channel", "slots", slug, "--add", t, ...fmtArgs], `Added ${t}.`); } }, "+ Add time"));
      const dayBtns = h("span", { class: "days" }, DAYS.map((d) => h("button", { class: `dayb${days.includes(d) ? " on" : ""}`, "aria-pressed": String(days.includes(d)), onclick: () => {
        const next = days.includes(d) ? days.filter((x) => x !== d) : DAYS.filter((x) => days.includes(x) || x === d);
        if (!next.length) { say("A channel needs at least one day."); return; }
        save(["channel", "posting", slug, "--days", next.join(",")], "Saved.");
      } }, d.slice(0, 2))));
      const plats = f.platforms || [];
      return [...head("Posting", "When and where finished videos go. They show as free slots on the calendar."),
        row("Posting times", `In ${f.timezone || "the channel's time zone"}. A finished video takes the next free one.`, times),
        row("Days", "The days this channel posts.", dayBtns),
        row("When a video is finished", f.auto === false ? "It waits under \"Ready, no slot\" until you place it." : "It takes the next free time. You can still move it.",
          select(f.auto === false ? "hold" : "auto", [["auto", "Schedule automatically"], ["hold", "Hold for me"]], (v) => save(["channel", "posting", slug, v === "auto" ? "--auto" : "--hold"], "Saved."), "When a video is finished")),
        row("Plans ahead", "How many days of posting times the calendar holds.", select(f.days_ahead ?? 7, [1, 2, 3, 5, 7, 10, 14, 21, 30].map((n) => [n, `${n} day${n > 1 ? "s" : ""}`]), (v) => edit(["--days-ahead", v]), "Plans ahead")),
        sub("Platforms"),
        ...PLATS.map(([id, name]) => row(name, plats.includes(id) ? "Videos go here." : "Not posting here.", toggle(plats.includes(id), (on) => {
          const next = on ? [...plats, id] : plats.filter((x) => x !== id);
          if (!next.length) { say("Keep at least one platform."); return; }
          edit(["--platforms", next.join(","), ...fmtArgs]);
        }, `Post to ${name}`))),
        h("p", { class: "sintro" }, "Accounts are connected under Settings → Connections.")];
    };

    pages.ending = () => {
      const e = S.ending || { kind: "none" };
      const end = (k, v) => save(["channel", "ending", slug, `--ending${k ? `-${k}` : ""}`, v], "Saved.");
      const site = S.website;
      const url = h("input", { value: site?.url || "", placeholder: "https://your-site.com", "aria-label": "Website" });
      return [...head("Ending & website", "How every video ends, and the site the scripts may point to."),
        row("Ending", { follow: "Ask viewers to follow.", link: "Send viewers to a link.", product: "Point to a product.", none: "No special ending." }[e.kind || "none"],
          select(e.kind || "none", [["none", "None"], ["follow", "Follow"], ["link", "Link"], ["product", "Product"]], (v) => end("", v), "Ending")),
        (e.kind && e.kind !== "none") ? row("Last line", "What the narrator says (or the card shows) last.", field(e.line, (v) => end("line", v), { label: "Last line" })) : null,
        (e.kind && e.kind !== "none") ? row("Shown as", null, select(e.mode || "voice+screen", [["voice+screen", "Voice and end card"], ["screen", "End card only"]], (v) => end("mode", v), "Shown as")) : null,
        (e.kind === "link" || e.kind === "product") ? row("Link", "Where viewers go. It goes in the caption and on the end card.", field(e.url, (v) => end("url", v.trim()), { label: "Link", placeholder: "https://" })) : null,
        sub("Website"),
        row("Website", site?.brief ? `Read. The writers use ${site.brief}${site.promote === false ? " but don't promote it" : ""}.` : site?.url ? "Noted, not read yet." : "Claude reads a few pages and writes a brief for the writers.",
          h("span", { class: "row" }, url, h("button", { class: "btn", onclick: () => { const v = url.value.trim(); if (!v) { url.focus(); return; } save(["channel", "website", slug, v], "Website read.", { wait: "Reading the site… (about a minute)" }); } }, site?.brief ? "Read again" : "Read it")))];
    };

    pages.production = () => {
      const f = F();
      const per = fmt === "long" ? "per_week" : "per_day";
      const budget = h("input", { value: S.budget ?? "", "aria-label": "Daily limit", style: "width:90px", placeholder: "none" });
      budget.addEventListener("change", () => { const v = budget.value.trim(); if (!(+v > 0)) { say("A number of dollars, e.g. 4."); return; } save(["budget", "set", "--daily", v, "--channel", slug], "Saved."); });
      return [...head("Production", "How much the channel makes and spends."),
        row("Making videos", c.enabled ? "On: it writes and makes videos at its pace." : "Off: nothing new is started. Previews still work.", toggle(c.enabled, async (on) => {
          await RS.lineOn(slug, on); const fresh = await api(`/api/channels/${slug}`).catch(() => null); if (fresh) c = fresh; anyChange = true; show("production");
        }, "Making videos")),
        row(fmt === "long" ? "Videos a week" : "Videos a day", "A hard limit: it never starts more.", select(f[per] ?? 1, Array.from({ length: 10 }, (_, i) => [i + 1, String(i + 1)]), (v) => edit([`--${per.replace("_", "-")}`, v, ...fmtArgs]), "Pace")),
        row("Daily limit", "US dollars a day. Scripts wait until midnight once it is reached.", h("span", { class: "row" }, h("span", { class: "dim" }, "$"), budget)),
        row("A person approves each video", "Every finished video waits in Needs you until you approve it.", toggle(S.review?.human, (on) => edit([on ? "--human-review" : "--no-human-review"]), "Human review"))];
    };

    // the visual tabs
    pages.looks = () => [...head("Built-in looks", "Colour sets drawn by reel-studio itself. Picking one stops using a skill."),
      ...data.looks.map((lk) => { const on = cur.kind === "builtin" && cur.colors === lk.name; return row(lk.name, lk.description, on ? inUse() : useBtn(["--look", lk.name], lk.name), swatches(lk)); }),
      h("div", { class: "srow" }, h("div", { class: "stext" }, h("div", { class: "stitle" }, "Try it"), h("div", { class: "sdesc" }, "Render a short test (up to 10 seconds) in the saved look. Never posted.")), h("div", { class: "sctl" }, h("button", { class: "btn", onclick: () => { close(true); startTest(slug); } }, "Render a test")))];
    pages.skills = () => {
      const known = new Set(data.skills.map((x) => x.source));
      const local = h("div", {}, h("div", { class: "srow" }, h("div", { class: "sdesc" }, "Looking for video skills on this computer…")));
      run(["skills", "list"]).then((r) => {
        const items = (r.skills || []).filter((x) => !known.has(x.path));
        local.replaceChildren(...(items.length ? items.map((x) => row(x.name, x.description, (cur.kind === "skill" && cur.source === x.path) ? inUse() : useBtn(["--skill", x.path], x.name)))
          : [h("div", { class: "srow" }, h("div", { class: "sdesc" }, "No other video skills in ~/.claude/skills."))]));
      }).catch((e) => local.replaceChildren(h("div", { class: "srow" }, h("div", { class: "sdesc" }, e.data?.no_host ? "Run ./studio.sh up to list the skills on this computer." : e.message))));
      const used = data.skills.map((x) => row(x.name, x.description || `Used by ${x.channels.join(", ")}`, (cur.kind === "skill" && cur.source === x.source) ? inUse() : useBtn(["--skill", x.source], x.name)));
      return [...head("Skills", "Claude Code skills that make the whole video. They render on agent workers."),
        used.length ? sub("Used by your channels") : null, ...used, sub("On this computer"), local];
    };
    pages.load = () => {
      const src = h("input", { placeholder: "https://github.com/owner/repo", "aria-label": "Skill folder or GitHub address" });
      const style = h("input", { placeholder: "optional, e.g. neon", "aria-label": "Skill style" });
      const load = () => { const v = src.value.trim(); if (!v) { src.focus(); return; } applyLook(["--skill", v, ...(style.value.trim() ? ["--skill-style", style.value.trim()] : [])], "New visual loaded."); };
      src.addEventListener("keydown", (e) => { if (e.key === "Enter") load(); });
      return [...head("Load a new visual", "A Claude Code skill: a folder with a SKILL.md, or a GitHub repo of one."),
        row("Where it is", "A GitHub address, a GitHub Pages page, or a folder on this computer.", src),
        row("Style", "If the skill has several styles, the one to use.", style),
        row("", null, h("button", { class: "btn primary", onclick: load }, "Load and use"))];
    };
    pages.current = () => {
      if (cur.kind !== "skill") return pages.looks();
      const st = h("input", { value: cur.style || "", placeholder: "the skill's default", "aria-label": "Style" });
      const col = h("select", { "aria-label": "Caption colours" }, data.looks.map((lk) => h("option", { value: lk.name, selected: lk.name === cur.colors }, lk.name)));
      return [...head(cur.skill || "This skill", cur.description || shortSource(cur.source)),
        row("Source", null, h("span", { class: "dim small mono" }, shortSource(cur.source))),
        row("Style", "The skill's style this channel uses.", st),
        row("Caption colours", "Captions and covers are drawn by reel-studio in these colours.", col),
        row("", null, h("button", { class: "btn primary", onclick: () => applyLook(["--skill-style", st.value.trim(), "--colors", col.value], "Saved.") }, "Save")),
        row("Stop using this skill", "Go back to a built-in look.", h("button", { class: "btn", onclick: () => applyLook(["--no-skill"], "Back to the built-in look.") }, "Stop"))];
    };

    const NAV = [
      ["general", "General", "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z|M4 21a8 8 0 0 1 16 0"],
      ["narrator", "Narrator", "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z|M5 11a7 7 0 0 0 14 0M12 18v3"],
      ["writing", "Writing", "M4 20h4L19 9l-4-4L4 16z"], "-",
      ["current", "This skill", "M12 3l9 5-9 5-9-5z|M3 13l9 5 9-5", () => cur.kind === "skill"],
      ["looks", "Built-in looks", "M12 3a9 9 0 1 0 0 18c1 0 2-1 2-2 0-2 2-2 3-2h1a3 3 0 0 0 3-3 9 9 0 0 0-9-9z"],
      ["skills", "Skills", "M4 7h16M4 12h16M4 17h10"],
      ["load", "Load new visual", "M12 4v12M6 10l6 6 6-6|M4 20h16"], "-",
      ["posting", "Posting", "M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z|M3 10h18M8 3v4M16 3v4"],
      ["ending", "Ending & website", "M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1|M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1"],
      ["production", "Production", "M3 20V10l6 4v-4l6 4V5h6v15z"]];
    const pane = h("div", { class: "spane" });
    const nav = h("nav", { class: "snav" });
    const note = h("div", { class: "snote" });
    const drawNav = () => {
      nav.replaceChildren(...NAV.filter((n) => n === "-" || !n[3] || n[3]()).map((n) => n === "-" ? h("div", { class: "ssep" })
        : h("button", { "data-k": n[0], class: n[0] === current ? "on" : "", onclick: () => show(n[0]) }, RS.icon(n[2]), n[1])), note);
      note.replaceChildren("Look: ", h("b", {}, lookLabel(cur)), h("br"), "Voice: ", h("b", {}, S.voice?.name || "default"), h("br"), "Changes save as you make them.");
    };
    function show(key) {
      if (key === "current" && cur.kind !== "skill") key = "looks";
      current = key; drawNav();
      const top = pane.scrollTop;
      pane.replaceChildren(...pages[key]().filter(Boolean));
      pane.scrollTop = top;
    }
    box.append(h("header", { class: "shdr" }, h("h3", {}, `${c.name} · Settings`), status,
      h("button", { class: "x", "aria-label": "Close", onclick: () => close(true) }, "×")),
      h("div", { class: "sbody" }, nav, pane));
    nav.addEventListener("click", () => { pane.scrollTop = 0; }, true);
    show(start || "general");
  });
  if (visualChanged && cur.kind === "skill") await agentCheck();
  if (visualChanged && await confirmBox({ title: "Try the new visual?", text: "Render a short test (up to 10 seconds) in this look. It takes a few minutes and is never posted.", ok: "Render a test" })) await startTest(slug);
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
        h("div", {}, h("p", { class: "small" }, `“${t.topic}”`), h("p", { class: "dim small" }, "A short test of this visual (up to 10 seconds). It is never posted."),
          h("div", { class: "row" }, h("button", { class: "btn sm", onclick: () => startTest(slug) }, "Test again"), forget)));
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
RS.channelPage = async function (slug) {
  const c = await api(`/api/channels/${slug}`).catch((e) => ({ error: e.message }));
  if (c.error) return h("div", { class: "page" }, h("div", { class: "alert" }, c.error));
  const reload = () => RS.render();
  const slotCmd = async (args, ok) => { const r = await attempt(() => run(["channel", "slots", slug, ...args]), ok); if (r) reload(); };
  const addTime = async () => { const t = await promptBox({ title: "Add a posting time", text: `HH:MM, in ${c.timezone}.`, value: "12:00" }); if (t) slotCmd(["--add", t], `Added ${t}.`); };
  const setPosting = async (auto) => { const r = await attempt(() => run(["channel", "posting", slug, auto ? "--auto" : "--hold"]), auto ? "Finished videos are booked by themselves." : "Finished videos wait for you."); if (r) reload(); };
  const noCmd = (what) => h("p", { class: "faint small" }, `Changing ${what} here needs a newer reel-studio (the ${what === "posting times" ? "channel slots" : "channel posting"} command). For now: edit ${c.file}.`);
  let accounts = null;
  if (c.can.accounts) {
    const res = await api("/api/accounts").catch(() => null);
    accounts = (res?.accounts || []).filter((a) => (a.channels || []).includes(slug) || (a.channels || []).some((x) => x.slug === slug || x.channel === slug));
  }
  const fm = c.per_day ? `${c.per_day} a day` : "";
  return h("div", {}, RS.topbarFor(h("span", {}, h("a", { href: "#/settings/channels" }, "Channels"), " / ", c.name)),
    h("div", { class: "page" }, h("div", { class: "titlerow" }, h("h1", { class: "title" }, c.name),
        h("button", { class: "btn", onclick: () => RS.channelSettings(slug, c, "general").then((r) => { if (r) reload(); }) }, RS.icon("M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z|M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"), " Settings")),
      c.niche ? h("p", { class: "lede" }, c.niche) : null,
      h("div", { class: "props", style: "max-width:720px" },
        h("span", {}, "Line"), h("span", {}, c.enabled ? "Running" : "Off", fm ? ` · ${fm}` : "", c.format ? ` · ${c.format}` : "", " ",
          h("button", { class: "btn sm", onclick: () => RS.lineOn(slug, !c.enabled).then(reload) }, c.enabled ? "Turn off" : "Turn on")),
        h("span", {}, "Posts to"), h("span", {}, accounts ? (accounts.map((a) => `${a.platform} · ${a.handle}${a.status === "expired" ? " · signed out" : ""}`).join(" · ") || "no account yet")
          : c.accounts.map((a) => RS.PLAT_NAME[{ youtube: "YT", instagram: "IG", facebook: "FB", tiktok: "TT" }[a.platform]] || a.platform).join(" · ") || "nothing", " ",
          h("a", { href: "#/settings/connections", class: "small" }, "+ Add")),
        h("span", {}, "Posting times"), h("span", {}, `${c.slots.join(" · ") || "none"} ${c.timezone}`),
        h("span", {}, "Plans ahead"), h("span", {}, `${c.days_ahead} days`),
        h("span", {}, "Finished videos"), h("span", {}, c.auto ? "Schedule automatically" : "Hold for me"),
        h("span", {}, "Visual"), h("span", {}, c.look?.kind === "skill" ? h("span", {}, lookLabel(c.look), h("span", { class: "dim small" }, ` skill · ${shortSource(c.look.source)}`)) : lookLabel(c.look), " ",
          h("button", { class: "btn sm", disabled: c.can.look === false, onclick: () => RS.pickVisual(slug, c).then((r) => { if (r) reload(); }) }, "Change"), " ",
          h("button", { class: "btn sm", title: "Render a short test (up to 10 seconds) in this look. Never posted.", onclick: () => startTest(slug) }, "Test")),
        h("span", {}, "Review"), h("span", {}, c.review_human ? "A person approves each video before it posts" : "Off"),
        h("span", {}, "Daily limit"), h("span", {}, c.budget != null ? money(c.budget) : "none", " ", h("button", { class: "btn sm", onclick: () => RS.setBudget(slug).then(reload) }, "Change"))),
      testPanel(slug),
      h("h2", { class: "sub" }, "Where it posts"), h("p", { class: "dim small" }, "Turn an account off to stop posting there without disconnecting it."),
      h("div", { class: "list", style: "max-width:720px" }, accounts ? (accounts.length ? accounts.map((a) => h("div", { class: "acct" }, h("span", { class: "av" }, String(a.platform).slice(0, 2).toUpperCase()),
          h("span", {}, a.handle, h("span", { class: "dim small" }, ` ${a.platform}`)), a.status === "expired" ? h("span", { class: "tag red" }, "reconnect") : h("span"),
          h("button", { class: `switch${a.status !== "paused" ? " on" : ""}`, role: "switch", "aria-checked": String(a.status !== "paused"), "aria-label": `Post to ${a.handle}`,
            onclick: async () => { await attempt(() => post(`/api/accounts/${a.id}/${a.status === "paused" ? "resume" : "pause"}`, {})); reload(); } })))
        : h("div", { class: "acct" }, h("span"), h("span", { class: "dim" }, "No account posts for this channel yet."), h("span"), h("a", { class: "btn sm", href: "#/settings/connections" }, "Connect")))
        : c.accounts.map((a) => h("div", { class: "acct" }, h("span", { class: "av" }, String(a.platform).slice(0, 2).toUpperCase()), h("span", {}, a.name || a.platform, h("span", { class: "dim small" }, ` ${a.platform} (Postiz)`)), h("span"), h("span")))),
      h("h2", { class: "sub" }, "Posting times"), h("p", { class: "dim small" }, "They show as free slots on the calendar. A finished video takes the next one."),
      h("div", { class: "times" }, c.slots.map((t) => h("span", { class: "time" }, t, h("button", { "aria-label": `Remove ${t}`, disabled: !c.can.slots, onclick: () => slotCmd(["--remove", t], `Removed ${t}.`) }, "×"))),
        h("button", { class: "btn sm", disabled: !c.can.slots, onclick: addTime }, "+ Add time")),
      c.can.slots ? null : noCmd("posting times"),
      h("h2", { class: "sub" }, "When a video is finished"),
      h("div", { class: "radios" },
        h("label", { class: c.auto ? "on" : "" }, h("input", { type: "radio", name: "posting", checked: c.auto, disabled: !c.can.posting, onchange: () => setPosting(true) }), h("b", {}, "Schedule automatically"),
          h("small", {}, "It takes the next free time. You can still move it.")),
        h("label", { class: c.auto ? "" : "on" }, h("input", { type: "radio", name: "posting", checked: !c.auto, disabled: !c.can.posting, onchange: () => setPosting(false) }), h("b", {}, "Hold for me"),
          h("small", {}, "It waits under \"Ready, no slot\" until you place it."))),
      c.can.posting ? null : noCmd("when it posts"),
      h("p", { class: "foot" }, `Saved to ${c.file} as you edit, so the command line agrees.`)));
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
      h("button", { class: "btn primary", autofocus: true, onclick: () => close(true) }, "I've done it, connect"))].filter(Boolean)); });
}
async function connections() {
  const c = await api("/api/connections").catch((e) => ({ error: e.message }));
  if (c.error) return h("div", { class: "alert" }, c.error);
  const accts = c.accounts;
  const connect = async (platform) => {
    let r = null;
    try { r = await post("/api/accounts/connect", { platform }); }
    catch (e) {
      if (e.data?.kind === "no_app" || e.data?.kind === "no_tunnel") { if (await appGuide(platform, e.data)) return connect(platform); return; }
      toast(e.message + (e.data?.hint ? ` · ${e.data.hint}` : ""), { err: true }); return;
    }
    if (r?.url) { window.open(r.url, "_blank", "noopener"); toast("Sign in in the new window. reel-studio never sees your password."); }
  };
  const acctMenu = (e, a) => { const r = e.currentTarget.getBoundingClientRect(); menu(r.left - 150, r.bottom + 4, [
    { label: "Reconnect", do: () => accountDo(a, "reconnect") },
    { label: a.status === "paused" ? "Resume posting here" : "Pause posting here", do: () => accountDo(a, a.status === "paused" ? "resume" : "pause") },
    { label: "Choose channels…", do: () => chooseChannels(a) }, "-",
    { label: "Disconnect…", do: () => disconnect(a) }]); };
  const rows = accts === null ? h("div", { class: "acct" }, h("span"), h("span", { class: "dim" }, "Direct Connect isn't in this build. Posts go through Postiz."), h("span"), h("span"))
    : accts.length ? accts.map((a) => h("div", { class: "acct" }, a.avatar_url ? h("img", { class: "av", src: a.avatar_url, alt: "" }) : h("span", { class: "av" }, String(a.platform).slice(0, 2).toUpperCase()),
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
