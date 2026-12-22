"""
Five-layer grounding defense for the Ānvīkṣikī Engine.

Translates natural language queries into verified Datalog predicates.

Layers:
  1. Ontology-constrained prompt (always on, zero cost)
  2. Grammar-constrained decoding (at serving level — transparent to DSPy)
  3. Ensemble consensus N=5 (always on, 5x grounding cost)
  4. Round-trip verification (conditional: ensemble agreement < 0.9)
  5. Solver-feedback refinement (conditional: Datalog validation errors)

DSPy 3.x: Uses dspy.ChainOfThought with typed signatures.
           dspy.Assert/Suggest are deprecated — constraints are structural.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import NamedTuple, Optional

import dspy
from pydantic import BaseModel, Field


class GroundingMode(str, Enum):
    """Configurable grounding rigor."""
    MINIMAL = "minimal"   # 1 call: Layer 1 + single GroundQuery (temp=0)
    PARTIAL = "partial"   # N=3 ensemble + round-trip (no solver)
    FULL = "full"         # N=5 ensemble + round-trip + solver feedback

from .advisories import Advisory, scope_exclusion_advisory
from .datalog_engine import DatalogEngine
from .predicate_contrariness import (
    entity_divergence,
    normalize_entity,
    predicate_entity,
    predicate_name,
    with_entity,
)
from .schema import KnowledgeStore


# ─── Result Model ────────────────────────────────────────────


class GroundingResult(BaseModel):
    """Output of the grounding pipeline."""

    predicates: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    disputed: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(
        default_factory=list,
        description=(
            "Human-readable text about this grounding. On the normal return "
            "paths it is exactly `[a.message for a in advisories]`, derived at "
            "the one place both are built so the two cannot drift. It is kept "
            "as its own field because the clarification paths legitimately put "
            "something else in it — a message about the grounding itself, "
            "which is not a finding about any rule and so is not an advisory."
        ),
    )
    advisories: list[Advisory] = Field(
        default_factory=list,
        description=(
            "Structured findings this boundary can make: scope exclusions the "
            "query asserts. Decay is not among them — it is a fact about the "
            "rules that fired, which only the framework knows."
        ),
    )
    relevant_vyaptis: list[str] = Field(
        default_factory=list,
        description=(
            "Rule ids the grounder itself named as relevant, by majority vote "
            "across the ensemble. Reported rather than acted on: it is a "
            "language model's guess made before any rule runs, and the two "
            "consumers that could want it both have something better — "
            "retrieval uses the coverage analyser's deterministic list, and "
            "the decay advisory uses the rules that actually fired. Carried "
            "on the result so it is visible in a trace instead of computed "
            "and dropped."
        ),
    )
    asks: Optional[str] = Field(
        default=None,
        description=(
            "For a yes/no question, the predicate whose truth answers it, "
            "e.g. `value_creation(business)` (#197). None for why/how/what "
            "questions, when the grounder named none, or when the ensemble "
            "did not agree on one. Never a supposition: the engine does not "
            "compile it as a question fact, or every yes/no question would "
            "answer itself."
        ),
    )
    asks_rejected: Optional[str] = Field(
        default=None,
        description=(
            "What the grounder named as `asks` when it was refused because "
            "no rule concludes that name. Kept apart from None so 'could "
            "not name one' never reads as 'not a yes/no question'."
        ),
    )
    subjects_aligned: list[str] = Field(
        default_factory=list,
        description=(
            "Ensemble members whose one subject was renamed to the majority's "
            "before voting, e.g. 'rollout 2: business -> startup' (#313). "
            "Empty when nothing was renamed, so the result always says "
            "whether the vote was counted on what the members wrote. The "
            "engine's answer does not carry it yet (#321)."
        ),
    )
    refinement_rounds: int = 0
    clarification_needed: bool = False


# ─── DSPy 3.x Signatures ────────────────────────────────────


class GroundQuery(dspy.Signature):
    """Translate a natural language query into structured predicates.
    Use ONLY predicates from the provided ontology snippet.
    Think step by step about which entities and relationships the query mentions."""

    query: str = dspy.InputField(desc="User's natural language question")
    ontology_snippet: str = dspy.InputField(
        desc="Valid predicates and rules — use ONLY these predicate names"
    )
    domain_type: str = dspy.InputField(desc="Domain classification")

    reasoning: str = dspy.OutputField(
        desc="Step-by-step: which predicates match the entities and relationships?"
    )
    predicates: list[str] = dspy.OutputField(
        desc="Structured predicates, e.g. ['concentrated_ownership(acme)', 'private_firm(acme)']"
    )
    relevant_vyaptis: list[str] = dspy.OutputField(
        desc="IDs of vyāptis relevant to this query, e.g. ['V01', 'V02']"
    )
    asks: str = dspy.OutputField(
        desc="For a yes/no question only: the ONE predicate whose truth "
             "answers it, with its entity, e.g. 'value_creation(business)'. "
             "Empty for why/how/what questions."
    )


class VerbalizePredicates(dspy.Signature):
    """Translate structured predicates back to natural language.
    This is used for round-trip verification of grounding accuracy."""

    predicates: list[str] = dspy.InputField(desc="Structured predicates to verbalize")
    ontology_snippet: str = dspy.InputField(desc="Predicate descriptions for context")

    verbalization: str = dspy.OutputField(
        desc="Natural language description of what these predicates assert"
    )


class CheckFaithfulness(dspy.Signature):
    """Check whether a round-trip translation preserves the original meaning.
    Compare the original query with the verbalized predicates."""

    original_query: str = dspy.InputField()
    verbalized_predicates: str = dspy.InputField()

    faithful: bool = dspy.OutputField(
        desc="Do the verbalized predicates capture the same meaning as the original query?"
    )
    discrepancies: list[str] = dspy.OutputField(
        desc="Specific meaning differences, if any"
    )


# ─── Layer 1: Ontology Snippet Builder ───────────────────────


class OntologyVocabulary(NamedTuple):
    """What a grounded predicate is allowed to be called.

    Two sets rather than one because the prompt says different things about
    them — a consumable name can fire a rule or be concluded by one, while a
    scope-only name says when a rule does or does not apply and can do
    neither. The union is what may be *asserted*, and it is the union that
    the solver's validator has to agree with. It did not, for as long as the
    query path gave the grounder no solver and nothing had to.
    """

    consumable: frozenset       # antecedents and consequents
    scope_only: frozenset       # scope conditions and exclusions, and nothing else

    @property
    def permitted(self) -> frozenset[str]:
        return self.consumable | self.scope_only


def ontology_vocabulary(
    knowledge_store: KnowledgeStore,
    relevant_vyaptis: Optional[list[str]] = None,
) -> OntologyVocabulary:
    """The one place that decides what names a query may use."""
    vyapti_ids = relevant_vyaptis or list(knowledge_store.vyaptis.keys())
    consumable: set[str] = set()
    scope: set[str] = set()
    for vid in vyapti_ids:
        v = knowledge_store.vyaptis.get(vid)
        if not v:
            continue
        consumable.update(v.antecedents)
        if v.consequent:
            consumable.add(v.consequent)
        scope.update(v.scope_conditions)
        scope.update(v.scope_exclusions)
    # A scope predicate that is also an antecedent or consequent is already
    # assertable as one; listing it twice would say two different things
    # about one word.
    return OntologyVocabulary(frozenset(consumable), frozenset(scope - consumable))


def build_grounding_solver(knowledge_store: KnowledgeStore) -> DatalogEngine:
    """The solver Layer 5 needs, which the query path never built.

    `GroundingPipeline` documents five layers and the fifth was guarded on
    `self.engine is not None` — true at the one production construction site,
    which passed no solver. `refinement_rounds` was structurally 0: a
    predicate the solver would reject was never rejected, never fed back and
    never refined, in the mode chosen precisely because it is not.

    Constructed the way `kb_augmentation` already constructs one, with the
    permitted vocabulary handed over explicitly so the validator and the
    prompt cannot disagree. Pure construction — no I/O, no LLM, free per
    query.
    """
    from .datalog_engine import EpistemicValue, Rule

    solver = DatalogEngine(
        boolean_mode=True,
        # The whole permitted set, not just the scope half. The rules
        # already contribute the consumable names, so the union adds nothing
        # — which is the point: passing the subset would make this correct
        # only for as long as "the rules cover exactly the consumable names"
        # stays true somewhere else.
        extra_vocabulary=ontology_vocabulary(knowledge_store).permitted,
    )
    for v in knowledge_store.vyaptis.values():
        if not v.consequent:
            continue
        solver.add_rule(Rule(
            vyapti_id=v.id, name=v.name, head=v.consequent,
            body_positive=list(v.antecedents),
            body_negative=list(v.scope_exclusions),
            confidence=EpistemicValue.ESTABLISHED,
        ))
    return solver


class OntologySnippetBuilder:
    """
    LAYER 1: Build constrained vocabulary from the knowledge store.

    The LLM sees ONLY valid predicates and their descriptions.
    Cost: zero extra LLM calls. Always on.
    """

    def build(
        self,
        knowledge_store: KnowledgeStore,
        relevant_vyaptis: Optional[list[str]] = None,
    ) -> str:
        snippet = "VALID PREDICATES — use ONLY these:\n\n"
        vyapti_ids = relevant_vyaptis or list(knowledge_store.vyaptis.keys())
        vocabulary = ontology_vocabulary(knowledge_store, relevant_vyaptis)

        for vid in vyapti_ids:
            v = knowledge_store.vyaptis.get(vid)
            if not v:
                continue
            snippet += f"RULE {vid}: {v.name}\n"
            snippet += f"  IF: {', '.join(v.antecedents)}\n"
            snippet += f"  THEN: {v.consequent}\n"
            snippet += f"  SCOPE: {', '.join(v.scope_conditions)}\n"
            if v.scope_exclusions:
                snippet += f"  EXCLUDES: {', '.join(v.scope_exclusions)}\n"
            snippet += "\n"

        snippet += "\nALL VALID PREDICATE NAMES:\n"
        for p in sorted(vocabulary.consumable):
            snippet += f"  - {p}(Entity)\n"

        scope_only = sorted(vocabulary.scope_only)
        if scope_only:
            snippet += (
                "\nSCOPE PREDICATES — the conditions named above under "
                "SCOPE and EXCLUDES:\n"
            )
            for p in scope_only:
                snippet += f"  - {p}(Entity)\n"
            snippet += (
                "These say when a rule does or does not apply. Assert one "
                "ONLY if the query itself states that the condition holds — "
                "they are not findings to volunteer. Asserting one the query "
                "does not state will suppress a rule that should have "
                "applied.\n"
            )

        concluded = sorted({v.consequent for v in knowledge_store.vyaptis.values()
                            if v.consequent})
        snippet += (
            "\nYES/NO QUESTIONS:\n"
            "This only sets `asks`; choose `predicates` exactly as above. "
            "If the query is a yes/no question (including 'is X enough for "
            "Y'), set `asks` to the ONE predicate, from the names a rule "
            "concludes (THEN), whose truth would answer it, with its entity. "
            "Leave `asks` empty for why/how/what questions, or when no "
            "concluded name expresses what is asked.\n"
            f"Concluded names: {', '.join(concluded)}\n"
        )
        for t in knowledge_store.question_targets:
            rule = knowledge_store.vyaptis[t.basis]
            snippet += (f"  - asking whether something is {t.concept}: use "
                        f"{t.predicate} (RULE {t.basis}: {rule.statement})\n")

        snippet += (
            "\nOUTPUT FORMAT:\n"
            "Return predicates as: predicate_name(entity)\n"
            "Entity names should be lowercase with underscores.\n"
            "Use ONLY predicate names from the lists above.\n"
            "Include negation as: not_predicate_name(entity)\n"
        )

        return snippet



# ─── Ensemble consensus ──────────────────────────────────────


CONSENSUS_THRESHOLD = 0.5


def _consensus(
    pred_sets: list[set[str]],
    threshold: float = CONSENSUS_THRESHOLD,
) -> tuple[set[str], set[str]]:
    """Predicates the ensemble agrees on, and the rest.

    This replaces `set.intersection(*pred_sets)`, which had two failures that
    compounded, both measured on one live query.

    *It compared full predicate strings, entity included.* The ensemble is N
    samplings of ONE query, so two spellings of the subject cannot be two
    subjects — but `superior_information(firm)` and
    `superior_information(the_firm)` are different strings, so identical
    findings failed to intersect. Votes are therefore counted per
    `(predicate name, normalised entity)`, which is exactly the question the
    ensemble is entitled to ask. Normalising here cannot merge two companies,
    because there is only ever one query being sampled.

    *It required unanimity.* Intersection over all N means a single divergent
    rollout at temperature 0.7 deletes a predicate every other member
    produced. Observed: four of five members emitted
    `superior_information(firm)`, the fifth wrote `the_firm`, the intersection
    was empty, confidence was 0.00, and the engine told the user their
    question needed clarification. It did not. A majority threshold is what
    the field named `consensus` always implied.

    The surviving spelling is the one the most members wrote, ties broken by
    sort order so the result does not depend on set iteration order — an
    ensemble that grounds differently on reruns cannot be compared against
    itself.

    *It also counts vyāpti ids*, which have no entity and so key on
    `(id, None)` — a binding like any other. That field kept unanimity after
    this function was written for the predicate one, and one member of five
    omitting an id dropped it from the consensus set. It was invisible
    because `candidate_vyaptis` reached only the decay check, whose output
    nothing on the query path read.
    """
    if not pred_sets:
        return set(), set()

    # A vote belongs to a MEMBER, not to an occurrence. Summing occurrences
    # lets one member that names the subject two ways inside its own predicate
    # list vote twice, and so carry a predicate to consensus alone — a
    # manufactured majority, which is the mirror image of the unanimity defect
    # this function exists to fix. `set.intersection` was per-member by
    # construction; pooling is what makes the distinction necessary.
    votes: dict[tuple[str, str | None], dict[str, set[int]]] = {}
    for member, pred_set in enumerate(pred_sets):
        for pred in pred_set:
            key = (predicate_name(pred), normalize_entity(predicate_entity(pred)))
            votes.setdefault(key, {})
            votes[key].setdefault(pred, set()).add(member)

    needed = len(pred_sets) * threshold
    consensus: set[str] = set()
    disputed: set[str] = set()
    for spellings in votes.values():
        # Distinct members backing this finding under any spelling.
        backers = set().union(*spellings.values())
        # Most-backed spelling, ties broken lexicographically for determinism.
        winner = min(sorted(spellings), key=lambda p: (-len(spellings[p]), p))
        if len(backers) > needed:
            consensus.add(winner)
        else:
            disputed.update(spellings)
    return consensus, disputed


def _align_subjects(
    pred_sets: list[set[str]],
    asks: list[Optional[str]],
    threshold: float = CONSENSUS_THRESHOLD,
) -> tuple[list[set[str]], list[Optional[str]], list[str]]:
    """Rename a member's one subject to the majority's before voting (#313).

    `_consensus` keys votes on the normalised entity, which merges `firm` and
    `the_firm` but not two different words. Live, on "Our startup is growing
    fast...", four rollouts wrote `startup` and one wrote `business` for the
    same three findings. Those three each got one vote, landed in `disputed`,
    and pulled confidence to 0.33, so a unanimous reading was refused as
    unclear.

    A member is renamed only when the ensemble can only be about one subject:
    - no member names two subjects. One that does may be reading a question
      about two companies, so nothing is renamed and the entity key keeps them
      apart, as before;
    - more than `threshold` of the members name the same subject. Without a
      majority there is nothing to align to;
    - every predicate name the member wrote is one a majority member wrote.
      A member with findings of its own may be the only one that noticed a
      second company, so it keeps its subject.
    A renamed member's `asks` is renamed with it, because the target is voted
    on the same key. Members that name no subject are left alone.

    Returns the new predicate sets, the new asks, and one line per renamed
    member, which the grounding result carries so it shows the vote was not
    counted on what was written.
    """
    def subjects(preds: set[str], ask: Optional[str]) -> set[str]:
        written = [predicate_entity(p) for p in preds]
        if ask is not None:
            written.append(predicate_entity(ask))
        return {normalize_entity(e) for e in written if e is not None} - {None}

    per_member = [subjects(p, a) for p, a in zip(pred_sets, asks)]
    if any(len(s) > 1 for s in per_member):
        return pred_sets, asks, []

    backers: dict[str, int] = {}
    for s in per_member:
        for e in s:
            backers[e] = backers.get(e, 0) + 1
    if not backers:
        return pred_sets, asks, []
    majority = min(backers, key=lambda e: (-backers[e], e))
    if backers[majority] <= len(pred_sets) * threshold:
        return pred_sets, asks, []

    # The spelling to write: the one most majority members used.
    spellings: dict[str, int] = {}
    for preds, s in zip(pred_sets, per_member):
        if s == {majority}:
            for raw in {predicate_entity(p) for p in preds} - {None}:
                spellings[raw] = spellings.get(raw, 0) + 1
    target = min(spellings, key=lambda w: (-spellings[w], w)) if spellings else majority

    def renamed(pred: str) -> str:
        if predicate_entity(pred) is None:
            return pred
        return with_entity(predicate_name(pred), target)

    # Only a member that found what the majority found is renamed. One that
    # names another company with findings of its own may be the only member
    # that noticed a second subject ("Acme acquired Globex"); renaming it
    # would hand Globex's facts to Acme.
    majority_names = {predicate_name(p)
                      for preds, s in zip(pred_sets, per_member) if s == {majority}
                      for p in preds}

    new_sets, new_asks, aligned = [], [], []
    for i, (preds, ask, s) in enumerate(zip(pred_sets, asks, per_member)):
        if s and s != {majority} and {predicate_name(p) for p in preds} <= majority_names:
            (own,) = s
            new_sets.append({renamed(p) for p in preds})
            new_asks.append(renamed(ask) if ask is not None else None)
            aligned.append(f"rollout {i}: {own} -> {target}")
        else:
            new_sets.append(preds)
            new_asks.append(ask)
    return new_sets, new_asks, aligned


_NO_ASKS = {"", "none", "null", "n/a", "na", "-"}


def _asks_of(g) -> Optional[str]:
    """One member's `asks`, with the ways a model writes "none" folded."""
    raw = (getattr(g, "asks", None) or "").strip().strip("'\"`")
    return None if raw.lower() in _NO_ASKS else raw


def _asks_consensus(values: list[Optional[str]],
                    threshold: float = CONSENSUS_THRESHOLD) -> Optional[str]:
    """The target a majority of members named, or None.

    Votes are counted per (predicate name, normalised entity), as
    `_consensus` counts predicates, so two spellings of one subject are one
    vote each. A member that named none votes for none: three of five
    naming different targets is no target, not the most common one.
    """
    votes: dict[tuple[str, str | None], dict[str, int]] = {}
    for v in values:
        if v is None:
            continue
        key = (predicate_name(v), normalize_entity(predicate_entity(v)))
        votes.setdefault(key, {}).setdefault(v, 0)
        votes[key][v] += 1
    needed = len(values) * threshold
    for spellings in votes.values():
        if sum(spellings.values()) > needed:
            return min(sorted(spellings), key=lambda p: (-spellings[p], p))
    return None


def _checked_asks(asks: Optional[str],
                  knowledge_store: KnowledgeStore) -> tuple[Optional[str], Optional[str]]:
    """(asks, rejected): a target must be a name some rule concludes.

    A name no rule concludes can only be accepted as a supposition, and the
    target is never one, so it would answer "unknown" whatever the base
    knows. Refused, and kept, so the refusal is visible.
    """
    if asks is None:
        return None, None
    concluded = {v.consequent for v in knowledge_store.vyaptis.values()
                 if v.consequent}
    if predicate_name(asks) in concluded and predicate_entity(asks):
        return asks, None
    return None, asks


# ─── Grounding Pipeline ──────────────────────────────────────


class GroundingPipeline(dspy.Module):
    """
    Five-layer grounding defense with configurable rigor.

    Modes:
      MINIMAL — 1 LLM call (Layer 1 + single GroundQuery, temperature=0)
      PARTIAL — N=3 ensemble (Layers 1-4, no solver feedback)
      FULL    — N=5 ensemble + round-trip + solver feedback (Layers 1-5)

    Mode can be set at init time or overridden per forward() call.
    """

    def __init__(
        self,
        knowledge_store: KnowledgeStore,
        datalog_engine: Optional[DatalogEngine] = None,
        mode: GroundingMode = GroundingMode.FULL,
    ):
        super().__init__()
        self.ks = knowledge_store
        self.engine = datalog_engine
        self.mode = mode

        # Layer 1
        self.snippet_builder = OntologySnippetBuilder()

        # Layer 3: Ensemble grounding
        self.grounder = dspy.ChainOfThought(GroundQuery)

        # Layer 4: Round-trip verification
        self.verbalizer = dspy.ChainOfThought(VerbalizePredicates)
        self.checker = dspy.ChainOfThought(CheckFaithfulness)

    def forward(
        self,
        query: str,
        mode: Optional[GroundingMode] = None,
    ) -> GroundingResult:
        active_mode = mode or self.mode

        # ── LAYER 1: Build ontology-constrained prompt (always on) ──
        snippet = self.snippet_builder.build(self.ks)

        if active_mode == GroundingMode.MINIMAL:
            return self._forward_minimal(query, snippet)
        elif active_mode == GroundingMode.PARTIAL:
            return self._forward_ensemble(query, snippet, n=3, use_solver=False)
        else:
            return self._forward_ensemble(query, snippet, n=5, use_solver=True)

    # ── MINIMAL: 1 call, temperature=0 ──

    def _forward_minimal(self, query: str, snippet: str) -> GroundingResult:
        g = self.grounder(
            query=query,
            ontology_snippet=snippet,
            domain_type=self.ks.domain_type.value,
            config={"temperature": 0},
        )
        candidate_preds = g.predicates
        candidate_vyaptis = g.relevant_vyaptis

        divergence = self._entity_divergence(candidate_preds)
        if divergence is not None:
            return divergence

        advisories: list[Advisory] = []
        advisories.extend(self._check_scope(candidate_preds))

        asks, asks_rejected = _checked_asks(_asks_of(g), self.ks)
        return GroundingResult(
            predicates=candidate_preds,
            confidence=1.0,
            disputed=[],
            warnings=[a.message for a in advisories],
            advisories=advisories,
            relevant_vyaptis=candidate_vyaptis,
            asks=asks,
            asks_rejected=asks_rejected,
            refinement_rounds=0,
            clarification_needed=False,
        )

    # ── PARTIAL / FULL: N-ensemble + optional round-trip + optional solver ──

    def _forward_ensemble(
        self,
        query: str,
        snippet: str,
        n: int,
        use_solver: bool,
    ) -> GroundingResult:
        # Layer 2 (grammar constraint) applied at serving level — transparent.
        groundings = []
        for i in range(n):
            g = self.grounder(
                query=query,
                ontology_snippet=snippet,
                domain_type=self.ks.domain_type.value,
                config={"rollout_id": i, "temperature": 0.7},
            )
            groundings.append(g)

        # Compute consensus
        all_pred_sets = [set(g.predicates) for g in groundings]
        all_vyapti_sets = [set(g.relevant_vyaptis) for g in groundings]
        all_pred_sets, all_asks, subjects_aligned = _align_subjects(
            all_pred_sets, [_asks_of(g) for g in groundings])

        consensus_preds, disputed_preds = _consensus(all_pred_sets)

        # The same majority rule, for the same reason. This line kept
        # `set.intersection` for three commits after the predicate line above
        # gave it up, because an issue written from one field names one field.
        # It decides what `relevant_vyaptis` reports, and unanimity let one
        # divergent rollout delete an id four members produced.
        consensus_vyaptis, _ = _consensus(all_vyapti_sets)

        total = len(consensus_preds) + len(disputed_preds)
        confidence = len(consensus_preds) / max(total, 1)

        # Low confidence → request clarification
        if confidence < 0.4:
            return GroundingResult(
                predicates=sorted(consensus_preds),
                confidence=confidence,
                disputed=sorted(disputed_preds),
                warnings=["Grounding confidence too low — requesting clarification"],
                subjects_aligned=subjects_aligned,
                clarification_needed=True,
            )

        candidate_preds = sorted(consensus_preds | disputed_preds)
        candidate_vyaptis = sorted(consensus_vyaptis)

        # ── LAYER 4: Round-trip verification ──
        # (only if ensemble agreement < 0.9)
        if confidence < 0.9 and candidate_preds:
            verb = self.verbalizer(
                predicates=candidate_preds,
                ontology_snippet=snippet,
            )
            faith = self.checker(
                original_query=query,
                verbalized_predicates=verb.verbalization,
            )
            if not faith.faithful:
                candidate_preds = sorted(consensus_preds)
                confidence = 1.0 if consensus_preds else 0.0

        # ── LAYER 5: Solver-feedback refinement (FULL only) ──
        refinement_rounds = 0
        if use_solver and self.engine is not None:
            for _ in range(3):
                errors = self.engine.validate_predicates(candidate_preds)
                if not errors:
                    break

                error_ctx = (
                    f"The following predicates caused errors: {errors}. "
                    f"Please fix them using ONLY predicates from the ontology."
                )
                refined = self.grounder(
                    query=query + "\n\n" + error_ctx,
                    ontology_snippet=snippet,
                    domain_type=self.ks.domain_type.value,
                )
                candidate_preds = refined.predicates
                refinement_rounds += 1

        divergence = self._entity_divergence(candidate_preds)
        if divergence is not None:
            return divergence

        # Deterministic scope/decay checks (no LLM)
        advisories: list[Advisory] = []
        advisories.extend(self._check_scope(candidate_preds))

        asks, asks_rejected = _checked_asks(_asks_consensus(all_asks), self.ks)
        return GroundingResult(
            predicates=candidate_preds,
            confidence=confidence,
            disputed=sorted(disputed_preds),
            warnings=[a.message for a in advisories],
            advisories=advisories,
            relevant_vyaptis=candidate_vyaptis,
            asks=asks,
            asks_rejected=asks_rejected,
            subjects_aligned=subjects_aligned,
            refinement_rounds=refinement_rounds,
            clarification_needed=False,
        )

    def _entity_divergence(
        self, predicates: list[str]
    ) -> Optional[GroundingResult]:
        """Refuse to proceed when one query names a subject two ways.

        Fail loudly; normalise nothing. `predicate_entity` still returns what
        was written, and nothing here rewrites a binding — two spellings may
        genuinely be two companies, and silently merging them is the failure
        the entity work exists to prevent.

        What it prevents is the *other* silence. The entity decides rule
        chaining, rebuttal and scope, so `acme` and `Acme` partition the
        framework: V08 stops chaining, the engine reports no conclusion, and
        nothing says why. A missed inference reads as "no conclusion follows".
        Asking which was meant is the only answer that is neither a guess nor a
        silence.

        This returns a clarification rather than appending to `warnings`
        because grounding warnings are computed and read by nothing on the
        query path — a loud failure routed through a dead channel is not loud.
        The clarification path is the one the engine already renders.

        Distinct from the ensemble's normalisation above, and deliberately so:
        there, N samplings of one query cannot be about two subjects, so
        agreement is safe to infer. Here the predicates are the finished
        grounding of one query, and two spellings in it are a real ambiguity.
        """
        divergence = entity_divergence(predicates)
        if not divergence:
            return None

        detail = "; ".join(
            f"{canonical}: " + ", ".join(sorted(spellings))
            for canonical, spellings in sorted(divergence.items())
        )
        return GroundingResult(
            predicates=sorted(predicates),
            confidence=0.0,
            disputed=sorted(
                p for p in predicates
                if predicate_entity(p) in
                {s for spellings in divergence.values() for s in spellings}
            ),
            warnings=[
                f"ENTITY: one query named the same subject more than one way "
                f"({detail}). The binding decides rule chaining, rebuttal and "
                f"scope, so these are treated as different entities and no "
                f"rule will chain across them."
            ],
            clarification_needed=True,
        )

    def _check_scope(self, predicates: list[str]) -> list[Advisory]:
        """Deterministic scope checking — no LLM.

        An exclusion applies the way the compiler says it applies
        (`t2_compiler_v4`): matched by predicate *name*, and bound to the
        entity it was observed of.

        The lowercase substring test this replaces answered a different
        question and got both halves wrong. `not_subsidized_entity(acme)`
        contains the exclusion as a substring, so a query stating the
        exclusion does **not** hold warned exactly as though it did — the
        warning inverted the query's meaning. And `subsidized_entity(globex)`
        warned without saying whose exclusion it was, which is the
        entity-blindness already fixed in the compiler for this same field.

        A bare exclusion fact binds to `None`, which is a binding like any
        other, so a base written entirely in bare names reads as before.
        """
        warnings: list[Advisory] = []
        for vid, v in self.ks.vyaptis.items():
            for excl in v.scope_exclusions:
                excl_name = predicate_name(excl)
                excluded_entities = {
                    predicate_entity(p)
                    for p in predicates
                    if predicate_name(p) == excl_name
                }
                for entity in sorted(
                    excluded_entities, key=lambda e: (e is not None, e or "")
                ):
                    subject = with_entity(excl_name, entity)
                    warnings.append(
                        scope_exclusion_advisory(vid, subject)
                    )
        return warnings
