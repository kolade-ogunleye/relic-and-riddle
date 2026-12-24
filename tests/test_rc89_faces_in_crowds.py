"""rc89: every face of a crowd is proposed, small and dim ones too, and a closer look decides which are faces
(docs/reviews/rc89-privacy-2026-12-23). The YuNet model is not in the repository and no real person's face is either,
so stand-ins play the model: they find a coloured disc where the model finds a face, with the limits measured on it."""
import json

import cv2
import numpy as np
import pytest

from src import privacy

SKIN = (120, 150, 215)
STONE = (95, 100, 105)


def _discs(img):
    """(x, y, w, h) of every skin-coloured disc, whatever its brightness."""
    f = img.astype(np.float32)
    mask = ((f[:, :, 2] > 1.3 * f[:, :, 0]) & (f[:, :, 2] > 20)).astype(np.uint8)
    _, _, stats, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)))
    return [tuple(int(v) for v in s[:4]) for s in stats[1:] if s[4] >= 12]


class _Yunet:
    """Finds each disc three times (as YuNet does before it merges boxes), at most `top_k` boxes before the merge and
    none under `floor`; the score is `score(img, box)`."""

    def __init__(self, floor=0.0, top_k=10 ** 6, score=lambda img, box: 0.9):
        self.floor, self.top_k, self.score, self.seen = floor, top_k, score, []

    def setInputSize(self, size):
        pass

    def detect(self, img):
        self.seen.append(img.shape[:2])
        found = [(b, self.score(img, b)) for b in _discs(img)]
        boxes = sorted((f for f in found for _ in range(3)), key=lambda f: -f[1])[:self.top_k]
        merged = {b: s for b, s in boxes if s >= self.floor}
        return 1, np.array([[*b, *[0.0] * 10, s] for b, s in merged.items()], np.float32) if merged else None


def _brightness(img, box):
    """0.9 in full light, falling with the light: as measured, a face in a 35 % copy scores about a third less."""
    x, y, w, h = box
    return 0.9 * min(1.0, float(img[y:y + h, x:x + w].max()) / 200.0)


