"""Every progress event is sent, before the data, however fast the engine is (#328).

The engine thread hands each `progress` event to the loop. When the thread
finished before the loop was listening for it, `await asyncio.to_thread(...)`
returned without yielding, and the stream queued all the data, `complete` and
its end marker before the loop ran those handoffs. They landed after the end
marker and were never sent: 12 of 20 runs on a fast engine sent none.

These tests drive the real ASGI app. One forces that interleaving every time;
the other runs a fast engine on a real thread many times.
"""

import asyncio
import json
from urllib.parse import urlencode

import dspy
import pytest

from anvikshiki_v4.stage_clock import STAGES, stage_finished


class _InstantEngine:
    def __init__(self, stages=STAGES, fail=False):
        self.stages, self.fail = stages, fail

    def forward_with_coverage(self, query, interpreted_intent="", mode=None):
        for stage in self.stages:
            stage_finished(stage)
        if self.fail:
            raise RuntimeError("boom")
        return dspy.Prediction(response="r", sources=[], uncertainty={},
                               provenance={}, violations=[],
                               grounding_confidence=1.0, extension_size=0,
                               coverage=None, augmentation=None,
                               contestation=None, arguments={}, attacks=[],
                               labels={})


def _stream(monkeypatch, engine):
    import backend.engine_state as es
    import backend.main as main

    monkeypatch.setattr(es, "ensure_lm", lambda: None)
    monkeypatch.setattr(es.state, "engine", engine)
    monkeypatch.setattr(es.state, "loaded", True)

    events = []

    async def receive():
        await asyncio.sleep(3600)

    async def send(message):
        if message["type"] != "http.response.body":
            return
        for block in message.get("body", b"").decode().split("\n\n"):
            lines = dict(l.split(": ", 1) for l in block.splitlines() if ": " in l)
            if "event" in lines:
                data = json.loads(lines["data"]) if "data" in lines else None
                events.append(data["stage"] if lines["event"] == "progress"
                              else lines["event"])

    path = "/api/query/stream"
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1", "method": "GET", "scheme": "http",
        "path": path, "raw_path": path.encode(),
        "query_string": urlencode({"query": "q"}).encode(),
        "root_path": "", "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8000),
        "headers": [(b"host", b"localhost")],
    }
    asyncio.run(main.app(scope, receive, send))
    return events


@pytest.fixture
def engine_done_before_the_loop_listens(monkeypatch):
    """The engine runs to the end before the awaiting stream can yield: the
    handoffs it queued run only after the stream next waits, which is the
    order a fast thread produced."""
    import backend.sse_pipeline as sp

    async def to_thread(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(sp.asyncio, "to_thread", to_thread)


PROGRESS = [f"stage:{s}" for s in STAGES]
DATA = [f"stage:{s}" for s in STAGES]


def test_a_fast_engine_still_sends_every_progress_event_first(
        monkeypatch, engine_done_before_the_loop_listens):
    events = _stream(monkeypatch, _InstantEngine())
    assert events == PROGRESS + DATA + ["complete"]


def test_a_fast_clarification_sends_grounding_progress_only(
        monkeypatch, engine_done_before_the_loop_listens):
    events = _stream(monkeypatch, _InstantEngine(stages=("grounding",)))
    assert events[0] == "stage:grounding"
    assert events[1:] == DATA + ["complete"]


def test_the_stages_that_finished_are_sent_before_an_error(
        monkeypatch, engine_done_before_the_loop_listens):
    events = _stream(monkeypatch,
                     _InstantEngine(stages=("grounding", "coverage"), fail=True))
    assert events == ["stage:grounding", "stage:coverage", "error"]


def test_on_a_real_thread_no_run_loses_its_progress(monkeypatch):
    for _ in range(30):
        events = _stream(monkeypatch, _InstantEngine())
        assert events == PROGRESS + DATA + ["complete"]
