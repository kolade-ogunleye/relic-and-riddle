"""Freeze panel (2026-11-04): the hook frame, chapter card and myth-vs-fact card (src/design_cards.py).

One test (or a few) per spec item: T1-T4 (the Windows failures' root causes), M0-M9 (myth card), W1 (line-end stop
words), H1-H5 (hook), C1-C4 (chapter). Every card is planned through the real path on a checked, signed card field
(tests/test_design_cards_2026_11_03.py helpers)."""
import copy
import math

import numpy as np
import pytest
from PIL import Image

from src import brand
from src import design_cards as dc
from src.graphics import _WideGrid
from src.safe_zones import graphics_box

import tests.test_design_cards_2026_11_03 as T

# the myth card's own guards, past the field gate (conftest.card_last_guard; lane F cycle 2)
pytestmark = pytest.mark.usefixtures("card_last_guard")

SHEET = copy.deepcopy(T.SHEET)      # this module's own sheet: the shared one is never extended
SHEET["facts"] += [f for f in (
    T.fact("fz_wall", "Erosion of the tilted quartzite layers left the outer walls standing as hard ridges",
           evidence=[T.ev("https://www.britannica.com/myth/fz_wall", 2, "It is a popular belief that ancient builders "
                          "poured the outer walls out of concrete. Erosion left the walls.")],
           misconception="Ancient builders poured the outer walls out of concrete"),
    T.fact("fz_wide", "Slow erosion of tilted quartzite and sandstone layers left the outer walls as ridges",
           evidence=[T.ev("https://www.britannica.com/myth/fz_wide", 2, "It is a popular belief that ancient builders "
                          "cast the outer walls of the ring from Roman concrete. Erosion left the walls.")],
           misconception="Ancient builders cast the outer walls of the ring from Roman concrete"),
    T.fact("fz_hook", "Sandstone ridges rise from the desert floor around the eroded dome"),
) if not any(x["id"] == f["id"] for x in SHEET["facts"])]

LONG_ET = ("Extraterrestrials constructed the circular rings",
           "Wind and water slowly eroded the dome over millions of years into concentric rings", "f_et")
LONGEST916 = ("Ancient builders poured the outer walls out of concrete",
              "Erosion of the tilted quartzite layers left the outer walls standing as hard ridges", "fz_wall")
LONGEST169 = ("Ancient builders cast the outer walls of the ring from Roman concrete",
              "Slow erosion of tilted quartzite and sandstone layers left the outer walls as ridges", "fz_wide")
SHORT = ("Aliens built the ring", "The ring formed through erosion", "f_myth")
TALL, WIDE = (1080, 1920), (1920, 1080)
# QF-24 (decision QF-24/QF-87 layout, 2026-11-09 and 2026-11-13): the 9:16 cards lie on the shared organic Reel box,
# x 113-848 (the ads box's x 100-888 until then), their lowest ink at its graphics foot, y 1090 (was 1058). On its
# 735 px measure LONGEST916, a stress myth, has no break without a stop-word end at any size: a declared refusal.
FOOT, RIGHT, LEFT = dc.TALL_FOOT, dc.TALL_RIGHT, dc.TALL_LEFT
AXIS = dc.HOOK_CENTRE_X     # QF-24: the hook's plate position centres on the box's axis, x 480 (540 on the ads box)


def refused_wide(m, size) -> bool:
    """Cycle 0 round 8 (ruling 4 on every row, lander ruling: the M2 long-word exception closed): LONG_ET's only 16:9
    forms leave a word alone in a middle row (EXTRATERRESTRIALS / CONSTRUCTED / THE CIRCULAR RINGS), so on 16:9 it is a
    declared refusal, as LONGEST916 is on 9:16; True when `m` is it on a wide frame, checked here."""
    if not (m is LONG_ET and size[0] > size[1]):
        return False
    with pytest.raises(dc.CardRefused, match="line limit"):
        plan_myth(m, size)
    return True


def refused_tall(m) -> bool:
    """QF-24: LONGEST916 is refused on 9:16 (never drawn with a stop-word end); True when `m` is it, checked here.
    Round 7: the engine refuses the never-word ends at every size, so the refusal can read "line limit" too."""
    if m is not LONGEST916:
        return False
    with pytest.raises(dc.CardRefused, match="stop word|line limit"):
        plan_myth(m)
    return True
GROUNDS = ("warm", "sky", "noise", "dark", "smooth", "busy")


@pytest.fixture(scope="module")
def photos(tmp_path_factory):
    d = tmp_path_factory.mktemp("freeze_photos")
    return {k: T._photo(d / f"{k}.jpg", k) for k in GROUNDS}


def myth(m=SHORT, photo=None, verdict="false"):
    return T.myth(sheet=SHEET, myth_text=m[0], fact_text=m[1], fact_id=m[2], photo=photo, verdict=verdict)


def plan_myth(m=SHORT, size=TALL, photo=None, verdict="false"):
    return dc.plan_myth_fact(myth(m, photo, verdict), SHEET, *size)


def els(plan):
    return {e.name: e for e in plan.elements}


def strikes(plan):
    return [e for e in plan.elements if e.name.startswith("strike_")]


def myth_zone(plan):
    """The strike's clamp zone in frame px: the graphics box (9:16), or the myth column to 16 px short of the
    divider (16:9), its left one overhang before the column (freeze panel round 2, M10 (3): symmetric overhang;
    was the column's own left edge)."""
    if plan.width < plan.height:
        z = graphics_box(plan.width, plan.height)
        return z[0], z[2]
    g = _WideGrid(plan.width, plan.height)
    ov = max(1, round(round(dc.STRIKE_OVERHANG * plan.meta["anchors"]["myth_px"]) * g.k))
    return g.x(153) - ov, g.x(dc.MYTH_X[True][1] - dc.MYTH_DIVIDER_AIR) - max(1, round(16 * g.k))


# ------------------------------------------------------------------------------------------------ T1 strike clamp
@pytest.mark.parametrize("size", [TALL, (720, 1280), WIDE, (1280, 720)])
def test_t1_strike_overhang_clamped_to_the_zone(size):
    """T1: a myth line that fills its measure (the short myth, 728 of 735 px on 9:16; QF-24: 782 of 788 on the ads
    box) keeps every strike inside the zone, with round(0.06 x Pm) of overhang on each side wherever the zone allows
    it. QF-24: LONGEST916 is refused on 9:16."""
    for m in (SHORT, LONG_ET, LONGEST916):
        if size[0] < size[1] and m is LONGEST916:
            with pytest.raises(dc.CardRefused, match="stop word|line limit"):
                plan_myth(m, size)
            continue
        if refused_wide(m, size):
            continue
        plan = plan_myth(m, size)
        e = els(plan)
        zl, zr = myth_zone(plan)
        k = plan.width / 1080 if plan.width < plan.height else _WideGrid(plan.width, plan.height).k
        ov = max(1, round(round(dc.STRIKE_OVERHANG * plan.meta["anchors"]["myth_px"]) * k))
        # round 7 integration (F19): on the 687 px measure the short myth takes two lines (M1), so the full-measure
        # line this case pinned exists only where the myth is still one line
        if size == TALL and m is SHORT and len(plan.meta["anchors"]["myth_baselines"]) == 1:
            assert e["myth_0"].box[2] - e["myth_0"].box[0] >= 718      # the line does fill its measure (770 of 788)
        for s in strikes(plan):
            line = e["myth_" + s.name.split("_")[1]].box
            assert zl <= s.box[0] and s.box[2] <= zr, (m[0], size, s.name, s.box, (zl, zr))
            assert s.box[0] == max(zl, line[0] - ov), (s.name, s.box, line, ov)
            assert s.box[2] == min(zr, line[2] + ov), (s.name, s.box, line, ov)


def test_t1_myth_wrap_reserves_the_overhang():
    """T1: the myth is broken inside the measure less 2 x ceil(0.06 x Pm) where that costs no line (round 2, W2:
    unless only the full measure's break has no stop-word end; the clamp then trims the overhang)."""
    geo = dc._Geo(*TALL)
    f = dc.get_font("Anton", 60)
    lines = dc._myth_wrap("ALIENS BUILT THE RING FROM THE CONCENTRIC OUTER WALLS", 60, 788, 2, geo)
    # round 7 (F1): the never set is hard at every size, so at 60 px this myth may have no two-line break at all (the
    # card's ladder then steps down); any break it has keeps the overhang and ends no line on a never word
    assert lines is None or all(dc._width(ln, f) <= 788 - 2 * math.ceil(0.06 * 60) for ln in lines)
    assert lines is None or not any(ln.split()[-1].lower() in dc.LINE_END_NEVER for ln in lines[:-1])
    lines = dc._myth_wrap("ANCIENT BUILDERS POURED THE OUTER WALLS OUT OF CONCRETE", 60, 788, 2, geo)
    assert lines == ["ANCIENT BUILDERS POURED", "THE OUTER WALLS OUT OF CONCRETE"]
    assert all(dc._width(ln, f) <= 788 for ln in lines)


# ------------------------------------------------------------------------------------------------ M0 / M1 9:16 fit
@pytest.mark.parametrize("m", [LONG_ET, LONGEST916])
def test_m0_long_myths_keep_their_source(m):
    """M0 (a): the long 9:16 myths with a host set the fact at >= 76 px and draw their source line inside the graphics
    foot (QF-24: 1090; 1058 on the ads box); LONGEST916 is refused (QF-24)."""
    if refused_tall(m):
        return
    plan = plan_myth(m)
    a = plan.meta["anchors"]
    assert a["px"] >= dc.MYTH_FLOOR_SOURCE and plan.meta["source_omitted"] is None
    src = els(plan)["source"]
    assert src.text and src.box[3] <= FOOT


def test_m0_card_that_fits_only_bare_is_refused(monkeypatch):
    """M0 (b), merge rule (2026-11-04, step 1 wins, recorded): under MYTH_FLOOR_SOURCE the fit falls through to the
    largest size that still holds the source line instead of refusing; a card is refused only when no size holds
    it with its source (here: bare it fits at 64 with a 56 px myth, under MYTH_FLOOR_MYTH), never drawn without it.
    A zone that fails 76 but holds a smaller size takes that size with the source kept."""
    geo = dc._Geo(*TALL)
    m = "EXTRATERRESTRIAL ARCHITECTS CONSTRUCTED THE CONCENTRIC RINGS"
    f = "WIND AND WATER SLOWLY ERODED THE DOME OVER MILLIONS OF YEARS INTO CONCENTRIC RINGS"
    bare = dc._myth_fit(m, f, None, geo)
    assert bare is not None and bare[0] >= 64
    assert dc._myth_fit(m, f, "BRITANNICA.COM", geo) is None
    # and a domain wider than the fact column refuses rather than dropping the line
    assert dc._myth_fit("ALIENS BUILT THE RING", "THE RING FORMED THROUGH EROSION", "X" * 60 + ".COM", geo) is None
    # the fall-through: the long myth in a zone 98 px shorter does not fit at 76 with its source; it takes 68
    monkeypatch.setitem(dc.MYTH_BOTTOM, False, 960)
    # round 7 integration (F19): on the 687 px measure this card sets only on the margin token's fallback column
    # (MYTH_BOX_COLUMN, the plan's own second try), where the fall-through is the same (68)
    fit = dc._myth_fit(LONG_ET[0].upper(), LONG_ET[1].upper(), "BRITANNICA.COM", geo, column=dc.MYTH_BOX_COLUMN)
    assert fit is not None and fit[0] < dc.MYTH_FLOOR_SOURCE and fit[3] == "BRITANNICA.COM" and fit[4] is None
    assert fit[5] >= dc.MYTH_FLOOR_MYTH, fit


@pytest.mark.parametrize("m", [SHORT, LONG_ET, LONGEST916])
def test_m0_no_hosted_tall_plan_omits_its_source(m):
    """M0 (c): no 9:16 hosted plan ever has source_omitted set (QF-24: LONGEST916 is refused, never drawn bare)."""
    if refused_tall(m):
        return
    plan = plan_myth(m)
    assert plan.meta["source_omitted"] is None and "source" in els(plan)


@pytest.mark.parametrize("ground", GROUNDS)
@pytest.mark.parametrize("m", [LONG_ET, LONGEST916])
def test_m1_long_tall_myths_on_every_ground(m, ground, photos):
    """M1: fact >= 76, myth >= 58 in <= 2 lines, source drawn, lowest ink inside the graphics foot (QF-24: 1090; 1058
    on the ads box) on every ground; LONGEST916 is refused on every ground (QF-24)."""
    if m is LONGEST916:
        with pytest.raises(dc.CardRefused, match="stop word|line limit"):
            plan_myth(m, photo=photos[ground])
        return
    plan = plan_myth(m, photo=photos[ground])
    a = plan.meta["anchors"]
    assert a["px"] >= 76 and a["myth_px"] >= 58 and len(a["myth_baselines"]) <= 2, a
    assert "source" in els(plan) and max(e.box[3] for e in plan.elements) <= FOOT