def _crowd(n=40, r=9, size=1200, ground=STONE):
    img = np.full((size, size, 3), ground, np.uint8)
    at = [(80 + 110 * (i % 10), 80 + 110 * (i // 10)) for i in range(n)]
    for x, y in at:
        cv2.circle(img, (x, y), r, SKIN, -1)
    img[-140:, -140:] = 255   # something white in the light, as nearly every photo has
    return img, at


@pytest.fixture
def local(monkeypatch, tmp_path):
    monkeypatch.setattr("src.config.FACE_VERIFY_CLOUD", False)
    monkeypatch.setattr("src.config.FACE_VERIFY_CLOUD_AMBIGUOUS", False)
    monkeypatch.setattr(privacy, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(privacy, "_DETECTORS", type("Fresh", (), {})())   # no detector made by another test
    model = tmp_path / "yunet.onnx"
    model.write_bytes(b"stand-in")
    monkeypatch.setattr(privacy, "MODEL_PATH", model)


def _model(monkeypatch, score=lambda img, box: 0.9):
    """Every YuNet the module makes is a stand-in that keeps the limits it was made with."""
    made = []

    def create(_path, _config, _size, score_threshold, nms_threshold, top_k):
        made.append(_Yunet(score_threshold, top_k, score))
        return made[-1]
    monkeypatch.setattr(privacy.cv2.FaceDetectorYN, "create", create)
    return made


def _holds(box, point):
    x, y, w, h = box
    return x <= point[0] <= x + w and y <= point[1] <= y + h


def test_every_face_of_a_crowd_is_found(monkeypatch, local):
    # rc88 let YuNet keep 50 boxes before it merges them, three or so a face: 12 of the 42 faces it finds in a real
    # crowd (Aswan) were left.
    _model(monkeypatch)
    img, at = _crowd(40)
    faces = privacy.detect_human_faces(img)
    assert sum(any(_holds(f, p) for f in faces) for p in at) == 40
    assert len(faces) == 40


@pytest.mark.parametrize("light", [0.8, 0.65, 0.5, 0.35])
def test_a_dark_copy_of_a_photo_loses_no_face(monkeypatch, local, light):
    _model(monkeypatch, _brightness)
    img, at = _crowd(12)
    faces = privacy.detect_human_faces(cv2.convertScaleAbs(img, alpha=light))
    assert sum(any(_holds(f, p) for f in faces) for p in at) == 12


def test_a_face_in_the_shade_of_a_bright_photo_is_found(monkeypatch, local):
    def score(img, box):   # not proposed at all in the shade (under the floor); found when the light is evened
        x, y, w, h = box
        return 0.9 if img[y:y + h, x:x + w].max() > 120 else 0.1
    _model(monkeypatch, score)
    img, at = _crowd(4)
    shade = img[200:1000, 200:1000]
    cv2.circle(shade, (400, 400), 12, SKIN, -1)
    shade[:] = cv2.convertScaleAbs(shade, alpha=0.3)
    monkeypatch.setattr(privacy, "_likeness", lambda im, boxes: [1.0] * len(boxes))
    assert any(_holds(f, (600, 600)) for f in privacy.detect_human_faces(img))


def test_a_head_beside_another_is_found_when_the_crowd_is_looked_over_again(monkeypatch, local):
    def score(img, box):   # at the first pass's scale the smaller head is missed
        return 0.9 if box[2] >= 15 else 0.0
    _model(monkeypatch, score)
    img, _ = _crowd(1)
    cv2.circle(img, (120, 80), 5, SKIN, -1)
    monkeypatch.setattr(privacy, "_likeness", lambda im, boxes: [1.0] * len(boxes))
    assert any(_holds(f, (120, 80)) and f[2] < 15 for f in privacy.detect_human_faces(img))


def test_a_portrait_that_fills_the_photo_is_found(monkeypatch, local):
    # A 1,781 px face in a 26 megapixel portrait: YuNet finds none at full or half size, and scores it 0.94 small.
    _model(monkeypatch, lambda img, box: 0.94 if box[2] <= 300 else 0.0)
    img = np.full((4000, 3000, 3), STONE, np.uint8)
    cv2.circle(img, (1500, 1800), 800, SKIN, -1)
    faces = privacy.detect_human_faces(img)
    assert len(faces) == 1 and _holds(faces[0], (1500, 1800)) and faces[0][2] > 1400


def test_no_tile_is_looked_over_again_where_no_face_was_found(monkeypatch, local):
    made = _model(monkeypatch)
    assert privacy._crowd_pass(np.full((3000, 3000, 3), 90, np.uint8), []) == []
    assert privacy._crowd_pass(np.full((3000, 3000, 3), 90, np.uint8), [(500, 500, 200, 240)]) == []   # not a crowd's
    assert made == []


@pytest.mark.parametrize("over, blurred", [(0.0, True), (-0.01, False), (None, True)])
def test_a_first_pass_box_nothing_like_a_face_is_not_blurred(monkeypatch, local, over, blurred):
    likeness = None if over is None else [privacy.LIKENESS_NONE + over]   # None: it could not look, so blurred
    monkeypatch.setattr(privacy, "_likeness", lambda img, boxes: likeness)
    img = np.full((900, 900, 3), 90, np.uint8)
    assert privacy._local_verdict(img, (400, 400, 20, 24), 0.8) is blurred


def test_a_wide_box_found_again_for_sure_is_blurred_whatever_the_small_looks_say(monkeypatch, local):
    monkeypatch.setattr(privacy, "_likeness", lambda img, boxes: [0.0])
    img, box = np.full((900, 900, 3), 90, np.uint8), (400, 400, 80, 95)
    for again, blurred in ((privacy.REFIND_SURE_SCORE, True), (privacy.REFIND_SURE_SCORE - 0.01, False)):
        monkeypatch.setattr(privacy, "_found_again", lambda im, b, score=again: score)
        assert privacy._local_verdict(img, box, 0.8) is blurred


def _further(monkeypatch, *found):
    """The further passes propose each (box, score, likeness)."""
    like = {box: value for box, _, value in found}
    monkeypatch.setattr(privacy, "_further_passes", lambda img: [(box, score) for box, score, _ in found])
    monkeypatch.setattr(privacy, "_whole_pass", lambda img: [])
    monkeypatch.setattr(privacy, "_crowd_pass", lambda img, faces: [])
    monkeypatch.setattr(privacy, "_likeness", lambda img, boxes: [like[b] for b in boxes])
    monkeypatch.setattr(privacy, "_found_again", lambda img, box: 1.0)
    faces, ran = privacy._further_faces(np.full((2000, 2000, 3), 90, np.uint8), [], [], False)
    assert ran
    return faces


SURE, BESIDE, FAR = (500, 500, 20, 24), (700, 520, 18, 22), (1700, 1700, 18, 22)


def test_a_doubtful_box_is_a_face_only_beside_a_sure_one(monkeypatch, local):
    doubt = privacy.LIKENESS_NEAR
    assert _further(monkeypatch, (SURE, 0.6, privacy.LIKENESS_SURE), (BESIDE, 0.3, doubt),
                    (FAR, 0.3, doubt)) == [SURE, BESIDE]
    # Without a sure face nothing doubtful is blurred: masonry, foliage and gilding give many such boxes, no sure one.
    assert _further(monkeypatch, (BESIDE, 0.3, doubt), (FAR, 0.7, doubt)) == []
    # Beside a sure face, a box YuNet scored as a face needs less; one of another size is not one of its company.
    scored = privacy.LIKENESS_NEAR_SCORED
    assert _further(monkeypatch, (SURE, 0.6, 0.9), (BESIDE, privacy.LOCAL_MIN_SCORE, scored)) == [SURE, BESIDE]
    assert _further(monkeypatch, (SURE, 0.6, 0.9), (BESIDE, 0.3, scored)) == [SURE]
    assert _further(monkeypatch, (SURE, 0.6, 0.9), ((600, 500, 60, 70), 0.3, doubt)) == [SURE]


def test_a_face_the_first_pass_gave_is_not_given_twice(monkeypatch, local):
    _further(monkeypatch, (SURE, 0.6, 0.9))
    assert privacy._further_faces(np.full((2000, 2000, 3), 90, np.uint8), [(498, 499, 22, 27)], [], False) == ([], True)


def test_a_further_pass_that_fails_leaves_the_answer_incomplete(monkeypatch, local):
    # The first pass's faces are blurred for this run, and the photo is checked again next time (not cached).
    made = _model(monkeypatch)
    img, _ = _crowd(3)
    assert len(privacy.detect_human_faces(img, status=(status := {}))) == 3 and status["complete"] is True
    broken = made[-1]
    monkeypatch.setattr(broken, "detect", lambda im: (_ for _ in ()).throw(cv2.error("broken")))
    monkeypatch.setattr(privacy, "_likeness", lambda im, boxes: [1.0] * len(boxes))
    assert broken.floor < 0.1   # the low-floor detector of the further passes, not the first pass's
    assert len(privacy.detect_human_faces(img, status=status)) == 3 and status["complete"] is False


def test_the_likeness_of_each_box_is_its_own(monkeypatch, local):
    # The looks at many boxes share sheets: each score must come back to its own box, also at the photo's edge.
    _model(monkeypatch)
    img, at = _crowd(30)
    cv2.circle(img, (1196, 600), 9, SKIN, -1)
    faces = [(x - 9, y - 9, 19, 19) for x, y in at] + [(1187, 591, 13, 19)]
    empty = [(x - 9 + 55, y - 9 + 55, 19, 19) for x, y in at]
    boxes = [b for pair in zip(faces, empty, strict=False) for b in pair] + faces[len(empty):]
    likeness = privacy._likeness(img, boxes)
    assert len(likeness) == len(boxes) == 61
    assert min(likeness[0:60:2]) > 0.9 and likeness[60] > 0.9
    assert max(likeness[1:60:2]) < 0.1


def test_a_head_the_colour_of_the_stone_around_it_is_less_like_a_face():
    carved = np.full((400, 400, 3), STONE, np.uint8)
    cv2.circle(carved, (200, 200), 15, tuple(int(c * 1.4) for c in STONE), -1)   # lighter, the same hue
    visitor = np.full((400, 400, 3), STONE, np.uint8)
    cv2.circle(visitor, (200, 200), 15, SKIN, -1)
    box = (185, 185, 30, 30)
    assert privacy._colour_apart(carved, box) < 2.0
    assert privacy._colour_apart(visitor, box) > privacy.LIKENESS_MAX_AB


def test_a_wide_face_whose_second_look_cannot_run_is_kept_and_the_answer_is_incomplete(monkeypatch, local):
    # It was dropped, and the photo recorded as having no face for good.
    wide = (500, 500, 90, 108)
    monkeypatch.setattr(privacy, "_further_passes", lambda img: [(wide, 0.9)])
    monkeypatch.setattr(privacy, "_whole_pass", lambda img: [])
    monkeypatch.setattr(privacy, "_crowd_pass", lambda img, faces: [])
    monkeypatch.setattr(privacy, "_likeness", lambda img, boxes: [1.0] * len(boxes))
    monkeypatch.setattr(privacy, "_found_again", lambda img, box: None)
    img = np.full((2000, 2000, 3), 90, np.uint8)
    assert privacy._further_faces(img, [], [], False) == ([wide], False)


# --- Statues, reliefs and paintings (fix round 1): the further passes gave the terracotta army 194 boxes for rc88's 56.

CARVED = tuple(int(c * 1.4) for c in STONE)   # lighter than the stone around it, the same hue


def _gallery(*heads):
    """A coloured photo with a head of each colour at each place; and the heads' boxes."""
    img = np.full((2000, 2000, 3), STONE, np.uint8)
    img[1500:] = (60, 120, 60)   # a lawn: the photo has colour
    for x, y, colour in heads:
        cv2.circle(img, (x, y), 15, colour, -1)
    return img, [(x - 15, y - 15, 30, 30) for x, y, _ in heads]


ROW = [(200 + 90 * k, 400, CARVED) for k in range(6)]        # a row of warriors
VISITORS = [(200 + 90 * k, 1300, SKIN) for k in range(4)]    # people behind the barrier


def _likes(monkeypatch, value):
    monkeypatch.setattr(privacy, "_likeness", lambda img, boxes: [value] * len(boxes))


def test_a_row_of_carved_heads_gets_no_further_box_and_the_visitors_near_it_do(monkeypatch):
    _likes(monkeypatch, 0.95)
    img, boxes = _gallery(*ROW, *VISITORS)
    assert privacy._living_among_art(img, [], boxes) == boxes[len(ROW):]
    # One head painted red among the warriors is judged with them; the first pass's boxes count as neighbours.
    img, boxes = _gallery(*ROW[:-1], (*ROW[-1][:2], SKIN))
    assert privacy._living_among_art(img, boxes[:-1], boxes[-1:]) == []


def test_a_lone_visitor_beside_a_statue_is_blurred_and_a_lone_carved_head_is_not(monkeypatch):
    _likes(monkeypatch, privacy.LIKENESS_SURE)
    img, boxes = _gallery((400, 400, CARVED), (1300, 1300, SKIN))
    assert privacy._living_among_art(img, [], boxes) == boxes[1:]


def test_in_a_monochrome_photo_colour_cannot_tell_and_every_face_is_kept(monkeypatch):
    _likes(monkeypatch, 0.6)
    img, boxes = _gallery(*ROW)
    grey = cv2.cvtColor(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    assert privacy._living_among_art(grey, [], boxes) == boxes


def test_only_a_photo_whose_record_names_art_is_judged_so(monkeypatch, local):
    img, boxes = _gallery(*ROW)
    monkeypatch.setattr(privacy, "_further_passes", lambda im: [(b, 0.9) for b in boxes])
    monkeypatch.setattr(privacy, "_whole_pass", lambda im: [])
    monkeypatch.setattr(privacy, "_crowd_pass", lambda im, faces: [])
    _likes(monkeypatch, 1.0)
    assert privacy._further_faces(img, [], [], False) == (boxes, True)
    assert privacy._further_faces(img, [], [], True) == ([], True)


def _recorded(tmp_path, **record):
    folder = tmp_path / "topic"
    folder.mkdir(exist_ok=True)
    (folder / "credits.json").write_text(json.dumps({"images": [{"file": "01_commons.jpg", **record}]}),
                                         encoding="utf-8")
    return folder / "01_commons.jpg"


def test_the_record_words_that_name_statues(tmp_path):
    for title in ("Terracotta Army, View of Pit 1", "Terracotta warriors", "Bas-relief of a ship", "A Roman coin"):
        assert privacy.looks_like_art(_recorded(tmp_path, title=title)), title
    assert not privacy.looks_like_art(_recorded(tmp_path, title="Harbour at dawn", categories=["Harbours"]))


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
    assert artwork(title="Photo of the open book, a miniature", year=2015,
                   categories=["15th-century illuminated manuscripts"])
    assert artwork(title="File:Mosaic in the Amber Room.jpg", year=2012, categories=["Photos from Panoramio"])
    assert artwork(title="A mosaic", year=1500, categories=["Taken with a camera"])
    assert artwork(title="The Pantheon", description="1553, Engraving, Drawings and Prints")   # no date, no photo


def test_a_box_of_infinite_size_names_no_place_and_never_ends_the_check(monkeypatch, local):
    """CI, 24 Dec 2026: on a flat or very small picture YuNet answered a box of infinite size, and int() of it would
    have ended the render. The row is left out on every pass; the faces beside it are still found, and the answer is
    complete."""
    made = _model(monkeypatch)
    img, at = _crowd(6)
    real = _Yunet.detect

    def with_infinite_rows(self, view):
        n, rows = real(self, view)
        width = 15 if rows is None else np.asarray(rows).shape[1]
        bad = np.zeros((3, width), np.float32)
        bad[0, :4] = (-np.inf, -5.7e20, np.inf, 0.0)
        bad[1, :4] = (np.nan, 10, 40, 40)
        bad[2, :4] = (20, 20, 40, 40)
        bad[:, -1] = (1.0, 0.99, np.nan)
        return n, bad if rows is None else np.vstack([bad, rows])
    monkeypatch.setattr(_Yunet, "detect", with_infinite_rows)
    status = {}
    faces = privacy.detect_human_faces(img, status=status)
    assert made and sum(any(_holds(f, p) for f in faces) for p in at) == 6 and len(faces) == 6
    assert status.get("complete") is not False
    flat = np.full((64, 64, 3), 120, np.uint8)
    assert privacy.detect_human_faces(flat) == []


def test_the_thorough_check_can_be_switched_off(monkeypatch, local):
    """FACE_THOROUGH_CHECK=false: the first pass alone, over the photo as it is (no brightened look)."""
    from src import config
    assert config.FACE_THOROUGH_CHECK is True and privacy.thorough_check()   # on unless a host says otherwise
    made = _model(monkeypatch)
    img, at = _crowd(40)
    monkeypatch.setattr("src.config.FACE_THOROUGH_CHECK", False)
    monkeypatch.setattr(privacy, "_further_faces", lambda *a: pytest.fail("a further pass ran"))
    monkeypatch.setattr(privacy, "_full_range", lambda *a: pytest.fail("the photo was brightened"))
    status = {}
    found = privacy.detect_human_faces(img, status=status)
    assert made and 0 < sum(any(_holds(f, p) for f in found) for p in at) < 40 and status["complete"]
