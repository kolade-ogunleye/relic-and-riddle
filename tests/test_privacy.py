"""
tests/test_privacy.py
=====================
Tests for face privacy de-identification and skin-color tone filtering.
"""

import numpy as np
import cv2
import pytest

from src import privacy
from src.config import BASE_DIR


def test_skin_detection_synthetic():
    # Create synthetic stone-like patch (gray tones, Cr ~ 128, Cb ~ 128)
    stone_patch = np.full((100, 100, 3), 120, dtype=np.uint8)
    ycrcb_stone = cv2.cvtColor(stone_patch, cv2.COLOR_BGR2YCrCb)
    cr_stone = ycrcb_stone[:, :, 1]
    cb_stone = ycrcb_stone[:, :, 2]
    stone_mask = (cr_stone >= 135) & (cr_stone <= 180) & (cb_stone >= 85) & (cb_stone <= 135)
    assert stone_mask.sum() == 0, "Stone texture must have 0% skin match"

    # Create synthetic human skin patch (e.g. BGR = (140, 160, 220) -> warm human skin)
    skin_patch = np.full((100, 100, 3), (140, 160, 220), dtype=np.uint8)
    ycrcb_skin = cv2.cvtColor(skin_patch, cv2.COLOR_BGR2YCrCb)
    cr_skin = ycrcb_skin[:, :, 1]
    cb_skin = ycrcb_skin[:, :, 2]
    skin_mask = (cr_skin >= 135) & (cr_skin <= 180) & (cb_skin >= 85) & (cb_skin <= 135)
    assert skin_mask.sum() == 10000, "Human skin tone must have 100% skin match"


def test_blur_faces_on_image():
    # Create image with high-frequency pattern in center
    img = np.zeros((200, 200, 3), dtype=np.uint8)
    img[50:150, 50:150] = np.random.randint(0, 255, (100, 100, 3), dtype=np.uint8)
    
    orig_variance = np.var(img[70:130, 70:130])
    
    # Apply face blur on (50, 50, 100, 100)
    blurred = privacy.blur_faces_on_image(img, [(50, 50, 100, 100)])
    blurred_variance = np.var(blurred[70:130, 70:130])
    
    # Blurring must significantly reduce pixel variance
    assert blurred_variance < orig_variance / 2


def test_blur_human_faces_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr("src.config.FACE_PRIVACY_ENABLED", False)
    test_img = tmp_path / "test.jpg"
    cv2.imwrite(str(test_img), np.zeros((100, 100, 3), dtype=np.uint8))
    
    out = privacy.blur_human_faces(test_img)
    assert out == test_img


def test_anonymize_media_non_image(tmp_path):
    test_file = tmp_path / "test.mp4"
    test_file.write_text("dummy video")
    out = privacy.anonymize_media(test_file)
    assert out == test_file


def test_kailasa_stone_carving_not_blurred(monkeypatch):
    # If 03_commons.jpg exists, test that stone carving faces are not flagged as living humans. The photo also
    # shows two living visitors (16 and 13 px face boxes): since QF-50 (operator decision 2026-11-05) they are
    # blurred, and nothing on the carving is.
    monkeypatch.setattr("src.config.FACE_VERIFY_CLOUD", False)
    monkeypatch.setattr("src.config.FACE_VERIFY_CLOUD_AMBIGUOUS", False)
    kailasa_stone = BASE_DIR / "assets" / "kailasa_temple_monolith" / "03_commons.jpg"
    if kailasa_stone.exists() and not privacy.MODEL_PATH.exists():
        # Round 10: the figures below are the YuNet model's (tools/yunet.onnx, gitignored as the photo is). A checkout
        # with the photo and without the model finds faces by the Haar cascade alone: one, on the carving.
        pytest.skip("the photo is here and the face model is not (tools/yunet.onnx)")
    if kailasa_stone.exists():
        img = cv2.imread(str(kailasa_stone))
        faces = privacy.detect_human_faces(img)
        visitors = [(1333, 1274, 16, 20), (1439, 1272, 13, 18)]
        assert len(faces) == len(visitors), f"Expected the 2 visitors only, found {len(faces)} faces"
        for vx, vy, vw, vh in visitors:
            assert any(fx <= vx + vw // 2 <= fx + fw and fy <= vy + vh // 2 <= fy + fh
                       for fx, fy, fw, fh in faces), (vx, vy)
