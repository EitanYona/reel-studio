"""The setup chat's in-page terminal (studio/onboard/pty_term.py and its /api/term routes)."""
from __future__ import annotations

import http.client
import json
import logging
import os
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from studio.onboard import actions, fake, pty_term, server
from tests.test_onboard import free_port

SECRET = "sk-ant-api03-THIS-MUST-NEVER-BE-LOGGED-0123456789"


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(fake, "SCALE", 0.0)
    port = free_port()
    app = server.App(port, fake_mode=True)
    app.terms.fake_delay = 0.0
    httpd = ThreadingHTTPServer(("127.0.0.1", port), server.make_handler(app))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield app, port
    app.terms.stop_all()
    httpd.shutdown()
    httpd.server_close()


def req(port, method, path, body=None, token=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Content-Type": "application/json", **({"X-Setup-Token": token} if token is not None else {})}
    conn.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=headers)
    r = conn.getresponse()
    out = r.status, json.loads(r.read() or b"{}")
    conn.close()
    return out


def read_until(port, token, sid, pred, since=0, timeout=5.0):
    text, deadline = "", time.time() + timeout
    while time.time() < deadline:
        code, v = req(port, "GET", f"/api/term/read?id={sid}&since={since}", token=token)
        assert code == 200, v
        text += v["out"]
        since = v["next"]
        if pred(text, v):
            return text, v, since
        time.sleep(0.05)
    raise AssertionError(f"timed out; output so far: {text!r}")


def test_only_the_table_commands_can_start():
    assert pty_term.argv_for({"which": "anthropic"}) == ("anthropic", ["./studio.sh", "auth", "key"])
    assert pty_term.argv_for({"which": "claude_new"})[1] == ["./studio.sh", "auth", "claude", "--create"]
    assert pty_term.argv_for({"which": "elevenlabs", "language": "es-ES"})[1] == \
        ["./studio.sh", "auth", "elevenlabs", "--language", "es"]
    for bad in ({"which": "bash"}, {"which": "anthropic; rm -rf /"}, {}, {"which": ["anthropic"]},
                {"which": "elevenlabs", "language": "--from-env=X"}):
        with pytest.raises(ValueError):
            pty_term.argv_for(bad)


def test_unknown_which_is_refused_over_http(live):
    app, port = live
    code, v = req(port, "POST", "/api/term/start", {"which": "sh", "argv": ["sh"]}, app.token)
    assert code == 400 and v["ok"] is False
    assert app.terms.current is None


def test_every_route_needs_the_token(live):
    app, port = live
    _, v = req(port, "POST", "/api/term/start", {"which": "anthropic"}, app.token)
    sid = v["id"]
    for method, path, body in (("POST", "/api/term/start", {"which": "anthropic"}),
                               ("GET", f"/api/term/read?id={sid}&since=0", None),
                               ("POST", "/api/term/input", {"id": sid, "data": "x\r"}),
                               ("POST", "/api/term/stop", {"id": sid})):
        for token in (None, "wrong"):
            code, _ = req(port, method, path, body, token)
            assert code == 403, (method, path, token)
    assert app.terms.current is not None and app.terms.current.id == sid and not app.terms.current.done


def test_signed_out_is_refused(live, monkeypatch):
    app, port = live
    monkeypatch.setattr(app.gate, "state", lambda token: {"account": True, "signed_in": False})
    code, v = req(port, "POST", "/api/term/start", {"which": "anthropic"}, app.token)
    assert code == 401 and v.get("signin")
    code, v = req(port, "GET", "/api/term/read?id=x&since=0", token=app.token)
    assert code == 401


