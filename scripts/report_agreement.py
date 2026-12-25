#!/usr/bin/env python
"""Report matcher-vs-human agreement once the decision sheet has been judged.

Step one of #10. Run after filling in `human:` on the sheet:

    python scripts/report_agreement.py
    python scripts/report_agreement.py --sheet <path>

Reports observed agreement, Cohen's kappa, and the two disagreement classes
separately — they are not symmetric, and only one of them argues for adopting
a semantic encoder.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from anvikshiki_v4.extraction_gold import load_gold
from anvikshiki_v4.instrument_validation import (
    agreement,
    read_decision_sheet,
    replay_mode,
    source_mismatches,
)

DEFAULT_SHEET = (
    REPO_ROOT / "traces" / "instrument_validation" / "decision_sheet_ch02.yaml"
)
# Where run_instrument_validation.py writes the Stage A output the sheet's
# candidates came from. traces/ is gitignored, so a re-run overwrites it with
# no backup — which is why the report checks it rather than trusting it.
DEFAULT_EXTRACTION = REPO_ROOT / "traces" / "instrument_validation" / "stage_a_ch02.json"
KAPPA_KILL = 0.6   # registered in discussions/instrument-validation-preregistration.md


def _line(label: str, value) -> None:
    print(f"  {label:<34}{value}")


def main() -> int:
    # Parsed rather than assumed. This script took no arguments and read one
    # hardcoded path, so `--sheet <other>` ran silently against the default
    # file and reported figures for a sheet the caller had not named — a
    # report about the wrong artifact, indistinguishable from a report about
    # the right one. `judge_decision_sheet.py` takes `--sheet`; two halves of
    # one instrument have to mean the same thing by it.
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sheet", type=Path, default=DEFAULT_SHEET)
    parser.add_argument(
        "--extraction", type=Path, default=DEFAULT_EXTRACTION,
        help="the Stage A output the sheet was built from",
    )
    args = parser.parse_args()
    sheet = args.sheet

    if not sheet.exists():
        raise SystemExit(
            f"no sheet at {sheet} — run run_instrument_validation.py first"
        )

    loaded = read_decision_sheet(sheet)
    decisions = loaded.decisions
    gold = load_gold()

    try:
        shown = sheet.resolve().relative_to(REPO_ROOT)
    except ValueError:
        shown = sheet
    print(f"sheet: {shown}  ({len(decisions)} rows)\n")

    if loaded.provenance is None:
        print("This sheet records none of the parameters it was built with.")
        print()
        print("The registered protocol requires the model, the candidate count")
        print("and the match mode to be reported alongside every figure, and")
        print("this sheet cannot supply them. It also cannot say which of the")
        print("three modes below chose its rows — and the mode that built the")
        print("sheet decides the SAMPLE, while replaying only re-decides the")
        print("verdict. So the three blocks would not be the equal comparison")
        print("they appear to be.")
        print()
        print("Rebuild it with scripts/run_instrument_validation.py before")
        print("judging. No figure is reported from a sheet of unknown origin.")
        return 1

    p = loaded.provenance
    print("built with")
    _line("match_on", f"{p.matcher.match_on}   ← chose which rows are on the sheet")
    _line("threshold", p.matcher.threshold)
    _line("near misses per gold", p.matcher.near_misses_per_gold)
    _line("extraction model", p.extraction_model)
    _line("candidates / gold", f"{p.candidate_count} / {p.gold_count}")
    _line("extraction sha256", p.extraction_sha256[:12] + "…")
    _line("gold sha256", (p.gold_sha256[:12] + "…") if p.gold_sha256 else "not recorded")
    _line("matched / near miss", f"{p.matched_rows} / {p.near_miss_rows}")
    _line("code version", p.git_commit)
    _line("built at", p.built_at)
    print()

    # The sheet records what it was built from; this is where that record is
    # read. Judgments are stored per (gold, candidate) row, and replaying scores
    # those rows against the gold on disk — so a sheet whose sources have moved
    # would report figures for a pairing that no longer exists anywhere.
    problems = source_mismatches(
        p, gold.names, gold.descriptions, args.extraction,
    )
    if problems:
        print("The sheet's sources could not be confirmed:")
        for problem in problems:
            print(f"  - {problem}")
        print()
        print("No figure is reported from a sheet that cannot be matched to the")
        print("gold set and extraction it was built from. If nothing has been")
        print("judged yet, rebuild it with")
        print(f"  python scripts/run_instrument_validation.py --from-cache "
              f"--match-on {p.matcher.match_on}")
        return 1
    print("sources: gold set and extraction both match what the sheet recorded\n")

    reports = {}
    for mode in ("name", "description", "either"):
        # The sheet's own threshold, not this script's default. Recording a
        # parameter and then replaying under a different one would put the
        # figures back out of correspondence with the sheet they describe.
        replayed = replay_mode(
            decisions, gold.descriptions,
            match_on=mode, threshold=p.matcher.threshold,
        )
        reports[mode] = agreement(replayed)

    for mode, r in reports.items():
        # Naming the builder matters because the modes are not on equal footing:
        # replaying re-decides the verdict for each pair, but the pairs
        # themselves were chosen by whichever mode built the sheet.
        built = "  ← built this sheet" if mode == p.matcher.match_on else ""
        print(f"── match_on = {mode} " + "─" * (44 - len(mode)) + built)
        _line("judged / unjudged", f"{r.judged} / {r.unjudged}")
        if not r.judged:
            print("  nothing judged — no agreement to report\n")
            continue
        _line("observed agreement", f"{r.observed_agreement:.3f}")
        _line(
            "Cohen's kappa",
            f"{r.cohens_kappa:.3f}" if r.cohens_kappa is not None
            else f"undefined — {r.kappa_undefined_reason}",
        )
        _line("both say match", r.both_match)
        _line("both reject", r.both_reject)
        _line("matcher yes / human no", f"{r.matcher_only}   ← precision failure")
        _line("matcher no / human yes", f"{r.human_only}   ← the only encoder evidence")
        print()

    judged_any = any(r.judged for r in reports.values())
    if not judged_any:
        print("Nothing has been judged. No extraction number may be reported.")
        return 1

    print("─" * 62)
    best = max(
        (m for m, r in reports.items() if r.cohens_kappa is not None),
        key=lambda m: reports[m].cohens_kappa,
        default=None,
    )
    if best is None:
        print("No mode produced a defined kappa. Read the observed agreement and")
        print("the disagreement counts directly; the aggregate cannot be summarised.")
        return 1

    k = reports[best].cohens_kappa
    print(f"best-agreeing mode : {best}  (kappa {k:.3f})")

    if k < KAPPA_KILL:
        print(f"\nKAPPA BELOW THE REGISTERED KILL CRITERION ({KAPPA_KILL}).")
        print("The matcher and the human do not agree well enough for the")
        print("matcher's verdicts to stand in for judgment. No extraction number")
        print("is reported from this instrument. That is the finding.")
        return 1

    encoder = reports[best].semantic_encoder_is_indicated
    print(f"\nsemantic encoder indicated : {encoder}")
    if not encoder:
        print("  No human-yes/matcher-no disagreements, so nothing here argues")
        print("  for the ~2GB dependency. Registered in advance: it is not adopted.")

    print("\nInstrument validated. Step two of #10 may proceed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
