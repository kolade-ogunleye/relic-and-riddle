"""Design freeze cycle 5, FIGURES stream: the class measures of docs/reviews/freeze-system-2026-11-15/corpus run on
committed fixtures, so no class reopens silently (the corpus scripts run the same measures over every dev run).

Invariants, never pinned pixels: one figure rule on every stated quantity (rulings 3 and R8-8); no label on another;
the cross-section's blocks as groups with each leader on its own figure; a derived figure only with its recorded
derivation (lander ruling 2026-11-26); the 9:16 scale drawing's share of the graphics box; the then-and-now divider
drawn hard and its markers' fade over before the divider is near.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from src import figure_gate, figures, graphics

CORPUS = Path(__file__).resolve().parents[1] / "docs" / "reviews" / "freeze-system-2026-11-15" / "corpus"
sys.path.insert(0, str(CORPUS))
import figures_corpus as fc  # noqa: E402
import figures_measures as fm  # noqa: E402


@pytest.fixture(autouse=True)
def _rushmore_head_drawable(monkeypatch):
    """Changed pin, r4 fixes C lander D1 (2026-12-19): the Mount Rushmore head is out of selection (it fails the
    likeness gate) but keeps its data and drawing; these rules are pinned on its sourced figure (the Colossi, 60 ft),
    so it is selectable here."""
    from src import reference_facts
    monkeypatch.setattr(reference_facts, "INACTIVE", frozenset())

# the three signed scale facts of the dev corpus (a metre depth, a foot length, an exact foot height) and stress facts
FACTS = [
    {"value": 327.0, "unit": "m", "dimension": "depth", "subject": "Wieliczka Salt Mine", "approximate": True},
    {"value": 138.0, "unit": "ft", "dimension": "length", "subject": "Unfinished obelisk", "approximate": True},
    {"value": 60.0, "unit": "ft", "dimension": "height", "subject": "Colossi of Memnon", "approximate": False},
    fc.SCALE_FIXTURES[0], fc.SCALE_FIXTURES[2], fc.SCALE_FIXTURES[8],
]
SECTIONS = [fc.SECTION_FIXTURES[0], fc.SECTION_FIXTURES[2]]
TALL = (1080, 1920)


# Review N11 (freeze c7 round 3): the evidence that signs these fixtures' comparisons comes from a source independent
# of the drawing: each fact stated with the published reference it is compared with (the reference's own source) and
# the comparison worked by hand (checked by test_c7_n11_the_independent_evidence_is_its_own_arithmetic), never from
# graphics.scale_statement, so a drawing that derives a wrong figure finds it unsigned and withholds it.
REFERENCE_PUBLISHED = {   # (value, unit): the published figures, as their sources state them
    "great pyramid": (146.5, "m"),        # egymonuments.gov.eg: the Great Pyramid's original height
    "statue of liberty": (305.0, "ft"),   # nps.gov/stli: ground to torch tip
    "rushmore": (60.0, "ft"),             # nps.gov/moru: each head
}
INDEPENDENT_EVIDENCE = {
    "Wieliczka Salt Mine": ("The mine goes down about 327 m; the Great Pyramid stood 146.5 m, so the mine is about "
                            "181 m deeper than the pyramid was tall.", ("great pyramid", "difference", 181)),
    "Unfinished obelisk": ("The obelisk would have been about 138 ft long; the Statue of Liberty is 305 ft to its "
                           "torch tip, about 2 times as long.", ("statue of liberty", "ratio", 2)),
    "Colossi of Memnon": ("The Colossi stand 60 ft, nearly the same as a 60 ft head of Mount Rushmore.",
                          ("rushmore", "ratio", 1)),
    "Derinkuyu underground city": ("Derinkuyu goes about 280 ft down; the Statue of Liberty is 305 ft, about 25 ft "
                                   "more.", ("statue of liberty", "difference", 25)),
    "Kailasa Temple": ("Kailasa Temple rises about 107 ft; the Statue of Liberty is 305 ft, about 3 times as tall.",
                       ("statue of liberty", "ratio", 3)),
    "Well": ("The well goes about 20 m down; a 60 ft (18.3 m) Rushmore head is about 1.7 m less.",
             ("rushmore", "difference", 1.7)),
}


def _signing_texts(fact):
    """The independent evidence for one fixture fact (INDEPENDENT_EVIDENCE): the texts a run's facts would carry."""
    return [INDEPENDENT_EVIDENCE[fact["subject"]][0]] if fact["subject"] in INDEPENDENT_EVIDENCE else []


def test_c7_n11_the_independent_evidence_is_its_own_arithmetic():
    """Each evidence text's comparison is worked from the fact and the published reference alone (no renderer call)."""
    for f in FACTS:
        text, (ref, rule, stated) = INDEPENDENT_EVIDENCE[f["subject"]]
        rv, ru = REFERENCE_PUBLISHED[ref]
        ref_in_unit = rv if f["unit"] == ru else (rv / 3.28084 if f["unit"] == "m" else rv * 3.28084)
        if rule == "difference":
            assert abs(abs(f["value"] - ref_in_unit) - stated) <= 0.51, (f, ref_in_unit)
        else:
            assert round(max(f["value"], ref_in_unit) / min(f["value"], ref_in_unit)) == stated, f
        assert stated == 1 and "nearly the same" in text or str(stated) in text, (stated, text)


@pytest.fixture(scope="module")
def records(tmp_path_factory):
    work = tmp_path_factory.mktemp("c5_figures")
    jobs = [{"run": f"fact{k}", "kind": "scale", "input": f, "palette": None, "narration": "", "source": "FIXTURE",
             "evidence": _signing_texts(f)} for k, f in enumerate(FACTS)]
    jobs += [{"run": f"section{k}", "kind": "section", "input": s, "palette": None, "narration": "",
              "source": "FIXTURE"} for k, s in enumerate(SECTIONS)]
    # freeze c7 (review N2): drawn under the PRODUCTION evidence rule (the test-only opt-out off): the comparisons
    # these tests read hold because the evidence signs them, never because the check is skipped
    token = graphics._SCALE_EVIDENCE_TEST_OPT_OUT.set(False)
    try:
        return [fc.capture_one(job, fmt, work) for job in jobs for fmt in fc.formats(job["kind"])]
    finally:
        graphics._SCALE_EVIDENCE_TEST_OPT_OUT.reset(token)