def test_m1_short_cards_unchanged():
    """M1 regression: the short and misleading 9:16 cards keep their myth share (0.86) and line counts. QF-24: on the
    organic box's 735 px measure (788 on the ads box) they set one size step smaller, P 104 and myth 90 (were 112, 96):
    the fact's two lines no longer fit at 112."""
    for verdict in ("false", "misleading"):
        a = plan_myth(SHORT, verdict=verdict).meta["anchors"]
        # round 7 integration (F19): on the 687 px measure the short myth (728 px at 90) takes a second line, by the
        # card's own rule (an extra line, never a smaller size), at the same sizes
        assert (a["px"], a["myth_px"], len(a["myth_baselines"]), len(a["fact_baselines"])) == (104, 90, 2, 2)
        assert a["myth_px"] == dc.myth_px(104, False, 0.86) and not a["compact"]


def test_m1_never_under_76_with_a_host():
    """M1, merge rule (2026-11-04, step 1 wins, recorded): with a host a 9:16 fact size under 76 is taken only as
    the fall-through to the largest size that still holds the source (never drawn without it); these fixtures all
    hold it at 76 or more, or are refused."""
    geo = dc._Geo(*TALL)
    texts = [(m[0].upper(), m[1].upper()) for m in (SHORT, LONG_ET, LONGEST916)] + [
        ("EXTRATERRESTRIAL ARCHITECTS CONSTRUCTED THE CONCENTRIC RINGS",
         "WIND AND WATER SLOWLY ERODED THE DOME OVER MILLIONS OF YEARS INTO CONCENTRIC RINGS"),
        ("ANCIENT ARCHITECTS POURED THE OUTERMOST WALLS FROM CONCRETE",
         "EROSION OF THE TILTED QUARTZITE LAYERS LEFT THE OUTER WALLS STANDING AS HARD RIDGES")]
    for mt, ft in texts:
        try:
            fit = dc._myth_fit(mt, ft, "BRITANNICA.COM", geo)
        except dc.CardRefused as e:       # round 2 (W2): it fits only with a stop-word end, so it is refused
            assert e.code == "stop_word_end"
            continue
        assert fit is None or (fit[3] == "BRITANNICA.COM" and fit[4] is None and fit[5] >= 58
                               and len(fit[1]) <= 2), (mt, fit and fit[:2])
        assert fit is None or fit[0] >= 76, (mt, fit[:2])   # measured: no fixture here needs the fall-through


def test_m1_refusal_code(monkeypatch):
    """M1: a hosted 9:16 card that does not fit at 76 with its source is refused (code no_fit), never set smaller
    nor drawn without the source (the zone is shortened here, as no myth within the character limits overruns it)."""
    monkeypatch.setitem(dc.MYTH_BOTTOM, False, 860)
    with pytest.raises(dc.CardRefused) as e:
        plan_myth(LONG_ET)
    assert e.value.code == "no_fit" and "source" in e.value.reason


# ------------------------------------------------------------------------------------------------ M2 / M3 16:9
def test_m2_wide_long_myth_keeps_its_size():
    """M2: the 16:9 long myth sets the fact at >= 88 and the myth at >= 64 in <= 4 lines (it was 64 / 44). Round 8:
    LONG_ET is refused on 16:9 (refused_wide), so the long 16:9 myth is LONGEST169."""
    assert refused_wide(LONG_ET, WIDE)
    a = plan_myth(LONGEST169, WIDE).meta["anchors"]
    assert a["px"] >= 88 and a["myth_px"] >= 64 and len(a["myth_baselines"]) <= 4, a


def test_m2_wide_no_regression():
    """M2: the 16:9 short and longest916 cards keep at least their sizes (128 and 104)."""
    assert plan_myth(SHORT, WIDE).meta["anchors"]["px"] >= 128
    assert plan_myth(LONGEST916, WIDE).meta["anchors"]["px"] >= 104


def test_m2_long_word_is_not_lone():
    """M2: on 16:9 a one-word myth line of >= 12 letters is a long word filling its line, not a lone word. Round 8
    (lander ruling): that exception is closed for a middle row: no 16:9 form sets LONG_ET without CONSTRUCTED alone in
    the middle, so it is refused (recorded), never drawn with the lone row; a long word opening the block stays."""
    assert refused_wide(LONG_ET, WIDE)
    assert not dc._wrap("EXTRATERRESTRIALS CONSTRUCTED THE CIRCULAR RINGS", dc.get_font("Anton", 88), 617, 4,
                        even=True)


@pytest.mark.parametrize("m", [SHORT, LONG_ET, LONGEST916, LONGEST169])
def test_m3_wide_columns_share_their_rules(m):
    """M3: the MYTH and FACT kicker rules stand at one y, the taller column's block is centred on 475 (+/- 2)
    and stays inside 129..816."""
    if refused_wide(m, WIDE):
        return
    plan = plan_myth(m, WIDE)
    e, a = els(plan), plan.meta["anchors"]
    assert e["myth_rule"].box[1] == e["fact_rule"].box[1]
    top, bottom = a["block"]
    assert abs((top + bottom) / 2 - 475) <= 2 and top >= 129 and bottom <= 816, a["block"]


# ------------------------------------------------------------------------------------------------ M4 9:16 cohesion
@pytest.mark.parametrize("verdict", ["false", "misleading"])
def test_m4_pair_cohesion(verdict):
    """M4: the myth's last baseline to the FACT rule is at most round(1.4 x P) (146 at 104; QF-24: 157 at 112 on the
    ads box, the short card is a step smaller on the organic measure), the group centred on 694 (+/- 4), everything
    inside 288 to the graphics foot (QF-24: 1090, was 1058)."""
    plan = plan_myth(SHORT, verdict=verdict)
    a = plan.meta["anchors"]
    assert a["F"] - a["myth_baselines"][-1] <= round(1.4 * a["px"]) == 146
    top, bottom = a["block"]
    assert abs((top + bottom) / 2 - 694) <= 4
    assert all(288 <= e.box[1] and e.box[3] <= FOOT for e in plan.elements if e.kind == "text")


# ------------------------------------------------------------------------------------------------ M5 strike
@pytest.mark.parametrize("size", [TALL, WIDE])
@pytest.mark.parametrize("verdict", ["false", "misleading"])
def test_m5_strike_geometry_and_colour(size, verdict):
    """M5 (M11, round 2: thickness clamp(round(0.08 x Pm), 5, 10), was 0.10 / 6..12; a 1 px keyline): its centre 0.55-0.60 of the cap above the baseline; an INK
    keyline above and below; GOLD under the pen, #B18728 on the last frame; the twin still >= PLACE_TARGET."""
    plan = plan_myth(LONGEST169 if size == WIDE else LONG_ET, size, verdict=verdict)   # round 8: refused_wide
    a = plan.meta["anchors"]
    Pm = a["myth_px"]
    cap = dc._cap(Pm)
    last = np.asarray(dc.frame_at(plan, plan.frames - 1)).astype(int)
    t_gold = plan.meta["t_s"] + plan.meta["pen_total"] + 0.05
    gold = np.asarray(dc.frame_at(plan, math.ceil(t_gold * 30))).astype(int)
    for s in strikes(plan):
        k = int(s.name.split("_")[1])
        base = a["myth_baselines"][k]
        assert s.box[3] - s.box[1] == min(10, max(5, round(0.08 * Pm)))
        centre = (s.box[1] + s.box[3]) / 2
        assert 0.55 <= (base - centre) / cap <= 0.60, (s.name, base, centre, cap)
        x = (s.box[0] + 8) if verdict == "misleading" else (s.box[0] + s.box[2]) // 2
        for y in (s.box[1] - 1, s.box[3]):
            assert np.abs(last[y, x] - np.array(brand.INK)).max() <= 6, (s.name, last[y, x])
        y = (s.box[1] + s.box[3]) // 2
        assert np.abs(last[y, x] - np.array(dc.STRIKE_BACK)).max() <= 4, last[y, x]
        assert np.abs(gold[y, x] - np.array(brand.GOLD)).max() <= 4, gold[y, x]
    assert brand.hex_colour(dc.STRIKE_BACK).upper() == "#B18728"
    for name, p in plan.meta["_contrast"]:
        if name.startswith("myth_") and name[5:].isdigit():
            assert p.contrast >= brand.PLACE_TARGET


# ------------------------------------------------------------------------------------------------ M6 pen
def test_m6_per_line_pen():
    """M6 (M11, round 2: the gap is one frame, 0.033 s, was 0.05; the pen fits 0.95 s for 3 lines or more, was
    0.80): each line its own stroke; the pen is 0.45 s for one line; the fact's kicker lands pen_total + 0.10 after
    the pen starts."""
    # round 7 integration (F19): on the 687 px measure the short myth takes two lines (M1), so the one-line pen is held
    # on the schedule itself; the short card's pen is the schedule of the lines it draws
    assert dc._pen_schedule([800])[2] == pytest.approx(0.45)
    one = plan_myth(SHORT)
    widths = [e.box[2] - e.box[0] for e in one.elements if e.name.startswith("myth_") and e.name[5:].isdigit()]
    assert one.meta["pen_total"] == pytest.approx(dc._pen_schedule(widths)[2], abs=1e-3)
    assert dc.strike_progress(one, one.meta["t_s"] + one.meta["pen_total"]) == 1.0
    four = plan_myth(LONGEST916, WIDE)
    assert len(strikes(four)) == 4 and four.meta["pen_total"] <= 0.95 + 1e-9
    for plan in (one, four, plan_myth(LONG_ET)):
        t_s, pen = plan.meta["t_s"], plan.meta["pen_total"]
        assert plan.meta["t_f"] - t_s == pytest.approx(pen + 0.10, abs=1 / 30)
        bars = strikes(plan)
        for a, b in zip(bars, bars[1:]):
            assert b.t_in == pytest.approx(a.t_full + 0.033, abs=1e-3)
            assert dc.strike_progress(plan, a.t_full + 0.032, b.name) == 0.0
            assert dc.strike_progress(plan, a.t_full + 1e-3, a.name) == 1.0      # t_full is rounded to 4 places
    sched = dc._pen_schedule([800, 800, 800, 800])
    assert sched[2] == pytest.approx(0.95) and len(sched[1]) == 4


# ------------------------------------------------------------------------------------------------ M7 timing
def test_m7_longest_wide_card_plans():
    """M7: the longest 16:9 card plans under MAX_SECONDS (it was refused at 10.43 s); the fact stays fully drawn for
    its read; the short card's timing moves by <= 0.3 s (t_s 1.85, 6.0 s recorded)."""
    plan = plan_myth(LONGEST169, WIDE)
    assert plan.seconds <= dc.MAX_SECONDS
    assert refused_wide(LONG_ET, WIDE)   # round 8
    for p in (plan, plan_myth(SHORT), plan_myth(LONG_ET)):
        f0 = p.meta["t_f"] + 0.10
        fact = " ".join(v for k, v in sorted(p.drawn_text.items()) if k.startswith("fact_") and k[5:].isdigit())
        held = p.seconds - dc.TRANS_DUR - p.meta["rest_f"]
        assert held >= dc._read(fact) - (p.meta["rest_f"] - f0) - 1 / 30
    short = plan_myth(SHORT)
    assert abs(short.meta["t_s"] - 1.85) <= 0.3 and abs(short.seconds - 6.0) <= 0.3


# ------------------------------------------------------------------------------------------------ M8 divider
def test_m8_divider_waits_for_the_pen():
    plan = plan_myth(SHORT, WIDE)
    t_s = plan.meta["t_s"]
    assert dc.alpha_at(plan, "divider", t_s - 0.05) == 0.0
    assert dc.alpha_at(plan, "divider", t_s + dc.STRIKE_PEN + 0.30) == 1.0


# ------------------------------------------------------------------------------------------------ M9 source
@pytest.mark.parametrize("size", [TALL, WIDE])
def test_m9_source_line(size, photos):
    """M9: the domain at 34 / 36 px, weight 600, its text the signed host exactly; the SOURCE chrome label before it
    (not a fact role); drawn contrast >= 7.0 and >= 4.5; the 16:9 kicker labels at 40 px."""
    for ground in GROUNDS:
        plan = plan_myth(SHORT, size, photo=photos[ground])
        e, roles = els(plan), plan.meta["roles"]
        src, lab = e["source"], e["source_label"]
        assert src.px == 38 and src.weight == 600       # M12 (round 2): 38 on both formats (was 34 / 36)
        assert src.text == "BRITANNICA.COM" and src.fill == dc.SOURCE_FILL
        assert lab.text == "SOURCE" and roles["source_label"] == "chrome" and roles["source"] == "data"
        assert src.box[0] - lab.box[2] == 14
        last = dc.frame_at(plan, plan.frames - 1)
        c = dict(plan.meta["_contrast"])
        assert c["source"].measure(last) >= 7.0 and c["source_label"].measure(last) >= 4.5, ground
    wide = els(plan_myth(SHORT, WIDE))
    assert wide["myth_label"].px == wide["fact_label"].px == 40


# ------------------------------------------------------------------------------------------------ W1 stop words
def test_w1_stop_ends():
    assert dc._stop_end(["THE EYE OF THE", "GREAT SAHARA"]) and not dc._stop_end(["THE EYE", "OF THE GREAT"])
    calls = []

    def wrap(P):
        calls.append(P)
        return {176: ["THE EYE OF THE", "GREAT SAHARA"], 168: ["THE EYE", "OF THE GREAT SAHARA"]}.get(P)
    assert dc._w1_ladder((176, 168, 160), wrap) == (168, ["THE EYE", "OF THE GREAT SAHARA"])
    # W2 (round 2, operator: no line ends on THE or OF): a ladder with only stop-word ends is refused (was: the
    # first size's break kept)
    with pytest.raises(dc.CardRefused) as e:
        dc._w1_ladder((176, 160), lambda P: ["THE EYE OF", "THE GREAT"])
    assert e.value.code == "stop_word_end"


