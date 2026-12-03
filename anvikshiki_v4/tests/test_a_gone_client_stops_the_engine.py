"""A client that leaves stops the engine's model calls (#316).

A closed tab left its query running: the engine ran in a worker thread nobody
could stop, and with the provider failing one abandoned question kept calling
it for over ten minutes. Now a query carries a cancellation flag, both query
endpoints set it when their client goes, and every model call checks it
before it starts.

The endpoint tests drive the real ASGI app with a hand-written client that
leaves mid-query, so what is checked is the server's own disconnect handling,
not a test client's idea of it. The engine is a stub whose "model calls" go
through a real `CancellableLM` with the network call replaced.
"""

import asyncio
import json
import threading
import time
from urllib.parse import urlencode

import dspy
import pytest

from anvikshiki_v4.cancellation import (
    CancellableLM,
    QueryCancelled,
    cancellable,
    raise_if_cancelled,
)
from anvikshiki_v4.lm_config import PROVIDERS, build_lm
from anvikshiki_v4.reasoning_lm import ReasoningLM

CALLS = 40          # model calls the stub engine makes if nobody stops it
CALL_SECONDS = 0.02


@pytest.fixture
def network(monkeypatch):
    """Replace the network call under every LM; count what reaches it."""
    reached = []

    def fake_forward(self, prompt=None, messages=None, **kwargs):
        reached.append(prompt)
        time.sleep(CALL_SECONDS)
        return "ok"

    monkeypatch.setattr(dspy.LM, "forward", fake_forward)
    return reached


# ── the check on the LM ──────────────────────────────────────────────────────

@pytest.mark.parametrize("cls", [CancellableLM, ReasoningLM])
def test_a_model_call_refuses_to_start_once_its_query_is_cancelled(network, cls):
    lm = cls("openai/stub")
    flag = threading.Event()
    with cancellable(flag):
        lm.forward(prompt="before")
        flag.set()
        with pytest.raises(QueryCancelled):
            lm.forward(prompt="after")
    assert network == ["before"]


def test_outside_a_cancellable_query_nothing_is_checked(network):
    """The control: scripts and tests that never set a flag call as before."""
    CancellableLM("openai/stub").forward(prompt="p")
    raise_if_cancelled()
    assert network == ["p"]


def test_a_copied_lm_still_checks(network):
    """`dspy.Refine` runs each rollout on `lm.copy(...)`; the copy must check too."""
    copy = ReasoningLM("openai/stub").copy(rollout_id=1, temperature=0.7)
    assert isinstance(copy, CancellableLM)
    flag = threading.Event()
    flag.set()
    with cancellable(flag), pytest.raises(QueryCancelled):
        copy.forward(prompt="p")
    assert network == []


@pytest.mark.parametrize("provider", [p.name for p in PROVIDERS])
def test_every_provider_builds_an_lm_that_checks(monkeypatch, provider):
    p = next(p for p in PROVIDERS if p.name == provider)
    monkeypatch.setenv(p.env_key, "test-key-not-real")
    lm, _, _ = build_lm(provider)
    assert isinstance(lm, CancellableLM), type(lm)


def test_one_querys_flag_does_not_reach_another(network):
    """The flag is per request: two queries in flight at once, one cancelled."""
    lm = CancellableLM("openai/stub")
    gone, staying = threading.Event(), threading.Event()
    gone.set()

    async def query(flag):
        with cancellable(flag):
            return await asyncio.to_thread(lm.forward, prompt=str(id(flag)))

    async def both():
        return await asyncio.gather(query(gone), query(staying),
                                    return_exceptions=True)

    first, second = asyncio.run(both())
    assert isinstance(first, QueryCancelled)
    assert second == "ok"


# ── through the endpoints ────────────────────────────────────────────────────

class _Engine:
    """Makes CALLS model calls through a real CancellableLM."""

    def __init__(self):
        self.started = threading.Event()
        self.finished = threading.Event()
        self.outcome = None

    def forward_with_coverage(self, query, interpreted_intent="", mode=None):
        lm = CancellableLM("openai/stub")
        self.started.set()
        try:
            for i in range(CALLS):
                lm.forward(prompt=f"call {i}")
            self.outcome = "completed"
            return dspy.Prediction(response="r", sources=[], uncertainty={},
                                   provenance={}, violations=[],
                                   grounding_confidence=1.0, extension_size=0,
                                   coverage=None, augmentation=None,
                                   contestation=None, arguments={}, attacks=[],
                                   labels={})
        except QueryCancelled:
            self.outcome = "cancelled"
            raise
        finally:
            self.finished.set()


@pytest.fixture
def app(monkeypatch, network):
    import backend.engine_state as es
    import backend.main as main

    engine = _Engine()
    monkeypatch.setattr(es, "ensure_lm", lambda: None)
    monkeypatch.setattr(es.state, "engine", engine)
    monkeypatch.setattr(es.state, "loaded", True)
    monkeypatch.setattr(main, "DISCONNECT_POLL_SECONDS", 0.05)
    return main.app, engine


def _drive(asgi_app, method, path, body=b"", leave=True):
    """One request from a client that leaves once the engine has started
    (leave=True) or stays to the end. Returns the response status and body.

    `spec_version` is what uvicorn reports for every request; Starlette
    decides from it whether to watch for a disconnect while streaming.
    """
    engine_started = asgi_app.state_engine.started
    sent = {"status": None, "body": b""}
    asked = 0

    async def receive():
        nonlocal asked
        asked += 1
        if asked == 1:
            return {"type": "http.request", "body": body, "more_body": False}
        if leave:
            await asyncio.to_thread(engine_started.wait, 5)
            return {"type": "http.disconnect"}
        await asyncio.sleep(3600)  # a client that stays never says anything

    async def send(message):
        if message["type"] == "http.response.start":
            sent["status"] = message["status"]
        elif message["type"] == "http.response.body":
            sent["body"] += message.get("body", b"")

    path, _, query = path.partition("?")
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1", "method": method, "scheme": "http",
        "path": path, "raw_path": path.encode(), "query_string": query.encode(),
        "root_path": "", "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8000),
        "headers": [(b"host", b"localhost"), (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode())],
    }
    asyncio.run(asgi_app(scope, receive, send))
    return sent


@pytest.fixture
def drive(app):
    asgi_app, engine = app
    asgi_app.state_engine = engine

    def run(method, leave):
        if method == "stream":
            path = "/api/query/stream?" + urlencode({"query": "q", "mode": "minimal"})
            sent = _drive(asgi_app, "GET", path, leave=leave)
        else:
            body = json.dumps({"query": "q", "mode": "minimal"}).encode()
            sent = _drive(asgi_app, "POST", "/api/query", body=body, leave=leave)
        assert engine.finished.wait(10), "the engine never stopped"
        return sent

    return run, engine


@pytest.mark.parametrize("method", ["stream", "sync"])
def test_a_client_that_leaves_stops_the_model_calls(drive, network, method):
    run, engine = drive
    run(method, leave=True)
    assert engine.outcome == "cancelled"
    assert 1 <= len(network) < CALLS / 2, len(network)


@pytest.mark.parametrize("method", ["stream", "sync"])
def test_a_client_that_stays_gets_every_call_and_the_answer(drive, network, method):
    """The control: the same engine, nobody leaves, so nothing is cancelled."""
    run, engine = drive
    sent = run(method, leave=False)
    assert engine.outcome == "completed"
    assert len(network) == CALLS
    assert sent["status"] == 200
    if method == "stream":
        assert b"event: complete" in sent["body"]
    else:
        assert json.loads(sent["body"])["response"] == "r"
