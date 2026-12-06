"""Claude via the Anthropic SDK. Credentials come from the environment only.

The SDK (anthropic >= 2) sends ANTHROPIC_API_KEY as `Authorization: Bearer <key>` (the primary
header; `x-api-key` is the legacy fallback), with `anthropic-version`; ANTHROPIC_AUTH_TOKEN the same
way. `./studio.sh auth key` checks a key with GET /v1/models?limit=1 before saving it."""
from __future__ import annotations

import copy
import json
import os
from typing import Any

import anthropic

from studio.contracts import LLMResult, ProviderError

WEB_TOOLS = [{"type": "web_search_20250305", "name": "web_search", "max_uses": 8},
             {"type": "web_fetch_20250910", "name": "web_fetch", "max_uses": 4}]
MAX_CONTINUES = 3      # pause_turn rounds a research call may take
CACHE_SYSTEM_CHARS = 16000   # about 4k tokens, the smallest prompt Opus caches; shorter is sent plain


def strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a JSON schema ready for output_config.format.

    Structured outputs need every object to list all its properties in `required`
    and to set `additionalProperties: false`. This adds both, recursively
    (properties, items, $defs/definitions, anyOf/oneOf/allOf). Call it on any
    schema before passing it to `complete_json`.
    """
    def fix(node: Any) -> Any:
        if isinstance(node, list):
            return [fix(n) for n in node]
        if not isinstance(node, dict):
            return node
        out = {k: fix(v) for k, v in node.items()}
        if out.get("type") == "object" or "properties" in out:
            props = out.setdefault("properties", {})
            out["additionalProperties"] = False
            out["required"] = list(props)
        return out
    return fix(copy.deepcopy(schema))


class AnthropicLLM:
    def __init__(self, conf: dict[str, Any], client: Any = None):
        self.prices = conf.get("prices_usd_per_mtok") or {}
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = anthropic.Anthropic(max_retries=2, timeout=600.0)
        return self._client

    def check(self) -> str:
        for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
            if os.environ.get(var):
                return f"credential found in {var}"
        raise ProviderError("no ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN in the environment", retryable=False)

    def complete_json(self, *, system: str, prompt: str, schema: dict[str, Any],
                      model: str, effort: str, workdir: Any = None) -> LLMResult:
        return self._call(system, prompt, schema, model, effort)

    def research_json(self, *, system: str, prompt: str, schema: dict[str, Any], model: str,
                      effort: str, timeout: float | None = None, workdir: Any = None,
                      progress: Any = None) -> LLMResult:
        """Like complete_json, with Anthropic's server-side web search and web fetch tools. With
        `progress`, each round's searches and page reads are reported."""
        if progress:
            progress("Claude is searching the web")
        return self._call(system, prompt, schema, model, effort, tools=WEB_TOOLS, timeout=timeout,
                          progress=progress)

    def _call(self, system: str, prompt: str, schema: dict[str, Any], model: str, effort: str,
              tools: list[dict[str, Any]] | None = None, timeout: float | None = None,
              progress: Any = None) -> LLMResult:
        messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
        extra: dict[str, Any] = {"tools": tools} if tools else {}
        sys_arg: Any = system
        if len(system) >= CACHE_SYSTEM_CHARS:    # a long shared context: cached 5 min, reads at 0.1x
            sys_arg = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        if timeout:
            extra["timeout"] = timeout
        inp_total = out_total = read_total = write_total = 0
        try:
            for _ in range(MAX_CONTINUES + 1):
                msg = self.client.beta.messages.create(
                    model=model,
                    max_tokens=16000,
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                    system=sys_arg,
                    messages=messages,
                    output_config={"effort": effort,
                                   "format": {"type": "json_schema", "schema": strict_schema(schema)}},
                    **extra,
                )
                inp_total += msg.usage.input_tokens
                out_total += msg.usage.output_tokens
                read_total += int(getattr(msg.usage, "cache_read_input_tokens", 0) or 0)
                write_total += int(getattr(msg.usage, "cache_creation_input_tokens", 0) or 0)
                if progress:
                    from studio.providers.llm_claude_code import tool_step
                    for b in msg.content or []:
                        if getattr(b, "type", "") == "server_tool_use":
                            step = tool_step(str(getattr(b, "name", "")), dict(getattr(b, "input", None) or {}))
                            if step:
                                progress(step)
                if msg.stop_reason != "pause_turn":   # a long server-tool turn: send it back to go on
                    break
                done = messages[1]["content"] if len(messages) > 1 else []   # keep every earlier round
                messages = [messages[0], {"role": "assistant", "content": [*done, *msg.content]}]
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError,
                anthropic.BadRequestError, anthropic.NotFoundError) as e:
            raise ProviderError(f"anthropic: {e}", retryable=False) from e
        except anthropic.RateLimitError as e:
            raise ProviderError(f"anthropic rate limit: {e}", retryable=True) from e
        except anthropic.APIStatusError as e:
            raise ProviderError(f"anthropic {e.status_code}: {e}", retryable=e.status_code >= 500) from e
        except anthropic.APIConnectionError as e:  # includes APITimeoutError
            raise ProviderError(f"anthropic connection: {e}", retryable=True) from e

        if msg.stop_reason == "refusal":
            details = getattr(msg, "stop_details", None)
            category = getattr(details, "category", None) if details is not None else None
            raise ProviderError(f"model refused (category: {category})", retryable=False)
        if msg.stop_reason == "max_tokens":
            raise ProviderError("output hit max_tokens before the JSON was complete")

        # with tools the answer comes after the search results: the last text block is the JSON
        text = next((b.text for b in reversed(msg.content) if getattr(b, "type", None) == "text"), None)
        if text is None:
            raise ProviderError("no text block in the response")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise ProviderError(f"response is not valid JSON: {e}") from e

        used_model = getattr(msg, "model", None) or model
        price = self.prices.get(used_model) or self.prices.get(model) or {}
        inp, out = inp_total, out_total
        # input_tokens from the API counts neither cache reads nor writes; those have their own rates
        rate = price.get("input", 0)
        usd = (inp * rate + out * price.get("output", 0)
               + read_total * price.get("cache_read", rate * 0.1)
               + write_total * price.get("cache_write", rate * 1.25)) / 1_000_000
        return LLMResult(data=data, model=used_model, input_tokens=inp + read_total + write_total,
                         output_tokens=out, usd=usd, cache_read_tokens=read_total,
                         cache_write_tokens=write_total)
