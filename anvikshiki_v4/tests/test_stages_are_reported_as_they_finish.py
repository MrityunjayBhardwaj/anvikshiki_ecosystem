"""Each stage is reported when it finishes, not all at once afterwards (#317).

The stream made one engine call and then sent all five stage events back to
back once it returned. The trace showed grounding running for the whole query
and the other four finishing at the same moment. Now the engine reports each
stage boundary, and the stream sends a `progress` event for it at once, with
the time that stage took.

The stream tests drive the real ASGI app with a hand-written client that
records, for each event it receives, whether the engine had finished yet.
"""

import asyncio
import threading
import time
import types
from urllib.parse import urlencode

import dspy
import pytest

from anvikshiki_v4.grounding import GroundingResult
from anvikshiki_v4.stage_clock import STAGES, reporting, stage_finished
from anvikshiki_v4.t2_compiler_v4 import load_knowledge_store

KB = "anvikshiki_v4/data/business_expert.yaml"


# ── the clock ────────────────────────────────────────────────────────────────

def test_with_no_listener_a_finished_stage_does_nothing():
    stage_finished("grounding")


def test_an_unknown_stage_name_is_refused():
    with pytest.raises(ValueError, match="unknown stage"):
        stage_finished("groundng")


def test_one_requests_listener_does_not_hear_another():
    heard = {"a": [], "b": []}

    async def query(key, stage):
        with reporting(heard[key].append):
            await asyncio.to_thread(stage_finished, stage)

    async def both():
        await asyncio.gather(query("a", "grounding"), query("b", "coverage"))

    asyncio.run(both())
    assert heard == {"a": ["grounding"], "b": ["coverage"]}


# ── the engine reports its own stages ────────────────────────────────────────

class _Grounding:
    def __init__(self, result):
        self.result = result

    def __call__(self, query, **kwargs):
        return self.result


def _engine(grounding):
    from anvikshiki_v4.engine_v4 import AnvikshikiEngineV4
    engine = AnvikshikiEngineV4(knowledge_store=load_knowledge_store(KB),
                                grounding_pipeline=_Grounding(grounding))
    engine.synthesizer = lambda **kw: types.SimpleNamespace(
        response="r", sources_cited=[])
    return engine


def test_a_full_query_reports_every_stage_in_order():
    heard = []
    engine = _engine(GroundingResult(
        predicates=["organizational_growth(acme)"], confidence=1.0))
    with reporting(heard.append):
        engine.forward_with_coverage("q")
    assert heard == list(STAGES)


def test_a_clarification_reports_only_grounding():
    heard = []
    engine = _engine(GroundingResult(confidence=0.2, clarification_needed=True,
                                     warnings=["unclear"]))
    with reporting(heard.append):
        engine.forward_with_coverage("q")
    assert heard == ["grounding"]


# ── the stream sends them while the engine runs ──────────────────────────────

GROUNDING_SECONDS = 0.3


class _SlowEngine:
    """Grounding takes GROUNDING_SECONDS; the rest are quick."""

    def __init__(self):
        self.finished = threading.Event()

    def forward_with_coverage(self, query, interpreted_intent="", mode=None):
        try:
            time.sleep(GROUNDING_SECONDS)
            stage_finished("grounding")
            for stage in STAGES[1:]:
                time.sleep(0.02)
                stage_finished(stage)
            time.sleep(0.2)  # after synthesis: building the answer
            return dspy.Prediction(response="r", sources=[], uncertainty={},
                                   provenance={}, violations=[],
                                   grounding_confidence=1.0, extension_size=0,
                                   coverage=None, augmentation=None,
                                   contestation=None, arguments={}, attacks=[],
                                   labels={})
        finally:
            self.finished.set()


@pytest.fixture
def received(monkeypatch):
    import backend.engine_state as es
    import backend.main as main

    engine = _SlowEngine()
    monkeypatch.setattr(es, "ensure_lm", lambda: None)
    monkeypatch.setattr(es.state, "engine", engine)
    monkeypatch.setattr(es.state, "loaded", True)

    events = []  # (event name, data line, engine finished when it arrived)

    async def receive():
        await asyncio.sleep(3600)  # a client that stays says nothing

    async def send(message):
        if message["type"] != "http.response.body":
            return
        for block in message.get("body", b"").decode().split("\n\n"):
            lines = dict(l.split(": ", 1) for l in block.splitlines() if ": " in l)
            if "event" in lines:
                events.append((lines["event"], lines.get("data"),
                               engine.finished.is_set()))

    path = "/api/query/stream"
    query = urlencode({"query": "q", "mode": "minimal"})
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1", "method": "GET", "scheme": "http",
        "path": path, "raw_path": path.encode(), "query_string": query.encode(),
        "root_path": "", "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8000),
        "headers": [(b"host", b"localhost")],
    }
    asyncio.run(main.app(scope, receive, send))
    return events


def test_every_progress_event_arrives_before_the_engine_returns(received):
    import json
    progress = [(json.loads(d), done) for name, d, done in received
                if name == "progress"]
    assert [p["stage"] for p, _ in progress] == [f"stage:{s}" for s in STAGES]
    assert not any(done for _, done in progress), "sent only after the engine returned"
    # The data events still come, after it returns.
    data_events = [name for name, _, done in received if name.startswith("stage:")]
    assert data_events == [f"stage:{s}" for s in STAGES]
    assert received[-1][0] == "complete"


def test_each_duration_is_the_stages_own(received):
    import json
    ms = {json.loads(d)["stage"]: json.loads(d)["duration_ms"]
          for name, d, _ in received if name == "progress"}
    assert ms["stage:grounding"] >= GROUNDING_SECONDS * 1000 * 0.9
    for stage in STAGES[1:]:
        assert ms[f"stage:{stage}"] < GROUNDING_SECONDS * 1000 / 2, (stage, ms)
