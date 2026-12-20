"""rc84 scale-graphic batch: the 9:16 bar's name and its ruler (the reviews of claude/r5-scale-h and r4 fixes C round
3: M1, L1, L2, L3, P1, P2, P3 and the lone function word).

- M1: fit() reserved the name's lines at the width right of the ruler (rule_x + 16) while a name that meets a tick is
  drawn past the tick column (name_x0), so over the taller bar a one-line reserve met a two-line name, the second line
  climbed into the heading's air and a tick yielded to the one-line form instead.
- L1, L3: the tick-yield fallback took the first form that fits, never the cheapest, and could leave a ruler reading
  "0 FT" alone; nothing tested the yield path's record, plate, ruler record and dash going together.
- P1: the condor geoglyph (134 m, beside the Great Pyramid) was drawn without its name: the stack met the pyramid's
  foot near the ground. P2: a stub of the ground line showed left of "0 M". P3: the 4 m pedestal's ruler read "0 M"
  alone.
- Lone function word: "LIGHTHOUSE / OF / ALEXANDRIA".

Every case is a real fact sheet's fact, except the 320 ft "Lighthouse of old Alexandria": a name whose one line fits
right of the ruler but not past its tick column, set over a bar taller than its landmark (Elizabeth Tower, 316 ft).
"""
import json

import numpy as np
import pytest

from src import graphics

from tests.test_r4_graphics_2026_11_02 import _render

from omission_ledger import omission_ledger

_AUTOUSE = (omission_ledger,)   # autouse: the omission ledger opens round each test, as make_all opens it

# an oracle of its own: the function words and a name's lower-case links that never stand alone on a line
FUNCTION_WORDS = {"A", "AN", "THE", "OF", "AND", "OR", "IN", "ON", "AT", "TO", "BY", "FOR", "FROM", "WITH",
                  "DE", "DU", "DES", "DEL", "DI", "DA", "LA", "LE", "VON", "VAN", "AL", "EL"}
PHAROS = {"value": 330, "unit": "ft", "dimension": "height", "subject": "Lighthouse of Alexandria (Pharos)",
          "approximate": True}
# taller than Elizabeth Tower (316 ft) with the pyramid excluded: the bar governs the drawing's height
OLD_PHAROS = {"value": 320, "unit": "ft", "dimension": "height", "subject": "Lighthouse of old Alexandria",
              "approximate": False, "excluded_references": ["R_PYRAMID"]}
PED4M = {"value": 4.0, "unit": "m", "dimension": "height", "subject": "pedestal of the Colossi of Memnon",
         "approximate": False}
YIELD_REASON = "its tick would run into the bar's name"


def _lines(st) -> list:
    return [p for n, p in st["plates"] if n.startswith("subject_name")]


def _rulers(st) -> list:
    return [p for n, p in st["plates"] if n.startswith("ruler")]


def _gap(a, b) -> float:
    return max(0.0, b[0] - a[2], a[0] - b[2], b[1] - a[3], a[1] - b[3])


def _tick_gaps(st) -> list:
    """Each name line's air to each axis figure run on to its tick's end (figures end 14 px left of rule_x, the tick
    runs to rule_x + 10)."""
    rulers = _rulers(st)
    tick_end = max(p.box[2] for p in rulers) + 24
    return sorted((_gap(ln.box, (r.box[0], r.box[1], max(r.box[2], tick_end), r.box[3])), r.text, ln.text)
                  for ln in _lines(st) for r in rulers)


def _bar(st, lines) -> tuple:
    """The gold bar's (left, top, right) on the last frame, between its name and the ground line."""
    ground = next(r["datum"] for r in st["record"]["rulers"] if r["value"] == 0)
    frame = np.asarray(st["frames"][-1]).astype(int)
    band = frame[int(max(p.box[3] for p in lines)) + 4:int(ground) - 3]
    ys, xs = np.nonzero(np.abs(band - np.array(graphics.brand.GOLD)).sum(axis=2) < 40)
    return xs.min(), ys.min() + int(max(p.box[3] for p in lines)) + 4, xs.max()


def _name_rows(st) -> list:
    return [r for r in st["omitted"] if "subject's name" in json.dumps(r, default=str)]


