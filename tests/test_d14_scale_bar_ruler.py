"""D-14 (dev run 2026-12-07, Nazca): the map's dual-unit scale bar read as "200 KM = 60 MI".

The record of that run: 200 KM at 92.3 px over 60 MI at 44.6 px on a 1080-wide frame. Both labels were wider than
their runs (measured in a 24 px face, drawn in the 27 px one), so each was centred on its tick, both started at the
zero end and stacked, and the video check read the bar as a maths error three times. The bar is a two-sided ruler
now (Google Maps' form): the primary above the line, the secondary below, each label's ink ending on its own tick,
and a bar is offered only where every run holds its own label plus air (graphics.scale_run_need).
"""
import itertools

import pytest

from src import graphics

NAZCA_LAT, NAZCA_PPD = -14.828888888889, 51.07      # the run's 200 KM at 92.3 px (110.647 km per degree)
FRAMES = ((1080, 1920), (1920, 1080))


def _family(lat, ppd, narration, size):
    w, h = size
    font = graphics.scale_label_font(w, h)
    return graphics.scale_bar_family(
        lambda m: graphics.scale_bar(lat, ppd, narration, m, bar_range=graphics.scale_range(w, h),
                                     air=graphics.scale_label_air(w), font=font), font)


def _labels(bar, size, x=None, y=None):
    w, h = size
    tb = graphics.get_text_box(w, h)
    x = tb[0] + 10.0 if x is None else x
    y = (tb[1] + tb[3]) / 2 if y is None else y
    return graphics.scale_bar_marks(bar, x, y, graphics.scale_label_font(w, h)), x


def _assert_each_label_names_its_tick(bar, size):
    rec, x = _labels(bar, size)
    assert rec["labels"], bar
    for lab in rec["labels"]:
        b, tick = lab["box"], lab["tick_x"]
        assert abs(b[2] - tick) <= 1.0, (bar.label, lab)                       # its ink ends on its own tick
        assert b[0] - x >= graphics.SCALE_RUN_AIR - 1.0, (bar.label, lab)     # and starts clear of the zero tick
    if len(rec["labels"]) == 2:
        a, c = (lab["box"] for lab in rec["labels"])
        assert abs(a[0] - c[0]) > 0.5 or abs(a[2] - c[2]) < 0.5               # never both from the zero end


@pytest.mark.parametrize("size", FRAMES)
def test_the_nazca_bar_names_each_tick_with_its_own_label(size):
    """The run's scale (200 KM = 92.3 px): every bar offered labels its own tick; the 92 px dual bar is not offered."""
    fam = _family(NAZCA_LAT, NAZCA_PPD, "", size)
    assert fam
    for bar in fam:
        _assert_each_label_names_its_tick(bar, size)
        assert not (bar.secondary is not None and bar.secondary.label == "60 MI" and bar.primary.label == "200 KM")


def test_a_label_wider_than_its_run_is_never_centred_on_its_tick():
    """The shipped Nazca bar, as recorded: both labels wider than their runs. It is unreadable (never offered), and
    its labels still end on their ticks (they were centred, so both started at the zero end)."""
    bar = graphics.ScaleBar(graphics.ScaleUnit(200.0, "KM", 92.3), graphics.ScaleUnit(60.0, "MI", 44.6), 92.3,
                            110.647, 20.0)
    font = graphics.scale_label_font(1080, 1920)
    assert not graphics.scale_bar_readable(bar, font)
    rec = graphics.scale_bar_marks(bar, 500.0, 412.0, font)
    for lab in rec["labels"]:
        assert abs(lab["box"][2] - lab["tick_x"]) <= 1.0, lab
    # the layout check names the fault: the labels reach past the zero end
    full = {**rec, "box": [497.0, 370.0, 595.3, 453.0]}
    faults = graphics.scale_bar_faults(full, 1080, 1920)
    assert any("past the zero tick" in f for f in faults), faults


@pytest.mark.parametrize("size", FRAMES)
def test_every_offered_bar_holds_its_labels_across_scales(size):
    """A sweep of latitudes, scales, narration units and both frames: every bar the family offers is readable
    (each run holds its label plus air), dual-unit bars come first, and each label names its own tick."""
    seen = 0
    for lat, ppd, narration in itertools.product((0.0, 35.0, 59.7, -14.8, 70.0),
                                                 (4.0, 15.0, 51.07, 110.0, 260.0, 900.0, 3000.0),
                                                 ("", "about 300 miles")):
        fam = _family(lat, ppd, narration, size)
        kinds = [b.secondary is not None for b in fam]
        assert kinds == sorted(kinds, reverse=True), kinds                      # dual-unit bars first
        for bar in fam:
            assert graphics.scale_bar_readable(bar, graphics.scale_label_font(*size))
            _assert_each_label_names_its_tick(bar, size)
            seen += 1
    assert seen > 40


def test_the_bar_record_carries_each_labels_box_and_tick():
    """.scale.json gains each label's ink box and its tick's x, the corner and the content box, and its faults."""
    size = (1080, 1920)
    bar = _family(NAZCA_LAT, NAZCA_PPD, "", size)[0]
    font = graphics.scale_label_font(*size)
    tb = graphics.get_text_box(*size)
    x, y = tb[0] + 5.0, tb[3] - 60.0
    box = graphics.scale_bar_box(bar, x, y, font)
    rec = graphics.scale_record(bar, x, y, box, None, *size, contrast={"scale": 6.0, "scale_secondary": 6.0})
    assert rec["anchor"] == "ink_end_on_tick" and rec["content_box"] == list(tb)
    assert [lab["side"] for lab in rec["labels"]] == ["above", "below"][:len(rec["labels"])]
    for lab in rec["labels"]:
        assert len(lab["box"]) == 4 and isinstance(lab["tick_x"], float)
    assert rec["faults"] == []