def _fails(rows):
    return [r for r in rows if r[4] == "FAIL"]


def test_every_graphic_is_drawn_or_refused_on_the_record(records):
    assert not [r["error"] for r in records if r.get("error")]
    assert all(r.get("drawn") or r.get("refused") for r in records)


def test_stated_quantities_take_the_one_figure_rule(records):
    tok = fm.tokens(graphics, None)
    rows = [row for r in records for row in fm.quantity_rows(r, tok)]
    assert not _fails(rows), _fails(rows)
    # the floor of a depth is the fact itself: drawn as a stated quantity (never on the ruler path) or recorded
    for r in records:
        if r["kind"] == "scale" and r["input"]["dimension"] == "depth" and r.get("drawn"):
            names = {e["name"] for e in r["elements"]}
            if r["format"] in fm.COMPACT_FORMATS:
                # FX-MOTION rounds 4/5b (lander ruling): the Reel's compact form states the depth once, in its
                # heading, never again at the floor; the heading's figure is the fact (its value, in the figure face)
                heads = [e for e in r["elements"] if e["name"] == "figure"]
                value = f"{r['input']['value']:,.0f}"
                assert "floor_figure" not in names, (r["run"], r["format"])
                assert any(value in e["text"] for e in heads), (r["run"], [e["text"] for e in heads], value)
                continue
            dropped = [o for o in r["omissions"] if "floor figure" in str(o.get("omitted"))]
            assert "floor_figure" in names or dropped, (r["run"], r["format"])


def test_no_label_stands_on_another(records):
    rows = [row for r in records for row in fm.collision_rows(r)]
    assert not _fails(rows), _fails(rows)


def test_section_blocks_are_groups_and_leaders_end_on_their_own_figures(records):
    secs = [r for r in records if r["kind"] == "section"]
    rows = [row for r in secs for row in fm.section_rows(r)]
    assert not _fails(rows), _fails(rows)
    for r in secs:
        assert r["layout"] and not graphics.section_layout_faults(r["layout"]), (r["run"], r["format"])
        assert len(r["layout"]["leaders"]) == len(r["input"]["levels"])


def test_derived_figures_carry_their_derivation_or_are_withheld(records):
    rows = [row for r in records for row in fm.derived_rows(r)]
    assert not _fails(rows), _fails(rows)
    for r in records:
        if r["kind"] != "scale" or not r.get("drawn"):
            continue
        lay = r["layout"]
        if lay["derived"] is not None:
            assert not figures.derivation_faults(lay["derived"], lay["labelled"])
            row = {"row": "comparison", "landmark": "", "subject": "", "subject_name": "", "landmark_name": ""}
            assert not figure_gate.derived_faults("meaning1", "", dict(lay["derived"], row=row),
                                                  {"scale_fact": r["input"]})
        else:
            assert lay["derived_withheld"] and any("derived figure" in str(o.get("omitted")) for o in r["omissions"])


def test_tall_scale_drawing_takes_its_share_of_the_graphics_box(records):
    rows = [row for r in records for row in fm.share_rows(r)]
    assert rows and not _fails(rows), _fails(rows)


def test_derivation_rule():
    a = figures.operand("subject", "Mine", "327 M", 327, "M", True, "scale_fact")
    b = figures.operand("reference", "Pyramid", "146 M", 146, "M", True, "https://example.org/pyramid")
    rec = figures.derivation("difference", [a, b], "181", "ABOUT 181 M")
    assert rec["result"] == 181 and rec["hedged"] and not figures.derivation_faults(rec, ["subject", "reference"])
    assert figures.derivation_faults(dict(rec, text="181 M"))                      # hedged unless exact
    assert figures.derivation_faults(dict(rec, shown="183"))                       # the arithmetic
    assert figures.derivation_faults(rec, ["subject"])                             # an operand not labelled
    assert figures.derivation_faults(dict(rec, rule="product"))                    # difference, ratio or sum only
    assert figures.derivation_faults(dict(rec, operands=[a, dict(b, source="")]))  # every operand sourced
    assert figures.derivation_faults(None)
    exact = figures.derivation("difference", [dict(a, approximate=False), dict(b, approximate=False)], "181", "181 M")
    assert not exact["hedged"] and not figures.derivation_faults(exact)
    with pytest.raises(ValueError):
        figures.derivation("product", [a, b], "1", "x")


def test_a_derived_figure_is_computed_from_the_signed_values_and_rounded_once():
    """TRUTH (lander ruling 2026-11-26): the arithmetic is on the signed source values, rounded once for display;
    never on the operands as rounded for drawing (a 20 m well against a 60 ft landmark drew 'ABOUT 2.0 M' for a true
    1.71 m gap)."""
    well = figures.operand("subject", "Well", "20 M", 20.0, "M", True, "scale_fact")
    mark = figures.operand("reference", "Landmark", "18 M", 60 / 3.28084, "M", True, "https://example.org/landmark")
    good = figures.derivation("difference", [well, mark], "1.7", "ABOUT 1.7 M")
    assert abs(good["result"] - 1.712) < 1e-3 and good["hedged"] and not figures.derivation_faults(good)
    assert figures.derivation_faults(figures.derivation("difference", [well, mark], "2.0", "ABOUT 2.0 M"))
    # an operand recorded at its drawn rounding (18, not 18.288) does not state the source: the gate refuses it
    fact = {"value": 20.0, "unit": "m", "dimension": "depth", "subject": "Well", "approximate": True}
    feet = 20.0 * 3.28084
    ref = graphics.pick_reference(feet)
    st = graphics.scale_statement(fact, feet, ref[0], ref[1], True)
    rec = st["derivation"]
    assert not figure_gate.derived_faults("bracket", st["note"], rec, {"scale_fact": fact})
    true = abs(20.0 - ref[1] / 3.28084)
    assert abs(rec["result"] - true) < 1e-4 and figures.rounded_once(rec["shown"], true)
    assert all(rec["shown"] in t for t in (st["note"], st["lines"][rec and st["derived_line"]]))
    rounded = dict(rec, operands=[rec["operands"][0], dict(rec["operands"][1], value=round(ref[1] / 3.28084))])
    assert figure_gate.derived_faults("bracket", st["note"], rounded, {"scale_fact": fact})
    assert figures.rounded_once("180", 180.39) and not figures.rounded_once("181", 180.39)
    assert not figures.rounded_once("2.0", 1.712) and figures.rounded_once("2", 1.712)
    # the measure the corpus runs (docs/.../corpus/fig_derived.py), on its own arithmetic
    assert fm.truth_fault("difference", "ABOUT 2.0 M", "2.0", {"20", "18"}, 20.0, 18.288)
    assert not fm.truth_fault("difference", "ABOUT 1.7 M", "1.7", {"20", "18"}, 20.0, 18.288)
    assert fm.truth_fault("ratio", "about 3 times as tall", "3", {"138", "305"}, 138.0, 305.0)
    assert not fm.truth_fault("ratio", "about 2 times its length.", "2", {"138", "305"}, 138.0, 305.0)
    assert fm.truth_fault("ratio", "nearly the same height.", "", set(), 100.0, 150.0)


