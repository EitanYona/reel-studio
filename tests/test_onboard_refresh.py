"""A refresh of the setup chat never asks for the account again, and keeps the step you were on.

chat.js runs in node against a stand-in DOM: only where it starts and what it keeps are checked."""
import json
import shutil
import subprocess

import pytest

from studio.onboard import server

EMAIL = "you@example.com"

HARNESS = r"""
const vm = require("vm"), fs = require("fs");
const [file, hello, kept] = process.argv.slice(1);
// every element, property and call answers with another stand-in
const stub = () => {
  const store = {};
  const f = function () {};
  return new Proxy(f, {
    get: (_, k) => (k === Symbol.toPrimitive ? () => "" : k === "then" ? undefined : k in store ? store[k] : (store[k] = stub())),
    set: (_, k, v) => { store[k] = v; return true; },
    apply: () => stub(), construct: () => stub(),
  });
};
const local = kept ? { "reel-studio-setup-v2": kept } : {};
const answer = (url) => (url === "/api/hello" ? JSON.parse(hello) : { id: "j", done: true, ok: true, result: {}, lines: [] });
const ctx = {
  document: stub(), window: stub(), location: { search: "", reload() {} }, URLSearchParams, console,
  navigator: stub(), Audio: stub(), Node: function () {}, matchMedia: () => stub(),
  setTimeout: () => 0, setInterval: () => 0, clearTimeout() {}, clearInterval() {},
  requestAnimationFrame: () => 0,
  fetch: async (url) => ({ ok: true, status: 200, json: async () => answer(url) }),
  localStorage: { getItem: (k) => (k in local ? local[k] : null), setItem: (k, v) => { local[k] = String(v); }, removeItem: (k) => { delete local[k]; } },
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(file, "utf8"), ctx);
setImmediate(() => setImmediate(() => {
  const keptNow = local["reel-studio-setup-v2"];
  console.log(JSON.stringify({ screen: vm.runInContext("S.screen", ctx), kept: keptNow ? JSON.parse(keptNow).screen : null }));
  process.exit(0);
}));
"""


def open_page(signed_in, step=None, kept_email=EMAIL, account=True):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    hello = {"token": "t", "account": account, "signed_in": signed_in, "email": EMAIL if signed_in else None}
    kept = json.dumps({"screen": step, "ans": {"account": kept_email}, "history": []}) if step else ""
    out = subprocess.run([node, "-e", HARNESS, str(server.STATIC / "chat.js"), json.dumps(hello), kept],
                         capture_output=True, text=True, timeout=30, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_refresh_returns_to_the_step():
    assert open_page(True, "channel") == {"screen": "channel", "kept": "channel"}


def test_refresh_with_no_step_yet_shows_welcome_not_the_account():
    assert open_page(True)["screen"] == "hello"


def test_the_account_screen_saved_by_the_old_page_is_not_resumed():
    assert open_page(True, "account")["screen"] == "hello"


def test_progress_of_another_account_is_not_resumed():
    assert open_page(True, "channel", kept_email="old@example.com")["screen"] == "hello"


def test_no_account_yet_shows_the_account_screen_and_keeps_the_step():
    assert open_page(False, "channel", account=False) == {"screen": "account", "kept": "channel"}
