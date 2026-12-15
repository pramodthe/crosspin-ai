"""The in-process worker that processes company documents in the background.

`POST /workspaces/{id}/company-documents` stores a document as "queued" and
calls `worker.enqueue(id)`; the worker runs `company.pipeline.process_document`
for it, at most `CONCURRENCY` (2) documents at a time. Status and progress
are stored on the document as it goes, so the library can poll them.

Start and stop it with the application (`main.lifespan`):

    await worker.start()   # fails documents a restart interrupted, re-queues waiting ones
    ...
    await worker.stop()

Limits: it is an asyncio task inside the API process, not a separate queue
service. A document that was being processed when the process stopped is
set to failed at the next start ("Try again" re-queues it); with several API
processes each runs its own worker, and the start-up recovery of one would
fail a document another is still processing.
"""

from __future__ import annotations

import asyncio
import logging
import threading

from company.pipeline import process_document, recover_interrupted

log = logging.getLogger("drc.company.worker")

CONCURRENCY = 2


class DocumentWorker:
    """A queue of document ids and a few tasks that process them.

    Attributes:
        concurrency: How many documents are processed at once.
    """

    def __init__(self, concurrency: int = CONCURRENCY):
        self.concurrency = concurrency
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queue: asyncio.Queue[str] | None = None
        self._tasks: list[asyncio.Task] = []
        self._waiting: set[str] = set()  # queued or being processed
        self._guard = threading.Lock()

    @property
    def running(self) -> bool:
        """Return whether the worker has been started and not stopped."""
        return self._queue is not None

    async def start(self) -> None:
        """Recover from a restart and start the processing tasks on the running loop."""
        if self.running:
            return
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue()
        self._waiting = set()
        try:
            waiting = await asyncio.to_thread(recover_interrupted)
        except Exception as exc:  # noqa: BLE001 - the API must start even if this fails
            log.warning("company document recovery failed error=%s", type(exc).__name__)
            waiting = []
        self._tasks = [
            asyncio.create_task(self._run(n), name=f"company-worker-{n}")
            for n in range(self.concurrency)
        ]
        for document_id in waiting:
            self.enqueue(document_id)

    async def stop(self) -> None:
        """Stop the tasks; documents still queued stay "queued" for the next start."""
        tasks, self._tasks = self._tasks, []
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._queue = None
        self._loop = None

    def enqueue(self, document_id: str) -> bool:
        """Queue a document; safe to call from any thread.

        Args:
            document_id: A document whose status is "queued".

        Returns:
            True when queued now; False when it is already waiting or being
            processed, or the worker is not running (it is then picked up at
            the next start).
        """
        loop, queue = self._loop, self._queue
        if loop is None or queue is None or loop.is_closed():
            return False
        with self._guard:
            if document_id in self._waiting:
                return False
            self._waiting.add(document_id)
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            queue.put_nowait(document_id)
        else:
            loop.call_soon_threadsafe(queue.put_nowait, document_id)
        return True

    def is_waiting(self, document_id: str) -> bool:
        """Return whether a document is queued or being processed by this worker."""
        with self._guard:
            return document_id in self._waiting

    async def _run(self, number: int) -> None:
        queue = self._queue
        assert queue is not None
        while True:
            document_id = await queue.get()
            try:
                await process_document(document_id)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - process_document records failures; never die
                log.exception("company worker error worker=%d id=%s", number, document_id)
            finally:
                with self._guard:
                    self._waiting.discard(document_id)
                queue.task_done()

    async def drain(self) -> None:
        """Wait until every queued document is processed (for tests and scripts)."""
        if self._queue is not None:
            await self._queue.join()


worker = DocumentWorker()