def test_gate_recomputes_a_derived_comparison():
    fact = FACTS[0]
    feet = fact["value"] * 3.28084
    ref = graphics.pick_reference(feet)
    st = graphics.scale_statement(fact, feet, ref[0], ref[1], True)
    rec = st["derivation"]
    assert st["note"] == rec["text"] and rec["rule"] == "difference"
    assert not figure_gate.derived_faults("bracket", st["note"], rec, {"scale_fact": fact})
    assert figure_gate.derived_faults("bracket", st["note"], rec, {"scale_fact": dict(fact, value=300.0)})
    assert figure_gate.derived_faults("bracket", "ABOUT 999 M", rec, {"scale_fact": fact})
    assert figure_gate.derived_faults("bracket", st["note"], None, {"scale_fact": fact})    # fail closed
    bare = graphics.scale_statement(fact, feet, ref[0], ref[1], True, derive=False)
    assert bare["derivation"] is None and not any(str(round(rec["result"])) in ln for ln in bare["lines"])


def test_label_stack_holds_its_gap_or_says_it_cannot():
    assert graphics.label_stack([0.0, 0.0, 0.0], [50.0] * 3, 0.0, 160.0, 20.0, hold=True) is None
    tops = graphics.label_stack([0.0, 0.0, 0.0], [50.0] * 3, 0.0, 200.0, 20.0, hold=True)
    assert tops is not None and all(b - a >= 70.0 - 1e-6 for a, b in zip(tops, tops[1:]))


def test_every_axis_figure_is_drawn_or_recorded_as_yielded(records):
    """RECORDS (freeze cycle 5): an axis figure the ruler implies (every multiple of its step inside the drawing) is
    drawn or recorded with its rule (the 9:16 Wieliczka '300' and the cross-section's tick by its deepest level were
    left out with no record); an axis figure never crosses title-safe (the 16:9 '1,250' past a 1,073 ft floor)."""
    rows = [row for r in records for row in fm.axis_yield_rows(r)]
    assert not _fails(rows), _fails(rows)
    for r in records:
        for y in (r.get("layout") or {}).get("axis_yielded") or []:
            assert y["rule"] == graphics.AXIS_YIELD_RULE and y["reason"] and y["text"]
    sec = [row for r in records if r["kind"] == "section" for row in fm.section_rows(r)]
    assert not [x for x in _fails(sec) if "outside the text box" in x[3]]
    # with a ledger open the yield is on it, named with its rule; without one the drawing is still made
    from src.refusal import collecting
    with collecting() as rows_:
        graphics.yield_axis_figure("scale x.mp4", "300", "it would crowd the floor's stated figure")
    assert rows_ and rows_[0]["omitted"] == "the axis figure 300" and rows_[0]["rule"] == graphics.AXIS_YIELD_RULE
    graphics.yield_axis_figure("scale x.mp4", "300", "no ledger: logged, not refused")


def test_a_region_line_that_yields_is_recorded():
    from src.refusal import collecting
    lay = graphics.MarkerLayout("pin", (540.0, 900.0), (("OUADANE", (540.0, 780.0), "ms"),), 60,
                                (480.0, 730.0, 600.0, 780.0), "above", None, (520.0, 830.0, 560.0, 900.0))
    why: list = []
    out = graphics.with_region_line(lay, "ADRAR PLATEAU, MAURITANIA", *TALL, lay.label_box, why)
    assert out is lay and why and why[-1] == graphics.LAST_REGION_LINE["reason"]
    with collecting() as rows_:
        graphics.yield_part("map m.mp4", "the region line ADRAR PLATEAU, MAURITANIA", graphics.REGION_YIELD_RULE,
                            why[-1])
    assert rows_ and rows_[0]["rule"] == graphics.REGION_YIELD_RULE
    rec = {"run": "r", "kind": "map", "format": "916", "elements": [{"text": "OUADANE"}], "drawn": True,
           "omissions": rows_}
    assert fm.region_line_rows(rec, "ADRAR PLATEAU, MAURITANIA")[0][4] == "RECORDED"
    assert fm.region_line_rows(dict(rec, omissions=[]), "ADRAR PLATEAU, MAURITANIA")[0][4] == "FAIL"


SWEEP_M = [1.75, 2, 3, 4.6, 5, 6, 6.5, 7, 8, 9, 10, 12, 15, 17, 18, 19, 20, 21, 22, 25, 28, 30, 32.6, 35, 40, 42, 45, 50,
           55, 60, 70, 80, 85, 90, 93, 96, 100, 110, 120, 130, 140, 146, 147, 150, 160, 180, 200, 220, 250, 280, 300,
           327, 350, 400, 450]
SWEEP_FT = [6, 8, 10, 11.5, 15, 18, 20, 25, 30, 40, 45, 50, 55, 58, 60, 62, 65, 66, 70, 80, 90, 100, 107, 120, 138, 150,
            180, 200, 250, 280, 300, 305, 310, 330, 350, 400, 455, 470, 481, 500, 600, 700, 800, 1000, 1073, 1200, 1400,
            1500]