@pytest.mark.parametrize("name", ["LIGHTHOUSE OF ALEXANDRIA", "TEMPLE OF THE SUN", "CHAMP DE MARS",
                                  "PEDESTAL OF THE COLOSSI OF MEMNON", "MAUSOLEUM OF MOHAMMED ADIL SHAH",
                                  "CONDOR GEOGLYPH OF THE NAZCA LINES", "BASILICA OF NOTRE DAME DE LA GARDE"])
def test_no_name_form_sets_a_function_word_alone_on_a_line(name):
    """rc84: "LIGHTHOUSE / OF / ALEXANDRIA" stood a lone "OF" between two lines. Every form keeps the name whole and
    in order, and no line of a two- or three-line form is function words only."""
    forms = graphics.name_forms(name)
    assert forms and forms[0] == [name]
    for form in forms:
        assert " ".join(form) == name
        if len(form) > 1:
            assert not any(set(ln.split()) <= FUNCTION_WORDS for ln in form), form


def _label_px(text: str) -> float:
    return graphics.tracked_width(text, graphics.get_font(graphics.brand.TEXT_FONT, 28, weight=700, role="label"), 2)


NEVER_END = {"A", "AN", "THE", "OF", "IN", "ON", "AT", "TO", "BY", "FOR", "FROM", "NEAR", "WITH", "INTO", "ONTO",
             "VIA", "PER"}     # an oracle of its own: the operator's ruled never-end list (brand_system.LINE_END_NEVER)


def _never_ends(form) -> int:
    return sum(ln.split()[-1] in NEVER_END for ln in form[:-1])


@pytest.mark.parametrize("name, first_two_line", [
    ("LIGHTHOUSE OF ALEXANDRIA", ["LIGHTHOUSE", "OF ALEXANDRIA"]),
    ("PEDESTAL OF THE COLOSSI OF MEMNON", ["PEDESTAL OF THE COLOSSI", "OF MEMNON"]),
    ("TEMPLE OF THE SUN", ["TEMPLE", "OF THE SUN"]),
    ("MAUSOLEUM OF MOHAMMED ADIL SHAH", ["MAUSOLEUM", "OF MOHAMMED ADIL SHAH"]),
    ("CONDOR GEOGLYPH OF THE NAZCA LINES", ["CONDOR GEOGLYPH", "OF THE NAZCA LINES"])])
def test_a_never_end_line_end_is_the_last_resort(name, first_two_line):
    """rc84 review (MUST, label_never_cuts' HARD rule): a line ending on a never-end word won over a balanced form for
    being narrower ("LIGHTHOUSE OF / ALEXANDRIA" beat "LIGHTHOUSE / OF ALEXANDRIA" by 1.8 px; "PEDESTAL OF / THE
    COLOSSI OF MEMNON", "TEMPLE OF / THE SUN"). Every form that keeps the rule, of any line count, comes before any
    form that breaks it, which is drawn only where no other fits."""
    forms = graphics.name_forms(name, measure=_label_px)
    ends = [_never_ends(f) for f in forms]
    assert ends == sorted(ends, key=bool), list(zip(forms, ends, strict=True))
    assert next(f for f in forms if len(f) == 2) == first_two_line


def test_a_lone_last_word_ranks_after_a_form_without_one():
    """rc84 review: "CONDOR GEOGLYPH / OF THE NAZCA / LINES" left "LINES" alone on its last line where a three-line
    form without one exists. The heading engine's no-lone-row rule on the last row (tracked_wrap's STOP_LONE) ranks
    it after them, at any balance; a word that completes a phrase of its own (a participle) may stand alone."""
    three = [f for f in graphics.name_forms("CONDOR GEOGLYPH OF THE NAZCA LINES", measure=_label_px) if len(f) == 3]
    assert three[0] == ["CONDOR", "GEOGLYPH", "OF THE NAZCA LINES"]
    assert three.index(["CONDOR GEOGLYPH", "OF THE NAZCA", "LINES"]) > 0
    lone = [f for f in graphics.name_forms("GOL GUMBAZ'S CENTRAL DOME", measure=_label_px) if len(f) == 3]
    assert lone[0] == ["GOL", "GUMBAZ'S", "CENTRAL DOME"]