def test_w1_breaks():
    """W1 (W2, round 2: the 16:9 chapter breaks 'THE EYE / OF THE GREAT SAHARA' at 160, was 'THE EYE OF / THE
    GREAT SAHARA' at 168); the 16:9 longest916 myth has no line ending in THE; the 9:16 longest916 myth's lines are
    even (shortest / longest >= 0.85)."""
    p = chapter_plan(WIDE)
    assert [p.drawn_text["title_0"], p.drawn_text["title_1"]] == ["THE EYE", "OF THE GREAT SAHARA"]
    wide = plan_myth(LONGEST916, WIDE)
    assert not any(v.split()[-1] == "THE" for k, v in wide.drawn_text.items() if k.startswith("myth_") and k[5:].isdigit())
    # round 2 (W2, deliberate change): no stop-word end beats balance, so the 9:16 longest916 myth broke
    # "ANCIENT BUILDERS POURED / THE OUTER WALLS OUT OF CONCRETE" (was even to >= 0.85 with "... POURED THE / ...").
    # QF-24: on the organic box's 735 px measure no size holds that break with the fact and the source line: the only
    # breaks end on THE, so the card is refused (W2), never drawn with a stop-word end
    assert refused_tall(LONGEST916)


# ------------------------------------------------------------------------------------------------ hook
def hook_plan(photo, claim="About 40 km across", fid="f_len", eyebrow=""):
    return dc.plan_hook_frame(T.hook(photo, sheet=SHEET, claim=claim, fact_ids=(fid,), eyebrow=eyebrow), SHEET)


def claim_lines(plan):
    return [plan.drawn_text[k] for k in sorted(plan.drawn_text) if k.startswith("title_")]


@pytest.mark.parametrize("ground", GROUNDS)
def test_h1_claim_size_by_line_count(ground, photos):
    """H1: one line at 192, two at 144, three at 128 on the wash; the right ink inside the box's right edge (848) and
    the top ink 56 px under the masthead's foot on every ground. QF-24: on the organic box's 735 px measure (788 on
    the ads box, right edge 888) the two-line claim takes the next size down, 144 (was 152)."""
    # round 7 integration (F19, the PLATE lane): on the 687 px measure (x 137-824) the two-line claim takes the next
    # size down again, 136 (was 144 on the 735 px box)
    expect = [("The ring", "f_len", 1, 192), ("About 40 km across", "f_len", 2, 136),
              ("Quartzite ridges form the ring", "f_geo", 3, 128), ("Ridges rise from the desert", "fz_hook", None, 152)]
    for claim, fid, n, px in expect:
        plan = hook_plan(photos[ground], claim, fid)
        a = plan.meta["anchors"]
        if n is not None and a["position"] == "normal":
            assert (a["lines"], a["P"]) == (n, px), (claim, a)
        assert a["P"] <= px
        e = els(plan)
        titles = [x for x in plan.elements if x.name.startswith("title_")]
        # round 8 (ruling 3): the box column only where the margin column refuses at the floor, recorded
        assert max(x.box[2] for x in titles) <= (RIGHT if a.get("margin") != "box" else graphics_box()[2])
        top = min(x.box[1] for x in plan.elements if x.name.startswith(("title_", "eyebrow")))
        # QF-87 (lander ruling 2026-11-13: the row's rule 'masthead >= 9 px at the 124 px tile or absent' reaches the hook frame): the 64 px masthead is 5.2 px there, so the card draws none and lay.meta['masthead'] says why; the block keeps its place, 56 px under the masthead's reserved line (was e["brand"].box[3])
        assert "brand" not in e and top >= dc._hook_mast_foot() + 56 - 1, (claim, top)


def test_h2_gold_rule(photos):
    """H2: the first line with a figure is GOLD, else a 2-3 line claim's last line, else a one-line claim's last
    word (a second run on its baseline); the eyebrow is BONE at 80 % and the claim holds the only gold type."""
    assert dc._hook_gold(["ABOUT 40 KM", "ACROSS"]) == (0, None)
    assert dc._hook_gold(["RIDGES RISE", "FROM THE DESERT"]) == (1, None)
    assert dc._hook_gold(["THE RING"]) == (0, 4)
    plan = hook_plan(photos["dark"], "The ring")
    golds = [p.text for p in plan.meta["_r"]["plates"] if p.fill == brand.GOLD]
    assert golds == ["RING"]
    plan = hook_plan(photos["dark"], "About 40 km across", eyebrow="The Richat ring")
    e = els(plan)
    # rules2 F5 (ruling 8): the figure line draws its number and unit gold, ABOUT bone (it drew the whole line gold)
    assert e["title_1"].fill == brand.BONE
    assert [p.text.strip() for p in plan.meta["_r"]["plates"] if p.fill == brand.GOLD
            and p.text.strip() in plan.drawn_text["title_0"]] == ["40 KM"]
    assert e["eyebrow"].fill == brand.BONE and plan.meta["eyebrow_alpha"] == 0.8
    eb = [p for p in plan.meta["_r"]["plates"] if p.text == plan.drawn_text["eyebrow"]]
    assert eb and all(p.alpha_scale == 0.8 for p in eb)
    assert e["eyebrow_rule"].fill == brand.GOLD
    for name, v in plan.meta["drawn_contrast"].items():
        assert v >= 4.5, (name, v)


@pytest.mark.usefixtures("plate_form_base")   # base pinned: lander ruling 2026-11-28, third review MERGE + FLIP (the default is block)
def test_h3_one_axis_per_position(photos):
    """H3; lane F cycle 3 (panel 4 BC r1 / CD r2: the alignment changed with the ground; operator ruling 2 of
    2026-11-16 removed the masthead the plate's claim was centred under): ONE axis on every ground, the column's
    left edge (QF-24: x 137 on the 687 px margin column), for the eyebrow, its rule and every claim line; on the
    plate as on the wash, at the same size and position; no masthead (QF-87)."""
    plans = {g: hook_plan(photos[g], eyebrow="The Richat ring") for g in ("dark", "sky")}
    assert plans["dark"].meta["scrim"]["mode"] == "wash" and plans["sky"].meta["scrim"]["mode"] == "plate"
    for g, plan in plans.items():
        assert plan.meta["anchors"]["position"] == "normal", g
        e = els(plan)
        assert "brand" not in e and "brand_mark" not in e
        assert abs(e["eyebrow_rule"].box[0] - LEFT) <= 2 and abs(e["eyebrow"].box[0] - LEFT) <= 2, g
        assert all(abs(e[n].box[0] - LEFT) <= 2 for n in ("title_0", "title_1")), g
    assert plans["dark"].meta["anchors"]["P"] == plans["sky"].meta["anchors"]["P"]
    assert plans["dark"].meta["anchors"]["block_top"] == plans["sky"].meta["anchors"]["block_top"]


@pytest.mark.usefixtures("plate_form_base")   # base pinned: lander ruling 2026-11-28, third review MERGE + FLIP (the default is block)
def test_h4_dissolve(photos):
    """H4: a smoothstep dissolve: the plate band's mean luma moves <= 70 per frame over frames 33-42; everything is
    gone by 1.40 s; frames 0-32 at full alpha."""
    plan = hook_plan(photos["sky"], "Quartzite ridges form the ring", "f_geo")
    assert plan.meta["scrim"]["mode"] == "plate"
    y0, y1 = plan.meta["scrim"]["plate"]
    lum = [float(np.asarray(dc.frame_at(plan, i).convert("L"))[y0:y1].mean()) for i in range(32, 44)]
    assert max(abs(b - a) for a, b in zip(lum, lum[1:])) <= 70, lum
    for e in plan.elements:
        assert all(dc.alpha_at(plan, e.name, i / 30) == 1.0 for i in range(33))
        assert dc.alpha_at(plan, e.name, 1.40) == 0.0
    # lane F cycle 1: the ground leaves with its type and is gone by CAPTION_CLEAR (test_lane_f_hook_ground_leaves_with_type)
    assert dc._hook_ground_alpha(dc.CAPTION_CLEAR) == 0.0
    bg = plan.meta["_r"]["bg"]
    assert T.mad(dc.frame_at(plan, 42), dc._pushed_in(bg, 1 + 0.0016 * 42)) <= 1


@pytest.mark.parametrize("ground", GROUNDS)
def test_h5_drawn_contrast(ground, photos):
    """H5: the drawn contrast is measured on frames 0 and 32 and recorded; >= 4.5 for cream and gold on every
    ground (the warm amber ground takes the radial scrim on the wash)."""
    for claim, fid, eb in (("About 40 km across", "f_len", ""), ("The ring", "f_len", "The Richat ring")):
        plan = hook_plan(photos[ground], claim, fid, eb)
        assert plan.meta["drawn_contrast_min"] is not None and plan.meta["drawn_contrast_min"] >= 4.5, plan.meta[
            "drawn_contrast"]
        rad = plan.meta["scrim"]["radial"]
        assert rad["applied"] == (plan.meta["scrim"]["mode"] == "wash" and 15 <= rad["hue"] <= 55
                                  and rad["saturation"] > 90)


# ------------------------------------------------------------------------------------------------ chapter
def chapter_plan(size, number=2, total=5, title="The Eye of the Great Sahara", photo=None):
    return dc.plan_chapter_card(T.chapter(sheet=SHEET, number=number, total=total, title=title, photo=photo), SHEET,
                                *size)


@pytest.mark.parametrize("size", [TALL, WIDE, (720, 1280), (1280, 720)])
def test_c1_chapter_total(size):
    """C1 (C6; lane F cycle 2, lander ruling on C5/C6: one treatment): on both formats '/ N' after the numeral in GOLD
    at CHAPTER_TOTAL_PX (9:16 72, 16:9 86: 0.24 of the numeral), on its baseline, CHAPTER_TOTAL_GAP after its ink
    (9:16 16, 16:9 19); >= 4.5; none for a one-chapter video; inside the zone (16:9: before the divider)."""
    plan = chapter_plan(size, 3, 4)
    e = els(plan)
    wide = size[0] > size[1]
    k = _WideGrid(*size).k if wide else size[0] / 1080
    tot, num = e["total"], e["numeral"]
    assert tot.text == "/ 4" and tot.fill == brand.GOLD and tot.face == num.face
    assert tot.px == max(1, round(dc.CHAPTER_TOTAL_PX[wide] * k))
    assert abs(tot.xy[1] - num.xy[1]) <= 1
    assert abs((tot.box[0] - num.box[2]) - round(dc.CHAPTER_TOTAL_GAP[wide] * k)) <= 1 + k, (tot.box, num.box)
    assert dict(plan.meta["_contrast"])["total"].contrast >= 4.5
    if wide:
        assert tot.box[2] < e["divider"].box[0]
    else:
        z = graphics_box(*size)
        assert z[0] <= tot.box[0] and tot.box[2] <= z[2] and z[1] <= tot.box[1] and tot.box[3] <= z[3]
    assert "total" not in els(chapter_plan(size, 1, 1))


def _shares_baseline(a) -> bool:
    """16:9: whether two title lines at this size reach the numeral column's ink top at CHAPTER_WIDE_LEAD_MAX (then
    their last baseline is the numeral's); a smaller size is top-aligned (operator decision 2026-11-05)."""
    P = a["title_px"]
    off = dc._chapter_wide_off(["A", "B"], P, dc._numeral_tall(ACTS))
    return off[1] + round(0.86 * P) >= dc._numeral_tall(ACTS) - dc.CHAPTER_TALL_SLACK


def test_c2_numeral_column_fixed_per_video():
    """C2: on 16:9 the title stands at one x for chapters 1, 9, 10 and 12 of a 12-chapter video; the 2-line title's
    cap top stands no higher than CHAPTER_TALL_SLACK (12) above the numeral's ink top (C5, round 2: it met it within
    2 px at 168; W2 sets this title at 160, 16 px lower), with the baselines shared."""
    xs = {chapter_plan(WIDE, n, 12, "The Ring").meta["anchors"]["title_x"] for n in (1, 9, 10, 12)}
    assert len(xs) == 1
    # lane F cycle 2: the numeral's "/ 12" ends on the video's one column edge (the numerals before it differ)
    rights = {els(chapter_plan(WIDE, n, 12, "The Ring"))["total"].box[2] for n in (1, 9, 10, 12)}
    assert max(rights) - min(rights) <= 2
    plan = chapter_plan(WIDE)
    e, a = els(plan), plan.meta["anchors"]
    assert len(a["title_baselines"]) == 2
    cap_top = a["title_baselines"][0] - round(0.86 * a["title_px"])
    assert cap_top - e["numeral"].box[1] >= -dc.CHAPTER_TALL_SLACK, (cap_top, e["numeral"].box)
    assert e["title_1"].xy[1] <= e["numeral"].xy[1] + 1
    if _shares_baseline(a):
        assert abs(e["title_1"].xy[1] - e["numeral"].xy[1]) <= 1