def _stated(note: str):
    import re
    m = re.search(r"([\d,]+(?:\.(\d+))?)\s*(FT|M)\b(?:\s+(\d+)\s*IN)?", note or "", re.I)
    if not m:
        inch = re.search(r"(\d+)\s*IN\b", note or "", re.I)      # review 3: a sub-foot gap in inches alone
        return (int(inch.group(1)) / 12, 1 / 12) if inch else None
    v, step = float(m.group(1).replace(",", "")), 10 ** -len(m.group(2) or "")
    if m.group(4) is not None:
        v, step = v + float(m.group(4)) / 12, 1 / 12
    return v, step


def test_every_derived_figure_over_the_rules_domain_is_true_to_the_signed_values():
    """Review D1 (freeze cycle 5, the reviewer's 594-case sweep): over every metre and foot value x depth / height /
    length x hedged / exact, a depth's drawn gap is within half its last stated digit of the gap between the SIGNED
    values (the fact, the reference file's figure), never 'about 0' for a gap (that is 'nearly level'), and a ratio
    is the comparison rule on the signed values; computed here from the inputs, never from the drawn operands."""
    import re
    false, zero, ratios, n = [], [], [], 0
    for unit, vals in (("m", SWEEP_M), ("ft", SWEEP_FT)):
        for v in vals:
            for dim in ("depth", "height", "length"):
                for approx in (True, False):
                    fact = {"value": float(v), "unit": unit, "dimension": dim, "subject": "Subject",
                            "approximate": approx}
                    feet = v * (3.28084 if unit == "m" else 1.0)
                    ref = graphics.pick_reference(feet)
                    if not ref:
                        continue
                    n += 1
                    k = graphics.per_ft(graphics.lead_unit(fact))
                    st = graphics.scale_statement(fact, feet, ref[0], ref[1], dim == "depth")
                    if dim == "depth":
                        true = abs(ref[1] - feet) * k
                        got = _stated(st["note"])
                        if got is None:
                            assert "LEVEL" in str(st["note"]), (v, unit, st["note"])
                            continue
                        if got[0] == 0:
                            zero.append((v, unit, st["note"]))
                        if abs(got[0] - true) > 0.5 * got[1] + 1e-9:
                            false.append((v, unit, ref[0], st["note"], round(true, 3)))
                    else:
                        big, small = max(ref[1], feet) * k, min(ref[1], feet) * k
                        want = "near" if big / small < 1.1 else figures.comparison_ratio(big, small)
                        text = " ".join(st["lines"])
                        m = re.search(r"about ([\d.]+) times", text, re.I)
                        drawn = "near" if "nearly" in text.lower() else m.group(1) if m else None
                        if drawn != want:
                            ratios.append((v, unit, dim, ref[0], drawn, want))
    # changed pin, r4 fixes C lander D2: the person stands in up to 4x smaller where no landmark fits (17.25-23 ft)
    assert n == 606
    assert not false and not zero and not ratios, (false[:5], zero[:5], ratios[:5])


def test_the_answer_is_one_step_above_the_drawings_other_figures_and_no_bracket_stands_alone(records):
    """FIG-09: the subject's own figure is larger than the landmark's figure and the bracket's; review D5: no axis
    figure is larger than a stated quantity on the drawing; review D4: a depth's comparison is not withheld for these
    ordinary inputs; review D2: on a video depth drawing the
    landmark's height is not set beside the depth ruler (the line of meaning states it)."""
    rows = [row for r in records for row in fm.hierarchy_rows(r)]
    assert not _fails(rows), _fails(rows)
    for r in records:
        if r["kind"] != "scale" or not r.get("drawn"):
            continue
        names = {e["name"] for e in r["elements"]}
        figs = [x["px"] for e in r["elements"] if e["name"] in fm.SUBJECT_FIGURE + fm.OTHER_FIGURES
                for x in e["runs"] if any(ch.isdigit() for ch in x["text"])]
        axis = [x["px"] for e in r["elements"] if fm.RULER_ROLE.match(e["name"]) for x in e["runs"]]
        if r["format"] != "169":       # D5 is the 9:16 size system (16:9 labels: FIG-06 phase 2, hand-back)
            assert not figs or not axis or max(axis) <= min(figs), (r["run"], r["format"], axis, figs)
        if r["input"]["dimension"] == "depth":
            lay = r["layout"]
            if r["format"] != "slide":      # the video drawings: never withheld for these inputs (review D4)
                assert lay["derived"] is not None, (r["run"], r["format"], r["omissions"])
                # the Reel's compact form (no line of meaning) names its landmark in its legend row (its name, then
                # its figure), never beside the depth ruler (FX-MOTION round 4, lander ruling)
                legend = r["format"] in fm.COMPACT_FORMATS and any(n.startswith("ref_name") for n in names)
                assert ("ref_label" not in names or legend) and "reference" in lay["labelled"], (r["run"], names)
            elif lay["derived"] is None:     # the slide room (open, hand-back): withheld only on the record, and then
                assert any("derived figure" in str(o.get("omitted")) for o in r["omissions"])   # no orphan figure
                assert "bracket" not in names


MUTATION_CASES = [   # (value, unit, dimension): a depth in metres, a small metre gap, feet, a ratio, a feet-and-inches gap
    (327.0, "m", "depth"), (20.0, "m", "depth"), (1073.0, "ft", "depth"), (28.0, "m", "height"), (470.0, "ft", "depth"),
]


def _case(v, unit, dim):
    fact = {"value": v, "unit": unit, "dimension": dim, "subject": "Subject", "approximate": True}
    feet = v * (3.28084 if unit == "m" else 1.0)
    ref = graphics.pick_reference(feet)
    st = graphics.scale_statement(fact, feet, ref[0], ref[1], dim == "depth")
    u = graphics.lead_unit(fact)
    per = graphics.per_ft(u)
    from src.reference_facts import reference_by_label, stated_figures
    stated = stated_figures(reference_by_label(ref[0]), u)
    fig, metric = graphics.scale_figure(fact, feet, dim == "depth")
    op_drawn = {n for t in (fig, metric, *(c[1] for c in stated)) for n in fm._numbers(t)}
    return fact, feet, ref, st, u, v if (unit == "m") == (u == "M") else feet * per, ref[1] * per, op_drawn