def test_fake_transcript_end_to_end_and_input_is_never_logged(live, caplog, capsys):
    app, port = live
    caplog.set_level(logging.DEBUG)
    code, v = req(port, "POST", "/api/term/start", {"which": "anthropic"}, app.token)
    assert code == 200 and v["ok"]
    sid = v["id"]
    text, _, since = read_until(port, app.token, sid, lambda t, v: t.rstrip().endswith(">"))
    assert "Anthropic API key" in text and "input is hidden" in text
    code, v = req(port, "POST", "/api/term/input", {"id": sid, "data": SECRET + "\r"}, app.token)
    assert code == 200 and v == {"ok": True}
    rest, v, _ = read_until(port, app.token, sid, lambda t, v: v["done"], since)
    assert v["exit_ok"] is True and "✓ Saved" in rest and f"received ({len(SECRET)} characters)" in rest
    # the key is nowhere: not in what the page reads, the logs, stdout/stderr, or the jobs
    _, whole = req(port, "GET", f"/api/term/read?id={sid}&since=0", token=app.token)
    assert SECRET not in whole["out"]
    out, err = capsys.readouterr()
    assert SECRET not in out + err + caplog.text
    assert SECRET not in json.dumps([j.view() for j in app.jobs.values()], default=str)
    # since: reading again from `next` gives nothing new
    _, again = req(port, "GET", f"/api/term/read?id={sid}&since={whole['next']}", token=app.token)
    assert again["out"] == ""


def test_fake_claude_sign_in_prints_a_url(live):
    app, port = live
    _, v = req(port, "POST", "/api/term/start", {"which": "claude_new"}, app.token)
    text, _, since = read_until(port, app.token, v["id"], lambda t, v: t.rstrip().endswith(">"))
    assert "https://claude.ai/oauth/authorize?" in text and "Paste code here if prompted >" in text
    req(port, "POST", "/api/term/input", {"id": v["id"], "data": "anything\r"}, app.token)
    _, r, _ = read_until(port, app.token, v["id"], lambda t, v: v["done"], since)
    assert r["exit_ok"] is True


def test_input_limits_stop_and_one_session(live):
    app, port = live
    _, a = req(port, "POST", "/api/term/start", {"which": "anthropic"}, app.token)
    code, v = req(port, "POST", "/api/term/input", {"id": a["id"], "data": "x" * 5000}, app.token)
    assert code == 400 and "too long" in v["error"]
    code, _ = req(port, "POST", "/api/term/input", {"id": a["id"], "data": 5}, app.token)
    assert code == 400
    _, b = req(port, "POST", "/api/term/start", {"which": "elevenlabs"}, app.token)   # replaces the first
    code, _ = req(port, "GET", f"/api/term/read?id={a['id']}&since=0", token=app.token)
    assert code == 404
    code, _ = req(port, "POST", "/api/term/stop", {"id": b["id"]}, app.token)
    assert code == 200
    code, _ = req(port, "GET", f"/api/term/read?id={b['id']}&since=0", token=app.token)
    assert code == 404


def test_term_js_is_served_before_chat_js(live):
    app, port = live
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/static/term.js")
    r = conn.getresponse()
    body = r.read().decode()
    assert r.status == 200 and "function termPanel" in body and "X-Setup-Token" in body
    # typing opens before a prompt only for the Claude sign-in code, never for a key (it would be echoed)
    assert 'o.which === "claude_new" && id && Date.now() - lastChange' in body
    assert "hidden\\):$" in body            # the "(input is hidden):" label line is not yet the prompt
    html = (Path(server.STATIC) / "index.html").read_text()
    assert html.index("/static/term.js") < html.index("/static/chat.js")


def test_cleaner_strips_ansi_and_keeps_split_utf8():
    c = pty_term.Cleaner()
    raw = "\x1b[32m✓ Saved\x1b[0m\r\n  > \x1b[?2004h".encode()
    out = c.feed(raw[:3]) + c.feed(raw[3:9]) + c.feed(raw[9:]) + c.feed(b"", final=True)
    assert out == "✓ Saved\n  > "
    assert pty_term.Cleaner().feed(b"\x1b]0;title\x07https://x.test/a\r\n") == "https://x.test/a\n"


