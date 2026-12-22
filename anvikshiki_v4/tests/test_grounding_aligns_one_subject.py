"""One rollout naming the subject with another word no longer refuses a
unanimous reading (#313).

Live, kie gemini-3-pro, business_expert, full mode, 2026-11-23, on "Our
startup is growing fast, but each new customer costs more to acquire than
they ever pay us back. Is the business creating value?": four rollouts wrote
`startup`, one wrote `business`, for the same findings. Votes are keyed on the
normalised entity, which merges `firm` and `the_firm` but not two words, so
the odd rollout's three predicates each got one vote:

    consensus 2, disputed 4 -> confidence 0.33 -> "requesting clarification"

Now, when no member names two subjects and a majority names one, a member
with a different single subject is renamed to it before the vote. A question
about two companies still keeps them apart.
"""

import types

from anvikshiki_v4.grounding import GroundingPipeline, _align_subjects, _consensus
from anvikshiki_v4.t2_compiler_v4 import load_knowledge_store

KB_PATH = "anvikshiki_v4/data/business_expert.yaml"

# The five rollouts from the live trace, verbatim.
LIVE = [
    {"commercial_enterprise(startup)", "not_positive_unit_economics(startup)",
     "organizational_growth(startup)"},
    {"not_positive_unit_economics(startup)", "organizational_growth(startup)"},
    {"commercial_enterprise(business)", "not_positive_unit_economics(business)",
     "organizational_growth(business)"},
    {"commercial_enterprise(startup)", "not_positive_unit_economics(startup)",
     "organizational_growth(startup)"},
    {"not_positive_unit_economics(startup)", "organizational_growth(startup)"},
]
NO_ASKS = [None] * 5


class _Members:
    """Each ensemble member returns its own predicates and asks."""

    def __init__(self, preds, asks):
        self.preds, self.asks, self.calls = list(preds), list(asks), 0

    def __call__(self, **kwargs):
        i = self.calls
        self.calls += 1
        return types.SimpleNamespace(predicates=sorted(self.preds[i]),
                                     relevant_vyaptis=[], asks=self.asks[i] or "")


def _ground(preds, asks=NO_ASKS):
    gp = GroundingPipeline.__new__(GroundingPipeline)
    gp.ks = load_knowledge_store(KB_PATH)
    gp.grounder = _Members(preds, asks)
    gp.engine = None
    return gp._forward_ensemble("q", "snippet", n=len(preds), use_solver=False)


# ── the live trace ───────────────────────────────────────────────────────────

def test_the_live_refusal_was_a_vote_on_spellings():
    """The counterfactual: counted on what was written, it is the 0.33."""
    consensus, disputed = _consensus(LIVE)
    assert (len(consensus), len(disputed)) == (2, 4)


def test_the_live_reading_now_answers():
    result = _ground(LIVE)
    assert not result.clarification_needed
    assert result.confidence == 1.0
    assert result.predicates == ["commercial_enterprise(startup)",
                                 "not_positive_unit_economics(startup)",
                                 "organizational_growth(startup)"]
    assert result.disputed == []
    assert result.subjects_aligned == ["rollout 2: business -> startup"]


def test_a_renamed_members_target_is_renamed_with_it():
    """`asks` is voted on the same key. Two members asking about `startup`
    and one about `business` is a majority of three only once aligned."""
    asks = ["value_creation(startup)", None, "value_creation(business)",
            "value_creation(startup)", None]
    result = _ground(LIVE, asks)
    assert result.asks == "value_creation(startup)"


def test_nothing_renamed_is_reported_as_nothing():
    result = _ground([LIVE[0]] * 5)
    assert result.subjects_aligned == []
    assert result.confidence == 1.0


# ── when nothing may be renamed ──────────────────────────────────────────────

TWO_COMPANIES = {"organizational_growth(acme)", "not_positive_unit_economics(globex)"}


def test_a_question_about_two_companies_keeps_them_apart():
    result = _ground([TWO_COMPANIES] * 5)
    assert result.subjects_aligned == []
    assert sorted(result.predicates) == sorted(TWO_COMPANIES)


def test_one_member_naming_two_subjects_stops_all_renaming():
    """That member may be reading two companies, so the odd one-subject
    member is not renamed either: its votes stay its own."""
    sets = [{"organizational_growth(acme)"}] * 3 + [
        {"organizational_growth(globex)"}, TWO_COMPANIES]
    new_sets, _, aligned = _align_subjects(sets, [None] * 5)
    assert aligned == [] and new_sets == sets


def test_a_named_target_counts_as_a_subject():
    """A member whose predicates say `acme` but whose `asks` says `globex`
    names two subjects."""
    sets = [{"organizational_growth(acme)"}] * 4 + [{"organizational_growth(globex)"}]
    asks = [None] * 3 + ["value_creation(globex)", None]
    _, _, aligned = _align_subjects(sets, asks)
    assert aligned == []


def test_without_a_majority_there_is_nothing_to_align_to():
    sets = [{"organizational_growth(startup)"}] * 2 + [
        {"organizational_growth(business)"}] * 2 + [set()]
    new_sets, _, aligned = _align_subjects(sets, [None] * 5)
    assert aligned == [] and new_sets == sets


def test_bare_predicates_and_empty_members_are_left_alone():
    sets = [{"organizational_growth(startup)"}] * 3 + [
        {"organizational_growth"}, set()]
    new_sets, _, aligned = _align_subjects(sets, [None] * 5)
    assert aligned == [] and new_sets == sets


def test_a_member_with_findings_the_majority_lacks_is_not_renamed():
    """"Acme acquired Globex": one rollout reads only Globex, with a finding
    nobody else made. It may be the one that noticed a second company, so its
    facts stay Globex's rather than becoming Acme's."""
    sets = [{"organizational_growth(acme)"}] * 4 + [
        {"not_positive_unit_economics(globex)"}]
    new_sets, _, aligned = _align_subjects(sets, [None] * 5)
    assert aligned == [] and new_sets == sets


def test_a_member_with_a_subset_of_the_majoritys_findings_is_renamed():
    """The control for the one above: same shape, findings the majority made."""
    sets = [{"organizational_growth(acme)", "commercial_enterprise(acme)"}] * 4 + [
        {"organizational_growth(globex)"}]
    _, _, aligned = _align_subjects(sets, [None] * 5)
    assert aligned == ["rollout 4: globex -> acme"]


def test_the_majority_spelling_is_the_one_written():
    """Normalised forms decide who agrees; the written form is what is kept."""
    sets = [{"organizational_growth(the_startup)"}] * 3 + [
        {"organizational_growth(startup)"}, {"organizational_growth(business)"}]
    new_sets, _, aligned = _align_subjects(sets, [None] * 5)
    assert aligned == ["rollout 4: business -> the_startup"]
    assert new_sets[4] == {"organizational_growth(the_startup)"}
    assert new_sets[3] == {"organizational_growth(startup)"}  # agrees already