def test_the_pedestals_name_ends_no_line_on_a_never_end_word(monkeypatch, tmp_path):
    """rc84 review: the 4 m pedestal's 9:16 name was "PEDESTAL OF / THE COLOSSI OF MEMNON"; a two-line form that
    keeps the rule fits, so it is drawn."""
    st = _render(monkeypatch, lambda: graphics.render_scale(dict(PED4M), tmp_path / "s.mp4", 1080, 1920), fps=1)
    lines = [p.text for p in _lines(st)]
    assert " ".join(lines) == "PEDESTAL OF THE COLOSSI OF MEMNON" and not _never_ends(lines), lines


def test_the_pharos_name_is_drawn_without_a_lone_of(monkeypatch, tmp_path):
    """long34 (330 ft against the Great Pyramid): it was drawn "LIGHTHOUSE / OF / ALEXANDRIA"; it is drawn on two
    lines, clear of every tick. rc84 review: "LIGHTHOUSE OF /" ends on a never-end word, so it is the last resort:
    "LIGHTHOUSE / OF ALEXANDRIA" is tried first, and here its second line (2 px wider) meets the pyramid."""
    st = _render(monkeypatch, lambda: graphics.render_scale(dict(PHAROS), tmp_path / "s.mp4", 1080, 1920,
                                                            narration="The Lighthouse of Alexandria rose about 330 "
                                                                      "feet."), fps=1)
    lines = [p.text for p in _lines(st)]
    assert lines == ["LIGHTHOUSE OF", "ALEXANDRIA"], (lines, st["omitted"])
    forms = [f for f in graphics.name_forms("LIGHTHOUSE OF ALEXANDRIA") if len(f) == 2]
    assert forms.index(["LIGHTHOUSE", "OF ALEXANDRIA"]) < forms.index(lines)
    assert _tick_gaps(st)[0][0] >= graphics.SCALE_TEXT_GAP


def test_over_the_taller_bar_a_two_line_name_is_drawn_without_a_tick_yielding(monkeypatch, tmp_path):
    """M1: the bar (320 ft) governs the drawing; its name's one line fits right of the ruler (rule_x + 16) but not
    past the tick column. The reserve was one line, so the two-line form climbed into the heading's air and the
    "300" axis figure yielded to the one-line form. The reserve is the form the name is drawn in: two lines, every
    axis figure kept, each SCALE_TEXT_GAP from the name."""
    st = _render(monkeypatch, lambda: graphics.render_scale(dict(OLD_PHAROS), tmp_path / "s.mp4", 1080, 1920), fps=1)
    lines = [p.text for p in _lines(st)]
    assert " ".join(lines) == "LIGHTHOUSE OF OLD ALEXANDRIA" and len(lines) == 2, (lines, st["omitted"])
    assert [p.text for p in _rulers(st)] == ["0 FT", "100", "200", "300"]
    assert not [r for r in st["record"]["layout"]["axis_yielded"] if r["reason"] == YIELD_REASON]
    assert _tick_gaps(st)[0][0] >= graphics.SCALE_TEXT_GAP, _tick_gaps(st)[:3]
    assert not _name_rows(st)


def _one_line_only(monkeypatch):
    """The name's only form its one line: past the tick column it does not fit, so no place clears the ticks."""
    monkeypatch.setattr(graphics, "name_forms", lambda name, *a, **k: [[name]])


def test_the_yield_path_takes_the_figure_its_ruler_record_and_its_dash_together(monkeypatch, tmp_path):
    """L3: the tick-yield fallback had no test. Forced (the one-line form alone, which has no place clear of the
    ticks): the "300" its line meets yields. It is on the sidecar's axis_yielded and the omission ledger, and its
    plate, its ruler record and its tick's dash all go; "200" keeps its dash; the name is drawn whole."""
    _one_line_only(monkeypatch)
    st = _render(monkeypatch, lambda: graphics.render_scale(dict(OLD_PHAROS), tmp_path / "s.mp4", 1080, 1920), fps=1)
    assert [p.text for p in _lines(st)] == ["LIGHTHOUSE OF OLD ALEXANDRIA"], st["omitted"]
    assert [r["text"] for r in st["record"]["layout"]["axis_yielded"] if r["reason"] == YIELD_REASON] == ["300"]
    assert any(r.get("omitted") == "the axis figure 300" for r in st["omitted"])
    assert [p.text for p in _rulers(st)] == ["0 FT", "100", "200"]
    rows = st["record"]["rulers"]
    assert sorted(r["value"] for r in rows) == [0, 100, 200]
    datum = {r["value"]: r["datum"] for r in rows}
    y300 = datum[200] - (datum[100] - datum[200])                       # where its tick was drawn
    rule_x = max(p.box[2] for p in _rulers(st)) + 14                    # figures end 14 px left of the tick's root
    frame = np.asarray(st["frames"][-1]).astype(int)
    stone = np.abs(frame - np.array(graphics.brand.STONE_LT)).sum(axis=2) < 60

    def dash(y: float) -> int:
        return int(stone[round(y) - 2:round(y) + 3, rule_x - 4:rule_x + 9].sum())
    assert dash(datum[200]) > 10 and dash(y300) == 0, (dash(datum[200]), dash(y300))


