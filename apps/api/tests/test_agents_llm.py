"""The JSON model client, against a fake OpenAI client (no network).

The agents' own model (Pydantic AI) is tested in `test_agents_pai_*.py`.
"""

from dataclasses import replace
from types import SimpleNamespace as NS

import pytest
from pydantic import BaseModel
from sqlmodel import Session, select

from config import get_settings
from index.models import LlmCall
from llm.client import LlmClient, LlmError, LlmOffline
from tests import g_support

engine = g_support.engine  # the shared temp-database fixture


class Answer(BaseModel):
    verdict: str
    confidence: float


def _response(content: str, model: str = "accounts/fireworks/models/fast-open"):
    usage = NS(prompt_tokens=10, completion_tokens=5)
    return NS(model=model, usage=usage, choices=[NS(message=NS(content=content))])


class FakeCompletions:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _fake(replies):
    completions = FakeCompletions(replies)
    return NS(chat=NS(completions=completions)), completions


def _client(fake):
    return LlmClient(replace(get_settings(), llm_api_key="test-key"), fake, backoff_s=0)


async def test_offline_raises_at_once(engine):
    client = LlmClient(replace(get_settings(), llm_api_key=""))
    with pytest.raises(LlmOffline):
        await client.complete_json(purpose="judge", system="s", user="u", schema=Answer)


async def test_complete_json_retries_invalid_json_and_logs_each_attempt(engine):
    fake, completions = _fake(
        [_response("not json"), _response('```json\n{"verdict": "flag", "confidence": 0.7}\n```')]
    )
    answer, model = await _client(fake).complete_json(
        purpose="judge", system="s", user="u", schema=Answer, run_id="r1"
    )
    assert answer.verdict == "flag" and model == "accounts/fireworks/models/fast-open"
    assert completions.calls[0]["response_format"] == {"type": "json_object"}
    with Session(engine) as s:
        rows = s.exec(select(LlmCall).where(LlmCall.run_id == "r1")).all()
        assert [r.status for r in rows] == ["invalid", "ok"]
        assert (
            rows[1].input_tokens == 10
            and rows[1].model_served == "accounts/fireworks/models/fast-open"
        )


async def test_complete_json_gives_up_after_two_retries(engine):
    import httpx
    import openai

    timeout = openai.APITimeoutError(request=httpx.Request("POST", "http://x"))
    fake, completions = _fake([timeout, _response("{}"), _response("[]")])
    with pytest.raises(LlmError):
        await _client(fake).complete_json(purpose="judge", system="s", user="u", schema=Answer)
    assert len(completions.calls) == 3
