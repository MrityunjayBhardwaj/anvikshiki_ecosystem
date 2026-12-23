"""Stage D keeps only the cited source ids the reference bank holds (#298).

The model is asked for "Source IDs from the reference bank", and whatever it
returned was copied into the proposed rule, then into the knowledge base on
approval, then into the rule's provenance, which answers display as its
sources. A misspelled or invented id looked exactly like a real citation.

Now ids the bank does not hold are kept out of `sources` and listed on the
proposal as `unknown_sources`, which the review card prints.

These run the real Stage D sub-rule path with the model stubbed.
"""

from anvikshiki_v4.extraction_hitl import (
    HITLReviewer,
    _vyapti_to_yaml_dict,
    render_vyapti_diff,
)
from anvikshiki_v4.extraction_schema import (
    ExtractionConfig,
    PredicateNode,
    PredicateRelation,
    ProposedVyapti,
    StageAOutput,
    StageBOutput,
    StageCOutput,
)
from anvikshiki_v4.predicate_extraction import StageDConstructor
from anvikshiki_v4.schema import DomainType, KnowledgeStore

BANK = {"src_christensen_1997": {"title": "The Innovator's Dilemma"},
        "src_porter_1980": {"title": "Competitive Strategy"}}


def _stage_d(cited):
    ks = KnowledgeStore(domain_type=DomainType.CRAFT, reference_bank=BANK)
    stage_d = StageDConstructor(ks, ExtractionConfig())
    stage_d.constructor = lambda **kw: type("Result", (), {
        "name": "Churn erodes unit economics",
        "statement": "Rising churn pushes unit economics negative.",
        "scope_conditions": [], "scope_exclusions": [],
        "sources": list(cited),
    })()
    out = stage_d(
        stage_a=StageAOutput(candidates=[], chapter_id="ch02"),
        stage_b=StageBOutput(nodes={
            "churn_rising": PredicateNode(
                predicate="churn_rising", description="a decomposed predicate",
                parent="unit_economics_negative",
                relation_to_parent=PredicateRelation.COMPOSES, depth=1,
            )
        }),
        stage_c=StageCOutput(vocabulary=["churn_rising"]),
        guide_text={"ch02": "chapter text"},
    )
    (rule,) = out.new_vyaptis
    return ks, rule


def test_a_held_id_is_kept_as_a_source():
    """Must-keep."""
    _, rule = _stage_d(["src_christensen_1997"])
    assert rule.sources == ["src_christensen_1997"]
    assert rule.unknown_sources == []


def test_a_misspelled_or_invented_id_is_flagged_not_cited():
    """Must-flag: the two cases the issue names."""
    _, rule = _stage_d(["src_christensen_1997", "src_christensen_1979",
                        "src_porter_1985"])
    assert rule.sources == ["src_christensen_1997"]
    assert rule.unknown_sources == ["src_christensen_1979", "src_porter_1985"]


def test_whitespace_blanks_and_repeats_are_tidied_not_flagged():
    _, rule = _stage_d([" src_porter_1980 ", "", "src_porter_1980"])
    assert rule.sources == ["src_porter_1980"]
    assert rule.unknown_sources == []


def test_an_unheld_id_never_reaches_the_knowledge_base():
    """Through the review step: approval copies `sources`, so the flagged id
    is not among the approved rule's sources."""
    ks, rule = _stage_d(["src_porter_1980", "src_porter_1985"])
    vyapti = HITLReviewer._proposed_to_vyapti(rule)
    assert vyapti.sources == ["src_porter_1980"]


def test_the_review_card_says_which_ids_the_bank_does_not_hold():
    _, rule = _stage_d(["src_porter_1985"])
    card = render_vyapti_diff(rule, 1, 1)
    # The warning line itself names the id; the YAML block above it lists
    # the field too, which is not the same as telling the reviewer.
    (warning,) = [ln for ln in card.splitlines() if "NOT IN" in ln]
    assert "src_porter_1985" in warning
    assert _vyapti_to_yaml_dict(rule)["unknown_sources"] == ["src_porter_1985"]


def test_the_card_says_so_when_every_id_is_held_or_none_was_checked():
    _, rule = _stage_d(["src_porter_1980"])
    assert "all in the reference bank" in render_vyapti_diff(rule, 1, 1)
    old = ProposedVyapti(id="V01")  # written before the check existed
    assert old.unknown_sources is None
    assert "NOT CHECKED" in render_vyapti_diff(old, 1, 1)