def test_a_name_never_takes_the_rulers_last_figure_above_zero(monkeypatch, tmp_path):
    """L1: the fallback would leave the ruler reading "0 FT" alone, which gives no scale. With "300" the ruler's only
    figure above zero and the name's only form meeting its tick, the ruler keeps "300" and the name is recorded as
    dropped, never drawn over a bare "0 FT"."""
    _one_line_only(monkeypatch)
    monkeypatch.setattr(graphics, "height_ruler", lambda top, unit="FT", *a, **k: [(0.0, f"0 {unit}"), (300.0, "300")])
    st = _render(monkeypatch, lambda: graphics.render_scale(dict(OLD_PHAROS), tmp_path / "s.mp4", 1080, 1920), fps=1)
    assert [p.text for p in _rulers(st)] == ["0 FT", "300"], st["omitted"]
    assert not _lines(st)
    assert _name_rows(st) and "above zero" in json.dumps(_name_rows(st))


def test_the_fallback_takes_the_form_that_costs_the_fewest_ticks():
    """L1: the first form that fits was taken whatever it cost; the cheapest is taken (the first of equals), and a
    place that takes the last figure above zero is never one."""
    zero, a, b, c = object(), object(), object(), object()
    marks = [(0.0, 0.0, zero), (100.0, 0.0, a), (200.0, 0.0, b), (300.0, 0.0, c)]
    assert graphics.fewest_ticks_form([("tall", [b, c]), ("short", [c]), ("again", [b])], marks)[0] == "short"
    assert graphics.fewest_ticks_form([("free", []), ("short", [c])], marks)[0] == "free"
    assert graphics.fewest_ticks_form([("all", [a, b, c])], marks) is None
    assert graphics.fewest_ticks_form([("all", [a, b, c]), ("two", [b, c])], marks)[0] == "two"
    # rc84 review: nor the zero figure, the datum the ground line yields round (a name 40 px over the ground took it)
    assert graphics.fewest_ticks_form([("datum", [zero]), ("high", [b])], marks)[0] == "high"
    assert graphics.fewest_ticks_form([("datum", [zero, a])], marks) is None


def _block(boxes) -> tuple:
    bs = list(boxes)
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def _name_reading(st) -> dict:
    """The drawn name as one block: its air to its own bar (found in the last frame's gold under it), its air to the
    nearest other word on the drawing (an axis figure run on to its tick's end, the heading, the landmark's words),
    and the axis figures level with it."""
    lines = _lines(st)
    blk = _block(p.box for p in lines)
    bar = _bar(st, lines)
    rulers = _rulers(st)
    tick_end = max(p.box[2] for p in rulers) + 24
    others = [((p.box[0], p.box[1], max(p.box[2], tick_end), p.box[3]) if n.startswith("ruler") else p.box, p.text)
              for n, p in st["plates"] if not n.startswith(("subject_name", "block_label"))]
    return {"own": _gap(blk, (bar[0], bar[1], bar[2], bar[1] + 4)),
            "nearest": min((_gap(blk, b), t) for b, t in others),
            "level": [p.text for p in rulers if p.box[1] < blk[3] and blk[1] < p.box[3]]}


SEAT = 16 + 2      # px: a name's seat over its bar (nm_y), ink to ink, with a px of rounding either side
LEVEL_OK = 2 * 16 + 2   # px: risen by no more than its seat's air, a name may stand level with a figure, as seated