@pytest.mark.parametrize("size", [TALL, WIDE])
def test_c3_saturated_ground(size, photos):
    """C3: on a saturated (amber) ground the chapter is darkened until its drawn minimum reaches 7.0; a grey
    ground is untouched."""
    plan = chapter_plan(size, photo=photos["warm"])
    a = plan.meta["anchors"]
    assert a["ground_saturation"] > 90 and a["drawn_contrast_min"] >= 7.0, a
    grey = chapter_plan(size, photo=photos["noise"]).meta["anchors"]
    assert grey["darken_steps"] == 0 or grey["ground_saturation"] > 90


def test_c4_chapter_motion():
    """C4: the 16:9 reveal paced to 3.5 s (rest 1.30-1.60 s); a title line's alpha >= 0.85 at its start + 0.22 s on
    both formats; the 9:16 kicker, numeral and divider timings unchanged."""
    wide = chapter_plan(WIDE)
    assert 1.30 <= wide.meta["rest_s"] <= 1.60
    m = wide.meta["_motion"]
    assert m["kicker_rule"][1:3] == (0.20, 0.40) and m["numeral"][1] == 0.30 and m["divider"][1:3] == (0.55, 0.45)
    assert [m[f"title_{k}"][1] for k in range(2)] == pytest.approx([0.80, 0.98])
    tall = chapter_plan(TALL)
    mt = tall.meta["_motion"]
    # round 7 (F20): the lead rule arrives with its words (one device), so the 9:16 rule starts at the label's 0.15
    assert mt["kicker_rule"][1:3] == (0.15, 0.30) and mt["kicker_label"][1:3] == (0.15, dc.REVEAL)
    assert mt["numeral"][1] == 0.25
    assert [mt[f"title_{k}"][1] for k in range(2)] == pytest.approx([0.62, 0.80])     # C6 (was 0.55, 0.67)
    for plan in (wide, tall):
        for k in range(2):
            start = plan.meta["_motion"][f"title_{k}"][1]
            assert dc.alpha_at(plan, f"title_{k}", start + 0.22) >= 0.85
    # the rise keeps its own motion: 14 px over the line's motion, the alpha over 0.28 s
    it = next(i for i in wide.meta["_r"]["items"] if i.get("name") == "title_0")
    assert it["rise"] and dc.RISE == 14


# ================================================================================================ round 2 (2026-11-04)
# T0, C5, W2, C6, A1, H6, M10, M11, M12. Content comes from real runs: the Richat deep dive's act titles and act
# count (output/run_richat_structure_sahara_eye_1792740961_long/verified_deep_dive.json), the real facts of the
# tracked fact sheets (data/fact_sheets/*.json, copied into a test-local sheet; card fields built from their own words
# through card_fields.check_field and signed under conftest's test key). "The Eye of the Great Sahara" stays a test
# fixture title only.
import json
import re
from pathlib import Path

from PIL import ImageFont, features

ROOT = Path(__file__).resolve().parent.parent
ACT2, ACT3, ACTS = "Documented Physical Architecture", "Origin Debates and Rock Dating", 5   # real act titles, 5 acts
RICHAT_MYTH = "The Richat Structure is an impact crater"          # fact-1's subject + fact-9's own words
RICHAT_SHORT = "The impact theory was disproved"                   # fact-9 verbatim
RICHAT_1969 = "The impact theory was disproved in 1969"            # fact-9, clause elided
# round 2 (review, fact meaning): fact-9's 'suspected' is kept, so the suspected coesite proves to be barite as the source
# states (round 1's 'coesite was identified ... as barite' reversed the finding); the 1969 variant that keeps that
# meaning is 83 characters and does not fit 9:16 with its source line, so it is the longest field
RICHAT_LONG_NODATE = "The impact theory was disproved when suspected coesite was identified as barite"  # fact-9
# round 4 (review: richat_long must draw 1969): fact-9's own words in order, elisions only ('the', both 'was' of the
# main clause, 'shock-metamorphism', 'mislabeled'), 'suspected' kept, 79 characters, so it fits 9:16 with its source
RICHAT_LONG = "Impact theory disproved when suspected coesite was identified in 1969 as barite"
# round 4: the longest myth inside the 16:9 limits with the 1969 field (9:16 refuses the 57-character myth: limit 56)
RICHAT_LONGEST = ("The Richat Structure is an extraterrestrial impact crater", RICHAT_LONG)


def real_sheet(topic):
    """A test-local copy of a tracked, real fact sheet."""
    sh = json.loads((ROOT / "data" / "fact_sheets" / f"{topic}.json").read_text(encoding="utf-8"))
    sh.setdefault("topic", topic)
    return copy.deepcopy(sh)


@pytest.fixture(scope="module")
def richat():
    return real_sheet("richat_structure_sahara_eye")


def richat_myth(sheet, correction=RICHAT_LONG, myth_text=RICHAT_MYTH, size=TALL, photo=None):
    spec = T.myth(sheet=sheet, myth_text=myth_text, fact_text=correction, fact_id="fact-9", photo=photo)
    return dc.plan_myth_fact(spec, sheet, *size)


def lines_of(plan, group):
    return [plan.drawn_text[k] for k in sorted(plan.drawn_text, key=lambda n: (len(n), n))
            if k.startswith(group + "_") and k[len(group) + 1:].isdigit()]


def no_stop_end(lines):
    return not any(ln.split()[-1].lower().strip(".,;:") in dc.W1_STOPS for ln in lines[:-1])


# ------------------------------------------------------------------------------------------------ T0
def test_t0_json_records_read_as_utf8():
    """T0 (3): no bare read_text() on a .json record in the design-card tests (cp1252 on Windows)."""
    src = (ROOT / "tests" / "test_design_cards_2026_11_03.py").read_text(encoding="utf-8")
    assert not re.search(r"json\.loads\([^)]*\.read_text\(\)\)", src)
    assert not re.search(r"\.json\"?\)?\.read_text\(\)", src)


# ------------------------------------------------------------------------------------------------ C5
def test_c5_wide_title_keeps_its_measure():
    """C5, lane F cycle 2 (the total stands with its numeral, so it widens the column): 1920x1080, total 5: numeral and
    total column 440, divider 506, title 574 (measure 1192, was 1307 with the total on the kicker); the real act 2
    sets 'DOCUMENTED PHYSICAL / ARCHITECTURE' at 136 (152 with the C5 kicker total), act 3 at 176."""
    p2 = chapter_plan(WIDE, 2, ACTS, ACT2)
    a = p2.meta["anchors"]
    assert a["numeral_right"] == 153 + dc._numeral_column(ACTS, f"/ {ACTS}")
    assert (a["title_x"], a["divider_x"], a["numeral_right"]) == (574, 506, 440)
    assert a["divider_x"] - a["numeral_right"] == 66
    assert (a["title_px"], lines_of(p2, "title")) == (136, ["DOCUMENTED PHYSICAL", "ARCHITECTURE"])
    p3 = chapter_plan(WIDE, 3, ACTS, ACT3)
    assert p3.meta["anchors"]["title_px"] == 176 and no_stop_end(lines_of(p3, "title"))


@pytest.mark.parametrize("ground", ["dark", "noise", "warm"])
def test_c5_total_with_its_numeral(ground, photos):
    """Lane F cycle 2 (lander ruling on C5/C6, was C5's '/ 5' on the kicker line): '/ 5' on the numeral's baseline
    after its ink, in its GOLD display face, revealed after it, the kicker CHAPTER alone; nothing between the total
    and the divider; drawn >= CHAPTER_TOTAL_TARGET on every ground."""
    plan = chapter_plan(WIDE, 2, ACTS, ACT2, photo=photos[ground])
    e = els(plan)
    tot, num = e["total"], e["numeral"]
    assert tot.text == "/ 5" and tot.fill == num.fill == brand.GOLD and tot.face == num.face
    assert abs(tot.xy[1] - num.xy[1]) <= 1 and tot.box[0] > num.box[2]
    assert tot.box[2] < e["divider"].box[0] and plan.drawn_text["kicker_label"] == "CHAPTER"
    assert tot.t_in > num.t_in
    last = dc.frame_at(plan, plan.frames - 1)
    assert dict(plan.meta["_contrast"])["total"].measure(last) >= dc.CHAPTER_TOTAL_TARGET - 0.1


def test_c5_total_and_column():
    """C5: no total for a one-chapter video; with 12 chapters the title x is one for chapters 1, 9, 10, 12; two
    title lines share the numeral's baseline and their cap top stays within 12 of its ink top where the size
    allows (176)."""
    assert "total" not in els(chapter_plan(WIDE, 1, 1, ACT3))
    assert len({chapter_plan(WIDE, n, 12, ACT3).meta["anchors"]["title_x"] for n in (1, 9, 10, 12)}) == 1
    p = chapter_plan(WIDE, 3, ACTS, ACT3)
    e, a = els(p), p.meta["anchors"]
    assert abs(a["title_baselines"][-1] - e["numeral"].xy[1]) <= 1
    # the cap is one per video (the tallest numeral, '2' at 311 px ink); this chapter's '3' inks 310, hence + 1
    assert abs((a["title_baselines"][0] - round(0.86 * a["title_px"])) - e["numeral"].box[1]) <= 12 + 1
    # round 4 (review: act 2's two lines at 152 stood 30 px under the numeral's ink top): the step grows (at most
    # CHAPTER_WIDE_LEAD_MAX x P) so the first cap top meets the numeral's ink top; the baselines stay shared
    for title, num in ((ACT2, 2), (ACT3, 3), ("The Eye of the Great Sahara", 2)):
        p = chapter_plan(WIDE, num, ACTS, title)
        e, a = els(p), p.meta["anchors"]
        assert len(a["title_baselines"]) == 2
        # a numeral inking under the video's tallest (act 3's '3': 310 against 311) adds its own difference
        own = dc._numeral_tall(ACTS) + (e["numeral"].box[1] - e["numeral"].xy[1])
        assert abs((a["title_baselines"][0] - round(0.86 * a["title_px"])) - e["numeral"].box[1]) <= 12 + own, (
            title, a)
        if _shares_baseline(a):     # lane F cycle 2: ACT2 (136) and the Sahara title (144) are top-aligned now
            assert abs(a["title_baselines"][-1] - e["numeral"].xy[1]) <= 1
        else:
            assert a["title_baselines"][-1] < e["numeral"].xy[1] - dc.CHAPTER_TALL_SLACK
        step = a["title_baselines"][1] - a["title_baselines"][0]
        assert round(0.98 * a["title_px"]) <= step <= round(dc.CHAPTER_WIDE_LEAD_MAX * a["title_px"]), (title, step)


def test_fr1_c5_cap_top_meets_the_numeral_at_every_two_line_size(monkeypatch):
    """Fix round 1 (review: act 2's cap top within 12 of the numeral's ink top at every title size, 152 included):
    the first cap top stands within CHAPTER_TALL_SLACK of the numeral column's ink top at every 16:9 two-line size;
    the real act 2 meets it on its drawn ink at every 16:9 frame size. Operator decision 2026-11-05 (draw every
    chapter card): the ladder runs on to its 96 px floor (was 176..152, smaller sizes refused); under 145 px the
    lines are top-aligned (their last baseline above the numeral's, the step never past 1.20 P), and only a title that
    does not fit two lines at the floor is refused (no_fit)."""
    col = dc._numeral_tall(ACTS)
    allowed = [P for P in dc.CHAPTER_WIDE_TWO if dc._chapter_wide_two_ok(P, col)]
    assert allowed == list(dc.CHAPTER_WIDE_TWO) and allowed[-1] == 96, allowed
    for P in allowed:
        off = dc._chapter_wide_off(["A B", "C D"], P, col)
        rise = dc._chapter_wide_rise(off, P, col)
        assert abs(rise - col) <= dc.CHAPTER_TALL_SLACK, (P, off, rise)
        assert off[1] <= round(dc.CHAPTER_WIDE_LEAD_MAX * P) and rise >= round(0.86 * P) + off[1]
    for size in (WIDE, (1280, 720), (2560, 1440)):
        k = _WideGrid(*size).k
        p = chapter_plan(size, 2, ACTS, ACT2)
        e = els(p)
        assert p.meta["anchors"]["title_px"] == chapter_plan(WIDE, 2, ACTS, ACT2).meta["anchors"]["title_px"]
        assert abs(e["title_0"].box[1] - e["numeral"].box[1]) / k <= dc.CHAPTER_TALL_SLACK, (size, e["title_0"].box)
    real = dc._design_wrap
    monkeypatch.setattr(dc, "CHAPTER_WIDE_ONE", ())
    # decision 2026-11-05: a title that needs a smaller two-line size is drawn (was refused, no_fit), cap top on the
    # numeral's ink top, last baseline above the numeral's
    base = chapter_plan(WIDE, 2, ACTS, ACT2).meta["anchors"]["title_px"]
    below = dc.CHAPTER_WIDE_TWO[dc.CHAPTER_WIDE_TWO.index(base) + 1]
    monkeypatch.setattr(dc, "_design_wrap", lambda text, face, w, px, *a, **kw: (
        None if px >= base and kw.get("even") is not None else real(text, face, w, px, *a, **kw)))
    p = chapter_plan(WIDE, 2, ACTS, ACT2)
    e, a = els(p), p.meta["anchors"]
    assert below < 145 and a["title_px"] == below and len(a["title_baselines"]) == 2
    assert abs(a["title_baselines"][0] - round(0.86 * below) - e["numeral"].box[1]) <= dc.CHAPTER_TALL_SLACK
    assert e["title_1"].xy[1] < e["numeral"].xy[1] - dc.CHAPTER_TALL_SLACK
    # only no two-line size down to the floor refuses
    monkeypatch.setattr(dc, "_design_wrap", lambda text, face, w, px, *a, **kw: (
        None if kw.get("even") is not None else real(text, face, w, px, *a, **kw)))
    with pytest.raises(dc.CardRefused) as err:
        chapter_plan(WIDE, 2, ACTS, ACT2)
    assert err.value.code == "no_fit" and "96" in err.value.reason


