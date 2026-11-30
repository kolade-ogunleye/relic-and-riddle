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


def test_no_burst_leaves_a_function_word_alone_on_a_row():
    """The panel 8 case (AD-P8-01, TY-S2-CAP-WHEN): the burst WHEN KÖNIGSBERG CASTLE has no legal two-row form at the
    clip's size and the name fills a row; its window is re-cut (INCINERATED WHEN / KÖNIGSBERG CASTLE) rather than
    leave WHEN alone over the name."""
    rows = _rows(_timed(WHEN))
    drawn = [" ".join(r[:f[1]]) + " / " + " ".join(r[f[1]:]) for r, f in rows if f and f[0] == "two"]
    for r, f in rows:
        if f and f[0] == "two":
            assert not vc.lone_closed_line(r, f[1]), drawn
    assert "when / Königsberg Castle" not in drawn
    assert any(d.endswith("/ Königsberg Castle") for d in drawn), drawn   # the name whole on its row
    clip = vc._clip_state()
    assert clip["rows"]["lone_function"] == []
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
    assert vc.single_gold_span(shown, gold, keep={2, 3, 6, 7}) == [2, 3, 6, 7]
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
