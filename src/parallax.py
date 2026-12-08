"""
src/parallax.py
===============
Camera moves for still images: a subpixel pan-and-zoom (Ken Burns), rigid, so stone and architecture never bend.

Depth Anything V2 Small (Apache-2.0; the Base/Large weights are non-commercial) still estimates a per-pixel depth map
on the local GPU via ONNX Runtime + DirectML, but the frames no longer use it: the 2.5D mesh warp was removed for its
rubber-sheet deformation (render_clip). The result is a short clip per scene that the video composer cuts together.

Falls back (available() == False) when the model file or libraries are missing; the
composer then uses its flat zoom-and-pan.
"""

import logging
import subprocess
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional, Set, Union

from .config import BASE_DIR, VIDEO_FPS, VIDEO_HEIGHT, VIDEO_WIDTH

log = logging.getLogger(__name__)

MODEL_PATH = BASE_DIR / "tools" / "models" / "depth_anything_v2_small.onnx"
_INFERENCE_LOCK = threading.Lock()
OVERSCAN = 1.18          # source crop is larger than the frame so moves never reveal edges
_MEAN = (0.485, 0.456, 0.406)
_STD = (0.229, 0.224, 0.225)

# (zoom_in, shift_x, shift_y) per preset; shifts are in output pixels at full parallax.
PRESETS = {
    "push": (0.10, 0.0, 0.0),
    "drift_left": (0.04, -70.0, 0.0),
    "drift_right": (0.04, 70.0, 0.0),
    "rise": (0.05, 0.0, -60.0),
    "pull": (-0.08, 0.0, 0.0),
    "hook": (0.16, 0.0, 0.0),
}
SEQUENCE = ["drift_left", "rise", "drift_right", "pull", "drift_left", "push", "drift_right", "rise"]
# The opening shot moves from its first frame (Meta's Creator assistant, 2026-10-28: "the opening shot stays
# relatively still for the first three seconds; viewers decide in under two"). Every other shot eases in and
# out (smoothstep), which starts at rest: half a second into the hook's ~4.2 s clip it had done 4% of its move.
# The opening's own move (HOOK_PRESET, a stronger push) eases out only: fastest at frame 0, 22% done by then.
HOOK_PRESET = "hook"


def ease(t: float, lead: bool = False) -> float:
    """Share of the move done at `t` (0-1): smoothstep, or for the opening shot (`lead`) an ease-out that
    starts at full speed (twice the average) and settles at the end."""
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 2 if lead else t * t * (3 - 2 * t)


def available() -> bool:
    try:
        import cv2  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return MODEL_PATH.exists()


@lru_cache(maxsize=1)
def _session():
    from .onnx_session import create_session
    return create_session(MODEL_PATH)


