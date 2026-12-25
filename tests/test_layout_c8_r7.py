"""Layout c8 round 7: the then-and-now markers on the divider band (F9)."""
import numpy as np
from PIL import Image

from src import then_now as tn


def _geo(w, h, years=(1876, 2011)):
    ys = {"then": years[0], "now": years[1]}
    return tn.band_geometry({k: tn.kicker_word(k, ys[k]) for k in ys}, ys, w, h)


def test_the_markers_sit_on_the_divider_band_and_off_both_photographs():
    for w, h in ((1080, 1920), (1920, 1080)):
        g = _geo(w, h)
        at, s = g["at"], g["size"]
        axis = 1 if g["axis"] == "rows" else 0
        assert g["canvas"][axis] + s == (w, h)[axis] and g["canvas"][1 - axis] == (w, h)[1 - axis]
        panes = tn.band_panes(g, w, h)
        for which, box in g["groups"].items():
            assert at <= box[axis] and box[axis + 2] <= at + s            # inside the band across its axis
            assert 0 <= box[0] and box[2] <= w and 0 <= box[1] and box[3] <= h
            for pane in panes.values():                                    # on no photograph
                assert min(box[2], pane[2]) <= max(box[0], pane[0]) or min(box[3], pane[3]) <= max(box[1], pane[1])
        rec = tn.pane_records(g["groups"], None, w, h, panes=panes, ground="then_now_band")
        assert {k: v["covered_share"] for k, v in rec["panes"].items()} == {"then": 0.0, "now": 0.0}
        for which, r in rec["panes"].items():           # each pane's subject is its own visible photo's
            sb, pane = r["subject_box"], panes[which]
            assert pane[0] <= sb[0] and pane[1] <= sb[1] and sb[2] <= pane[2] and sb[3] <= pane[3]
    # the band holds both markers with its pad on every side (9:16 one row; 16:9 stacked, THEN first)
    g = _geo(1080, 1920)
    assert g["groups"]["then"][1] == g["groups"]["now"][1] == g["at"] + g["pad"]
    assert g["groups"]["then"][2] < g["groups"]["now"][0]
    g = _geo(1920, 1080)
    assert g["groups"]["then"][3] + 2 * g["pad"] == g["groups"]["now"][1]


def test_the_band_hides_no_photo_pixel():
    for w, h in ((1080, 1920), (1920, 1080)):
        g = _geo(w, h)
        rng = np.random.default_rng(7)
        canvas = Image.fromarray(rng.integers(0, 255, (g["canvas"][1], g["canvas"][0], 3), dtype=np.uint8))
        full = np.asarray(tn.insert_band(canvas, g))
        c = np.asarray(canvas)
        at, s = g["at"], g["size"]
        if g["axis"] == "rows":
            assert (full[:at] == c[:at]).all() and (full[at + s:] == c[at:]).all()
            assert (full[at:at + s] == np.asarray(tn.brand.INK, np.uint8)).all()
        else:
            assert (full[:, :at] == c[:, :at]).all() and (full[:, at + s:] == c[:, at:]).all()
            assert (full[:, at:at + s] == np.asarray(tn.brand.INK, np.uint8)).all()
