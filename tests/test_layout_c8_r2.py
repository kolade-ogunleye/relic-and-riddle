"""Layout c8 round 2 (lander rulings R2-R4): separated zones by construction when a photograph's subject region is not
trusted (carousel full-bleed archetypes, the YouTube thumbnail), the unregistered then-and-now NOW pane cut for its
own pane, and the hero pick that prefers a pool still filling the Reel cover before the inset. Each test fails with
its change reverted."""
import numpy as np
import pytest
from PIL import Image

from src import subject_region as sr

CARD = {"heading": "The eye of the desert", "body": "A ring of rock forty kilometres across, seen whole from orbit."}


def _noise(path, size, seed=5):
    rng = np.random.default_rng(seed)
    Image.fromarray((rng.random((size[1], size[0], 3)) * 140 + 50).astype("uint8")).save(path)
    return path


# ---------------------------------------------------------------- trust
def test_only_a_reviewed_or_accepted_box_is_trusted_never_the_central_region_or_a_vision_box():
    # restated 2026-12-01 (rulings on the independent review, F6): no vision producer ships, so a "vision" record
    # is never trusted
    assert not sr.trusted(sr.central())
    assert not sr.trusted(None)
    assert sr.trusted({"source": "reviewed", "confidence": 1.0, "box": [0.1, 0.1, 0.5, 0.5]})
    vision = {"source": "vision", "confidence": 0.9, "box": [0.1, 0.1, 0.5, 0.5]}
    assert not sr.trusted(vision)


# ---------------------------------------------------------------- carousel zones
@pytest.mark.parametrize("archetype", ["cover", "immersive"])
def test_an_untrusted_photograph_puts_the_stack_on_ink_below_the_band_edge_never_over_the_picture(tmp_path, archetype):
    from src import brand
    from src.multi_format import MultiFormatGenerator
    sr.clear_cache()
    p = _noise(tmp_path / "p.jpg", (2400, 1600))
    im, lay = MultiFormatGenerator()._render_carousel_slide(archetype, p, p, CARD, 0 if archetype == "cover" else 1,
                                                            5, {}, "", False)
    z = lay.meta["zones"]
    assert z["mode"] == "zoned" and z["region"]["source"] == "central"
    # the band edge is one of the two positions (or the recorded fallback), and every text row lies below it
    gen = MultiFormatGenerator
    px = gen._px(gen.CAROUSEL_SIZE[0])
    tops = {px(gen.SPLIT_PHOTO_H), px(gen.SPLIT_PHOTO_H) + px(gen.ZONE_STEP)}
    assert z["band_top"] in tops or z["fallback"] == "photo_zone_shrunk"
    assert z["stack_top"] >= z["band_top"]
    rows = [e for e in lay.elements if e["name"] in ("heading", "body", "kicker")]
    assert rows and min(e["box"][1] for e in rows) >= z["band_top"]
    # under the stack the ground is INK, not the photograph
    arr = np.asarray(im.convert("RGB")).astype(int)
    assert np.abs(arr[-40:, :40] - np.array(brand.INK2)).max() <= 3


def test_a_trusted_box_clear_of_the_stack_keeps_the_full_bleed_slide(tmp_path):
    from src import photo_subject
    from src.multi_format import MultiFormatGenerator
    p = _noise(tmp_path / "p.jpg", (2400, 1600))
    sr.clear_cache()
    photo_subject.use_oracle({photo_subject._sha256(p): [0.3, 0.05, 0.7, 0.3]})
    try:
        _im, lay = MultiFormatGenerator()._render_carousel_slide("cover", p, p, CARD, 0, 5, {}, "", False)
    finally:
        photo_subject.use_oracle(None)
        sr.clear_cache()
    # the oracle source is not "reviewed": trusted only when its confidence > 0 (it has none), so zoned
    assert lay.meta["zones"]["mode"] == "zoned"
    sr.clear_cache()
    real = sr.trusted
    try:
        sr.trusted = lambda rec: rec.get("source") == "oracle"
        photo_subject.use_oracle({photo_subject._sha256(p): [0.3, 0.05, 0.7, 0.3]})
        _im, lay = MultiFormatGenerator()._render_carousel_slide("cover", p, p, CARD, 0, 5, {}, "", False)
    finally:
        sr.trusted = real
        photo_subject.use_oracle(None)
        sr.clear_cache()
    assert lay.meta["zones"]["mode"] == "full_bleed"


