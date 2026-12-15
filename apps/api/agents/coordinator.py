"""The coordinator: the one conversational agent (contract 6).

`run_turn()` answers one user message and emits the AG-UI events for it:
RUN_STARTED, then text messages, tool calls, custom events, and finally
RUN_FINISHED (or RUN_ERROR with a message for the user).

Online (a model is configured): the Coordinator is a Pydantic AI agent
(`agents/factory.py`) with exactly the tools its definition lists. It gets
its instructions, the canvas state and a short project summary, plus the
recent conversation (the last 20 messages), and may make up to
`budget.max_model_requests` model requests per turn, each of which may be a
round of tool calls. Its text streams as it arrives; each tool call goes
through `execute_tool()` and is emitted as TOOL_CALL_* events (browser tools
fire and forget). Drawing text reaches it only inside tool results, as
quoted data (R21.5). Streamed text that claims compliance is corrected at
once (R21.1). If the model service fails, the turn says so and falls back to
the scripted router (R22.2).

Offline (no key): the scripted intent router in `agents/offline.py`.
"""

from __future__ import annotations

import asyncio
import json
import logging

from pydantic_ai.exceptions import AgentRunError, ContentFilterError, UsageLimitExceeded
from pydantic_ai.messages import (
    AgentStreamEvent,
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    UserPromptPart,
)
from pydantic_ai.usage import UsageLimits
from sqlmodel import func, select

from agents.config import get_agent_configs
from agents.events import EventSink
from agents.factory import build_agent
from agents.offline import handle_offline
from agents.tools import TurnContext
from agents.wording import STANDING_NOTICE, check_wording
from db import session_scope
from index.models import Finding, Sheet, SheetRevision
from llm.models import agent_model, agents_online, model_settings
from rules.selection import project_rules

log = logging.getLogger("drc.coordinator")

MAX_HISTORY = 20


def project_summary(project_id: str) -> dict:
    """Return a short summary of the project for the model's system prompt.

    Args:
        project_id: The project.

    Returns:
        {"sheets": [{"sheet_number", "discipline", "title", "revisions",
        "current_revision"}], "agents": [{"id", "name", "role", "rule_count"}],
        "findings": {"open": n, "resolved": n, "dismissed": n}}.
    """
    with session_scope() as session:
        sheets = list(session.exec(select(Sheet).where(Sheet.project_id == project_id)))
        revs = list(
            session.exec(select(SheetRevision).where(SheetRevision.project_id == project_id))
        )
        counts = dict(
            session.exec(
                select(Finding.status, func.count(Finding.id))
                .where(Finding.project_id == project_id)
                .group_by(Finding.status)
            ).all()
        )
        # Its own lists and its workspace's company lists that are on for it.
        selected = project_rules(session, project_id)
        lists = {rl.id: rl for rl in selected.lists}
        return _summary(sheets, revs, counts, lists, selected.rules)


def _summary(sheets: list, revs: list, counts: dict, lists: dict, rules: list) -> dict:
    out_sheets = []
    for s in sorted(sheets, key=lambda x: x.sheet_number):
        mine = [r for r in revs if r.sheet_id == s.id]
        current = next((r.revision for r in mine if r.is_current), None)
        out_sheets.append(
            {
                "sheet_number": s.sheet_number,
                "discipline": s.discipline,
                "title": s.title,
                "revisions": sorted({r.revision or "?" for r in mine}),
                "current_revision": current,
            }
        )
    agents = []
    for cfg in get_agent_configs().values():
        n = sum(
            1
            for r in rules
            if r.enabled
            and r.confirmed
            and r.rule_list_id in lists
            and (
                lists[r.rule_list_id].agent_id == cfg.id
                or cfg.matches_rule_list(lists[r.rule_list_id].key)
            )
        )
        agents.append({"id": cfg.id, "name": cfg.name, "role": cfg.role, "rule_count": n})
    return {"sheets": out_sheets, "agents": agents, "findings": counts}


def _turn_instructions(ctx: TurnContext) -> str:
    # This turn's context, added to the Coordinator's own instructions.
    canvas = json.dumps(ctx.canvas or {}, ensure_ascii=False)[:6000]
    summary = json.dumps(project_summary(ctx.project_id), ensure_ascii=False)[:6000]
    return (
        f"The user's display name is {json.dumps(ctx.display_name or 'the user')}. "
        f"Reviewers the user included: {json.dumps(ctx.included_agent_ids)}.\n"
        f"Canvas state (what the user is looking at; 'this' means the selection):\n{canvas}\n"
        f"Project summary:\n{summary}\n"
        "Browser tools act on the canvas immediately and return no data. "
        f"Every finding needs a person's review: {STANDING_NOTICE}"
    )


