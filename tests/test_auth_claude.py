"""Claude: auth key checks the key before saving it; auth claude-code and the Claude bridge use the
user's own `claude` login (no token is read or stored)."""
import json
import sys
import subprocess
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest

from studio import claudehost, cli, cli_setup, envfile
from studio.contracts import ProviderError
from studio.providers.llm_claude_code import ClaudeCodeLLM
from tests.test_cli import API_KEY, run, write_settings


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path)))
    return tmp_path


def anthropic(status, body=None, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=body or {})
    return httpx.MockTransport(handler)


# ---------- auth key ----------

def test_verify_uses_bearer_and_models_list():
    seen = []
    assert cli_setup.verify_anthropic_key("k1", anthropic(200, {"data": []}, seen)) == (True, "")
    r = seen[0]
    assert str(r.url) == "https://api.anthropic.com/v1/models?limit=1" and r.method == "GET"
    assert r.headers["authorization"] == "Bearer k1" and r.headers["anthropic-version"] == "2023-06-01"
    assert "x-api-key" not in r.headers
    bad = {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}
    assert cli_setup.verify_anthropic_key("k", anthropic(401, bad)) == (False, "invalid x-api-key")
    ok, why = cli_setup.verify_anthropic_key("k", anthropic(529, {"error": {"message": "Overloaded"}}))
    assert ok is None and "Overloaded" in why

    def boom(request):
        raise httpx.ConnectError("no route")
    assert cli_setup.verify_anthropic_key("k", httpx.MockTransport(boom))[0] is None


def test_refused_key_is_not_saved(repo, capsys, monkeypatch):
    run(capsys, "init")
    monkeypatch.setenv("K", API_KEY)
    monkeypatch.setattr(cli_setup, "verify_anthropic_key", lambda key, transport=None: (False, "invalid x-api-key"))
    rc, data, _ = run(capsys, "auth", "key", "--from-env", "K", "--json")
    assert rc == cli_setup.CHECK_REJECTED and data["ok"] is False
    assert "invalid x-api-key" in data["error"] and "Nothing was saved" in data["error"]
    assert data["hint"].startswith("retry") and data["provider_error"] == "invalid x-api-key"
    env = envfile.read(repo / ".env")
    assert not env.get("ANTHROPIC_API_KEY") and env["LLM_PROVIDER"] == "claude-code"
    monkeypatch.setattr(cli_setup, "verify_anthropic_key", lambda key, transport=None: (None, "could not reach"))
    rc, data, _ = run(capsys, "auth", "key", "--from-env", "K", "--json")
    assert rc == cli_setup.CHECK_UNREACHABLE and not envfile.read(repo / ".env").get("ANTHROPIC_API_KEY")
    monkeypatch.setattr(cli_setup, "verify_anthropic_key", lambda key, transport=None: (True, ""))
    rc, data, _ = run(capsys, "auth", "key", "--from-env", "K", "--json")
    assert rc == 0 and data["valid"] is True and envfile.read(repo / ".env")["ANTHROPIC_API_KEY"] == API_KEY


def test_auth_check_anthropic(repo, capsys, monkeypatch):
    run(capsys, "init")
    rc, data, _ = run(capsys, "auth", "check", "anthropic", "--json")
    assert rc == cli_setup.CHECK_REJECTED and data["reason"] == "missing"
    envfile.set_keys(repo / ".env", {"ANTHROPIC_API_KEY": API_KEY})
    monkeypatch.setattr(cli_setup, "verify_anthropic_key", lambda key, transport=None: (False, "invalid x-api-key"))
    rc, data, _ = run(capsys, "auth", "check", "anthropic", "--json")
    assert rc == cli_setup.CHECK_REJECTED and "invalid x-api-key" in data["error"] and "retry" in data["hint"]
    monkeypatch.setattr(cli_setup, "verify_anthropic_key", lambda key, transport=None: (True, ""))
    assert run(capsys, "auth", "check", "anthropic", "--json")[1]["valid"] is True


