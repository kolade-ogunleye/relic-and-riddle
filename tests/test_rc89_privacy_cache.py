"""rc89: a photo's privacy copy is cached by its content (backlog N2: it was size and date), a photo without faces is
checked once, and a copy that a booked post was approved with stays as it is when the detector changes
(docs/reviews/rc89-privacy-2026-12-23)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

from src import privacy

ROOT = Path(__file__).resolve().parent.parent


def _photo(tmp_path, name="photo.png", grey=120):
    path = tmp_path / name
    cv2.imwrite(str(path), np.full((400, 400, 3), grey, np.uint8), [cv2.IMWRITE_PNG_COMPRESSION, 0])
    return path


@pytest.fixture
def one_face(monkeypatch, tmp_path):
    """A stand-in detector that finds one face in a dark photo and none in a light one; the photos it checked."""
    checked = []
    monkeypatch.setattr(privacy, "CACHE_DIR", tmp_path / "cache")

    def detect(img, threshold=0.0, status=None, art_like=False):
        checked.append(int(img[0, 0, 0]))
        status["complete"] = True
        return [(100, 100, 60, 70)] if img[0, 0, 0] < 200 else []
    monkeypatch.setattr(privacy, "FACE_PRIVACY_ENABLED", True)
    monkeypatch.setattr(privacy, "detect_human_faces", detect)
    return checked


def test_another_photo_with_the_same_size_and_date_is_checked(one_face, tmp_path):
    photo = _photo(tmp_path)
    stat = photo.stat()
    first = privacy.blur_human_faces(photo)
    _photo(tmp_path, grey=130)
    os.utime(photo, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert photo.stat().st_size == stat.st_size and photo.stat().st_mtime_ns == stat.st_mtime_ns
    second = privacy.blur_human_faces(photo)
    assert one_face == [120, 130] and second != first


def test_the_same_photo_with_a_new_date_is_not_checked_again(one_face, tmp_path):
    photo = _photo(tmp_path)
    first = privacy.blur_human_faces(photo)
    os.utime(photo, (1, 1))
    assert privacy.blur_human_faces(photo) == first and one_face == [120]


def test_a_photo_without_faces_is_checked_once(one_face, monkeypatch, tmp_path):
    photo = _photo(tmp_path, grey=220)
    assert privacy.blur_human_faces(photo) == photo and privacy.blur_human_faces(photo) == photo
    assert one_face == [220]
    monkeypatch.setattr(privacy, "ALGORITHM_VERSION", "v_next")   # a later detector looks again
    assert privacy.blur_human_faces(photo) == photo and one_face == [220, 220]


def test_an_incomplete_check_that_found_nothing_is_not_recorded(monkeypatch, tmp_path):
    checked = []
    monkeypatch.setattr(privacy, "CACHE_DIR", tmp_path / "cache")

    def detect(img, threshold=0.0, status=None, art_like=False):
        checked.append(1)
        status["complete"] = False
        return []
    monkeypatch.setattr(privacy, "FACE_PRIVACY_ENABLED", True)
    monkeypatch.setattr(privacy, "detect_human_faces", detect)
    photo = _photo(tmp_path)
    assert privacy.blur_human_faces(photo) == photo and privacy.blur_human_faces(photo) == photo
    assert len(checked) == 2


def test_a_copy_that_could_not_be_written_whole_is_not_left_behind(one_face, monkeypatch, tmp_path):
    def torn(path, _img):
        with open(path, "wb") as f:
            f.write(b"half a picture")
        return False
    photo = _photo(tmp_path)
    monkeypatch.setattr(privacy.cv2, "imwrite", torn)
    with pytest.raises(OSError):
        privacy.blur_human_faces(photo)
    assert list(privacy.CACHE_DIR.iterdir()) == []


def test_a_booked_carousel_keeps_the_copy_it_was_approved_with(one_face, monkeypatch, tmp_path):
    # A post booked before the release is drawn at its slot from the copies its plan records, by path and SHA-256. The
    # new detector writes its copies beside them: the old one is neither rewritten nor removed, and nothing holds.
    from src import carousel_lazy
    photo = _photo(tmp_path)
    monkeypatch.setattr(privacy, "ALGORITHM_VERSION", "v10_found_again")
    approved = privacy.anonymize_media(photo)
    before = approved.read_bytes()
    run_dir = tmp_path / "run"
    payload = {"carousel_slides": [{"title": "A"}], "narration_script": "n"}
    assert carousel_lazy.plan(run_dir, [approved], payload)["stills"][0]["path"] == str(approved)
    monkeypatch.undo()
    monkeypatch.setattr(privacy, "CACHE_DIR", approved.parent)
    monkeypatch.setattr(privacy, "FACE_PRIVACY_ENABLED", True)
    monkeypatch.setattr(privacy, "detect_human_faces",
                        lambda img, threshold=0.0, status=None, art_like=False:
                        status.update(complete=True) or [(100, 100, 60, 70), (300, 300, 20, 24)])
    again = privacy.anonymize_media(photo)
    assert again != approved and again.exists()   # a new run looks again
    assert approved.read_bytes() == before
    assert carousel_lazy._checked_stills(run_dir, payload) == [approved]   # the booking draws what was approved
    assert json.loads((run_dir / carousel_lazy.PLAN).read_text(encoding="utf-8"))["stills"][0]["path"] == str(approved)


def test_a_mark_that_cannot_be_written_does_not_stop_the_run(one_face, monkeypatch, tmp_path):
    photo = _photo(tmp_path, grey=220)

    def refused(self, *a, **k):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(privacy.Path, "touch", refused)
    assert privacy.blur_human_faces(photo) == photo and privacy.blur_human_faces(photo) == photo
    assert one_face == [220, 220]   # not recorded: looked at again


def _held(monkeypatch, before=lambda target: None):
    def replace(_source, target):
        before(target)
        raise PermissionError(5, "Access is denied")
    monkeypatch.setattr(privacy.os, "replace", replace)


def test_a_finished_copy_another_process_holds_open_is_used(one_face, monkeypatch, tmp_path):
    # Two processes blur the same photo; the other's copy is in place and open when this one is done.
    photo = _photo(tmp_path)
    _held(monkeypatch, before=lambda target: target.write_bytes(b"the other process's whole copy"))
    out = privacy.blur_human_faces(photo)
    assert out == privacy._cache_path(photo) and out.read_bytes().startswith(b"the other")
    assert [p.name for p in privacy.CACHE_DIR.iterdir()] == [out.name]   # nothing unfinished is left


def test_a_copy_that_cannot_be_put_in_place_serves_this_run(one_face, monkeypatch, tmp_path):
    photo = _photo(tmp_path)
    _held(monkeypatch)
    out = privacy.blur_human_faces(photo)
    assert out != photo and cv2.imread(str(out)) is not None and not privacy._cache_path(photo).exists()


def test_switched_off_a_thorough_answer_is_kept_and_a_quick_one_never_stands_for_it(one_face, monkeypatch, tmp_path):
    """FACE_THOROUGH_CHECK: off, a photo looked at thoroughly keeps its copy (a paid clip made of it stays valid) or its
    no-faces mark; one never seen gets the quick look's answer, which is not used once the setting is back on."""
    def thorough(on):
        monkeypatch.setattr("src.config.FACE_THOROUGH_CHECK", on)
    monkeypatch.setattr("src.config.FACE_VERIFY_CLOUD", False)
    seen, plain = _photo(tmp_path, "seen.png"), _photo(tmp_path, "plain.png", grey=220)
    thorough(True)
    copy = privacy.blur_human_faces(seen)
    assert privacy.blur_human_faces(plain) == plain and one_face == [120, 220]
    thorough(False)
    assert privacy.blur_human_faces(seen) == copy and privacy.blur_human_faces(plain) == plain
    assert one_face == [120, 220]
    new, empty = _photo(tmp_path, "new.png", grey=130), _photo(tmp_path, "empty.png", grey=230)
    quick = privacy.blur_human_faces(new)
    assert privacy.blur_human_faces(new) == quick != new and privacy.blur_human_faces(empty) == empty
    assert privacy.blur_human_faces(empty) == empty and one_face == [120, 220, 130, 230]
    thorough(True)
    assert privacy.blur_human_faces(new) not in (quick, new) and privacy.blur_human_faces(empty) == empty
    assert one_face == [120, 220, 130, 230, 130, 230]


@pytest.mark.parametrize(("value", "on"), [("", True), ("true", True), ("on", True), ("ture", True),
                                           ("false", False), ("Off", False), ("0", False), ("no", False)])
def test_only_a_plain_no_switches_the_thorough_check_off(value, on):
    """Read as a host sets it: a fresh Python, so no other test's configuration is touched."""
    env = {k: v for k, v in os.environ.items() if k != "FACE_THOROUGH_CHECK"}
    env["FACE_THOROUGH_CHECK"] = value   # set, if only to nothing: never read from a .env
    code = "from src import config; print('ON' if config.FACE_THOROUGH_CHECK else 'OFF')"
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=True)
    assert out.stdout.split()[-1] == ("ON" if on else "OFF")