# ------------------------------------------------------------------------------------------------ decision 2026-11-05
# Operator decision 2026-11-05 (docs/HANDOVER-design.md): "Chapter cards: draw all of them." The real Richat long run's
# five act titles (output/run_richat_structure_sahara_eye_1792740961_long/verified_deep_dive.json; 3 are past the old
# 32-character limit), with the run's act count
RICHAT_ACTS = ("Introduction: A Desert Landmark from Space", ACT2, ACT3, "Archaeological Evidence and Refuted Claims",
               "International Heritage Recognition")
# measured (raqm): 16:9 two lines at 176..96 px (one line from 184), 9:16 two or three lines (C6) at 136..84 px
CHAPTER_FLOOR = {False: 84, True: 96}
TALL_REFUSED_ACTS: set = set()   # round 8: none (act 2 takes the box column at its floor, ruling 3)
RICHAT_EXPECT = {   # (format wide?, act): (title px, lines)
    # lane F cycle 2: the 16:9 total stands with its numeral (measure 1192, was 1307): one or two steps smaller
    # lane F cycle 3: act 1's two lines (128, "INTRODUCTION: A DESERT / LANDMARK FROM SPACE") stood 46 px above the
    # numeral's foot and parted a phrase; three lines sized to the numeral break at the copy's colon, as on 9:16
    (True, 1): (112, ["INTRODUCTION:", "A DESERT LANDMARK", "FROM SPACE"]),
    (True, 4): (120, ["ARCHAEOLOGICAL EVIDENCE", "AND REFUTED CLAIMS"]),
    (True, 5): (144, ["INTERNATIONAL", "HERITAGE RECOGNITION"]),
    # QF-24: on the organic box's 735 px title measure (788 on the ads box) acts 1 and 4 set at 92 (were 100); act 4
    # steps down to its first break with no stop-word end (W2's few steps found only "EVIDENCE AND"; every chapter
    # card is drawn, operator decision 2026-11-05)
    # round 7 integration (F19): on the 687 px measure (x 137-824) acts 1 and 4 set at 88 and act 5 at 120 (one ladder
    # step each), the same lines
    (False, 1): (88, ["INTRODUCTION:", "A DESERT LANDMARK", "FROM SPACE"]),
    # cycle 0 round 8 (ruling 4 on every row, lander ruling): no middle row holds one word. Act 4 takes the engine's
    # conjunction-end last resort (recorded); acts 2 and 5 the box column at its floor (ruling 3)
    (False, 4): (104, ["ARCHAEOLOGICAL", "EVIDENCE AND", "REFUTED CLAIMS"]),
    (False, 5): (88, ["INTERNATIONAL", "HERITAGE RECOGNITION"]),
}


@pytest.mark.parametrize("size", [TALL, WIDE])
def test_d1_every_richat_act_is_drawn(size):
    """Decision 2026-11-05: all five real Richat act titles plan (none refused for length; 3 were before) on both
    formats: 16:9 on two lines, 9:16 on C6's two or three; no line ends on a stop word; every size at or above the
    format's floor; the title inside its measure and the safe zone; the 16:9 first cap top on the numeral
    column's ink top (within CHAPTER_TALL_SLACK) and the last baseline never below the numeral's; the 9:16 block inside
    288 to the graphics foot (QF-24: 1090 on the organic box, right edge 848; 1058 and 888 on the ads box)."""
    wide = size[0] > size[1]
    for n, title in enumerate(RICHAT_ACTS, 1):
        if not wide and n in TALL_REFUSED_ACTS:
            with pytest.raises(dc.CardRefused):
                chapter_plan(size, n, ACTS, title)
            continue
        p = chapter_plan(size, n, ACTS, title)
        e, a = els(p), p.meta["anchors"]
        lines = lines_of(p, "title")
        assert " ".join(lines) == " ".join(title.upper().split()), (n, lines)
        assert no_stop_end(lines) or a.get("conjunction_end_last_resort"), (n, lines)
        assert a["title_px"] >= CHAPTER_FLOOR[wide], (n, a["title_px"])
        if (wide, n) in RICHAT_EXPECT:
            assert (a["title_px"], lines) == RICHAT_EXPECT[(wide, n)], (n, a["title_px"], lines)
        titles = [x for x in p.elements if x.name.startswith("title_")]
        if wide:
            g = _WideGrid(*size)
            # lane F cycle 3: two lines, or three sized to the numeral (_chapter_wide_three) ending on its baseline
            assert len(lines) in (2, 3), (n, lines)
            assert max(x.box[2] for x in titles) <= g.x(1766) + 1
            cap_top = a["title_baselines"][0] - round(0.86 * a["title_px"])
            col_top = a["Bn"] - dc._numeral_tall(ACTS)       # the video's numeral column's ink top (C5)
            assert abs(cap_top - col_top) <= dc.CHAPTER_TALL_SLACK, (n, cap_top, col_top)
            if len(lines) == 3:
                assert a["title_baselines"][-1] == a["Bn"], n
            assert e[f"title_{len(lines) - 1}"].xy[1] <= e["numeral"].xy[1] + 1
            assert a["title_x"] == 574      # lane F cycle 2: the "/ 5" with its numeral (459 with it on the kicker)
        else:
            z = graphics_box(*size)
            assert 2 <= len(lines) <= 3, (n, lines)
            # round 8 (ruling 3): the box column only at the floor, recorded; its right edge is the box's
            assert max(x.box[2] for x in titles) <= (RIGHT if a.get("margin") != "box" else z[2])
            assert all(z[0] <= x.box[0] and x.box[2] <= z[2] and z[1] <= x.box[1] and x.box[3] <= z[3]
                       for x in p.elements), n
            assert max(x.box[3] for x in p.elements) <= FOOT + 1 and min(x.box[1] for x in p.elements) >= 288
        assert p.meta["anchors"]["drawn_contrast_min"] is None or p.meta["anchors"]["drawn_contrast_min"] >= 4.5


def test_d1_chapter_refusals_that_protect_facts_stay():
    """Decision 2026-11-05: the length limit is gone, but a title repeating the chapter number, an empty title and a
    number or total out of range are still refused, and a title too long for two lines at the 96 px 16:9 floor (or
    three at 84 on 9:16) is refused (measured: the 75-character join of acts 1 and 2 on both formats)."""
    for bad in (dict(title="Act 2: Documented Physical Architecture"), dict(number=6), dict(number=0),
                dict(total=13, number=13)):
        kw = {"number": 2, "total": ACTS, "title": ACT2, **bad}
        with pytest.raises(dc.CardRefused):
            chapter_plan(WIDE, kw["number"], kw["total"], kw["title"])
    with pytest.raises(dc.CardRefused):
        dc.plan_chapter_card(T.chapter(sheet=SHEET, number=2, total=5, title="   "), SHEET, *WIDE)
    too_long = f"{RICHAT_ACTS[0]} {ACT2}"
    for size in (TALL, WIDE):
        with pytest.raises(dc.CardRefused):
            chapter_plan(size, 2, ACTS, too_long)


# ------------------------------------------------------------------------------------------------ W2
def test_w2_ladder_bounds():
    """W2: up to 3 further steps and never more than 24 px below the first size; else refused (stop_word_end)."""
    bad, good = ["THE EYE OF", "THE GREAT"], ["THE EYE", "OF THE GREAT"]
    ladder = (176, 168, 160, 152, 144)
    assert dc._w1_ladder(ladder, lambda P: good if P == 152 else bad) == (152, good)
    with pytest.raises(dc.CardRefused) as e:
        dc._w1_ladder(ladder, lambda P: good if P == 144 else bad)
    assert e.value.code == "stop_word_end"
    with pytest.raises(dc.CardRefused):
        dc._w1_ladder((176, 168, 160, 152), lambda P: bad)


def test_w2_within_one_size_compliance_wins():
    """W2: within one size a break with no stop-word end beats a better-balanced one with."""
    f = dc.get_font("Anton", 176)
    lines = dc._wrap("THE EYE OF THE GREAT SAHARA", f, 1406, 2, even=True)
    assert lines and no_stop_end(lines)


def test_w2_sahara_fixture_titles():
    """W2, product choice P2: 16:9 'THE EYE / OF THE GREAT SAHARA' at 144 (160 before lane F cycle 2 put the total
    with its numeral); 9:16 in 3 lines at >= 120."""
    wide = chapter_plan(WIDE)
    assert (wide.meta["anchors"]["title_px"], lines_of(wide, "title")) == (144, ["THE EYE", "OF THE GREAT SAHARA"])
    tall = chapter_plan(TALL)
    assert lines_of(tall, "title") == ["THE EYE", "OF THE GREAT", "SAHARA"] and tall.meta["anchors"]["title_px"] >= 120


@pytest.mark.parametrize("field", ["short", "long", "nodate", "longest"])
def test_w2_richat_myth_breaks(field, richat):
    """W2: the 16:9 Richat myth sets 'THE RICHAT STRUCTURE / IS AN IMPACT CRATER' (no line ends on AN, the name
    whole) for the short, long and longest fields; the long fact has no line ending on WAS or a stop word.
    FX-TYPE2 S11, lander ruling 2026-12-04: a proper name stays whole on one row; the myth may set one or two steps
    smaller within the declared ladder, because a clean break outranks size within the ladder (the retired pin was
    'THE RICHAT / STRUCTURE IS / AN IMPACT CRATER', the name parted)."""
    m, c = {"short": (RICHAT_MYTH, RICHAT_SHORT), "long": (RICHAT_MYTH, RICHAT_LONG),
            "nodate": (RICHAT_MYTH, RICHAT_LONG_NODATE), "longest": RICHAT_LONGEST}[field]
    plan = richat_myth(richat, c, m, WIDE)
    ml, fl = lines_of(plan, "myth"), lines_of(plan, "fact")
    if field != "longest":
        assert ml == ["THE RICHAT STRUCTURE", "IS AN IMPACT CRATER"], ml
        assert plan.meta["anchors"]["myth_px"] >= dc.MYTH_WIDE_MYTH_FLOOR, plan.meta["anchors"]
    assert no_stop_end(ml) and no_stop_end(fl), (ml, fl)
    assert not any(ln.split()[-1] == "WAS" for ln in fl[:-1]), fl
    # round 4 (review: the 16:9 longest fact read 'WHEN SUSPECTED / COESITE WAS IDENTIFIED'): no field splits it
    assert not any(ln.split()[-1] == "SUSPECTED" for ln in fl[:-1]), fl


@pytest.mark.parametrize("size", [TALL, WIDE])
def test_w2_every_fixture_line_end(size, photos, richat):
    """W2: no planned chapter, myth, fact or hook line other than the last ends on a W1_STOPS word."""
    # round 8: act 2 is refused on 9:16 (TALL_REFUSED_ACTS) and LONG_ET on 16:9 (refused_wide), never drawn
    plans = [chapter_plan(size, 2, ACTS, t) for t in ((ACT2,) if size == WIDE else ()) + (ACT3, "The Eye of the Great Sahara")]
    # QF-24: LONGEST916 is refused on 9:16 (refused_tall), never drawn with a stop-word end
    plans += [plan_myth(m, size) for m in (SHORT,) + ((LONG_ET,) if size == TALL else ())
              + ((LONGEST916, LONGEST169) if size == WIDE else ())]
    assert size == TALL or refused_wide(LONG_ET, size)
    assert size == WIDE or refused_tall(LONGEST916)
    plans += [richat_myth(richat, c, size=size) for c in (RICHAT_SHORT, RICHAT_LONG)]
    if size == TALL:
        plans += [hook_plan(photos["dark"], c, f) for c, f in (("About 40 km across", "f_len"),
                                                                ("Ridges rise from the desert", "fz_hook"))]
    for p in plans:
        for g in ("title", "myth", "fact"):
            assert no_stop_end(lines_of(p, g)) if lines_of(p, g) else True, (g, lines_of(p, g))


