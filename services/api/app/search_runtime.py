"""Keep expensive search work bounded and off the shared HTTP event loop."""
import asyncio
import functools
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException

logger = logging.getLogger("obtv.search")


class BoundedExecutor:
    def __init__(self, name, workers=1, capacity=2):
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=name)
        self.slots = threading.BoundedSemaphore(capacity)

    async def run(self, function, *, timeout):
        if not self.slots.acquire(blocking=False):
            raise HTTPException(503, "Search processing is busy. Please retry shortly.",
                                headers={"Retry-After": "3"})
        try:
            future = self.pool.submit(function)
        except BaseException:
            self.slots.release()
            raise
        # Cancellation of an HTTP request does NOT stop a running thread.
        # Release capacity only when the underlying work actually finishes.
        future.add_done_callback(lambda _: self.slots.release())
        return await asyncio.wait_for(asyncio.wrap_future(future), timeout)


embedding_executor = BoundedExecutor("search-embedding")
thumbnail_executor = BoundedExecutor("search-thumbnail", workers=2, capacity=2)
_requests = threading.BoundedSemaphore(2)


def bounded_search(function):
    @functools.wraps(function)
    async def wrapped(*args, **kwargs):
        if not _requests.acquire(blocking=False):
            raise HTTPException(429, "Search is busy. Please retry shortly.",
                                headers={"Retry-After": "3"})
        started = time.monotonic()
        outcome = "ok"
        body = kwargs.get("body") or (args[0] if args else None)
        try:
            return await asyncio.wait_for(function(*args, **kwargs), timeout=90)
        except asyncio.TimeoutError:
            outcome = "timeout"
            raise HTTPException(504, "Search took too long. Please narrow your search and retry.")
        except BaseException:
            outcome = "cancelled_or_error"
            raise
        finally:
            _requests.release()
            logger.warning("search_request route=%s type=%s elapsed_ms=%.1f outcome=%s",
                           function.__name__, getattr(body, "search_type", "other"),
                           (time.monotonic() - started) * 1000, outcome)
    return wrapped
