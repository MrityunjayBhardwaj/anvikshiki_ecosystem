"""Say when each stage of a query finishes, as it finishes (#317).

The stream used to make one `forward_with_coverage` call and then emit all
five stage events back to back once it returned. The webapp's trace showed
grounding running for the whole query and then every other stage finishing
at once, so it could not say where the time went.

So the engine calls `stage_finished(name)` at each stage boundary, and a
caller that wants to know installs a callback with `reporting(callback)`.
Like the cancellation flag, the callback lives in a context variable:
`asyncio.to_thread` copies the caller's context into the worker thread, so
one request's callback sees only that request's stages. With no callback
installed (scripts, tests, the sync endpoint) `stage_finished` does nothing.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, Iterator

# The engine's stages, in the order it runs them. A query that stops early
# (a clarification, a decline) finishes only a prefix of these.
STAGES: tuple[str, ...] = ("grounding", "coverage", "compilation",
                           "extension", "synthesis")

_callback: ContextVar[Callable[[str], None] | None] = ContextVar(
    "anvi_stage_callback", default=None)


@contextmanager
def reporting(callback: Callable[[str], None]) -> Iterator[None]:
    """Stages finished in this context, and in worker threads started from it
    with `asyncio.to_thread`, are reported to `callback(name)`."""
    token = _callback.set(callback)
    try:
        yield
    finally:
        _callback.reset(token)


def stage_finished(name: str) -> None:
    if name not in STAGES:
        raise ValueError(f"unknown stage {name!r}; known: {', '.join(STAGES)}")
    callback = _callback.get()
    if callback is not None:
        callback(name)