def _bump(text, shown):
    """`text` with its derived figure one last digit off (a feet-and-inches figure: one inch)."""
    import re
    if " IN" in shown.upper():
        m = re.search(r"(\d+) (IN|in)\b", text)
        return text[:m.start(1)] + str(int(m.group(1)) + 1) + text[m.end(1):]
    dp = len(shown.partition(".")[2])
    return text.replace(shown.lower() if shown.lower() in text else shown,
                        f"{float(shown.replace(',', '')) + 10 ** -dp:,.{dp}f}", 1)


@pytest.mark.parametrize("v,unit,dim", MUTATION_CASES)
def test_every_guard_catches_a_derived_figure_one_digit_off(v, unit, dim):
    """Review 2 (N2): a drawn figure changed by one last digit (the bracket, the line of meaning, a feet-and-inches gap,
    a ratio) is caught by the drawn-figure gate and the corpus measure; the record changed with it by
    figures.derivation_faults too. The unmutated drawing passes all three."""
    import copy
    fact, feet, ref, st, u, s_true, r_true, op_drawn = _case(v, unit, dim)
    d, pay = st["derivation"], {"scale_fact": fact}
    line = st["lines"][st["derived_line"]]
    shown = d["shown"]
    texts = [("meaning1", line)] + ([("bracket", st["note"])] if st["note"] else [])
    d_cmp = _row(st, st["derived_line"], fact, ref[0])            # review 3c: the comparison row's own record
    for name, t in texts:                                       # the control: nothing faults
        assert not figure_gate.derived_faults(name, t, d_cmp, pay), (name, t)
        assert not fm.truth_fault(d["rule"], t, shown, op_drawn, s_true, r_true, u), (name, t)
    for name, t in texts:                                       # the drawing one digit off, its record unchanged
        bad = _bump(t, shown if " IN" not in shown.upper() else shown)
        assert bad != t
        assert figure_gate.derived_faults(name, bad, d_cmp, pay), (name, bad)
        assert fm.truth_fault(d["rule"], bad, shown, op_drawn, s_true, r_true, u), (name, bad)
    rec = copy.deepcopy(d)                                      # the record off with it
    rec["shown"] = _bump(shown, shown) if " IN" in shown.upper() else _bump(shown, shown)
    assert figures.derivation_faults(rec) and figure_gate.derived_faults("meaning1", line, dict(rec, row=d_cmp["row"]),
                                                                         pay)


@pytest.mark.parametrize("v,unit,dim", MUTATION_CASES)
def test_a_word_form_is_a_derived_claim_with_its_threshold(v, unit, dim):
    """Review 2 (N2): "nearly level" / "nearly the same" state no number but are derived claims: each record carries
    its threshold and all three guards refuse the form where the signed values do not meet it."""
    import copy
    fact, feet, ref, st, u, s_true, r_true, op_drawn = _case(v, unit, dim)
    d, pay = st["derivation"], {"scale_fact": fact}
    word = copy.deepcopy(d)
    word.update(shown="", text="nearly the same" if d["rule"] == "ratio" else "NEARLY LEVEL",
                form_limit=figures.NEAR_RATIO if d["rule"] == "ratio" else graphics.LEVEL_GAP[u])
    said = "is nearly the same height." if d["rule"] == "ratio" else "would reach nearly to the surface."
    assert figures.derivation_faults(word)
    row = _row(st, st["derived_line"], fact, ref[0])["row"]
    assert figure_gate.derived_faults("meaning1", said, dict(word, row=row), pay)
    assert fm.truth_fault(d["rule"], said, "", op_drawn, s_true, r_true, u)
    # and a word form drawn where the record states a number
    assert figure_gate.derived_faults("meaning1", said, dict(d, row=row), pay)
    # a word form with no threshold recorded is refused
    assert figures.derivation_faults({k: v_ for k, v_ in word.items() if k != "form_limit"})


def test_the_landmark_is_drawn_as_its_signed_figure_and_the_arithmetic_adds_up():
    """Review 2 (N1, ruling R1): the landmark is drawn as the reference statement's own figure at its precision
    ('146.5 m', never the rounding '146 m'), judged like any drawn number (no meaning / ref_label exemption); a gap
    from a reference its own file calls rounded is hedged (N4); 11.5 in and over carry into the foot (N6)."""
    fact = {"value": 147.0, "unit": "m", "dimension": "depth", "subject": "S", "approximate": True}
    feet = 147 * 3.28084
    ref = graphics.pick_reference(feet)
    st = graphics.scale_statement(fact, feet, ref[0], ref[1], True)
    assert "146.5 m" in st["lines"][0] and "0.5 m" in st["lines"][1]
    assert figure_gate.derived_faults("meaning0", st["lines"][0].replace("146.5", "146"),
                                      _row(st, 0, fact, ref[0]), {"scale_fact": fact})
    assert not figure_gate.DERIVED.match("meaning0") and not figure_gate.DERIVED.match("ref_label")
    # review 3 (scope ruling): judged against the reference only on the scale graphic's own landmark labels
    from src.reference_facts import reference_by_label
    assert figure_gate.landmark_faults("146 M", reference_by_label(ref[0]))
    assert not figure_gate.landmark_faults("146.5 M", reference_by_label(ref[0]))
    exact = {"value": 200.0, "unit": "ft", "dimension": "depth", "subject": "S", "approximate": False}
    r = graphics.pick_reference(200.0)
    assert graphics.scale_statement(exact, 200.0, r[0], r[1], True)["derivation"]["hedged"]   # Liberty: rounded
    from src.reference_facts import measurement_text
    assert measurement_text(11.97).startswith("12 FT 0 IN") and " 12 IN" not in measurement_text(48.04 - 36)


