"""Freeze cycle 7 (panel 8 items 2 and 3; C:/tmp/qf-handoff/queue/PANEL8-RESULT.md), on C-gate captions.

Item 2, the row rule inside a burst (ROW_RULE): no row of a two-row burst is one function word (WHEN / KÖNIGSBERG
CASTLE); a row of one short word is avoided where another break sets; a name or a figure keeps its unit and its words
on one row. Where a burst has no legal form at the clip's size: the burst alone at a lower rung down to its own floor
(never under it), then a re-cut of its window, then the forced break that leaves no function word alone.

Item 3, the gold accent (operator ruling R8 #8): every stated quantity is gold in the captions by the ONE ruling-8 scope
the stills and cards draw (figures.quantity_spans), in the C-gate reveal (dim until spoken), on both formats."""
import re
import shutil
import subprocess

import pytest

from src import brand, config, figures, video_composer as vc, video_qa
from tests.cgate_words import word_states

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg with libass is needed")


# freeze cycle 8 (captype, operator decision 2026-12-01): the 9:16 / 16:9 bursts are built phrases first
# (src/caption_construct.py); tests marked cycle7_captions pin the cycle 1-7 builder, kept as the measured
# alternative (CAPTION_PHRASE_FIRST False), and run against it unchanged (tests/conftest.py cycle7_captions).


def _timed(text, step=0.45):
    return [{"word": w, "start": round(step * i, 3), "dur": round(step - 0.05, 3)} for i, w in enumerate(text.split())]


def _rows(words):
    """The 9:16 bursts as drawn: [(raw words, form)] from the clip's forms (the forms build_subtitles draws)."""
    vc._reel_caches_clear()
    phrases = vc.caption_phrases(words)
    forms = vc.clip_forms()
    return [(tuple(w["word"] for w in p), forms.get(tuple(w["word"] for w in p))) for p in phrases]


# ------------------------------------------------------------------------------------------------------ item 2: rows
WHEN = ("Investigations conclude the room was most likely incinerated when Königsberg Castle was bombed by British "
        "aircraft and shelled by Soviet artillery.")


def test_the_when_sentence_never_leaves_a_function_word_alone_without_a_record():
    """The panel 8 sentence (AD-P8-01) at a steady pace: every two-row burst either leaves no closed-class word alone or
    is recorded (round 3: SR1 keeps MOST LIKELY with INCINERATED, so WHEN KÖNIGSBERG CASTLE has no re-cut)."""
    rows = _rows(_timed(WHEN))
    clip = vc._clip_state()
    for r, f in rows:
        if f and f[0] == "two" and vc.lone_closed_line(r, f[1]):
            assert " ".join(r[:f[1]]) + " / " + " ".join(r[f[1]:]) in clip["rows"]["lone_function"]
    assert clip["row_rule"] == vc.ROW_RULE


def test_the_forced_break_parts_a_name_last_of_all():
    """Lander ruling 1 (round 2): a name, figure or unit parted is the worst fault; a function word alone and a line
    ending on an article or preposition rank equal under it. DURING / WORLD WAR TWO beats DURING WORLD / WAR TWO, and
    WHEN / KÖNIGSBERG CASTLE beats WHEN KÖNIGSBERG / CASTLE."""
    for raw, size in ((("when", "Königsberg", "Castle"), vc.CAPTION_BOND_MIN_SIZE),
                      (("During", "World", "War", "Two,"), vc.FONT_SIZE)):
        assert vc.final_form(raw, size) is None
        k = vc._clip_fallback(raw, size)
        assert k == 1 and vc.row_fault_key(raw, k)[0] == 0, (raw, k)
        assert vc.row_fault_key(raw, 2)[0] == 1
    # a figure parted from its hedge loses to a function word alone (dev Gol Gumbaz: ACROSS AN ESTIMATED / 144-FOOT)
    fig = ("across", "an", "estimated", "144-foot")
    assert vc.final_form(fig, vc.CAPTION_BOND_MIN_SIZE) is None
    assert vc._clip_fallback(fig, vc.CAPTION_BOND_MIN_SIZE) == 1
    near = ("near", "the", "Podkamennaya")
    assert vc.row_fault_key(near, 1) == vc.row_fault_key(near, 2) == (0, 1, 0, 0)   # equal tier
    # inside the equal tier, line 1 on an article is not taken where an equal break sets (the acceptance: no fault
    # class above base)
    assert vc.final_form(near, vc.FONT_SIZE) is None and vc._clip_fallback(near, vc.FONT_SIZE) == 1


def test_a_clip_form_with_a_lone_closed_class_row_yields_to_any_other_legal_break():
    """_clip_form never picks a break whose row is one closed-class word (final_form refuses it) where another legal
    break sets: ROOM COVERED / MORE is never drawn for ROOM / COVERED MORE."""
    for raw, size in ((("room", "covered", "more"), 80), (("rock", "per", "person", "each"), 74)):
        form = vc._clip_form(raw, size)
        assert form is not None and form[0] == "two"
        assert not vc.lone_closed_line(raw, form[1]), (raw, form)
        assert vc.final_form(raw, size) == form


