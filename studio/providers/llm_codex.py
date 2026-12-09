"""OpenAI Codex through the Codex CLI (`codex exec`), on the user's ChatGPT plan or API key.

Works like the claude-code provider (llm_claude_code.py): no key of ours, the CLI uses its own
login (`codex login`, ~/.codex). In the stack's containers the jobs go to the same bridge on the
host (studio/claudehost.py, which runs `codex exec` there when LLM_PROVIDER=codex). Without a
bridge the CLI runs where the job is (the agent image has it, signed in with CODEX_API_KEY).
Runs read-only, with no MCP servers and no AGENTS.md, inside a private folder of the job's temp
workspace, with an allowlisted environment. Codex has no system prompt flag, so the system text
goes first in the prompt. Codex reports no cost: `usd` is 0, the tokens are real.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from typing import Any, Callable

from studio.contracts import LLMResult, ProviderError  # stdlib only: the host bridge imports this file

ENV_ALLOW = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ", "TMPDIR", "SSL_CERT_FILE",
             "SSL_CERT_DIR", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy",
             "no_proxy", "CODEX_HOME", "CODEX_API_KEY")
AUTH_HINTS = ("401", "unauthorized", "not logged in", "login", "authenticat", "api key", "credential")
# every run: no ~/.codex/config.toml (so no MCP servers; the login still works), no AGENTS.md
ISOLATE = ["--ignore-user-config", "-c", "project_doc_max_bytes=0"]


def codex_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k in ENV_ALLOW}


def to_codex(model: str, table: dict[str, str] | None) -> str:
    """The Codex model for a name from studio.yaml or a channel step: a Claude name or alias goes
    through llm.codex_models by family (claude-opus-5-5 and opus -> the `opus` row), any other name
    is already a Codex one. "" = codex's own default."""
    m = (model or "").lower()
    for family, codex in (table or {}).items():
        if family in m and codex:
            return str(codex)
    return model


def codex_model(model: str) -> list[str]:
    """`-m` for a Codex model; [] (codex's own default) for a Claude name or alias from studio.yaml or
    a channel step, so switching LLM_PROVIDER needs no other change."""
    m = (model or "").lower()
    if not m or m.startswith("claude") or m in ("opus", "sonnet", "haiku", "write", "check"):
        return []
    return ["-m", model]


def codex_effort(effort: str) -> list[str]:
    ok = effort in ("low", "medium", "high", "xhigh", "max", "ultra")
    return ["-c", f"model_reasoning_effort={effort}"] if ok else []


def exec_args(exe: str, *, model: str, effort: str, schema_file: str | None, web: bool) -> list[str]:
    """`codex exec` arguments: read-only sandbox, JSONL events, prompt from stdin."""
    args = [exe, "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only", *ISOLATE,
            *codex_model(model), *codex_effort(effort)]
    if web:
        args += ["-c", 'web_search="live"']
    if schema_file:
        args += ["--output-schema", schema_file]
    return args + ["-"]


def parse_events(stdout: str, stderr: str, returncode: int, model: str) -> dict[str, Any]:
    """Read `codex exec --json` output: {text, thread_id, input, cached, output}. Raises ProviderError."""
    text, thread, usage, errors = "", "", {}, []
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        t = ev.get("type")
        if t == "thread.started":
            thread = str(ev.get("thread_id") or "")
        elif t == "item.completed" and (ev.get("item") or {}).get("type") == "agent_message":
            text = str(ev["item"].get("text") or "")
        elif t == "turn.completed":
            u = ev.get("usage") or {}
            for k in ("input_tokens", "cached_input_tokens", "output_tokens"):
                usage[k] = usage.get(k, 0) + int(u.get(k) or 0)
        elif t == "turn.failed":
            errors.append(str((ev.get("error") or {}).get("message") or "turn failed"))
        elif t == "error":
            errors.append(str(ev.get("message") or "error"))
    if returncode == 127:
        raise ProviderError("Codex isn't installed on this computer", retryable=False,
                            hint="install it (npm install -g @openai/codex), run `codex login`")
    if errors or returncode != 0 or not text:
        msg = " ".join((" | ".join(errors) or (stderr or stdout)[-500:] or f"exit {returncode}").split())
        if any(h in msg.lower() for h in AUTH_HINTS):
            raise ProviderError(f"Codex isn't signed in on this computer ({msg[:200]})", retryable=False,
                                hint="run `codex login` in a Terminal")
        raise ProviderError(f"codex exec failed: {msg}", retryable=True)
    return {"text": text, "thread_id": thread, "input": usage.get("input_tokens", 0),
            "cached": usage.get("cached_input_tokens", 0), "output": usage.get("output_tokens", 0)}


def parse_result(stdout: str, stderr: str, returncode: int, model: str) -> LLMResult:
    r = parse_events(stdout, stderr, returncode, model)
    try:
        data = json.loads(r["text"])
    except json.JSONDecodeError as e:
        raise ProviderError(f"codex returned no JSON: {e}", retryable=True) from e
    # Codex's input_tokens already include the cached ones
    return LLMResult(data=data, model=model if codex_model(model) else "codex", input_tokens=r["input"],
                     output_tokens=r["output"], usd=0.0, cache_read_tokens=r["cached"])