def _scale_run(tmp_path, fact, rows):
    """A run dir whose scale graphic's sidecar draws `rows` [(name, text, record)] (the production gate reads it)."""
    import json
    d = tmp_path / f"run_{abs(hash(str(rows))) % 10 ** 8}"
    (d / "graphics").mkdir(parents=True)
    els = [{"name": n, "text": t, "planned": 7.0, **({"derived": r} if r else {})} for n, t, r in rows]
    (d / "graphics" / "graphic_scale.mp4.contrast.json").write_text(json.dumps({"elements": els}), encoding="utf-8")
    return figure_gate.check_run(d, {"scale_fact": fact})["faults"]


def _row(st, line, fact, ref_label):
    """A row's record as the renderer writes it (review 3c: the derivation with the row's own role)."""
    return dict(st["derivation"], row=graphics.meaning_row_record(st, line, fact, ref_label))


def _statement_rows(fact):
    feet = fact["value"] * (3.28084 if fact["unit"] == "m" else 1.0)
    ref = graphics.pick_reference(feet)
    st = graphics.scale_statement(fact, feet, ref[0], ref[1], fact["dimension"] == "depth")
    rows = [(f"meaning{k}", t, _row(st, k, fact, ref[0])) for k, t in enumerate(st["lines"])]
    if st["note"] and fact["dimension"] == "depth":
        rows.append(("bracket", st["note"], st["derivation"]))
    return st, rows


W327 = {"value": 327.0, "unit": "m", "dimension": "depth", "subject": "Wieliczka Salt Mine", "approximate": True}
A138 = {"value": 138.0, "unit": "ft", "dimension": "length", "subject": "Unfinished obelisk", "approximate": True}


def test_the_production_gate_judges_every_drawn_form_of_a_derived_figure(tmp_path):
    """Review 3 (B1, B2, N10), at figure_gate.check_run: a word form over a numeric record (no digit on the row), a
    hedge dropped on the drawing (line, bracket, ratio, the subject's figure), a unit swapped on the derived figure each
    fail in production; the drawing as made passes."""
    st, rows = _statement_rows(W327)
    assert _scale_run(tmp_path, W327, rows) == []
    rec = st["derivation"]
    bad = {
        "word form over a numeric record": [("meaning1", "would reach nearly to the surface.", rec)],
        "line hedge dropped": [("meaning1", "would vanish 181 m deep.", rec)],
        "bracket hedge dropped": [("bracket", "181 M", rec)],
        "unit swapped": [("meaning1", "would vanish about 181 ft deep.", rec)],
        "landmark figure off": [("meaning0", "The Great Pyramid, 146.6 m,", rec)],
    }
    for why, mutated in bad.items():
        assert _scale_run(tmp_path, W327, mutated), why
    st_a, rows_a = _statement_rows(A138)
    assert _scale_run(tmp_path, A138, rows_a) == []
    ra = st_a["derivation"]
    for why, mutated in {"ratio hedge dropped": [("meaning2", "stands 2 times its length.", ra)],
                         "subject hedge dropped": [("meaning0", "Unfinished obelisk: 138 ft long.", ra)],
                         "landmark hedge dropped": [("meaning1", "The Statue of Liberty, 305 ft,", ra)],
                         "word form over a numeric ratio": [("meaning2", "stands nearly its length.", ra)]}.items():
        assert _scale_run(tmp_path, A138, mutated), why


@pytest.mark.parametrize("fact,good,bad", [
    ({"value": 1073.0, "unit": "ft", "dimension": "depth", "subject": "S", "approximate": True}, "ABOUT 481 FT",
     ["ABOUT 482 FT", "481 FT"]),
    ({"value": 280.0, "unit": "ft", "dimension": "depth", "subject": "S", "approximate": True}, "ABOUT 305 FT",
     ["ABOUT 306 FT", "305 FT"]),
    ({"value": 85.0, "unit": "m", "dimension": "depth", "subject": "S", "approximate": True}, "ABOUT 93 M", ["94 M"]),
    ({"value": 20.0, "unit": "m", "dimension": "depth", "subject": "S", "approximate": True}, "18.3 M", ["18.4 M"]),
    (W327, "146.5 M", ["146.6 M", "146 M"]),
])
def test_a_landmark_or_legend_figure_is_its_stated_figure_or_its_correct_hedged_rounding(tmp_path, fact, good, bad):
    """Review 3 (B3), at check_run: a scale graphic's landmark label or slide legend is a figure its reference states
    (hedged where it hedges it) or the file's value correctly rounded and hedged; never the 2 % conversion tolerance."""
    assert _scale_run(tmp_path, fact, [("ref_label", good, None)]) == []
    for b in bad:
        assert _scale_run(tmp_path, fact, [("ref_label", b, None)]), b
    from src.reference_facts import reference_by_label
    feet = fact["value"] * (3.28084 if fact["unit"] == "m" else 1.0)
    ref = reference_by_label(graphics.pick_reference(feet)[0])
    unit = graphics.lead_unit(fact)
    assert not fm.landmark_fault(good, ref, unit) and all(fm.landmark_fault(b, ref, unit) for b in bad)


def test_a_word_forms_limit_is_the_rules_constant_never_the_records(tmp_path):
    """Review 3 (B4): a record carrying a bogus limit cannot pass "NEARLY LEVEL" on a 181 m gap or "nearly the same"
    on a ratio of 1.53."""
    import copy
    st, _rows = _statement_rows(W327)
    level = copy.deepcopy(st["derivation"])
    level.update(shown="", text="NEARLY LEVEL", form_limit=1e9)
    assert figures.derivation_faults(level)
    assert _scale_run(tmp_path, W327, [("meaning1", "would reach nearly to the surface.", level)])
    tower = {"value": 28.0, "unit": "m", "dimension": "height", "subject": "Tower", "approximate": False}
    st_t, _ = _statement_rows(tower)
    same = copy.deepcopy(st_t["derivation"])
    same.update(shown="", text="nearly the same", form_limit=2.0)
    assert figures.derivation_faults(same)
    assert _scale_run(tmp_path, tower, [("meaning2", "is nearly the same height.", same)])
    assert graphics.LEVEL_GAP is figures.LEVEL_LIMITS