def test_a_burst_with_no_legal_form_steps_up_to_two_rungs_and_never_under_its_floor():
    """Lander ruling 2 (round 2): before any re-cut or forced break, the burst alone on legal lines up to two rungs
    under the clip's size, never under its floor (CAPTION_BOND_MIN_SIZE with a name or a figure, else
    CAPTION_BURST_MIN_SIZE)."""
    assert vc.burst_floor(("During", "World", "War", "Two,")) == vc.CAPTION_BOND_MIN_SIZE
    assert vc.burst_floor(("on", "the", "northwestern")) == vc.CAPTION_BURST_MIN_SIZE
    named = ("During", "World", "War", "Two,")
    assert vc.final_form(named, vc.FONT_SIZE) is None and vc.final_form(named, vc.CAPTION_BURST_MIN_SIZE) is None
    assert vc._row_rung(named, vc.FONT_SIZE) == (vc.CAPTION_BOND_MIN_SIZE, ("one", 0))     # two rungs
    plain = ("on", "the", "northwestern")   # fits one row only at the bond floor: never set there
    assert vc.final_form(plain, vc.CAPTION_BOND_MIN_SIZE) == ("one", 0)
    assert vc._row_rung(plain, vc.FONT_SIZE) is None


@pytest.mark.cycle7_captions
def test_the_clip_sets_during_world_war_two_whole_two_rungs_under_and_records_the_step():
    """End to end: DURING WORLD WAR TWO in a clip at the full size draws whole at the bond floor (ruling 2's intended
    outcome), recorded "row_rung" with steps 2, never DURING / WORLD WAR TWO nor DURING WORLD / WAR TWO."""
    text = ("Engineers dug deep tunnels under the busy harbour city during the long siege that summer. During World "
            "War Two, partisans hid there for months while soldiers searched the streets above them.")
    rows = _rows(_timed(text, 0.5))
    clip = vc._clip_state()
    got = {r: f for r, f in rows}
    burst = ("During", "World", "War", "Two,")
    assert clip["px"] == vc.FONT_SIZE and burst in got
    assert got[burst] == ("one", 0, vc.CAPTION_BOND_MIN_SIZE)
    assert [e["steps"] for e in clip["row_rung"] if e["text"] == "During World War Two"] == [2]


@pytest.mark.cycle7_captions
def test_the_build_record_lists_each_stepped_burst_with_its_steps(tmp_path):
    """build_subtitles' reading-rate record (the review card and the corpus read it) carries clip_size.row_rung."""
    text = ("Engineers dug deep tunnels under the busy harbour city during the long siege that summer. During World "
            "War Two, partisans hid there for months while soldiers searched the streets above them.")
    comp = vc.VideoComposer()
    comp.build_subtitles(_timed(text, 0.5), tmp_path / "c.ass")
    cs = comp.last_reading_rate["clip_size"]
    assert [(e["text"], e["px"], e["steps"]) for e in cs["row_rung"]] == [
        ("During World War Two", vc.CAPTION_BOND_MIN_SIZE, 2)]
    assert cs["rows"]["lone_function"] == [] and cs["row_rule"] == vc.ROW_RULE


def test_a_row_end_comma_that_is_not_drawn_exempts_nothing():
    """Lander ruling 3 (round 2): ACROSS, / THOUGH SATELLITE draws ACROSS alone (a row-end comma is not drawn), so it
    is a function word alone; a drawn question mark still closes the word."""
    assert vc.lone_closed_line(("across,", "though", "satellite"), 1)
    assert vc.lone_closed_line(("reconstruction", "inside,"), 1)
    assert not vc.lone_closed_line(("why?", "it", "fell"), 1)
    assert vc._lone_short_line(("Peru,", "builders", "etched"), 1)


def test_a_row_of_one_short_word_is_named_and_a_closed_class_one_is_not_short():
    assert vc._lone_short_line(("Inside", "the", "dark", "gray"), 3)
    assert not vc._lone_short_line(("when", "Königsberg", "Castle"), 1)       # closed class: the harder fault
    assert not vc._lone_short_line(("the", "underground", "chambers"), 1)
    assert vc.drawn_row_faults(("when", "Königsberg", "Castle"), 1) == ["lone_function_row"]


def test_a_legal_break_without_a_short_word_row_comes_before_one_with_it():
    """Word shapes only (the rule reads letters and the closed classes, no meaning): of two legal breaks that differ
    in nothing the earlier tiers read, the one leaving a row of one short word loses (DOWN / ENGINEERS TEXTS)."""
    raw = ("down", "engineers", "texts")
    shown = vc._phrase_words(list(raw))
    assert not vc._break_faults(shown, 1) and not vc._break_faults(shown, 2)
    assert vc._lone_short_line(raw, 1) and not vc._lone_short_line(raw, 2)
    assert vc._clip_form(raw, vc.FONT_SIZE) == ("two", 2)


def test_a_ruled_seam_is_no_parting_in_the_row_fault_key():
    """A multi-word hedge above its figure and unit (rule 2) and a range's seam before its joiner are ruled forms:
    the forced-break ranking never pushes a burst off them."""
    assert vc.row_fault_key("more than 590 square feet".split(), 2) == (0, 0, 0, 0)
    assert vc.row_fault_key("between 94 and 104 million years".split(), 2) == (0, 0, 0, 0)
    assert vc.row_fault_key("the International Union".split(), 2)[0] == 1       # a name parted


def test_no_sidecar_cue_line_is_one_function_word():
    """The SRT / VTT cue lines (platform captions) follow the same rule."""
    assert vc._wrap_cue(["vast", "reconstruction", "inside"], max_chars=20) is None
    assert vc._wrap_cue(["vast", "reconstruction", "works"], max_chars=20) == "vast reconstruction\nworks"


# ------------------------------------------------------------------------------------------------------ item 3: gold
GOLD = ("The panels covered more than 590 square feet and held over 13,000 pounds of amber. The room vanished in "
        "1944, between 94 and 104 days after the city fell.")