def depth_map(rgb):
    """Relative depth in [0, 1] (1 = nearest) at the image's size, smoothed to avoid tearing."""
    import cv2
    import numpy as np

    h, w = rgb.shape[:2]
    scale = 518 / max(h, w)
    nh, nw = max(14, int(h * scale) // 14 * 14), max(14, int(w * scale) // 14 * 14)
    x = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
    x = (x - np.array(_MEAN, np.float32)) / np.array(_STD, np.float32)
    x = x.transpose(2, 0, 1)[None]
    # DirectML sessions crash (segfault) on concurrent run() calls; inference is quick,
    # so serialise it and keep only the frame warping parallel.
    with _INFERENCE_LOCK:
        out = _session().run(None, {"pixel_values": x})[0][0]
    d = cv2.resize(out, (w, h), interpolation=cv2.INTER_CUBIC)
    d = (d - d.min()) / max(1e-6, float(d.max() - d.min()))
    return cv2.GaussianBlur(d.astype(np.float32), (0, 0), sigmaX=max(2.0, w / 400))


def _place(start: int, span: int, size: int, box, axis: int) -> int:
    """Where a crop window of `span` px starts along one axis of a `size` px picture: `start` (the centred window)
    without a subject `box` (0-1, x0 y0 x1 y1), else centred on the box and held inside the picture, which keeps the
    whole box when it fits and as much of it as the window can hold when it does not (Q-01)."""
    if box is None:
        return start
    centre = (box[axis] + box[axis + 2]) / 2 * size
    return int(round(min(max(0.0, centre - span / 2), size - span)))


def _cover_crop(rgb, out_w: int, out_h: int, box=None):
    """The picture cropped to the frame's shape; `box` (chosen_box) moves the window onto it."""
    import cv2
    import numpy as np
    h, w = rgb.shape[:2]
    target = out_w / out_h
    if w / h > target:
        cw, ch = int(h * target), h
        x0 = _place((w - cw) // 2, cw, w, box, 0)
        # Saliency-grounded framing safeguard: if the upper portion is predominantly featureless sky
        # (low variance) while the lower portion contains the architectural relic/harbor, anchor lower
        # with moderate zoom so the subject is centered rather than cut off at the bottom edge.
        slice_rgb = rgb[:, x0:x0 + cw]
        gray = cv2.cvtColor(slice_rgb, cv2.COLOR_RGB2GRAY)
        top_std = float(gray[:int(h * 0.35), :].std())
        bot_std = float(gray[int(h * 0.60):, :].std())
        if top_std < 14.0 and bot_std > 22.0:
            zoom = 1.25
            crop_h = int(h / zoom)
            crop_w = int(cw / zoom)
            y0 = h - crop_h
            x0_sub = _place(max(0, min(w - crop_w, (w - crop_w) // 2)), crop_w, w, box, 0)
            return cv2.resize(rgb[y0:y0 + crop_h, x0_sub:x0_sub + crop_w], (out_w, out_h), interpolation=cv2.INTER_LANCZOS4)
        return cv2.resize(slice_rgb, (out_w, out_h), interpolation=cv2.INTER_LANCZOS4)
    else:
        cw, ch = w, int(w / target)
        x0, y0 = (w - cw) // 2, _place((h - ch) // 2, ch, h, box, 1)
        return cv2.resize(rgb[y0:y0 + ch, x0:x0 + cw], (out_w, out_h), interpolation=cv2.INTER_LANCZOS4)


def windows(w: int, h: int, target: float) -> tuple[list[int], int]:
    """The candidate 9:16 windows of a `w` x `h` picture wider than the frame (`target` = width / height): their
    left edges, evenly spaced over the whole width, an odd number of them so the middle one is always the centred
    crop's own ((w - cw) // 2): 3 (left, centre, right), or 5 for a picture at least three windows wide; and their
    width. None ([]) for a picture whose windows would differ by less than a quarter of one."""
    cw = int(h * target)
    if w - cw < cw // 4:
        return [], cw
    n = 5 if w >= 3 * cw else 3
    return [i * (w - cw) // (n - 1) for i in range(n)], cw


TILE = (288, 512)        # one window in the crop choice's strip (px), its letter in a LABEL px band above it
LABEL = 56
CROP_WAIT_MAX = 60.0     # s of crop looks a render may wait in all before it stops asking (an outage: the centre)
CROP_FAILS_MAX = 2       # consecutive failed looks after which a render stops asking


def chosen_box(path: Path, line: str, strip: Path, beat: int = 0, budget: dict | None = None):
    """The window a still is shown through (0-1 x0 y0 x1 y1 of the picture), for render_clip's `box`: a TRUSTED subject
    region (subject_region: a reviewed box) first, with no look; else, for a picture wider than the frame, the
    candidate window (windows) one light look chose as showing `line` (beat_images.crop_choice: each candidate drawn
    as the clip will show it, side by side in `strip`, lettered). A kept answer costs nothing and draws nothing;
    "none fits" is filed as a picture finding for `beat`. `budget` ({"fails", "waited"}, one per render): once
    CROP_FAILS_MAX looks in a row failed or CROP_WAIT_MAX s were spent on looks, no more are asked. None (the centred
    crop) when there is no line, no answer or nothing fits. Never raises."""
    try:
        import cv2
        from PIL import Image, ImageDraw, ImageFont

        from . import beat_images, subject_region as sr
        from .credits import sha256_file
        rec = sr.region(path)
        if sr.trusted(rec):
            return list(rec["box"])
        if not line.strip():
            return None
        bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
        h, w = bgr.shape[:2]
        size = (int(VIDEO_WIDTH * OVERSCAN), int(VIDEO_HEIGHT * OVERSCAN))
        starts, cw = windows(w, h, size[0] / size[1])
        if not starts:
            return None
        boxes = [[x0 / w, 0.0, (x0 + cw) / w, 1.0] for x0 in starts]
        key = beat_images.crop_key(sha256_file(Path(path)), line, size, (starts, cw, TILE, LABEL))
        got = beat_images.crop_cached(key, len(starts))
        if got is None:
            budget = budget if budget is not None else {}
            if (not beat_images.crop_can_ask() or budget.get("fails", 0) >= CROP_FAILS_MAX
                    or budget.get("waited", 0.0) >= CROP_WAIT_MAX):
                return None
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            board = Image.new("RGB", (len(starts) * (TILE[0] + 16) - 16, TILE[1] + LABEL), (0, 0, 0))
            draw = ImageDraw.Draw(board)
            font = ImageFont.load_default(size=40)
            for k, box in enumerate(boxes):
                shown = cv2.resize(_cover_crop(rgb, *size, box), TILE, interpolation=cv2.INTER_AREA)
                board.paste(Image.fromarray(shown), (k * (TILE[0] + 16), LABEL))
                draw.text((k * (TILE[0] + 16) + TILE[0] // 2, LABEL // 2), beat_images.CROP_LETTERS[k],
                          fill=(255, 220, 0), font=font, anchor="mm")
            Path(strip).parent.mkdir(parents=True, exist_ok=True)
            board.save(strip, "JPEG", quality=88)
            started = time.monotonic()
            got = beat_images.crop_choice(Path(strip), line, len(starts), key)
            budget["waited"] = budget.get("waited", 0.0) + time.monotonic() - started
            budget["fails"] = budget.get("fails", 0) + 1 if got is None else 0
            if got is None:
                return None
        log.info("Crop choice for beat %d (%s): window %s of %d%s (%s).", beat, Path(path).name, got["letter"],
                 len(starts), ", kept" if got["cached"] else "", got["reason"][:160])
        if got["window"] is None:
            from . import improve
            improve.note("video.picture_relevance", f"beat {beat}: '{line.strip()[:120]}': no 9:16 window of "
                         f"{Path(path).name} shows it (centred crop kept; {got['reason'][:160]})", source="crop_choice")
            return None
        return boxes[got["window"]]
    except Exception as e:  # noqa: BLE001 - the choice is a saving: the centred crop stands
        log.info("Crop choice for %s not made (%s).", Path(path).name, e)
        return None


REPEAT_ZOOM = 1.35  # a repeated photo is framed this much tighter, on another part of the picture
REPEAT_FOCUS = [(0.5, 0.36), (0.5, 0.64), (0.36, 0.5), (0.64, 0.5)]  # centres of the tighter frame, by repeat


def repeat_crop(rgb, out_w: int, out_h: int, variant: int, box=None):
    """The frame a photo's `variant`-th repeat uses: tighter, centred on another part of it, so a photo the
    story needs twice reads as a new shot (operator, 2026-10-25: beat 8 reused beat 1's frame exactly). `box`: the
    subject box the base crop keeps (_cover_crop)."""
    import cv2
    if variant <= 0:
        return _cover_crop(rgb, out_w, out_h, box)
    big_w, big_h = int(out_w * REPEAT_ZOOM), int(out_h * REPEAT_ZOOM)
    big = _cover_crop(rgb, big_w, big_h, box)
    fx, fy = REPEAT_FOCUS[(variant - 1) % len(REPEAT_FOCUS)]
    x0 = int(min(max(0, fx * big_w - out_w / 2), big_w - out_w))
    y0 = int(min(max(0, fy * big_h - out_h / 2), big_h - out_h))
    return cv2.resize(big[y0:y0 + out_h, x0:x0 + out_w], (out_w, out_h), interpolation=cv2.INTER_LANCZOS4)


def preset_for(index: int, total: int) -> str:
    """First and last shots push in (matching loop seam); the rest vary."""
    if index == 0 or index == total - 1:
        return "push"
    return SEQUENCE[(index - 1) % len(SEQUENCE)]


from .encoding import BT709_FLAGS, RGB_TO_BT709, X264_THREADS, bounded_encode


@bounded_encode
def render_clip(image_path: Path, out_path: Path, duration: float, preset: str = "push",
                fps: int = VIDEO_FPS, size=(VIDEO_WIDTH, VIDEO_HEIGHT), variant: int = 0, box=None) -> Path:
    """Renders a parallax clip of `duration` seconds from one still; `box` (chosen_box): the window it is shown
    through, else the centred crop."""
    import cv2
    import numpy as np

    out_w, out_h = size
    bw, bh = int(out_w * OVERSCAN), int(out_h * OVERSCAN)
    bgr = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if bgr is None:
        raise OSError(f"Cannot read {image_path}")
    base = repeat_crop(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), bw, bh, variant, box)
    depth = depth_map(base)

    zoom_amt, shift_x, shift_y = PRESETS[preset]
    ys, xs = np.mgrid[0:out_h, 0:out_w].astype(np.float32)
    u, v = xs - out_w / 2, ys - out_h / 2
    cx, cy = bw / 2, bh / 2
    s0 = 1.0 / OVERSCAN * (bw / out_w)  # output pixel -> base pixel at rest (fills the frame)

    # Pure Subpixel Optical Motion (Ken Burns):
    # Mathematical affine scale and pan using bicubic interpolation.
    # Completely eliminates 2.5D mesh displacement warping, preserving 100% rigid architectural
    # stone geometry and native photographic sharpness without rubber-sheet texture deformation.
    frames = max(2, int(round(duration * fps)))
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{out_w}x{out_h}",
         "-r", str(fps), "-i", "-", "-vf", RGB_TO_BT709, "-c:v", "libx264", "-preset", "fast", "-crf", "14",
         *X264_THREADS, *BT709_FLAGS, "-pix_fmt", "yuv420p", str(out_path)],
        stdin=subprocess.PIPE)
    try:
        for i in range(frames):
            t = i / (frames - 1)
            e = ease(t, lead=preset == HOOK_PRESET)
            z = 1.0 + zoom_amt * (e if zoom_amt > 0 else e - 1)
            scale = np.float32(s0 / np.maximum(z, 0.5))
            shift_x_t = np.float32(shift_x * (e - 0.5))
            shift_y_t = np.float32(shift_y * (e - 0.5))
            map_x = cx + u * scale + shift_x_t
            map_y = cy + v * scale + shift_y_t
            frame = cv2.remap(base, map_x, map_y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
        proc.wait(timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed encoding {out_path.name}")
    from .lineage import record_derived
    record_derived(out_path, [image_path], "parallax", {"preset": preset, "duration": duration, "fps": fps, "variant": variant, "mode": "subpixel_optical_ken_burns"})
    return out_path
    return out_path


def render_scenes(scenes, durations, work_dir: Path, transition: float,
                  exempt_indices: Optional[Any] = None, lines: list | None = None) -> Optional[list]:
    """Parallax clip per still (videos, gap reconstructions and macro drifts pass through). Returns new media list, or None if unavailable.
    `lines`: each scene's narration line; a wide photo is shown through the window chosen for it (chosen_box)."""
    if not available():
        log.info("Parallax unavailable (model or libraries missing); using flat camera moves.")
        return None
    from .typography import is_video
    from .image_presentation import full_image
    from concurrent.futures import ThreadPoolExecutor

    from .checkpoints import Checkpoints, file_inputs
    from .lineage import sidecar

    exempt_set = set(exempt_indices or [])
    budget: dict = {}   # this render's crop looks (chosen_box): failures in a row and seconds waited
    work_dir.mkdir(parents=True, exist_ok=True)
    _session()  # load the model once before the worker threads share it
    renderer = file_inputs([Path(__file__), MODEL_PATH])

    def clip_for(i, scene, duration, preset, variant=0, box=None):
        # A clip is reused (QA re-plan, resume) only for the same still, subject box, timing, move,
        # size and renderer, and only while it and its lineage record are intact.
        clip = work_dir / f"scene_{i + 1:02d}.mp4"
        inputs = {"image": file_inputs([Path(scene)]), "subject": box, "duration": duration, "preset": preset,
                  "fps": VIDEO_FPS, "size": [VIDEO_WIDTH, VIDEO_HEIGHT], "renderer": renderer, "variant": variant}
        checkpoint = Checkpoints(work_dir / "stage_cache" / clip.stem)
        if checkpoint.reusable("clip", inputs):
            return clip, False
        render_clip(Path(scene), clip, duration, preset, variant=variant, **({"box": box} if box else {}))
        try:
            checkpoint.complete("clip", inputs, [clip, sidecar(clip)])
        except (OSError, ValueError) as e:  # caching is an optimisation; the fresh clip stands
            log.debug("Parallax clip %s not cached: %s", clip.name, e)
        return clip, True

    jobs = {}
    with ThreadPoolExecutor(max_workers=4) as pool:  # OpenCV/NumPy release the GIL while warping
        shown: dict = {}   # photo -> how many times it has been shown
        moved: dict = {}   # photo -> the moves it was shown with
        for i, (scene, dur) in enumerate(zip(scenes, durations)):
            p = Path(scene)
            is_reconstruction = p.stem.startswith(("gap_gen_", "gen_"))
            is_macro = i in exempt_set
            if not is_video(p) and not is_reconstruction and not is_macro and not full_image(p):
                # A photo shown again gets another frame and a move it has not had, never the same shot twice
                # (Nazca, 2026-10-25: the repeat was reframed but rose as before).
                variant = shown.get(str(scene), 0)
                shown[str(scene)] = variant + 1
                # The opening shot's move starts at frame 0 (HOOK_PRESET); the composer's transitions still
                # follow preset_for, where it is a push.
                preset = HOOK_PRESET if i == 0 else preset_for(i, len(scenes))
                if variant:
                    had = ["push" if m == HOOK_PRESET else m for m in moved.get(str(scene), ())]  # a push too
                    repeats = [m for m in PRESETS if m != HOOK_PRESET]
                    moves = ([m for m in repeats if m not in had and m != preset]
                             or [m for m in repeats if m not in had] or repeats)
                    preset = moves[(variant - 1 + i) % len(moves)]
                moved.setdefault(str(scene), []).append(preset)
                line = (lines[i] if lines and i < len(lines) else "") or ""
                box = chosen_box(p, line, work_dir / f"scene_{i + 1:02d}.choices.jpg", i + 1, budget)   # serial
                jobs[i] = pool.submit(clip_for, i, scene, dur + 3 * transition, preset, variant, box)
        results = {i: job.result() for i, job in jobs.items()}
        out = [results[i][0] if i in results else scene for i, scene in enumerate(scenes)]
    rendered = sum(1 for _, fresh in results.values() if fresh)
    log.info("Parallax scene clips: %d rendered, %d reused unchanged.", rendered, len(results) - rendered)
    return out
