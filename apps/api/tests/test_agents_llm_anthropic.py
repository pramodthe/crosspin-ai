"""The Claude provider: the JSON client against a fake Anthropic client, and the agents' model.

No network: nothing here sends a request.
"""

from dataclasses import replace
from types import SimpleNamespace as NS

from pydantic import BaseModel
from sqlmodel import Session, select

from config import get_settings
from index.models import LlmCall
from llm.client import LlmClient, LlmOffline
from tests import g_support

engine = g_support.engine  # the shared temp-database fixture

MODEL = "claude-haiku-5-5"


class Answer(BaseModel):
    verdict: str
    confidence: float


def _usage():
    return NS(input_tokens=12, output_tokens=7)


def _message(content, stop_reason="end_turn", stop_details=None):
    return NS(
        model=MODEL,
        usage=_usage(),
        content=content,
        stop_reason=stop_reason,
        stop_details=stop_details,
    )


def _text(t):
    return NS(type="text", text=t)


def _thinking():
    # Claude Haiku 5.5 omits thinking text by default; only the signature comes back.
    return NS(type="thinking", thinking="", signature="sig-1")


def _tool_use(id_, name, input_):
    return NS(type="tool_use", id=id_, name=name, input=input_)


class FakeMessages:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append({"method": "create", **kwargs})
        return self._next()

    async def parse(self, **kwargs):
        self.calls.append({"method": "parse", **kwargs})
        return self._next()

    def _next(self):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _client(replies):
    messages = FakeMessages(replies)
    settings = replace(get_settings(), llm_provider="anthropic", llm_model=MODEL, llm_api_key="")
    return LlmClient(settings, anthropic_client=NS(messages=messages), backoff_s=0), messages


async def test_offline_without_any_key(engine, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    settings = replace(get_settings(), llm_provider="anthropic", llm_api_key="")
    client = LlmClient(settings)
    assert client.offline
    try:
        await client.complete_json(purpose="judge", system="s", user="u", schema=Answer)
    except LlmOffline:
        pass
    else:
        raise AssertionError("expected LlmOffline")


async def test_fixed_shape_json_uses_structured_outputs(engine):
    reply = _message([_thinking(), _text('{"verdict": "flag", "confidence": 0.8}')])
    reply.parsed_output = Answer(verdict="flag", confidence=0.8)
    reply.usage = NS(
        input_tokens=2, output_tokens=7, cache_read_input_tokens=10, cache_creation_input_tokens=0
    )
    client, messages = _client([reply])
    parsed, served = await client.complete_json(
        purpose="judge", system="Judge.", user="Sheet text", schema=Answer, run_id="run-1"
    )
    assert parsed.verdict == "flag" and served == MODEL
    sent = messages.calls[0]
    assert sent["method"] == "parse" and sent["output_format"] is Answer
    assert sent["system"] == "Judge."  # the schema is enforced, not described
    assert sent["model"] == MODEL
    assert "temperature" not in sent  # Claude Haiku 5.5 rejects sampling parameters
    assert sent["output_config"] == {"effort": "low"}
    assert sent["messages"] == [{"role": "user", "content": "Sheet text"}]
    with Session(engine) as s:
        call = s.exec(select(LlmCall).where(LlmCall.run_id == "run-1")).one()
    # Cached prompt tokens are counted as input too.
    assert call.model_served == MODEL and call.input_tokens == 12 and call.output_tokens == 7


class FreeForm(BaseModel):
    plan: dict | None = None


async def test_free_form_json_reads_text_after_thinking(engine):
    reply = _message([_thinking(), _text('Here: {"plan": {"op": "field_present"}}')])
    client, messages = _client([reply])
    parsed, _ = await client.complete_json(
        purpose="compile_rule", system="Compile.", user="Rule", schema=FreeForm
    )
    assert parsed.plan == {"op": "field_present"}
    sent = messages.calls[0]
    assert sent["method"] == "create" and "JSON schema" in sent["system"]


async def test_rejected_schema_falls_back_to_prompted_json(engine):
    import anthropic
    import httpx

    rejected = anthropic.BadRequestError(
        message="schema not supported",
        response=httpx.Response(400, request=httpx.Request("POST", "http://x")),
        body=None,
    )
    reply = _message([_text('{"verdict": "pass", "confidence": 0.9}')])
    client, messages = _client([rejected, reply])
    parsed, _ = await client.complete_json(purpose="judge", system="s", user="u", schema=Answer)
    assert parsed.verdict == "pass"
    assert [c["method"] for c in messages.calls] == ["parse", "create"]


async def test_refused_json_request_is_not_completed(engine):
    from llm.client import LlmError

    refused = _message([], stop_reason="refusal", stop_details=NS(category="cyber"))
    client, messages = _client([refused])
    try:
        await client.complete_json(purpose="judge", system="s", user="u", schema=Answer)
    except LlmError:
        pass
    else:
        raise AssertionError("expected LlmError")
    assert len(messages.calls) == 1  # a refusal is not retried


def test_the_agents_run_on_claude_without_sampling_settings(monkeypatch):
    from pydantic_ai.models.anthropic import AnthropicModel

    import llm.models as models

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")  # read by the SDK; nothing is sent
    settings = replace(get_settings(), llm_provider="anthropic", llm_model=MODEL, llm_api_key="")
    model = models.build_model(settings)
    assert isinstance(model, AnthropicModel) and model.model_name == MODEL
    monkeypatch.setattr(models, "get_settings", lambda: settings)
    for kind in ("chat", "reviewer"):
        chosen = models.model_settings(kind)
        # Claude Haiku 5.5 rejects sampling settings; thinking counts toward max_tokens.
        assert not {"temperature", "top_p", "top_k"} & set(chosen)
        assert chosen["max_tokens"] >= 16000 and chosen["anthropic_cache"] is True
    assert models.model_settings("reviewer")["anthropic_effort"] == "low"