def _final_events(path):
    """Each burst's last 9:16 event per line (no word still dim) or each 16:9 burst's last event: [(word, colour)]."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("Dialogue:") and ",CapText," in line:
            body = line.split(",", 9)[9]
            states = word_states(body)
            if all(s != "dim" for _, _, s in states):
                out += [(w, c) for w, c, _ in states]
    return out


def _gold_set(text):
    raw = text.split()
    return {raw[i].strip(".,") for i in vc.quantity_positions(raw)}


def test_the_caption_quantity_scope_is_the_stills_scope():
    """quantity_positions is figures.gold_word_indices read sentence by sentence: the one ruling-8 detector."""
    raw = GOLD.split()
    assert {raw[i] for i in vc.quantity_positions(raw)} == {
        "590", "square", "feet", "13,000", "pounds", "1944,", "94", "104", "days"}
    for sentence in ("The panels covered more than 590 square feet and held over 13,000 pounds of amber.",):
        ws = sentence.split()
        assert {ws[i] for i in figures.gold_word_indices(ws)} == {"590", "square", "feet", "13,000", "pounds"}


@pytest.mark.parametrize("kw", [{}, {"width": 1920, "height": 1080}], ids=["9x16", "16x9"])
def test_every_stated_quantity_is_gold_and_its_hedge_bone(tmp_path, kw):
    """R8 #8: 590 SQUARE FEET, 13,000 POUNDS, 1944, 94 ... 104 DAYS are gold on both formats (the key term is not a
    figure); MORE THAN, OVER, BETWEEN and the range's AND stay bone."""
    path = vc.VideoComposer().build_subtitles(_timed(GOLD, 0.4), tmp_path / "c.ass", emphasis=["amber"], **kw)
    gold = vc._col_emphasis().upper()
    final = _final_events(path)
    drawn_gold = {w.strip(".,").lower() for w, c in final if c == gold}
    want = {"590", "square", "feet", "13,000", "pounds", "1944", "94", "104", "days"}
    assert want == {w.lower() for w in _gold_set(GOLD)}
    assert want <= drawn_gold, want - drawn_gold
    for hedge in ("more", "than", "over", "between", "and"):
        assert hedge not in drawn_gold


def test_an_unspoken_quantity_is_dim_and_brightens_to_gold_when_spoken(tmp_path):
    path = vc.VideoComposer().build_subtitles(_timed(GOLD, 0.4), tmp_path / "c.ass", emphasis=["amber"])
    gold, fut = vc._col_emphasis().upper(), vc._col_future().upper()
    seen_dim = seen_gold = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("Dialogue:") and ",CapText," in line:
            for w, c, s in word_states(line.split(",", 9)[9]):
                if w.strip(".,") == "13,000":
                    if s == "dim":
                        assert c == fut
                        seen_dim = True
                    elif s == "spoken":
                        assert c == gold
                        seen_gold = True
    assert seen_dim and seen_gold


def test_a_16x9_line_keeps_every_quantity_gold_and_a_key_name_yields_to_them():
    shown = "Odesa held 73 days under a 40 kilometre front".split()
    gold = [0, 2, 3, 6, 7]   # the key name ODESA, 73 DAYS, 40 KILOMETRE
    # round 3 (lander ruling SR4): one gold span a row; the first spoken quantity keeps it (was every quantity run)
    assert vc.single_gold_span(shown, gold, keep={2, 3, 6, 7}) == [2, 3]
    assert vc.single_gold_span(shown, [0], keep=set()) == [0]


def test_area_units_are_in_the_one_quantity_scope():
    ws = "MORE THAN 590 SQUARE FEET".split()
    assert {ws[i] for i in figures.gold_word_indices(ws)} == {"590", "SQUARE", "FEET"}
    assert [f.unit for f in figures.parse("about 2,000 square metres")] == ["SQ M"]
    assert figures.truth_faults("MORE THAN 590 SQUARE FEET", ["more than 590 square feet"]) == []
    assert figures.truth_faults("590 FT", ["more than 590 square feet"])   # a length is not the signed area
    for text, want in (("between 10 and 15 megatons of TNT", {"10", "15", "megatons"}),
                       ("in the 17th century,", {"17th", "century,"}), ("the 18th of May", {"18th"})):
        ws = text.split()
        assert {ws[i] for i in figures.gold_word_indices(ws)} == want


def _all_gold(text, gold):
    """Every caption word drawn in gold, still: the gate then reads only the accent."""
    out = []
    for ln in text.splitlines():
        if ln.startswith("Dialogue:") and ",CapText," in ln:
            head, body = ln.split(",", 9)[:9], ln.split(",", 9)[9]
            body = re.sub(r"\\t\(0,\d+,\\c&H[0-9A-Fa-f]{8}&\)", "", body)
            body = re.sub(r"\\c&H[0-9A-Fa-f]{8}&", lambda m: "\\c" + gold, body)
            ln = ",".join(head) + "," + body
        out.append(ln)
    return "\n".join(out) + "\n"


def _palettes():
    base = brand.DEFAULT_BRAND
    swap = {k: (v if isinstance(v, str) else (v[2], v[1], v[0])) for k, v in base.palette.items()}
    second = dict(swap, STONE_LT=base.palette["STONE_LT"])
    third = {k: (v if isinstance(v, str) else (min(255, v[1] + 12), v[0], max(0, v[2] - 12)))
             for k, v in base.palette.items()}
    return {"default": base, "second": base.derive("Second test brand", palette=second),
            "second-colours": base.derive("Second test brand colours", palette=swap),
            "third": base.derive("Third test brand", palette=third)}


