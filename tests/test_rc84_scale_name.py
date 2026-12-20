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


def test_lighthouse_of_alexandria_has_its_two_line_form_with_of_at_the_line_end():
    """rc84 ruling: "LIGHTHOUSE OF / ALEXANDRIA" is a form of its own, tried before any three-line form."""
    forms = graphics.name_forms("LIGHTHOUSE OF ALEXANDRIA")
    assert ["LIGHTHOUSE OF", "ALEXANDRIA"] in forms
    assert all(len(f) <= 2 for f in forms)          # its only three-line split sets "OF" alone


def test_the_pharos_name_is_drawn_without_a_lone_of(monkeypatch, tmp_path):
    """long34 (330 ft against the Great Pyramid): it was drawn "LIGHTHOUSE / OF / ALEXANDRIA"; it is drawn on two
    lines, "LIGHTHOUSE OF / ALEXANDRIA", clear of every tick."""
    st = _render(monkeypatch, lambda: graphics.render_scale(dict(PHAROS), tmp_path / "s.mp4", 1080, 1920,
                                                            narration="The Lighthouse of Alexandria rose about 330 "
                                                                      "feet."), fps=1)
    lines = [p.text for p in _lines(st)]
    assert lines == ["LIGHTHOUSE OF", "ALEXANDRIA"], (lines, st["omitted"])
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


def test_the_condor_beside_the_pyramid_is_named(monkeypatch, tmp_path):
    """P1 (nazca_lines_runway_paradox, nazca-biomorph-sizes): the condor, 134 m, lies beside the Great Pyramid; its
    name met the pyramid's foot near the ground on every form and was dropped. It rises over the bar's own columns,
    set from the bar's start, off the landmark and clear of every tick."""
    fact = {"value": 134.0, "unit": "m", "dimension": "length", "subject": "condor geoglyph of the Nazca Lines",
            "approximate": False}
    narration = ("Among more than 70 figurative animal and plant geoglyphs, the spider measures 47 meters long, the "
                 "hummingbird 93 meters, and the condor 134 meters.")
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920,
                                                            narration=narration), fps=1)
    lines = _lines(st)
    assert " ".join(p.text for p in lines) == "CONDOR GEOGLYPH OF THE NAZCA LINES", st["omitted"]
    assert not _name_rows(st)
    assert max(p.box[0] for p in lines) - min(p.box[0] for p in lines) <= 4    # set from one left edge
    assert _tick_gaps(st)[0][0] >= graphics.SCALE_TEXT_GAP
    bar = _bar(st, lines)                                               # the lying bar: left, top, right
    assert max(p.box[3] for p in lines) < bar[1]                         # over it
    assert min(p.box[0] for p in lines) < bar[2]                         # in its columns
    assert bar[1] - max(p.box[3] for p in lines) <= 16 + graphics.SCALE_NAME_RISE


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


def test_a_fine_ruler_is_the_nine_sixteen_drawings_alone():
    """P3 keeps 16:9 as it was: height_ruler's round steps are unchanged unless `fine` is asked for."""
    assert graphics.height_ruler(4.0 * 3.28084, "M") == [(0.0, "0 M")]
    assert [t for _f, t in graphics.height_ruler(4.0 * 3.28084, "M", fine=True)] == ["0 M", "2", "4"]
    assert [t for _f, t in graphics.height_ruler(7.0, "FT", fine=True)] == ["0 FT", "5"]
    assert [t for _f, t in graphics.height_ruler(1.75 * 3.28084, "M", fine=True)] == ["0 M", "1"]
    assert graphics.height_ruler(305.0, fine=True) == graphics.height_ruler(305.0)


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
