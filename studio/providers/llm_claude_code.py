"""Claude through the Claude Code CLI (`claude -p`), on the user's Claude subscription.

No API key: the CLI uses its own login. Locally that is your normal `claude` login; in a
container set CLAUDE_CODE_OAUTH_TOKEN (create it once with `claude setup-token`).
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
ENV_ALLOW = ("PATH", "LANG", "LC_ALL", "TZ", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR",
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


class ClaudeCodeLLM:
    def __init__(self, conf: dict[str, Any], binary: str | None = None, timeout: float = 900.0):
        self.binary = binary or conf.get("claude_binary") or "claude"
        self.timeout = float(conf.get("timeout_seconds", timeout))

    def check(self) -> str:
        path = shutil.which(self.binary)
        if not path:
            raise ProviderError(f"'{self.binary}' not found on PATH (install Claude Code)", retryable=False)
        if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
            return f"{path}, token in CLAUDE_CODE_OAUTH_TOKEN"
        if os.path.exists("/.dockerenv"):  # a container has no claude login of its own
            raise ProviderError("set CLAUDE_CODE_OAUTH_TOKEN in .env (create it with `claude setup-token`)",
                                retryable=False)
        return f"{path}, using this machine's claude login (no token in the environment)"

    def complete_json(self, *, system: str, prompt: str, schema: dict[str, Any],
                      model: str, effort: str, workdir: Any = None) -> LLMResult:
        args = [self.binary, "-p", "--output-format", "json",
                "--tools", "", "--strict-mcp-config",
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
        web = "WebSearch,WebFetch"
        args = [self.binary, "-p", "--output-format", "stream-json" if progress else "json",
                *(["--verbose"] if progress else []),
                "--tools", web, "--allowedTools", web, "--strict-mcp-config",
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
        return parse_result(result or "".join(lines[-5:]), err.read(), code, model)


def parse_result(stdout: str, stderr: str, returncode: int, model: str) -> LLMResult:
    """Turn `claude -p --output-format json` output into an LLMResult (or a ProviderError)."""
    try:
        r = json.loads(stdout)
    except json.JSONDecodeError:
        r = None
    if not isinstance(r, dict) or r.get("is_error") or r.get("subtype") != "success":
        msg = ((r or {}).get("result") if isinstance(r, dict) else None) or (stdout + stderr)[-500:] \
            or f"exit {returncode}"
        low = str(msg).lower()
        if any(h in low for h in _AUTH_HINTS):
            raise ProviderError(f"claude is not logged in: {msg}", retryable=False)
        # usage limits and transient errors clear up later: let the queue retry with backoff
        raise ProviderError(f"claude -p failed: {msg}", retryable=True)

    data = r.get("structured_output")
    if data is None:  # older CLIs: the JSON is in `result`
        try:
            data = json.loads(r.get("result") or "")
        except json.JSONDecodeError as e:
            raise ProviderError(f"claude -p returned no structured output: {e}") from e

    usage = r.get("usage") or {}
    used = next(iter(r.get("modelUsage") or {}), None) or model
    return LLMResult(data=data, model=used,
                     input_tokens=int(usage.get("input_tokens") or 0),
                     output_tokens=int(usage.get("output_tokens") or 0),
                     usd=float(r.get("total_cost_usd") or 0.0))
