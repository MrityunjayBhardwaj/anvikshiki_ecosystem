"""The verbatim-rate report's threshold sweep says which "verbatim" it means (#77).

The verdict table counts a quote that only lost its markdown emphasis as not
invented. The sweep used the span gate's strict check, which refuses that same
quote, and printed "9 / 10 verbatim" under a table saying nothing was absent,
with no way for a reader to tell the two definitions apart. The sweep now
splits the quotes below each threshold into verbatim (the gate's check),
formatting only, absent and empty, and the parts add up.
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import measure_verbatim_rate as m  # noqa: E402


def _row(length, found, verdict):
    return {"name": f"p{length}{verdict}", "section": 0, "quote": "x" * length,
            "length": length, "found": found, "verdict": verdict}


ROWS = [
    _row(30, True, "verbatim"),
    _row(90, True, "verbatim"),
    _row(50, False, "markup"),        # the quote #77 is about
    _row(55, False, "punctuation"),
    _row(60, False, "absent"),
    _row(0, False, "empty"),
]


def _cells(table, t):
    for line in table:
        if re.match(rf"\| {t}( ←incumbent)? \|", line):
            return [c.strip() for c in line.strip("|").split("|")]
    raise AssertionError(f"no row for T={t}")


def _count(cell):
    return int(cell.split(" / ")[0])


def test_a_formatting_only_quote_is_not_counted_verbatim_or_absent():
    cells = _cells(m.threshold_sweep(ROWS), 80)
    _, below, verbatim, formatting, absent, empty, _ = cells
    assert below.startswith("5 / 6")
    assert verbatim.startswith("1 / 5")      # only the 30-char exact quote
    assert formatting.startswith("2 / 5")    # markup + punctuation
    assert absent.startswith("1 / 5")
    assert empty.startswith("1 / 5")


def test_the_parts_add_up_to_below_t_at_every_threshold():
    table = m.threshold_sweep(ROWS)
    for t in m.SWEEP:
        _, below, *parts, _ = _cells(table, t)
        if _count(below) == 0:
            assert parts == ["—"] * 4
        else:
            assert sum(_count(p) for p in parts) == _count(below), t


def test_the_header_names_which_check_each_column_uses():
    text = "\n".join(m.threshold_sweep(ROWS))
    assert "verbatim (gate accepts)" in text
    assert "formatting only (gate refuses)" in text
    assert "whitespace aside" in text


def test_the_report_carries_the_sweep():
    """The table is built by the function above, not by a second copy."""
    import inspect
    assert "threshold_sweep(rows)" in inspect.getsource(m.report)
