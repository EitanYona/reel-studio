"""Claude through the Claude Code CLI (`claude -p`), on the user's Claude subscription.

No API key: the CLI uses its own login. Locally that is your normal `claude` login; in a
container set CLAUDE_CODE_OAUTH_TOKEN (create it once with `claude setup-token`).
Runs with no tools, no MCP servers and a short system prompt, outside any project folder,
so only the prompt and the schema reach the model.

`usd` is what the CLI reports the tokens would cost on the API: a usage gauge on a
subscription, not money charged.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from typing import Any

from studio.contracts import LLMResult, ProviderError
from studio.providers.llm_anthropic import strict_schema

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
        env = {**os.environ, "ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
        try:
            with tempfile.TemporaryDirectory() as cwd:  # outside any repo: no CLAUDE.md is loaded
                proc = subprocess.run(args, input=prompt, capture_output=True, text=True,
                                      cwd=cwd, env=env, timeout=self.timeout)
        except FileNotFoundError as e:
            raise ProviderError(f"'{self.binary}' not found (install Claude Code)", retryable=False) from e
        except subprocess.TimeoutExpired as e:
            raise ProviderError(f"claude -p timed out after {self.timeout:.0f}s") from e

        return parse_result(proc.stdout, proc.stderr, proc.returncode, model)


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
