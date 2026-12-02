"""Freeze cycle 8, stream captype round 11a (lander rulings on round 10, 2026-12-02).

- CI 46889273747: the one-word hedges joined the closed list for BURST ends (round 10); a ROW that sets a pure hedge
  (NEARLY, ROUGHLY, APPROXIMATELY: no preposition) directly above the quantity it hedges keeps the qualifier rank it
  had before (video_composer.hedge_above_quantity), on the construct and on the cycle 1-7 builder alike.
- Closed-word burst ends: articles and prepositions bond forward to their noun phrase. Where a prepositional phrase
  sets on no single row, the burst takes the preposition at the end of row 1 above its noun phrase on row 2, both on
  screen at once (video_composer.lead_in_row_legal; caption_construct tier "lead_rows", ranked under a closed burst
  end). On the 37 dev narrations: closed-word burst ends on the one shared list <= 5, none an article, and HOUSED
  INSIDE | THE, THROUGHOUT | THE (x2) are gone."""
import pytest

import test_captype_c8_r3_2026_12_01 as r3
from src import caption_construct as cc, video_composer as vc

CASES = {   # run -> the lead row the construction builds (round 10 cut each at the preposition)
    "run_amber_room_heist_1792801257": "Housed inside / the Catherine Palace,",
    "run_hal_saflieni_hypogeum_1792": "sound throughout / the chambers.",
    "run_singing_colossi_of_memnon_": "famous throughout / the ancient world",
}


def _ends(wide: bool) -> list[tuple[str, str, str]]:
    out = []
    for run in r3.RUNS:
        bursts = r3._delivered(run, wide)[0]
        flat = [w for raw, *_ in bursts for w in raw]
        at = -1
        for (raw, *_), nxt in zip(bursts, bursts[1:]):
            at += len(raw)
            if vc._ends_clause(raw[-1]) or r3._sentence_end(raw[-1]):
                continue
            if vc.caption_closed_end(flat, at):
                out.append((run, " ".join(raw), " ".join(nxt[0][:3])))
    return out


def test_a_pure_hedge_row_above_its_quantity_keeps_the_qualifier_rank():
    assert vc.hedge_above_quantity(["from", "nearly", "1,090", "tonnes"], 2)
    assert vc.hedge_above_quantity(["after", "nearly", "two", "thousand", "years."], 2)
    assert vc.hedge_above_quantity(["been", "nearly", "one-third", "larger"], 2)
    assert not vc.hedge_above_quantity(["about", "40", "km", "across"], 1)       # ABOUT is a preposition
    assert not vc.hedge_above_quantity(["is", "nearly", "complete"], 2)          # no quantity below
    assert not vc._line_break_defect(["from", "nearly", "1,090", "tonnes"], 2)
    assert vc._line_break_defect(["about", "40", "km", "across"], 1)
    assert vc.row_fault_key(("roughly", "280", "feet"), 1)[2] == 1               # the qualifier tier, as before


def test_lead_in_row_shape():
    assert vc.lead_in_row_legal("Housed inside the Catherine Palace,".split(), 2)
    assert vc.lead_in_row_legal("sound throughout the chambers.".split(), 2)
    assert not vc.lead_in_row_legal("throughout the chambers.".split(), 1)        # a preposition alone on a row
    assert not vc.lead_in_row_legal("sound throughout the".split(), 2)             # row 2 ends on a closed word
    assert not vc.lead_in_row_legal("sound throughout the chambers, and".split(), 2)   # row 2 is no one phrase
    assert not vc.lead_in_row_legal("Housed inside the Catherine Palace,".split(), 3)  # an article ends row 1


@pytest.mark.parametrize("wide", r3.RATIOS)
def test_closed_word_burst_ends_at_most_five_and_never_an_article(wide):
    ends = _ends(wide)
    assert len(ends) <= r3.RULED_CLOSED_BURST_ENDS == 5, ends
    assert [e for e in ends if vc._bare(e[1].split()[-1]) in vc._ARTICLES] == [], ends
    assert not [e for e in ends if e[1].split()[-1].lower() in ("inside", "throughout")], ends


def test_the_three_round_10_cases_are_lead_rows_and_recorded():
    for prefix, text in CASES.items():
        run = next(r for r in r3.RUNS if r.startswith(prefix))
        rec = r3._delivered(run, False)[1]
        rows = {e["text"]: e for e in rec.get("lead_rows", [])}
        assert text in rows, (run, rows)
        assert rows[text]["why"]
        assert not any(" / ".join(e["text"].split(" / ")) == text for e in rec.get("closed_end", []))


def test_a_lead_row_ranks_under_a_closed_burst_end_and_over_every_other_fault():
    assert cc.TIERS.index("glue") < cc.TIERS.index("lead_rows") < cc.TIERS.index("lone")


# Lander ruling on round 11a (2026-12-02): lead rows only as the last form fallback, each recorded in
# construct.lead_rows; the 3 known are the ceiling (guard 3), none on 16:9.
RULED_LEAD_ROWS = 3


@pytest.mark.parametrize("wide", r3.RATIOS)
def test_lead_rows_stay_at_the_three_ruled_and_are_recorded(wide):
    rows = [(run, e["text"]) for run in r3.RUNS for e in r3._delivered(run, wide)[1].get("lead_rows", [])]
    assert len(rows) <= (0 if wide else RULED_LEAD_ROWS) == (0 if wide else 3), rows
    if not wide:
        assert sorted(t for _r, t in rows) == sorted(CASES.values()), rows
