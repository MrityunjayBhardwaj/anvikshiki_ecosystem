"""Stage D checks a rule's scope names as it checks its other names (#331).

Stage D copied the model's `scope_conditions` and `scope_exclusions` onto each
proposed rule as written, and the HITL path carried them into the knowledge
base. They are predicate names: the scope advisory matches them against
established facts, and the grounder and coverage read them as vocabulary.
`Early Stage` could never be established. Augmentation had the same gap (#324).

Now each is normalised, and an unusable one refuses the rule, counted on the
stage's output: dropping just the condition, or an exclusion, would widen what
the rule claims to cover.

These run the real Stage D sub-rule path with the model stubbed.
"""

from anvikshiki_v4.extraction_schema import (
    ExtractionConfig,
    PredicateNode,
    PredicateRelation,
    StageAOutput,
    StageBOutput,
    StageCOutput,
    StageDOutput,
)
from anvikshiki_v4.predicate_extraction import StageDConstructor
from anvikshiki_v4.schema import DomainType, KnowledgeStore


def _stage_d(conditions, exclusions=()):
    ks = KnowledgeStore(domain_type=DomainType.CRAFT, reference_bank={})
    stage_d = StageDConstructor(ks, ExtractionConfig())
    stage_d.constructor = lambda **kw: type("Result", (), {
        "name": "Churn erodes unit economics",
        "statement": "Rising churn pushes unit economics negative.",
        "scope_conditions": list(conditions),
        "scope_exclusions": list(exclusions),
        "sources": [],
    })()
    return stage_d(
        stage_a=StageAOutput(candidates=[], chapter_id="ch02"),
        stage_b=StageBOutput(nodes={
            "churn_rising": PredicateNode(
                predicate="churn_rising",
                description="a decomposed predicate",
                parent="unit_economics_negative",
                relation_to_parent=PredicateRelation.COMPOSES,
                depth=1,
            )
        }),
        stage_c=StageCOutput(vocabulary=["churn_rising"]),
        guide_text={"ch02": "chapter text"},
    )


def test_scope_names_are_stored_as_predicate_names():
    """Observed before the fix: `Early Stage` was stored as written."""
    out = _stage_d(["Early Stage", "subscription_business"],
                   ["Regulated Market"])
    (rule,) = out.new_vyaptis
    assert rule.scope_conditions == ["early_stage", "subscription_business"]
    assert rule.scope_exclusions == ["regulated_market"]
    assert out.unusable_name_count == 0 and out.unusable_names == []


def test_an_unusable_scope_condition_refuses_the_rule_and_is_counted():
    out = _stage_d(["early_stage", "1st_round"])
    assert out.new_vyaptis == [] and out.refinement_vyaptis == []
    assert out.unusable_name_count == 1
    assert out.unusable_names == ["V01 scope condition: '1st_round'"]


def test_an_unusable_scope_exclusion_refuses_the_rule_too():
    """Dropping an exclusion would widen the rule just as dropping a
    condition would."""
    out = _stage_d(["early_stage"], ["!!!"])
    assert out.new_vyaptis == []
    assert out.unusable_names == ["V01 scope exclusion: '!!!'"]


def test_blank_scope_entries_are_ignored_not_refused():
    out = _stage_d(["", "  "], [" "])
    (rule,) = out.new_vyaptis
    assert rule.scope_conditions == [] and rule.scope_exclusions == []
    assert out.unusable_name_count == 0


def test_a_record_written_before_the_count_reads_as_not_measured():
    assert StageDOutput().unusable_name_count is None
