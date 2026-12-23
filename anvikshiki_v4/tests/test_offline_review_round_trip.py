"""A proposals file reloads as the proposals that were exported (#337).

`export_proposed_yaml` wrote the review card's display dict, which nests
confidence and leaves out provenance. The CLI reloaded it with
`ProposedVyapti(**vd)`, which ignored the nested key, so a rule proposed at
existence 0.8 came back at the default 0.7, and every rule came back marked
as never looked up. The reviewer approved those values into the base.
"""

from datetime import datetime, timezone

import pytest
import yaml

from anvikshiki_v4.extraction_hitl import (
    _vyapti_to_yaml_dict,
    export_proposed_yaml,
    proposed_from_yaml_dict,
)
from anvikshiki_v4.extraction_schema import (
    Provenance,
    ProposedVyapti,
    StageDOutput,
)


def _proposal(vid="V01", **overrides):
    """Every field set away from its default, so a dropped one shows."""
    fields = dict(
        id=vid, name="Churn erodes unit economics",
        statement="Rising churn pushes unit economics negative.",
        causal_status="structural",
        antecedents=["churn_rising"], consequent="unit_economics_negative",
        scope_conditions=["early_stage"], scope_exclusions=["regulated_market"],
        confidence_existence=0.8, confidence_formulation=0.55,
        evidence_type="theoretical", epistemic_status="contested",
        decay_risk="high", sources=["src_blank_2005"],
        unknown_sources=["src_blank_200x"],
        provenance=[Provenance(
            chapter_id="ch02", section_header="Churn", paragraph_index=3,
            doc_url="https://example.org/guide", content_sha256="ab" * 32,
            retrieved_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            quote="Churn compounds.", quote_found_in_source=True,
            quote_verdict="verbatim",
        )],
        provenance_attached=True, parent_vyapti="V03",
    )
    fields.update(overrides)
    p = ProposedVyapti(**fields)
    # guard the fixture itself: no field may sit at its default
    defaults = ProposedVyapti()
    assert all(getattr(p, k) != getattr(defaults, k)
               for k in ProposedVyapti.model_fields), "fixture left a default"
    return p


def _round_trip(tmp_path, stage_d):
    path = tmp_path / "proposed.yaml"
    export_proposed_yaml(stage_d, str(path))
    data = yaml.safe_load(path.read_text())
    return data, [proposed_from_yaml_dict(vd) for vd in data["proposed_vyaptis"]]


def test_every_field_survives_a_save_and_reload(tmp_path):
    """Compared field by field, so the next field added cannot drift."""
    new, refinement = _proposal("V01"), _proposal("V02")
    data, back = _round_trip(tmp_path, StageDOutput(
        new_vyaptis=[new], refinement_vyaptis=[refinement]))
    assert data["new_count"] == 1 and data["refinement_count"] == 1
    assert [b.model_dump() for b in back] == [new.model_dump(),
                                              refinement.model_dump()]


def test_the_filed_case_confidence_is_not_reset(tmp_path):
    _, (back,) = _round_trip(tmp_path, StageDOutput(new_vyaptis=[_proposal()]))
    assert back.confidence_existence == 0.8
    assert back.confidence_formulation == 0.55
    assert back.evidence_type == "theoretical"
    assert back.provenance_attached is True and len(back.provenance) == 1


def test_a_file_in_the_old_display_format_still_loads_its_confidence():
    """Files written before this fix nest confidence; unpack it."""
    old = _vyapti_to_yaml_dict(_proposal())
    assert "confidence" in old and "confidence_existence" not in old
    back = proposed_from_yaml_dict(old)
    assert (back.confidence_existence, back.confidence_formulation,
            back.evidence_type) == (0.8, 0.55, "theoretical")
    # it never carried provenance, so it must not claim any was looked up
    assert back.provenance == [] and back.provenance_attached is False


def test_an_unknown_key_is_an_error_not_a_silent_loss():
    vd = _proposal().model_dump(mode="json") | {"confidense_existence": 0.9}
    with pytest.raises(ValueError, match="confidense_existence"):
        proposed_from_yaml_dict(vd)


@pytest.mark.parametrize("file_format", ["current", "before_337"])
def test_the_cli_approves_the_values_that_were_proposed(tmp_path, file_format):
    """The real entry point, end to end: export, review with 'a', and read
    the approved base. Before: existence 0.7, the default. Run on a file in
    each format, since files exported before the fix are still on disk."""
    import subprocess
    import sys
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2]
    proposed, approved = tmp_path / "proposed.yaml", tmp_path / "approved.yaml"
    rule_in = _proposal("V90", parent_vyapti="V01")
    if file_format == "current":
        export_proposed_yaml(StageDOutput(new_vyaptis=[rule_in]), str(proposed))
    else:
        proposed.write_text(yaml.dump({
            "proposed_vyaptis": [_vyapti_to_yaml_dict(rule_in)],
            "new_count": 1, "refinement_count": 0}))
    run = subprocess.run(
        [sys.executable, "-m", "anvikshiki_v4.extraction_hitl",
         "--kb", "anvikshiki_v4/data/business_expert.yaml",
         "--proposed", str(proposed), "--output", str(approved)],
        input="a\n", capture_output=True, text=True, cwd=repo, timeout=120,
    )
    assert run.returncode == 0, run.stderr[-2000:]
    rule = yaml.safe_load(approved.read_text())["vyaptis"]["V90"]
    assert rule["confidence"]["existence"] == 0.8
    assert rule["confidence"]["formulation"] == 0.55
    assert rule["confidence"]["evidence"] == "theoretical"
    if file_format == "current":
        assert rule["provenance_attached"] is True
        assert rule["provenance"][0]["quote"] == "Churn compounds."
    else:  # the old format never carried it, and must not claim it
        assert rule["provenance_attached"] is False
