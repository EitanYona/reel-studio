"""Agents with tools through the Claude Code CLI (`claude -p`), on the user's Claude subscription.

Unlike the `claude-code` LLM provider (no tools, a temp folder), an agent runs inside its job's
workspace with the tools a step allows (Read/Write/Edit/Glob/Grep/Bash, WebSearch/WebFetch) and
reports in plain text. `resume` continues the same agent (its session id), the way a supervisor
sends work back to the agent that did it. Permissions are bypassed: the workspace and the
container are the boundary, so run agent workers in the agent image, never on a laptop as is.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from studio.safe_env import safe_env
from studio.contracts import AgentResult, ProviderError

_AUTH_HINTS = ("authenticat", "not logged in", "/login", "oauth token", "invalid api key")


class ClaudeCodeAgent:
    def __init__(self, conf: dict[str, Any] | None = None, binary: str | None = None):
        conf = conf or {}
        self.binary = binary or conf.get("claude_binary") or "claude"
        self.plugin_dirs = [str(p) for p in conf.get("plugin_dirs") or []]   # claude --plugin-dir, each
        self.max_turns = int(conf["max_turns"]) if conf.get("max_turns") else None   # hard cap on turns

    def check(self) -> str:
        from studio.providers.llm_claude_code import ClaudeCodeLLM
        return ClaudeCodeLLM({"claude_binary": self.binary}).check()

    def run(self, *, prompt: str, cwd: Path, model: str, effort: str, tools: list[str],
            timeout: float, resume: str | None = None, system: str | None = None,
            env: dict[str, str] | None = None) -> AgentResult:
        args = [self.binary, "-p", "--output-format", "json", "--model", model,
                "--tools", ",".join(tools), "--permission-mode", "bypassPermissions",
                "--strict-mcp-config"]
        if effort:
            args += ["--effort", effort]
        if self.max_turns:
            args += ["--max-turns", str(self.max_turns)]
        for d in self.plugin_dirs:
            args += ["--plugin-dir", d]
        if system:
            args += ["--append-system-prompt", system]
        if resume:
            args += ["--resume", resume]
        run_env = safe_env({"ENABLE_CLAUDEAI_MCP_SERVERS": "false", **(env or {})})
        try:
            proc = subprocess.run(args, input=prompt, capture_output=True, text=True,
                                  cwd=str(cwd), env=run_env, timeout=timeout)
        except FileNotFoundError as e:
            raise ProviderError(f"'{self.binary}' not found (install Claude Code)", retryable=False) from e
        except subprocess.TimeoutExpired as e:
            raise ProviderError(f"agent timed out after {timeout:.0f}s") from e
        return parse_agent_result(proc.stdout, proc.stderr, proc.returncode, model)


def parse_agent_result(stdout: str, stderr: str, returncode: int, model: str) -> AgentResult:
    try:
        r = json.loads(stdout)
    except json.JSONDecodeError:
        r = None
    if isinstance(r, dict) and r.get("subtype") == "error_max_turns":
        # the turn cap is a hard limit (trends: max searches): running it again would only
        # spend the same tokens and hit the same cap
        raise ProviderError("agent stopped at its turn limit (--max-turns)", retryable=False)
    if not isinstance(r, dict) or r.get("is_error") or r.get("subtype") != "success":
        msg = (r.get("result") if isinstance(r, dict) else None) or (stdout + stderr)[-500:] \
            or f"exit {returncode}"
        if any(h in str(msg).lower() for h in _AUTH_HINTS):
            raise ProviderError(f"claude is not logged in: {msg}", retryable=False)
        raise ProviderError(f"agent failed: {msg}", retryable=True)
    usage = r.get("usage") or {}
    used = next(iter(r.get("modelUsage") or {}), None) or model
    return AgentResult(text=str(r.get("result") or ""), session_id=str(r.get("session_id") or ""),
                       model=used,
                       input_tokens=int(usage.get("input_tokens") or 0)
                       + int(usage.get("cache_read_input_tokens") or 0)
                       + int(usage.get("cache_creation_input_tokens") or 0),
                       output_tokens=int(usage.get("output_tokens") or 0),
                       usd=float(r.get("total_cost_usd") or 0.0))