@needs_ffmpeg
@pytest.mark.parametrize("name", ["default", "second", "second-colours", "third"])
def test_gold_passes_the_release_gate_after_the_delivery_encode_on_the_worst_plate(tmp_path, name):
    """Every caption word drawn in the palette's gold on the worst plate (INK at the caption alpha over white),
    burned on the master's clock in 16-bit RGB, encoded by the delivery encoder: the release gate passes."""
    cfg = _palettes()[name]
    text = "Over 13,000 POUNDS of amber 590 square feet 1944 between 94 and 104 million years 36 hours 7,000 people"
    with brand.use(cfg, validate=False):
        ass = vc.VideoComposer().build_subtitles(_timed(text, 0.3), tmp_path / "c.ass")
        gold = brand.ass_colour(brand.GOLD)
    ass.write_bytes(_all_gold(ass.read_text(encoding="utf-8"), gold).encode("utf-8"))
    from src.encoding import RGB_TO_BT709, delivery_video_encoder
    chain = (f"scale=in_color_matrix=bt709:in_range=tv,format=gbrp16le,settb=AVTB,"
             f"subtitles='{video_qa._ffmpeg_path(ass)}':fontsdir='{video_qa._ffmpeg_path(config.FONTS_DIR)}',"
             f"{RGB_TO_BT709}")
    master = tmp_path / "m.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=white:s=1080x1920:r=30:d=7",
                    "-vf", chain, *delivery_video_encoder(), "-pix_fmt", "yuv420p", "-r", "30", str(master)],
                   check=True, timeout=600)
    v = video_qa.caption_contrast(master, ass, tmp_path / "out", clock=video_qa.CAPTION_CLOCK_AVTB)
    assert v["bursts"] >= 3
    assert not video_qa.caption_findings(v), video_qa.caption_findings(v)[:3]


# ------------------------------------------------------------------ the ordinal on the number card (lander, round 2)
@pytest.mark.parametrize("value, num, unit, gold", [
    ("17TH CENTURY", "17TH", "CENTURY", "17TH CENTURY"),
    ("3RD MILLENNIUM BC", "3RD", "MILLENNIUM BC", "3RD MILLENNIUM"),
    ("18TH DYNASTY", "18TH", "DYNASTY", "18TH DYNASTY"),
    ("1ST CENTURY AD", "1ST", "CENTURY AD", "1ST CENTURY"),
    ("22ND", "22ND", "", "22ND"),
])
def test_an_ordinal_is_one_figure_drawn_whole_and_never_counted(value, num, unit, gold):
    """An ordinal with its unit is one figure: the card draws 17TH CENTURY (never 17 / TH CENTURY), its gold event the
    ordinal and its unit as the captions draw it, and it holds still (a position, not a quantity)."""
    from src import graphics
    parts = graphics.figure_parts(value)
    assert (parts["num"], parts["unit"]) == (num, unit)
    assert [t for t, g in figures.gold_runs(value) if g] == [gold]
    assert not figures.counts(value)
    assert graphics._shown_value(value, 0.0) == value      # whole on the first frame
    assert figures.counts("280 FT (85 M)") and figures.counts("25 THOUSAND")   # plain quantities still count


# ======================================================== round 3 (review FIX FIRST, lander rulings 2026-11-29)
AMBER_WHEN = [("Investigations", 31.875, 0.842), ("conclude", 32.73, 0.459), ("the", 33.202, 0.051),
              ("room", 33.265, 0.357), ("was", 33.635, 0.166), ("most", 33.814, 0.332), ("likely", 34.158, 0.319),
              ("incinerated", 34.49, 0.74), ("when", 35.242, 0.191), ("Königsberg", 35.446, 0.574),
              ("Castle", 36.033, 0.472), ("was", 36.518, 0.166), ("bombed", 36.696, 0.421), ("by", 37.13, 0.166),
              ("British", 37.309, 0.344), ("aircraft", 37.666, 0.65), ("and", 38.329, 0.115),
              ("shelled", 38.457, 0.344), ("by", 38.814, 0.14), ("Soviet", 38.967, 0.434),
              ("artillery.", 39.413, 0.625)]   # dev Amber 1792790550's own words and times


@pytest.mark.cycle7_captions
def test_an_attribution_hedge_shares_a_burst_with_its_claim_on_amber_1792790550():
    """SR1: MOST LIKELY and INCINERATED share a burst (the re-cut parted them: WAS MOST LIKELY | INCINERATED WHEN).
    With that held, WHEN KÖNIGSBERG CASTLE has no legal form, no rung and no re-cut: WHEN alone is its forced break,
    recorded (ruling 1: a name split is worse)."""
    words = [{"word": w, "start": s, "dur": d} for w, s, d in AMBER_WHEN]
    rows = _rows(words)
    bursts = [r for r, _ in rows]
    likely = next(b for b in bursts if "likely" in b)
    assert "incinerated" in likely and "most" in likely
    assert 6 in vc.claim_bonds([w for w, _, _ in AMBER_WHEN]) and 6 not in vc._figure_bonds(
        [w for w, _, _ in AMBER_WHEN])   # a burst break never there; a row break may be
    clip = vc._clip_state()
    assert clip["rows"]["lone_function"] == ["when / Königsberg Castle"]


