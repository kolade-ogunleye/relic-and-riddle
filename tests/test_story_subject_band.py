"""The Story's recorded crop and its rendered pixels must both keep the region centre."""
import pytest
from PIL import Image, ImageDraw

from src import multi_format as mf
from src import subject_region as sr
from tests.test_layout_c8_r3 import SLIDE, _photo


@pytest.mark.parametrize("frame,reviewed", [(0, None), (1, (0.84, 0.24, 0.94, 0.34))])
def test_cover_scale_band_draws_the_region_centre(tmp_path, trusted_subject, frame, reviewed):
    # The hook's centre used to sit above the band. This reveal's reviewed box sits
    # wholly outside the original portrait crop, which used to count as clearing the text.
    photo = _photo(tmp_path)
    region = reviewed or sr.CENTRAL
    if reviewed:
        trusted_subject(box=reviewed)
    cx, cy = (region[0] + region[2]) / 2, (region[1] + region[3]) / 2
    with Image.open(photo) as source:
        marked = source.convert("RGB")
    w, h = marked.size
    ImageDraw.Draw(marked).rectangle((cx * w - 12, cy * h - 12, cx * w + 12, cy * h + 12), fill="magenta")
    marked.save(photo, quality=98)

    frame_image, layout = mf.MultiFormatGenerator()._render_story_frame(photo, SLIDE, frame, 2, {})
    record = layout.meta["layout_record"]
    assert record["subject_source"] == ("reviewed" if reviewed else "central")
    x0, y0, x1, y1 = record["photo"]["out_box"]
    u0, v0, u1, v1 = record["photo"]["crop"]
    assert mf.STORY_BAR_TOP <= y0 < y1 <= mf.VIDEO_HEIGHT - mf.STORY_BAR_FOOT
    assert u0 < cx < u1 and v0 < cy < v1
    # Equal scale on both axes, and still the original full-frame cover scale.
    scale = max(mf.VIDEO_WIDTH / w, mf.VIDEO_HEIGHT / h)
    assert (x1 - x0) / ((u1 - u0) * w) == pytest.approx(scale, rel=0.001)
    assert (y1 - y0) / ((v1 - v0) * h) == pytest.approx(scale, rel=0.001)
    assert min(u1, region[2]) - max(u0, region[0]) == pytest.approx(min(u1 - u0, region[2] - region[0]))
    assert min(v1, region[3]) - max(v0, region[1]) == pytest.approx(min(v1 - v0, region[3] - region[1]))
    x = round(x0 + (cx - u0) / (u1 - u0) * (x1 - x0))
    y = round(y0 + (cy - v0) / (v1 - v0) * (y1 - y0))
    r, g, b = frame_image.getpixel((x, y))
    assert r > 220 and b > 220 and g < 35


def test_designated_whole_story_photo_keeps_its_edges_and_native_size(tmp_path):
    from src.image_presentation import designate
    photo = tmp_path / "object.png"
    source = Image.new("RGBA", (280, 180), (120, 110, 90, 255))
    ImageDraw.Draw(source).rectangle((0, 0, 20, 20), fill=(0, 255, 0, 0))
    source.save(photo)
    designate(photo, "Show the entire object")
    frame, layout = mf.MultiFormatGenerator()._render_story_frame(photo, SLIDE, 0, 2, {})
    pic = layout.meta["layout_record"]["photo"]
    x0, y0, x1, y1 = pic["out_box"]
    assert (x1 - x0, y1 - y0) == (280, 180)
    assert pic["crop"] == [0, 0, 1, 1]
    assert mf.STORY_BAR_TOP <= y0 < y1 <= mf.VIDEO_HEIGHT - mf.STORY_BAR_FOOT
    assert frame.getpixel((int(x0 + 10), int(y0 + 10))) == (0, 0, 0)
    assert frame.getpixel((int(x0 + 30), int(y0 + 10))) == (120, 110, 90)


@pytest.mark.parametrize("tight", [False, True])
def test_story_title_punctuation_keeps_the_gap_and_delivered_contrast(tmp_path, tight):
    from src import brand
    slide = {"kicker": "MASSIVE SCALE", "line1": "OVER 1,000 TONS", "line2": "STILL ANCHORED",
             "body": "Calculations place its finished weight at up to 1,168 tonnes, still anchored to bedrock."}
    im, lay = mf.MultiFormatGenerator()._render_story_frame(_photo(tmp_path), slide, 1, 2, {}, tight=tight,
                                                            title_px=124)
    assert lay.meta["title_px"] == 124
    for name, field in (("title_1", "line1"), ("title_2", "line2")):
        plates = lay.plates[name]
        assert len({p.xy[1] for p in plates}) == 1
        assert " ".join(p.text for p in plates) == slide[field]
    path = tmp_path / "story.jpg"
    im.save(path, quality=95)
    mf._delivered_contrast(lay, path)
    title, payoff = [next(e for e in lay.elements if e["name"] == name) for name in ("title_1", "title_2")]
    assert payoff["box"][1] - title["box"][3] >= 10  # room for the contrast ring surrounding the comma
    assert min(e[k] for e in (title, payoff) for k in ("contrast", "contrast_platform")) >= brand.TEXT_CONTRAST
    assert not lay.problems()


