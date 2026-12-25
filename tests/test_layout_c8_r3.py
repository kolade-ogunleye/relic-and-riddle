"""Layout c8 round 3 (lander rulings L1-L4, 2026-12-01): agreement-gated subject trust with a configurable rule, the
zoned Story, the masthead on a known ground, and the layout records of the remaining surfaces. Each test fails with
its change reverted."""
import json

import numpy as np
import pytest
from PIL import Image

from src import subject_region as sr

SLIDE = {"kicker": "EIGHTEEN STOREYS DOWN", "line1": "A CITY", "line2": "UNDER THE FIELDS",
         "body": "Stone doors a metre wide rolled shut from the inside, sealing whole families below."}
BY = {"title": "File:Rolling stone door Derinkuyu.jpg", "artist": "Arian Zwegers", "license": "CC BY 2.0",
      "license_url": "https://creativecommons.org/licenses/by/2.0/", "attribution_required": True,
      "source_url": "https://commons.wikimedia.org/wiki/File:Rolling_stone_door_Derinkuyu.jpg"}
CARD = {"heading": "The eye of the desert", "body": "A ring of rock forty kilometres across, seen whole from orbit."}


def _photo(tmp_path, size=(2000, 1200), credited=True, seed=3):
    folder = tmp_path / "topic"
    folder.mkdir(exist_ok=True)
    rng = np.random.default_rng(seed)
    Image.fromarray((rng.random((size[1], size[0], 3)) * 120 + 60).astype("uint8")).save(folder / "p.jpg")
    if credited:
        (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": [dict(BY, file="p.jpg")]}),
                                             encoding="utf-8")
    return folder / "p.jpg"


# ---------------------------------------------------------------- F6: reviewed only
def test_no_box_store_producer_or_agreement_path_ships():
    # restated 2026-12-02 (round 9, lander ruling on the re-review: the unreachable agreement hook deleted): trust is
    # the reviewed (or accepted derived) box only; no sidecar of raw source boxes, no producer, no agreement rule
    import importlib.util
    from pathlib import Path

    from src import config
    root = Path(__file__).resolve().parent.parent
    assert not (root / "data" / "subject_agreement.json").exists()
    assert importlib.util.find_spec("src.subject_boxes") is None
    assert not [n for n in dir(sr) if n.startswith("ask_") or "agree" in n.lower()]
    assert not hasattr(config, "SUBJECT_AGREEMENT_RULE")
    assert not sr.trusted({"box": [0.3, 0.2, 0.7, 0.8], "source": "agreed", "confidence": 0.9})


# ---------------------------------------------------------------- L2: the zoned Story
# ---------------------------------------------------------------- L3: the masthead's known ground
def test_a_busy_strip_under_the_masthead_gets_the_ink_header_band_and_a_calm_one_does_not(tmp_path):
    from src import brand
    from src import multi_format as mf
    from src.multi_format import MultiFormatGenerator
    flat = Image.new("RGB", (600, 200), (40, 60, 90))
    assert mf.masthead_calm(flat, (10, 10, 300, 120))["calm"]
    busy = np.zeros((200, 600, 3), np.uint8)
    busy[:, ::7] = 230                                                           # an edge-rich strip (a wing, a ridge)
    assert not mf.masthead_calm(Image.fromarray(busy), (10, 10, 300, 120))["calm"]
    rng = np.random.default_rng(9)
    p = tmp_path / "p.jpg"
    Image.fromarray((rng.random((1600, 2400, 3)) * 255).astype("uint8")).save(p)
    sr.clear_cache()
    im, lay = MultiFormatGenerator()._render_carousel_slide("immersive", p, p, CARD, 1, 5, {}, "", False)
    g = lay.meta["masthead_ground"]
    assert g["band"] and not g["calm"]
    arr = np.asarray(im.convert("RGB")).astype(int)
    assert np.abs(arr[4, -300] - np.array(brand.INK2)).max() <= 6                # the band's ink across the top
    m = lay.meta["masthead"]
    assert m["shown"]


# ---------------------------------------------------------------- L4: layout records
def test_the_reel_cover_and_its_grid_tile_carry_layout_records(tmp_path):
    from src import still_layout
    from src.visual_engine import cover_layout_records

    class Lay:
        meta = {"composition": {"image_box": [0, 0, 1080, 1920], "source_box": [0, 0, 1200, 2000],
                                "source_size": [1200, 2000]}}
        elements = [{"name": "title_1", "box": [80, 1400, 1000, 1500]}]
    p = _photo(tmp_path, size=(1200, 2000), credited=False)
    sr.clear_cache()
    recs = cover_layout_records(p, Lay())
    full, grid = recs["layout_record"], recs["layout_record_grid"]
    assert full["canvas"] == [1080, 1920] and full["text_boxes"] == [[80, 1400, 1000, 1500]]
    assert full["subject_box"] is not None and isinstance(full["photo"], dict)
    assert grid["canvas"] == [1080, 1440] and grid["text_boxes"] == [[80, 1160, 1000, 1260]]
    assert still_layout is not None


def test_the_youtube_thumbnail_records_the_window_its_photograph_is_drawn_in():
    from src import youtube_thumbnail as yt
    meta: dict = {}
    src = Image.new("RGB", (2400, 1600), (120, 110, 100))
    yt._photo(src, None, meta, zone_left=900)
    win = meta["photo_window"]
    assert win["out_box"][0] >= 900 and win["out_box"][2] == yt.W
    assert all(0.0 <= v <= 1.0 for v in win["crop"])