ODESSA_OPEN = [("a", 1.467, 0.05), ("major", 1.518, 0.408), ("seaport", 1.939, 0.434), ("city", 2.385, 0.268),
               ("located", 2.666, 0.561), ("in", 3.24, 0.14), ("Ukraine", 3.393, 0.561), ("on", 3.967, 0.089),
               ("the", 4.069, 0.064), ("northwestern", 4.145, 0.689), ("shore", 4.847, 0.434), ("of", 5.293, 0.064),
               ("the", 5.37, 0.077), ("Black", 5.459, 0.293), ("Sea,", 5.765, 0.344)]   # dev Odessa 1792970549


def test_the_window_re_cut_removes_a_function_word_alone_on_odessa_1792970549():
    """At the clip's full size ON THE NORTHWESTERN sets on no rung within its floor; the window is re-cut (CITY LOCATED
    | IN UKRAINE ON / THE NORTHWESTERN), recorded, rather than ON alone."""
    words = [{"word": w, "start": s, "dur": d} for w, s, d in ODESSA_OPEN]
    out = [words[0:3], words[3:7], words[7:10], words[10:15]]
    vc._reel_caches_clear()
    rec: list = []
    got = vc._row_pass(out, words, None, vc.FONT_SIZE, rec)
    assert [" ".join(x["word"] for x in p) for p in got][1:3] == ["city located", "in Ukraine on the northwestern"]
    assert rec and rec[0]["row_remedy"] == "recut"


def test_every_count_unit_singular_reads_as_its_plural_for_the_truth_critic():
    """F1: a drawn singular (a hyphenated compound always draws one) matches its signed plural, for every count unit
    the detector knows; POUND is a weight (lb)."""
    for singular, plural in figures._COUNT_PLURAL.items():
        drawn, signed = f"A 12-{singular} SPAN", f"a span of 12 {plural.lower()}"
        assert figures.truth_faults(drawn, [signed]) == [], (singular, plural)
    assert figures.truth_faults("A 5-POUND COIN", ["5 pounds"]) == []
    assert [f.unit for f in figures.parse("a 5-pound coin")] == ["LB"]
    assert "pound" not in figures.COUNT_UNITS


def test_a_figure_written_in_words_need_not_carry_an_approximate_hedge():
    """F1 (the Roman headline): ROME'S TWO-MILLENNIUM against the signed SOME TWO MILLENNIA is a true headline; a figure
    in digits keeps the hedge rule, and a bounding hedge is always owed."""
    assert figures.truth_faults("ROME'S TWO-MILLENNIUM CONCRETE", ["some two millennia"]) == []
    assert figures.truth_faults("2,000 YEARS", ["some 2,000 years"])
    assert figures.truth_faults("TWO MILLENNIA", ["more than two millennia"])
    from src import figure_gate
    signed = figures.signed_figures(["Roman harbour concrete has endured some two millennia in seawater."])
    assert figure_gate.headline_figure_faults("TWO-MILLENNIUM", signed) == []
    assert figure_gate.headline_figure_faults("2,000-YEAR", figures.signed_figures(["some 2,000 years"]))


def test_a_unit_abbreviation_before_a_number_is_no_unit_and_a_name_number_no_quantity():
    """F3: "66 in 1969" reads IN as the preposition; STUDIO 54, ROUTE 66, APOLLO 11 are names, not quantities, in
    mixed-case copy; a measurement keeps its unit."""
    assert [f.unit for f in figures.parse("on Route 66 in 1969")] == ["", ""]
    # round 4 (re-review R2): a name word must stand inside the sentence (a sentence's first word names nothing)
    for text, gold in (("on Route 66 in 1969", {"1969"}), ("the band at Studio 54 opened", set()),
                       ("the crew of Apollo 11 landed in July 1969.", {"July", "1969."}),
                       ("killed 300 in 1945", {"300", "1945"}),
                       ("a beam 12 ft long", {"12", "ft"}), ("In 1941, soldiers came", {"1941,"})):
        ws = text.split()
        assert {ws[i] for i in figures.gold_word_indices(ws)} == gold, text


def test_contractions_auxiliaries_and_pronouns_end_no_row_or_burst():
    """F4 + SR5: HASN'T, DIDN'T, CAN'T, IT'S, WAS, IS, HAD, IT are closed words: never a row's or a burst's end
    mid-sentence, never alone on a row."""
    for w in ("hasn't", "didn't", "can't", "isn't", "it's", "they're", "was", "is", "had", "could", "it", "It"):
        assert vc.never_end_end(w), w
    assert not vc.never_end_end("dome") and not vc.never_end_end("was,")
    assert vc.lone_closed_line(("It", "stood", "there"), 1)


def test_one_gold_event_per_heading_the_quantity_wins():
    """F2: a stated quantity is the heading's one gold event; a payoff accent beside one is bone (the Roman Story hook:
    TWO MILLENNIA gold, STILL STANDING bone), in one field or across the lockup's fields; with no quantity the
    payoff keeps its gold."""
    from src import heading
    got = heading.runs("ANCIENT MYSTERY TWO MILLENNIA STILL STANDING".split(), (2, 4), 4)
    assert [r for line in got for r in line if r[1] in heading.GOLD_ROLES] == [("TWO MILLENNIA", "figure")]
    assert heading.field_runs("STILL STANDING", (), True, lockup=("TWO MILLENNIA", "STILL STANDING")) == [
        [("STILL STANDING", "plain")]]
    assert heading.field_runs("STILL STANDING", (), True, lockup=("ANCIENT CITY", "STILL STANDING")) == [
        [("STILL STANDING", "accent")]]
    from src import design_cards
    assert design_cards._hook_gold_lines(["ANCIENT MYSTERY", "TWO MILLENNIA", "STILL STANDING"])[0] == (1,)


