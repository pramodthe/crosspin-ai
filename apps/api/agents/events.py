"""AG-UI events for one coordinator turn, collected in an asyncio queue (contract 4).

The coordinator and the reviewers push events into an `EventSink`; the HTTP
endpoint reads the queue and writes each event to the server-sent event
stream as soon as it arrives, so findings appear while reviewers are still
running (R19.2). The sink also keeps a copy of every event when `record` is
set, which tests and the evaluation use instead of HTTP.

Text messages are always emitted whole (start, content, end) and never
interleaved with tool calls, so the stream stays in a valid order.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from ag_ui.core import (
    BaseEvent,
    CustomEvent,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateSnapshotEvent,
    StepFinishedEvent,
    StepStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)

from index.models import new_id

_DONE = object()


class EventSink:
    """A queue of AG-UI events for one turn.

    Attributes:
        thread_id: The AG-UI thread id.
        run_id: The AG-UI run id (not the review run's id).
        queue: Events in order; `None`-free, ends with an internal sentinel.
        history: A copy of every event when `record` is True.
    """

    def __init__(self, thread_id: str = "", run_id: str = "", record: bool = False):
        self.thread_id = thread_id or new_id()
        self.run_id = run_id or new_id()
        self.queue: asyncio.Queue[Any] = asyncio.Queue()
        self.record = record
        self.history: list[BaseEvent] = []
        self.closed = False

    def emit(self, event: BaseEvent) -> None:
        """Queue one event (ignored after `close`)."""
        if self.closed:
            return
        if self.record:
            self.history.append(event)
        self.queue.put_nowait(event)

    def close(self) -> None:
        """Mark the end of the turn; the stream reader stops after this."""
        if not self.closed:
            self.closed = True
            self.queue.put_nowait(_DONE)

    @staticmethod
    def is_done(item: Any) -> bool:
        """Return whether a queue item is the end-of-turn marker."""
        return item is _DONE

    # --- lifecycle ----------------------------------------------------------

    def run_started(self) -> None:
        """Emit RUN_STARTED."""
        self.emit(RunStartedEvent(thread_id=self.thread_id, run_id=self.run_id))

    def run_finished(self) -> None:
        """Emit RUN_FINISHED."""
        self.emit(RunFinishedEvent(thread_id=self.thread_id, run_id=self.run_id))

    def run_error(self, message: str) -> None:
        """Emit RUN_ERROR with a message for the user."""
        self.emit(RunErrorEvent(message=message))

    # --- content ------------------------------------------------------------

    def text(self, content: str) -> str:
        """Emit one whole assistant text message, streamed in short pieces.

        Args:
            content: The message, e.g. "Review finished: 9 findings."

        Returns:
            The message id.
        """
        message_id = new_id()
        self.emit(TextMessageStartEvent(message_id=message_id, role="assistant"))
        for piece in re.findall(r"\S+\s*|\s+", content) or [content]:
            self.emit(TextMessageContentEvent(message_id=message_id, delta=piece))
        self.emit(TextMessageEndEvent(message_id=message_id))
        return message_id

    def text_start(self) -> str:
        """Start a streamed message (online replies); returns its id."""
        message_id = new_id()
        self.emit(TextMessageStartEvent(message_id=message_id, role="assistant"))
        return message_id

    def text_delta(self, message_id: str, delta: str) -> None:
        """Emit one piece of a streamed message."""
        if delta:
            self.emit(TextMessageContentEvent(message_id=message_id, delta=delta))

    def text_end(self, message_id: str) -> None:
        """End a streamed message."""
        self.emit(TextMessageEndEvent(message_id=message_id))

    def tool_call(
        self, name: str, args: dict, result: Any = None, call_id: str | None = None
    ) -> str:
        """Emit a tool call: START, ARGS (whole JSON), END, then RESULT when given.

        Browser tools pass no result (fire-and-forget, contract B2); server
        tools pass their result, which is sent as JSON text.

        Args:
            name: Tool name, e.g. "canvas_go_to".
            args: Fully resolved arguments (camelCase for browser tools).
            result: The server tool's result, or None for browser tools.
            call_id: The model's call id, if any.

        Returns:
            The tool call id.
        """
        tool_call_id = call_id or f"call_{new_id()[:12]}"
        self.emit(ToolCallStartEvent(tool_call_id=tool_call_id, tool_call_name=name))
        self.emit(ToolCallArgsEvent(tool_call_id=tool_call_id, delta=json.dumps(args)))
        self.emit(ToolCallEndEvent(tool_call_id=tool_call_id))
        if result is not None:
            content = result if isinstance(result, str) else json.dumps(result, default=str)
            self.emit(
                ToolCallResultEvent(
                    message_id=new_id(), tool_call_id=tool_call_id, content=content, role="tool"
                )
            )
        return tool_call_id

    def tool_result(self, tool_call_id: str, result: Any) -> None:
        """Emit TOOL_CALL_RESULT for a server tool whose call was emitted earlier."""
        content = result if isinstance(result, str) else json.dumps(result, default=str)
        self.emit(
            ToolCallResultEvent(
                message_id=new_id(), tool_call_id=tool_call_id, content=content, role="tool"
            )
        )

    def custom(self, name: str, value: Any) -> None:
        """Emit a CUSTOM event, e.g. ("finding.created", FindingOut)."""
        self.emit(CustomEvent(name=name, value=value))

    def action(self, text: str) -> None:
        """Emit a short action line for the chat, e.g. "Started a review" (R11.4)."""
        self.custom("action", {"text": text})

    def step(self, name: str, finished: bool = False) -> None:
        """Emit STEP_STARTED or STEP_FINISHED, e.g. "lookup_checks"."""
        self.emit(
            StepFinishedEvent(step_name=name) if finished else StepStartedEvent(step_name=name)
        )

    def progress(self, state: dict) -> None:
        """Emit run progress as a STATE_SNAPSHOT and a `run.progress` event."""
        self.emit(StateSnapshotEvent(snapshot={"run": state}))
        self.custom("run.progress", state)


class NullSink(EventSink):
    """A sink that drops every event (runs started outside a chat turn)."""

    def emit(self, event: BaseEvent) -> None:  # noqa: D102 - see EventSink.emit
        if self.record:
            self.history.append(event)


def event_dict(event: BaseEvent) -> dict:
    """Return an event as the camelCase dict sent on the wire."""
    return json.loads(event.model_dump_json(by_alias=True, exclude_none=True))