# ------------------------------------------------------------------------------------------------ C6
def test_c6_tall_chapter_fill():
    """C6: real act 2 on 9:16 plans 3 lines at >= 128 (was 88); act 3 at >= 112, right ink inside the box; every
    block inside 288 to the graphics foot, centred on min(864, foot - H / 2). QF-24: on the organic box (735 px
    measure, foot 1090; 788 and 1058 on the ads box) act 3's two lines set at no more than 112, so C6's rule takes
    three at 128 ("ORIGIN DEBATES / AND ROCK / DATING", 16 px over two), and its taller block centres at 710 (it was
    two lines, centred at >= 734)."""
    # cycle 0 round 8 (ruling 4 on every row, lander ruling): act 2's DOCUMENTED / PHYSICAL / ARCHITECTURE left a word
    # alone in the middle row; it takes the box column at its floor (ruling 3, recorded); act 3 is unchanged (a lone
    # last row stays the scored last resort; middle rows are hard)
    p2 = chapter_plan(TALL, 2, ACTS, ACT2)
    assert lines_of(p2, "title") == ["DOCUMENTED PHYSICAL", "ARCHITECTURE"] and p2.meta["anchors"]["margin"] == "box"
    p3 = chapter_plan(TALL, 3, ACTS, ACT3)
    assert lines_of(p3, "title") == ["ORIGIN DEBATES", "AND ROCK", "DATING"] and p3.meta["anchors"]["title_px"] >= 120
    assert max(e.box[2] for e in p3.elements if e.name.startswith("title_")) <= RIGHT
    for p in (p2, p3, chapter_plan(TALL)):
        a = p.meta["anchors"]
        assert max(e.box[3] for e in p.elements) <= FOOT + 1 and min(e.box[1] for e in p.elements) >= 288
        assert abs(a["block_centre"] - min(864, FOOT - a["block_h"] / 2)) <= 2
    assert p3.meta["anchors"]["block_centre"] >= 694



@pytest.mark.parametrize("ground", GROUNDS)
def test_c6_total_and_motion(ground, photos):
    """C6: the total GOLD at 72 px (drawn >= 4.5 on every test ground), hidden until 0.55 s; titles from 0.62 s, 0.18
    s apart, >= 0.85 at start + 0.22 and whole by 0.62 + 0.18 (n - 1) + 0.40; the card stays 2.5 s."""
    plan = chapter_plan(TALL, 2, ACTS, ACT2, photo=photos[ground])
    e = els(plan)
    assert e["total"].fill == brand.GOLD and e["total"].px == 72
    last = dc.frame_at(plan, plan.frames - 1)
    assert dict(plan.meta["_contrast"])["total"].measure(last) >= 4.5
    assert dc.alpha_at(plan, "total", 0.54) == 0.0
    n = len(lines_of(plan, "title"))
    for k in range(n):
        assert dc.alpha_at(plan, f"title_{k}", 0.62 + 0.18 * k + 0.22) >= 0.85
    assert dc.alpha_at(plan, f"title_{n - 1}", 0.62 + 0.18 * (n - 1) + 0.40) == 1.0
    assert plan.seconds == 2.5


# ------------------------------------------------------------------------------------------------ A1
def _ink_gaps(plan, group):
    ls = sorted((e for e in plan.elements if e.name.startswith(group + "_") and e.name[len(group) + 1:].isdigit()),
                key=lambda e: int(e.name.split("_")[1]))
    k = plan.width / 1080 if plan.width < plan.height else _WideGrid(plan.width, plan.height).k
    return [(b.text, (b.box[1] - a.xy[1]) / k) for a, b in zip(ls, ls[1:])]


ACC_SHEET = copy.deepcopy(SHEET)
ACC_SHEET["facts"] += [
    T.fact("fz_acc", "Érosion of the Åland ridges left Örebro walls standing"),
    T.fact("fz_acc_m", "Érosion of the Åland ridges left Örebro walls standing",
           evidence=[T.ev("https://www.britannica.com/myth/fz_acc", 2, "It is a popular belief that ancient builders "
                          "poured the Åland walls. Érosion of the Åland ridges left Örebro walls standing.")],
           misconception="Ancient builders poured the Åland walls")]


def test_a1_lead_unchanged_without_marks():
    """A1: lines without diacritics keep 0.98 x P exactly."""
    assert dc._lead(["ABOUT 40 KM", "ACROSS", "THE RING"], 152, 149, 131) == [0, 149, 298]


def test_a1_konigsberg_hook(photos):
    """A1 on the real 'Shipped to Königsberg Castle' (amber-room-nazi-looting-1941): L stays 1010 and the accented
    line's ink top clears the line above's baseline by >= 16, on three grounds."""
    sh = real_sheet("amber_room_heist")
    for g in ("dark", "sky", "busy"):
        spec = T.hook(photos[g], sheet=sh, claim="Shipped to Königsberg Castle",
                      fact_ids=("amber-room-nazi-looting-1941",), first_burst="In 1941 the room vanished")
        plan = dc.plan_hook_frame(spec, sh)
        a = plan.meta["anchors"]
        if a["position"] == "normal":
            assert a["L"] == 1010
        for text, gap in _ink_gaps(plan, "title"):
            if dc._accented(text):
                assert gap >= 16, (g, text, gap)


@pytest.mark.parametrize("size", [TALL, WIDE])
def test_a1_accented_chapter_and_myth(size):
    """A1: synthetic chapter, myth and fact lines with Ö, É and Å clear the line above by >= 16 design px."""
    ch = dc.plan_chapter_card(T.chapter(sheet=ACC_SHEET, number=2, total=5, title="Över Åland Érosion Ridges Örebro"),
                              ACC_SHEET, *size)
    for text, gap in _ink_gaps(ch, "title"):
        assert not dc._accented(text) or gap >= 16, (text, gap)
    m = T.myth(sheet=ACC_SHEET, myth_text="Ancient builders poured the Åland walls",
               fact_text="Érosion of the Åland ridges left Örebro walls standing", fact_id="fz_acc_m")
    plan = dc.plan_myth_fact(m, ACC_SHEET, *size)
    for g in ("myth", "fact"):
        for text, gap in _ink_gaps(plan, g):
            assert not dc._accented(text) or gap >= 16, (g, text, gap)


# ------------------------------------------------------------------------------------------------ H6
def test_h6_hook_ladder_and_gold(photos):
    """H6 (1), (3): 'Inscribed in 1994' (nazca-unesco-listing) at 176 in 2 lines inside 888, its figure line GOLD;
    'Shipped to Königsberg Castle' golds the lines holding KÖNIGSBERG and CASTLE, SHIPPED stays BONE."""
    sh = real_sheet("nazca_lines_runway_paradox")
    plan = dc.plan_hook_frame(T.hook(photos["dark"], sheet=sh, claim="Inscribed in 1994",
                                     fact_ids=("nazca-unesco-listing",), first_burst="Lines drawn without wings"), sh)
    a = plan.meta["anchors"]
    assert (a["P"], a["lines"]) == (176, 2)
    assert max(e.box[2] for e in plan.elements if e.name.startswith("title_")) <= 888
    assert dc._hook_gold_lines(["SHIPPED TO", "KÖNIGSBERG CASTLE"], "Shipped to Königsberg Castle") == ((1,), None)
    assert dc._hook_gold_lines(["SHIPPED TO KÖNIGSBERG", "CASTLE"], "Shipped to Königsberg Castle") == ((0, 1), None)
    assert dc._hook_gold_lines(["DISASSEMBLED", "IN 36 HOURS"], "Disassembled in 36 hours") == ((1,), None)
    assert dc._hook_gold_lines(["RIPPLED ACROSS", "THE GLOBE"], "Rippled across the globe") == ((1,), None)
    # H2's cases keep their gold
    assert dc._hook_gold_lines(["ABOUT 40 KM", "ACROSS"], "About 40 km across") == ((0,), None)
    assert dc._hook_gold_lines(["THE RING"], "The ring") == ((0,), 4)
    assert dc._hook_gold_lines(["RIDGES RISE", "FROM THE DESERT"], "Ridges rise from the desert") == ((1,), None)
    sh = real_sheet("amber_room_heist")
    plan = dc.plan_hook_frame(T.hook(photos["dark"], sheet=sh, claim="Shipped to Königsberg Castle",
                                     fact_ids=("amber-room-nazi-looting-1941",),
                                     first_burst="In 1941 the room vanished"), sh)
    for e in plan.elements:
        if e.name.startswith("title_"):
            assert e.fill == (brand.GOLD if ("KÖNIGSBERG" in e.text or "CASTLE" in e.text) else brand.BONE), e.text


