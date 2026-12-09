"""Claude through the Claude Code CLI (`claude -p`), on the user's Claude subscription.

No API key: the CLI uses its own login. Locally that is your normal `claude` login. In the stack's
containers, without CLAUDE_CODE_OAUTH_TOKEN, the jobs go to the Claude bridge on the host
(studio/claudehost.py, started by ./studio.sh up; CLAUDE_BRIDGE_URL/CLAUDE_BRIDGE_TOKEN), which runs
`claude -p` there with the user's own login: reel-studio never reads or stores a Claude token. An
existing CLAUDE_CODE_OAUTH_TOKEN still works as before.
Runs with no tools, no MCP servers and a short system prompt, inside a private folder of the
job's own temp workspace, so only the prompt and the schema reach the model. The process gets
only the environment it needs (an allowlist): no database URL, storage keys or other tokens,
and, when it authenticates with a token, its own empty HOME, so it can't read the worker's
config or another story's files.

`usd` is what the CLI reports the tokens would cost on the API: a usage gauge on a
subscription, not money charged.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from typing import Any, Callable

from studio.contracts import LLMResult, ProviderError
from studio.providers.llm_anthropic import strict_schema

# what `claude -p` may see of the worker's environment
ENV_ALLOW = ("PATH", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR",
             "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
             "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL")
TOKEN_VARS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def agent_env(home: str | None) -> dict[str, str]:
    """Allowlisted environment for the CLI. home=None keeps the user's HOME (needed when the
    CLI uses this machine's own claude login instead of a token)."""
    env = {k: v for k, v in os.environ.items() if k in ENV_ALLOW}
    env["HOME"] = home or os.environ.get("HOME", "/tmp")
    env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
    env["DISABLE_AUTOUPDATER"] = "1"
    return env


_AUTH_HINTS = ("authenticat", "login", "oauth", "credential", "not logged in", "/login")


def bridge_post(bridge: tuple[str, str], body: dict[str, Any], timeout: float) -> dict[str, Any]:
    """One job through the host's bridge (studio/claudehost.py): {stdout, stderr, returncode}."""
    import httpx
    url, token = bridge
    try:
        r = httpx.post(f"{url}/v1/complete", json=body, headers={"X-Bridge-Token": token},
                       timeout=timeout + 60)
    except httpx.HTTPError as e:
        raise ProviderError(f"the Claude bridge on this computer did not answer ({type(e).__name__})",
                            retryable=True, hint="try again; if it keeps happening, check that no firewall"
                            " blocks Docker from reaching this computer (log: .claude-bridge/server.log)") from e
    if r.status_code == 401:
        raise ProviderError("the Claude bridge refused the token; run ./studio.sh up again", retryable=False)
    if r.status_code != 200:
        raise ProviderError(f"Claude bridge {r.status_code}: {r.text[:200]}", retryable=r.status_code >= 500)
    return r.json()


