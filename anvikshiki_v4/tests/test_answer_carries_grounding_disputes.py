"""The answer says what grounding disagreed on and what it renamed (#321).

#313 made grounding rename a rollout's lone subject to the majority's before
voting, and recorded each rename on `GroundingResult.subjects_aligned`. The
engine copied neither that nor `disputed` into its answer, so no client could
see that the vote was not simply what the model wrote. Now every answer path
carries both, and the stream's grounding stage shows them.
"""

import json
import types

import dspy
import pytest

from anvikshiki_v4.coverage import CoverageResult
from anvikshiki_v4.grounding import GroundingResult
from anvikshiki_v4.t2_compiler_v4 import load_knowledge_store

KB = "anvikshiki_v4/data/business_expert.yaml"
DISPUTED = ["commercial_enterprise(business)"]
ALIGNED = ["rollout 2: business -> startup"]


class _Grounding:
    def __init__(self, result):
        self.result = result

    def __call__(self, query, **kwargs):
        return self.result


def _engine(**grounding):
    from anvikshiki_v4.engine_v4 import AnvikshikiEngineV4
    result = GroundingResult(disputed=DISPUTED, subjects_aligned=ALIGNED, **grounding)
    engine = AnvikshikiEngineV4(knowledge_store=load_knowledge_store(KB),
                                grounding_pipeline=_Grounding(result))
    engine.synthesizer = lambda **kw: types.SimpleNamespace(
        response="r", sources_cited=[])
    return engine


def _assert_carried(pred):
    assert pred.disputed == DISPUTED
    assert pred.subjects_aligned == ALIGNED


def test_a_full_answer_carries_them():
    _assert_carried(_engine(predicates=["organizational_growth(startup)"],
                            confidence=0.8).forward_with_coverage("q"))


def test_a_clarification_carries_them():
    """The path where they matter most: a refusal says what was disputed."""
    _assert_carried(_engine(confidence=0.2, clarification_needed=True,
                            warnings=["unclear"]).forward_with_coverage("q"))


def test_a_decline_carries_them():
    engine = _engine(predicates=["weather(today)"], confidence=1.0)
    engine.coverage_analyzer = types.SimpleNamespace(
        analyze=lambda preds: CoverageResult(coverage_ratio=0.0, decision="DECLINE"))
    engine.augmentation_pipeline = lambda **kw: types.SimpleNamespace(
        augmented=False, reason="out of domain", framework_score=0.0,
        new_vyaptis=[], validation_warnings=[], merged_kb=None)
    pred = engine.forward_with_coverage("q")
    assert "outside my domain" in pred.response  # it really took that path
    _assert_carried(pred)


def test_nothing_renamed_is_sent_as_an_empty_list_not_left_out():
    from anvikshiki_v4.engine_v4 import AnvikshikiEngineV4
    engine = AnvikshikiEngineV4(
        knowledge_store=load_knowledge_store(KB),
        grounding_pipeline=_Grounding(GroundingResult(
            predicates=["organizational_growth(acme)"], confidence=1.0)))
    engine.synthesizer = lambda **kw: types.SimpleNamespace(response="r", sources_cited=[])
    pred = engine.forward_with_coverage("q")
    assert pred.disputed == [] and pred.subjects_aligned == []


# ── over the wire ────────────────────────────────────────────────────────────

def test_the_stream_shows_them_on_the_grounding_stage_and_the_answer(monkeypatch):
    from fastapi.testclient import TestClient
    import backend.engine_state as es
    import backend.main as main

    class _Stub:
        def forward_with_coverage(self, query, interpreted_intent="", mode=None):
            return dspy.Prediction(
                response="r", sources=[], uncertainty={}, provenance={},
                violations=[], grounding_confidence=0.8, extension_size=0,
                coverage=None, augmentation=None, contestation=None,
                arguments={}, attacks=[], labels={},
                disputed=DISPUTED, subjects_aligned=ALIGNED)

    monkeypatch.setattr(es, "ensure_lm", lambda: None)
    monkeypatch.setattr(es.state, "engine", _Stub())
    monkeypatch.setattr(es.state, "loaded", True)
    r = TestClient(main.app).get("/api/query/stream", params={"query": "q"})
    events = {}
    for block in r.text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events[lines["event"]] = json.loads(lines["data"])
    for where in (events["stage:grounding"], events["complete"]):
        assert where["disputed"] == DISPUTED
        assert where["subjects_aligned"] == ALIGNED