# ---------- auth claude-code ----------

def fake_proc(stdout="", stderr="", code=0, seen=None):
    def runner(args, **kw):
        if seen is not None:
            seen.append((args, kw))
        return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=code)
    return runner


def test_claude_code_check(monkeypatch):
    assert claudehost.check(which=lambda: None)["signed_in"] is False
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "secret-token")
    seen = []
    ok = claudehost.check(run=fake_proc(json.dumps({"type": "result", "subtype": "success", "result": "ready"}),
                                        seen=seen), which=lambda: "/bin/claude")
    assert ok["signed_in"] is True
    args, kw = seen[0]
    assert args[:2] == ["/bin/claude", "-p"] and "--tools" in args
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in kw["env"] and "ANTHROPIC_API_KEY" not in kw["env"]   # its own login
    out = claudehost.check(run=fake_proc(json.dumps({"is_error": True, "result": "Not logged in · Please run /login"})),
                           which=lambda: "/bin/claude")
    assert out["signed_in"] is False and "not signed in" in out["detail"] and "log in" in out["fix"]

    def slow(args, **kw):
        raise subprocess.TimeoutExpired(args, 1)
    assert claudehost.check(run=slow, which=lambda: "/bin/claude")["signed_in"] is False


def test_auth_claude_code_command(repo, capsys, monkeypatch):
    monkeypatch.setattr(claudehost, "check", lambda: {"signed_in": True, "installed": True, "detail": "ok", "fix": ""})
    rc, data, _ = run(capsys, "auth", "claude-code", "--json")
    assert rc == 0 and data["signed_in"] is True and data["detail"] == "ok"


# ---------- the Claude bridge ----------

def test_bridge_command_is_restricted():
    req = {"system": "s", "schema": "{}", "model": "sonnet", "effort": "low", "prompt": "p"}
    args = claudehost.command(req, "/bin/claude")
    assert args[args.index("--tools") + 1] == "" and "--allowedTools" not in args and "--strict-mcp-config" in args
    web = claudehost.command(dict(req, web=True), "/bin/claude")
    assert web[web.index("--allowedTools") + 1] == "WebSearch,WebFetch"
    for bad in ({**req, "model": "sonnet; rm -rf /"}, {**req, "schema": "not json"}, {**req, "system": ""}):
        with pytest.raises(ValueError):
            claudehost.command(bad, "/bin/claude")


@pytest.fixture
def bridge():
    seen = []
    result = {"type": "result", "subtype": "success", "structured_output": {"ok": 1},
              "usage": {"input_tokens": 3, "output_tokens": 4}, "total_cost_usd": 0.01}
    run_fn = fake_proc(json.dumps(result), seen=seen)
    orig = claudehost.run_request
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), claudehost.make_handler("tok", run_fn))
    claudehost_binary = claudehost.binary
    claudehost.binary = lambda: "/bin/claude"
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", seen
    httpd.shutdown()
    claudehost.binary = claudehost_binary
    claudehost.run_request = orig


def test_llm_goes_through_the_bridge_without_a_token(bridge, monkeypatch):
    url, seen = bridge
    for v in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CLAUDE_BRIDGE_URL", url)
    monkeypatch.setenv("CLAUDE_BRIDGE_TOKEN", "tok")
    llm = ClaudeCodeLLM({})
    assert "bridge" in llm.check()
    res = llm.complete_json(system="sys", prompt="the prompt", schema={"type": "object", "properties": {}},
                            model="sonnet", effort="low")
    assert res.data == {"ok": 1} and res.output_tokens == 4
    args, kw = seen[0]
    assert kw["input"] == "the prompt" and "sys" in args and "CLAUDE_BRIDGE_TOKEN" not in kw["env"]
    llm.research_json(system="s", prompt="p", schema={"type": "object", "properties": {}}, model="m", effort="low")
    assert seen[1][0][seen[1][0].index("--tools") + 1] == "WebSearch,WebFetch"
    monkeypatch.setenv("CLAUDE_BRIDGE_TOKEN", "wrong")
    with pytest.raises(ProviderError, match="refused the token"):
        llm.complete_json(system="s", prompt="p", schema={}, model="m", effort="low")
    # a token in the environment keeps the old path (claude -p in the container)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "x")
    assert llm._bridge() is None