def test_the_layout_check_catches_each_rule():
    size = (1080, 1920)
    bar = _family(NAZCA_LAT, NAZCA_PPD, "", size)[0]
    font = graphics.scale_label_font(*size)
    tb = graphics.get_text_box(*size)
    x, y = tb[0] + 5.0, tb[3] - 60.0
    rec = {**graphics.scale_bar_marks(bar, x, y, font), "box": list(graphics.scale_bar_box(bar, x, y, font))}
    assert graphics.scale_bar_faults(rec, *size) == []
    # outside the content box (the right-hand action rail): x past the Reel text column
    far = 900.0
    out = {**graphics.scale_bar_marks(bar, far, y, font), "box": list(graphics.scale_bar_box(bar, far, y, font))}
    assert any("outside the content box" in f for f in graphics.scale_bar_faults(out, *size))
    # on a place label
    assert any("meets" in f for f in graphics.scale_bar_faults(rec, *size, keep_clear=[(x + 10, y - 5, x + 60, y + 5)]))
    # under the contrast gate
    assert any("contrast" in f for f in graphics.scale_bar_faults(rec, *size, contrast={"scale": 3.1,
                                                                                         "scale_secondary": 7.0}))
    # two labels that meet
    lab = rec["labels"]
    if len(lab) == 2:
        clash = {**rec, "labels": [lab[0], {**lab[1], "box": list(lab[0]["box"])}]}
        assert any("overlap" in f for f in graphics.scale_bar_faults(clash, *size))


# D-14 round 2 (lander ruling, 2026-12-08: the audience reads miles): the bar is chosen (a) readable, (b) dual-unit,
# (c) off the home country's fill, in that order
_DUAL = graphics.ScaleBar(graphics.ScaleUnit(200.0, "KM", 300.0), graphics.ScaleUnit(100.0, "MI", 241.4), 300.0, 111.0)
_ONE = graphics.ScaleBar(graphics.ScaleUnit(100.0, "KM", 150.0), None, 150.0, 111.0)


def _off_home_only_for_the_one_unit_bar(size):
    """A home fill over the whole frame but a hole that holds the one-unit bar's footprint and not the dual bar's."""
    import numpy as np
    w, h = size
    k = 1.0 if h > w else min(w / 1920, h / 1080)
    alone = graphics.furniture_scale_bar([_ONE], w, h, [])
    assert alone is not None and not alone.bar.plate
    fx0, fy0, fx1, fy1 = graphics.bare_footprint(alone.layout.box, graphics.SCALE_LABEL_HALO_PX * k)
    home = np.ones((h, w), bool)
    home[max(0, int(fy0) - 2):int(np.ceil(fy1)) + 2, max(0, int(fx0) - 2):int(np.ceil(fx1)) + 2] = False
    return home, alone


@pytest.mark.parametrize("size", FRAMES)
def test_a_dual_bar_on_the_home_fill_beats_a_one_unit_bar_off_it(size):
    """The one-unit bar has a clear place off the home's fill; the dual bar only a clear one on it. The dual bar wins
    (keepoff-*), both units shown. Revert (one tier over all bars, as in round 1): the one-unit bar off home wins."""
    w, h = size
    home, alone = _off_home_only_for_the_one_unit_bar(size)
    assert graphics.furniture_scale_bar([_ONE], w, h, [], home=home).corner == alone.corner   # the hole holds it
    got = graphics.furniture_scale_bar([_DUAL, _ONE], w, h, [], home=home)
    assert got is not None and got.bar.secondary is not None, got
    assert got.corner.startswith("keepoff-") and got.soft == 0, got.corner


@pytest.mark.parametrize("size", FRAMES)
def test_one_unit_only_when_no_dual_bar_is_placeable(size):
    """A content box too narrow for the dual bar (bare or plated) and the home fill everywhere: the one-unit bar is
    placed on the home's fill. And with a border under every dual place and a clear one-unit place, the one-unit bar
    is drawn rather than the dual bar's ruled fallback over the border."""
    import numpy as np
    w, h = size
    font = graphics.scale_label_font(w, h)
    rel_one = graphics.scale_bar_box(_ONE, 0.0, 0.0, font)
    rel_two = graphics.scale_bar_box(_DUAL, 0.0, 0.0, font)
    assert rel_two[2] - rel_two[0] > rel_one[2] - rel_one[0] + 60
    tb = graphics.get_text_box(w, h)
    narrow = (tb[0], tb[1], tb[0] + (rel_one[2] - rel_one[0]) + 40, tb[3])
    got = graphics.furniture_scale_bar([_DUAL, _ONE], w, h, [], box=narrow, home=np.ones((h, w), bool))
    assert got is not None and got.bar.secondary is None and got.corner.startswith("keepoff-"), got
    # a border every dual place crosses (a vertical line one dual-width in), the one-unit bar's corner clear of it
    soft = np.zeros((h, w), bool)
    soft[:, int(tb[0] + (rel_one[2] - rel_one[0]) + 60)] = True
    got = graphics.furniture_scale_bar([_DUAL, _ONE], w, h, [], soft=soft, box=(tb[0], tb[1], tb[0] +
                                                                              (rel_two[2] - rel_two[0]) + 30, tb[3]))
    assert got is not None and got.bar.secondary is None and not got.corner.startswith("fallback"), got