def _assert_name_reads_as_its_bars(st) -> None:
    """rc84 review P1's rule: a drawn name stands nearer its own bar than any other word, and risen past its seat's
    own air to its bar, level with no axis figure (rc84 re-review: within that, no further from its bar than a seated
    name, it may stand level as a seated one may); else it is recorded as dropped, never drawn as another element's
    label."""
    if not _lines(st):
        assert _name_rows(st), st["omitted"]
        return
    r = _name_reading(st)
    assert r["own"] < r["nearest"][0], r
    assert r["own"] <= LEVEL_OK or not r["level"], r


LYING_330 = {"value": 330.0, "unit": "ft", "dimension": "length", "approximate": False}


@pytest.mark.parametrize("subject, value, named", [("condor geoglyph of the Nazca Lines", 330.0, False),
                                                   ("condor geoglyph of the Nazca Lines", 455.0, False),
                                                   ("Lighthouse of Alexandria", 330.0, True),
                                                   ("Mausoleum of Mohammed Adil Shah", 330.0, True)])
def test_a_risen_name_never_reads_as_another_elements_label(monkeypatch, tmp_path, subject, value, named):
    """rc84 review P1 (MUST): a lying bar's name rose up to SCALE_NAME_RISE however far that took it from its bar.
    Beside the Great Pyramid at 330 ft the condor geoglyph's rose ~110 px, level with "400 -" and the pyramid's apex,
    ~126 px over its bar ("400 - CONDOR GEOGLYPH"); the Pharos's and the Mausoleum's ~30 px under "GREAT PYRAMID"
    and 50-79 px over their bar. A lift is taken only while the name stays nearer its bar than any other word and
    level with no axis figure; else the fallback: the ticks it meets yield (it may rise there too, under the same
    rule; never the zero figure nor the last above it), or it is dropped and recorded. The Pharos's and the
    Mausoleum's names sit 30-47 px over their bar, "100" to "300" yielding (as on 928de8b6, which kept the Pharos's);
    the condor's, wider, has no such place and is recorded (as on 928de8b6), at 455 ft too (risen ~58 px, ~74 px over
    its bar, 46 px from "200 -")."""
    fact = dict(LYING_330, subject=subject, value=value)
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920,
                                                            narration="It runs about 330 feet."), fps=1)
    _assert_name_reads_as_its_bars(st)
    assert bool(_lines(st)) == named, st["omitted"]
    assert [p.text for p in _rulers(st)][:1] == ["0 FT"] and len(_rulers(st)) >= 2


def test_the_condor_beside_the_pyramid_is_named_only_where_it_reads_as_its_bars(monkeypatch, tmp_path):
    """P1 (nazca_lines_runway_paradox, nazca-biomorph-sizes): the condor, 134 m, lies beside the Great Pyramid; its
    name meets the pyramid's foot near the ground on every form. Risen 64 px it stood level with "100 -", ~79 px over
    its bar and 46 px from that figure: the same misreading as the 330 ft condor's (review P1). No lift keeps it nearer
    its bar than the ruler's figures and the seated forms meet the pyramid, so it is dropped and recorded, the ruler
    whole, as on 928de8b6; never drawn reading as the "100" figure's label."""
    fact = {"value": 134.0, "unit": "m", "dimension": "length", "subject": "condor geoglyph of the Nazca Lines",
            "approximate": False}
    narration = ("Among more than 70 figurative animal and plant geoglyphs, the spider measures 47 meters long, the "
                 "hummingbird 93 meters, and the condor 134 meters.")
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920,
                                                            narration=narration), fps=1)
    _assert_name_reads_as_its_bars(st)
    assert [p.text for p in _rulers(st)] == ["0 M", "50", "100"]


def test_a_risen_name_that_reads_as_its_bars_is_kept(monkeypatch, tmp_path):
    """The rule is no ban on rising: a name that meets the landmark at its seat and stays nearer its bar than any other
    word when it rises is drawn risen (the condor geoglyph at 107 ft: ~8 px up, ~23 px over its bar, ~48 px from the
    nearest axis figure)."""
    fact = {"value": 107.0, "unit": "ft", "dimension": "length", "subject": "condor geoglyph of the Nazca Lines",
            "approximate": False}
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920), fps=1)
    assert " ".join(p.text for p in _lines(st)) == "CONDOR GEOGLYPH OF THE NAZCA LINES", st["omitted"]
    _assert_name_reads_as_its_bars(st)
    assert _name_reading(st)["own"] > SEAT                               # risen off its seat


