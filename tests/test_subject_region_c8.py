"""Layout c8 (design freeze cycle 8): one subject region per photograph, and every overlay placed by one rule from it
(src/subject_region.py): the Story credit, the loop bridge's FOLLOW, the 16:9 end screen's ground, the Reel cover's
record. Each test fails with its change reverted."""
import json

import numpy as np
import pytest
from PIL import Image

from src import end_card, safe_zones, subject_region as sr
from src.multi_format import MultiFormatGenerator

BY = {"title": "File:Rolling stone door Derinkuyu.jpg", "artist": "Arian Zwegers", "license": "CC BY 2.0",
      "license_url": "https://creativecommons.org/licenses/by/2.0/", "attribution_required": True,
      "source_url": "https://commons.wikimedia.org/wiki/File:Rolling_stone_door_Derinkuyu.jpg"}
SLIDE = {"kicker": "EIGHTEEN STOREYS DOWN", "line1": "A CITY", "line2": "UNDER THE FIELDS",
         "body": "Stone doors a metre wide rolled shut from the inside, sealing whole families below."}


def _photo(tmp_path, size=(2000, 1200), entry=BY, name="p.jpg"):
    folder = tmp_path / "topic"
    folder.mkdir(exist_ok=True)
    rng = np.random.default_rng(3)
    Image.fromarray((rng.random((size[1], size[0], 3)) * 120 + 60).astype("uint8")).save(folder / name)
    (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": [dict(entry, file=name)]}),
                                         encoding="utf-8")
    return folder / name


# ---------------------------------------------------------------- the region
def test_an_unreviewed_photograph_has_the_conservative_central_region_never_anywhere(tmp_path):
    sr.clear_cache()
    rec = sr.region(_photo(tmp_path))
    assert rec["source"] == "central" and rec["confidence"] == 0.0 and tuple(rec["box"]) == sr.CENTRAL
    assert sr.region(None)["box"] == list(sr.CENTRAL)
    # the central region is the labelled subjects' median extent: it holds the frame's middle
    assert sr.CENTRAL[0] < 0.5 < sr.CENTRAL[2] and sr.CENTRAL[1] < 0.5 < sr.CENTRAL[3]


def test_a_reviewed_or_accepted_box_is_the_region_with_its_source(tmp_path):
    from src import photo_subject
    p = _photo(tmp_path)
    sr.clear_cache()
    photo_subject.use_oracle({photo_subject._sha256(p): [0.6, 0.1, 0.9, 0.5]})
    try:
        rec = sr.region(p)
    finally:
        photo_subject.use_oracle(None)
        sr.clear_cache()
    assert rec["box"] == [0.6, 0.1, 0.9, 0.5] and rec["source"] == "oracle"


def test_a_sidecar_is_never_written_beside_a_photograph_outside_the_apps_own_pool(tmp_path):
    p = _photo(tmp_path)
    sr.clear_cache()
    sr.region(p)
    assert not sr.sidecar(p).exists()


# ---------------------------------------------------------------- the one placement rule
def test_the_first_anchor_clear_of_the_region_is_taken_else_the_kinds_ruled_fallback():
    subj = sr.Subject({"box": [0.4, 0.4, 0.6, 0.6], "source": "reviewed", "confidence": 1.0}, (0, 0, 1000, 1000))
    a = [("on", (450, 450, 550, 500)), ("clear", (0, 0, 100, 50)), ("later", (900, 900, 950, 950))]
    got = sr.place("follow", a, subj)
    assert got["anchor"] == "clear" and got["clear"] and got["fallback"] is None
    got = sr.place("follow", [("on", (450, 450, 550, 500)), ("half", (550, 450, 650, 500))], subj)
    assert got["anchor"] == "half" and not got["clear"] and got["fallback"] == "least_overlap"
    got = sr.place("credit", [("on", (450, 450, 550, 500)), ("half", (550, 450, 650, 500))], subj)
    assert got["fallback"] == "join_text_block"
    # an anchor outside the safe box is not legal
    got = sr.place("follow", [("out", (0, 0, 100, 50)), ("on", (450, 450, 550, 500))], subj, safe=(200, 200, 800, 800))
    assert got["anchor"] == "on"


def test_on_the_central_region_the_anchor_nearer_the_frames_edge_is_taken():
    subj = sr.frame_region((1080, 1920))
    centre, upper = (290, 725, 790, 811), (290, 341, 790, 427)
    assert subj.share(upper) < subj.share(centre)
    assert sr.place("follow", [("centre", centre), ("upper", upper)], subj)["anchor"] == "upper"


