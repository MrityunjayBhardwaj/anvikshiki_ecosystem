"""Approving a proposal whose id is taken refuses it, never replaces (#340).

`apply_decisions` assigned `approved.vyaptis[proposal.id]` unchecked. Stage D
numbers past the base's highest id, so a fresh run was safe, but a proposals
file reviewed after the base grew was not. Observed before the fix: a
proposal `V01` reviewed against the business base replaced the hand-authored
"The Value Equation" with no warning.
"""

import io
import sys

import pytest

from anvikshiki_v4.extraction_hitl import HITLReviewer
from anvikshiki_v4.extraction_schema import (
    ProposedVyapti,
    ReviewDecision,
    StageDOutput,
    ValidationResult,
)
from anvikshiki_v4.t2_compiler_v4 import load_knowledge_store


@pytest.fixture
def base():
    return load_knowledge_store("anvikshiki_v4/data/business_expert.yaml")


def _proposal(vid):
    return ProposedVyapti(
        id=vid, name=f"Proposed {vid}", statement="A proposed rule.",
        antecedents=["churn_rising"], consequent="unit_economics_negative",
    )


def _reviewer(base, *proposals):
    return HITLReviewer(base, base, StageDOutput(new_vyaptis=list(proposals)),
                        ValidationResult())


@pytest.mark.parametrize("decision", [ReviewDecision.ACCEPT,
                                      ReviewDecision.MODIFY])
def test_a_taken_id_keeps_the_existing_rule(base, decision):
    """The filed case, under both decisions that approve."""
    held = base.vyaptis["V01"].model_dump()
    r = _reviewer(base, _proposal("V01"))
    approved = r.review_batch({"V01": decision})
    assert approved.vyaptis["V01"].model_dump() == held
    assert r.refused_id_taken == ["V01 (already 'The Value Equation')"]


def test_a_free_id_is_still_approved(base):
    """Must-approve control."""
    r = _reviewer(base, _proposal("V90"))
    approved = r.review_batch({"V90": ReviewDecision.ACCEPT})
    assert approved.vyaptis["V90"].name == "Proposed V90"
    assert r.refused_id_taken == []
    assert r.summary()["refused_id_taken"] == 0


def test_two_proposals_with_one_new_id_keep_the_first(base):
    first, second = _proposal("V90"), _proposal("V90")
    second.name = "Second V90"
    r = _reviewer(base, first, second)
    for item in r.review_items:
        item.decision = ReviewDecision.ACCEPT
    approved = r.apply_decisions()
    assert approved.vyaptis["V90"].name == "Proposed V90"
    assert r.refused_id_taken == ["V90 (already 'Proposed V90')"]


def test_the_summary_counts_a_refusal_once_and_the_parts_sum(base):
    r = _reviewer(base, _proposal("V01"), _proposal("V90"), _proposal("V91"))
    r.review_batch({"V01": ReviewDecision.ACCEPT, "V90": ReviewDecision.ACCEPT,
                    "V91": ReviewDecision.REJECT})
    summary = r.summary()
    assert summary == {"accepted": 1, "rejected": 1, "modified": 0,
                       "pending": 0, "refused_id_taken": 1}
    assert sum(summary.values()) == len(r.review_items)


def test_a_rejected_proposal_with_a_taken_id_is_not_a_refusal(base):
    r = _reviewer(base, _proposal("V01"))
    r.review_batch({"V01": ReviewDecision.REJECT})
    assert r.refused_id_taken == [] and r.summary()["rejected"] == 1


def test_the_interactive_card_warns_before_the_decision(base, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("a\n"))
    out = io.StringIO()
    r = _reviewer(base, _proposal("V01"))
    approved = r.review_interactive(output=out)
    text = out.getvalue()
    warning = text.index("WARNING: V01 is already in the base")
    assert warning < text.index("Decision:")
    assert "The Value Equation" in text
    assert approved.vyaptis["V01"].name == "The Value Equation"


def test_the_cli_names_the_refusal(tmp_path):
    """The real entry point: a proposals file holding V01, accepted."""
    import subprocess
    from pathlib import Path

    import yaml

    from anvikshiki_v4.extraction_hitl import export_proposed_yaml

    repo = Path(__file__).resolve().parents[2]
    proposed, approved = tmp_path / "p.yaml", tmp_path / "a.yaml"
    export_proposed_yaml(StageDOutput(new_vyaptis=[_proposal("V01")]),
                         str(proposed))
    run = subprocess.run(
        [sys.executable, "-m", "anvikshiki_v4.extraction_hitl",
         "--kb", "anvikshiki_v4/data/business_expert.yaml",
         "--proposed", str(proposed), "--output", str(approved)],
        input="a\n", capture_output=True, text=True, cwd=repo, timeout=120,
    )
    assert run.returncode == 0, run.stderr[-2000:]
    assert ("Refused, id already in the base: V01 (already 'The Value "
            "Equation')") in run.stdout
    assert "'refused_id_taken': 1" in run.stdout
    kb = yaml.safe_load(approved.read_text())
    assert kb["vyaptis"]["V01"]["name"] == "The Value Equation"
