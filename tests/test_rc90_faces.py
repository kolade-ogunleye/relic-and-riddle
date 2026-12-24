"""rc90: only a living person a viewer could recognise in the delivered picture is blurred
(docs/reviews/rc90-faces-2026-12-24). The YuNet model is not in the repository and no real person's face is either:
stand-ins propose the boxes and say how much each looks like a face, and the pictures are drawn here."""
import json
from datetime import date

import cv2
import numpy as np
import pytest
from PIL import Image

from src import privacy
from src.lineage import record_derived, sidecar

STONE = (120, 128, 135)          # BGR
SKINS = {"light": (150, 175, 225), "brown": (75, 105, 160), "dark": (38, 48, 75)}
BOX = (560, 300, 80, 100)


@pytest.fixture
def local(monkeypatch, tmp_path):
    """Verification on this machine, blurring on, and a stand-in that proposes `boxes` (of the photo) with a score."""
    monkeypatch.setattr("src.config.FACE_VERIFY_CLOUD", False)
    monkeypatch.setattr("src.config.FACE_VERIFY_CLOUD_AMBIGUOUS", False)
    monkeypatch.setattr("src.config.FACE_PRIVACY_ENABLED", True)
    monkeypatch.setattr(privacy, "CACHE_DIR", tmp_path / "cache")


def _finds(monkeypatch, *boxes, score=0.9, likeness=1.0, width=1200):
    """The model proposes `boxes`, given on a photo `width` px wide, in whatever view it is shown."""
    like = likeness if isinstance(likeness, (list, tuple)) else [likeness] * len(boxes)

    def proposals(view):
        s = view.shape[1] / width
        return [(tuple(round(v * s) for v in b), score) for b in boxes]
    monkeypatch.setattr(privacy, "_proposals", proposals)
    monkeypatch.setattr(privacy, "_likeness", lambda view, found, apart: list(like[:len(found)]))