class ClaudeCodeLLM:
    def __init__(self, conf: dict[str, Any], binary: str | None = None, timeout: float = 900.0):
        self.binary = binary or conf.get("claude_binary") or "claude"
        self.timeout = float(conf.get("timeout_seconds", timeout))

    def _bridge(self) -> tuple[str, str] | None:
        """(url, token) of the host's Claude bridge when the jobs go there (no token in the env)."""
        url = os.environ.get("CLAUDE_BRIDGE_URL", "").strip().rstrip("/")
        if not url or any(os.environ.get(v) for v in TOKEN_VARS):
            return None
        return url, os.environ.get("CLAUDE_BRIDGE_TOKEN", "")

    def _via_bridge(self, bridge: tuple[str, str], *, system: str, prompt: str, schema: dict[str, Any],
                    model: str, effort: str, web: bool, timeout: float) -> LLMResult:
        body = {"system": system, "prompt": prompt, "schema": json.dumps(strict_schema(schema)),
                "model": model, "effort": effort, "web": web, "timeout": timeout, "stream": True}
        out = bridge_post(bridge, body, timeout)
        return parse_result(out.get("stdout") or "", out.get("stderr") or "", int(out.get("returncode") or 0), model)

    def _refuse_bare_container(self) -> None:
        """A container has no claude login of its own: without a bridge or a token, say so instead of
        running the image's `claude`, which would only answer "not logged in"."""
        if os.path.exists("/.dockerenv") and not any(os.environ.get(v) for v in TOKEN_VARS):
            raise ProviderError("reel-studio couldn't reach Claude Code on this computer", retryable=False,
                                hint="check that `claude` works in a Terminal here"
                                " (log: .claude-bridge/server.log)")

    def check(self) -> str:
        bridge = self._bridge()
        if bridge:
            import httpx
            try:
                r = httpx.get(f"{bridge[0]}/health", headers={"X-Bridge-Token": bridge[1]}, timeout=10)
            except httpx.HTTPError as e:
                raise ProviderError(f"the Claude bridge at {bridge[0]} does not answer ({type(e).__name__});"
                                    " run ./studio.sh up", retryable=True) from e
            if r.status_code != 200 or not (r.json() or {}).get("claude"):
                raise ProviderError("the Claude bridge answers, but Claude Code is not on this computer"
                                    if r.status_code == 200 else f"the Claude bridge answered {r.status_code}",
                                    retryable=False)
            return f"your own claude login on the host, through the Claude bridge ({bridge[0]})"
        path = shutil.which(self.binary)
        if not path:
            raise ProviderError(f"'{self.binary}' not found on PATH (install Claude Code)", retryable=False)
        if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
            return f"{path}, token in CLAUDE_CODE_OAUTH_TOKEN"
        if os.path.exists("/.dockerenv"):  # a container has no claude login of its own
            raise ProviderError("no Claude bridge: log in with `claude` on this computer and run ./studio.sh up"
                                " (it starts the bridge), or use an API key: ./studio.sh auth key",
                                retryable=False)
        return f"{path}, using this machine's claude login (no token in the environment)"

    def complete_json(self, *, system: str, prompt: str, schema: dict[str, Any],
                      model: str, effort: str, workdir: Any = None) -> LLMResult:
        bridge = self._bridge()
        if bridge:
            return self._via_bridge(bridge, system=system, prompt=prompt, schema=schema, model=model,
                                    effort=effort, web=False, timeout=self.timeout)
        self._refuse_bare_container()
        args = [self.binary, "-p", "--output-format", "stream-json", "--verbose",
                "--tools", "", "--strict-mcp-config", "--setting-sources", "",
                "--model", model, "--effort", effort,
                "--system-prompt", system,
                "--json-schema", json.dumps(strict_schema(schema))]
        try:
            # a fresh folder inside the job's workspace (or a temp folder): outside any repo, so no
            # CLAUDE.md is loaded, and nothing of other jobs is in reach
            with tempfile.TemporaryDirectory(prefix="agent-", dir=workdir) as cwd:
                os.chmod(cwd, 0o700)
                has_token = any(os.environ.get(v) for v in TOKEN_VARS)
                home = os.path.join(cwd, "home") if has_token else None
                if home:
                    os.mkdir(home, 0o700)
                proc = subprocess.run(args, input=prompt, capture_output=True, text=True,
                                      cwd=cwd, env=agent_env(home), timeout=self.timeout)
        except FileNotFoundError as e:
            raise ProviderError(f"'{self.binary}' not found (install Claude Code)", retryable=False) from e
        except subprocess.TimeoutExpired as e:
            raise ProviderError(f"claude -p timed out after {self.timeout:.0f}s") from e

        return parse_result(proc.stdout, proc.stderr, proc.returncode, model)

    def research_json(self, *, system: str, prompt: str, schema: dict[str, Any], model: str,
                      effort: str, timeout: float | None = None, workdir: Any = None,
                      progress: Callable[[str], None] | None = None) -> LLMResult:
        """Like complete_json, with WebSearch and WebFetch allowed (and nothing else). With
        `progress`, the run is streamed and each search and page read is reported as it happens."""
        bridge = self._bridge()
        if bridge:
            if progress:
                progress("Claude is searching the web")
            return self._via_bridge(bridge, system=system, prompt=prompt, schema=schema, model=model,
                                    effort=effort, web=True, timeout=float(timeout or self.timeout))
        self._refuse_bare_container()
        web = "WebSearch,WebFetch"
        args = [self.binary, "-p", "--output-format", "stream-json", "--verbose",
                "--tools", web, "--allowedTools", web, "--strict-mcp-config", "--setting-sources", "",
                "--model", model, "--effort", effort,
                "--system-prompt", system,
                "--json-schema", json.dumps(strict_schema(schema))]
        limit = float(timeout or self.timeout)
        try:
            with tempfile.TemporaryDirectory(prefix="research-", dir=workdir) as cwd:
                os.chmod(cwd, 0o700)
                has_token = any(os.environ.get(v) for v in TOKEN_VARS)
                home = os.path.join(cwd, "home") if has_token else None
                if home:
                    os.mkdir(home, 0o700)
                if progress:
                    return _streamed(args, prompt, cwd, agent_env(home), limit, model, progress)
                proc = subprocess.run(args, input=prompt, capture_output=True, text=True,
                                      cwd=cwd, env=agent_env(home), timeout=limit)
        except FileNotFoundError as e:
            raise ProviderError(f"'{self.binary}' not found (install Claude Code)", retryable=False) from e
        except subprocess.TimeoutExpired as e:
            raise ProviderError(f"research timed out after {limit:.0f}s") from e
        return parse_result(proc.stdout, proc.stderr, proc.returncode, model)


def tool_step(name: str, inp: dict[str, Any]) -> str | None:
    """A web tool call as a short line for the person waiting: `searching: ...`, `reading: ...`."""
    if name in ("WebSearch", "web_search") and inp.get("query"):
        return f"searching: {inp['query']}"
    if name in ("WebFetch", "web_fetch") and inp.get("url"):
        url = re.sub(r"^https?://(www\.)?", "", str(inp["url"])).rstrip("/")
        return f"reading: {url[:90]}"
    return None


