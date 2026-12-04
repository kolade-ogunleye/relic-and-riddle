"""Layout c8 round 7: the then-and-now markers on the divider band (F9) and the grid tile from the cover's photo zone
(L5)."""
import numpy as np
from PIL import Image

from src import then_now as tn
from src import visual_engine as ve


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


def _cover():
    im = Image.new("RGB", (1080, 1920), tuple(ve._brand.INK))
    photo = Image.fromarray(np.random.default_rng(3).integers(0, 255, (1223, 1080, 3), dtype=np.uint8))
    im.paste(photo, (0, 0))
    im.paste(Image.new("RGB", (750, 95), (240, 200, 60)), (88, 1285))            # the hook type, under the photo
    return im


REC = {"canvas": [1080, 1920], "subject_box": [0.0, 146.8, 1080.0, 1076.2], "subject_source": "reviewed",
       "text_boxes": [[88.0, 1285.0, 839.0, 1380.0]], "plate_boxes": [],
       "photo": {"file": "x.jpg", "out_box": [0.0, 0.0, 1080.0, 1223.0], "crop": [0.17, 0.0, 0.83, 1.0]}}
COMP = {"mode": "photo_over_ink", "image_box": [0, 0, 1080, 1223]}


def test_the_grid_tile_keeps_the_subject_whole_from_the_photo_zone():
    cover = _cover()
    tile, rec = ve.grid_tile(cover, REC, COMP)
    assert tile.size == (1080, 1080) and rec["grid_rule"] == "photo_zone_fitted"
    sb = rec["subject_box"]
    assert 0 <= sb[0] and 0 <= sb[1] and sb[2] <= 1080 and sb[3] <= rec["grid_fit"]["band_top"]   # whole
    assert rec["grid_fit"]["centre_square_subject_whole_share"] < 1.0                        # the square cut it
    t, c = np.asarray(tile), np.asarray(cover)
    band = rec["grid_fit"]["band_top"]
    assert band == 1223 - 420 and (t[band:] == c[1223:1500]).all()            # the hook type at its own pixels
    x0, y0, x1, y1 = rec["grid_fit"]["photo_box"]
    assert y1 == band and x1 - x0 < 1080 and (y1 - y0) == band                # the whole zone scaled, never cropped


def test_the_grid_tile_is_the_centre_square_when_the_subject_is_whole_in_it_and_the_fallback_is_recorded():
    cover = _cover()
    inside = dict(REC, subject_box=[100.0, 500.0, 900.0, 1100.0])
    tile, rec = ve.grid_tile(cover, inside, COMP)
    assert rec["grid_rule"] == "centre_square" and (np.asarray(tile) == np.asarray(cover)[420:1500]).all()
    tile, rec = ve.grid_tile(cover, REC, dict(COMP, mode="full_bleed"))
    assert rec["grid_rule"] == "centre_square_fallback" and rec["subject_whole_share"] < 1.0
    assert (np.asarray(tile) == np.asarray(cover)[420:1500]).all()


def test_the_grid_tile_fits_the_photo_zone_only_for_a_reviewed_subject():
    """FX-MAPPHOTO S9: the central region (no reviewed box) is no subject; its tile is the centre square, a fill crop
    with no INK bars beside the photo (Amber, Wieliczka: 200 px bars from fitting the whole zone)."""
    cover = _cover()
    for source in ("central", "derived", None):
        tile, rec = ve.grid_tile(cover, dict(REC, subject_source=source), COMP)
        assert rec["grid_rule"] == "centre_square_unreviewed"
        assert (np.asarray(tile) == np.asarray(cover)[420:1500]).all()
        photo = np.asarray(tile)[:1223 - 420]
        ink = (photo == np.asarray(ve._brand.INK, np.uint8)).all(axis=2)
        assert not ink.all(axis=0).any()                       # no column of the photo rows is an INK bar
