"""Claude via the Anthropic SDK. Credentials come from the environment only."""
from __future__ import annotations

import copy
import json
import os
from typing import Any

import anthropic

from studio.contracts import LLMResult, ProviderError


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
        try:
            msg = self.client.beta.messages.create(
                model=model,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={"effort": effort,
                               "format": {"type": "json_schema", "schema": strict_schema(schema)}},
            )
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

        text = next((b.text for b in msg.content if getattr(b, "type", None) == "text"), None)
        if text is None:
            raise ProviderError("no text block in the response")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise ProviderError(f"response is not valid JSON: {e}") from e

        used_model = getattr(msg, "model", None) or model
        price = self.prices.get(used_model) or self.prices.get(model) or {}
        inp, out = msg.usage.input_tokens, msg.usage.output_tokens
        usd = (inp * price.get("input", 0) + out * price.get("output", 0)) / 1_000_000
        return LLMResult(data=data, model=used_model, input_tokens=inp, output_tokens=out, usd=usd)