# ---------------------------------------------------------------- the Story credit
def test_the_story_credit_joins_the_text_block_when_the_foot_of_the_box_is_on_the_subject(tmp_path):
    sr.clear_cache()
    photo = _photo(tmp_path)
    im, lay = MultiFormatGenerator()._render_story_frame(photo, SLIDE, 0, 3, {})
    credit = lay.meta["photo_credit"]
    place = credit["placement"]
    # layout c8 round 3 (lander ruling L2, 2026-12-01): an untrusted photograph draws the zoned Story, where the credit
    # sits under the block in the INK zone by construction (no fallback needed); the full-bleed frame's ruled fallback
    # (join_text_block) is what the round-1 pin held
    if lay.meta.get("zones", {}).get("mode") == "zoned":
        assert place["anchor"] == "under_block" and place["zone"] == "ink" and place["on_subject"] == 0.0
    else:
        assert place["anchor"] == "under_block" and place["fallback"] == "join_text_block"
    box = credit["box"]
    text_bottom = lay.meta["text_box"][3]
    sx0, sy0, sx1, sy1 = safe_zones.safe_box("story")
    # directly under the block (the block gap), never at the foot of the box over the subject
    assert 0 < box[1] - text_bottom <= 60
    # restated 2026-12-01 (review F4): the zoned Story's block and credit end inside the safe box's foot
    assert box[3] <= sy1 if lay.meta.get("zones", {}).get("mode") == "zoned" else sy1 - box[3] > 100
    assert lay.problems() == []


# ---------------------------------------------------------------- FOLLOW
def test_follow_sits_on_its_first_anchor_clear_of_the_subject_or_the_least_on_it():
    last = Image.new("RGB", (1080, 1920), (90, 80, 70))
    first = Image.new("RGB", (1080, 1920), (60, 70, 80))
    plate, why = end_card._follow_plate(last, first, 0.0, 0.0, round(end_card.LOOP_SECONDS * end_card.FPS))
    assert plate is not None, why
    rec = end_card.LAST_FOLLOW_PLACEMENT
    assert rec["anchor"] == "upper" and rec["fallback"] == "least_overlap"
    y0, y1 = plate.box[1], plate.box[3]
    assert abs((y0 + y1) / 2 - end_card.LOOP_UPPER * 1920) < 40           # its caps centred on the upper anchor
    reel = safe_zones.safe_box("reel", 1080, 1920)
    assert reel[1] <= y0 and y1 <= reel[3]


# ---------------------------------------------------------------- the 16:9 end screen's ground
@pytest.fixture
def short_card(monkeypatch):
    """The end screen at 1.2 s (its dim and field complete; the layout as drawn): the test reads its first and its
    resting frame, not the hold."""
    real = end_card.held_layout

    def held(*a, **k):
        text, lay, seconds, reading = real(*a, **k)
        return text, lay, 1.2, reading
    monkeypatch.setattr(end_card, "held_layout", held)
    monkeypatch.setattr(end_card, "dim_seconds", lambda *a, **k: 0.4)


def test_a_flat_last_frame_grounds_the_end_screen_on_the_last_scenes_photo(short_card):
    black = Image.new("RGB", (1920, 1080), (12, 12, 14))
    rng = np.random.default_rng(5)
    photo = Image.fromarray((rng.random((1080, 1920, 3)) * 200 + 30).astype("uint8"))
    assert end_card.flat_frame(black) and not end_card.flat_frame(photo)
    stats: dict = {}
    out = list(end_card.frames(black, "", stats, ground_photo=photo))
    assert stats["ground"] == {"flat_last": True, "ground": "last scene photo"}
    first, rest = (np.asarray(f, np.float32) for f in (out[0], out[-1]))
    assert float(np.abs(first - np.asarray(black, np.float32)).mean()) < 2.0    # it opens on the narration's last frame
    video = rest[100:900, 1300:1800]                                            # the video slot's side at rest
    assert float(video.std()) > 8.0                                             # a picture, not a flat field
    plain = list(end_card.frames(black, "", {}))[-1]
    assert float(np.asarray(plain, np.float32)[100:900, 1300:1800].std()) < 3.0


def test_a_last_frame_with_a_picture_keeps_it_whatever_photo_is_offered(short_card):
    rng = np.random.default_rng(6)
    last = Image.fromarray((rng.random((1080, 1920, 3)) * 200 + 30).astype("uint8"))
    stats: dict = {}
    a = list(end_card.frames(last, "", stats, ground_photo=Image.new("RGB", (1920, 1080), (250, 0, 0))))[-1]
    b = list(end_card.frames(last, "", {}))[-1]
    assert stats["ground"]["ground"] == "last frame"
    assert np.array_equal(np.asarray(a), np.asarray(b))


# ---------------------------------------------------------------- the Reel cover's record
def test_an_unreviewed_portrait_cover_is_judged_by_its_subject_region_and_says_so(tmp_path):
    from src import cover_design as cd

    class Lay:
        meta: dict = {}
        protected: list = []
    lay = Lay()
    lay.meta, lay.protected = {}, []
    src = Image.fromarray((np.random.default_rng(2).random((2000, 1500, 3)) * 200 + 20).astype("uint8"))
    cd._filled(src, None, cd.COVER_TYPE_TOP, lay)
    fit = lay.meta["photo_fit"]
    assert fit["subject_region"]["source"] == "central"
    assert [t["mode"] for t in fit.get("tried", [])]                   # the ladder judged it (no blanket refusal)


@pytest.mark.parametrize("u0, u1", [(0.0, 1.0), (0.2, 0.4), (0.45, 0.55)])
def test_the_prior_mean_is_a_mean(u0, u1):
    m = sr._prior_mean(sr.PRIOR_U, u0, u1)
    xs = np.linspace(u0, u1, 2001)
    ref = np.interp(xs, np.linspace(0, 1, 21), sr.PRIOR_U).mean()
    assert abs(m - ref) < 2e-3
