"""Model client for the small structured requests (contract 6.2).

The agents (the Coordinator and the reviewers) run on Pydantic AI and get
their model from `llm/models.py`. This client serves the requests that are
not agents: judged rules, rule compiling, company rule proposals and lesson
writing. Two providers, chosen by `LLM_PROVIDER`:

- "openai" (default): any OpenAI-compatible endpoint, the Fireworks Nexus
  Auto endpoint unless `LLM_BASE_URL` says otherwise.
- "anthropic": the Claude API through the Anthropic SDK, e.g. with
  `LLM_MODEL=claude-haiku-5-5`.

`get_llm_client().complete_json(...)` asks for one JSON object and validates
it against a Pydantic model. Every request, agents' included, shares one
concurrency limit (`LLM_MAX_CONCURRENCY`, see `slot()`); a request here has a
30 s timeout, is retried twice with backoff on timeouts, rate limits and
invalid JSON, and writes one `llm_call` row per attempt with the served
model, latency and token counts (never the content, R21.6).

With no key (`LLM_API_KEY`, or `ANTHROPIC_API_KEY` for "anthropic") the
client is offline: every call raises `LlmOffline` at once, and callers record
the check as not completed (R22.2).

Tests replace the client with `set_llm_client(LlmClient(settings, fake))`.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from config import Settings, get_settings

log = logging.getLogger("drc.llm")

T = TypeVar("T", bound=BaseModel)

SMALL_TIMEOUT_S = 30.0
MAX_RETRIES = 2

# Claude API settings. Thinking counts toward max_tokens, so leave room for it.
ANTHROPIC_JSON_MAX_TOKENS = 8000
ANTHROPIC_JSON_EFFORT = "low"  # short structured answers: rule plans, verdicts


class LlmOffline(Exception):
    """No model key is configured; the caller should record "not completed"."""


class LlmError(Exception):
    """A model request still failed after its retries; record "not completed"."""


class _Refused(Exception):
    """The model declined the request (Claude `stop_reason: "refusal"`); not retried."""


def _extract_json(text: str) -> str:
    # Models sometimes wrap JSON in ``` fences or add a sentence around it.
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        return fenced.group(1).strip()
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        return text.strip()
    end = max(text.rfind("}"), text.rfind("]"))
    return text[start : end + 1] if end > start else text[start:]


def _record_call(
    run_id: str | None,
    purpose: str,
    model_served: str | None,
    latency_ms: int,
    usage: Any,
    status: str,
) -> None:
    # OpenAI usage has prompt/completion tokens; Claude usage has input/output
    # tokens, with cached prompt tokens counted separately (added back here).
    input_tokens = (
        int(getattr(usage, "prompt_tokens", None) or getattr(usage, "input_tokens", 0) or 0)
        + int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        + int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        if usage
        else 0
    )
    output_tokens = (
        int(getattr(usage, "completion_tokens", None) or getattr(usage, "output_tokens", 0) or 0)
        if usage
        else 0
    )
    record_llm_call(run_id, purpose, model_served, latency_ms, input_tokens, output_tokens, status)


def record_llm_call(
    run_id: str | None,
    purpose: str,
    model_served: str | None,
    latency_ms: int,
    input_tokens: int,
    output_tokens: int,
    status: str,
) -> None:
    """Write one `llm_call` row: what a model request was for and what it cost.

    The prompt and the reply are never stored (R21.6). A failure to write the
    row is logged and never raised, so logging cannot break the request.

    Args:
        run_id: The review run the request belongs to; None outside a run.
        purpose: What it was for, e.g. "judge" or "agent:architecture".
        model_served: The model that answered, from the response; None if unknown.
        latency_ms: How long the request took, in milliseconds.
        input_tokens: Prompt tokens, cached ones included.
        output_tokens: Completion tokens, thinking included.
        status: "ok", "invalid" (an answer of the wrong shape) or "failed".
    """
    from db import session_scope
    from index.models import LlmCall

    try:
        with session_scope() as session:
            session.add(
                LlmCall(
                    run_id=run_id,
                    purpose=purpose,
                    model_served=model_served,
                    latency_ms=latency_ms,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    status=status,
                )
            )
    except Exception:  # noqa: BLE001 - logging a call must never break the call
        log.exception("could not record llm_call purpose=%s", purpose)


def _is_retryable(exc: Exception) -> bool:
    import anthropic
    import openai

    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return True
    retryable: tuple[type[BaseException], ...] = (
        openai.APITimeoutError,
        openai.RateLimitError,
        openai.APIConnectionError,
        openai.InternalServerError,
        anthropic.APITimeoutError,
        anthropic.RateLimitError,
        anthropic.APIConnectionError,
        anthropic.InternalServerError,
    )
    overloaded = getattr(anthropic, "OverloadedError", None)
    if overloaded is not None:
        retryable = (*retryable, overloaded)
    return isinstance(exc, retryable)


class LlmClient:
    """The shared model client; see the module docstring for its guarantees.

    Attributes:
        settings: The API settings (endpoint, key, model, concurrency).
        backoff_s: Delay before the first retry; doubled for the second.
    """

    def __init__(
        self,
        settings: Settings,
        openai_client: Any | None = None,
        backoff_s: float = 1.0,
        anthropic_client: Any | None = None,
    ):
        self.settings = settings
        self.backoff_s = backoff_s
        self._client = openai_client
        self._anthropic_client = anthropic_client
        self._semaphores: dict[int, asyncio.Semaphore] = {}

    @property
    def offline(self) -> bool:
        """Whether there is no model key and no injected client (offline mode)."""
        if self._uses_anthropic:
            return self._anthropic_client is None and not self.settings.llm_enabled
        return self._client is None and not self.settings.llm_enabled

    @property
    def _uses_anthropic(self) -> bool:
        return self.settings.llm_provider == "anthropic"

    def _anthropic(self) -> Any:
        if self._anthropic_client is None:
            from anthropic import AsyncAnthropic

            # api_key=None lets the SDK read ANTHROPIC_API_KEY (or a login profile).
            self._anthropic_client = AsyncAnthropic(
                api_key=self.settings.llm_api_key or None,
                max_retries=0,  # retries are ours, so each attempt is logged
            )
        return self._anthropic_client

    def _openai(self) -> Any:
        if self._client is None:
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(
                base_url=self.settings.llm_base_url,
                api_key=self.settings.llm_api_key,
                max_retries=0,  # retries are ours, so each attempt is logged
            )
        return self._client

    def slot(self) -> asyncio.Semaphore:
        """Return the shared limit on model requests in flight (`LLM_MAX_CONCURRENCY`).

        Hold it with `async with client.slot():` around one model request. The
        agents' requests (`llm/models.py`) and this client's share it.

        Returns:
            The semaphore for the running event loop; one per loop, because
            tests run several loops in one process.
        """
        loop_id = id(asyncio.get_running_loop())
        if loop_id not in self._semaphores:
            self._semaphores[loop_id] = asyncio.Semaphore(self.settings.llm_max_concurrency)
        return self._semaphores[loop_id]

    async def complete_json(
        self,
        *,
        purpose: str,
        system: str,
        user: str,
        schema: type[T],
        run_id: str | None = None,
        timeout_s: float = SMALL_TIMEOUT_S,
        images: list[bytes] | None = None,
        model: str | None = None,
    ) -> tuple[T, str | None]:
        """Ask for one JSON object and validate it against a Pydantic model.

        Args:
            purpose: What the request is for, logged to `llm_call`, e.g. "judge".
            system: System instructions; the JSON schema is appended to them.
            user: The request; drawing text inside it must already be quoted data.
            schema: The Pydantic model the answer must match.
            run_id: The run the request belongs to, for the run report.
            timeout_s: Seconds before one attempt is abandoned, e.g. 30.
            images: PNG images sent before the text, e.g. a title block crop;
                None or empty sends text only. The model must accept images.
            model: Model id for this request; None uses `LLM_MODEL`.

        Returns:
            The validated object and the model that served it (None if the
            response did not say).

        Raises:
            LlmOffline: If no model key is configured.
            LlmError: If every attempt timed out, was rate limited, or returned
                JSON that does not match `schema`.
        """
        if self.offline:
            raise LlmOffline("no model key configured")
        schema_text = json.dumps(schema.model_json_schema())
        model_id = model or self.settings.llm_model
        if self._uses_anthropic:
            return await self._anthropic_json(
                purpose=purpose,
                system=system,
                schema_text=schema_text,
                user=user,
                schema=schema,
                run_id=run_id,
                timeout_s=timeout_s,
                images=images or [],
                model=model_id,
            )
        user_content: Any = user
        if images:
            # OpenAI-compatible endpoints take images as data URIs before the text.
            user_content = [
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{_b64(png)}"},
                }
                for png in images
            ] + [{"type": "text", "text": user}]
        messages = [
            {
                "role": "system",
                "content": f"{system}\n\nReply with one JSON object only, matching this "
                f"JSON schema:\n{schema_text}",
            },
            {"role": "user", "content": user_content},
        ]
        last_error: Exception | None = None
        for attempt in range(MAX_RETRIES + 1):
            if attempt:
                await asyncio.sleep(self.backoff_s * (2 ** (attempt - 1)))
            started = time.monotonic()
            model_served: str | None = None
            usage = None
            try:
                async with self.slot():
                    response = await asyncio.wait_for(
                        self._openai().chat.completions.create(
                            model=model_id,
                            messages=messages,
                            response_format={"type": "json_object"},
                            temperature=0,
                        ),
                        timeout=timeout_s,
                    )
                model_served = getattr(response, "model", None)
                usage = getattr(response, "usage", None)
                content = response.choices[0].message.content or ""
                parsed = schema.model_validate_json(_extract_json(content))
            except (ValidationError, ValueError) as exc:
                last_error = exc
                _record_call(run_id, purpose, model_served, _ms(started), usage, "invalid")
                continue
            except Exception as exc:  # noqa: BLE001 - classified below
                last_error = exc
                _record_call(run_id, purpose, model_served, _ms(started), usage, "failed")
                if _is_retryable(exc):
                    continue
                break
            _record_call(run_id, purpose, model_served, _ms(started), usage, "ok")
            return parsed, model_served
        log.warning("llm request failed purpose=%s error=%s", purpose, type(last_error).__name__)
        raise LlmError(f"model request failed: {type(last_error).__name__}") from last_error

    async def _anthropic_json(
        self,
        *,
        purpose: str,
        system: str,
        schema_text: str,
        user: str,
        schema: type[T],
        run_id: str | None,
        timeout_s: float,
        images: list[bytes],
        model: str,
    ) -> tuple[T, str | None]:
        # Same contract and retry policy as the OpenAI path in complete_json.
        # Fixed-shape schemas use structured outputs, so the reply is valid JSON
        # of that shape; schemas with free-form objects (a rule's check plan)
        # can't be expressed that way and ask for JSON in the prompt instead.
        import anthropic

        structured = _structured_outputs_fit(schema)
        content: Any = user
        if images:
            # Images go before the text that asks about them.
            content = [
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": _b64(png)},
                }
                for png in images
            ] + [{"type": "text", "text": user}]
        last_error: Exception | None = None
        for attempt in range(MAX_RETRIES + 1):
            if attempt:
                await asyncio.sleep(self.backoff_s * (2 ** (attempt - 1)))
            started = time.monotonic()
            model_served: str | None = None
            usage = None
            try:
                request: dict[str, Any] = {
                    "model": model,
                    "max_tokens": ANTHROPIC_JSON_MAX_TOKENS,
                    "messages": [{"role": "user", "content": content}],
                    "output_config": {"effort": ANTHROPIC_JSON_EFFORT},
                }
                messages_api = self._anthropic().messages
                async with self.slot():
                    if structured:
                        call = messages_api.parse(system=system, output_format=schema, **request)
                    else:
                        call = messages_api.create(
                            system=f"{system}\n\nReply with one JSON object only, matching "
                            f"this JSON schema:\n{schema_text}",
                            **request,
                        )
                    response = await asyncio.wait_for(call, timeout=timeout_s)
                model_served = getattr(response, "model", None)
                usage = getattr(response, "usage", None)
                if response.stop_reason == "refusal":
                    raise _Refused(getattr(response.stop_details, "category", None) or "refusal")
                if structured:
                    parsed = response.parsed_output
                    if parsed is None:
                        raise ValueError("no structured output in the response")
                else:
                    # A response can start with thinking blocks; read text blocks by type.
                    text = "".join(b.text for b in response.content if b.type == "text")
                    parsed = schema.model_validate_json(_extract_json(text))
            except anthropic.BadRequestError as exc:
                last_error = exc
                _record_call(run_id, purpose, model_served, _ms(started), usage, "failed")
                if not structured:
                    break
                structured = False  # schema not accepted for structured outputs; use the prompt
                continue
            except (ValidationError, ValueError) as exc:
                last_error = exc
                _record_call(run_id, purpose, model_served, _ms(started), usage, "invalid")
                continue
            except Exception as exc:  # noqa: BLE001 - classified below
                last_error = exc
                _record_call(run_id, purpose, model_served, _ms(started), usage, "failed")
                if _is_retryable(exc):
                    continue
                break
            _record_call(run_id, purpose, model_served, _ms(started), usage, "ok")
            return parsed, model_served
        log.warning("llm request failed purpose=%s error=%s", purpose, type(last_error).__name__)
        raise LlmError(f"model request failed: {type(last_error).__name__}") from last_error


def _structured_outputs_fit(schema: type[BaseModel]) -> bool:
    """Return whether every object in a model's JSON schema has fixed properties.

    Structured outputs need each object's keys spelled out; a free-form
    `dict` field (an object with no `properties`) can't be constrained.
    """
    found_free_form = False

    def walk(node: Any) -> None:
        nonlocal found_free_form
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" not in node:
                found_free_form = True
            if node.get("additionalProperties") not in (None, False):
                found_free_form = True
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema.model_json_schema())
    return not found_free_form


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _b64(data: bytes) -> str:
    # Standard base64 with no newlines, as both APIs require.
    return base64.standard_b64encode(data).decode("ascii")


_client: LlmClient | None = None


def get_llm_client() -> LlmClient:
    """Return the shared model client, creating it on the first call."""
    global _client
    if _client is None:
        _client = LlmClient(get_settings())
    return _client


def set_llm_client(client: LlmClient | None) -> None:
    """Replace the shared model client, e.g. with a fake in tests; None resets it."""
    global _client
    _client = client
