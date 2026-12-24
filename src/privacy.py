"""
src/privacy.py
==============
Automated human face de-identification & privacy compliance for documentary media.

Detects living human visitors/tourists/passersby in visual media before
final composition and applies a high-grade elliptical feathered Gaussian blur
using the project's documented documentary privacy policy.

Uses a 2-stage verification architecture:
1. Candidate Detection: OpenCV's deep-learning neural face detector (YuNet ONNX).
2. Verification, on this machine by default (FACE_VERIFY_CLOUD=false): YuNet's own score, the face's size in
   the photo, a printed-letter check and closer looks (_likeness, _found_again) decide (_local_verdict); skin tone
   is not used, colour or monochrome.
   With FACE_VERIFY_CLOUD=true, Gemini (billed key) also proposes faces and Gemini or Claude vision tells
   living people from statues, carvings and artwork. No photo or crop leaves the machine with it off, except
   (FACE_VERIFY_CLOUD_AMBIGUOUS=true, billed key on Google's paid tier) the crops of faces the local check keeps in an
   art-like photo, which Gemini alone is asked about (_ambiguous_cloud_verdict); a failed call blurs them.
   Processors, retention and deletion: docs/privacy.md.
"""

import concurrent.futures
import contextlib
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np
from pydantic import BaseModel

from .config import BASE_DIR, FACE_PRIVACY_ENABLED, FACE_PRIVACY_SKIN_THRESHOLD
from .llm import claude_available, image_block, structured_call

log = logging.getLogger(__name__)

CACHE_DIR = BASE_DIR / "cache" / "privacy"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
MODEL_PATH = BASE_DIR / "tools" / "yunet.onnx"

# One detector of each kind per thread: anonymize_all blurs images in parallel, and a shared OpenCV
# detector is not safe across threads (each call resets its input size, then detects).
_DETECTORS = threading.local()
# The detectors are shared objects whose input size is set per image: images checked in
# parallel take turns on them (detection is fast; the cloud calls are what run concurrently).
_DETECTOR_LOCK = threading.Lock()
MAX_PARALLEL_IMAGES = 3


def cloud_verify() -> bool:
    """True when photos and face crops may go to the cloud vision models (FACE_VERIFY_CLOUD, off by default)."""
    from . import config
    return bool(getattr(config, "FACE_VERIFY_CLOUD", False))


def ambiguous_cloud() -> bool:
    """True when, with verification local, the faces it cannot tell from art may be asked of Gemini's paid tier
    (FACE_VERIFY_CLOUD_AMBIGUOUS, off by default)."""
    from . import config
    return not cloud_verify() and bool(getattr(config, "FACE_VERIFY_CLOUD_AMBIGUOUS", False))


def thorough_check() -> bool:
    """True when the further passes for crowds, small, dim and very large faces run on this machine
    (FACE_THOROUGH_CHECK, on by default). With verification in the cloud there are none."""
    from . import config
    return not cloud_verify() and bool(getattr(config, "FACE_THOROUGH_CHECK", True))


def _post_vision(url: str, body: dict, timeout: float, key: str = ""):
    """POST with a short backoff on rate limits and transient errors, so a busy API is not
    mistaken for "no faces found"."""
    import requests
    for attempt in range(3):
        r = requests.post(url, json=body, timeout=timeout, headers={"x-goog-api-key": key})  # never in the URL
        if r.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
            return r
        retry_after = r.headers.get("Retry-After", "")
        time.sleep(min(30.0, float(retry_after)) if retry_after.isdigit() else 2.0 * 2 ** attempt)
    return r


class FaceVerification(BaseModel):
    is_living_human: bool
    explanation: Optional[str] = None


Proposal = tuple[tuple[int, int, int, int], float]   # a box and YuNet's score

_yunet_missing_said = False   # the missing model is logged once per process, not once per photo


def _get_yunet(w: int, h: int) -> Optional[cv2.FaceDetectorYN]:
    """The YuNet detector at this size, or None when it cannot run. A missing model (QF-90) was silent: the Haar
    cascade stood in and its weaker answer was cached as complete. It is now logged once, and detect_human_faces
    marks the answer incomplete, so a blurred copy is not cached (_partial) and the photo is checked again."""
    global _yunet_missing_said
    if not MODEL_PATH.exists():
        if not _yunet_missing_said:
            _yunet_missing_said = True
            log.warning("Face privacy: the YuNet face model %s is missing; faces are found by the Haar cascade only "
                        "and no result is cached. Fetch it as tools/MANIFEST.json lists (README, Optional tools).",
                        MODEL_PATH.name)
        return None
    try:
        detector = getattr(_DETECTORS, "yunet", None)
        if detector is None:
            detector = _DETECTORS.yunet = cv2.FaceDetectorYN.create(
                str(MODEL_PATH),
                "",
                (w, h),
                score_threshold=0.50,
                nms_threshold=0.3,
                top_k=50,
            )
        else:
            detector.setInputSize((w, h))
        return detector
    except Exception as e:
        log.warning("Could not initialize YuNet face detector (%s); falling back to cascade.", e)
        return None


def _get_cascade() -> cv2.CascadeClassifier:
    cascade = getattr(_DETECTORS, "cascade", None)
    if cascade is None:
        frontal_path = cv2.data.haarcascades + "haarcascade_frontalface_alt2.xml"
        cascade = _DETECTORS.cascade = cv2.CascadeClassifier(frontal_path)
    return cascade


# The detector and blur that made a cached copy are part of its key: a copy keyed by path and mtime alone
# outlived every later fix (dev Roman photo 19 kept its grey ellipses, audit 2026-10-28).
ALGORITHM_VERSION = "v11_likeness"  # v11: every face of a crowd, small and dim ones too (rc89)


def _cache_path(path: Path, quick: bool = False) -> Path:
    """Where the blurred copy of `path` is kept: named by the photo's path and bytes, the algorithm and the verifier.
    Keyed by size and date, a photo rewritten with other content inside the same size and timestamp (a copy that keeps
    dates) got the old photo's answer, and an untouched one copied afresh was checked again (rc89).
    `quick`: the answer of the first pass alone, which is never taken for the thorough one's."""
    from .config import GEMINI_MODEL
    from .lineage import source_key
    # A copy made by one verifier is not the other's answer.
    verifier = GEMINI_MODEL if cloud_verify() else f"local+ambiguous:{GEMINI_MODEL}" if ambiguous_cloud() else "local"
    if quick:
        verifier += "+first-pass"
    return CACHE_DIR / f"{path.stem}_{source_key(path, ALGORITHM_VERSION, verifier)}.png"


def _no_faces_mark(cache_file: Path) -> Path:
    """The empty file that records a complete check which found no face, under the same key as the blurred copy: the
    photo is not looked at again on every run."""
    return cache_file.with_suffix(".nofaces")


# Face geometry for a proposed box (audit 2026-10-28, dev Roman photo 19): Gemini returned head-and-body boxes
# (h/w 1.9-2.8, 300-370 px on a 4032 px photo) that became tall grey ellipses, read by the video judge as
# "fingers blocking the lens". A face is roughly as tall as it is wide; a tall box keeps its top (the head).
# Never dropped or narrowed for its size or width: a close-up face fills much of a photo, and a wide box may
# hold two faces side by side; both would have been published unblurred (review, 2026-10-28). The verifier
# decides whether a large box is a face.
FACE_MAX_ASPECT = 1.6     # h / w
HEAD_KEEP_ASPECT = 1.3    # a tall box keeps its top 1.3 * w


def _face_geometry(box: Tuple[int, int, int, int], W: int, H: int) -> Optional[Tuple[int, int, int, int]]:
    """The box with a head-and-body box cut to its head, or None when it is empty."""
    x, y, w, h = box
    if w <= 0 or h <= 0:
        return None
    if h > FACE_MAX_ASPECT * w:
        h = int(round(HEAD_KEEP_ASPECT * w))
    return (x, y, w, h)