def _streamed(args: list[str], prompt: str, cwd: str, env: dict[str, str], limit: float, model: str,
              progress: Callable[[str], None]) -> LLMResult:
    """Run `claude -p --output-format stream-json`, report its web steps, return the result event
    parsed like the plain json output."""
    progress("Claude is searching the web")
    with tempfile.TemporaryFile(mode="w+") as err:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                text=True, cwd=cwd, env=env)
        killed = threading.Event()

        def _kill() -> None:
            killed.set()
            proc.kill()
        timer = threading.Timer(limit, _kill)
        timer.start()
        result, lines = "", []
        try:
            assert proc.stdin and proc.stdout
            proc.stdin.write(prompt)
            proc.stdin.close()
            for line in proc.stdout:
                lines.append(line)
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if ev.get("type") == "result":
                    result = line
                elif ev.get("type") == "assistant":
                    for b in (ev.get("message") or {}).get("content") or []:
                        if isinstance(b, dict) and b.get("type") == "tool_use":
                            step = tool_step(str(b.get("name")), b.get("input") or {})
                            if step:
                                progress(step)
            code = proc.wait()
        finally:
            timer.cancel()
        if killed.is_set() and not result:
            raise ProviderError(f"research timed out after {limit:.0f}s")
        err.seek(0)
        progress("Claude is writing up what it found")
        return parse_result("".join(lines) if result else "".join(lines[-5:]), err.read(), code, model)


def read_output(stdout: str) -> tuple[Any, dict[str, Any] | None]:
    """(result, plan usage) from `claude -p` output: stream-json lines, or one json object.
    On a subscription the CLI sends rate_limit_event lines with how much of each window is used;
    with an API key there are none."""
    try:
        return json.loads(stdout), None
    except json.JSONDecodeError:
        pass
    result, plan = None, {}
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "result":
            result = ev
        elif ev.get("type") == "rate_limit_event":
            for name, w in ((ev.get("rate_limit_info") or {}).get("unifiedWindows") or {}).items():
                if isinstance(w, dict) and w.get("utilization") is not None and w.get("resetsAt"):
                    plan[name] = {"used": float(w["utilization"]), "resets_at": float(w["resetsAt"])}
    return result, plan or None


def parse_result(stdout: str, stderr: str, returncode: int, model: str) -> LLMResult:
    """Turn `claude -p` output into an LLMResult (or a ProviderError)."""
    r, plan = read_output(stdout)
    if not isinstance(r, dict) or r.get("is_error") or r.get("subtype") != "success":
        msg = ((r or {}).get("result") if isinstance(r, dict) else None) or (stdout + stderr)[-500:] \
            or f"exit {returncode}"
        low = str(msg).lower()
        if returncode == 127:
            raise ProviderError("Claude Code isn't installed on this computer", retryable=False,
                                hint="install it (https://claude.com/claude-code), run `claude` in a Terminal,"
                                " log in")
        if any(h in low for h in _AUTH_HINTS):
            raise ProviderError("Claude Code isn't signed in on this computer", retryable=False,
                                hint="run `claude` in a Terminal and log in")
        # usage limits and transient errors clear up later: let the queue retry with backoff
        raise ProviderError(f"claude -p failed: {msg}", retryable=True)

    data = r.get("structured_output")
    if data is None:  # older CLIs: the JSON is in `result`
        try:
            data = json.loads(r.get("result") or "")
        except json.JSONDecodeError as e:
            raise ProviderError(f"claude -p returned no structured output: {e}") from e

    used = next(iter(r.get("modelUsage") or {}), None) or model
    inp, out, read, write = cli_tokens(r)
    return LLMResult(data=data, model=used,
                     input_tokens=inp,
                     output_tokens=out,
                     usd=float(r.get("total_cost_usd") or 0.0),
                     cache_read_tokens=read, cache_write_tokens=write, plan=plan)


def cache_tokens(usage: dict[str, Any]) -> tuple[int, int]:
    """(cache reads, cache writes) of a Claude usage object; `input_tokens` there counts neither."""
    return (int(usage.get("cache_read_input_tokens") or 0),
            int(usage.get("cache_creation_input_tokens") or 0))


def cli_tokens(r: dict[str, Any]) -> tuple[int, int, int, int]:
    """(all input, output, cache reads, cache writes) of a CLI result, every model of the run summed.
    `usage` covers only the main model; `modelUsage` also has the others the CLI ran (an advisor, a
    subagent), which `total_cost_usd` charges for."""
    per_model = [u for u in (r.get("modelUsage") or {}).values()
                 if isinstance(u, dict) and ("inputTokens" in u or "outputTokens" in u)]
    if per_model:
        def total(key):
            return sum(int(u.get(key) or 0) for u in per_model)
        inp, out = total("inputTokens"), total("outputTokens")
        read, write = total("cacheReadInputTokens"), total("cacheCreationInputTokens")
    else:
        usage = r.get("usage") or {}
        inp, out = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
        read, write = cache_tokens(usage)
    return inp + read + write, out, read, write
