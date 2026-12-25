# tests/test_near_misses_are_ranked_by_nearness.py
"""The recall half of the decision sheet offers the NEAREST candidates.

Under match_on='name' a gold sharing no token with any candidate tied every
candidate at 0.0, and the name tie-break then offered the alphabetically first
three — for six of eleven ch02 golds, the same three pairs. Those are the golds
whose true match, if there is one, is named differently, so the rows that could
show token overlap is insufficient were exactly the rows never offered.

The fix orders ties by the signal the mode does not use. These tests pin that
it reorders rows and never touches a verdict.
"""

import yaml

from anvikshiki_v4.instrument_validation import (
    MatcherParams,
    build_decision_sheet,
    golds_offered_by_spelling,
    read_decision_sheet,
)

GOLD = {"high_retention_rate"}
GOLD_DESCRIPTIONS = {
    "high_retention_rate": "Customers keep paying month after month without leaving",
}
# Three decoys sort ahead of the true match by name and share no token with the
# gold; the true match shares no name token but its description is close —
# below the matcher threshold, so it stays a near miss in every mode.
CANDIDATES = [
    ("aaa_pricing_power", "The firm can raise prices freely"),
    ("bbb_burn_speed", "Cash spent each quarter"),
    ("ccc_moat", "Competitors cannot copy the product"),
    ("customers_stay_subscribed", "Customers rarely cancel and keep paying"),
]


def _near(mode, gold=GOLD, descriptions=GOLD_DESCRIPTIONS, candidates=CANDIDATES):
    sheet = build_decision_sheet(
        gold, descriptions, candidates, MatcherParams(match_on=mode),
    )
    return [d for d in sheet if d.kind == "near_miss"]


def test_a_differently_named_match_is_offered_first_under_name():
    rows = _near("name")
    assert [d.candidate for d in rows][0] == "customers_stay_subscribed", (
        "with every name tied at 0.0 the offered pairs must follow the "
        "descriptions, not the alphabet"
    )
    assert "ccc_moat" not in [d.candidate for d in rows]


def test_the_verdict_and_score_stay_name_mode():
    """Ordering moves; what the row claims does not."""
    top = _near("name")[0]
    assert top.matcher_says_match is False
    assert top.score == 0.0, "score is the name-mode score, never the tie-break"
    assert top.tie_break_score and top.tie_break_score > 0.3


def test_equal_name_scores_are_ordered_by_description():
    gold = {"unit_economics_death_spiral"}
    descriptions = {"unit_economics_death_spiral": "Each sale loses money and growth deepens the loss"}
    candidates = [
        ("negative_unit_economics", "Revenue per unit sits below cost"),
        ("unit_economics_negative", "Unrelated wording entirely"),
        ("weak_unit_economics", "Each sale loses money and growth deepens it"),
    ]
    rows = _near("name", gold, descriptions, candidates)
    assert len({d.score for d in rows}) == 1, "fixture must tie on name"
    assert rows[0].candidate == "weak_unit_economics"


def test_description_mode_breaks_ties_on_names():
    gold = {"ltv_exceeds_cac"}
    descriptions = {"ltv_exceeds_cac": "lifetime value beats acquisition cost"}
    candidates = [("aaa_unrelated", ""), ("ltv_above_cac", ""), ("bbb_unrelated", "")]
    rows = _near("description", gold, descriptions, candidates)
    assert rows[0].candidate == "ltv_above_cac"
    assert rows[0].score == 0.0 and rows[0].tie_break_score > 0


def test_either_records_no_tie_break():
    """Its score already uses both signals; a second key would double-count."""
    rows = _near("either")
    assert rows and all(d.tie_break_score is None for d in rows)
    assert rows[0].candidate == "customers_stay_subscribed"


def test_spelling_chosen_golds_are_named_and_ranked_ones_are_not():
    assert golds_offered_by_spelling(_near("name")) == []
    blind = [(name, "") for name, _ in CANDIDATES]
    rows = _near("name", candidates=blind)
    assert golds_offered_by_spelling(rows) == ["high_retention_rate"], (
        "with nothing shared on either signal the rows ARE alphabetical, "
        "and the sheet must say so"
    )
    assert [d.candidate for d in rows] == ["aaa_pricing_power", "bbb_burn_speed", "ccc_moat"]


def test_a_sheet_written_before_the_field_still_loads(tmp_path):
    path = tmp_path / "old.yaml"
    path.write_text(yaml.safe_dump({"decisions": [{
        "gold": "g", "candidate": "c", "matcher_says_match": False,
        "score": 0.0, "kind": "near_miss",
    }]}))
    (row,) = read_decision_sheet(path).decisions
    assert row.tie_break_score is None


def test_the_tie_break_never_outranks_the_mode_score():
    """Descriptions only order candidates the name score cannot separate."""
    gold = {"imagined_economies_of_scale"}
    descriptions = {"imagined_economies_of_scale": "Unit cost is assumed to fall with volume"}
    candidates = [
        ("diseconomies_of_scale", "Something unrelated"),
        ("marginal_cost_decreasing", "Unit cost is assumed to fall as volume grows"),
    ]
    rows = _near("name", gold, descriptions, candidates)
    assert [d.candidate for d in rows] == ["diseconomies_of_scale", "marginal_cost_decreasing"]
    assert rows[0].score > rows[1].score and rows[0].tie_break_score < rows[1].tie_break_score
