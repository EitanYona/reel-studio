// Analytics: how the posted videos and the connected accounts are doing (studio/analytics.py).
// The page (#/analytics), the channel page's Analytics tab and the Performance block on a post.
(() => {
  const { h, api, chName, when } = RS;
  const PLATS = [["youtube", "YouTube"], ["instagram", "Instagram"], ["facebook", "Facebook"], ["tiktok", "TikTok"]];
  const PNAME = Object.fromEntries(PLATS);
  const n = (v) => (v == null ? "—" : Number(v).toLocaleString("en-US"));
  const short = (v) => (v == null ? "—" : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e4 ? `${Math.round(v / 1e3)}K` : v >= 1e3 ? `${(v / 1e3).toFixed(1)}K` : String(v));
  const pct = (v) => (v == null ? "—" : `${v}%`);
  const pdot = (p) => h("span", { class: `pdot p-${p}` });
  // "5 min ago", so anyone can tell how fresh the numbers are
  const ago = (iso) => {
    if (!iso) return "";
    const m = Math.round((Date.now() - new Date(iso)) / 60000);
    return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
  };
  const clockOf = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  // The line under the title: when the numbers were last updated and when the next update comes.
  function updatedLine(d) {
    const r = d.last_run, every = d.every_minutes || 60;
    const style = "display:flex;align-items:center;gap:8px;font-size:13px;color:var(--text2);margin:-6px 0 14px";
    const dot = (c) => h("span", { style: `width:8px;height:8px;border-radius:50%;background:var(${c});display:inline-block` });
    if (!r) return h("div", { style }, dot("--faint"), "Not updated yet. The studio reads the connected accounts every hour.");
    if (!r.done) return h("div", { style }, dot("--yellow"), "Updating now… the numbers below are from the last update.");
    const next = new Date(new Date(r.at).getTime() + every * 60000);
    const failed = ((r.result || {}).accounts || []).filter((a) => !a.ok);
    return h("div", { style, title: "Views, likes, comments and followers are read from each connected account every hour." },
      dot(failed.length ? "--yellow" : "--green"),
      h("span", {}, "Last updated ", h("b", { style: "color:var(--text);font-weight:600" }, `${when(r.at)}`), ` (${ago(r.at)})`),
      h("span", { class: "faint" }, `· next update about ${clockOf(next)} · updates every hour`),
      failed.length ? h("span", { style: "color:var(--yellow)" }, `· ${failed.length} account${failed.length > 1 ? "s" : ""} couldn't be read`) : null);
  }

  RS.an = RS.an || { days: 30, channel: "", platform: "", sort: "posted", dir: -1, cache: {} };
  async function load(q) {
    const key = new URLSearchParams(q).toString();
    const hit = RS.an.cache[key];
    if (hit && Date.now() - hit.at < 120000) return hit.data;      // the 15 s refresh doesn't refetch
    const data = await api(`/api/analytics?${key}`).catch((e) => ({ error: e.message }));
    if (!data.error) RS.an.cache[key] = { at: Date.now(), data };
    return data;
  }

  // Stacked bars: views of the videos posted each day, one colour per platform.
  function bars(daily) {
    const W = 760, H = 180, top = 10, bottom = 24, left = 40;
    const max = Math.max(1, ...daily.map((d) => PLATS.reduce((a, [k]) => a + (d[k] || 0), 0)));
    const step = (W - left) / daily.length, bw = Math.max(2, Math.min(26, step - 4));
    const y = (v) => top + (H - top - bottom) * (1 - v / max);
    const kids = [];
    [0, 0.5, 1].forEach((f) => {
      kids.push(h("line", { x1: left, x2: W, y1: y(max * f), y2: y(max * f), class: "grid" }));
      kids.push(h("text", { x: left - 6, y: y(max * f) + 4, "text-anchor": "end", class: "ax" }, short(Math.round(max * f))));
    });
    daily.forEach((d, i) => {
      let acc = 0;
      const x = left + i * step + (step - bw) / 2;
      PLATS.forEach(([k, name]) => {
        const v = d[k] || 0;
        if (!v) return;
        kids.push(h("rect", { x, y: y(acc + v), width: bw, height: Math.max(1, y(acc) - y(acc + v)), class: `bar p-${k}` },
          h("title", {}, `${d.day} · ${name}: ${n(v)} views`)));
        acc += v;
      });
      if (daily.length <= 31 ? i % Math.ceil(daily.length / 10) === 0 : i % 14 === 0)
        kids.push(h("text", { x: x + bw / 2, y: H - 6, "text-anchor": "middle", class: "ax" }, d.day.slice(5).replace("-", "/")));
    });
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("class", "anchart");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Views of the videos posted each day, by platform");
    const ns = (el) => {                          // h() makes HTML elements; the chart needs SVG ones
      const s = document.createElementNS("http://www.w3.org/2000/svg", el.tagName.toLowerCase());
      for (const a of el.attributes) s.setAttribute(a.name, a.value);
      for (const c of el.childNodes) s.appendChild(c.nodeType === 1 ? ns(c) : c.cloneNode());
      return s;
    };
    kids.forEach((k) => svg.appendChild(ns(k)));
    return svg;
  }

  function legend(daily) {
    const used = PLATS.filter(([k]) => daily.some((d) => d[k]));
    return h("div", { class: "anlegend" }, (used.length ? used : PLATS.slice(0, 1)).map(([k, w]) => h("span", {}, pdot(k), w)));
  }

  function needsNote(accounts) {
    const gaps = (accounts || []).filter((a) => a.missing);
    if (!gaps.length) return null;
    return h("div", { class: "note" }, h("b", {}, "Some numbers need more access. "),
      gaps.map((a, i) => [i ? " · " : "", `${PNAME[a.platform] || a.platform} ${a.handle}: ${a.missing.unlocks}`]),
      gaps.some((a) => a.missing.ready)
        ? [". Reconnect ", gaps.filter((a) => a.missing.ready).map((a) => a.handle).join(", "), " in its channel's ", h("a", { href: RS.connHref(gaps.find((a) => a.missing.ready)?.channels?.[0]) }, "Connections"), " to unlock it now; the others once reel-studio asks for it."]
        : [". Reconnect the account in its channel's ", h("a", { href: RS.connHref(gaps[0]?.channels?.[0]) }, "Connections"), " once reel-studio asks for it."]);
  }

  function videoTable(vids, opts = {}) {
    const t = RS.an;
    const rows = vids.slice().sort((a, b) => {
      const x = a[t.sort] ?? -1, y = b[t.sort] ?? -1;
      return (x > y ? 1 : x < y ? -1 : 0) * t.dir;
    });
    const col = (k, w, cls) => h("th", { class: cls, onclick: () => { t.dir = t.sort === k ? -t.dir : -1; t.sort = k; opts.redo?.(); } },
      w, t.sort === k ? (t.dir < 0 ? " ↓" : " ↑") : "");
    const by = (v, k) => (v.platforms || []).find((p) => p.platform === k);
    const shown = PLATS.filter(([k]) => vids.some((v) => by(v, k)));
    RS.peekList = rows.map((v) => ({ post: v.post_id }));
    return h("div", { class: "tblwrap" }, h("table", { class: "tbl" },
      h("thead", {}, h("tr", {}, col("title", "Video"), opts.channel ? null : col("channel", "Channel"), col("posted", "Posted"),
        shown.map(([k, w]) => h("th", { class: "num" }, w)), col("views", "Views", "num"), col("likes", "Likes", "num"),
        col("comments", "Comments", "num"), col("engagement", "Engagement", "num"))),
      h("tbody", {}, rows.map((v, i) => h("tr", { tabindex: "0", onclick: () => RS.openPeek(RS.peekList[i]),
        onkeydown: (e) => { if (e.key === "Enter") RS.openPeek(RS.peekList[i]); } },
        h("td", {}, v.title), opts.channel ? null : h("td", {}, chName(v.channel)), h("td", {}, when(v.posted)),
        shown.map(([k]) => { const p = by(v, k); return h("td", { class: "num" }, p ? (p.views != null ? n(p.views) : p.likes != null ? `${n(p.likes)} ♥` : "—") : ""); }),
        h("td", { class: "num" }, n(v.views)), h("td", { class: "num" }, n(v.likes)), h("td", { class: "num" }, n(v.comments)),
        h("td", { class: "num" }, pct(v.engagement)))))));
  }

  function groupTable(rows, key, label) {
    return h("div", { class: "tblwrap" }, h("table", { class: "tbl" },
      h("thead", {}, h("tr", {}, h("th", {}, label), h("th", { class: "num" }, "Videos"), h("th", { class: "num" }, "Views"),
        h("th", { class: "num" }, "Avg views"), h("th", { class: "num" }, "Likes"), h("th", { class: "num" }, "Comments"))),
      h("tbody", {}, rows.map((r) => h("tr", { onclick: () => {
        if (key === "channel") location.hash = `#/channel/${r.channel}/analytics`;
        else { RS.an.platform = r.platform; RS.render(); } } },
        h("td", {}, key === "platform" ? [pdot(r.platform), PNAME[r.platform] || r.platform] : (r.name || chName(r.channel))),
        h("td", { class: "num" }, n(r.videos)), h("td", { class: "num" }, n(r.views)), h("td", { class: "num" }, n(r.avg_views)),
        h("td", { class: "num" }, n(r.likes)), h("td", { class: "num" }, n(r.comments)))))));
  }

  function accountTable(accounts) {
    return h("div", { class: "tblwrap" }, h("table", { class: "tbl" },
      h("thead", {}, h("tr", {}, h("th", {}, "Account"), h("th", {}, "Posts for"), h("th", { class: "num" }, "Followers"),
        h("th", { class: "num" }, "This week"), h("th", { class: "num" }, "Account views"), h("th", {}, "Last updated"))),
      h("tbody", {}, accounts.map((a) => h("tr", { onclick: () => { location.hash = RS.connHref((a.channels || [])[0]); } },
        h("td", {}, pdot(a.platform), `${PNAME[a.platform] || a.platform} · ${a.handle}`),
        h("td", {}, (a.channels || []).map(chName).join(", ") || "—"),
        h("td", { class: "num" }, n(a.followers)),
        h("td", { class: `num${a.followers_week > 0 ? " up" : a.followers_week < 0 ? " down" : ""}` },
          a.followers_week == null ? "—" : `${a.followers_week > 0 ? "+" : ""}${n(a.followers_week)}`),
        h("td", { class: "num" }, n(a.views)),
        h("td", { class: "dim" }, a.status !== "connected" ? "signed out" : a.missing && a.followers == null ? `needs ${a.missing.scope}` : (a.updated ? `${when(a.updated)} · ${ago(a.updated)}` : "not yet")))))));
  }

  // The whole view, for all channels or one (opts.channel).
  async function view(opts = {}) {
    const box = h("div", { class: "analytics" }, h("p", { class: "dim" }, "Loading…"));
    const t = RS.an;
    const q = { days: t.days };
    if (opts.channel || t.channel) q.channel = opts.channel || t.channel;
    if (t.platform) q.platform = t.platform;
    const d = await load(q);
    if (d.error) { box.replaceChildren(h("div", { class: "alert" }, d.error)); return box; }
    const redo = async () => box.replaceWith(await view(opts));
    const sel = (label, value, items, set) => h("select", { class: "dd", "aria-label": label, onchange: (e) => { set(e.target.value); redo(); } },
      items.map(([v, w]) => h("option", { value: v, selected: String(value) === String(v) }, w)));
    const filters = h("div", { class: "filters" },
      sel("Period", t.days, [[7, "Last 7 days"], [30, "Last 30 days"], [90, "Last 90 days"]], (v) => { t.days = +v; }),
      opts.channel ? null : sel("Channel", t.channel, [["", "Channel: all"], ...(RS.data.channels || []).map((c) => [c.slug, c.name])], (v) => { t.channel = v; }),
      sel("Platform", t.platform, [["", "Platform: all"], ...PLATS], (v) => { t.platform = v; }),
      h("span", { class: "sp" }),
      null)
    const T = d.totals || {};
    const fig = (label, value, hint) => h("div", { class: "fig", title: hint || "" }, h("span", {}, label), h("b", {}, value));
    const figs = h("div", { class: "figs anfigs" }, fig("Views", short(T.views)), fig("Likes", short(T.likes)), fig("Comments", short(T.comments)),
      fig("Engagement", pct(T.engagement), "likes, comments, shares and saves per 100 views"), fig("Videos posted", n(T.videos)), fig("Avg views a video", short(T.avg_views)));
    const nothing = !d.videos.length && !(d.accounts || []).length;
    const fill = (...kids) => box.replaceChildren(...kids.flat(Infinity).filter((k) => k != null && k !== false));
    fill(updatedLine(d), filters, needsNote(d.accounts),
      nothing ? h("div", { class: "empty" }, h("b", {}, "No numbers yet"),
        h("p", {}, "Connect an account in a channel's ", h("a", { href: RS.connHref() }, "Settings › Connections"), ". Once videos are live, the studio reads their views, likes and comments every hour.")) : [
        figs,
        h("h2", { class: "sub" }, "Views by posting day"), h("p", { class: "faint small", style: "margin:-4px 0 8px" }, "Today's views of the videos posted each day."),
        h("div", { class: "anbox" }, bars(d.daily || []), legend(d.daily || [])),
        opts.channel ? null : h("div", { class: "ancols" },
          h("div", {}, h("h2", { class: "sub" }, "By channel"), groupTable(d.by_channel || [], "channel", "Channel")),
          h("div", {}, h("h2", { class: "sub" }, "By platform"), groupTable(d.by_platform || [], "platform", "Platform"))),
        h("h2", { class: "sub" }, "Videos"),
        d.videos.length ? videoTable(d.videos, { channel: opts.channel, redo }) : h("p", { class: "dim" }, "No live videos in this period."),
        h("div", { class: "tfoot" }, h("span", {}, `${d.videos.length} videos · click one to open it`), h("span", {}, "")),
        (d.accounts || []).length ? [h("h2", { class: "sub" }, "Accounts"), accountTable(d.accounts)] : null]);
    return box;
  }

  RS.analyticsView = view;
  RS.analyticsPage = async () => h("div", {}, RS.topbarFor("Analytics"),
    h("div", { class: "page" }, h("h1", { class: "title" }, "Analytics"),
      h("p", { class: "lede" }, "How every posted video and every connected account is doing, read from the accounts reel-studio posts to."),
      await view()));

  const SOURCES = { SHORTS: "Shorts feed", YT_CHANNEL: "Channel page", YT_SEARCH: "YouTube search", EXT_URL: "Outside links",
    SUBSCRIBER: "Subscriptions", RELATED_VIDEO: "Suggested videos", BROWSE: "Home and browse", NOTIFICATION: "Notifications",
    PLAYLIST: "Playlists", YT_OTHER_PAGE: "Other YouTube pages", NO_LINK_OTHER: "Direct or unknown", HASHTAGS: "Hashtags", SOUND_PAGE: "Sound pages" };
  const share = (rows) => { const tot = rows.reduce((a, r) => a + (+r[1] || 0), 0); return tot ? rows.map(([k, v]) => [k, Math.round(100 * v / tot)]) : []; };
  // Drop-off curve, sources, countries and ages from YouTube Analytics (read once a day per video).
  function deepBlock(d) {
    const parts = [];
    const ret = (d.retention || []).filter((r) => r[0] != null && r[1] != null);
    if (ret.length > 2) {
      const W = 320, H = 70, top = Math.max(1, ...ret.map((r) => r[1]));
      const pts = ret.map(([x, y]) => `${(x * W).toFixed(1)},${(H - (y / top) * (H - 4)).toFixed(1)}`).join(" ");
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("class", "retention");
      svg.setAttribute("role", "img"); svg.setAttribute("aria-label", "Share of viewers still watching through the video");
      const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
      line.setAttribute("points", pts); line.setAttribute("fill", "none"); line.setAttribute("stroke", "var(--s-youtube)"); line.setAttribute("stroke-width", "2");
      svg.append(line);
      const end = ret[ret.length - 1][1];
      parts.push(h("div", {}, h("span", { class: "dim small" }, `Where viewers drop off · ${Math.round(end * 100)}% still watching at the end`), svg));
    }
    const list = (label, rows, name) => rows.length ? h("p", { class: "small", style: "margin:4px 0" }, h("span", { class: "dim" }, `${label}: `),
      rows.slice(0, 4).map(([k, v]) => `${name(k)} ${v}%`).join(" · ")) : null;
    parts.push(list("Views came from", share(d.sources || []), (k) => SOURCES[k] || String(k).toLowerCase().replace(/_/g, " ")));
    parts.push(list("Top countries", share(d.countries || []), (k) => k));
    parts.push(list("Ages", (d.ages || []).filter((r) => r[1] > 0).sort((a, b) => b[1] - a[1]).map(([k, v]) => [k, Math.round(v)]), (k) => String(k).replace("age", "").replace("-", "–")));
    return h("div", { class: "deep" }, parts.filter(Boolean));
  }

  // Performance block on a post: each platform's numbers against the channel's typical video.
  RS.postPerformance = (postId) => {
    const box = h("div", { class: "perf" }, h("span", { class: "dim small" }, "Loading…"));
    api(`/api/analytics/posts/${postId}`).then((d) => {
      const live = (d.platforms || []).filter((p) => p.status === "live");
      if (!live.length) { box.replaceChildren(h("span", { class: "dim small" }, "Numbers come once the video is live.")); return; }
      box.replaceChildren(...live.map((p) => {
        const vs = p.views != null && p.typical_views ? p.views / p.typical_views : null;
        const cell = (label, v) => h("div", {}, h("span", {}, label), h("b", {}, n(v)));
        return h("div", { class: "perfrow" },
          h("div", { class: "perfhead" }, pdot(p.platform), h("b", {}, PNAME[p.platform] || p.platform), h("span", { class: "dim small" }, ` ${p.handle}`),
            h("span", { class: "sp" }), p.url ? h("a", { href: p.url, target: "_blank", rel: "noopener", class: "small" }, "Open ↗") : null),
          p.updated ? h("p", { class: "faint small", style: "margin:0 0 6px" }, `Last updated ${when(p.updated)} · ${ago(p.updated)} · updates every hour`) : null,
          p.read ? h("div", { class: "perfnums" }, cell("Views", p.views), cell("Likes", p.likes), cell("Comments", p.comments),
            p.shares != null ? cell("Shares", p.shares) : null, p.saves != null ? cell("Saves", p.saves) : null)
            : h("p", { class: "dim small" }, "Not read yet: the studio reads it within the hour."),
          vs != null ? h("p", { class: `small ${vs >= 1 ? "up" : "dim"}` }, `${vs >= 1 ? `${vs.toFixed(1)}×` : `${Math.round(vs * 100)}% of`} the channel's typical ${PNAME[p.platform]} video (${n(p.typical_views)} views)`) : null,
          p.watch ? h("div", { class: "perfnums" },
            p.watch.avg_pct != null ? h("div", {}, h("span", {}, "Avg % watched"), h("b", {}, `${Math.round(p.watch.avg_pct)}%`)) : null,
            p.watch.avg_secs != null ? h("div", {}, h("span", {}, "Avg watch time"), h("b", {}, `${p.watch.avg_secs}s`)) : null,
            p.watch.subs_gained != null ? cell(p.platform === "youtube" ? "Subscribers gained" : "Followers gained", p.watch.subs_gained) : null,
            p.watch.minutes != null ? cell("Minutes watched", p.watch.minutes) : null) : null,
          p.deep ? deepBlock(p.deep) : null,
          p.platform === "youtube" && (p.watch || p.deep) ? h("p", { class: "faint small" }, "YouTube Analytics runs two to three days behind the view count.") : null,
          p.missing ? h("p", { class: "faint small" }, `${p.missing.unlocks} need ${p.missing.scope}: ${p.missing.ready ? "reconnect the account in its channel's Connections to unlock them." : "reconnect the account once reel-studio asks for it."}`) : null);
      }));
    }).catch((e) => box.replaceChildren(h("span", { class: "err small" }, e.message)));
    return box;
  };
})();
