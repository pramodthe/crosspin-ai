"""The Pydantic AI model every agent runs on, built from the settings (contract 6.2).

One factory for both providers, chosen by `LLM_PROVIDER`:

- "openai" (default): `OpenAIChatModel` on any OpenAI-compatible endpoint,
  the Fireworks Nexus Auto endpoint unless `LLM_BASE_URL` says otherwise.
- "anthropic": `AnthropicModel` on the Claude API, e.g. with
  `LLM_MODEL=claude-haiku-5-5`. No sampling settings are sent (Claude Haiku
  5.5 rejects them) and `max_tokens` leaves room for thinking.

Use it like this:

    if agents_online():
        model = agent_model("agent:coordinator", run_id=None)
        await agent.run(prompt, model=model, model_settings=model_settings("chat"))

`agent_model()` wraps the model so that every model response writes one
`llm_call` row (purpose, served model, latency, tokens with cached ones
included, status) and waits for the shared concurrency limit
(`LLM_MAX_CONCURRENCY`) that the judged rules use too. Prompts and replies
are never stored (R21.6).

`agents_online()` is False with no model key (offline mode); callers then use
the deterministic rule runner and the scripted coordinator, as before. Tests
install a `FunctionModel` or `TestModel` with `set_model_override()`; that
also turns the agents online, without any network.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any, Literal

from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings

from config import Settings, get_settings
from llm.client import get_llm_client, record_llm_call

log = logging.getLogger("drc.models")

# Seconds one model request may take, streamed or not, retries included.
REQUEST_TIMEOUT_S = 120.0
# Claude: thinking counts toward max_tokens, so leave plenty of room for it.
ANTHROPIC_MAX_TOKENS = 16000
ANTHROPIC_EFFORT = {"chat": "medium", "reviewer": "low"}

_override: Model | None = None
_base: tuple[Settings, Model] | None = None


def set_model_override(model: Model | None) -> None:
    """Make every agent run on this model, e.g. a `FunctionModel` in tests.

    Args:
        model: The model to use instead of the configured one; None removes
            the override and goes back to the settings.
    """
    global _override
    _override = model


def agents_online() -> bool:
    """Return whether the agents run on a model (False means offline mode).

    Returns:
        True when a model key is configured (the shared model client is not
        offline) or a test installed a model with `set_model_override()`.
    """
    return _override is not None or not get_llm_client().offline


def build_model(settings: Settings) -> Model:
    """Build the Pydantic AI model the settings name, without any request.

    Args:
        settings: The API settings: provider, endpoint, key and model id.

    Returns:
        An `OpenAIChatModel` for "openai" or an `AnthropicModel` for
        "anthropic". The Anthropic key comes from `LLM_API_KEY`, else from
        `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` in the environment.
    """
    if settings.llm_provider == "anthropic":
        from anthropic import AsyncAnthropic
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider

        # api_key=None lets the SDK read ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN.
        client = AsyncAnthropic(api_key=settings.llm_api_key or None)
        provider = AnthropicProvider(anthropic_client=client)
        return AnthropicModel(settings.llm_model, provider=provider)
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    provider = OpenAIProvider(base_url=settings.llm_base_url, api_key=settings.llm_api_key)
    return OpenAIChatModel(settings.llm_model, provider=provider)


def _configured_model() -> Model:
    # Built once per settings object; the SDK client is reused across runs.
    global _base
    settings = get_settings()
    if _base is None or _base[0] is not settings:
        _base = (settings, build_model(settings))
    return _base[1]


def agent_model(purpose: str, run_id: str | None = None) -> Model:
    """Return the model for one agent run, recording each of its responses.

    Args:
        purpose: What the run is for, logged on every `llm_call` row, e.g.
            "agent:coordinator" or "agent:architecture".
        run_id: The review run the requests belong to, so its report counts
            them; None for a chat turn.

    Returns:
        The override when a test set one, else the configured model, wrapped
        so each response writes one `llm_call` row and waits for the shared
        concurrency limit.
    """
    return RecordingModel(_override or _configured_model(), purpose=purpose, run_id=run_id)


def model_settings(kind: Literal["chat", "reviewer"]) -> ModelSettings:
    """Return the request settings for an agent of one kind.

    Args:
        kind: "chat" for the Coordinator, "reviewer" for a reviewer.

    Returns:
        A per-request time limit for every provider; for "anthropic" also a
        generous `max_tokens`, an effort level ("medium" for the chat, "low"
        for reviewers) and prompt caching, since every tool round resends
        the same prefix. No temperature or top-p is ever set.
    """
    settings: dict[str, Any] = {"request_timeout": REQUEST_TIMEOUT_S}
    if get_settings().llm_provider == "anthropic":
        settings.update(
            max_tokens=ANTHROPIC_MAX_TOKENS,
            anthropic_effort=ANTHROPIC_EFFORT[kind],
            anthropic_cache=True,
        )
    return ModelSettings(**settings)  # type: ignore[typeddict-item]


class RecordingModel(WrapperModel):
    """A model that logs one `llm_call` row per response and shares the request limit.

    Attributes:
        purpose: Logged on each row, e.g. "agent:architecture".
        run_id: The review run the requests belong to; None outside a run.
        responses: How many requests it made so far, failed ones included.
    """

    def __init__(self, wrapped: Model, *, purpose: str, run_id: str | None):
        super().__init__(wrapped)
        self.purpose = purpose
        self.run_id = run_id
        self.responses = 0

    def _record(self, started: float, response: ModelResponse | None, status: str) -> None:
        self.responses += 1
        usage = response.usage if response is not None else None
        record_llm_call(
            self.run_id,
            self.purpose,
            response.model_name if response is not None else None,
            int((time.monotonic() - started) * 1000),
            int(usage.input_tokens) if usage else 0,  # cached prompt tokens are included
            int(usage.output_tokens) if usage else 0,
            status,
        )

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        """Make one request through the wrapped model and record it."""
        started = time.monotonic()
        async with get_llm_client().slot():
            try:
                response = await self.wrapped.request(
                    messages, model_settings, model_request_parameters
                )
            except Exception:
                self._record(started, None, "failed")
                raise
        self._record(started, response, "ok")
        return response

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: Any = None,
    ) -> AsyncGenerator[StreamedResponse]:
        """Stream one request through the wrapped model and record it when it ends."""
        started = time.monotonic()
        async with get_llm_client().slot():
            stream: StreamedResponse | None = None
            try:
                async with self.wrapped.request_stream(
                    messages, model_settings, model_request_parameters, run_context
                ) as stream:
                    yield stream
            except Exception:
                self._record(started, _partial(stream), "failed")
                raise
            self._record(started, stream.get(), "ok")


def _partial(stream: StreamedResponse | None) -> ModelResponse | None:
    # What a failed stream had received, for its row; None when nothing can be read.
    if stream is None:
        return None
    try:
        return stream.get()
    except Exception:  # noqa: BLE001 - the row is written without it
        return None