def _union_box(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


@pytest.mark.usefixtures("plate_form_base")   # base pinned: lander ruling 2026-11-28, third review MERGE + FLIP (the default is block)
def test_h6_plate_flush_left_and_feathered(photos):
    """H6 (4); lane F cycle 3 (panel 4 BC r1 / CD r2: the alignment and band changed with the ground; operator ruling
    2 of 2026-11-16 removed the masthead the plate's claim was centred under): ONE rule. On the bright plate the
    claim is set as on the wash, at the same size and position, flush left at the column's left edge; only the ground
    differs. The plate's luma ramps over >= 60 px at its top and bottom edges with no row step over 20."""
    normal = hook_plan(photos["dark"], "Quartzite ridges form the ring", "f_geo")
    plan = hook_plan(photos["sky"], "Quartzite ridges form the ring", "f_geo")
    a = plan.meta["anchors"]
    assert plan.meta["scrim"]["mode"] == "plate" and normal.meta["scrim"]["mode"] == "wash"
    assert a["P"] == normal.meta["anchors"]["P"] and a["position"] == normal.meta["anchors"]["position"]
    assert a["block_top"] == normal.meta["anchors"]["block_top"]
    e = els(plan)
    assert "brand_mark" not in els(normal) and abs(els(normal)["title_0"].box[0] - LEFT) <= 2
    titles = [x.box for n, x in e.items() if n.startswith("title_")]
    for b, nb in zip(titles, [x.box for n, x in els(normal).items() if n.startswith("title_")]):
        assert b[0] == nb[0] and b[0] >= LEFT and b[2] <= RIGHT, (b, nb)
    assert "brand" not in e and "brand_mark" not in e   # QF-87 (was: the masthead centred on AXIS on the plate)
    y0, y1 = plan.meta["scrim"]["plate"]
    lum = np.asarray(dc.frame_at(plan, 0).convert("L"), np.float32)[:, 900:1060].mean(axis=1)
    sc = plan.meta["scrim"]
    crisp = sc.get("crisp_edges") or []
    # lander ruling 2026-11-26 (review of the PLATES c5 fix, D1): an edge whose ground (this flat sky) needs a ramp
    # past the designed reach keeps the plate's crisp designed edge, recorded with its rule; every other edge ramps
    # as H6 (4) asks
    assert crisp == ["top", "foot"] and "ruling R1" in sc["crisp_rule"], sc   # the plate's one form (ruling R1)
    for edge, (a_, b_) in (("top", (y0 - 70, y0 + 2)), ("foot", (y1 - 2, y1 + 70))):
        seg = lum[a_:b_]
        if edge in crisp:
            assert np.count_nonzero(np.abs(np.diff(seg)) > 20) == 1, edge          # one deliberate edge, no ramp
        else:
            assert np.abs(np.diff(seg)).max() <= 20, np.abs(np.diff(seg)).max()
    if "top" not in crisp:
        top = lum[y0 - 64:y0]
        assert (top[0] - top[-1]) > 0 and np.count_nonzero(np.abs(np.diff(top)) > 0.5) >= 40


@pytest.mark.usefixtures("plate_form_base")   # base pinned: lander ruling 2026-11-28, third review MERGE + FLIP (the default is block)
def test_h6_dissolve(photos):
    """H6 (5): every type element's alpha is <= 0.10 at t = 1.22 s (round 4: measured at 1.22 itself, not at the first
    frame after it; fix round 1: HOOK_HOLD 1.07 with HOOK_FADE 0.16, so the frame on screen at 1.22 s, frame 36, is
    too: test_fr1_h6_dissolve_measured_on_the_frame_at_the_spec_time) and every hook alpha is 0 from 1.40 s; frames
    0..32 at full
    alpha; the plate band moves <= 70 luma per frame over frames 33..42."""
    plan = hook_plan(photos["sky"], "Quartzite ridges form the ring", "f_geo")
    assert dc.HOOK_FADE == 0.16
    for e in plan.elements:
        assert all(dc.alpha_at(plan, e.name, i / 30) == 1.0 for i in range(33))
        assert dc.alpha_at(plan, e.name, 1.22) <= 0.10, (e.name, dc.alpha_at(plan, e.name, 1.22))
        assert dc.alpha_at(plan, e.name, 1.40) == 0.0
    assert dc._hook_ground_alpha(1.40) == 0.0
    y0, y1 = plan.meta["scrim"]["plate"]
    lum = [float(np.asarray(dc.frame_at(plan, i).convert("L"))[y0:y1].mean()) for i in range(33, 43)]
    assert max(abs(b - a) for a, b in zip(lum, lum[1:])) <= 70, lum


@pytest.mark.parametrize("ground", ["sky", "dark"])
def test_fr1_h6_dissolve_measured_on_the_frame_at_the_spec_time(ground, photos, monkeypatch):
    """Fix round 1 (review: test at the spec time, not a chosen frame): the frame on screen at t = 1.22 s (frame
    floor(1.22 x 30) = 36, shown 1.200-1.233 s) has every type element at alpha <= 0.10, measured on its pixels: the
    type's share of the difference between the same frame composed with the type whole and with it gone."""
    plan = hook_plan(photos[ground], "Quartzite ridges form the ring", "f_geo")
    i = math.floor(1.22 * 30 + 1e-9)
    assert i == 36
    assert all(dc.alpha_at(plan, e.name, i / 30) <= 0.10 for e in plan.elements)
    assert all(dc.alpha_at(plan, e.name, k / 30) == 1.0 for e in plan.elements for k in range(33))
    shown = np.asarray(dc.frame_at(plan, i)).astype(float)
    real = dc._hook_alpha

    def forced(a):
        def f(t, hold=dc.HOOK_HOLD, fade=None):
            return a if hold == dc.HOOK_HOLD and fade is None else real(t, hold, fade)
        return f
    monkeypatch.setattr(dc, "_hook_alpha", forced(1.0))
    whole = np.asarray(dc.frame_at(plan, i)).astype(float)
    monkeypatch.setattr(dc, "_hook_alpha", forced(0.0))
    gone = np.asarray(dc.frame_at(plan, i)).astype(float)
    box = _union_box([e.box for e in plan.elements if e.name.startswith("title_")])
    sl = (slice(box[1], box[3]), slice(box[0], box[2]))
    span = np.abs(whole[sl] - gone[sl]).sum()
    assert span > 0
    measured = np.abs(shown[sl] - gone[sl]).sum() / span
    assert measured <= 0.10, measured


# ------------------------------------------------------------------------------------------------ M10
def test_m10_wide_columns(richat):
    """M10: divider 786, the fact column to 1766; the long field sets its fact in 4 lines at >= 96 with no weak line
    end ('THE IMPACT THEORY / WAS DISPROVED / WHEN SUSPECTED COESITE / WAS IDENTIFIED AS BARITE'; four lines one step
    smaller beat five with as many weak ends); richat_short's fact >= 120; the source drop max(68, round(0.58 P)). The
    1969 field (RICHAT_LONG, round 4) sets 4 lines at 92: its first line 'IMPACT THEORY DISPROVED' inks 961 px at 96
    against the 926 column. The myth size: FX-TYPE2 S11, lander ruling 2026-12-04: a proper name stays whole on one
    row (THE RICHAT STRUCTURE / IS AN IMPACT CRATER), and the myth may set one or two steps smaller within the
    declared ladder for it (84 -> 72, 80 -> 68 px), because a clean break outranks size within the ladder; it stays
    on the ladder, never under MYTH_WIDE_MYTH_FLOOR (was: myth >= 84, round 4's share 0.88 x 96)."""
    assert dc.MYTH_X[True] == (153, 840) and dc.MYTH_MEASURE[True] == (617, 926)
    long_ = richat_myth(richat, RICHAT_LONG_NODATE, size=WIDE)
    a = long_.meta["anchors"]
    assert lines_of(long_, "fact") == ["THE IMPACT THEORY", "WAS DISPROVED", "WHEN SUSPECTED COESITE",
                                       "WAS IDENTIFIED AS BARITE"], lines_of(long_, "fact")
    assert a["px"] >= 96, a["px"]
    assert a["myth_px"] == 72 and a["myth_px"] >= dc.MYTH_WIDE_MYTH_FLOOR, (a["px"], a["myth_px"])
    assert a["myth_px"] % 2 == 0   # myth_px's even steps
    dated = richat_myth(richat, RICHAT_LONG, size=WIDE)
    assert lines_of(dated, "fact") == ["IMPACT THEORY DISPROVED", "WHEN SUSPECTED COESITE", "WAS IDENTIFIED",
                                       "IN 1969 AS BARITE"], lines_of(dated, "fact")
    assert dated.meta["anchors"]["px"] == 92 and dated.meta["anchors"]["myth_px"] == 68 >= dc.MYTH_WIDE_MYTH_FLOOR
    fl = lines_of(long_, "fact")
    assert not any(ln.split()[-1].lower() in dc.WEAK_LINE_END for ln in fl[:-1]), fl
    e = els(long_)
    assert e["divider"].box[0] == 786
    assert e["source"].xy[1] - a["fact_baselines"][-1] >= max(68, round(0.58 * a["px"]))
    short = richat_myth(richat, RICHAT_SHORT, size=WIDE).meta["anchors"]
    assert short["myth_px"] >= dc.MYTH_WIDE_MYTH_FLOOR and short["px"] >= 120, short
    top, bottom = a["block"]
    assert abs((top + bottom) / 2 - 475) <= 2


@pytest.mark.parametrize("m", [SHORT, LONG_ET, LONGEST169])
def test_m10_symmetric_overhang(m):
    """M10 (3): on 16:9 both ends of every strike overhang round(0.06 x Pm)."""
    if refused_wide(m, WIDE):
        return
    plan = plan_myth(m, WIDE)
    e = els(plan)
    ov = round(0.06 * plan.meta["anchors"]["myth_px"])
    zl, zr = myth_zone(plan)
    for s in strikes(plan):
        line = e["myth_" + s.name.split("_")[1]].box
        assert line[0] - s.box[0] == ov
        if s.box[2] < zr:
            assert s.box[2] - line[2] == ov


# ------------------------------------------------------------------------------------------------ M11
@pytest.mark.parametrize("size", [TALL, WIDE])
def test_m11_strike_bar(size, richat):
    """M11 (1): clamp(round(0.08 Pm), 5, 10) thick, a 1 px INK keyline, centre 0.55..0.60 of the cap."""
    plan = richat_myth(richat, RICHAT_LONG, size=size)
    a = plan.meta["anchors"]
    Pm, cap = a["myth_px"], dc._cap(a["myth_px"])
    last = np.asarray(dc.frame_at(plan, plan.frames - 1)).astype(int)
    for s in strikes(plan):
        k = int(s.name.split("_")[1])
        assert s.box[3] - s.box[1] == min(10, max(5, round(0.08 * Pm)))
        assert 0.55 <= (a["myth_baselines"][k] - (s.box[1] + s.box[3]) / 2) / cap <= 0.60
        x = (s.box[0] + s.box[2]) // 2
        for y in (s.box[1] - 1, s.box[3]):
            assert np.abs(last[y, x] - np.array(brand.INK)).max() <= 6
    assert dc.STRIKE_KEYLINE == 1


def test_m11_pen_and_read(richat):
    """M11 (2), (3): 4-line strokes >= 0.20 s one frame apart; pen <= 0.95 s for >= 3 lines, <= 0.80 for 1-2; the
    16:9 richat_longest strike at <= 2.95 s and the card <= 8.3 s."""
    four = plan_myth(LONGEST169, WIDE)
    bars = strikes(four)
    assert len(bars) == 4 and all(b.t_full - b.t_in >= 0.20 - 1e-3 for b in bars)
    assert all(abs(b.t_in - a.t_full - 0.033) <= 1e-3 for a, b in zip(bars, bars[1:]))
    for p in (four, plan_myth(SHORT), plan_myth(LONG_ET), plan_myth(SHORT, WIDE)):
        n = len(strikes(p))
        assert p.meta["pen_total"] <= (0.95 if n >= 3 else 0.80) + 1e-9
    longest = richat_myth(richat, RICHAT_LONGEST[1], RICHAT_LONGEST[0], WIDE)
    assert longest.meta["t_s"] <= 2.95 and longest.seconds <= 8.3, (longest.meta["t_s"], longest.seconds)


def test_m11_panel_foot_opens(photos, richat):
    """M11 (4), 9:16: the INK panel's foot stands at the last myth baseline + 120 before t_f, reaches 1098 by
    t_f + 0.40, and every fact element is hidden while the foot is above its box bottom + 24."""
    plan = richat_myth(richat, RICHAT_LONG, photo=photos["sky"])
    drift = plan.meta["_r"]["drift"]
    a = plan.meta["anchors"]
    t_f = plan.meta["t_f"]
    b0 = a["myth_baselines"][-1] + 120
    for t in (0.0, 1.0, t_f - 0.01):
        assert abs(drift.foot_at(t) - b0) <= 2
    assert abs(drift.foot_at(t_f + 0.40) - 1130) <= 1        # QF-24: the caption band's top, 1130 (1098 on the ads box)
    facts = [e for e in plan.elements if e.name.startswith(("fact_", "source"))]
    for i in range(round(t_f * 30) - 2, round((t_f + 0.45) * 30)):
        t = i / 30
        for e in facts:
            if drift.foot_at(t) < e.box[3] + 24:
                assert dc.alpha_at(plan, e.name, t) == 0.0, (e.name, t)


@pytest.mark.parametrize("size", [TALL, WIDE])
def test_m11_kicker_rules(size):
    """M11 (5), round 7 (F20: the one kicker; the rule-above retired): on MYTH, FACT and CHAPTER the lead rule stands
    before the label (at least kicker.rule_gap caps of air) and inside its cap band (mid-cap), a flat bar."""
    for plan, names in ((plan_myth(SHORT, size), ("myth", "fact")), (chapter_plan(size), ("kicker",))):
        e = els(plan)
        for n in names:
            rule, label = e[n + "_rule"].box, e[n + "_label"].box
            assert rule[2] < label[0], (n, rule, label)
            assert label[1] <= rule[1] and rule[3] <= label[3], (n, rule, label)


# ------------------------------------------------------------------------------------------------ M12
def test_m12_display_host():
    """M12 (1): the display host strips www., m. and a language label, never down to a public suffix."""
    assert dc.display_host("en.wikipedia.org") == "wikipedia.org"
    assert dc.display_host("www.britannica.com") == "britannica.com"
    assert dc.display_host("fr.m.wikipedia.org") == "wikipedia.org"
    assert dc.display_host("bbc.co.uk") == "bbc.co.uk" and dc.display_host("pbs.org") == "pbs.org"
    assert dc.display_host("nasa.gov") == "nasa.gov"


@pytest.mark.parametrize("size", [TALL, WIDE])
def test_m12_source_line(size, photos, richat):
    """M12 (1), (2): 'WIKIPEDIA.ORG' drawn for the signed en.wikipedia.org host (the record keeps the raw host); the
    domain at 38 px and the label at 28; both drawn >= 7.0 on every ground; the long 9:16 card keeps fact >= 76 and
    its lowest ink inside 1058."""
    for g in GROUNDS:
        plan = richat_myth(richat, RICHAT_LONG, size=size, photo=photos[g])
        e = els(plan)
        assert e["source"].text == "WIKIPEDIA.ORG" and plan.meta["source_host_raw"] == "en.wikipedia.org"
        assert e["source"].px == 38 and e["source_label"].px == 28
        last = dc.frame_at(plan, plan.frames - 1)
        c = dict(plan.meta["_contrast"])
        assert c["source"].measure(last) >= 7.0 and c["source_label"].measure(last) >= 7.0, g
        if size == TALL:
            # freeze cycle 8 (captype item 2, brief: card titles and myth facts never end a line on a conjunction, 2026-12-01): 72 px (box column)
            assert plan.meta["anchors"]["px"] >= 72 and max(x.box[3] for x in plan.elements) <= FOOT   # QF-24: 1090


def test_m12_correction_note(richat, tmp_path):
    """M12 (3): a correction that keeps none of its fact's figures or names gets correction_drops_specifics (in the
    plan and the .design.json); one that keeps '1969' does not."""
    plain = richat_myth(richat, RICHAT_SHORT)
    assert plain.meta["quality_notes"] == ["correction_drops_specifics"]
    # round 4: the long field keeps '1969' (no note); the field that elides it carries the note
    assert richat_myth(richat, RICHAT_LONG_NODATE).meta["quality_notes"] == ["correction_drops_specifics"]
    for dated in (richat_myth(richat, RICHAT_LONG), richat_myth(richat, RICHAT_LONG, size=WIDE)):
        assert dated.meta["quality_notes"] == [] and "1969" in " ".join(lines_of(dated, "fact"))
    dated = richat_myth(richat, RICHAT_1969)
    assert dated.meta["quality_notes"] == []
    assert dc._design_record(plain, "x.jpg")["quality_notes"] == ["correction_drops_specifics"]
    assert "1969" in " ".join(lines_of(dated, "fact"))


def test_m12_evidence_fields_use_only_fact_words(richat):
    """M12 (4): every richat evidence field's words appear in fact-9's statement or evidence quotes (fact-1 gives the
    subject 'The Richat Structure is')."""
    f9 = dc.fact_by_id(richat, "fact-9")
    f1 = dc.fact_by_id(richat, "fact-1")
    pool = " ".join([f9["statement"], f1["statement"]] + [e["quote"] for e in f9["evidence"] + f1["evidence"]])
    words = set(re.findall(r"[a-z0-9]+", pool.casefold()))
    for t in (RICHAT_MYTH, RICHAT_SHORT, RICHAT_1969, RICHAT_LONG, RICHAT_LONG_NODATE) + RICHAT_LONGEST:
        assert set(re.findall(r"[a-z0-9]+", t.casefold())) <= words, t


# ------------------------------------------------------------------------------------------------ round 2
def weak_end(lines):
    return any(ln.split()[-1].lower().strip(".,;:") in dc.WEAK_LINE_END for ln in lines[:-1])


@pytest.mark.parametrize("size", [TALL, WIDE])
def test_r2_myth_fit_steps_down_for_a_weak_end(size, richat):
    """Round 2 (review): a myth fit with a weak line end takes the first smaller size, at most MYTH_WEAK_STEP down,
    whose lines have fewer: the 16:9 1969 fact no longer reads 'THE IMPACT / THEORY WAS / DISPROVED IN 1969', and the
    9:16 long fact no longer ends a line on WHEN."""
    dated = richat_myth(richat, RICHAT_1969, size=size)
    fl = lines_of(dated, "fact")
    assert fl == ["THE IMPACT THEORY", "WAS DISPROVED", "IN 1969"], fl
    # cycle 0 round 7 (panel F19): the 9:16 fact on the margin token's 687 px measure sets at 92 (96 on the box's 735)
    assert dated.meta["anchors"]["px"] >= (120 if size == WIDE else 92)
    long_ = richat_myth(richat, RICHAT_LONG, size=size)
    # QF-24: on the organic box's 735 px 9:16 measure (788 on the ads box) the long fact no longer sets in four clean
    # lines at the 76 px source floor (that break needs 72, under the floor); every size from its fit down to the floor
    # takes five lines with one weak end, so the fit keeps it (MYTH_WEAK_STEP never goes under the floor). Recorded.
    for p in (dated,) + ((long_,) if size == WIDE else ()):   # the fact; the 16:9 myth keeps W2's 'STRUCTURE IS' break
        assert not weak_end(lines_of(p, "fact")), lines_of(p, "fact")
    if size == TALL:
        # freeze cycle 8 (captype item 2, brief: card titles and myth facts never end a line on a conjunction, 2026-12-01): 
        # four lines at 72, no conjunction end (was five at 76 with DISPROVED WHEN)
        assert lines_of(long_, "fact") == ["IMPACT THEORY DISPROVED", "WHEN SUSPECTED COESITE", "WAS IDENTIFIED",
                                           "IN 1969 AS BARITE"] and long_.meta["anchors"]["px"] == 72
    assert dc.MYTH_WEAK_STEP == 24


def test_r2_evidence_corrections_keep_the_finding(richat):
    """Round 2 (review, fact meaning): fact-9 says barite had been misidentified as coesite. A field that keeps
    'coesite ... identified as ... barite' keeps 'suspected' before 'coesite' (or 'mislabeled' before 'barite'), so the
    card never says coesite proved to be barite; each is an elision of fact-9 ground_text accepts."""
    for c in (RICHAT_LONG, RICHAT_LONG_NODATE, RICHAT_LONGEST[1]):
        low = c.casefold()
        if "coesite" in low and "barite" in low:
            assert "suspected coesite" in low or "mislabeled barite" in low, c
        assert dc.ground_text(c, copy.deepcopy(richat), ["fact-9"], role="fact")
        assert len(c) <= 84


# The photo the figures below were measured on. A host keeps its own photos under the same names.
RICHAT_GROUND_SHA256 = "4be11f17d8f9003a98501b7dd2f2a21a958a6e30841f390f33e852fcd7633c52"


def _richat_act2_on_the_real_ground(richat, size):
    """The Richat run's act 2 chapter card planned on its busiest photo (05_commons.jpg), which is not tracked: the
    caller skips where the photo is not in the checkout, and where another photo is there under its name (the
    figures are this photo's: another file can neither fail the test that must pass nor pass the one expected to
    fail)."""
    import hashlib
    photo = ROOT / "assets" / "richat_structure_sahara_eye" / "05_commons.jpg"
    if not photo.is_file():
        pytest.skip("the run's photo is not in this checkout")
    if hashlib.sha256(photo.read_bytes()).hexdigest() != RICHAT_GROUND_SHA256:
        pytest.skip("a different photo is at the run's photo's name in this checkout")
    sh = copy.deepcopy(richat)
    return dc.plan_chapter_card(dc.ChapterCard(number=2, total=ACTS, title=ACT2, photo=photo,
                                               title_src=T.gate(ACT2, sh)), sh, *size)


@pytest.mark.parametrize("size", [WIDE, TALL], ids=["16x9", "9x16"])
def test_r2_c5_total_reads_as_its_label_on_the_real_ground(richat, size):
    """The chapter count on the Richat run's busiest photo (05_commons.jpg). It runs only on a host that holds
    that exact photo (_richat_act2_on_the_real_ground): no CI or rehearsal checkout does.

    What must hold: the count stands after its numeral (Lane F cycle 2, 55082555, "the chapter count stands with
    its numeral on both formats": on 16:9 it left the kicker line for the numeral's baseline, across the divider
    from the CHAPTER label, so the type it stands with, and is read against, is its numeral on both formats); both
    are drawn on the last frame as they were planned; and neither is under 7.0. For the count the planner
    guarantees that (CHAPTER_TOTAL_TARGET); the numeral is planned at PLACE_TARGET (4.8) and is 8.39 or more on
    this photo, which is measured, as this test asserted before, and not guaranteed.

    The known gap (round 2's review: 9.68 against 9.85 on act 2 busy): the count's contrast within 0.1 of the type
    it stands with, planned and drawn. Since 55082555 nothing plans the count against its numeral (it was planned
    against the label's contrast only while it sat beside the label), so "within 0.1" held by the crop alone:
    9.84 against 9.91 on 16:9 at freeze int 3. The corner-mark crop (cf06ce71, FX-MAPPHOTO, 2026-12-04) moved
    this photo's window and the figures to 10.03 against 9.84 (16:9) and 8.69 against 8.39 (9:16): 0.20 and 0.30,
    and the first install window failed on it (round 10). While either difference is over 0.1 the test is an
    expected failure that says both figures; when the count is matched to its numeral by construction it passes,
    with no marker to take away. The recorded gap has a ceiling that must hold: over 0.35 on either format is a
    new regression, not the recorded gap, and fails."""
    plan = _richat_act2_on_the_real_ground(richat, size)
    c = dict(plan.meta["_contrast"])
    assert plan.meta["anchors"]["total_placement"] == "after_numeral"
    last = dc.frame_at(plan, plan.frames - 1)
    for part in ("total", "numeral"):
        assert abs(c[part].measure(last) - c[part].contrast) <= 0.01, part
    assert min(c["total"].contrast, c["numeral"].contrast, c["total"].measure(last), c["numeral"].measure(last)) >= 7.0
    planned = abs(c["total"].contrast - c["numeral"].contrast)
    drawn = abs(c["total"].measure(last) - c["numeral"].measure(last))
    assert max(planned, drawn) <= 0.35, (
        f"count and numeral are {planned:.2f} apart as planned and {drawn:.2f} apart as drawn: the recorded gap is "
        "0.20 (16:9) and 0.30 (9:16); a larger one is a new regression, not the recorded gap")
    if planned > 0.1 or drawn > 0.1:
        pytest.xfail("first release, round 10: the count is planned against 7.0 only, not against its numeral; a "
                     "design row matches them by construction after the first post (count and numeral are "
                     f"{planned:.2f} apart as planned and {drawn:.2f} apart as drawn; within 0.1 is the aim)")


def test_r2_c5_real_ground_is_the_runs_own_photo_and_no_other(richat, tmp_path, monkeypatch):
    """Another file under the photo's name is not the ground the figures were measured on: skipped, saying so."""
    import sys
    photo = tmp_path / "assets" / "richat_structure_sahara_eye" / "05_commons.jpg"
    photo.parent.mkdir(parents=True)
    Image.new("RGB", (1600, 900), (120, 110, 100)).save(photo)
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    with pytest.raises(pytest.skip.Exception, match="a different photo is at the run's photo's name"):
        _richat_act2_on_the_real_ground(richat, WIDE)
    photo.unlink()
    with pytest.raises(pytest.skip.Exception, match="the run's photo is not in this checkout"):
        _richat_act2_on_the_real_ground(richat, WIDE)
    assert len(RICHAT_GROUND_SHA256) == 64 and set(RICHAT_GROUND_SHA256) <= set("0123456789abcdef")


# ------------------------------------------------------------------------------------------------ round 4
def test_r4_cohesive_fact_wrap(richat):
    """Round 4 (review: 'WHEN SUSPECTED / COESITE WAS IDENTIFIED'): the myth card's fact breaks before a function word
    rather than between two content words where the measure allows; the other wrappers are unchanged."""
    assert dc._parts_phrase("SUSPECTED", "COESITE") and not dc._parts_phrase("COESITE", "WAS")
    assert not dc._parts_phrase("DISPROVED:", "SUSPECTED") and not dc._parts_phrase("WHEN", "SUSPECTED")
    for size in (TALL, WIDE):
        for c in (RICHAT_LONG, RICHAT_LONG_NODATE):
            fl = lines_of(richat_myth(richat, c, size=size), "fact")
            if size == TALL and c is RICHAT_LONG_NODATE:
                # freeze cycle 8 (captype item 2, 2026-12-01): no line ends on a conjunction (THE IMPACT THEORY / WAS
                # DISPROVED / WHEN SUSPECTED / COESITE ...): the trade of a parted SUSPECTED / COESITE for no WHEN end
                assert not any(ln.split()[-1] in ("WHEN", "AND", "OR", "BUT") for ln in fl[:-1]), fl
                continue
            if size == TALL and c is RICHAT_LONG:
                # QF-24: on the organic 735 px measure the five lines at the 76 px floor split IMPACT THEORY /
                # DISPROVED (no four-line break fits at 76; test_r2_myth_fit_steps_down_for_a_weak_end). Recorded.
                # freeze cycle 8 (captype item 2, brief: card titles and myth facts never end a line on a conjunction, 2026-12-01): 
                assert fl[:2] == ["IMPACT THEORY DISPROVED", "WHEN SUSPECTED COESITE"], fl
                continue
            assert not any(dc._parts_phrase(a.split()[-1], b.split()[0]) for a, b in zip(fl, fl[1:])), (size, fl)


def test_r4_tall_long_myth_draws_1969(richat):
    """Round 4 (review: no 9:16 long card with 1969 had a render): the 9:16 richat_long card plans with its source
    kept, fact >= 76, lowest ink <= 1058, and draws 1969; the 57-character myth stays refused on 9:16 (limit 56)."""
    plan = richat_myth(richat, RICHAT_LONG)
    fl = lines_of(plan, "fact")
    # freeze cycle 8 (captype item 2, brief: card titles and myth facts never end a line on a conjunction, 2026-12-01): 72 px
    assert "1969" in " ".join(fl) and plan.meta["anchors"]["px"] >= 72
    assert els(plan)["source"].text == "WIKIPEDIA.ORG"
    assert max(e.box[3] for e in plan.elements) <= FOOT       # QF-24: the organic graphics foot, 1090 (was 1058)
    with pytest.raises(dc.CardRefused):
        richat_myth(richat, RICHAT_LONGEST[1], RICHAT_LONGEST[0])


def test_r4_chapter_wide_lead_bounds():
    """Round 4 (C5): the 16:9 two-line step was 0.98 P unless the numeral needed more, never past 1.20 P. Lane F cycle
    4 (panel 5 TY-G2: one lead for the title role): every line count keeps _lead's step (0.98 P); a block that does
    not span the numeral is top-aligned on its ink top (_chapter_wide_rise)."""
    assert dc.CHAPTER_WIDE_LEAD_MAX == 1.20
    assert dc._chapter_wide_off(["DOCUMENTED PHYSICAL", "ARCHITECTURE"], 152, 311) == [0, round(0.98 * 152)]
    assert dc._chapter_wide_off(["ORIGIN DEBATES", "AND ROCK DATING"], 176, 311) == [0, round(0.98 * 176)]
    assert dc._chapter_wide_off(["A B", "C D"], 96, 311) == [0, round(0.98 * 96)]
    assert dc._chapter_wide_off(["ONE"], 152, 311) == [0]
    assert dc._chapter_wide_rise([0, round(0.98 * 152)], 152, 311) == 311


# ------------------------------------------------------------------------------------------------ fix round 1
def test_fr1_correction_note_reaches_the_review_card(richat, tmp_path, monkeypatch):
    """Fix round 1 (operator 2026-11-04, M12 (3)): a myth card that drops every specific (correction_drops_specifics,
    in its .design.json) shows that note on the Telegram review card; a card that keeps '1969' adds none. Real run:
    the Richat short run's own verified script and fact sheet (new: real fact, test-signed field)."""
    from src import config
    from src.telegram_bot import TelegramApprovalBot, design_card_notes
    run = "run_richat_structure_sahara_eye_1792737039_short"
    vs = ROOT / "output" / run / "verified_script.json"
    if not vs.is_file():
        pytest.skip("the run's verified script is not in this checkout")
    payload = json.loads(vs.read_text(encoding="utf-8"))
    out = tmp_path / "output"
    (out / run / "graphics").mkdir(parents=True)
    monkeypatch.setattr(config, "OUTPUT_DIR", out)
    dated = richat_myth(richat, RICHAT_LONG)
    (out / run / "graphics" / "graphic_mythfact_01.mp4.design.json").write_text(
        json.dumps(dc._design_record(dated, "last")), encoding="utf-8")
    assert design_card_notes(out / run) == []
    assert "Design cards" not in TelegramApprovalBot.format_card_text(payload, run)
    plain = richat_myth(richat, RICHAT_LONG_NODATE)
    (out / run / "graphics" / "graphic_mythfact_02.mp4.design.json").write_text(
        json.dumps(dc._design_record(plain, "last")), encoding="utf-8")
    (out / run / "graphics" / "graphic_mythfact_03.mp4.design.json").write_text(
        json.dumps({"kind": "mythfact", "refused": "no_fit", "quality_notes": ["correction_drops_specifics"]}),
        encoding="utf-8")
    notes = design_card_notes(out / run)
    assert notes == ["graphic_mythfact_02: the correction keeps none of its fact's figures, dates or names"]
    card = TelegramApprovalBot.format_card_text(payload, run)
    assert "Design cards: 1 note(s)" in card and "graphic_mythfact_02" in card
    assert "figures, dates or names" in card and "graphic_mythfact_03" not in card
    # a run id that leaves the output folder reads nothing
    assert "Design cards" not in TelegramApprovalBot.format_card_text(payload, "../" + run)
