"""Per-model admission control: concurrency limit, FIFO queue, wait timeout (R23.6, R23.7)."""
import asyncio
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from enterprise_search.common.errors import Busy


class AdmissionController:
    def __init__(self, limit: int = 4, queue_max: int = 100, queue_timeout_s: float = 30.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be 1 to 1000")
        self.limit, self.queue_max, self.timeout = limit, queue_max, queue_timeout_s
        self._running = 0
        self._waiters: deque[asyncio.Future[None]] = deque()
        self._clock = clock
        self._avg_s = 1.0  # moving average of run time, used for the retry estimate

    @property
    def running(self) -> int:
        return self._running

    @property
    def queued(self) -> int:
        return len(self._waiters)

    def retry_estimate_s(self) -> int:
        ahead = self.queued + 1
        return max(1, round(self._avg_s * ahead / self.limit))

    async def _acquire(self) -> None:
        if self._running < self.limit and not self._waiters:
            self._running += 1
            return
        if len(self._waiters) >= self.queue_max:
            raise Busy("Model is busy; queue is full", retry_after_seconds=self.retry_estimate_s())
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiters.append(fut)
        try:
            await asyncio.wait_for(fut, self.timeout)  # the releaser transfers its slot to us
        except TimeoutError:
            if fut in self._waiters:
                self._waiters.remove(fut)
            elif fut.done() and not fut.cancelled():  # slot was handed over at the last instant
                self._release()
            raise Busy("Timed out waiting for the model", retry_after_seconds=self.retry_estimate_s()) from None
        except asyncio.CancelledError:
            if fut in self._waiters:
                self._waiters.remove(fut)
            elif fut.done() and not fut.cancelled():
                self._release()
            raise

    def _release(self) -> None:
        while self._waiters:
            fut = self._waiters.popleft()  # FIFO
            if not fut.done():
                fut.set_result(None)  # slot passes directly to the oldest waiter
                return
        self._running -= 1

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        await self._acquire()
        t0 = self._clock()
        try:
            yield
        finally:
            self._avg_s = 0.8 * self._avg_s + 0.2 * max(0.001, self._clock() - t0)
            self._release()
