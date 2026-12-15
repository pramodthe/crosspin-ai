r"""Server-sent event stream for one coordinator turn (contract 4).

`stream_turn()` starts the coordinator as a task and yields each AG-UI event
as `data: {...}\\n\\n` the moment it is queued. When the browser aborts the
request (the stop button, R11.8) the generator is closed or notices the
disconnect within a second; it then cancels the turn, which cancels running
reviewers. The run is marked "stopped" and findings already stored stay.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from ag_ui.encoder import EventEncoder
from starlette.requests import Request

from agents.coordinator import run_turn
from agents.events import EventSink
from agents.tools import TurnContext


async def stream_turn(
    request: Request | None, ctx: TurnContext, messages: list[dict]
) -> AsyncIterator[str]:
    """Yield the encoded events of one coordinator turn.

    Args:
        request: The HTTP request, to notice a disconnect; None in tests.
        ctx: The turn context, whose sink receives the events.
        messages: The conversation so far.

    Yields:
        One encoded server-sent event per AG-UI event, ending after
        RUN_FINISHED or RUN_ERROR.
    """
    encoder = EventEncoder()
    task = asyncio.create_task(run_turn(ctx, messages))
    try:
        while True:
            try:
                item = await asyncio.wait_for(ctx.sink.queue.get(), timeout=1.0)
            except TimeoutError:
                if request is not None and await request.is_disconnected():
                    break
                if task.done() and ctx.sink.queue.empty():
                    break
                continue
            if EventSink.is_done(item):
                break
            yield encoder.encode(item)
    finally:
        if not task.done():
            task.cancel()
