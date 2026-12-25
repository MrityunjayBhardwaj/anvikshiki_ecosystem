"""
Semi-naive Datalog engine for the Ānvīkṣikī knowledge base.

Supports two modes:
  Phase 2 — boolean_mode=True:  facts are derived or not (classical Datalog)
  Phase 3+ — boolean_mode=False: facts carry Heyting-valued epistemic qualification

Properties:
  TERMINATES:  guaranteed (finite predicate/entity space, monotone lattice)
  COMPLEXITY:  O(|rules| × |Δfacts|) per iteration (semi-naive)
  TOTAL:       O(|rules| × |facts|) — polynomial
  CORRECT:     computes minimal model (least fixpoint)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Callable, Iterable, Optional

from .predicate_contrariness import (
    NEGATION_PREFIX,
    affirmative,
    get_contrary,
    normalize_negation,
    polarity_opposed,
)

# One name, one parenthesised entity, nothing after: the shape
# `predicate_entity` reads an entity out of. Neither part may hold a paren.
_PREDICATE_SHAPE = re.compile(r"([^()]*)\(([^()]*)\)")


# ─── Heyting Lattice ─────────────────────────────────────────


class EpistemicValue(IntEnum):
    """
    Five-element Heyting algebra of truth values.

    Ordering: BOTTOM < CONTESTED < OPEN < HYPOTHESIS < ESTABLISHED

    Operations:
      meet(a, b) = min(a, b)  — weakest link in a chain
      join(a, b) = max(a, b)  — best evidence across derivation paths
    """

    BOTTOM = 0       # No evidence / false
    CONTESTED = 1    # ⚡ Actively contested
    OPEN = 2         # ? Genuinely open
    HYPOTHESIS = 3   # ~ Working hypothesis
    ESTABLISHED = 4  # ✓ Established

    @staticmethod
    def meet(a: EpistemicValue, b: EpistemicValue) -> EpistemicValue:
        """AND: minimum (weakest link in the inference chain)."""
        return EpistemicValue(min(a.value, b.value))

    @staticmethod
    def join(a: EpistemicValue, b: EpistemicValue) -> EpistemicValue:
        """OR: maximum (best available evidence)."""
        return EpistemicValue(max(a.value, b.value))


# ─── Facts and Rules ─────────────────────────────────────────


@dataclass(frozen=True)
class Fact:
    """A ground fact in the knowledge base."""

    predicate: str
    entity: str
    value: EpistemicValue = EpistemicValue.ESTABLISHED

    def __str__(self) -> str:
        return f"{self.predicate}({self.entity}) = {self.value.name}"


@dataclass
class Rule:
    """
    A Datalog rule (compiled from a vyāpti).

    Semantics:
      head(Entity) :- body_pos_1(Entity), body_pos_2(Entity), ...,
                      not body_neg_1(Entity), ...

    In lattice mode, the consequent value is:
      meet(confidence, meet(antecedent_values...))
    """

    vyapti_id: str
    name: str
    head: str                    # Consequent predicate name
    body_positive: list[str]     # Required antecedent predicates
    body_negative: list[str]     # Scope exclusions (negated predicates)
    confidence: EpistemicValue   # Rule's own epistemic status

    def __str__(self) -> str:
        pos = ", ".join(f"{p}(E)" for p in self.body_positive)
        neg = ", ".join(f"not {p}(E)" for p in self.body_negative)
        body = ", ".join(filter(None, [pos, neg]))
        return f"% {self.vyapti_id}: {self.name}\n{self.head}(E) :- {body}."


@dataclass
class Violation:
    """A hetvābhāsa (integrity constraint) violation."""

    hetvabhasa_id: str
    name: str
    description: str
    triggered_by: list[str]
    correction: str


# ─── The Engine ──────────────────────────────────────────────


HINT_SIZE = 5


def _words(name: str) -> frozenset[str]:
    return frozenset(t for t in affirmative(name).split("_") if t)


def nearest_known(written: str, known: Iterable[str], k: int = HINT_SIZE) -> list[str]:
    """The valid names closest to a rejected one, by shared words.

    This hint is fed back to a model told to fix its predicates "using ONLY
    predicates from the ontology" (grounding, layer 5). It used to be the
    alphabetically first ten names, presented as `valid:` with nothing saying
    it was ten of 34 — so the list was about the alphabet, not the mistake,
    and read as the whole vocabulary (#59).

    Scored by Jaccard overlap of underscore-split words, on affirmative forms.
    A name whose words oppose the written one (positive/negative and the
    domain antonyms) is never offered: the nearest name by overlap is often
    exactly the opposite claim. Declared whole-name contraries are not
    checked, since the engine holds no knowledge base; the full ontology the
    grounder also receives is the authority, this is a pointer into it.

    Polarity follows what was written: a rejected `not_X` is offered `not_Y`,
    and a rejected `X` is offered `Y`. The validator accepts either form
    whenever the other is known (#58), so every offer is one it accepts.
    """
    target = _words(written)
    if not target:
        return []
    negated = normalize_negation(written).startswith(NEGATION_PREFIX)
    scored: dict[str, float] = {}
    for name in known:
        base = affirmative(normalize_negation(name))
        words = _words(base)
        if not words or polarity_opposed(affirmative(written), base):
            continue
        score = len(target & words) / len(target | words)
        if score > 0:
            scored[base] = max(score, scored.get(base, 0.0))
    ranked = sorted(scored, key=lambda n: (-scored[n], n))[:k]
    return [f"{NEGATION_PREFIX}{n}" if negated else n for n in ranked]


def _nearest_hint(written: str, known: set[str]) -> str:
    """The hint text, always with its denominator, so a short list is never
    read as the vocabulary and an empty one never reads as 'no names exist'."""
    # Every accepted name counts, `value_creation` and `not_value_creation`
    # both, so the figure matches the vocabulary the grounder is shown.
    total = len(known)
    near = nearest_known(written, known)
    if not near:
        return f"no valid name shares a word with it ({total} valid names exist)"
    return (
        f"nearest valid names ({len(near)} of {total}, by shared words): {near}"
    )


class DatalogEngine:
    """
    Semi-naive Datalog evaluator with lattice-valued facts.

    Semi-naive optimization: each iteration only fires rules where at least
    one body predicate was NEWLY DERIVED in the previous iteration (Δfacts).
    This avoids re-deriving known facts every iteration.
    """

    def __init__(
        self,
        boolean_mode: bool = True,
        extra_vocabulary: Optional[Iterable[str]] = None,
    ):
        """
        extra_vocabulary: predicate names that are valid to assert even
            though no rule mentions them. Scope conditions are the case this
            exists for: the grounder is told they are part of its permitted
            vocabulary, and they appear in no rule head and no rule body, so
            a validator built from the rules alone rejects exactly the names
            the prompt asked for. Evaluation ignores them — a name nothing
            consumes derives nothing — and that is the point: this says what
            may be *said*, not what can be *concluded*.
        """
        self.boolean_mode = boolean_mode
        self.extra_vocabulary: frozenset[str] = frozenset(extra_vocabulary or ())
        self.facts: dict[tuple[str, str], EpistemicValue] = {}
        self.rules: list[Rule] = []
        self.hetvabhasa_checks: list[dict] = []
        self.trace: list[str] = []
        self._delta: dict[tuple[str, str], EpistemicValue] = {}

    # ─── Loading ─────────────────────────────────────────

    def add_fact(self, fact: Fact) -> None:
        """Add or update a fact. Join (max) with existing value."""
        key = (fact.predicate, fact.entity)
        if key not in self.facts:
            # New fact — store it and add to delta (even if BOTTOM)
            self.facts[key] = fact.value
            if fact.value > EpistemicValue.BOTTOM:
                self._delta[key] = fact.value
        else:
            old = self.facts[key]
            new = EpistemicValue.join(old, fact.value)
            if new > old:
                self.facts[key] = new
                self._delta[key] = new

    def add_rule(self, rule: Rule) -> None:
        """Add a rule (compiled vyāpti) to the rule base."""
        self.rules.append(rule)

    def add_hetvabhasa_check(
        self,
        hid: str,
        name: str,
        check_fn: Callable[[dict], list[str]],
        correction: str,
    ) -> None:
        """
        Add a hetvābhāsa integrity constraint.

        check_fn: (facts_dict) → list of triggering fact descriptions.
                  Returns non-empty list if violation detected.
        """
        self.hetvabhasa_checks.append({
            "id": hid,
            "name": name,
            "check_fn": check_fn,
            "correction": correction,
        })

    # ─── Semi-Naive Evaluation ───────────────────────────

    def evaluate(self) -> int:
        """
        Semi-naive fixpoint evaluation.

        Returns the number of iterations to reach fixpoint.

        Algorithm:
          1. Start with Δ = initial facts
          2. For each rule, check if any body predicate has a fact in Δ
          3. If rule fires and produces a NEW (or upgraded) fact, add to next Δ
          4. Repeat until Δ is empty (fixpoint reached)
        """
        iteration = 0

        while self._delta:
            new_delta: dict[tuple[str, str], EpistemicValue] = {}

            for rule in self.rules:
                # Find entities that have ANY body predicate in delta
                delta_entities: set[str] = set()
                for pred in rule.body_positive:
                    for (p, e) in self._delta:
                        if p == pred:
                            delta_entities.add(e)

                # For each candidate entity, try to fire the rule
                for entity in delta_entities:
                    result = self._try_fire(rule, entity)
                    if result is not None:
                        key = (rule.head, entity)
                        old = self.facts.get(key, EpistemicValue.BOTTOM)
                        if result > old:
                            self.facts[key] = result
                            new_delta[key] = result
                            self.trace.append(
                                f"Iter {iteration}: {rule.vyapti_id} → "
                                f"{rule.head}({entity}) = {result.name}"
                            )

            self._delta = new_delta
            iteration += 1

            # Safety bound — should never trigger for valid Datalog
            max_possible = len(self.rules) * (len(self.facts) + 1) + 1
            if iteration > max_possible:
                raise RuntimeError(
                    f"Fixpoint not reached after {iteration} iterations — "
                    f"possible bug in rule definitions"
                )

        return iteration

    def _try_fire(
        self, rule: Rule, entity: str
    ) -> Optional[EpistemicValue]:
        """
        Try to fire a rule for a specific entity.

        Returns the consequent's epistemic value if rule fires,
        None if antecedents are not satisfied.
        """
        # All positive body predicates must be present
        antecedent_values: list[EpistemicValue] = []
        for pred in rule.body_positive:
            key = (pred, entity)
            if key not in self.facts:
                return None  # Missing antecedent
            antecedent_values.append(self.facts[key])

        # No negative body predicate may be present (scope exclusions)
        for pred in rule.body_negative:
            key = (pred, entity)
            if key in self.facts and self.facts[key] > EpistemicValue.BOTTOM:
                return None  # Scope exclusion fires

        # Compute consequent value
        if self.boolean_mode:
            return EpistemicValue.ESTABLISHED
        else:
            # Meet of rule confidence and all antecedent values
            result = rule.confidence
            for av in antecedent_values:
                result = EpistemicValue.meet(result, av)
            return result

    # ─── Querying ────────────────────────────────────────

    def query(
        self,
        predicate: str,
        entity: Optional[str] = None,
        min_value: EpistemicValue = EpistemicValue.BOTTOM,
    ) -> list[tuple[str, EpistemicValue]]:
        """
        Query derived facts.

        Returns list of (entity, epistemic_value) pairs,
        sorted by value descending.
        """
        results = []
        for (p, e), v in self.facts.items():
            if p == predicate and v > min_value:
                if entity is None or e == entity:
                    results.append((e, v))
        return sorted(results, key=lambda x: x[1], reverse=True)

    def explain(self, predicate: str, entity: str) -> list[str]:
        """Return the derivation trace for a specific fact."""
        target = f"{predicate}({entity})"
        return [step for step in self.trace if target in step]

    def validate_predicates(self, predicates: list[str]) -> list[str]:
        """
        Validate predicate strings against the known vocabulary.
        Used by Layer 5 of the grounding defense.

        The vocabulary is the rules' names plus `extra_vocabulary`, and the
        second half is not a courtesy. This validator and the prompt that
        produced the predicates are two sides of one boundary, and they held
        different ideas of what a valid name was for as long as neither had
        to agree — the query path never gave the grounder a solver, so this
        never ran on a grounded predicate. Every scope condition in the
        shipped base was rejected here while being listed as permitted there.

        A predicate is looked up **as written** first, and only then by its
        contrary. `known_preds` is built from rule heads as well as
        bodies, so a negated name can legitimately be in it —
        `not_value_creation` is V11's consequent in the knowledge base shipped
        here. Stripping before the lookup rejected exactly those predicates and
        named a string the caller never wrote, listing the one they did write as
        valid on the same line.

        The fallback to the contrary stays, and is not a leniency: a query
        asserting `not_X` against a vocabulary that knows `X` is *about* a
        concept the knowledge base holds, which is the same call coverage
        routing makes. It runs both ways (#58): `X` against a vocabulary that
        holds only `not_X` is accepted too, because the fact rebuts the rule
        concluding `not_X` — rejecting it sent the repair loop after a
        predicate that does work, with a hint offering the rejected name back.
        What changed is the order, and that double negation is eliminated before
        either lookup — a single strip on `not_not_X` lands on `not_X`, so this
        validator used to accept a doubly-negated name because the *opposite*
        predicate happened to be in the vocabulary.

        Returns list of error messages (empty = all valid).
        """
        errors: list[str] = []
        known_preds: set[str] = set(self.extra_vocabulary)
        for rule in self.rules:
            known_preds.add(rule.head)
            known_preds.update(rule.body_positive)
            known_preds.update(rule.body_negative)

        # Also include predicates from existing facts
        for (p, _e) in self.facts:
            known_preds.add(p)

        for pred_str in predicates:
            # The shape the rest of the engine reads (`predicate_entity`): one
            # name, one parenthesised entity, nothing after. Anything else is a
            # parse failure and is said to be one (#60) — these messages are
            # what the grounding repair prompt asks a model to fix.
            shape = _PREDICATE_SHAPE.fullmatch(pred_str.strip())
            if shape is None:
                errors.append(
                    f"Malformed: '{pred_str}' — expected format: predicate(entity)"
                )
                continue
            literal, entity = shape.group(1).strip(), shape.group(2).strip()
            if not entity:
                # Read downstream as the entity '', which no other fact or
                # rule shares: accepted, it could never bind to anything.
                errors.append(
                    f"Malformed: '{pred_str}' — no entity between the"
                    f" parentheses; expected format: predicate(entity)"
                )
                continue

            written = normalize_negation(literal)
            if not affirmative(written):
                # `not_`, `not_not_` or nothing at all: not a vocabulary miss,
                # and quoting the reduced name would quote ''.
                why = "only the prefix 'not_'" if literal else "no name"
                errors.append(
                    f"Malformed: '{pred_str}' — {why} before the entity;"
                    f" expected format: predicate(entity)"
                )
                continue

            forms = [written, get_contrary(written)]

            if not any(form in known_preds for form in forms):
                # Double negation is the one case where the name looked up is
                # not the name typed, so say both — the complaint that opened
                # this was an error naming a string absent from its own input.
                as_written = (
                    "" if written == literal else f" (written '{literal}')"
                )
                errors.append(
                    f"Unknown predicate: '{written}'{as_written}"
                    f" — {_nearest_hint(written, known_preds)}"
                )

        return errors

    # ─── Integrity Constraints ───────────────────────────

    def check_hetvabhasas(self) -> list[Violation]:
        """
        Run all hetvābhāsa checks against current derived facts.
        Returns list of violations.

        Not on the answering path: nothing outside tests registers a check.
        A knowledge base's declared fallacies are checked against the
        argumentation framework instead, by
        `advisories.declared_fallacy_advisories` — the accepted/not-accepted
        verdict a pattern needs exists in the framework's labels, not in this
        solver's fact table, and a match there is an advisory, not a
        `Violation` (#252).
        """
        violations: list[Violation] = []
        for check in self.hetvabhasa_checks:
            triggers = check["check_fn"](self.facts)
            if triggers:
                violations.append(
                    Violation(
                        hetvabhasa_id=check["id"],
                        name=check["name"],
                        description=f"{check['name']} detected in current derivation",
                        triggered_by=triggers,
                        correction=check["correction"],
                    )
                )
        return violations

    # ─── Serialization ───────────────────────────────────

    def to_datalog_text(self) -> str:
        """Export the full knowledge base as Datalog text."""
        lines = [
            "% Ānvīkṣikī Knowledge Base",
            f"% Mode: {'Boolean' if self.boolean_mode else 'Lattice'}",
            f"% Rules: {len(self.rules)}, Facts: {len(self.facts)}",
            "",
            "% ─── Rules (Vyāptis) ───",
        ]

        for rule in self.rules:
            lines.append(str(rule))
            lines.append("")

        lines.append("% ─── Facts ───")
        for (pred, entity), value in sorted(self.facts.items()):
            if self.boolean_mode:
                lines.append(f"{pred}({entity}).")
            else:
                lines.append(f"{pred}({entity}).  % {value.name}")

        return "\n".join(lines)

    def reset(self) -> None:
        """Clear all facts and traces, keeping rules and constraints."""
        self.facts.clear()
        self.trace.clear()
        self._delta.clear()