def conversation(messages: list[dict]) -> tuple[str, list[ModelMessage]]:
    """Split the recent conversation into the message to answer and the history.

    Args:
        messages: The conversation as the browser sends it, oldest first:
            [{"role": "user" | "assistant", "content": "..."}].

    Returns:
        (the latest user message, the turns before it as Pydantic AI
        messages). Only the last 20 messages count; empty ones, other roles
        and assistant text before the first user message are dropped, and
        consecutive messages of one role are joined. ("", []) when there is
        no user message.
    """
    turns: list[tuple[str, str]] = []
    for m in messages[-MAX_HISTORY:]:
        role, content = m.get("role"), m.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str) or not content.strip():
            continue
        if not turns and role == "assistant":
            continue  # a greeting before the first question
        if turns and turns[-1][0] == role:
            turns[-1] = (role, f"{turns[-1][1]}\n\n{content}")
        else:
            turns.append((role, content))
    last = max((i for i, (role, _) in enumerate(turns) if role == "user"), default=None)
    if last is None:
        return "", []
    history: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart(content=text)])
        if role == "user"
        else ModelResponse(parts=[TextPart(content=text)])
        for role, text in turns[:last]
    ]
    return turns[last][1], history


class _TextStream:
    """Turns the model's text parts into whole AG-UI text messages, checking the wording."""

    def __init__(self, sink: EventSink):
        self.sink = sink
        self.message_id: str | None = None
        self.text = ""

    def add(self, delta: str) -> None:
        if not delta:
            return
        if self.message_id is None:
            self.message_id = self.sink.text_start()
            self.text = ""
        self.text += delta
        self.sink.text_delta(self.message_id, delta)

    def end(self) -> None:
        if self.message_id is None:
            return
        self.sink.text_end(self.message_id)
        self.message_id = None
        if check_wording(self.text):
            # Streamed text cannot be taken back; correct it at once (R21.1).
            self.sink.text(
                f"Correction: {STANDING_NOTICE} No sheet or design is certified by this review."
            )

    def feed(self, event: AgentStreamEvent) -> None:
        if isinstance(event, PartStartEvent):
            if isinstance(event.part, TextPart):
                self.add(event.part.content)  # the first piece arrives with the part
            else:
                self.end()  # a tool call or thinking part: the text before it is complete
        elif isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
            self.add(event.delta.content_delta)
        elif isinstance(event, PartEndEvent) and isinstance(event.part, TextPart):
            self.end()
        elif isinstance(event, FunctionToolCallEvent | FunctionToolResultEvent):
            self.end()  # tool calls and results: never inside a text message


async def run_online(ctx: TurnContext, messages: list[dict]) -> None:
    """Answer with the Coordinator agent and its tools, streaming text.

    Args:
        ctx: The turn context; `ctx.agent` is the Coordinator's definition.
        messages: The conversation so far (user and assistant text).

    Raises:
        AgentRunError: If the model service failed or the model broke the
            tool protocol; the caller falls back to the scripted router.
    """
    cfg = ctx.agent
    prompt, history = conversation(messages)
    text = _TextStream(ctx.sink)

    async def on_events(_run_ctx: object, events: object) -> None:
        # Called once per model response and once per round of tool calls,
        # in the run's own task, so text always ends before a tool runs.
        async for event in events:  # type: ignore[attr-defined]
            text.feed(event)
        text.end()

    rounds = cfg.budget.max_model_requests
    try:
        await build_agent(cfg).run(
            prompt,
            deps=ctx,
            message_history=history,
            instructions=_turn_instructions(ctx),
            model=agent_model(f"agent:{cfg.id}"),
            model_settings=model_settings("chat"),
            usage_limits=UsageLimits(request_limit=cfg.budget.max_model_requests),
            timeout=cfg.budget.timeout_s,
            event_stream_handler=on_events,
        )
    except UsageLimitExceeded:
        text.end()
        ctx.sink.text(
            f"I stopped after {rounds} rounds of tool calls. Ask me to continue if you need more."
        )
    except ContentFilterError:
        text.end()
        ctx.sink.text("The model declined this request. Try asking in a different way.")
    finally:
        text.end()


def last_user_message(messages: list[dict]) -> str:
    """Return the text of the latest user message, or "" when there is none."""
    for m in reversed(messages):
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            return m["content"]
    return ""


async def run_turn(ctx: TurnContext, messages: list[dict]) -> None:
    """Answer one user message and emit the whole AG-UI event sequence.

    Always ends with RUN_FINISHED or RUN_ERROR and closes the sink, except
    when cancelled (the user stopped it), where the cancel propagates after
    the sink is closed.

    Args:
        ctx: The turn context.
        messages: The conversation so far; the last user message is answered.
    """
    sink = ctx.sink
    sink.run_started()
    try:
        text = last_user_message(messages)
        if not agents_online():
            await handle_offline(ctx, text)
        else:
            try:
                await run_online(ctx, messages)
            except AgentRunError as exc:
                log.warning("coordinator model failed: %s", type(exc).__name__)
                sink.text(
                    "The model service is not responding, so I'm answering with my built-in "
                    "commands. "
                    "Lookup checks still run; judged checks are marked not completed."
                )
                await handle_offline(ctx, text)
        sink.run_finished()
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - the user gets a message, the log gets the trace
        log.exception("coordinator turn failed project=%s", ctx.project_id)
        sink.run_error(
            "Something went wrong while answering. Findings already stored are kept; please try "
            "again."
        )
    finally:
        sink.close()