def test_the_landmarks_words_keep_more_air_from_the_name_than_it_has_to_its_bar(monkeypatch, tmp_path):
    """rc84 review P1: the landmark's figure and note are placed after the name, 6 px clear of it (clear_n), so a name
    could stand nearer "GREAT PYRAMID" than its bar. They keep more air from each of the bar's words than that word
    has to its bar."""
    monkeypatch.setattr(graphics, "reads_with_its_bar", lambda *a, **k: True)   # the old lift: any rise that fits
    fact = dict(LYING_330, subject="Lighthouse of Alexandria")
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920,
                                                            narration="It runs about 330 feet."), fps=1)
    lines = _lines(st)
    assert lines, st["omitted"]
    blk = _block(p.box for p in lines)
    own = _name_reading(st)["own"]
    words = [p for n, p in st["plates"] if n.startswith(("ref_label", "ref_note", "ref_name"))]
    assert words and min(_gap(blk, p.box) for p in words) > own, (own, [(p.text, _gap(blk, p.box)) for p in words])


def test_a_never_end_form_is_told_from_the_kept_forms():
    """rc84 re-review: the caller tries the kept forms (seated, then risen) before the last-resort ones, told apart by
    the HARD line-end rule."""
    assert graphics.breaks_line_end(["CONDOR", "GEOGLYPH OF", "THE NAZCA LINES"])
    assert graphics.breaks_line_end(["TOWER OF", "THE WINDS"])
    assert not graphics.breaks_line_end(["CONDOR GEOGLYPH", "OF THE NAZCA", "LINES"])
    assert not graphics.breaks_line_end(["LIGHTHOUSE OF ALEXANDRIA"])
    forms = graphics.name_forms("TOWER OF THE WINDS", measure=_label_px)
    hard = [graphics.breaks_line_end(f) for f in forms]
    assert hard == sorted(hard) and any(hard), list(zip(forms, hard, strict=True))


CONDOR_35M = {"value": 35.0, "unit": "m", "dimension": "length", "subject": "condor geoglyph of the Nazca Lines",
              "approximate": False}


@pytest.mark.parametrize("excluded", [[], ["R_PYRAMID"]])
def test_a_kept_form_risen_beats_a_never_end_form_seated(monkeypatch, tmp_path, excluded):
    """rc84 re-review (MUST, rule 2's order): the condor geoglyph at 35 m was drawn "CONDOR / GEOGLYPH OF / THE NAZCA
    LINES" seated: every form was tried seated before any rose, so a last-resort form at its seat beat a kept one
    4 px up. A never-end form is drawn only where no other form fits clear of the ticks: "CONDOR GEOGLYPH / OF THE
    NAZCA / LINES", 4 px up, the ruler whole, ~18 px over its bar and ~46 px from "0 M"."""
    fact = dict(CONDOR_35M, excluded_references=excluded)
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920), fps=1)
    assert [p.text for p in _lines(st)] == ["CONDOR GEOGLYPH", "OF THE NAZCA", "LINES"], st["omitted"]
    assert [p.text for p in _rulers(st)] == ["0 M", "50"]
    assert not st["record"]["layout"]["axis_yielded"]
    _assert_name_reads_as_its_bars(st)


def _kept_forms_only(monkeypatch):
    forms = graphics.name_forms
    monkeypatch.setattr(graphics, "name_forms",
                        lambda *a, **k: [f for f in forms(*a, **k) if not graphics.breaks_line_end(f)])


@pytest.mark.parametrize("case", ["long34", "tower330"])
def test_a_never_end_form_clear_of_the_ticks_beats_a_kept_form_that_costs_a_figure(monkeypatch, tmp_path, case):
    """rc84 re-review: the rule is that a never-end form is drawn only where no other form fits clear of the ticks;
    it still comes before the tick-yield fallback. The Pharos (330 ft tall) and the Tower of the Winds (330 ft lying)
    keep their never-end form and the whole ruler; with the kept forms alone a figure would yield."""
    fact, lines = {"long34": (dict(PHAROS), ["LIGHTHOUSE OF", "ALEXANDRIA"]),
                   "tower330": (dict(LYING_330, subject="Tower of the Winds"), ["TOWER OF", "THE WINDS"])}[case]
    whole = ["0 FT", "100", "200", "300", "400"]
    st = _render(monkeypatch, lambda: graphics.render_scale(dict(fact), tmp_path / "s.mp4", 1080, 1920), fps=1)
    assert [p.text for p in _lines(st)] == lines, st["omitted"]
    assert [p.text for p in _rulers(st)] == whole and not st["record"]["layout"]["axis_yielded"]
    _assert_name_reads_as_its_bars(st)
    _kept_forms_only(monkeypatch)
    kept = _render(monkeypatch, lambda: graphics.render_scale(dict(fact), tmp_path / "k.mp4", 1080, 1920), fps=1)
    assert [p.text for p in _rulers(kept)] != whole, [p.text for p in _lines(kept)]


