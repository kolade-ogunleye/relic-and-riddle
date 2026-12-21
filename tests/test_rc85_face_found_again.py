"""rc85: the local face check blurs a YuNet box only when YuNet finds the face again on a second look (the box and
its surroundings looked at again at two sizes, each also mirrored). Production Borobudur run 57 blurred tree foliage
in a misty jungle photo: YuNet scored the leaves 0.73 and the second look 0.15. On the labelled development candidates
no face scored under 0.29 on the second look (docs/reviews/rc85-quality/face-found-again)."""
import hashlib
import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from src import privacy

BOX = (300, 300, 80, 92)   # at least REFIND_MIN_WIDTH wide: looked at again


class _Looks:
    """Stands in for the second-look YuNet: records each look, and proposes a face at the middle of the look, the
    candidate's size, with `score` (or nothing when score is None)."""

    def __init__(self, score):
        self.score, self.sizes = score, []

    def detect(self, img):
        h, w = img.shape[:2]
        self.sizes.append((w, h))
        if self.score is None:
            return 1, None
        b = w / 3.0   # the look is the box plus one box size each way
        return 1, np.array([[w / 2 - b / 2, h / 2 - b / 2, b, b * 1.15] + [0.0] * 10 + [self.score]], np.float32)


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr("src.config.FACE_VERIFY_CLOUD", False)
    monkeypatch.setattr("src.config.FACE_VERIFY_CLOUD_AMBIGUOUS", False)


def _texture():
    rng = np.random.default_rng(3)
    leaves = cv2.GaussianBlur(rng.normal(0, 1, (800, 800)).astype(np.float32), (0, 0), 2.5)
    g = np.clip(70 + 30 * leaves / leaves.std(), 0, 255)
    return np.dstack([g * 0.7, g, g * 0.75]).astype(np.uint8)   # dark green foliage


def test_a_box_not_found_again_is_not_blurred(monkeypatch, local):
    looks = _Looks(None)
    monkeypatch.setattr(privacy, "_get_refinder", lambda w, h: looks)
    assert privacy._local_verdict(_texture(), BOX, 0.73) is False
    # Four looks: the box 64 and 112 px wide, each also mirrored.
    region_w = BOX[2] + 2 * max(BOX[2], BOX[3])
    widths = [round(region_w * 64 / BOX[2]), round(region_w * 112 / BOX[2])]
    assert sorted(w for w, _ in looks.sizes) == sorted(2 * widths)


def test_a_weak_second_look_is_not_a_face(monkeypatch, local):
    monkeypatch.setattr(privacy, "_get_refinder", lambda w, h: _Looks(0.15))   # the production foliage's best look
    assert privacy._local_verdict(_texture(), BOX, 0.73) is False


def test_a_face_found_again_is_blurred(monkeypatch, local):
    monkeypatch.setattr(privacy, "_get_refinder", lambda w, h: _Looks(privacy.REFIND_MIN_SCORE))
    assert privacy._local_verdict(_texture(), BOX, 0.73) is True
    monkeypatch.setattr(privacy, "_get_refinder", lambda w, h: _Looks(0.29))   # the lowest real face measured
    assert privacy._local_verdict(_texture(), BOX, 0.73) is True


def test_a_face_found_elsewhere_in_the_look_does_not_count(monkeypatch, local):
    class _Corner(_Looks):
        def detect(self, img):
            return 1, np.array([[0, 0, img.shape[1] / 3, img.shape[0] / 3] + [0.0] * 10 + [0.95]], np.float32)
    monkeypatch.setattr(privacy, "_get_refinder", lambda w, h: _Corner(0.95))
    assert privacy._local_verdict(_texture(), BOX, 0.73) is False


def test_without_the_second_look_the_box_is_blurred(monkeypatch, local):
    # Fail closed: a detector that cannot run is not a "no".
    monkeypatch.setattr(privacy, "_get_refinder", lambda w, h: None)
    assert privacy._local_verdict(_texture(), BOX, 0.73) is True

    class _Broken:
        def detect(self, img):
            raise cv2.error("broken")
    monkeypatch.setattr(privacy, "_get_refinder", lambda w, h: _Broken())
    assert privacy._local_verdict(_texture(), BOX, 0.73) is True


def test_detect_human_faces_drops_foliage_and_keeps_a_face(monkeypatch, local):
    class _FirstPass:
        def detect(self, img):
            return 1, np.array([list(BOX) + [0.0] * 10 + [0.73]], np.float32)
    monkeypatch.setattr(privacy, "_get_yunet", lambda w, h: _FirstPass())
    monkeypatch.setattr(privacy, "_get_refinder", lambda w, h: _Looks(0.15))
    assert privacy.detect_human_faces(_texture()) == []
    monkeypatch.setattr(privacy, "_get_refinder", lambda w, h: _Looks(0.86))   # a real face's median second look
    assert privacy.detect_human_faces(_texture()) == [BOX]