def _head(img, box, face, body, hair=(30, 34, 40), lips=True):
    """A head in `box` and shoulders under it; a living one has hair and lips of other colours than its skin."""
    x, y, w, h = box
    cv2.rectangle(img, (x - w // 2, y + int(1.15 * h)), (x + w + w // 2, y + 3 * h), body, -1)
    cv2.ellipse(img, (x + w // 2, y + h // 2), (w // 2, int(h * 0.62)), 0, 0, 360, face, -1)
    if hair:
        cv2.ellipse(img, (x + w // 2, y + h // 4), (w // 2, int(h * 0.38)), 0, 180, 360, hair, -1)
    for ex in (0.32, 0.68):
        cv2.circle(img, (x + int(ex * w), y + int(0.42 * h)), max(2, w // 14), tuple(int(c * 0.4) for c in face), -1)
    if lips:
        cv2.ellipse(img, (x + w // 2, y + int(0.75 * h)), (w // 5, h // 14), 0, 0, 360,
                    (int(face[0] * 0.7), int(face[1] * 0.6), face[2]), -1)


def _scene(*heads, ground=STONE, size=(800, 1200)):
    img = np.full((*size, 3), ground, np.uint8)
    cv2.rectangle(img, (0, 0), (size[1], size[0] // 5), (190, 150, 110), -1)   # a strip of sky: a colour photo
    for head in heads:
        _head(img, *head)
    grain = np.random.default_rng(3).integers(-4, 5, (*size, 1))
    return np.clip(cv2.GaussianBlur(img, (0, 0), 1.2).astype(int) + grain, 0, 255).astype(np.uint8)


def _visitor(skin="light", box=BOX):
    return box, SKINS[skin], (140, 60, 40)


def _carved(box=BOX, tone=1.15):
    shade = tuple(min(255, int(c * tone)) for c in STONE)
    return box, shade, STONE, None, False


# --- The delivered picture decides ---------------------------------------------------------------------------------

@pytest.mark.parametrize("skin", SKINS)
def test_a_living_face_is_blurred_whatever_its_skin(monkeypatch, local, skin):
    _finds(monkeypatch, BOX)
    assert privacy.detect_human_faces(_scene(_visitor(skin))) == [BOX]


def test_a_face_too_small_in_the_delivered_picture_is_left_alone(monkeypatch, local):
    # A photo 2,000 px high fills a Reel's 1,920 px: at the deepest zoom a box w px wide is 1.43 w wide there,
    # and YuNet's box is as little as 0.85 of a face: 17 px of box for a face of 20.
    img = np.full((2000, 3000, 3), STONE, np.uint8)
    for width, blurred in ((11, False), (13, True)):
        box = (1500, 1000, width, int(width * 1.25))
        _finds(monkeypatch, box, width=3000)
        monkeypatch.setattr(privacy, "_living_faces", lambda view, found: [b for b, _ in found])
        assert bool(privacy.detect_human_faces(img)) is blurred, width


def test_a_wide_video_shows_an_upright_photo_larger(monkeypatch, local):
    # 1,500 x 2,000 px: 0.96 of its size in a Reel, 1.28 in a 16:9 video.
    img = np.full((2000, 1500, 3), STONE, np.uint8)
    _finds(monkeypatch, (500, 500, 10, 13), width=1500)
    monkeypatch.setattr(privacy, "_living_faces", lambda view, found: [b for b, _ in found])
    assert privacy.detect_human_faces(img) == []
    assert len(privacy.detect_human_faces(img, frame=privacy.LANDSCAPE)) == 1


def test_the_deepest_zoom_is_the_videos_own():
    from src import parallax
    pushes = [zoom for name, (zoom, _, _) in parallax.PRESETS.items() if name != parallax.HOOK_PRESET]
    assert pytest.approx(parallax.REPEAT_ZOOM * (1 + max(pushes))) == privacy.DEEPEST_ZOOM
    assert privacy.DEEPEST_ZOOM > 1.25 * (1 + parallax.PRESETS[parallax.HOOK_PRESET][0])


def test_a_face_cut_by_the_photos_edge_needs_less(monkeypatch, local):
    img = _scene(_visitor(box=(560, 740, 80, 60)))
    for box, blurred in (((560, 740, 50, 60), True), ((560, 700, 50, 60), False)):
        _finds(monkeypatch, box, likeness=0.65)
        monkeypatch.setattr(privacy, "_found_again", lambda view, b: 0.0)
        monkeypatch.setattr(privacy, "_colour_apart", lambda view, b: (9.0, 9.0))
        assert bool(privacy.detect_human_faces(img)) is blurred


def test_a_second_look_finds_the_face_at_the_same_spot(monkeypatch, local):
    monkeypatch.setattr(privacy, "_get_yunet", lambda w, h: _Yunet())
    img, faces = _discs(n=6, r=50)
    x, y, w, h = faces[1]
    assert privacy._found_again(img, faces[1]) > 0.8 and privacy._found_again(img, (x, y + 400, w, h)) == 0.0


def test_a_wide_videos_copy_is_not_a_reels(local, tmp_path):
    photo = tmp_path / "p.png"
    cv2.imwrite(str(photo), _scene())
    assert privacy._cache_path(photo) == privacy._cache_path(photo, privacy.PORTRAIT)
    assert privacy._cache_path(photo) != privacy._cache_path(photo, privacy.LANDSCAPE)


def test_a_punch_in_is_judged_as_the_picture_it_becomes(monkeypatch, local, tmp_path):
    # The box is at most 14 px wide in a frame that shows the whole photo and is left alone; the crop shows it larger.
    from src import picture_coverage
    folder = tmp_path / "topic"
    folder.mkdir()
    photo = folder / "01_commons.png"
    small = (750, 450, 10, 13)
    picture = _scene((small, SKINS["light"], (140, 60, 40)), size=(2000, 3000))
    cv2.imwrite(str(photo), picture)
    monkeypatch.setattr(privacy, "_living_faces", lambda view, found: [b for b, _ in found])
    _finds(monkeypatch, small, width=3000)
    assert privacy.blur_human_faces(photo) == photo
    seen = []

    def in_the_crop(view):
        seen.append(view.shape)
        return [((view.shape[1] // 3, view.shape[0] // 3, 40, 50), 0.9)]
    monkeypatch.setattr(privacy, "_proposals", in_the_crop)
    with Image.open(photo) as im:
        out = picture_coverage._save_crop(photo, im.convert("RGB"), (0.2, 0.2, 0.3, 0.5), tmp_path / "run", {})
    made = json.loads(sidecar(out).read_text(encoding="utf-8"))
    assert seen and made["settings"]["faces"] == 1 and made["operation"] == picture_coverage.DETAIL_OPERATION
    crop = cv2.imread(str(out))
    assert crop.shape[:2] == (600, 300) and not np.array_equal(crop, picture[400:1000, 600:900])
    assert privacy.blurred_faces([out]) == {str(photo.resolve()): 1}


# --- Art, stone and print are left alone ----------------------------------------------------------------------------

def test_a_carved_head_has_the_colour_of_the_stone_around_it(monkeypatch, local):
    _finds(monkeypatch, BOX)
    assert privacy.detect_human_faces(_scene(_carved())) == []


def test_a_statue_against_the_sky_has_the_colour_of_its_own_body(monkeypatch, local):
    bronze = (60, 95, 120)
    _finds(monkeypatch, BOX)
    assert privacy.detect_human_faces(_scene((BOX, bronze, bronze, None, False), ground=(200, 160, 120))) == []


def _grey(img):
    """The scene in black and white, on a ground too dark for a page (_printed_letter)."""
    return cv2.cvtColor((cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) * 0.7).astype(np.uint8), cv2.COLOR_GRAY2BGR)


def _poster():
    """A face printed in dark ink on orange paper: every colour in it follows from its brightness."""
    img = np.full((800, 1200), 1.0, np.float32)
    x, y, w, h = BOX
    cv2.ellipse(img, (x + w // 2, y + h // 2), (w // 2, int(h * 0.6)), 0, 0, 360, 0.75, -1)
    cv2.ellipse(img, (x + w // 2, y + h // 4), (w // 2, int(h * 0.38)), 0, 180, 360, 0.2, -1)
    for ex in (0.32, 0.68):
        cv2.circle(img, (x + int(ex * w), y + int(0.42 * h)), 6, 0.2, -1)
    cv2.rectangle(img, (x - w // 2, y + int(1.15 * h)), (x + w + w // 2, y + 3 * h), 0.1, -1)
    out = cv2.GaussianBlur(img, (0, 0), 1.2)[:, :, None] * np.array((70, 140, 225), np.float32)
    out[:160] = (190, 150, 110)
    return out.astype(np.uint8)


def test_a_face_printed_in_one_ink_is_left_alone(monkeypatch, local):
    _finds(monkeypatch, BOX)
    assert privacy._one_ink(_poster(), BOX) and not privacy._one_ink(_scene(_visitor()), BOX)
    assert privacy.detect_human_faces(_poster()) == []


def test_a_texture_is_not_found_again(monkeypatch, local):
    img = _scene(_visitor("brown"))
    _finds(monkeypatch, BOX, likeness=0.2)
    assert privacy.detect_human_faces(img) == []
    _finds(monkeypatch, BOX, likeness=0.6)
    # A box of another colour than what is around it: a profile, which the small looks lose, is found again.
    for again, blurred in ((0.8, [BOX]), (0.5, [])):
        monkeypatch.setattr(privacy, "_found_again", lambda view, box, a=again: a)
        assert privacy.detect_human_faces(img) == blurred
    monkeypatch.setattr(privacy, "_found_again", lambda view, box: None)   # it could not look: blurred, not kept
    status = {}
    assert privacy.detect_human_faces(img, status=status) == [BOX] and status["complete"] is False
    monkeypatch.setattr(privacy, "_found_again", lambda view, box: 0.0)
    _finds(monkeypatch, BOX, score=0.5)      # a weak one alone is none
    assert privacy.detect_human_faces(img) == []


@pytest.mark.parametrize("width", [30, 58, 180])
def test_a_profile_of_any_size_gets_the_second_look(monkeypatch, local, width):
    # Review, 24 Dec 2026: profiles 38 and 58 px wide were missed: only boxes of 64 to 192 px were looked at again.
    box = (560, 200, width, int(width * 1.25))
    img = _scene(_visitor("brown", box))
    _finds(monkeypatch, box, likeness=0.45)
    monkeypatch.setattr(privacy, "_found_again", lambda view, b: 0.8)
    assert privacy.detect_human_faces(img) == [box]


def test_stone_beside_two_visitors_is_not_blurred(monkeypatch, local):
    # Review, 24 Dec 2026: two carved stones of a temple wall were blurred because two visitors stood beside them.
    people, stone = [(200, 300, 50, 62), (330, 300, 50, 62)], (460, 300, 56, 70)
    img = _scene(*(_visitor(box=b) for b in people), (stone, (100, 118, 150), STONE, None, False))
    _finds(monkeypatch, *people, stone, likeness=[1.0, 1.0, 0.65])
    monkeypatch.setattr(privacy, "_found_again", lambda view, b: 0.16)
    assert privacy.detect_human_faces(img) == people


def test_a_turret_against_the_sky_is_not_found_again(monkeypatch, local):
    img = _scene(_visitor())
    _finds(monkeypatch, BOX, likeness=0.8)
    for again, blurred in ((0.3, []), (0.5, [BOX])):
        monkeypatch.setattr(privacy, "_found_again", lambda view, b, a=again: a)
        assert privacy.detect_human_faces(img) == blurred


def test_a_half_hidden_face_beside_two_sure_ones_is_blurred(monkeypatch, local):
    boxes = [(200 + 130 * i, 300, 50, 62) for i in range(3)]
    monkeypatch.setattr(privacy, "_found_again", lambda view, b: 0.4)
    img = _scene(*(_visitor(box=b) for b in boxes))
    _finds(monkeypatch, *boxes, likeness=[1.0, 1.0, 0.6])
    assert privacy.detect_human_faces(img) == boxes
    _finds(monkeypatch, *boxes, likeness=[1.0, 0.6, 0.6])   # one is not company
    assert privacy.detect_human_faces(img) == boxes[:1]
    far = [boxes[0], boxes[1], (1100, 300, 12, 15)]          # nor is a box of another size
    _finds(monkeypatch, *far, likeness=[1.0, 1.0, 0.6])
    assert privacy.detect_human_faces(img) == boxes[:2]


def test_in_a_black_and_white_photo_colour_cannot_tell(monkeypatch, local):
    grey = _grey(_scene(_visitor()))
    _finds(monkeypatch, BOX)
    assert privacy.detect_human_faces(grey) == [BOX]
    _finds(monkeypatch, BOX, likeness=0.65)   # a face the small looks doubt is looked at again here too
    monkeypatch.setattr(privacy, "_found_again", lambda view, box: 0.9)
    assert privacy.detect_human_faces(grey) == [BOX]


# --- What the photo's own record says -------------------------------------------------------------------------------

def _recorded(tmp_path, picture=None, **record):
    folder = tmp_path / "topic"
    folder.mkdir(exist_ok=True)
    photo = folder / "01_commons.png"
    if picture is not None:
        cv2.imwrite(str(photo), picture)
    (folder / "credits.json").write_text(json.dumps({"images": [{"file": photo.name, **record}]}), encoding="utf-8")
    return photo


@pytest.mark.parametrize("record", [
    {"title": "File:Aswan, the unfinished statue.jpg"}, {"title": "File:At the relief wall.jpg"},
    {"title": "File:My friend wearing a mask.jpg"}, {"title": "Statue of a king with visitors"},
    {"title": "Photo: a man with some manuscripts at a gate", "year": 1965},
    {"title": "Inner court", "categories": ["Reliefs of dancers in Asia"]},
    {"title": "Inner court", "description": "A temple known for its reliefs and statues"},
    {"title": "Harbour at dawn"},
])
def test_a_word_in_the_record_never_hides_a_visitor(monkeypatch, local, tmp_path, record):
    # Review, 24 Dec 2026: three real photos of people under the first three titles went out unblurred.
    photo = _recorded(tmp_path, _scene(_visitor()), **{"year": 2010, **record})
    _finds(monkeypatch, BOX)
    assert privacy.blur_human_faces(photo) != photo


def test_an_archival_photo_is_left_alone_and_a_later_one_is_not(monkeypatch, local, tmp_path):
    colour = _scene(_visitor())
    grey = _grey(colour)
    _finds(monkeypatch, BOX)
    edge = date.today().year - privacy.ARCHIVAL_YEARS

    def blurred(picture, **record):
        photo = _recorded(tmp_path, picture, **{"title": "A street", **record})
        return privacy.blur_human_faces(photo) != photo
    assert not blurred(grey, year=edge) and blurred(grey, year=edge + 1)
    sepia = np.clip(grey[:, :, :1] * np.array((0.6, 0.85, 1.0)), 0, 255).astype(np.uint8)
    assert not blurred(sepia, year=edge)
    assert blurred(colour, year=edge)                      # a colour photo filed under the year of what it shows
    assert not blurred(grey, license="Public domain")      # undated, black and white, in the public domain
    assert blurred(colour, license="Public domain")        # undated in colour: people may be living
    for later in ({"title": "A street in 1987"}, {"categories": ["1987 in Asia"]}):
        assert blurred(grey, license="Public domain", **later)
    assert not blurred(grey, license="Public domain", categories=["1901 in Asia"])
    assert blurred(grey, license="CC BY 4.0") and blurred(grey, year=2007, license="Public domain")


def test_a_photo_that_mentions_an_artwork_is_checked_and_an_artwork_is_not(tmp_path):
    def artwork(**record):
        return privacy.is_artwork(_recorded(tmp_path, **record))
    # The production photo: a man with some manuscripts, 1965, his face 74 px wide, went out unblurred.
    assert not artwork(title="Photo A man with some manuscripts at the entrance of a mosque", year=1965,
                       categories=["Mosques", "Black and white photographs of Mauritania"])
    assert not artwork(title="A view of the gallery", description="Under the great dome, illuminated", year=2011,
                       categories=["Taken with Sony DSC-W320", "Illuminated buildings"])
    assert artwork(title="A page from the manuscript", categories=["PD-Art (PD-old-auto-expired)"])
    assert artwork(title="Photo of a manuscript page", year=2007, categories=["PD-Art (PD-old-100)"])
    assert artwork(title="Archimedes directing the defences, photo", description="oil painting", year=1895,
                   categories=["1895 paintings"])
    assert artwork(title="File:Mosaic in the Amber Room.jpg", year=2012, categories=["Photos from Panoramio"])
    assert artwork(title="A mosaic", year=1500, categories=["Taken with a camera"])
    assert artwork(title="The Pantheon", description="1553, Engraving, Drawings and Prints")   # no date, no photo


# --- The detector ---------------------------------------------------------------------------------------------------

class _Yunet:
    """Finds every reddish disc of 6 px or more; scores 0.9."""

    def setInputSize(self, size):
        pass

    def detect(self, img):
        f = img.astype(np.float32)
        mask = ((f[:, :, 2] > 1.3 * f[:, :, 0]) & (f[:, :, 2] > 20)).astype(np.uint8)
        _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        rows = [[*s[:4], *[0.0] * 10, 0.9] for s in stats[1:] if s[2] >= 6]
        return 1, np.array(rows, np.float32) if rows else None


def _discs(n=30, r=20):
    img = np.full((1200, 1200, 3), STONE, np.uint8)
    at = [(100 + 170 * (i % 6), 100 + 170 * (i // 6)) for i in range(n)]
    for x, y in at:
        cv2.circle(img, (x, y), r, (120, 150, 215), -1)
    return img, [(x - r, y - r, 2 * r + 1, 2 * r + 1) for x, y in at]


def test_a_face_found_in_several_looks_is_proposed_once(monkeypatch, local):
    monkeypatch.setattr(privacy, "_get_yunet", lambda w, h: _Yunet())
    img, boxes = _discs()
    found = [b for b, _ in privacy._proposals(img)]
    assert len(found) == len(boxes) and all(any(privacy._same_face(f, b) for f in found) for b in boxes)


def test_the_likeness_of_each_box_is_its_own(monkeypatch, local):
    # The looks at many boxes share sheets: each score must come back to its own box, also at the photo's edge.
    monkeypatch.setattr(privacy, "_get_yunet", lambda w, h: _Yunet())
    img, faces = _discs()
    empty = [(x + 85, y + 85, w, h) for x, y, w, h in faces]
    boxes = [b for pair in zip(faces, empty, strict=True) for b in pair]
    likeness = privacy._likeness(img, boxes, [0.0] * len(boxes))
    assert min(likeness[0::2]) > 0.8 and max(likeness[1::2]) < 0.1


def test_a_box_of_infinite_size_names_no_place_and_never_ends_the_check(monkeypatch, local):
    """CI, 24 Dec 2026: on a flat or very small picture YuNet answered a box of infinite size, and int() of it would
    have ended the render. The row is left out; the faces beside it are still proposed."""
    class Odd(_Yunet):
        def detect(self, img):
            n, rows = super().detect(img)
            bad = np.zeros((3, 15), np.float32)
            bad[0, :4], bad[1, :4], bad[2, :4] = (-np.inf, -5.7e20, np.inf, 0.0), (np.nan, 10, 40, 40), (20, 20, 40, 40)
            bad[:, -1] = (1.0, 0.99, np.nan)
            return n, bad if rows is None else np.vstack([bad, rows])
    monkeypatch.setattr(privacy, "_get_yunet", lambda w, h: Odd())
    img, boxes = _discs()
    assert len(privacy._proposals(img)) == len(boxes)
    assert privacy.detect_human_faces(np.full((64, 64, 3), 120, np.uint8)) == []


def test_when_the_closer_looks_cannot_run_the_sure_boxes_are_blurred_and_not_cached(monkeypatch, local):
    img = _scene(_carved())
    _finds(monkeypatch, BOX)
    monkeypatch.setattr(privacy, "_likeness", lambda *a: None)
    status = {}
    assert privacy.detect_human_faces(img, status=status) == [BOX] and status["complete"] is False


# --- How many faces are blurred ---------------------------------------------------------------------------------------

def test_the_blurred_faces_of_a_picture_are_read_from_what_it_was_made_of(monkeypatch, local, tmp_path):
    photo = _recorded(tmp_path, _scene(_visitor()), title="A street")
    plain = tmp_path / "topic" / "02_commons.png"
    cv2.imwrite(str(plain), _scene())
    _finds(monkeypatch, BOX)
    copy = privacy.anonymize_media(photo)
    assert json.loads(sidecar(copy).read_text(encoding="utf-8"))["settings"] == {"faces": 1}
    assert privacy.anonymize_media(photo) == copy                        # from the cache, with its record
    clip = tmp_path / "scene_01.mp4"
    clip.write_bytes(b"clip")
    record_derived(clip, [copy], "parallax", {"preset": "push"})
    counts = privacy.blurred_faces([clip, copy, plain, tmp_path / "graphic.mp4"])
    assert counts[str(photo.resolve())] == 1 and sum(counts.values()) == 1   # the clip and its still are one picture


def test_a_copy_that_lost_its_record_is_made_again(monkeypatch, local, tmp_path):
    photo = _recorded(tmp_path, _scene(_visitor()), title="A street")
    _finds(monkeypatch, BOX)
    copy = privacy.anonymize_media(photo)
    sidecar(copy).unlink()   # a stop between the copy and its record
    assert privacy.anonymize_media(photo) == copy and sidecar(copy).is_file()


def test_the_then_and_now_graphic_blurs_its_photos_too(monkeypatch, local, tmp_path):
    from src import then_now
    photo = _recorded(tmp_path, _scene(_visitor()), title="A street", year=2019)
    whole = np.asarray(then_now._load_clean(photo).convert("RGB"))
    _finds(monkeypatch, BOX)
    blurred = np.asarray(then_now._load_clean(photo).convert("RGB"))
    assert whole.shape == blurred.shape and not np.array_equal(whole, blurred)
    assert then_now.blurred_in[str(photo)] == 1
