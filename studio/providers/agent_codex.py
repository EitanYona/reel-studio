"""Agents with tools through the Codex CLI (`codex exec`), the Codex twin of agent_claude_code.py.

Runs inside the job's workspace and reports in plain text; `resume` continues the same thread
(`codex exec resume <id>`). Codex has no per-tool list: steps that may write or run commands get no
sandbox (the workspace and the agent container are the boundary, as with claude), a step with
only read tools runs read-only, and WebSearch/WebFetch turn web search on. In the agent container
it needs CODEX_API_KEY (the bridge only takes LLM jobs).
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from studio.contracts import AgentResult, ProviderError
from studio.providers.llm_codex import ISOLATE, codex_effort, codex_model, parse_events, to_codex
from studio.safe_env import safe_env

WRITE_TOOLS = {"Write", "Edit", "Bash", "NotebookEdit"}


class CodexAgent:
    def __init__(self, conf: dict[str, Any] | None = None, binary: str | None = None):
        self.binary = binary or (conf or {}).get("codex_binary") or "codex"
        self.models = (conf or {}).get("codex_models") or {}

    def check(self) -> str:
        from studio.providers.llm_codex import CodexLLM
        return CodexLLM({"codex_binary": self.binary}).check()

    def run(self, *, prompt: str, cwd: Path, model: str, effort: str, tools: list[str],
            timeout: float, resume: str | None = None, system: str | None = None,
            env: dict[str, str] | None = None) -> AgentResult:
        model = to_codex(model, self.models)
        free = bool(WRITE_TOOLS & set(tools))
        args = [self.binary, "exec", "--json", "--skip-git-repo-check", *ISOLATE,
                *(["--dangerously-bypass-approvals-and-sandbox"] if free else ["--sandbox", "read-only"]),
                *codex_model(model), *codex_effort(effort)]
        if {"WebSearch", "WebFetch"} & set(tools):
            args += ["-c", 'web_search="live"']
        args += ["resume", resume, "-"] if resume else ["-"]
        text = f"{system}\n\n---\n\n{prompt}" if system and not resume else prompt
        run_env = safe_env(env or {})
        try:
            proc = subprocess.run(args, input=text, capture_output=True, text=True,
                                  cwd=str(cwd), env=run_env, timeout=timeout)
        except FileNotFoundError as e:
            raise ProviderError(f"'{self.binary}' not found (npm install -g @openai/codex)", retryable=False) from e
        except subprocess.TimeoutExpired as e:
            raise ProviderError(f"agent timed out after {timeout:.0f}s") from e
        return parse_agent_result(proc.stdout, proc.stderr, proc.returncode, model, resume)


def parse_agent_result(stdout: str, stderr: str, returncode: int, model: str,
                       resume: str | None = None) -> AgentResult:
    r = parse_events(stdout, stderr, returncode, model)
    return AgentResult(text=r["text"], session_id=r["thread_id"] or (resume or ""),
                       model=model if codex_model(model) else "codex",
                       input_tokens=r["input"], output_tokens=r["output"], usd=0.0,
                       cache_read_tokens=r["cached"])