def test_the_cascade_box_is_not_second_looked(monkeypatch, local):
    # A cascade box is proposed only when YuNet cannot run; the second look needs YuNet too, so it is kept.
    monkeypatch.setattr(privacy, "_get_refinder", lambda w, h: pytest.fail("no second look for a cascade box"))
    assert privacy._local_verdict(_texture(), BOX, None) is True


def test_blurred_copies_made_before_the_second_look_are_not_reused():
    # The cache key carries the algorithm version: the foliage copy cached by rc84 must be made again.
    assert privacy.ALGORITHM_VERSION != "v9_verified_soft"


@pytest.mark.skipif(not privacy.MODEL_PATH.exists(), reason="the YuNet model (tools/yunet.onnx) is not here")
def test_the_real_second_look_does_not_find_a_face_in_plain_foliage(local):
    found = privacy._found_again(_texture(), BOX)
    assert found is not None and found < privacy.REFIND_MIN_SCORE


# Review round 1 (privacy blocker): the second look upsampled small boxes 2 to 10 times, and real visitors' faces of
# 11 to 38 px in production beat images were not found again (0.00 to 0.18) and lost their blur. A box narrower than
# REFIND_MIN_WIDTH is not looked at again.
SMALL = (2352, 3060, 26, 38)   # the Wieliczka visitor's box (production beat image), 26 px wide


def test_a_small_face_is_not_second_looked_and_stays_blurred(monkeypatch, local):
    looks = _Looks(0.0)   # what the real look gave the Wieliczka visitor (0.06): not found again
    monkeypatch.setattr(privacy, "_get_refinder", lambda w, h: looks)
    img = np.zeros((4000, 3000, 3), np.uint8)
    img[:] = (60, 55, 50)
    assert privacy._local_verdict(img, SMALL, 0.80) is True
    assert looks.sizes == []                       # never looked at again
    wide = (SMALL[0], SMALL[1], privacy.REFIND_MIN_WIDTH, privacy.REFIND_MIN_WIDTH + 12)
    assert privacy._local_verdict(img, wide, 0.80) is False and looks.sizes   # 64 px and wider: looked at again
    assert privacy.REFIND_MIN_WIDTH == privacy.REFIND_WIDTHS[0]


# Real run inputs (not in the repository): beat images whose small visitors' faces rc84 blurs and 4b295b18 did not.
# Each runs where its photo is present, with the recorded SHA-256 prefix, under a root named in RR_FIXTURE_REPO (one or
# more folders, separated by os.pathsep: the development checkout, the read-only production sample), and the model is.
REAL_SMALL_FACES = [
    ("output/run_wieliczka_salt_mine_1793538298/beat_images/beat10_2.jpg", "a6577d4dad818368", (2352, 3060, 26, 38)),
    ("output/run_roman_self_healing_concrete_1793024565/beat_images/beat04_3.jpg", "d99f65a4b9d55a09",
     (1732, 4367, 18, 25)),
    ("output/run_roman_self_healing_concrete_1793019615/beat_images/beat04_1.jpg", "dc0fd1bf21676873",
     (2421, 3764, 32, 47)),
    ("output/run_roman_self_healing_concrete_1793163918/beat_images/beat03_3.jpg", "2c2753f150985850",
     (1786, 4360, 26, 37)),
    ("output/run_roman_self_healing_concrete_1795857682/beat_images/gap04_3.jpg", "2d9c88f23eb3769c",
     (3314, 2326, 24, 30)),
    ("output/run_gol_gumbaz_whispering_gallery_1793278143/beat_images/beat03_1.jpg", "53b6c844a41e97c9",
     (2545, 1837, 18, 22)),
]


def _real_photo(rel, sha16):
    for root in filter(None, (os.environ.get("RR_FIXTURE_REPO") or "").split(os.pathsep)):
        path = Path(root) / rel
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()[:16] == sha16:
            return path
    return None


@pytest.mark.parametrize("rel,sha16,box", REAL_SMALL_FACES, ids=[r[0].split("/")[1] for r in REAL_SMALL_FACES])
def test_real_small_visitor_faces_stay_blurred(local, rel, sha16, box):
    path = _real_photo(rel, sha16)
    if path is None or not privacy.MODEL_PATH.exists():
        pytest.skip("the run's photo (RR_FIXTURE_REPO) or the YuNet model (tools/yunet.onnx) is not here")
    img = cv2.imread(str(path))
    faces = privacy.detect_human_faces(img)
    cx, cy = box[0] + box[2] // 2, box[1] + box[3] // 2
    assert any(fx <= cx <= fx + fw and fy <= cy <= fy + fh for fx, fy, fw, fh in faces), box