def test_the_number_card_gilds_a_quantity_written_in_words():
    """F2 card note: SOME TWO MILLENNIA (no digits) draws TWO MILLENNIA gold, SOME bone; a value with no quantity
    stays bone."""
    from src import graphics
    parts = graphics.figure_parts("SOME TWO MILLENNIA")
    assert graphics.stat_row_runs(parts, "unit") == [("SOME ", False), ("TWO MILLENNIA", True)]
    assert all(not g for _, g in graphics.stat_row_runs(graphics.figure_parts("STILL STANDING"), "unit"))


def test_a_date_is_one_gold_span_and_one_row_keeps_its_first_quantity():
    """SR4: 30 JUNE 1908 is one span (all gold); one gold span a row: the first spoken quantity keeps it; a break that
    sets two quantities on separate rows is preferred."""
    ws = "On the morning of 30 June 1908".split()
    assert {ws[i] for i in figures.gold_word_indices(ws)} == {"30", "June", "1908"}
    shown = "on August 5 and lasted for 73 days".split()
    assert vc.single_gold_span(shown, [1, 2, 6, 7], keep={1, 2, 6, 7}) == [1, 2]
    raw = ("in", "1716", "and", "in", "1755")
    assert vc._two_quantity_rows(raw, 2) == 0 and vc._two_quantity_rows(raw, 1) == 1


def test_the_forced_break_tiers_qualifier_and_short_word_are_pinned():
    """Review O9 (M8, M9): row_fault_key's qualifier tier and short-word tier."""
    assert vc.row_fault_key(("roughly", "280", "feet"), 1)[2] == 1          # a qualifier parted from its figure
    assert vc.row_fault_key(("the", "dark", "gray"), 2) == (0, 0, 0, 1)     # a short word alone


def test_the_second_fallback_search_keeps_a_function_word_off_its_own_row():
    """Review O9 (M22): _clip_fallback_any ranks a closed-class word alone last (NEAR THE / PODKAMENNAYA over NEAR /
    THE PODKAMENNAYA in its own search)."""
    assert vc._clip_fallback_any(("near", "the", "Podkamennaya"), vc.FONT_SIZE) == 2


def test_the_sidecar_fallback_wrap_takes_the_first_without_a_lone_function_line():
    """Review O9 (M13): of the fallback cue wraps, the first whose lines leave no function word alone."""
    assert vc._first_wrap_without_lone(["vast reconstruction\ninside", "vast\nreconstruction inside"]) == (
        "vast\nreconstruction inside")
    assert vc._first_wrap_without_lone(["vast reconstruction\ninside"]) == "vast reconstruction\ninside"
    assert vc._first_wrap_without_lone([]) is None


def test_a_9x16_row_keeps_one_gold_span_and_the_clip_form_parts_two_quantities():
    """SR4 on 9:16: each row keeps its first spoken quantity's gold (40 MEN WALKED 300 MILES on one row: 40 gold, 300
    MILES bone; on two rows both gold); of the legal breaks, one that sets two quantities on separate rows comes first
    (BUILT 300 / CARRIED 1,200, never BUILT / 300 CARRIED 1,200)."""
    shown = "40 men walked 300 miles".split()
    assert vc.one_gold_span_a_row(shown, [0, 3, 4], None, {0, 3, 4}) == [0]
    assert vc.one_gold_span_a_row(shown, [0, 3, 4], 2, {0, 3, 4}) == [0, 3, 4]
    assert vc._clip_form(("built", "300", "carried", "1,200"), vc.CAPTION_BURST_MIN_SIZE) == ("two", 2)


def test_the_number_card_draws_a_quantity_in_words_gold():
    """F2 card note, on the layout the card draws: the unit row of SOME TWO MILLENNIA carries its gold runs."""
    from PIL import Image, ImageDraw
    from src import graphics
    d = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    plan = graphics._stat_layout(d, {"value": "Some two millennia", "label": "Age of surviving structures"}, 230, 800,
                                 1.0)
    unit = next(r for r in plan["rows"] if r["name"] == "unit")
    assert unit["runs"] == [("SOME ", False), ("TWO MILLENNIA", True)]


# ============================================================= round 3 rulings 2, 4, 5 (lander, 2026-11-29)
def test_a_figure_in_words_must_match_its_signed_figure_exactly():
    """Ruling 2's condition: the approximate-hedge allowance holds only for the signed figure itself; an unsigned or a
    different figure in words still fails."""
    from src import figure_gate
    signed = figures.signed_figures(["Roman harbour concrete has endured some two millennia in seawater."])
    assert figure_gate.headline_figure_faults("TWO-MILLENNIUM", signed) == []
    assert figure_gate.headline_figure_faults("THREE-MILLENNIUM", signed)
    assert figure_gate.headline_figure_faults("TWO-CENTURY", signed)
    assert figures.truth_faults("THREE MILLENNIA", ["some two millennia"])