def test_the_reference_statement_is_evidence_only_for_the_scale_graphic():
    """Review 3 (scope ruling): the scale's reference statement does not widen what a headline, thumbnail or caption
    may say: '146.5 M' or '481 FT' on a Wieliczka headline fails as at base."""
    signed = figures.signed_figures(figure_gate.signed_texts({"scale_fact": W327}))
    assert figure_gate.figure_faults("146.5 M", signed) and figure_gate.figure_faults("481 FT", signed)


def test_feet_and_inches_gaps_drop_a_zero_part():
    """Review 3 (readability, truth unchanged): '15 FT 0 IN' -> '15 FT', '0 FT 5 IN' -> '5 IN'."""
    assert graphics.gap_words("15 FT 0 IN") == "15 FT" and graphics.gap_words("0 FT 5 IN") == "5 IN"
    assert graphics.gap_words("10 FT 8 IN") == "10 FT 8 IN"
    fact = {"value": 480.6, "unit": "ft", "dimension": "depth", "subject": "S", "approximate": True}
    st = graphics.scale_statement(fact, 480.6, *graphics.pick_reference(480.6)[:2], True)
    assert st["note"] == "ABOUT 1 IN" and not figures.derivation_faults(st["derivation"])


def test_an_operands_drawn_figure_is_its_value_rounded_at_its_own_digit():
    """Review 3 (B3) in figures.derivation_faults: '146.6 M' for the 146.5 m source fails (it passed within the 2 %
    conversion tolerance); '18.3 M' for 18.288 m and 'ABOUT 481 FT' for 480.64 ft hold."""
    import copy
    st, _rows = _statement_rows(W327)
    rec = copy.deepcopy(st["derivation"])
    assert not figures.derivation_faults(rec)
    rec["operands"][1]["text"] = "146.6 M"
    assert figures.derivation_faults(rec)
    for fact in ({"value": 20.0, "unit": "m", "dimension": "depth", "subject": "S", "approximate": True},
                 {"value": 1073.0, "unit": "ft", "dimension": "depth", "subject": "S", "approximate": True}):
        assert not figures.derivation_faults(_statement_rows(fact)[0]["derivation"])


DIRECTION_CASES = [   # (fact, the comparison row index, the row with its relation flipped)
    (W327, 1, "would stick out about 181 m."),
    ({"value": 20.0, "unit": "m", "dimension": "depth", "subject": "Well", "approximate": True}, 1,
     "would stick out about 1.7 m."),
    ({"value": 147.0, "unit": "m", "dimension": "depth", "subject": "Shaft", "approximate": True}, 1,
     "would stick out about 0.5 m."),
    ({"value": 1073.0, "unit": "ft", "dimension": "depth", "subject": "Mine", "approximate": True}, 1,
     "would stick out about 592 ft."),
    ({"value": 470.0, "unit": "ft", "dimension": "depth", "subject": "Shaft", "approximate": True}, 1,
     "would vanish about 10 ft 8 in deep."),
    ({"value": 28.0, "unit": "m", "dimension": "height", "subject": "Tower", "approximate": False}, 1,
     "about 1.5 times shorter than"),
    (A138, 2, "is about 2 times shorter than it"),
]


@pytest.mark.parametrize("fact,row,flipped", DIRECTION_CASES)
def test_a_flipped_comparison_fails_in_production(tmp_path, fact, row, flipped):
    """Review 3b (N4): the relation a comparison draws (which is larger) is machine-read (figures.RELATION_FORMS) and
    judged against the record's relation, which is its signed operands'; a comparison word no form reads fails closed.
    Gate (check_run), derivation_faults (a record claiming the flipped relation) and the corpus measure each catch it."""
    import copy
    st, rows = _statement_rows(fact)
    assert _scale_run(tmp_path, fact, rows) == []
    bad = copy.deepcopy(rows)
    bad[row] = (bad[row][0], flipped, bad[row][2])
    assert _scale_run(tmp_path, fact, bad), flipped
    rec = copy.deepcopy(st["derivation"])
    rec["relation"] = rec["relation"].replace("reference", "x").replace("subject", "reference").replace("x", "subject")
    assert figures.derivation_faults(rec)
    feet = fact["value"] * (3.28084 if fact["unit"] == "m" else 1.0)
    per = graphics.per_ft(graphics.lead_unit(fact))
    wrong, _said = fm.relation_fault(flipped, st["derivation"]["shown"], fact["value"] if (fact["unit"] == "m") ==
                                     (graphics.lead_unit(fact) == "M") else feet * per,
                                     graphics.pick_reference(feet)[1] * per)
    assert wrong, flipped


N5_CASES = [   # (fact, element index, what the derived slot draws instead, record kept)
    (W327, 1, "would vanish about 327 m deep."), (W327, 1, "would vanish about 146.5 m deep."),
    (W327, 2, "ABOUT 327 M"), (W327, 2, "ABOUT 146.5 M"),
    ({"value": 20.0, "unit": "m", "dimension": "depth", "subject": "Well", "approximate": True}, 1,
     "would vanish about 20 m deep."),
    ({"value": 20.0, "unit": "m", "dimension": "depth", "subject": "Well", "approximate": True}, 1,
     "would vanish about 18.3 m deep."),
    ({"value": 147.0, "unit": "m", "dimension": "depth", "subject": "Shaft", "approximate": True}, 1,
     "would vanish about 147 m deep."),
    ({"value": 1073.0, "unit": "ft", "dimension": "depth", "subject": "Mine", "approximate": True}, 1,
     "would vanish about 1,073 ft deep."),
    ({"value": 1073.0, "unit": "ft", "dimension": "depth", "subject": "Mine", "approximate": True}, 0,
     "The Great Pyramid, about 1,073 ft,"),
    ({"value": 470.0, "unit": "ft", "dimension": "depth", "subject": "Shaft", "approximate": True}, 1,
     "would stick out about 470 ft."),
    ({"value": 28.0, "unit": "m", "dimension": "height", "subject": "Tower", "approximate": False}, 1,
     "about 18.3 times as tall as"),
    (A138, 2, "stands about 305 times its length."),
    (A138, 0, "Unfinished obelisk: about 305 ft long."),
]