@pytest.mark.skipif(sys.platform == "win32", reason="pty is POSIX only")
def test_a_real_pty_runs_the_fixed_argv_and_passes_input(tmp_path, monkeypatch):
    """The real session with a stand-in ./studio.sh: a hidden prompt (echo off), then the line typed."""
    script = tmp_path / "studio.sh"
    script.write_text("#!/bin/sh\n[ -t 0 ] || { echo no-tty; exit 3; }\necho \"args: $*\"\n"
                      "stty -echo; printf 'Key:\\n  > '; read k; stty echo\n"
                      "[ \"$STUDIO_NO_TTY\" = \"\" ] || echo leaked-env\n"
                      "echo \"got ${#k}\"\n")
    script.chmod(0o755)
    monkeypatch.setenv("STUDIO_NO_TTY", "1")
    terms = pty_term.Terminals(tmp_path)
    sid = terms.start({"which": "anthropic"})
    s = terms.get(sid)
    deadline = time.time() + 5
    while time.time() < deadline and not s.read(0)["out"].rstrip().endswith(">"):
        time.sleep(0.05)
    terms.write(sid, SECRET + "\r")
    while time.time() < deadline and not s.read(0)["done"]:
        time.sleep(0.05)
    r = s.read(0)
    assert r["done"] and r["exit_ok"], r
    assert "args: auth key" in r["out"] and f"got {len(SECRET)}" in r["out"]
    assert SECRET not in r["out"] and "leaked-env" not in r["out"] and "no-tty" not in r["out"]


def test_a_stopped_pty_ends_not_ok(tmp_path):
    script = tmp_path / "studio.sh"
    script.write_text("#!/bin/sh\nprintf 'Key:\\n  > '; sleep 30\n")
    script.chmod(0o755)
    terms = pty_term.Terminals(tmp_path)
    sid = terms.start({"which": "anthropic"})
    s = terms.get(sid)
    time.sleep(0.3)
    terms.stop(sid)
    deadline = time.time() + 5
    while time.time() < deadline and not s.done:
        time.sleep(0.05)
    assert s.done and not s.exit_ok


def test_the_server_waits_for_init_and_reports_its_failure(tmp_path):
    class Done:
        ok = False
        result = {"error": "docker is not running", "hint": "start Docker"}
        thread = threading.Thread(target=lambda: None)
    script = tmp_path / "studio.sh"
    script.write_text("#!/bin/sh\necho should-not-run\n")
    script.chmod(0o755)
    app = server.App(free_port(), fake_mode=True)
    app.init_job = Done()
    terms = pty_term.Terminals(tmp_path, before=app._ready_for_auth)
    s = terms.get(terms.start({"which": "anthropic"}))
    deadline = time.time() + 5
    while time.time() < deadline and not s.done:
        time.sleep(0.05)
    r = s.read(0)
    assert r["done"] and not r["exit_ok"] and "docker is not running" in r["out"] and "should-not-run" not in r["out"]


def test_anthropic_tokens_never_reach_the_page_even_split_across_reads():
    from studio.onboard.pty_term import Cleaner
    tok = "sk-ant-oat01-" + "A1b2C3d4E5f6G7h8I9j0" * 4
    c = Cleaner()
    out = "".join(c.feed(part.encode()) for part in ["Your token: sk-a", tok[4:30], tok[30:] + "\nDone. Hi s"])
    out += c.feed(b"", final=True)
    assert tok not in out and "A1b2C3d4" not in out
    assert "Your token: sk-ant-…" in out and out.endswith("Done. Hi s")


def test_cursor_moves_between_words_become_spaces():
    # `claude setup-token` places each word with ESC[nG instead of printing a space
    from studio.onboard.pty_term import Cleaner
    raw = (b"Welcome\x1b[9Gto\x1b[12GClaude\x1b[19GCode\r\r\n\x1b[2GPaste\x1b[8Gcode\x1b[13Ghere\r\r\n"
           b"\x1b]8;id=x;https://claude.ai/oauth/authorize?abc\x07https://claude.ai/oauth/authorize?abc\x1b]8;;\x07\r\n")
    out = Cleaner().feed(raw, final=True)
    assert "Welcome to Claude Code" in out and "Paste code here" in out
    assert "https://claude.ai/oauth/authorize?abc" in out
