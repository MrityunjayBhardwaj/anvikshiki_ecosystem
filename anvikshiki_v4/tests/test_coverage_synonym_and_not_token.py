"""Coverage: a synonym gets the same two-way lookup as the name it stands for,
and `not` is never a shared word (#308).

No shipped knowledge base has a synonym table, so both cases need a fixture.
"""

from anvikshiki_v4.coverage import SemanticCoverageAnalyzer
from anvikshiki_v4.schema import (
    CausalStatus,
    Confidence,
    DomainType,
    EpistemicStatus,
    KnowledgeStore,
    Vyapti,
)


def _vyapti(vid, antecedents, consequent):
    return Vyapti(
        id=vid, name=vid, statement=f"{antecedents} implies {consequent}",
        causal_status=CausalStatus.EMPIRICAL,
        confidence=Confidence(existence=0.9, formulation=0.9,
                              evidence="theoretical"),
        epistemic_status=EpistemicStatus.ESTABLISHED,
        antecedents=antecedents, consequent=consequent,
    )


def _analyzer(consequent, synonyms=None):
    ks = KnowledgeStore(
        domain_type=DomainType.CRAFT,
        vyaptis={"V11": _vyapti("V11", ["organizational_growth"], consequent)},
        synonym_table=synonyms or {},
    )
    return SemanticCoverageAnalyzer(ks)


SYN = {"customer_value_generation": "value_creation"}


# ── 1. A synonym reaches the contrary of its canonical name ──

def test_a_synonym_for_a_concluded_negation_is_covered():
    """The filed case. Before: DECLINE, no match, no rules, while the
    canonical name it stands for matched with `negated_exact`.

    PARTIAL, not FULL, and that part is not this fix: grounded facts reach the
    rules as written, never rewritten to their canonical name, so the synonym
    itself is inert — no rule takes or concludes `customer_value_generation`.
    Coverage reports exactly that, the same as for any synonym match."""
    a = _analyzer("not_value_creation", SYN)
    result = a.analyze(["customer_value_generation"])
    assert result.decision == "PARTIAL"
    assert result.matched_predicates == ["customer_value_generation"]
    assert result.inert_predicates == ["customer_value_generation"]
    assert result.match_details == {
        "customer_value_generation": "negated_synonym"}
    assert result.relevant_vyaptis == ["V11"]
    # and it is treated the same as the name it stands for
    assert (a.analyze(["value_creation"]).relevant_vyaptis
            == result.relevant_vyaptis)


def test_a_negated_synonym_on_a_negation_only_base_keeps_its_polarity():
    """`not_customer_value_generation` → `not_value_creation`: same polarity,
    so the label is a plain `synonym`."""
    a = _analyzer("not_value_creation", SYN)
    result = a.analyze(["not_customer_value_generation"])
    assert result.match_details == {"not_customer_value_generation": "synonym"}
    assert result.relevant_vyaptis == ["V11"]


def test_a_synonym_still_prefers_its_canonical_name_as_written():
    a = _analyzer("value_creation", SYN)
    result = a.analyze(["customer_value_generation"])
    assert result.match_details == {"customer_value_generation": "synonym"}


def test_a_synonym_whose_canonical_is_unknown_in_both_forms_declines():
    a = _analyzer("market_share", SYN)
    result = a.analyze(["customer_value_generation"])
    assert result.decision == "DECLINE"
    assert result.matched_predicates == []


# ── 2. `not` is not a shared word ────────────────────────────

def test_the_negation_prefix_is_not_a_shared_word():
    """The filed case. With no synonyms, `not_customer_value_generation`
    scored exactly 0.4 against `not_value_creation`: two shared words of five,
    one of them `not`. On affirmative words it is one of four."""
    a = _analyzer("not_value_creation")
    assert a._find_closest_predicate("not_customer_value_generation") == (
        "not_value_creation", 0.25)
    result = a.analyze(["not_customer_value_generation"])
    assert result.decision == "DECLINE"


def test_a_real_negated_near_match_still_matches():
    """Must-match control: two shared words of three, without counting `not`."""
    a = _analyzer("not_value_creation")
    result = a.analyze(["not_value_creation_rate"])
    assert result.match_details == {"not_value_creation_rate": "token"}
    assert result.relevant_vyaptis == ["V11"]