@pytest.mark.parametrize("fact,idx,drawn", N5_CASES)
def test_each_number_is_bound_to_its_role_in_production(tmp_path, fact, idx, drawn):
    """Review 3b (N5): the comparison row and the bracket draw the derived figure and nothing else; a row naming the
    landmark draws its figure, a row led by the subject its own. Another true figure of the run in a slot fails at
    check_run (record kept) and in the corpus measure."""
    import copy
    st, rows = _statement_rows(fact)
    bad = copy.deepcopy(rows)
    bad[idx] = (bad[idx][0], drawn, bad[idx][2])
    assert _scale_run(tmp_path, fact, bad), drawn
    feet = fact["value"] * (3.28084 if fact["unit"] == "m" else 1.0)
    unit = graphics.lead_unit(fact)
    per = graphics.per_ft(unit)
    ref = graphics.pick_reference(feet)
    s_true = fact["value"] if (fact["unit"] == "m") == (unit == "M") else feet * per
    rel, slot = fm.relation_fault(drawn, st["derivation"]["shown"], s_true, ref[1] * per)
    slot = slot or bad[idx][0] == "bracket"
    from src.reference_facts import reference_by_label, stated_figures
    stated = stated_figures(reference_by_label(ref[0]), unit)
    fig, metric = graphics.scale_figure(fact, feet, fact["dimension"] == "depth")
    op_drawn = {n for t in (fig, metric, *(c[1] for c in stated)) for n in fm._numbers(t)}
    corpus = (rel or fm.truth_fault(st["derivation"]["rule"], drawn, st["derivation"]["shown"], op_drawn, s_true,
                                    ref[1] * per, unit, st["derivation"]["hedged"], slot)
              or ("" if slot else fm.role_fault(drawn, ref[0], fact["subject"], s_true, ref[1] * per)))
    assert corpus, drawn


def test_a_legend_with_the_right_digits_in_the_wrong_unit_fails():
    """Review 3b: '146.5 FT' on a metre drawing's legend fails the gate and the corpus measure."""
    from src.reference_facts import reference_by_label
    ref = reference_by_label("Great Pyramid (original)")
    assert figure_gate.landmark_faults("146.5 FT", ref) and fm.landmark_fault("146.5 FT", ref, "M")
    assert not fm.landmark_fault("146.5 M", ref, "M")


ADVERSARIAL_NAMES = ["Times Square Tower", "Lower Manhattan's Woolworth Building", "Upper and Lower Obelisk",
                     "Taller of the two minarets", "Shorter Tower of Bologna", "Deeper Well of Saint Patrick",
                     "Level 7 Bunker", "Tower 42", "Three Gorges Dam", "The 100 ft Buddha", "Out Skerries Lighthouse",
                     "About Face Rock", "Half Dome", "Twin Peaks", "Below Zero Vault", "Above the Clouds Temple",
                     "Higher Ground Fort", "Larger Sphinx", "Greater Zimbabwe Tower", "Smaller Pyramid of Menkaure",
                     "Never Summer Peak", "No Man's Land Bunker", "Nearly Headless Spire", "Same Old Mill",
                     "Stick Out Rock", "Vanishing Lake Cave", "Reach Point Light", "More Than Ever Mine",
                     "Less Than Zero Shaft", "Times Higher Tower", "Under the Sea Tunnel", "Over the Top Arch",
                     "Great Pyramid replica", "Statue of Liberty replica", "Mount Rushmore head model",
                     "Elizabeth Tower copy", "Building 7", "Pier 39 Tower", "Route 66 Sign", "The 300 m Spire",
                     "Deep Shaft No. 3", "Not a Pyramid", "Great Pyramid of Giza"]
ADVERSARIAL_FACTS = [(241, "m", "height"), (57, "m", "height"), (42, "m", "length"), (70, "m", "height"),
                     (98, "m", "height"), (150, "m", "depth"), (40, "m", "depth"), (455, "ft", "height"),
                     (181, "m", "height"), (31, "m", "height"), (280, "ft", "depth")]


@pytest.mark.parametrize("k,name", list(enumerate(ADVERSARIAL_NAMES)))
def test_a_subject_named_with_relation_words_numbers_or_a_landmark_is_never_refused(tmp_path, k, name):
    """Review 3c: roles come from the renderer's row record and the relation scan reads the row with the recorded
    names masked, so a subject named 'Times Square Tower', 'Tower 42', 'The 100 ft Buddha' or 'Great Pyramid of Giza'
    passes the production gate (as at base), withheld comparison included; and its rows flipped still fail."""
    import copy
    v, unit, dim = ADVERSARIAL_FACTS[k % len(ADVERSARIAL_FACTS)]
    fact = {"value": float(v), "unit": unit, "dimension": dim, "subject": name, "approximate": k % 2 == 0}
    st, rows = _statement_rows(fact)
    assert _scale_run(tmp_path, fact, rows) == [], (name, [r[1] for r in rows])
    feet = fact["value"] * (3.28084 if unit == "m" else 1.0)
    ref = graphics.pick_reference(feet)
    bare = graphics.scale_statement(fact, feet, ref[0], ref[1], dim == "depth", derive=False)
    withheld = [(f"meaning{j}", t, None) for j, t in enumerate(bare["lines"])]
    import json
    d = tmp_path / f"w{k}"
    (d / "graphics").mkdir(parents=True)
    els = [{"name": n, "text": t, "planned": 7.0, "scale_role": graphics.meaning_row_record(bare, j, fact, ref[0])}
           for j, (n, t, _r) in enumerate(withheld)]
    (d / "graphics" / "graphic_scale.mp4.contrast.json").write_text(json.dumps({"elements": els}), encoding="utf-8")
    assert figure_gate.check_run(d, {"scale_fact": fact})["faults"] == [], bare["lines"]
    if st["derived_line"] is not None and st["derivation"]["shown"]:
        bad = copy.deepcopy(rows)
        i = st["derived_line"]
        t = bad[i][1]
        flip = (t.replace("would vanish", "would stick out").replace(" deep.", ".") if "vanish" in t else
                t.replace("would stick out", "would vanish") if "stick out" in t else
                t.replace("as tall as", "shorter than") if "as tall as" in t else t + " not")
        bad[i] = (bad[i][0], flip, bad[i][2])
        assert _scale_run(tmp_path, fact, bad), flip
