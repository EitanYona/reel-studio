// The login page (studio/dashboard/auth.py). While the studio has no account yet, the studio computer
// (localhost) shows "Create your account" instead; the public address only says to make one there.
(function () {
  const $ = (id) => document.getElementById(id);
  const form = $("form"), msg = $("msg"), go = $("go");
  let mode = "login";

  function say(text) { msg.textContent = text; msg.hidden = !text; }
  function next() {
    const n = new URLSearchParams(location.search).get("next") || "/";
    return n.startsWith("/") && !n.startsWith("//") ? n : "/";
  }

  fetch("/auth/state", { credentials: "same-origin" }).then((r) => r.json()).then((s) => {
    if (s.signed_in) { location.replace(next()); return; }
    if (s.users === 0 && s.local) {
      mode = "setup";
      $("title").textContent = "Create your account";
      $("lead").textContent = s.public_url
        ? "This email and password open the studio on its own address (" + s.public_url + ")."
        : "You'll sign in with it to open your studio from anywhere, on your phone too.";
      $("password").autocomplete = "new-password";
      $("again-row").hidden = false;
      go.textContent = "Create account";
      $("foot").textContent = "At least 10 characters. You can add more people later with ./studio.sh users add.";
    } else if (s.users === 0) {
      form.hidden = true;
      $("lead").textContent = "No account yet. On the studio computer, open http://localhost:4020/login and create one.";
      $("foot").hidden = true;
    } else if (s.local) {
      location.replace(next());   // this computer needs no login
    }
  }).catch(() => say("The studio isn't answering. Try again in a moment."));

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    say("");
    const email = $("email").value.trim(), password = $("password").value;
    if (!email || !password) return say("Enter your email and password.");
    if (mode === "setup" && password !== $("again").value) return say("The two passwords are not the same.");
    go.disabled = true;
    try {
      const r = await fetch(mode === "setup" ? "/auth/setup" : "/auth/login", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      });
      const out = await r.json().catch(() => ({}));
      if (r.ok) { location.replace(next()); return; }
      say(out.error || "That didn't work. Try again.");
    } catch (e) {
      say("The studio isn't answering. Try again in a moment.");
    } finally {
      go.disabled = false;
    }
  });
})();