def _detect_faces_cognitive_gemini(img: np.ndarray) -> Optional[List[Tuple[int, int, int, int]]]:
    """Uses Gemini vision to detect living human faces/heads with 2D bounding boxes. None when the call
    failed (a timeout, an error reply): "no faces found" and "not looked at" are different answers."""
    from .config import GEMINI_API_KEY, GEMINI_MODEL, is_configured
    if not is_configured(GEMINI_API_KEY) or img is None or img.size == 0:
        return []

    H, W = img.shape[:2]
    # Keep high resolution (up to 3072) so tiny distant figures in crowds are clearly visible
    scale = min(1.0, 3072.0 / max(H, W))
    if scale < 1.0:
        disp = cv2.resize(img, (int(W * scale), int(H * scale)), interpolation=cv2.INTER_AREA)
    else:
        disp = img

    try:
        import base64, json
        _, buf = cv2.imencode(".jpg", disp, [cv2.IMWRITE_JPEG_QUALITY, 90])
        data = base64.b64encode(buf.tobytes()).decode("utf-8")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
        prompt = (
            "Detect EVERY SINGLE living human head and face in this photograph with zero omissions. "
            "Include foreground visitors, distant background pedestrians, people in crowds, and partially occluded faces. "
            "If multiple people are standing next to or behind each other, return an individual box for each person. "
            "Do NOT detect ancient stone carvings, statues, animal sculptures, reliefs, or faces in paintings, "
            "manuscripts, mosaics, frescoes, drawings, engravings or other artwork: only real people photographed. "
            "Do NOT detect gilded or carved ornaments, cherubs, busts, masks, mannequins, or plain areas of mirror "
            "or glass. Box the face and head only, not the body. "
            "Return a JSON list of objects: [{\"box_2d\": [ymin, xmin, ymax, xmax], \"label\": \"face\"}] "
            "where coordinates are normalized integers in [0, 1000]."
        )
        body = {
            "system_instruction": {"parts": [{"text": prompt}]},   # the task in its own role (QF-41)
            "contents": [{
                "role": "user",
                "parts": [
                    {"inline_data": {"mime_type": "image/jpeg", "data": data}}
                ]
            }],
            "generationConfig": {"response_mime_type": "application/json"}
        }
        r = _post_vision(url, body, timeout=25, key=GEMINI_API_KEY)
        if r.status_code == 200:
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            boxes = json.loads(text)
            out: List[Tuple[int, int, int, int]] = []
            for b in boxes:
                coords = b.get("box_2d", [])
                if len(coords) == 4:
                    ymin, xmin, ymax, xmax = coords
                    px_x = int(xmin * W / 1000)
                    px_y = int(ymin * H / 1000)
                    px_w = int((xmax - xmin) * W / 1000)
                    px_h = int((ymax - ymin) * H / 1000)
                    if px_w > 0 and px_h > 0:
                        out.append((max(0, px_x), max(0, px_y), min(W - max(0, px_x), px_w), min(H - max(0, px_y), px_h)))
            return out
        log.warning("Cognitive face detection failed (HTTP %s)", r.status_code)
    except Exception as e:
        log.warning("Cognitive face detection error (%s)", e)
    return None


VERIFY_PROMPT = (
    "Is there a real modern living human person in this crop whose face is visible? "
    "Distinguish living humans from ancient stone/rock carvings, statues, reliefs, and from painted, "
    "drawn or illuminated figures (manuscripts, paintings, mosaics, frescoes, engravings), and from "
    "gilded or carved ornaments, cherubs, busts, masks, mannequins and plain mirror or glass. "
    "Answer in JSON: {\"is_living_human\": bool, \"explanation\": str}"
)