def test_story_tries_the_legal_three_line_setting_on_its_wide_column(tmp_path):
    from src import brand
    from tests.test_heading_r7 import _second
    slide = {"kicker": "SUBTERRANEAN ODESSA", "line1": "A HIDDEN LABYRINTH", "line2": "CARVED UNDERGROUND",
             "body": "Beneath Odesa lies an extensive and complicated labyrinth of subterranean tunnels."}
    with brand.use(_second(), validate=False):
        _, lay = mf.MultiFormatGenerator()._render_story_frame(_photo(tmp_path), slide, 0, 2, {})
    assert lay.meta["title_measure"] == 912
    assert lay.meta["title_px"] >= mf.GATES["heading.story_floor"]
    assert len({p.xy[1] for p in lay.plates["title_1"]}) == 1
    assert len({p.xy[1] for p in lay.plates["title_2"]}) == 2
    assert " ".join(p.text for p in lay.plates["title_2"]) == "CARVED UNDERGROUND"
    assert not lay.problems()


def _subject(crop, rbox=(0.3, 0.3, 0.7, 0.7)):
    rec = {"box": list(rbox), "source": "central", "confidence": 0.0}
    return sr.Subject(rec, (0, 0, mf.VIDEO_WIDTH, mf.VIDEO_HEIGHT), crop, rbox)


def test_centering_keeps_the_photo_checks_x_window_when_it_shows_the_centre():
    # Review S2-1: the deck window or the photo-fitness move set x (off a matte or a foreign object); the band is
    # full width, so only y moves to the region's centre.
    full = _subject((0.117, 0.0, 0.961, 1.0))
    band = full.centered_in((0, 970, mf.VIDEO_WIDTH, 1580))
    assert band.crop[0] == pytest.approx(0.117) and band.crop[2] == pytest.approx(0.961)
    assert band.crop[1] < 0.5 < band.crop[3]


def test_centering_moves_x_only_when_the_window_leaves_out_the_centre():
    full = _subject((0.0, 0.0, 0.4, 1.0), rbox=(0.6, 0.4, 0.9, 0.6))
    band = full.centered_in((0, 970, mf.VIDEO_WIDTH, 1580))
    assert band.crop[0] < 0.75 < band.crop[2]


def test_centering_stays_inside_the_fitters_moved_crop():
    # A moved photo-fitness crop (clean content y 0.2-0.9) bounds the band's window even when the region's centre
    # would pull it outside: a matte or a foreign object never comes back into the band.
    moved = (0.1, 0.2, 0.9, 0.9)
    full = _subject(moved, rbox=(0.3, 0.05, 0.7, 0.25))
    band = full.centered_in((0, 970, mf.VIDEO_WIDTH, 1580), bounds=moved)
    assert band.crop[1] >= 0.2 - 1e-9 and band.crop[3] <= 0.9 + 1e-9
    assert band.crop[0] == pytest.approx(0.1) and band.crop[2] == pytest.approx(0.9)
    unbounded = full.centered_in((0, 970, mf.VIDEO_WIDTH, 1580))
    assert unbounded.crop[1] < 0.2   # without the bound the window would leave the clean content


def test_the_zone_plan_passes_a_moved_fits_crop_as_the_bands_bounds(tmp_path):
    # Re-review of FZ-STORY (S3-1): the plan must hand the photo-fitness crop to every band construction; a test of
    # centered_in alone passes even when story_zone_plan drops it.
    photo = _photo(tmp_path)                                   # 2000 x 1200, central region (centre x 0.5)
    box = (1100, 0, 1775, 1200)                                # a moved 9:16 fit crop that leaves the centre out
    window = {"fit": {"moved": True, "box": list(box)}, "centering": [0.5, 0.5]}
    plan = mf.story_zone_plan(photo, window, (64, 300, 1000, 700), (64, 400), 0, None, 720)
    assert plan["mode"] == "zoned"
    u0, v0, u1, v1 = plan["subject"].crop
    assert box[0] / 2000 - 1e-6 <= u0 < u1 <= box[2] / 2000 + 1e-6
    assert 0.0 <= v0 < v1 <= 1.0