def test_a_name_risen_within_its_seats_air_may_stand_level_with_a_figure(monkeypatch, tmp_path):
    """rc84 re-review (level clause): the Lighthouse of Alexandria, 455 ft lying, rose ~7 px; level with "200 -", it
    took the yield path and "100" to "300" yielded. Risen by no more than its seat's own air to its bar it stands no
    further from the bar than a seated name may, and may stand level with a figure as a seated one does; nearer its bar
    than any other word at every lift: ~23 px over its bar, ~44 px from "100 -", the ruler whole."""
    fact = dict(LYING_330, subject="Lighthouse of Alexandria", value=455.0)
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920), fps=1)
    assert _lines(st), st["omitted"]
    assert [p.text for p in _rulers(st)] == ["0 FT", "100", "200", "300", "400"]
    assert not st["record"]["layout"]["axis_yielded"]
    r = _name_reading(st)
    assert SEAT < r["own"] <= LEVEL_OK and r["level"], r
    _assert_name_reads_as_its_bars(st)


def test_a_heights_ground_line_starts_at_its_zero_figure(monkeypatch, tmp_path):
    """P2: on the condor's 9:16 drawing a stub of the ground line showed left of "0 M" ("-0 M"). The line starts
    right of its zero figure; nothing of it stands left of it."""
    fact = {"value": 134.0, "unit": "m", "dimension": "length", "subject": "condor geoglyph of the Nazca Lines",
            "approximate": False}
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920), fps=1)
    zero = next(r for r in st["record"]["rulers"] if r["value"] == 0)
    z_box = next(p.box for p in _rulers(st) if p.text.startswith("0 "))
    assert z_box[0] > graphics.inset_x0(1080, 1920) + 4                 # a narrow "0 M": there was room for a stub
    frame = np.asarray(st["frames"][-1]).astype(int)
    bone = np.abs(frame - np.array(graphics.brand.BONE)).sum(axis=2) < 60
    y = round(zero["datum"])
    assert not bone[y - 3:y + 3, :int(z_box[0])].any()
    assert bone[y - 3:y + 3, int(z_box[2]) + 12:int(z_box[2]) + 40].any()   # the line itself is drawn right of it


def test_the_pedestals_ruler_carries_a_figure_above_zero(monkeypatch, tmp_path):
    """P3 (singing_colossi fact 3): the 4 m pedestal's 9:16 ruler read "0 M" alone (its round step is 10). A ruler
    under one step of ten takes the largest fine step that gives it a figure: 2 and 4 M, each standing at its true
    height on the ruler."""
    fact = {"value": 4.0, "unit": "m", "dimension": "height", "subject": "pedestal of the Colossi of Memnon",
            "approximate": False}
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920), fps=1)
    assert [p.text for p in _rulers(st)] == ["0 M", "2", "4"]
    rows = {r["value"]: r["datum"] for r in st["record"]["rulers"]}
    assert abs((rows[0] - rows[2]) - (rows[2] - rows[4])) <= 1.5          # one step apart, the same px each
    assert " ".join(p.text for p in _lines(st)) == "PEDESTAL OF THE COLOSSI OF MEMNON"


def test_a_fine_ruler_is_the_vertical_drawings_alone():
    """P3 keeps 16:9 as it was: height_ruler's round steps are unchanged unless `fine` is asked for, and only the
    vertical drawing asks (_render_scale_vertical: the Reel's 9:16 and the carousel's slide drawing, drawing_floor;
    _render_scale_wide draws 16:9)."""
    assert graphics.height_ruler(4.0 * 3.28084, "M") == [(0.0, "0 M")]
    assert [t for _f, t in graphics.height_ruler(4.0 * 3.28084, "M", fine=True)] == ["0 M", "2", "4"]
    assert [t for _f, t in graphics.height_ruler(7.0, "FT", fine=True)] == ["0 FT", "5"]
    assert [t for _f, t in graphics.height_ruler(1.75 * 3.28084, "M", fine=True)] == ["0 M", "1"]
    assert graphics.height_ruler(305.0, fine=True) == graphics.height_ruler(305.0)