def test_a_frame_grounded_surface_is_recorded_as_photo_grounded_not_photo_absent():
    rec = sr.layout_record(sr.frame_region((1080, 1920)), (1080, 1920), [{"name": "title", "box": [100, 800, 900, 900]}],
                           None, ground="last_frame")
    assert isinstance(rec["photo"], dict) and rec["photo"]["ground"] == "last_frame"
    assert rec["subject_box"] is not None and rec["text_boxes"] == [[100, 800, 900, 900]]


# ---------------------------------------------------------------- round 4 (review F3, F5)
def test_a_held_window_keeps_the_region_whole_in_its_keep_box_and_covers_the_zone_where_it_can():
    s, tx, ty = sr.held_window((300, 200, 1700, 1300), (2000, 1500), (0, 0, 1080, 600), (0, 100, 1080, 540))
    assert 100 - 1 <= ty + s * 200 and ty + s * 1300 <= 540 + 1                 # the region inside keep, vertically
    assert tx + s * 300 >= -1 and tx + s * 1700 <= 1081
    # a surface's own covering scale: the picture covers the zone and the region is centred in keep
    s, tx, ty = sr.held_window((300, 200, 1700, 1300), (2000, 1500), (0, 0, 1080, 600), (0, 100, 1080, 540),
                               scale=0.6)
    assert s == 0.6 and tx <= 0 and tx + s * 2000 >= 1080 and ty <= 0 and ty + s * 1500 >= 600


def test_the_carousel_photo_zone_centres_its_region_below_the_masthead_and_the_debate_takes_its_ladder(tmp_path):
    from src.multi_format import MultiFormatGenerator
    sr.clear_cache()
    p = tmp_path / "p.jpg"
    Image.fromarray((np.random.default_rng(4).random((1600, 2400, 3)) * 140 + 50).astype("uint8")).save(p)
    _im, lay = MultiFormatGenerator()._render_carousel_slide("immersive", p, p, CARD, 1, 5, {}, "", False)
    z, rec = lay.meta["zones"], lay.meta["layout_record"]
    assert z["mode"] == "zoned" and z["fallback"] is None
    sb, foot = rec["subject_box"], z["band_top"]
    assert sb is not None and sb[3] <= foot                                      # the region in the photo zone
    assert abs((sb[1] + sb[3]) / 2 - foot / 2) < foot * 0.25                     # centred in it, not cut at its foot


# ---------------------------------------------------------------- round 5: F3 by an enumerated construction set
def test_the_carousel_photo_zone_takes_the_picture_size_that_shows_more_of_its_subject(tmp_path):
    from src.multi_format import MultiFormatGenerator
    sr.clear_cache()
    p = tmp_path / "p.jpg"
    Image.fromarray((np.random.default_rng(4).random((1600, 2400, 3)) * 140 + 50).astype("uint8")).save(p)
    _im, lay = MultiFormatGenerator()._render_carousel_slide("immersive", p, p, CARD, 1, 5, {}, "", False)
    w = next(x for x in lay.meta["windows"] if x.get("constructions"))
    tried = w["constructions"]
    assert {t["construction"] for t in tried} == {"zone", "full"}
    picked = [t for t in tried if t.get("picked")]
    # restated 2026-12-03 (captype c8 M2-a, lander ruling on review m1 S2-1): the subject region's visible fraction
    # ranks first, then its area in the clear rows (it was the area alone). Restated 2026-12-03 (captype c8 M2-c): the
    # visible fraction ranks in a 2-point tie band, the area decides among the tied
    assert len(picked) == 1
    top = max(t["visible"] for t in tried)
    tied = [t for t in tried if top - t["visible"] <= 0.02 + 1e-4]
    assert picked[0]["construction"] == max(tied, key=lambda t: (t["subject_px"], -tried.index(t)))["construction"]


def test_each_photograph_of_a_two_photo_split_is_held_in_its_own_window_clear_of_the_fade(tmp_path):
    from src.multi_format import MultiFormatGenerator
    sr.clear_cache()
    a, b = tmp_path / "a.jpg", tmp_path / "b.jpg"
    for k, q in enumerate((a, b)):
        Image.fromarray((np.random.default_rng(7 + k).random((1600, 2400, 3)) * 140 + 50).astype("uint8")).save(q)
    _im, lay = MultiFormatGenerator()._render_carousel_slide("comparison", a, b, CARD, 2, 5, {}, "", False)
    held = [x for x in lay.meta.get("windows") or [] if x.get("construction") == "split_held"]
    assert [x["photo"] for x in held] == ["a.jpg", "b.jpg"]
    low = held[1]
    s, tx, ty = low["held"]
    # the lower window's subject region (central: 0.12-0.88 of the picture's height) is CENTRED in the window's rows
    # clear of the band's fade (subject_region.held_window), never run on under the fade with the picture's top
    # aligned (Nazca FB s06 lost its subject there)
    from src.multi_format import MultiFormatGenerator as G
    with Image.open(b) as im:
        H = im.height
    top, foot = low["out_box"][1], low["out_box"][3] - G._px(1440)(40)
    assert abs(ty + s * 0.5 * H - (top + foot) / 2) <= 2