@pytest.mark.cycle7_captions
def test_the_script_lint_asks_no_edit_for_a_break_the_layout_resolves():
    """Ruling 4: the captions' own closed words (MAY BE before a figure group held whole) are the layout's to resolve at
    render; the script-stage lint plans without them (planning_as_writer) and asks the writer for no edit."""
    from src import script_engine
    text = ("Its earliest tunnels may be nearly three thousand years old, and Byzantine-era Christians later "
            "expanded it to hide from raids.")
    assert not [f for f in script_engine.caption_break_findings(text) if "may be" in f["shown"]]
    # dev Aswan 1792985912's own narration: planned with the closed words, its bursts shift and one ends on FROM (a new
    # writer edit); planned as the writer reads it, as at base, there is none
    aswan = ("Deep in Egypt’s Aswan quarries lies a granite monolith that would have been nearly one-third larger than "
             "any obelisk ever erected. Ancient workers burned and wedged away upper rock, carving directly into bedrock "
             "where tool marks and ochre lines still mark the trench. Surveys place the completed monument's length "
             "between roughly 41.75 metres and 42 metres, while calculations of the finished obelisk's weight range "
             "from nearly 1,090 tonnes to 1,168 tonnes. Modern engineering studies cannot establish whether moving the "
             "monolith was within structural limits of granite before multiple fissures cracked the stone.")
    assert script_engine.caption_break_findings(aswan) == []
    with vc.planning_as_writer():
        assert not vc.caption_closed("was")
    assert vc.caption_closed("was")                      # the render still reads it


def test_a_name_number_in_capitals_reads_from_the_mixed_case_source():
    """Ruling 5: an all-capitals surface (a heading, a card, a cover) reads numbers inside names from the run's
    mixed-case narration, set by each surface's entry (figures.names_from)."""
    figures.names_from("The crew of Apollo 11 landed in 1969 near Route 66.")
    ws = "APOLLO 11 LANDED IN 1969".split()
    assert {ws[i] for i in figures.gold_word_indices(ws)} == {"1969"}
    figures.names_from("")
    assert {ws[i] for i in figures.gold_word_indices(ws)} == {"11", "1969"}   # with no source: the old reading
    from src import visual_engine
    visual_engine._in_spoken_units({"line1": "APOLLO 11"}, {"narration_script": "The crew of Apollo 11 landed."})
    ws = "APOLLO 11".split()
    assert figures.gold_word_indices(ws) == set()
    figures.names_from("")


# ============================================================= round 4 (re-review at 13df5832, lander 2026-11-29)
AMBER_CHAMBER = [("An", 30.217, 0.089), ("investigation", 30.319, 0.867), ("concluded", 31.199, 0.536),
                 ("the", 31.747, 0.064), ("chamber", 31.824, 0.523), ("was", 32.36, 0.217), ("most", 32.589, 0.383),
                 ("likely", 32.985, 0.408), ("incinerated", 33.406, 0.727), ("by", 34.145, 0.179),
                 ("bombing", 34.337, 0.497), ("and", 34.847, 0.14), ("artillery.", 35.0, 0.676)]   # dev Amber 1792801257


AMBER_801257 = [
    ('In', 0.089, 0.412), ('1941,', 0.502, 0.825), ('German', 1.633, 0.395), ('soldiers', 2.041, 0.574),
    ('disassembled', 2.628, 0.727), ('an', 3.38, 0.128), ('entire', 3.52, 0.536), ('royal', 4.069, 0.268),
    ('chamber', 4.349, 0.472), ('in', 4.834, 0.179), ('thirty-six', 5.026, 0.561), ('hours.', 5.599, 0.51),
    ('Housed', 6.518, 0.421), ('inside', 6.952, 0.434), ('the', 7.398, 0.064), ('Catherine', 7.474, 0.421),
    ('Palace,', 7.908, 0.497), ('by', 8.431, 0.217), ('one', 8.661, 0.242), ('estimate,', 8.916, 0.574),
    ('following', 9.656, 0.536), ('eighteenth-century', 10.204, 0.714), ('expansions,', 10.931, 0.804),
    ('the', 12.079, 0.102), ('room', 12.194, 0.319), ('covered', 12.525, 0.332), ('over', 12.87, 0.242),
    ('590', 13.125, 0.816), ('square', 13.954, 0.319), ('feet', 14.286, 0.319), ('with', 14.617, 0.179),
    ('over', 14.809, 0.268), ('13,000', 15.089, 0.574), ('pounds', 15.663, 0.574), ('of', 16.25, 0.089),
    ('amber.', 16.352, 0.408), ('Soviet', 17.168, 0.459), ('curators', 17.64, 0.548), ('attempted', 18.202, 0.459),
    ('to', 18.673, 0.089), ('conceal', 18.776, 0.485), ('the', 19.273, 0.089), ('fragile', 19.375, 0.459),
    ('walls', 19.847, 0.408), ('behind', 20.268, 0.37), ('mundane', 20.651, 0.434), ('wallpaper,', 21.097, 0.625),
    ('but', 22.36, 0.14), ('troops', 22.513, 0.421), ('shipped', 22.946, 0.357), ('them', 23.316, 0.217),
    ('to', 23.546, 0.115), ('Königsberg', 23.673, 0.689), ('Castle.', 24.375, 0.548), ('Official', 25.306, 0.395),
    ('documentation', 25.714, 0.88), ('tracking', 26.607, 0.497), ('the', 27.117, 0.064), ('room', 27.194, 0.319),
    ('ends', 27.526, 0.421), ('in', 27.959, 0.204), ('August', 28.176, 0.98), ('1944.', 29.156, 0.653),
    ('An', 30.217, 0.089), ('investigation', 30.319, 0.867), ('concluded', 31.199, 0.536), ('the', 31.747, 0.064),
    ('chamber', 31.824, 0.523), ('was', 32.36, 0.217), ('most', 32.589, 0.383), ('likely', 32.985, 0.408),
    ('incinerated', 33.406, 0.727), ('by', 34.145, 0.179), ('bombing', 34.337, 0.497), ('and', 34.847, 0.14),
    ('artillery.', 35.0, 0.676),
]   # dev Amber 1792801257, its narration from the start to the claim sentence