def _is_living_human_candidate(img: np.ndarray, box: Tuple[int, int, int, int]) -> Optional[bool]:
    """Verifies whether candidate box is a real living human or an ancient statue. None when a vision model
    was asked and could not answer: the caller keeps the box (blurred) and does not cache the result, since
    the skin-colour test drops real faces on a padded crop (review, 2026-10-28). The skin-colour test decides
    only when no vision model is configured at all."""
    asked = False
    H, W = img.shape[:2]
    x, y, w, h = box
    cx, cy = x + w // 2, y + h // 2
    crop_w = min(max(int(w * 1.5), 140), w + 160)
    crop_h = min(max(int(h * 1.5), 140), h + 160)
    x1, y1 = max(0, cx - crop_w // 2), max(0, cy - crop_h // 2)
    x2, y2 = min(W, cx + crop_w // 2), min(H, cy + crop_h // 2)
    crop = img[y1:y2, x1:x2]
    if crop.size == 0:
        return False

    # Stage 2A: Multimodal Gemini Vision Check (fastest & highly discriminative)
    from .config import GEMINI_API_KEY, GEMINI_MODEL, is_configured
    if is_configured(GEMINI_API_KEY):
        asked = True
        try:
            import base64, json
            _, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
            data = base64.b64encode(buf.tobytes()).decode("utf-8")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
            body = {
                "system_instruction": {"parts": [{"text": VERIFY_PROMPT}]},   # the task in its own role (QF-41)
                "contents": [{
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": "image/jpeg", "data": data}}
                    ]
                }],
                "generationConfig": {"response_mime_type": "application/json"}
            }
            r = _post_vision(url, body, timeout=15, key=GEMINI_API_KEY)
            if r.status_code == 200:
                text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                verdict = json.loads(text)
                return bool(verdict.get("is_living_human", False))
        except Exception as e:
            log.warning("Gemini vision verification error (%s); trying fallback.", e)

    # Stage 2B: Claude Vision Fallback
    if claude_available():
        asked = True
        tmp_path = CACHE_DIR / f"verify_tmp_{x}_{y}_{uuid.uuid4().hex[:8]}.jpg"  # unique per concurrent check
        cv2.imwrite(str(tmp_path), crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
        system_prompt = (
            "You are an automated visual privacy compliance analyzer. Distinguish real modern living humans "
            "(tourists, visitors, bystanders) from ancient carved stone statues, relief sculptures, historical artifacts, "
            "and figures in artwork (paintings, manuscripts, mosaics, frescoes, drawings, engravings)."
        )
        content = [
            image_block(tmp_path, 384),
            {
                "type": "text",
                "text": (
                    "Is this cropped image showing a real living modern human person (set is_living_human=True), "
                    "or a sculpture, relief, or a figure in a painting, manuscript or other artwork (set is_living_human=False)?"
                ),
            },
        ]
        try:
            res = structured_call(system_prompt, content, FaceVerification, effort="low")
            return bool(res.is_living_human)
        except Exception as e:
            log.warning("Claude vision face verification error (%s); falling back to chromaticity.", e)
        finally:
            tmp_path.unlink(missing_ok=True)

    if asked:
        return None  # asked and unanswered: kept as a face (fail closed), never decided by skin colour
    # Stage 2C: Physical skin chromaticity fallback (no vision model configured)
    ycrcb = cv2.cvtColor(crop, cv2.COLOR_BGR2YCrCb)
    cr, cb = ycrcb[:, :, 1], ycrcb[:, :, 2]
    skin_mask = (cr >= 135) & (cr <= 180) & (cb >= 85) & (cb <= 135)
    return float(skin_mask.sum()) / float(crop.shape[0] * crop.shape[1]) >= 0.40


# The verdict made on this machine (FACE_VERIFY_CLOUD off, QF-50), measured on the 541 development photos: 1,269
# labelled candidates outside artwork (docs/reviews/quality-fixes-2026-11/QF-50). Skin tone is not used: on a padded
# crop it dropped 152 of 319 real faces, most of them darker-skinned visitors (Kailasa, Aswan), and kept amber walls
# and gilding. A monochrome photo is judged like a colour one, so archival faces are still blurred. YuNet's landmarks
# did not tell letters or carvings from faces (a printed "e" gets eyes, nose and mouth corners where a face has them).
LOCAL_MIN_SCORE = 0.55        # YuNet's own confidence: below it were 229 of 950 non-faces and 6 of 319 faces
# A face narrower than this share of the photo's shorter side is at most 9 px across in any frame it is shown in
# (1920 px over the shorter side, at the deepest framing zoom: repeat 1.35 x push 1.16): not identifiable.
LOCAL_MIN_FACE_SHARE = 0.003
LOCAL_LARGE_SHARE = 0.10      # a box this large (of the shorter side) is kept only with a confident score:
LOCAL_LARGE_MIN_SCORE = 0.70  # 208 such boxes were textures, maps and text blocks, 2 were faces (0.75 and 0.91)
# A printed letter ("o", "e", "a" score up to 0.85 in typed pages): dark strokes of the page's own hue, the box
# split into ink and paper, on a light page.
PAGE_MIN_BRIGHTNESS = 150     # mean grey level around the box
INK_MAX_CHROMA_STD = (2.0, 6.0)  # Cr, Cb standard deviation inside the box
INK_MIN_TWO_TONE = 0.70       # Otsu's between-class share of the box's grey variance
INK_MIN_CONTRAST = 20.0       # grey standard deviation inside the box


def _printed_letter(img: np.ndarray, box: tuple[int, int, int, int]) -> bool:
    """True when the box holds a printed or typed letter on a light page, not a face."""
    H, W = img.shape[:2]
    x, y, w, h = box
    inner = img[y:min(H, y + h), x:min(W, x + w)]
    if inner.size == 0:
        return False
    gray = cv2.cvtColor(img[max(0, y - h):min(H, y + 2 * h), max(0, x - w):min(W, x + 2 * w)], cv2.COLOR_BGR2GRAY)
    around = np.ones(gray.shape, bool)
    around[y - max(0, y - h):y - max(0, y - h) + h, x - max(0, x - w):x - max(0, x - w) + w] = False
    if not around.any() or float(gray[around].mean()) < PAGE_MIN_BRIGHTNESS:
        return False
    ycrcb = cv2.cvtColor(inner, cv2.COLOR_BGR2YCrCb).astype(np.float64)
    if ycrcb[:, :, 1].std() >= INK_MAX_CHROMA_STD[0] or ycrcb[:, :, 2].std() >= INK_MAX_CHROMA_STD[1]:
        return False
    g = cv2.cvtColor(inner, cv2.COLOR_BGR2GRAY)
    if float(g.std()) < INK_MIN_CONTRAST:
        return False
    t, _ = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    g = g.astype(np.float64)
    ink, paper = g[g <= t], g[g > t]
    if not ink.size or not paper.size:
        return False
    two_tone = ink.size * paper.size / g.size ** 2 * (ink.mean() - paper.mean()) ** 2 / g.var()
    return two_tone >= INK_MIN_TWO_TONE


# Found again (rc85): a box YuNet proposes on a texture is not found again when the same spot is looked at once more
# at another size or mirrored; a face is. Production Borobudur run 57 blurred tree foliage in a misty jungle photo
# (YuNet 0.73, best of the four looks 0.15). On the labelled development candidates (docs/reviews/rc85-quality/
# face-found-again) no face scored under 0.29 (0 of 320 lost) and 81 of 436 kept non-faces scored under 0.20.
# Review round 1: a box narrower than the first look is not looked at again. Upsampled 2 to 10 times, the small soft
# faces of crowds and dim interiors in production beat images (11 to 38 px: Pantheon crowd, Wieliczka, Gol Gumbaz)
# scored 0.00 to 0.18 and lost their blur; under 64 px the first pass's verdict stands, as in rc84.
REFIND_WIDTHS = (64, 112)     # the box's width in px in each look: about a portrait face, and a close-up one
REFIND_MIN_SCORE = 0.20       # YuNet's best score over the four looks (two widths, each also mirrored)
REFIND_SURE_SCORE = 0.50      # at this score a box is a face, whatever the small looks (_likeness) say
REFIND_MIN_WIDTH = REFIND_WIDTHS[0]   # a narrower box would be upsampled for its second look: it is not looked at


def _get_refinder(w: int, h: int) -> cv2.FaceDetectorYN | None:
    """A YuNet with a low floor for the further passes and the closer looks, or None when the model cannot run (a box
    of the first pass is then kept)."""
    if not MODEL_PATH.exists():
        return None
    try:
        detector = getattr(_DETECTORS, "refind", None)
        if detector is None:
            detector = _DETECTORS.refind = cv2.FaceDetectorYN.create(str(MODEL_PATH), "", (w, h),
                                                                     score_threshold=0.05, nms_threshold=0.3,
                                                                     top_k=YUNET_TOP_K)
        else:
            detector.setInputSize((w, h))
        return detector
    except Exception as e:  # noqa: BLE001 - an unverified box is blurred
        log.warning("Could not initialize the second-look face detector (%s); boxes are kept unverified.", e)
        return None


def _finite(faces: np.ndarray | None) -> list[np.ndarray]:
    """The detector's rows whose box and score are numbers. In a view of 64 px or less YuNet can answer a box of
    infinite size (rc89, CI: int() of it raised and would have ended a render); such a row names no place to blur."""
    return [f for f in (faces if faces is not None else ()) if np.isfinite([*f[:4], f[-1]]).all()]


def _refind(img: np.ndarray) -> list[tuple[tuple[float, float, float, float], float]] | None:
    """Every box (x, y, w, h) and score the low-floor YuNet finds in `img`; None when it cannot run."""
    with _DETECTOR_LOCK:
        detector = _get_refinder(img.shape[1], img.shape[0])
        if detector is None:
            return None
        try:
            _, faces = detector.detect(img)
        except Exception as e:  # noqa: BLE001
            log.warning("Face detection error on a further look (%s).", e)
            return None
    return [((float(f[0]), float(f[1]), float(f[2]), float(f[3])), float(f[-1]))
            for f in _finite(faces)]


def _found_again(img: np.ndarray, box: tuple[int, int, int, int]) -> float | None:
    """YuNet's best score for a face at the same spot when the box and its surroundings (one box size each way)
    are looked at again with the box REFIND_WIDTHS px wide, each also mirrored; 0.0 when no look finds it there.
    A face counts when its box holds the candidate's centre and is half to twice its width. None when the
    detector cannot run (the caller keeps the box: fail closed)."""
    H, W = img.shape[:2]
    x, y, w, h = box
    m = max(w, h)
    X1, Y1, X2, Y2 = max(0, x - m), max(0, y - m), min(W, x + w + m), min(H, y + h + m)
    region = img[Y1:Y2, X1:X2]
    if region.size == 0 or w <= 0:
        return None
    best = 0.0
    for width in REFIND_WIDTHS:
        s = width / float(w)
        crop = cv2.resize(region, (max(8, round(region.shape[1] * s)), max(8, round(region.shape[0] * s))),
                          interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
        for mirrored in (False, True):
            cx, cy = (x + w / 2 - X1) * s, (y + h / 2 - Y1) * s
            look = cv2.flip(crop, 1) if mirrored else crop
            if mirrored:
                cx = look.shape[1] - cx
            found = _refind(look)
            if found is None:
                return None
            best = max([best, *(score for face, score in found if _at(face, cx, cy, width))])
    return best


def _at(face: tuple[float, float, float, float], cx: float, cy: float, width: float) -> bool:
    """True when a found face holds the point and is half to twice `width` wide: the face looked for."""
    x, y, w, h = face
    return x <= cx <= x + w and y <= cy <= y + h and 0.5 < w / width < 2.0


# A face's likeness (rc89): the mean score of eight looks with the box this many px wide (each also mirrored: small,
# as YuNet was trained to find crowd faces; the wider second look above upsamples them), plus how far its colour is
# from its surroundings' (a carved head has the hue of the stone around it, a visitor has not).
LIKENESS_WIDTHS = (18, 26, 12, 38)   # the two that tell the most first
LIKENESS_AROUND = 6        # each look shows a square at least this many box widths across
LIKENESS_SHEET = 1280      # px: the looks are laid out on sheets of at most this side
LIKENESS_PER_AB = 0.03     # per unit of a*b* distance, over at most LIKENESS_MAX_AB
LIKENESS_MAX_AB = 8.0
LIKENESS_NONE = 0.25       # a box under this is no face, whatever the first pass scored it, and one under it after the
# first two widths is not looked at again. Of the boxes rc88 blurred, the small ones on faces are at 0.38 or more.


def _colour_apart(img: np.ndarray, box: tuple[int, int, int, int]) -> float:
    """The a*b* distance between the middle of the box and what surrounds it (medians)."""
    H, W = img.shape[:2]
    x, y, w, h = box
    m = 2 * max(w, h)
    X1, Y1 = max(0, x - m), max(0, y - m)
    region = img[Y1:min(H, y + h + m), X1:min(W, x + w + m)]
    step = max(1, w // 32)     # a large box is sampled: the medians need no more
    lab = cv2.cvtColor(region[::step, ::step].astype(np.float32) / 255, cv2.COLOR_BGR2LAB)[:, :, 1:]
    bx, by, bw, bh = (x - X1) / step, (y - Y1) / step, w / step, h / step
    rows, cols = np.ogrid[:lab.shape[0], :lab.shape[1]]
    inner = (abs(rows + 0.5 - by - bh / 2) <= 0.3 * bh) & (abs(cols + 0.5 - bx - bw / 2) <= 0.3 * bw)
    outer = (abs(rows + 0.5 - by - bh / 2) > 0.83 * bh) | (abs(cols + 0.5 - bx - bw / 2) > 0.83 * bw)
    if not inner.any() or not outer.any():
        return 0.0
    return float(np.hypot(*(np.median(lab[inner], 0) - np.median(lab[outer], 0))))


def _likeness(img: np.ndarray, boxes: list[tuple[int, int, int, int]]) -> list[float] | None:
    """How much each box looks like a living face (LIKENESS_*), or None when the detector cannot run. The looks are
    laid out on sheets, a square of LIKENESS_AROUND box widths each: one detection of a sheet costs little more than
    one of a single look. A box the first two widths find hopeless is not looked at again and keeps what they gave."""
    apart = [LIKENESS_PER_AB * min(LIKENESS_MAX_AB, _colour_apart(img, box)) for box in boxes]
    scores: list[list[float]] = [[] for _ in boxes]
    for width in LIKENESS_WIDTHS:
        cell = -(-LIKENESS_AROUND * width // 32) * 32   # YuNet's stride: a look scores the same anywhere on a sheet
        row = LIKENESS_SHEET // cell
        looks = [(i, look) for i, box in enumerate(boxes)
                 if len(scores[i]) < 4 or sum(scores[i]) / len(scores[i]) + apart[i] >= LIKENESS_NONE
                 for look in _both_ways(_close_up(img, box, width, cell))]
        for start in range(0, len(looks), row * row):
            batch = looks[start:start + row * row]
            sheet = np.zeros((-(-len(batch) // row) * cell, min(row, len(batch)) * cell, 3), np.uint8)
            for k, (_, look) in enumerate(batch):
                sheet[k // row * cell:(k // row + 1) * cell, k % row * cell:(k % row + 1) * cell] = look
            found = _refind(sheet)
            if found is None:
                return None
            for k, (i, _) in enumerate(batch):
                cx, cy = (k % row + 0.5) * cell, (k // row + 0.5) * cell
                scores[i].append(max((score for face, score in found if _at(face, cx, cy, width)), default=0.0))
    return [sum(got) / len(got) + colour for got, colour in zip(scores, apart, strict=True)]


def _both_ways(look: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return look, cv2.flip(look, 1)


def _close_up(img: np.ndarray, box: tuple[int, int, int, int], width: int, cell: int) -> np.ndarray:
    """A square of `cell` px centred on the box, which is shown `width` px wide; black beyond the photo's edge."""
    H, W = img.shape[:2]
    x, y, w, h = box
    side = cell * w / width
    left, top = x + w / 2 - side / 2, y + h / 2 - side / 2
    X1, Y1 = max(0, int(left)), max(0, int(top))
    region = img[Y1:min(H, int(top + side) + 1), X1:min(W, int(left + side) + 1)]
    s = width / w
    region = cv2.resize(region, (max(1, round(region.shape[1] * s)), max(1, round(region.shape[0] * s))),
                        interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
    ox, oy = min(cell - 1, max(0, round((X1 - left) * s))), min(cell - 1, max(0, round((Y1 - top) * s)))
    part = region[:cell - oy, :cell - ox]
    return cv2.copyMakeBorder(part, oy, cell - oy - part.shape[0], ox, cell - ox - part.shape[1], cv2.BORDER_CONSTANT)


def _local_verdict(img: np.ndarray, box: tuple[int, int, int, int], score: float | None) -> bool:
    """Whether a candidate is blurred when verification stays on this machine. `score` is YuNet's; None for a
    cascade box, which is proposed only when YuNet could not run: it is then the only detector and is kept.
    A YuNet box REFIND_MIN_WIDTH px wide or more is blurred only when YuNet finds it again on a second look
    (_found_again), or cannot look; a narrower one is not looked at again (the look would upsample it). A box of
    either size that looks nothing like a face in the small looks (_likeness) is not blurred, unless it is wide and
    found again for sure."""
    if score is None:
        return True
    if score < LOCAL_MIN_SCORE or not _face_sized(img, box, score) or _printed_letter(img, box):
        return False
    if box[2] >= REFIND_MIN_WIDTH:
        again = _found_again(img, box)
        if again is None or again >= REFIND_SURE_SCORE:
            return True
        if again < REFIND_MIN_SCORE:
            return False
    likeness = _likeness(img, [box])
    return likeness is None or likeness[0] >= LIKENESS_NONE


def _face_sized(img: np.ndarray, box: tuple[int, int, int, int], score: float) -> bool:
    """False for a box too small to identify anyone in, and for a large one YuNet is not confident of."""
    share = min(box[2], box[3]) / float(min(img.shape[:2]))
    return share >= LOCAL_MIN_FACE_SHARE and (share < LOCAL_LARGE_SHARE or score >= LOCAL_LARGE_MIN_SCORE)


# Faces the first pass does not propose (rc89, docs/reviews/rc89-privacy-2026-12-23). It keeps 50 boxes BEFORE the
# overlapping ones are merged, some three a face, so a photo of 42 found faces kept 12; and a face's score falls with
# its light, its focus and a size far from those YuNet was trained on. Further passes propose every box, weak ones
# too, and the closer looks decide.
YUNET_TOP_K = 5000
PROPOSE_MIN_SCORE = 0.25   # the floor of a box the further passes propose
CROWD_MIN_SCORE = 0.50     # the floor of a box proposed where a crowd is looked over again
WHOLE_PX = 640             # px: the photo's longer side in the pass for a face that fills much of it
TILE, TILE_OVERLAP = 1280, 160   # px: the evened-light pass and the crowd pass go tile by tile (bounded memory)
CROWD_TILE = 640           # px: a tile holding a sure face is looked over again at twice its size
LIKENESS_SURE = 0.90       # a box this much like a face is one wherever it is ...
LIKENESS_SURE_SCORED = 0.70   # ... or this much when YuNet scored it SURE_SCORE
SURE_SCORE = 0.80
LIKENESS_NEAR = 0.55       # beside a sure face (within NEAR_WIDTHS of its own widths, NEAR_SIZE times its size either
LIKENESS_NEAR_SCORED = 0.50   # way) less is enough, and less again when YuNet scored it LOCAL_MIN_SCORE: people
NEAR_WIDTHS = 20           # stand together, and the textures YuNet takes for faces have no sure face beside them
NEAR_SIZE = 2.5
# In a photo whose record names statues, reliefs or paintings (looks_like_art), a crowd of carved heads passes every
# test above: the terracotta army got 194 boxes where rc88 made 56. Carved heads have the colour of what is around them
# (the median distance is 3.8 there, 11 for people), and stand together, so a further box is judged with its neighbours.
ART_COMPANY = 3            # with this many boxes near it (itself one), their median distance must reach ...
ART_COMPANY_AB = 6.0
ART_ALONE_AB = 5.0         # ... alone, its own must reach this, and its likeness LIKENESS_SURE
COLOURLESS_AB = 2.5        # a photo whose a*b* varies less is monochrome or toned: colour cannot tell, all are kept


def _full_range(img: np.ndarray) -> np.ndarray:
    """The photo with its brightest parts brought to white (at most four times as bright): YuNet's score falls with
    the light, so a dark photo is looked at as its bright copy would be. The blur is made on the photo itself."""
    white = float(np.percentile(img[::4, ::4].max(axis=2), 99.5)) if img.ndim == 3 else 255.0
    gain = min(4.0, 255.0 / max(1.0, white))
    return cv2.convertScaleAbs(img, alpha=gain) if gain > 1.02 else img


def _even_light(tile: np.ndarray) -> np.ndarray:
    """The tile with every part brought to about one mean brightness (at most six times as bright): a face in the
    shade of a sunlit photo."""
    grey = cv2.resize(cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY), None, fx=0.125, fy=0.125,
                      interpolation=cv2.INTER_AREA).astype(np.float32)
    mean = cv2.resize(cv2.GaussianBlur(grey, (0, 0), 5), (tile.shape[1], tile.shape[0]))
    gain = np.clip(120.0 / np.maximum(mean, 1.0), 1.0, 6.0)
    return np.clip(tile * gain[:, :, None], 0, 255).astype(np.uint8)


def _tiles(W: int, H: int, size: int, overlap: int) -> list[tuple[int, int]]:
    """The top left corners of tiles of `size` px that cover the photo, each sharing `overlap` px with the next."""
    step = size - overlap
    return [(x, y) for y in range(0, max(1, H - overlap), step) for x in range(0, max(1, W - overlap), step)]


def _reduced_pass(img: np.ndarray, scale: float) -> list[Proposal] | None:
    """The boxes found in the photo `scale` times its size; None when the detector cannot run."""
    H, W = img.shape[:2]
    found = _refind(cv2.resize(img, (max(8, round(W * scale)), max(8, round(H * scale))), interpolation=cv2.INTER_AREA))
    return None if found is None else _placed(found, 0, 0, scale, PROPOSE_MIN_SCORE, W, H)


def _further_passes(img: np.ndarray) -> list[Proposal] | None:
    """The boxes of two further passes: the photo at half size (a large soft or noisy face scores higher there) and
    with its light evened, tile by tile. None when the detector cannot run."""
    out = _reduced_pass(img, 0.5)
    if out is None:
        return None
    H, W = img.shape[:2]
    for ox, oy in _tiles(W, H, TILE, TILE_OVERLAP):
        found = _refind(_even_light(img[oy:oy + TILE, ox:ox + TILE]))
        if found is None:
            return None
        out += _placed(found, ox, oy, 1.0, PROPOSE_MIN_SCORE, W, H)
    return out


def _whole_pass(img: np.ndarray) -> list[Proposal] | None:
    """The boxes found with the photo WHOLE_PX long: a portrait's face is larger than YuNet finds at full size. Its
    boxes are coarse, so they are weighed apart from the other passes'. None when the detector cannot run."""
    return _reduced_pass(img, min(0.5, WHOLE_PX / max(img.shape[:2])))


def _crowd_pass(img: np.ndarray, faces: list[tuple[int, int, int, int]]) -> list[Proposal] | None:
    """The boxes found around the small ones of `faces` when each tile holding one is looked over at twice its size:
    in a crowd a head beside another is merged with it, or missed at the first pass's scale. None when the detector
    cannot run."""
    H, W = img.shape[:2]
    centres = [(x + w / 2, y + h / 2) for x, y, w, h in faces if w < REFIND_MIN_WIDTH]
    out: list[Proposal] = []
    for ox, oy in _tiles(W, H, CROWD_TILE, TILE_OVERLAP) if centres else []:
        if any(ox <= cx <= ox + CROWD_TILE and oy <= cy <= oy + CROWD_TILE for cx, cy in centres):
            tile = img[oy:oy + CROWD_TILE, ox:ox + CROWD_TILE]
            found = _refind(cv2.resize(tile, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
            if found is None:
                return None
            out += _placed(found, ox, oy, 2.0, CROWD_MIN_SCORE, W, H)
    return out


def _placed(found: list[tuple[tuple[float, float, float, float], float]], ox: int, oy: int, scale: float,
            floor: float, W: int, H: int) -> list[Proposal]:
    """Boxes found in a view of the photo (its corner at ox, oy, enlarged `scale` times) as boxes of the photo, each
    at least `floor` sure and 8 px across."""
    out: list[Proposal] = []
    for (x, y, w, h), score in found:
        x, y = max(0, int(ox + x / scale)), max(0, int(oy + y / scale))
        w, h = min(W - x, int(w / scale)), min(H - y, int(h / scale))
        if score >= floor and w >= 8 and h >= 8:
            out.append(((x, y, w, h), score))
    return out


def _near(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    """True when `b` stands beside `a`: alike in size, within NEAR_WIDTHS of its own widths."""
    reach = NEAR_WIDTHS * b[2]
    return (1 / NEAR_SIZE < a[2] / b[2] < NEAR_SIZE and abs(a[0] + a[2] / 2 - b[0] - b[2] / 2) < reach
            and abs(a[1] + a[3] / 2 - b[1] - b[3] / 2) < reach)


def _further_faces(img: np.ndarray, known: list[tuple[int, int, int, int]],
                   first: list[Proposal], art_like: bool) -> tuple[list[tuple[int, int, int, int]], bool]:
    """The faces the first pass over the photo did not give (`known`): its boxes on the brightened photo (`first`),
    judged alike; every box of the further passes that is sure to be a face close up; and the less sure small ones
    beside a sure one. In an `art_like` photo only those _living_among_art keeps. And whether every look ran."""
    faces: list[tuple[int, int, int, int]] = []
    sure: list[tuple[int, int, int, int]] = []
    unsure: list[tuple[int, int, int, int]] = []
    ran = True

    def add(box: tuple[int, int, int, int]) -> None:
        if not any(_same_face(box, f) for f in [*known, *faces]):
            faces.append(box)

    for proposed, score in first:
        box = _face_geometry(proposed, img.shape[1], img.shape[0])
        if box is not None and not any(_same_face(box, k) for k in known) and _local_verdict(img, box, score):
            add(box)
    for a_pass in (_further_passes, _whole_pass, lambda im: _crowd_pass(im, sure)):
        proposals = a_pass(img)
        if proposals is None:
            return faces, False
        candidates: list[Proposal] = []
        for box, score in sorted(proposals, key=lambda p: -p[1]):   # the surest box of those on one face
            if (not any(_same_face(box, c) for c, _ in candidates) and _face_sized(img, box, score)
                    and not _printed_letter(img, box)):
                candidates.append((box, score))
        likeness = _likeness(img, [box for box, _ in candidates])
        if likeness is None:
            return faces, False
        for (box, score), like in zip(candidates, likeness, strict=True):
            large = box[2] >= REFIND_MIN_WIDTH
            if like >= (LIKENESS_SURE_SCORED if score >= SURE_SCORE else LIKENESS_SURE):
                again = _found_again(img, box) if large else 1.0
                ran = ran and again is not None   # the second look could not run: the box is kept
                if again is None or again >= REFIND_MIN_SCORE:
                    sure.append(box)
                    add(box)
            elif not large and like >= (LIKENESS_NEAR_SCORED if score >= LOCAL_MIN_SCORE else LIKENESS_NEAR):
                unsure.append(box)
    for box in unsure:
        if any(_near(s, box) for s in sure):
            add(box)
    return _living_among_art(img, known, faces) if art_like else faces, ran


def _living_among_art(img: np.ndarray, known: list[tuple[int, int, int, int]],
                      faces: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    """Those of `faces` (the further passes') that may be living people in a photo of statues or paintings: by the
    colour of the box and its neighbours against what surrounds them (ART_*). `known`, the first pass's faces, only
    count as neighbours."""
    lab = cv2.cvtColor(img[::8, ::8].astype(np.float32) / 255, cv2.COLOR_BGR2LAB)
    if float(np.hypot(lab[:, :, 1].std(), lab[:, :, 2].std())) < COLOURLESS_AB:
        return faces
    apart = {box: _colour_apart(img, box) for box in [*known, *faces]}
    likeness = _likeness(img, faces)
    kept = []
    for i, box in enumerate(faces):
        company = [apart[b] for b in apart if _near(b, box)]
        if len(company) >= ART_COMPANY:
            living = float(np.median(company)) >= ART_COMPANY_AB
        else:
            living = apart[box] >= ART_ALONE_AB and (likeness is None or likeness[i] >= LIKENESS_SURE)
        if living:
            kept.append(box)
    return kept


def _same_face(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    """True when one box's centre is in the other and their widths are alike: two views of one face, not a face in
    front of a larger box."""
    def holds(p, q):
        return p[0] <= q[0] + q[2] // 2 <= p[0] + p[2] and p[1] <= q[1] + q[3] // 2 <= p[1] + p[3]
    return (holds(a, b) or holds(b, a)) and 0.5 < a[2] / b[2] < 2.0


AMBIGUOUS_TASK = "privacy:ambiguous-face"  # llm_usage task of every crop sent by _ambiguous_cloud_verdict


def _usage_ledger():
    """The database holding llm_usage, or None when it cannot be opened (then no crop is sent: fail closed)."""
    try:
        from .db import PipelineDatabase
        return PipelineDatabase()
    except Exception as e:  # noqa: BLE001
        log.warning("Ambiguous face check skipped: the usage ledger could not be opened (%s).", type(e).__name__)
        return None


def _ambiguous_cloud_verdict(img: np.ndarray, box: tuple[int, int, int, int], status: dict) -> bool | None:
    """Gemini's answer (billed GEMINI_API_KEY, paid tier) on one face crop the local check kept in an art-like photo:
    True or False, or None when it was not asked (no key, no ledger) or did not answer; None is blurred. Only the
    padded crop is sent, never the whole photo. Every request that went out is recorded in llm_usage with its cost
    (task AMBIGUOUS_TASK) and added to status["cloud_calls"] / status["cloud_cost_usd"]."""
    from .config import GEMINI_API_KEY, GEMINI_MODEL, is_configured
    if not is_configured(GEMINI_API_KEY):
        return None
    ledger = _usage_ledger()
    if ledger is None:
        return None
    H, W = img.shape[:2]
    x, y, w, h = box
    cx, cy = x + w // 2, y + h // 2
    crop_w = min(max(int(w * 1.5), 140), w + 160)
    crop_h = min(max(int(h * 1.5), 140), h + 160)
    crop = img[max(0, cy - crop_h // 2):min(H, cy + crop_h // 2), max(0, cx - crop_w // 2):min(W, cx + crop_w // 2)]
    if crop.size == 0:
        return None
    import base64
    import json
    _, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
    body = {"system_instruction": {"parts": [{"text": VERIFY_PROMPT}]},   # the task in its own role (QF-41)
            "contents": [{"role": "user", "parts": [{"inline_data": {
                "mime_type": "image/jpeg", "data": base64.b64encode(buf.tobytes()).decode("utf-8")}}]}],
            "generationConfig": {"response_mime_type": "application/json"}}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    tokens_in = tokens_out = 0
    try:
        r = _post_vision(url, body, timeout=15, key=GEMINI_API_KEY)
        reply = r.json() if r.status_code == 200 else {}
        meta = reply.get("usageMetadata") or {}
        tokens_in = int(meta.get("promptTokenCount") or 0)
        tokens_out = int(meta.get("candidatesTokenCount") or 0) + int(meta.get("thoughtsTokenCount") or 0)
        if r.status_code != 200:
            log.warning("Ambiguous face check failed (HTTP %s); the face is blurred.", r.status_code)
            return None
        verdict = json.loads(reply["candidates"][0]["content"]["parts"][0]["text"])
        return bool(verdict["is_living_human"])
    except Exception as e:  # noqa: BLE001 - an unanswered check blurs the face
        log.warning("Ambiguous face check error (%s); the face is blurred.", type(e).__name__)
        return None
    finally:
        from .free_llm import PAID_PRICES
        price_in, price_out = PAID_PRICES.get(GEMINI_MODEL, PAID_PRICES["gemini-3.8-flash"])
        cost = round(tokens_in / 1e6 * price_in + tokens_out / 1e6 * price_out, 6)
        status["cloud_calls"] = status.get("cloud_calls", 0) + 1
        status["cloud_cost_usd"] = round(status.get("cloud_cost_usd", 0.0) + cost, 6)
        try:
            ledger.record_llm_usage(f"{GEMINI_MODEL} (face check)", tokens_in, tokens_out, 0, cost, task=AMBIGUOUS_TASK)
        except Exception as e:  # noqa: BLE001
            log.warning("Could not record the ambiguous face check's usage (%s).", type(e).__name__)


def detect_human_faces(
    img: np.ndarray,
    threshold: float = FACE_PRIVACY_SKIN_THRESHOLD,
    status: Optional[dict] = None,
    art_like: bool = False,
) -> List[Tuple[int, int, int, int]]:
    """
    Detects bounding boxes of living human faces in an image.
    Uses multi-stage detection:
    1. Cognitive Vision detection (catches distant pedestrians, turned profiles, crowd members), with
       FACE_VERIFY_CLOUD on only.
    2. YuNet neural face detection (local facial landmarks), then further passes for the
       faces it does not give (_further_faces).
    3. Every candidate, from either, narrowed to face proportions and verified against sculptures,
       carvings, ornaments and artwork; with FACE_VERIFY_CLOUD off, on this machine (_local_verdict).
       In an `art_like` photo (looks_like_art) the faces the local check keeps cannot be told from carved or
       painted ones: with FACE_VERIFY_CLOUD_AMBIGUOUS on, Gemini's paid tier is asked about each crop; off, or
       unanswered, they are blurred.
       The further passes keep fewer boxes in such a photo (_living_among_art).
    `status`, when given, gets "complete": False if a detector failed (the answer is then not cached), and
    "cloud_calls" / "cloud_cost_usd" for the ambiguous crops sent.
    """
    status = {} if status is None else status
    status["complete"] = True
    status.setdefault("cloud_calls", 0)
    status.setdefault("cloud_cost_usd", 0.0)
    if img is None or img.size == 0:
        return []

    H, W = img.shape[:2]

    # Stage 1: Cognitive Vision Detection, only with FACE_VERIFY_CLOUD on (the photo leaves the machine)
    cloud = cloud_verify()
    cognitive_boxes = _detect_faces_cognitive_gemini(img) if cloud else []
    if cognitive_boxes is None:
        cognitive_boxes, status["complete"] = [], False

    # Stage 2: YuNet Neural Face Detection. Each box keeps YuNet's score for the local verdict. On this machine a
    # photo that is not bright is looked at a second time with its brightest parts brought to white (_full_range), as
    # the further passes see it; a box is judged on the picture it was found in.
    thorough = thorough_check()
    bright = _full_range(img) if thorough else img
    yunet_candidates: list[tuple[tuple[int, int, int, int], float | None]] = []
    bright_candidates: list[Proposal] = []
    with _DETECTOR_LOCK:
        yunet = _get_yunet(W, H)
        yunet_ran = False
        if yunet is None:   # the model is missing or would not load: the cascade's answer is not a complete one
            status["complete"] = False

        if yunet is not None:
            try:
                for view, boxes in ((img, yunet_candidates), (bright, bright_candidates))[:1 if bright is img else 2]:
                    _, faces = yunet.detect(view)
                    yunet_ran = True
                    for f in _finite(faces):
                        x, y, w, h = map(int, f[:4])
                        if w >= 8 and h >= 8:
                            box = (max(0, x), max(0, y), min(W - max(0, x), w), min(H - max(0, y), h))
                            boxes.append((box, float(f[-1])))
            except Exception as e:
                log.warning("YuNet detection error (%s); falling back to cascade.", e)
                status["complete"] = False

        # Without the cloud, the cascade stands in only for a YuNet that could not run: after YuNet found
        # nothing, its boxes were all false (92 of 92 on the development photos: windows, trees, letters).
        if not yunet_candidates and not cognitive_boxes and (cloud or not yunet_ran):
            cascade = _get_cascade()
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            boxes = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(16, 16))
            for (x, y, w, h) in boxes:
                yunet_candidates.append(((int(x), int(y), int(w), int(h)), None))

    # Stage 3: Merge and Verify. A model-proposed box is verified exactly as a detector box is: accepted
    # unverified, a Gemini box on a plain mirror beside a gilded column became a flat grey oval that the
    # release gate blocked, and the regeneration reused the same photo (production Amber Room beat 7,
    # 2026-10-26). Boxes are first narrowed to face proportions (dev Roman photo 19, audit 2026-10-28).
    candidates: List[Tuple[int, int, int, int]] = []
    scores: list[float | None] = []
    for b, score in [*((b, None) for b in cognitive_boxes), *yunet_candidates]:
        b = _face_geometry(b, W, H)
        if b is None:
            continue
        bx, by, bw, bh = b
        bcx, bcy = bx + bw // 2, by + bh // 2
        covered = any(
            (gx <= bcx <= gx + gw and gy <= bcy <= gy + gh) or
            (bx <= gx + gw // 2 <= bx + bw and by <= gy + gh // 2 <= by + bh)
            for (gx, gy, gw, gh) in candidates
        )
        if not covered:  # a detector box on a face the model already proposed is one candidate, checked once
            candidates.append(b)
            scores.append(score)
    verified_faces = []
    ask_ambiguous = art_like and ambiguous_cloud()
    for b, score in zip(candidates, scores):
        verdict = _is_living_human_candidate(img, b) if cloud else _local_verdict(img, b, score)
        if verdict and ask_ambiguous:  # kept locally, in an art-like photo: a carving or a visitor?
            verdict = _ambiguous_cloud_verdict(img, b, status)
        if verdict is None:  # the check could not run: blurred anyway, and the result is not cached
            status["complete"] = False
        if verdict is not False:
            verified_faces.append(b)
    if yunet_ran and thorough:
        further, ran = _further_faces(bright, verified_faces, bright_candidates, art_like)
        status["complete"] = status["complete"] and ran   # YuNet failed after the first pass: blurred, not cached
        if ask_ambiguous:
            answers = [_ambiguous_cloud_verdict(img, b, status) for b in further]
            status["complete"] = status["complete"] and None not in answers
            further = [b for b, verdict in zip(further, answers, strict=True) if verdict is not False]
        candidates, verified_faces = [*candidates, *further], [*verified_faces, *further]
    rejected = len(candidates) - len(verified_faces)
    if rejected:
        log.info("Face privacy: %d of %d candidate box(es) were not a living person's face.", rejected, len(candidates))

    # Stage 4: Deduplicate overlapping boxes
    deduped: List[Tuple[int, int, int, int]] = []
    for b in verified_faces:
        bx, by, bw, bh = b
        bcx, bcy = bx + bw // 2, by + bh // 2
        dup = False
        for db in deduped:
            dx, dy, dw, dh = db
            if dx <= bcx <= dx + dw and dy <= bcy <= dy + dh and abs(bw - dw) < 40 and abs(bh - dh) < 40:
                dup = True
                break
        if not dup:
            deduped.append(b)

    return deduped


# Soft-focus de-identification (audit 2026-10-28). The old blur used a Gaussian kernel as large as the box with
# sigma = kernel / 2, so the patch averaged to one flat colour, and a 15 px feather cap gave it a hard rim: a
# grey disc on the Amber Room's gilded wall (production beat 7) and grey ellipses on Roman photo 19. Now the face
# is resampled to about FACE_CELLS samples across (no eye, nose or mouth survives), the colour gradients of the
# face and its surroundings are kept, the photo's own grain is laid back over it, and the mask is feathered over
# a quarter of the box: it reads as a patch out of focus, not a cut-out.
FACE_CELLS = 6           # samples across the face's shorter side after the blur
FEATHER_FRACTION = 0.25  # of the padded box's shorter side


def _grain(region: np.ndarray, mask: np.ndarray, seed: int) -> np.ndarray:
    """Noise as strong as the fine grain of the photo around the face (none of the face's own detail)."""
    gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY).astype(np.float32)
    high = (gray - cv2.GaussianBlur(gray, (0, 0), 1.0))[mask < 0.05]
    sigma = float(np.median(np.abs(high - np.median(high)))) * 1.4826 if high.size > 50 else 2.0
    sigma = min(6.0, max(1.5, sigma))
    return np.random.default_rng(seed).normal(0.0, sigma, region.shape[:2]).astype(np.float32)


def blur_faces_on_image(
    img: np.ndarray,
    faces: List[Tuple[int, int, int, int]],
    pad_ratio: float = 0.30,
) -> np.ndarray:
    """
    De-identifies the given face boxes with a feathered elliptical soft focus: the face is resampled to a few
    samples across (its detail destroyed), its colour and the photo's grain are kept, and the edge is feathered
    over a quarter of the box. No mosaic, no flat disc.
    """
    if not faces:
        return img

    out = img.copy()
    H, W = out.shape[:2]

    for (x, y, w, h) in faces:
        # For small distant faces, expand padding so hair/shawl/cap is completely covered. Larger faces get 30%
        # (was 20%): a YuNet box stops at the mouth, and a soft edge left a white beard showing below it
        # (dev Roman photo 19 evidence render, 2026-10-28).
        pad_x = max(10, int(w * 0.35)) if min(w, h) < 60 else int(w * pad_ratio)
        pad_y = max(12, int(h * 0.40)) if min(w, h) < 60 else int(h * pad_ratio)
        x1 = max(0, x - pad_x)
        y1 = max(0, y - pad_y)
        x2 = min(W, x + w + pad_x)
        y2 = min(H, y + h + pad_y)

        fw = x2 - x1
        fh = y2 - y1
        if fw <= 8 or fh <= 8:
            continue

        # The box plus a margin: the feather fades into it, and the soft focus takes its colours from it too.
        m = max(4, int(min(fw, fh) * 0.5))
        X1, Y1, X2, Y2 = max(0, x1 - m), max(0, y1 - m), min(W, x2 + m), min(H, y2 + m)
        region = out[Y1:Y2, X1:X2]
        rh, rw = region.shape[:2]

        # Strength scales with the face: one sample per (shorter face side / FACE_CELLS) pixels.
        cell = max(2.0, min(w, h) / FACE_CELLS)
        small = cv2.resize(region, (max(1, round(rw / cell)), max(1, round(rh / cell))), interpolation=cv2.INTER_AREA)
        soft = cv2.resize(small, (rw, rh), interpolation=cv2.INTER_CUBIC).astype(np.float32)
        soft = cv2.GaussianBlur(soft, (0, 0), cell * 0.6)  # no cell edges

        feather = max(2.0, FEATHER_FRACTION * min(fw, fh))
        cx, cy = (x1 + x2) // 2 - X1, (y1 + y2) // 2 - Y1
        mask = np.zeros((rh, rw), dtype=np.float32)
        cv2.ellipse(mask, (cx, cy), (max(1, fw // 2), max(1, fh // 2)), 0, 0, 360, 1.0, -1)
        mask = cv2.GaussianBlur(mask, (0, 0), feather / 2.0)
        # The face box itself is always fully covered, whatever the feather.
        core = np.zeros_like(mask)
        cv2.ellipse(core, (x - X1 + w // 2, y - Y1 + h // 2), (max(1, int(w * 0.65)), max(1, int(h * 0.7))),
                    0, 0, 360, 1.0, -1)
        mask = np.maximum(mask, cv2.GaussianBlur(core, (0, 0), max(1.0, feather / 6.0)))

        soft += _grain(region, mask, seed=x * 7919 + y)[:, :, None]
        blended = soft * mask[:, :, None] + region.astype(np.float32) * (1.0 - mask[:, :, None])
        out[Y1:Y2, X1:X2] = np.clip(blended, 0, 255).astype(np.uint8)

    return out


ARTWORK_WORDS = ("manuscript", "illuminat", "painting", "painted", "fresco", "mosaic", "engraving", "etching",
                 "woodcut", "lithograph", "drawing", "illustration", "miniature", "tapestry", "icon", "codex",
                 "skylitzes", "sketch", "watercolour", "watercolor", "oil on", "print by")


# A photo of figurative art (QF-50): its source record names an object that bears carved, cast, painted or glazed
# faces. Faces the local check keeps in it are the ones it cannot tell from art. Objects only, no venues: on the
# development photos, adding temple, church, museum and the like sent 117 visitors' crops to clear 32 carvings,
# against 33 visitors for 21 carvings with this list (docs/reviews/quality-fixes-2026-11/QF-50).
ART_LIKE_WORDS = ("relief", "carving", "carved", "sculpt", "statue", "figurine", "bust", "idol", "deity", "frieze",
                  "stained glass", "stained-glass", "gilded", "gilt", "ornament", "mask", "mannequin", "terracotta",
                  "terracota", "warrior", "coin")


def looks_like_art(image_path: Path) -> bool:
    """True when the photo's source record names figurative art in it (ART_LIKE_WORDS, ARTWORK_WORDS): a face the
    local check keeps there may be carved or painted. Not artwork itself (is_artwork): its living visitors are still
    blurred."""
    text = _record_text(_source_record(Path(image_path)) or {})
    return any(word in text for word in (*ART_LIKE_WORDS, *ARTWORK_WORDS))


def _record_text(record: dict) -> str:
    """The record's title, description and categories, in lower case."""
    return " ".join([*(str(record.get(k) or "") for k in ("title", "description")),
                     *(record.get("categories") or [])]).lower()


def _source_record(image_path: Path) -> dict | None:
    """The credits.json record of the image, or of the original a derived copy was made from; None without one."""
    import json

    from .lineage import sidecar
    for _ in range(4):  # a derived copy (upscaled, cropped) is judged by the original it was made from
        try:
            sources = json.loads(sidecar(image_path).read_text(encoding="utf-8")).get("sources") or []
        except (OSError, ValueError, AttributeError):
            break
        if len(sources) != 1:
            break
        image_path = Path(sources[0]["path"])
    for credits in (image_path.parent / "credits.json", image_path.parent.parent / "credits.json"):
        from .credits import pool_images
        for record in pool_images(credits):
            if record.get("file") == image_path.name:
                return record
    return None


def is_artwork(image_path: Path) -> bool:
    """True when the image's own source record says it is artwork, or dates it before photography
    could show living people (before 1880). Its figures are not real people to protect, and blurring
    them damages the historical image (12th-century Madrid Skylitzes faces were blurred). A dated photograph whose
    record only mentions an artwork is not one (_photograph): the 1965 photo of "a man with some manuscripts" went out
    with his face."""
    record = _source_record(Path(image_path))
    if record is None:
        return False
    year = record.get("year")
    if isinstance(year, int) and year < 1880:
        return True
    text = _record_text(record)
    return any(word in text for word in ARTWORK_WORDS) and not _photograph(record, text)


# A category of artworks ("1895 paintings", "Engravings of Rome"), not of what stands in a photo ("... Manuscript
# Library", "Illuminated buildings").
_ARTWORKS = re.compile(r"\b(manuscripts|paintings|frescoe?s|mosaics|engravings|etchings|woodcuts|lithographs|drawings|"
                       r"illustrations|miniatures|tapestries|icons|codices|sketches|watercolou?rs|prints)\b")


def _photograph(record: dict, text: str) -> bool:
    """True when the record dates the picture to the age of photography and names it a photo or the camera it was taken
    with, and is not about an artwork: its title and description do not open with one ("Mosaic in the Amber Room"),
    and no category files it among artworks or as a reproduction of one (PD-Art)."""
    categories = " ; ".join(record.get("categories") or []).lower()
    return (isinstance(record.get("year"), int) and ("photo" in text or "taken with" in text)
            and "pd-art" not in categories and not _ARTWORKS.search(categories)
            and not any(word in " ".join(re.findall(r"\w+", str(record.get(k) or "").lower().removeprefix("file:"))[:4])
                        for k in ("title", "description") for word in ARTWORK_WORDS))


def blur_human_faces(
    image_path: Path,
    output_path: Optional[Path] = None,
    threshold: float = FACE_PRIVACY_SKIN_THRESHOLD,
) -> Path:
    """
    Inspects image at `image_path`. If living human faces are detected,
    creates an anonymized version with blurred faces.
    Returns path to anonymized image (cached or saved to output_path).
    If no human faces are present or feature is disabled, returns original path.
    """
    image_path = Path(image_path)
    if not FACE_PRIVACY_ENABLED or not image_path.exists():
        return image_path
    if is_artwork(image_path):
        log.info("Face privacy skipped for %s: its source record marks it as artwork.", image_path.name)
        return image_path

    # Check cache if output_path not explicitly specified
    cache_file = _cache_path(image_path) if output_path is None else Path(output_path).with_suffix(".png")
    if cache_file.exists():
        return cache_file
    if output_path is None and _no_faces_mark(cache_file).exists():
        return image_path
    if output_path is None and not thorough_check() and not cloud_verify():   # no thorough answer: the quick look's
        cache_file = _cache_path(image_path, quick=True)
        if cache_file.exists():
            return cache_file
        if _no_faces_mark(cache_file).exists():
            return image_path

    img = cv2.imread(str(image_path))
    if img is None:
        log.warning("Could not read image %s for face privacy check", image_path)
        return image_path

    status: dict = {}
    faces = detect_human_faces(img, threshold=threshold, status=status, art_like=looks_like_art(image_path))
    if status.get("cloud_calls"):
        log.info("Face privacy for %s: %d ambiguous face crop(s) checked by Gemini, $%.4f.", image_path.name,
                 status["cloud_calls"], status["cloud_cost_usd"])
    if not faces:
        if status["complete"] and output_path is None:
            try:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                _no_faces_mark(cache_file).touch()
            except OSError as e:   # only a saving: the photo is looked at again next time
                log.warning("Face privacy: the check of %s could not be recorded (%s).", image_path.name, e)
        return image_path

    log.info("Detected and blurred %d human face(s) in %s", len(faces), image_path.name)
    blurred = blur_faces_on_image(img, faces)

    if not status["complete"] and output_path is None:
        # A detector failed (a Gemini timeout): this copy serves this run only, and the photo is looked at
        # again next time. Cached, a timeout's detector-only answer was reused for good (audit 2026-10-28).
        cache_file = cache_file.with_name(f"{cache_file.stem}_partial.png")  # never read back as a cache
        log.info("Face privacy for %s ran without every detector; its copy is not cached.", image_path.name)
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    # Whole or not at all: a copy cut short by a stop would be reused for good (its key no longer changes).
    unfinished = cache_file.with_name(f"{cache_file.stem}.{uuid.uuid4().hex[:8]}.tmp.png")
    try:
        if not cv2.imwrite(str(unfinished), blurred):
            raise OSError("Could not save the lossless privacy derivative")
    except OSError:
        unfinished.unlink(missing_ok=True)
        raise
    try:
        os.replace(unfinished, cache_file)
    except OSError as e:   # another process holds the finished copy open, or a scanner this one
        kept = cache_file if status["complete"] and cache_file.exists() else unfinished
        log.warning("Face privacy: the copy of %s could not be put in place (%s); using %s.", image_path.name, e,
                    kept.name)
        if kept is cache_file:
            with contextlib.suppress(OSError):
                unfinished.unlink(missing_ok=True)
        return kept
    return cache_file


def anonymize_media(
    media_path: Path,
    output_path: Optional[Path] = None,
) -> Path:
    """
    Universal media privacy filter. For images, detects and blurs human faces.
    Non-image media or images without human faces are returned untouched.
    """
    media_path = Path(media_path)
    image_extensions = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
    if media_path.suffix.lower() in image_extensions:
        result = blur_human_faces(media_path, output_path=output_path)
        if Path(result).resolve() != media_path.resolve():
            from .lineage import record_derived
            record_derived(result, [media_path], "face_blur")
        return result
    return media_path


def anonymize_all(paths: List[Path]) -> List[Path]:
    """Applies human face de-identification across a list of media paths, in order.
    Each distinct file is checked once (a repeated path gets the same verdict), and
    separate files are checked in parallel; every file gets exactly the check it would alone."""
    from .run_cost import stage_context, submit_with_context

    paths = [Path(p) for p in paths]
    unique = list(dict.fromkeys(paths))
    with stage_context("checks"):
        if len(unique) <= 1:
            done = {p: anonymize_media(p) for p in unique}
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_PARALLEL_IMAGES, len(unique))) as pool:
                futs = [submit_with_context(pool, anonymize_media, p) for p in unique]
                done = dict(zip(unique, [f.result() for f in futs]))
    return [done[p] for p in paths]