# ---------------------------------------------------------------- YouTube
def test_the_youtube_photograph_stands_right_of_the_type_when_no_subject_box_is_trusted(tmp_path):
    from src import brand, youtube_thumbnail as yt
    src = Image.open(_noise(tmp_path / "p.jpg", (2400, 1600)))
    meta: dict = {}
    im, plates = yt.render(src, {"title": "THE EYE OF THE SAHARA"}, meta=meta)
    z = meta["zones"]
    assert z["mode"] == "zoned"
    edge = yt._type_edge(plates)
    assert edge is not None and z["photo_left"] >= edge
    arr = np.asarray(im.convert("RGB")).astype(int)
    # the column under the type is INK (the photograph never runs under it)
    assert np.abs(arr[400:700, 10:60] - np.array(brand.INK)).max() <= 3


# ---------------------------------------------------------------- then-and-now NOW pane
def test_an_unregistered_tall_pair_fits_the_now_photograph_to_its_own_pane(tmp_path):
    from src import then_now
    old = _noise(tmp_path / "old.png", (900, 1200), 1)
    new = tmp_path / "new.png"
    a = np.zeros((1000, 1500, 3), np.uint8) + 90
    a[100:900, 600:900] = (230, 20, 20)          # the recent photo's subject: its middle, top to foot
    Image.fromarray(a).save(new)
    _a, b, info = then_now.frame_pair(old, new, 540, 960)
    assert info["registered"] is False and info["now_window"]["pane_rows_big"][1] == b.size[1]
    top = info["now_window"]["pane_rows_big"][0]
    arr = np.asarray(b.convert("RGB")).astype(int)
    red = (arr[..., 0] > 180) & (arr[..., 1] < 80)
    ys = np.nonzero(red.any(axis=1))[0]
    # the subject is whole inside the NOW rows (both its top and its foot), none of it above them
    assert ys.min() >= top and ys.max() >= b.size[1] - 0.2 * (b.size[1] - top)


# ---------------------------------------------------------------- hero pick (R3)
def test_a_first_still_the_cover_only_contains_gives_way_to_a_pool_still_that_fills_it(tmp_path, monkeypatch):
    from src import hero_photo
    first, other = tmp_path / "a.jpg", tmp_path / "b.jpg"
    monkeypatch.setattr(hero_photo, "score", lambda p, fitness=True: 0.5)
    monkeypatch.setattr(hero_photo, "relevance", lambda p: (2, 0.9))
    monkeypatch.setattr(hero_photo, "fills_cover", lambda p: p == other)
    import src.image_review as ir
    monkeypatch.setattr(ir, "only_strong", lambda stills, stems: stills)
    # restated 2026-12-01 (review F1): only with a trusted subject box on both, and the candidate's subject drawn at
    # least as large on the cover; no box keeps the storyboard's hero
    monkeypatch.setattr(hero_photo, "drawn_subject_area", lambda p: None)
    assert hero_photo.pick([first, other]) == first
    monkeypatch.setattr(hero_photo, "drawn_subject_area", lambda p: 9e4 if p == first else 2e4)
    assert hero_photo.pick([first, other]) == first                              # a speck of the subject: stays
    monkeypatch.setattr(hero_photo, "drawn_subject_area", lambda p: 9e4 if p == first else 3e5)
    assert hero_photo.pick([first, other]) == other
    # never one lower on the topic
    monkeypatch.setattr(hero_photo, "relevance", lambda p: (2, 0.9) if p == first else (1, 0.9))
    assert hero_photo.pick([first, other]) == first


# ---------------------------------------------------------------- the panel's layout record (ruling V1)
def test_a_carousel_slide_carries_its_layout_record_and_its_stack_is_clear_of_the_drawn_subject(tmp_path):
    from src.multi_format import MultiFormatGenerator
    sr.clear_cache()
    p = _noise(tmp_path / "p.jpg", (2400, 1600))
    for archetype, i in (("cover", 0), ("editorial_split", 2)):
        _im, lay = MultiFormatGenerator()._render_carousel_slide(archetype, p, p, CARD, i, 5, {}, "", False)
        rec = lay.meta["layout_record"]
        assert rec["canvas"] == list(MultiFormatGenerator.CAROUSEL_SIZE) and rec["subject_source"] == "central"
        assert rec["photo"]["file"] == "p.jpg" and len(rec["photo"]["crop"]) == 4 and rec["text_boxes"]
        sb = rec["subject_box"]
        stack = [b for b in rec["text_boxes"] if b[1] > 300]          # the stack (the masthead is at the top)
        # the photograph stops above the stack: no stack box reaches into the drawn subject box
        assert all(b[1] >= sb[3] - 1 for b in stack), (sb, stack)