@pytest.mark.parametrize("wide", [False, True], ids=["9x16", "16x9"])
def test_the_claim_hedge_bond_survives_the_base_cuts_on_amber_1792801257(wide):
    """R1: the round-4 base cut after MOST LIKELY (made over the whole narration) gives way to nothing; the claim bond
    holds through every pass."""
    words = [{"word": w, "start": s, "dur": d} for w, s, d in AMBER_801257]
    vc._reel_caches_clear()
    bursts = [[w["word"] for w in p] for p in vc.caption_phrases(words, None, wide)]
    likely = next(b for b in bursts if "likely" in b)
    assert "incinerated" in likely, bursts
    for b in bursts[:-1]:
        assert not any(len(g) <= len(b) and tuple(vc._norm(x) for x in b[-len(g):]) == g for g in vc.CLAIM_HEDGES), b


@pytest.mark.parametrize("text, gold", [
    ("Only 12 survived.", {"12"}), ("Just 40 remain.", {"40"}), ("Exactly 300 were found.", {"300"}),
    ("Perhaps 5,000 died.", {"5,000"}), ("Today 7,000 skeletons lie here.", {"7,000"}), ("Then 1969 arrived.", {"1969"}),
    ("Only 3 of the 12 stood.", {"3", "12"}), ("the band at Studio 54 opened", set()),
    ("Studio 54 opened in 1977.", {"54", "1977"}),          # a sentence's first word names nothing
    ("they counted Just 40 left", {"40"}),                   # a closed adverb names nothing, even capitalised
])
def test_a_sentence_opening_word_is_no_evidence_of_a_name(text, gold):
    """R2: ONLY 12, JUST 40, EXACTLY 300, PERHAPS 5,000, TODAY 7,000, THEN 1969 stay gold (a word opening a sentence or
    a closed adverb names nothing); a name inside the sentence still holds its number."""
    ws = text.split()
    assert {ws[i].strip(".,") for i in vc.quantity_positions(ws)} == gold
    figures.names_from(text)
    caps = text.upper().split()
    assert {caps[i].strip(".,") for i in figures.gold_word_indices(caps)} == gold   # the all-capitals surface
    figures.names_from("")


@pytest.mark.parametrize("value, num, unit", [("17TH–18TH CENTURY", "17TH–18TH", "CENTURY"),
                                             ("3RD–2ND MILLENNIUM BC", "3RD–2ND", "MILLENNIUM BC"),
                                             ("17TH TO 18TH CENTURY", "17TH–18TH", "CENTURY")])
def test_an_ordinal_range_is_one_figure(value, num, unit):
    """R3: an ordinal range is one figure, drawn whole on the card, its unit gold; never counted up."""
    from src import graphics
    parts = graphics.figure_parts(value)
    assert (parts["num"], parts["unit"]) == (num, unit)
    assert graphics.stat_row_runs(parts, "unit")[0] == (unit.split()[0], True)
    assert not figures.counts(value)


def test_captions_gild_an_ordinal_range_with_its_unit():
    ws = "built in the 17th–18th century over".split()
    assert {ws[i] for i in vc.quantity_positions(ws)} == {"17th–18th", "century"}


def test_one_gold_span_a_row_is_wired_into_the_9x16_captions(tmp_path):
    """SR4b: in the drawn 9:16 file, IN 1716 AND 1755 on one row keeps 1716 gold and 1755 bone (first spoken)."""
    text = "In 1716 and 1755 floods hit."
    words = [{"word": w, "start": round(0.3 * i, 3), "dur": 0.27} for i, w in enumerate(text.split())]
    path = vc.VideoComposer().build_subtitles(words, tmp_path / "c.ass")
    gold = vc._col_emphasis().upper()
    finals = [[(w, c == gold) for w, c, _ in word_states(ln.split(",", 9)[9])]
              for ln in path.read_text(encoding="utf-8").splitlines()
              if ",CapText," in ln and all(s != "dim" for _, _, s in word_states(ln.split(",", 9)[9]))]
    row = next(r for r in finals if any(w == "1716" for w, _ in r))
    assert dict(row)["1716"] and not dict(row)["1755"], row


def test_existential_there_is_a_closed_word_for_rows():
    """SR5 class: THERE IS / WAS / ARE: THERE alone on a row is a function word alone; the adverb is not."""
    assert vc.lone_closed_line(("there", "is", "no", "evidence"), 1)
    assert not vc.lone_closed_line(("there", "in", "the", "dark"), 1)
    assert vc.row_fault_detail(("no", "longer", "there", "is", "proof"), 3)[3] == 1


def test_the_no_key_term_fallback_leaves_a_name_number_bone():
    """With no key terms, APOLLO 11 and BOEING 747 inside a sentence are names: bone; the year is gold."""
    words = [{"word": w, "start": 0.3 * i, "dur": 0.25} for i, w in enumerate(
        "The crew of Apollo 11 flew a Boeing 747 in 1969.".split())]
    gold, _, _ = vc.accent_plan(words, None)
    shown = [w["word"] for w in words]
    assert {shown[i].strip(".") for i in gold} == {"1969"}


def test_each_run_starts_with_no_other_runs_names():
    import inspect
    import main
    assert "names_from(\"\")" in inspect.getsource(main.PipelineCoordinator.run_cycle)
