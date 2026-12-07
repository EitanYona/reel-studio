// The in-page terminal (server: studio/onboard/pty_term.py). It runs one fixed `./studio.sh auth ...`
// command on this computer; what you type goes to that command's stdin only.
//
//   termPanel({ which, params, onDone(exitOk, info), onFallback, token }) -> element
//     which       a key of TERMINAL_AUTH (claude_new, anthropic, elevenlabs, ...)
//     params      extra checked params (elevenlabs: { language })
//     onDone      called once when the command ends: exitOk true/false, info = { tail } (its last line)
//     onFallback  optional: "Use my own Terminal window instead" is shown when given
//   The session stops when the element leaves the page, and on pagehide.
//
//   termWait(where, which, params, fallback) -> Promise: appends a panel to `where`; resolves when the
//   command succeeds, rejects with { error, hint } when it fails; fallback() (the old Terminal-window
//   way, a Promise) takes over when the user picks it.
"use strict";

const MASK_CSS = typeof CSS !== "undefined" && CSS.supports && CSS.supports("-webkit-text-security", "disc");

function termPanel(opts) {
  const o = opts || {};
  const token = () => o.token || (typeof S !== "undefined" && S.token) || "";
  const mk = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text) n.textContent = text; return n; };
  const root = mk("div", "tpan");
  const bar = mk("div", "tpan-bar");
  bar.append(mk("span", "tpan-dots"), mk("span", "tpan-title", "studio terminal"));
  const state = mk("span", "tpan-state", "starting…");
  bar.append(state);
  const screen = mk("pre", "tpan-out");
  screen.setAttribute("aria-live", "polite");
  const links = mk("div", "tpan-links");
  const form = mk("form", "tpan-in");
  const prompt = mk("span", "tpan-p", "›");
  const input = mk("input", "tpan-field");
  // masked with CSS, not type=password, so the browser never offers to save the key as a password
  Object.assign(input, { type: "text", autocomplete: "off", spellcheck: false, disabled: true,
    placeholder: "Waiting for the prompt…" });
  for (const a of ["data-1p-ignore", "data-lpignore", "data-bwignore", "data-form-type"])
    input.setAttribute(a, a === "data-form-type" ? "other" : "true");
  input.setAttribute("aria-label", "Type into the studio terminal");
  input.setAttribute("autocapitalize", "off");
  const send = mk("button", "tpan-send", "Enter");
  send.type = "submit";
  send.disabled = true;
  form.append(prompt, input, send);
  root.append(bar, screen, links, form);
  if (o.onFallback) {
    const fb = mk("button", "tpan-fallback", "Use my own Terminal window instead");
    fb.type = "button";
    fb.onclick = () => { stop(); o.onFallback(); };
    root.append(fb);
  }

  let id = null, since = 0, text = "", ended = false, stopped = false, timer = null, lastChange = Date.now(), focusedAt = -1;
  const seen = new Set();

  async function call(method, path, body) {
    const r = await fetch(path, { method, headers: { "Content-Type": "application/json", "X-Setup-Token": token() },
      body: body ? JSON.stringify(body) : undefined, keepalive: method === "POST" && path.endsWith("/stop") });
    const data = await r.json().catch(() => ({}));
    if (!r.ok || data.ok === false) throw { error: data.error || `HTTP ${r.status}`, hint: data.hint, signin: data.signin };
    return data;
  }
  function lastLine() { return text.replace(/\n+$/, "\n").split("\n").pop() || ""; }
  // the label line "... (input is hidden):" comes just before echo goes off: wait for the "  > " after it
  function looksLikePrompt() { const l = lastLine().trim(); return />$/.test(l) || (/:$/.test(l) && !/hidden\):$/.test(l)); }
  function render() {
    screen.textContent = text.length > 20000 ? text.slice(-20000) : text;
    screen.scrollTop = screen.scrollHeight;
    for (const m of text.matchAll(/https:\/\/[^\s"'<>]+/g)) {
      const url = m[0].replace(/[).,;]+$/, "");
      if (seen.has(url)) continue;
      seen.add(url);
      const a = mk("a", "tpan-link", url.length > 70 ? url.slice(0, 67) + "…" : url);
      Object.assign(a, { href: url, target: "_blank", rel: "noopener noreferrer" });
      const b = mk("a", "tpan-open", /oauth|authorize|login|sign/i.test(url) ? "Open sign-in page" : "Open link");
      Object.assign(b, { href: url, target: "_blank", rel: "noopener noreferrer" });
      const row = mk("div", "tpan-linkrow");
      row.append(b, a);
      links.append(row);
    }
    // A prompt (the CLI's hidden "  > ", "Meta App ID: ", "Paste code here if prompted >") opens the
    // input, masked with dots. Before that, typing waits: a key pasted before the prompt turns echo off
    // would be echoed back and shown. Only the Claude sign-in (a one-time code, not a lasting key) also
    // opens after 4 quiet seconds, for a question of `claude setup-token` this page doesn't recognise.
    const hidden = looksLikePrompt();
    const ready = !ended && (hidden || (o.which === "claude_new" && id && Date.now() - lastChange > 4000));
    input.disabled = !ready;
    send.disabled = !ready;
    // always masked: whatever goes in here (a sign-in code, a key) is a secret on someone's screen
    if (MASK_CSS) input.classList.add("tpan-mask");
    else input.type = "password";
    input.placeholder = ended ? "Finished" : ready ? "Paste or type here, then press Enter" : "Waiting for the prompt…";
    if (hidden && ready && focusedAt !== text.length && root.isConnected) {   // once per new prompt
      focusedAt = text.length;
      input.focus({ preventScroll: true });
    }
  }
  function finish(ok) {
    if (ended) return;
    ended = true;
    clearTimeout(timer);
    state.textContent = ok ? "done" : "stopped";
    root.classList.add(ok ? "ok" : "bad");
    render();
    const tail = text.split("\n").map((l) => l.trim()).filter(Boolean).pop() || "";
    if (o.onDone) o.onDone(!!ok, { tail });
  }
  async function poll() {
    if (stopped || ended || !id) return;
    try {
      const v = await call("GET", `/api/term/read?id=${encodeURIComponent(id)}&since=${since}`);
      if (v.out) { text += v.out; lastChange = Date.now(); }
      since = v.next;
      render();
      if (v.done) return finish(v.exit_ok);
      state.textContent = "running";
    } catch (e) {
      if (stopped) return;
      text += `\n${e.error || "lost the terminal"}\n`;
      render();
      return finish(false);
    }
    timer = setTimeout(poll, 400);
  }
  function stop() {
    if (stopped) return;
    stopped = true;
    clearTimeout(timer);
    if (id && !ended) call("POST", "/api/term/stop", { id }).catch(() => {});
    window.removeEventListener("pagehide", stop);
    obs.disconnect();
  }
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (!id || ended || input.disabled) return;
    const data = input.value;
    input.value = "";
    input.disabled = true;
    send.disabled = true;
    text += "\n";           // the hidden prompt echoes nothing: move to the next line ourselves
    render();
    try { await call("POST", "/api/term/input", { id, data: data.slice(0, 4000) + "\r" }); }
    catch (e) { text += `${e.error || "could not send that"}\n`; render(); }
  });

  // stop the command when the panel leaves the page, or the page goes away
  let attached = false;
  const obs = new MutationObserver(() => {
    if (root.isConnected) attached = true;
    else if (attached) stop();
  });
  obs.observe(document.body, { childList: true, subtree: true });
  window.addEventListener("pagehide", stop);

  (async () => {
    try {
      id = (await call("POST", "/api/term/start", Object.assign({}, o.params || {}, { which: o.which }))).id;
      if (stopped) { call("POST", "/api/term/stop", { id }).catch(() => {}); return; }
      state.textContent = "running";
      poll();
    } catch (e) {
      text += `Could not start the terminal: ${e.error || "unknown error"}\n`;
      render();
      finish(false);
    }
  })();
  root.stop = stop;
  return root;
}

function termWait(where, which, params, fallback) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const panel = termPanel({
      which, params,
      onDone: (ok, info) => {
        if (settled) return;
        settled = true;
        if (ok) { panel.remove(); resolve({ ok: true, where: "the page's terminal" }); }
        else reject({ error: "that didn't work", hint: info && info.tail ? info.tail : "the terminal above says why. Try once more." });
      },
      onFallback: fallback ? () => {
        if (settled) return;
        settled = true;
        panel.remove();
        fallback().then(resolve, reject);
      } : null,
    });
    where.append(panel);
  });
}