def run_exec(exe: str, *, system: str, prompt: str, schema: dict[str, Any] | str, model: str, effort: str,
             web: bool, timeout: float, workdir: Any = None,
             run: Callable[..., Any] | None = None) -> subprocess.CompletedProcess:
    """One `codex exec` in a fresh private folder (outside any repo); the schema goes in a file there."""
    with tempfile.TemporaryDirectory(prefix="codex-", dir=workdir) as cwd:
        os.chmod(cwd, 0o700)
        schema_file = os.path.join(cwd, "schema.json")
        if not isinstance(schema, str):
            from studio.providers.llm_anthropic import strict_schema
            schema = json.dumps(strict_schema(schema))
        with open(schema_file, "w") as f:
            f.write(schema)
        args = exec_args(exe, model=model, effort=effort, schema_file=schema_file, web=web)
        return (run or subprocess.run)(args, input=f"{system}\n\n---\n\n{prompt}", capture_output=True, text=True,
                              cwd=cwd, env=codex_env(), timeout=timeout)


class CodexLLM:
    def __init__(self, conf: dict[str, Any], binary: str | None = None, timeout: float = 900.0):
        self.binary = binary or conf.get("codex_binary") or "codex"
        self.timeout = float(conf.get("timeout_seconds", timeout))
        self.models = conf.get("codex_models") or {}

    def _bridge(self) -> tuple[str, str] | None:
        url = os.environ.get("CLAUDE_BRIDGE_URL", "").strip().rstrip("/")
        if not url:
            return None
        return url, os.environ.get("CLAUDE_BRIDGE_TOKEN", "")

    def check(self) -> str:
        bridge = self._bridge()
        if bridge:
            import httpx
            try:
                r = httpx.get(f"{bridge[0]}/health", headers={"X-Bridge-Token": bridge[1]}, timeout=10)
            except httpx.HTTPError as e:
                raise ProviderError(f"the bridge at {bridge[0]} does not answer ({type(e).__name__});"
                                    " run ./studio.sh up", retryable=True) from e
            if r.status_code != 200 or not (r.json() or {}).get("codex"):
                raise ProviderError("the bridge answers, but Codex is not on this computer"
                                    if r.status_code == 200 else f"the bridge answered {r.status_code}",
                                    retryable=False)
            return f"your own codex login on the host, through the bridge ({bridge[0]})"
        path = shutil.which(self.binary)
        if not path:
            raise ProviderError(f"'{self.binary}' not found on PATH (npm install -g @openai/codex)", retryable=False)
        if os.environ.get("CODEX_API_KEY"):
            return f"{path}, key in CODEX_API_KEY"
        if os.path.exists("/.dockerenv"):
            raise ProviderError("no bridge: run `codex login` on this computer and ./studio.sh up, or set"
                                " CODEX_API_KEY", retryable=False)
        return f"{path}, using this machine's codex login"

    def _run(self, *, system: str, prompt: str, schema: dict[str, Any], model: str, effort: str,
             web: bool, timeout: float, workdir: Any) -> LLMResult:
        model = to_codex(model, self.models)
        bridge = self._bridge()
        if bridge:
            from studio.providers.llm_anthropic import strict_schema
            from studio.providers.llm_claude_code import bridge_post
            out = bridge_post(bridge, {
                "cli": "codex", "system": system, "prompt": prompt, "schema": json.dumps(strict_schema(schema)),
                "model": model, "effort": effort, "web": web, "timeout": timeout}, timeout)
            return parse_result(out.get("stdout") or "", out.get("stderr") or "",
                                int(out.get("returncode") or 0), model)
        if os.path.exists("/.dockerenv") and not os.environ.get("CODEX_API_KEY"):
            raise ProviderError("reel-studio couldn't reach Codex on this computer", retryable=False,
                                hint="check that `codex` works in a Terminal here (log: .claude-bridge/server.log)")
        try:
            proc = run_exec(self.binary, system=system, prompt=prompt, schema=schema, model=model,
                            effort=effort, web=web, timeout=timeout, workdir=workdir)
        except FileNotFoundError as e:
            raise ProviderError(f"'{self.binary}' not found (npm install -g @openai/codex)", retryable=False) from e
        except subprocess.TimeoutExpired as e:
            raise ProviderError(f"codex exec timed out after {timeout:.0f}s") from e
        return parse_result(proc.stdout, proc.stderr, proc.returncode, model)

    def complete_json(self, *, system: str, prompt: str, schema: dict[str, Any],
                      model: str, effort: str, workdir: Any = None) -> LLMResult:
        return self._run(system=system, prompt=prompt, schema=schema, model=model, effort=effort,
                         web=False, timeout=self.timeout, workdir=workdir)

    def research_json(self, *, system: str, prompt: str, schema: dict[str, Any], model: str,
                      effort: str, timeout: float | None = None, workdir: Any = None,
                      progress: Callable[[str], None] | None = None) -> LLMResult:
        """Like complete_json, with Codex's web search on."""
        if progress:
            progress("Codex is searching the web")
        return self._run(system=system, prompt=prompt, schema=schema, model=model, effort=effort,
                         web=True, timeout=float(timeout or self.timeout), workdir=workdir)
