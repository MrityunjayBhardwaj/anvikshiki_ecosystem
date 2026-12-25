# anvikshiki_v4/tests/test_malformed_predicates_are_named_as_such.py
"""A predicate the engine cannot read is reported as malformed, not as unknown (#60).

The validator's shape check only asked that `(` and `)` both appear, and the
negation handling could reduce a name to nothing. So:

- `value_creation()` was accepted. Downstream `predicate_entity` reads its
  entity as `''`, an entity no other fact or rule shares, so the fact could
  never bind to anything — accepted, and silently inert.
- `x(acme)y` was accepted too, though downstream reads it as a bare name with
  no entity at all.
- `not_not_(acme)` was rejected as `Unknown predicate: ''` — an error quoting
  an empty name, the shape of complaint that opened #56 — and `not_(acme)` as
  `Unknown predicate: 'not_'`, a vocabulary miss for something that is not a
  name.

These messages go into the grounding repair prompt (Layer 5), so what they say
is what the model is asked to fix. A parse failure has to read as one.

Decided here: an entity list must be non-empty, and names are case-sensitive —
`NOT_value_creation` is a vocabulary miss, not a spelling of
`not_value_creation`, because every name in this package is lowercase and
folding case would accept a name nobody wrote.
"""

import pytest

from anvikshiki_v4.grounding import build_grounding_solver
from anvikshiki_v4.predicate_contrariness import predicate_entity
from anvikshiki_v4.t2_compiler_v4 import load_knowledge_store


@pytest.fixture(scope="module")
def solver():
    return build_grounding_solver(
        load_knowledge_store("anvikshiki_v4/data/business_expert.yaml")
    )


def _one(solver, pred: str) -> str:
    errors = solver.validate_predicates([pred])
    assert len(errors) == 1, errors
    return errors[0]


@pytest.mark.parametrize("pred", [
    "value_creation()",
    "value_creation(  )",
])
def test_an_empty_entity_is_malformed(solver, pred):
    """Accepted before, as a fact about an entity nothing else can share."""
    assert predicate_entity(pred).strip() == ""
    err = _one(solver, pred)
    assert err.startswith("Malformed:")
    assert "no entity" in err


@pytest.mark.parametrize("pred", [
    "value_creation(acme)extra",
    "value_creation)acme(",
    "value_creation(acme",
    "value_creation(f(acme))",
])
def test_anything_but_one_name_and_one_parenthesised_entity_is_malformed(solver, pred):
    err = _one(solver, pred)
    assert err.startswith("Malformed:")
    assert "expected format: predicate(entity)" in err


@pytest.mark.parametrize("pred, why", [
    ("not_(acme)", "only the prefix"),
    ("not_not_(acme)", "only the prefix"),
    ("(acme)", "no name"),
])
def test_a_name_that_reduces_to_nothing_is_malformed_not_unknown(solver, pred, why):
    err = _one(solver, pred)
    assert err.startswith("Malformed:"), err
    assert why in err
    assert "Unknown predicate" not in err
    assert "''" not in err  # never quote an empty name back


def test_case_is_not_folded(solver):
    """Decided: a vocabulary miss, reported as one, naming what was written."""
    err = _one(solver, "NOT_value_creation(acme)")
    assert err.startswith("Unknown predicate: 'NOT_value_creation'")


@pytest.mark.parametrize("pred", [
    "value_creation(acme)",
    "not_value_creation(acme)",
    "not_not_value_creation(acme)",
    " value_creation(acme) ",
    "value_creation(acme_corp)",
])
def test_well_formed_predicates_still_pass(solver, pred):
    """The must-not-fire side: the shape check does not reject real names."""
    assert solver.validate_predicates([pred]) == []


def test_an_unknown_but_well_formed_name_is_still_unknown(solver):
    err = _one(solver, "shareholder_delight(acme)")
    assert err.startswith("Unknown predicate: 'shareholder_delight'")
