"""A decision sheet is checked against the gold set and extraction it records.

The sheet's rows are (gold, candidate) pairs, and judgments are entered
against them. Both sides decide which rows exist. The sheet recorded the
extraction's hash but nothing ever compared it with the file on disk (#72),
and it recorded the gold side only as a count, which cannot tell "the same
14" from "a different 14" (#71). `traces/` is gitignored, so a re-run of
extraction overwrites the cache with no backup, and the report would then
compute agreement for a pairing that no longer exists anywhere.
"""

import subprocess
import sys
from pathlib import Path

import pytest

from anvikshiki_v4.extraction_gold import load_gold
from anvikshiki_v4.extraction_schema import StageAOutput
from anvikshiki_v4.instrument_validation import (
    MatcherDecision,
    MatcherParams,
    SheetProvenance,
    file_sha256,
    gold_sha256,
    read_decision_sheet,
    source_mismatches,
    write_decision_sheet,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import judge_decision_sheet as judge  # noqa: E402

GOLD = load_gold()
NAMES, DESCRIPTIONS = GOLD.names, GOLD.descriptions


def _provenance(**overrides):
    fields = dict(
        matcher=MatcherParams(),
        extraction_model="test/model",
        extraction_sha256="0" * 64,
        chapter_id="ch02",
        gold_count=len(NAMES),
        candidate_count=1,
        matched_rows=0,
        near_miss_rows=1,
        git_commit="abc123",
        python_hash_seed="unset",
        gold_sha256=gold_sha256(NAMES, DESCRIPTIONS),
    )
    fields.update(overrides)
    return SheetProvenance(**fields)


@pytest.fixture
def extraction(tmp_path):
    path = tmp_path / "stage_a.json"
    path.write_text('{"candidates": []}')
    return path


@pytest.fixture
def traced(extraction):
    """Provenance whose recorded sources are exactly what is on disk."""
    return _provenance(extraction_sha256=file_sha256(extraction))


# ── the gold set's identity ─────────────────────────────────────

class TestTheGoldHash:

    def test_file_order_does_not_change_it(self):
        reordered = dict(reversed(list(DESCRIPTIONS.items())))
        assert gold_sha256(list(reversed(sorted(NAMES))), reordered) == \
            gold_sha256(NAMES, DESCRIPTIONS)

    def test_an_edited_description_changes_it(self):
        name = sorted(DESCRIPTIONS)[0]
        edited = {**DESCRIPTIONS, name: DESCRIPTIONS[name] + " (revised)"}
        assert gold_sha256(NAMES, edited) != gold_sha256(NAMES, DESCRIPTIONS)

    def test_a_same_count_swap_changes_it(self):
        """The case a count cannot see, which is what #71 is about."""
        dropped = sorted(NAMES)[0]
        swapped = (NAMES - {dropped}) | {"a_different_predicate"}
        assert len(swapped) == len(NAMES)
        assert gold_sha256(swapped, DESCRIPTIONS) != gold_sha256(NAMES, DESCRIPTIONS)


# ── what the check reports ──────────────────────────────────────

class TestSourceMismatches:

    def test_matching_sources_report_nothing(self, traced, extraction):
        assert source_mismatches(traced, NAMES, DESCRIPTIONS, extraction) == []

    def test_a_changed_extraction_is_named(self, traced, extraction):
        extraction.write_text('{"candidates": [], "re_run": true}')
        [problem] = source_mismatches(traced, NAMES, DESCRIPTIONS, extraction)
        assert "has changed" in problem and str(extraction) in problem

    def test_a_missing_extraction_is_could_not_check_not_a_match(
        self, traced, tmp_path
    ):
        absent = tmp_path / "gone.json"
        [problem] = source_mismatches(traced, NAMES, DESCRIPTIONS, absent)
        assert problem.startswith("No extraction at")

    def test_a_changed_gold_set_is_named(self, traced, extraction):
        name = sorted(DESCRIPTIONS)[0]
        edited = {**DESCRIPTIONS, name: "something else entirely"}
        [problem] = source_mismatches(traced, NAMES, edited, extraction)
        assert "gold set has changed" in problem

    def test_an_unrecorded_gold_hash_cannot_pass(self, extraction):
        old = _provenance(
            extraction_sha256=file_sha256(extraction), gold_sha256=None,
        )
        [problem] = source_mismatches(old, NAMES, DESCRIPTIONS, extraction)
        assert "no gold-set hash" in problem

    def test_both_failures_are_reported_separately(self, tmp_path):
        old = _provenance(gold_sha256=None)
        problems = source_mismatches(
            old, NAMES, DESCRIPTIONS, tmp_path / "gone.json",
        )
        assert len(problems) == 2

    def test_an_old_sheet_still_loads(self, tmp_path):
        """Sheets written before the field existed load with None, not a
        made-up hash — and the check above then says it cannot confirm them."""
        old = _provenance().model_dump()
        del old["gold_sha256"]
        assert SheetProvenance(**old).gold_sha256 is None


# ── the scripts act on it ───────────────────────────────────────

def _row():
    return MatcherDecision(
        gold=sorted(NAMES)[0], candidate="some_candidate",
        gold_description="g", candidate_description="c",
        matcher_says_match=False, score=0.1, kind="near_miss",
    )


def _report(sheet, extraction):
    return subprocess.run(
        [sys.executable, "scripts/report_agreement.py",
         "--sheet", str(sheet), "--extraction", str(extraction)],
        capture_output=True, text=True,
    )


class TestTheReport:

    def test_matching_sources_are_said_to_match(self, tmp_path, traced, extraction):
        sheet = write_decision_sheet([_row()], tmp_path / "s.yaml", traced)
        out = _report(sheet, extraction).stdout
        assert "sources: gold set and extraction both match" in out, out
        assert "judged / unjudged" in out

    def test_a_changed_extraction_is_refused_before_any_figure(
        self, tmp_path, traced, extraction
    ):
        sheet = write_decision_sheet([_row()], tmp_path / "s.yaml", traced)
        extraction.write_text('{"candidates": [], "re_run": true}')
        result = _report(sheet, extraction)
        assert result.returncode == 1
        assert "has changed" in result.stdout
        assert "judged / unjudged" not in result.stdout
        assert "--from-cache --match-on name" in result.stdout

    def test_a_sheet_built_against_other_gold_is_refused(
        self, tmp_path, extraction
    ):
        other = _provenance(
            extraction_sha256=file_sha256(extraction), gold_sha256="f" * 64,
        )
        sheet = write_decision_sheet([_row()], tmp_path / "s.yaml", other)
        result = _report(sheet, extraction)
        assert result.returncode == 1
        assert "gold set has changed" in result.stdout
        assert "judged / unjudged" not in result.stdout


class TestTheJudge:

    def test_a_sheet_that_cannot_be_reported_is_refused_before_any_question(
        self, tmp_path, traced, extraction, monkeypatch, capsys
    ):
        """Judging a sheet the report will refuse is work that can never be
        reported, so the judge checks first, not after the last answer."""
        sheet = write_decision_sheet([_row()], tmp_path / "s.yaml", traced)
        extraction.write_text('{"candidates": [], "re_run": true}')

        def _no_questions(_prompt):
            raise AssertionError("asked a question about an unconfirmed sheet")

        monkeypatch.setattr("builtins.input", _no_questions)
        monkeypatch.setattr(sys, "argv", [
            "judge", "--sheet", str(sheet), "--extraction", str(extraction),
        ])
        assert judge.main() == 1
        assert "has changed" in capsys.readouterr().err
        assert not read_decision_sheet(sheet).decisions[0].judged


class TestTheBuilderRecordsTheGold:

    def test_a_rebuilt_sheet_carries_the_gold_hash(self, tmp_path, monkeypatch):
        """The writer side of #71: a sheet built now records the gold hash,
        and the check accepts it against the same files."""
        import run_instrument_validation as builder

        cache = tmp_path / "stage_a.json"
        cache.write_text(StageAOutput(
            chapter_id="ch02", candidates=[{
                "name": "customer_value", "description": "the customer gets value",
                "claim_type": "definitional",
                "provenance": {"chapter_id": "ch02"},
            }],
        ).model_dump_json())
        monkeypatch.setattr(builder, "STAGE_A_CACHE", cache)
        monkeypatch.setattr(builder, "STAGE_A_RUN_META", tmp_path / "meta.json")
        monkeypatch.setattr(builder, "SHEET", tmp_path / "sheet.yaml")
        monkeypatch.setattr(builder, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(sys, "argv", ["build", "--from-cache"])

        assert builder.main() == 0
        p = read_decision_sheet(tmp_path / "sheet.yaml").provenance
        assert p.gold_sha256 == gold_sha256(NAMES, DESCRIPTIONS)
        assert source_mismatches(p, NAMES, DESCRIPTIONS, cache) == []
