"""Real knowledge-base objects for tests, built in one place.

A test that needs a rule should build a real `Vyapti`, not a stand-in. A
`MagicMock(spec=Vyapti)` answers only for the attributes set on it by hand:
Vyapti is a Pydantic model, its fields are not class attributes, so the spec
does not carry them. A hand-written stub class has the same flaw. Either way
the stand-in is a second definition of the model, maintained by hand, and the
first time the engine reads a field the author did not think of, a test about
something else fails with an AttributeError (#47).

A real object carries its own defaults, so a new field cannot break a test
that has no opinion on it.
"""

from anvikshiki_v4.schema import (
    CausalStatus,
    Confidence,
    DomainType,
    EpistemicStatus,
    Hetvabhasa,
    KnowledgeStore,
    Vyapti,
)


def vyapti(vid, antecedents, consequent, **fields):
    """A rule `antecedents → consequent` with ordinary defaults.

    Defaults: empirical, established, confidence 0.9 on both axes. Pass any
    Vyapti field by keyword to override one (`epistemic_status=...`,
    `confidence=...`, `scope_conditions=[...]`).
    """
    values = dict(
        id=vid,
        name=vid,
        statement=f"{antecedents} implies {consequent}",
        causal_status=CausalStatus.EMPIRICAL,
        confidence=Confidence(
            existence=0.9, formulation=0.9, evidence="theoretical"
        ),
        epistemic_status=EpistemicStatus.ESTABLISHED,
        antecedents=list(antecedents),
        consequent=consequent,
    )
    values.update(fields)
    return Vyapti(**values)


def hetvabhasa(hid, **fields):
    """A declared fallacy with placeholder prose; override any field."""
    values = dict(
        id=hid,
        name=f"name {hid}",
        description=f"description {hid}",
        detection_signature="free text",
        correction_pattern="fix it",
    )
    values.update(fields)
    return Hetvabhasa(**values)


def knowledge_store(*rules, **fields):
    """A craft-domain base holding `rules`, keyed by their ids."""
    values = dict(
        domain_type=DomainType.CRAFT,
        vyaptis={v.id: v for v in rules},
    )
    values.update(fields)
    return KnowledgeStore(**values)