def test_bridge_refuses_without_token(bridge):
    url, _ = bridge
    assert httpx.get(f"{url}/health").status_code == 401
    assert httpx.get(f"{url}/health", headers={"X-Bridge-Token": "tok"}).json()["ok"] is True
    r = httpx.post(f"{url}/v1/complete", headers={"X-Bridge-Token": "tok"}, json={"model": "x"})
    assert r.status_code == 400


# ---------- auth claude --create: the user's own `claude setup-token`, token saved without a paste ----------

TOK = "sk-ant-oat01-" + "Ab_9-" * 20 + "AA"


def test_redactor_hides_the_token_even_split_over_reads():
    from studio.claudetoken import Redactor
    r, shown = Redactor(), b""
    data = ("Your OAuth token:\r\n\x1b[1m" + TOK + "\x1b[0m\r\nStore this token securely.").encode()
    for i in range(0, len(data), 5):
        shown += r.feed(data[i:i + 5])
    shown += r.flush()
    assert TOK.encode() not in shown and b"sk-ant-oat01-\xe2\x80\xa6" in shown and b"securely" in shown
    assert r.token() == TOK


def test_token_wrapped_in_box_borders_is_joined_back():
    from studio.claudetoken import from_transcript
    raw = ("\x1b[32m│ " + TOK[:40] + " │\r\n│ " + TOK[40:] + " │\r\n│ Store it securely. │").encode()
    assert from_transcript(raw) == TOK
    assert from_transcript(b"no token here") is None


def test_create_saves_a_checked_token(tmp_path, monkeypatch, capsys):
    from studio import claudetoken, hostcli
    (tmp_path / ".env").write_text("LLM_PROVIDER=anthropic\n")
    seen = {}
    monkeypatch.setattr(claudehost, "binary", lambda: "/bin/claude")
    monkeypatch.setattr(claudetoken, "run_setup_token", lambda exe: TOK)
    monkeypatch.setattr(claudehost, "check", lambda token=None: seen.update(token=token) or
                        {"signed_in": True, "installed": True, "detail": "ok", "fix": ""})
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    assert hostcli.main(["auth", "claude", "--create", "--env-file", str(tmp_path / ".env"), "--json"]) == 0
    out = capsys.readouterr().out
    data = json.loads(out)                                    # stdout is exactly one JSON object
    assert data["ok"] and data["created"] and TOK not in out and seen["token"] == TOK
    env = envfile.read(tmp_path / ".env")
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == TOK and env["LLM_PROVIDER"] == "claude-code"


def test_create_refuses_a_token_that_does_not_answer(tmp_path, monkeypatch):
    from studio import claudetoken
    (tmp_path / ".env").write_text("LLM_PROVIDER=claude-code\n")
    monkeypatch.setattr(claudehost, "binary", lambda: "/bin/claude")
    monkeypatch.setattr(claudehost, "check", lambda token=None:
                        {"signed_in": False, "installed": True, "detail": "401", "fix": "try again"})
    with pytest.raises(claudetoken.TokenError):
        claudetoken.create(tmp_path / ".env", run=lambda exe: TOK)
    assert not envfile.read(tmp_path / ".env").get("CLAUDE_CODE_OAUTH_TOKEN")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(claudetoken.TokenError, match="terminal"):     # no terminal: says so, saves nothing
        claudetoken.create(tmp_path / ".env")


def test_container_cli_sends_create_to_the_host(repo, capsys):
    run(capsys, "init")
    rc, data, _ = run(capsys, "auth", "claude", "--create", "--json")
    assert rc == 1 and "your computer" in data["error"] and "--create" in data["hint"]