@pytest.mark.parametrize("top", [40.0, 45.0, 49.9])
def test_a_fine_ruler_takes_its_step_by_its_count_of_figures(top):
    """rc84 review: the fine path took the largest of 5, 2, 1 and 0.5 at or under the top, so a top of 40 to 50 units
    (the round step 50 gives no figure) took 5: eight or nine figures. It takes the step that gives the round step's
    count, one to RULER_FIGURES: 20, so 20 and 40."""
    marks = graphics.height_ruler(top, "FT", fine=True)
    assert [t for _f, t in marks] == ["0 FT", "20", "40"]
    assert 1 <= len(marks) - 1 <= graphics.RULER_FIGURES
    for value in (0.7, 1.9, 4.0, 5.5, 9.0, 12.0, 35.0, 45.0, 150.0, 330.0):
        assert 1 <= len(graphics.height_ruler(value, "FT", fine=True)) - 1 <= max(graphics.RULER_FIGURES, value // 100)


def test_the_carousel_drawing_shares_the_fine_ruler_the_ground_line_and_the_bars_figure_row(monkeypatch, tmp_path):
    """rc84 review (scope): the carousel's slide drawing (render_scale drawing_floor) is laid out by
    _render_scale_vertical too, so it takes the fine ruler (P3: the pedestal's ruler read "0 M" alone) and the ground
    line from its zero figure (P2). Its "4 -" stood 3 px under the row of the bar's figure ("4.0 M"), nearer it in
    height than the figure stands over its bar, and read as one row with it: the axis figure yields, recorded on the
    sidecar and the ledger, as a tick yields to the bar's name; "2" keeps the ruler's scale."""
    st = _render(monkeypatch, lambda: graphics.render_scale(dict(PED4M), tmp_path / "s.mp4", 1296, 1100,
                                                            drawing_floor=graphics.diagram_label_floor(1440)), fps=1)
    plates = dict(st["plates"])
    assert plates["block_label"].text.startswith("4.0 M")
    assert [p.text for p in _rulers(st)] == ["0 M", "2"]
    yielded = st["record"]["layout"]["axis_yielded"]
    assert [r["text"] for r in yielded] == ["4"] and "row of the bar's figure" in yielded[0]["reason"]
    assert any(r.get("omitted") == "the axis figure 4" for r in st["omitted"])
    lab = plates["block_label"].box
    assert all(max(p.box[1] - lab[3], lab[1] - p.box[3]) > SEAT for p in _rulers(st))   # no figure on its row
    zero = next(r for r in st["record"]["rulers"] if r["value"] == 0)
    z_box = next(p.box for p in _rulers(st) if p.text.startswith("0 "))
    frame = np.asarray(st["frames"][-1]).astype(int)
    bone = np.abs(frame - np.array(graphics.brand.BONE)).sum(axis=2) < 60
    y = round(zero["datum"])
    assert not bone[y - 3:y + 3, :int(z_box[0])].any()                  # no stub left of "0 M"


def test_a_moved_standing_name_is_set_from_one_left_edge_over_its_bar(monkeypatch, tmp_path):
    """L2: a standing bar's name that meets a tick moved past the tick column as a centred block and hung about 114 px
    past its bar toward the landmark (gol178). Moved, its lines are set from one left edge, which stands over the
    bar's own columns."""
    fact = {"value": 178.0, "unit": "ft", "dimension": "height", "subject": "Mausoleum of Mohammed Adil Shah",
            "approximate": True}
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920), fps=1)
    lines = _lines(st)
    assert " ".join(p.text for p in lines) == "MAUSOLEUM OF MOHAMMED ADIL SHAH"
    lefts = [p.box[0] for p in lines]
    assert max(lefts) - min(lefts) <= 4, lefts                          # one left edge (ink side-bearings aside)
    bar = _bar(st, lines)
    assert bar[0] <= min(lefts) <= bar[2]                               # set from within the bar's columns
    assert _tick_gaps(st)[0][0] >= graphics.SCALE_TEXT_GAP
