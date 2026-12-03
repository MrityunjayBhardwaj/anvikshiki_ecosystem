"""Stop issuing model calls for a query nobody is waiting for any more (#316).

The backend runs each query in a worker thread, and Python cannot stop a
thread from outside. A browser that closed its tab left the engine running:
with the provider failing, one abandoned question went on calling it for more
than ten minutes, each call waiting out a 600-second timeout.

So a query carries a cancellation flag, and every model call checks it before
it starts. The flag lives in a context variable: `asyncio.to_thread` copies the
caller's context into the worker, so the flag the backend sets for one request
is the one that request's model calls see, and a concurrent request's calls
never see it.

The check sits on the LM, not between engine stages, because model calls are
the cost and they happen inside modules the engine does not control, such as
`dspy.Refine`, which may call the model several times in one step. An LM copied
for a Refine rollout is still this class, so it still checks.

A call already in flight still runs to completion: this stops the next one.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

import dspy


class QueryCancelled(Exception):
    """The client went away, so the next model call was not made."""


_flag: ContextVar[threading.Event | None] = ContextVar("anvi_query_cancel", default=None)


@contextmanager
def cancellable(flag: threading.Event) -> Iterator[threading.Event]:
    """Model calls made in this context (and in worker threads started from
    it with `asyncio.to_thread`) refuse to start once `flag` is set."""
    token = _flag.set(flag)
    try:
        yield flag
    finally:
        _flag.reset(token)


def raise_if_cancelled() -> None:
    flag = _flag.get()
    if flag is not None and flag.is_set():
        raise QueryCancelled("the client went away; model call not made")


class CancellableLM(dspy.LM):
    """A `dspy.LM` whose every call first checks the query's cancellation flag."""

    def forward(
        self,
        prompt: str | None = None,
        messages: list[dict[str, Any]] | None = None,
        **kwargs,
    ):
        raise_if_cancelled()
        return super().forward(prompt=prompt, messages=messages, **kwargs)
