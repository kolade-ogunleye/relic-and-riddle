"""
src/parallax.py
===============
Camera moves for still images: a subpixel pan-and-zoom (Ken Burns), rigid, so stone and architecture never bend.

The result is a short clip per scene that the video composer cuts together. The 2.5D depth warp was removed for its
rubber-sheet deformation, and the depth model with it (decommission 2026-12-08: its depth map was computed per clip
and never read).

Falls back (available() == False) when OpenCV is missing; the composer then uses its flat zoom-and-pan.
"""

import logging
import subprocess
import time
from functools import lru_cache, partial
from pathlib import Path
from typing import Any, Optional, Set, Union

from .config import VIDEO_FPS, VIDEO_HEIGHT, VIDEO_WIDTH
from .footage import window_top

log = logging.getLogger(__name__)

OVERSCAN = 1.18          # source crop is larger than the frame so moves never reveal edges

# (zoom_in, shift_x, shift_y) per preset; shifts are in output pixels at full parallax.
PRESETS = {
    "push": (0.10, 0.0, 0.0),
    "drift_left": (0.04, -70.0, 0.0),
    "drift_right": (0.04, 70.0, 0.0),
    "rise": (0.05, 0.0, -60.0),
    "pull": (-0.08, 0.0, 0.0),
    "hook": (0.16, 0.0, 0.0),
    "macro": (0.35, 0.0, 0.0),
}
SEQUENCE = ["drift_left", "rise", "drift_right", "pull", "drift_left", "push", "drift_right", "rise"]
# The opening shot moves from its first frame (Meta's Creator assistant, 2026-10-28: "the opening shot stays
# relatively still for the first three seconds; viewers decide in under two"). Every other shot eases in and
# out (smoothstep), which starts at rest: half a second into the hook's ~4.2 s clip it had done 4% of its move.
# The opening's own move (HOOK_PRESET, a stronger push) eases out only: fastest at frame 0, 22% done by then.
HOOK_PRESET = "hook"
MACRO = "macro"           # a shot held over its next line (fit_to_lines): still_camera's deeper push, when it is drawn here


def ease(t: float, lead: bool = False) -> float:
    """Share of the move done at `t` (0-1): smoothstep, or for the opening shot (`lead`) an ease-out that
    starts at full speed (twice the average) and settles at the end."""
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 2 if lead else t * t * (3 - 2 * t)


def available() -> bool:
    try:
        import cv2  # noqa: F401
    except ImportError:
        return False
    return True


def _place(start: int, span: int, size: int, box, axis: int) -> int:
    """Where a crop window of `span` px starts along one axis of a `size` px picture: `start` (the centred window)
    without a subject `box` (0-1, x0 y0 x1 y1), else centred on the box and held inside the picture, which keeps the
    whole box when it fits and as much of it as the window can hold when it does not (Q-01)."""
    if box is None:
        return start
    centre = (box[axis] + box[axis + 2]) / 2 * size
    return int(round(min(max(0.0, centre - span / 2), size - span)))


def _cover_box(rgb, out_w: int, out_h: int, box=None) -> tuple[int, int, int, int]:
    """The window (x, y, width, height, in the picture's px) _cover_crop shows; `box` (chosen_box) moves it."""
    import cv2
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
            return x0_sub, y0, crop_w, crop_h
        return x0, 0, cw, h
    cw, ch = w, int(w / target)
    return (w - cw) // 2, _place((h - ch) // 2, ch, h, box, 1), cw, ch


def _cover_crop(rgb, out_w: int, out_h: int, box=None):
    """The picture cropped to the frame's shape; `box` (chosen_box) moves the window onto it."""
    import cv2
    x, y, w, h = _cover_box(rgb, out_w, out_h, box)
    return cv2.resize(rgb[y:y + h, x:x + w], (out_w, out_h), interpolation=cv2.INTER_LANCZOS4)


def rest_window(rgb, variant: int = 0, box=None) -> tuple[float, float, float, float]:
    """What the camera shows of the picture at zoom 1 (x0, y0, x1, y1 in its px): the middle 1 / OVERSCAN of the
    working picture render_clip makes, on the part a photo's `variant`-th repeat uses (repeat_crop)."""
    bw, bh = int(VIDEO_WIDTH * OVERSCAN), int(VIDEO_HEIGHT * OVERSCAN)
    x, y, w, h = (float(v) for v in _cover_box(rgb, bw, bh, box))
    fx = fy = 0.5
    size = 1.0
    if variant > 0:
        size = 1 / REPEAT_ZOOM
        fx, fy = (min(max(f, size / 2), 1 - size / 2) for f in REPEAT_FOCUS[(variant - 1) % len(REPEAT_FOCUS)])
    size /= OVERSCAN
    return x + (fx - size / 2) * w, y + (fy - size / 2) * h, x + (fx + size / 2) * w, y + (fy + size / 2) * h


@lru_cache(maxsize=2)
def _still(path: str, _size: int, _mtime: int):
    """(the picture as RGB, upright; its own area without a scan's margin: photo_focus.picture_area), kept for the
    several moves one picture is planned for; None when it cannot be read."""
    import cv2
    from PIL import Image

    from .photo_focus import picture_area
    bgr = cv2.imread(path, cv2.IMREAD_COLOR)
    if bgr is None:
        return None
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    return rgb, picture_area(Image.fromarray(rgb))


def _today(path: Path, preset: str, variant: int = 0, box=None):
    """(the picture, its area, today's window at zoom 1, the zoom at the start and the end, the window's travel in
    source px) for one move, or None when the picture cannot be read."""
    st = Path(path).stat()
    still = _still(str(path), st.st_size, st.st_mtime_ns)
    if still is None:
        return None
    rgb, area = still
    if preset == MACRO:       # a held shot's own move starts on the whole covering window (still_camera's macro)
        x, y, cw, ch = _cover_box(rgb, VIDEO_WIDTH, VIDEO_HEIGHT, box)
        rest = (float(x), float(y), float(x + cw), float(y + ch))
    else:
        rest = rest_window(rgb, variant, box)
    amount, sx, sy = PRESETS[preset]
    unit = (rest[2] - rest[0]) / VIDEO_WIDTH
    return rgb, area, rest, (1.0, 1.0 + amount) if amount > 0 else (1.0 - amount, 1.0), (sx * unit, sy * unit)


def today_ends(rest, zoom, pan) -> list[tuple[float, float, float, float]]:
    """Today's window at the start and the end of the move (source px), from _today."""
    ends = []
    for end, z in enumerate(zoom):
        w, h = (rest[2] - rest[0]) / z, (rest[3] - rest[1]) / z
        x = (rest[0] + rest[2]) / 2 + (end - 0.5) * pan[0] - w / 2
        y = (rest[1] + rest[3]) / 2 + (end - 0.5) * pan[1] - h / 2
        ends.append((x, y, x + w, y + h))
    return ends


def view_for(path: Path, line: str, title: str, preset: str, variant: int = 0, box=None, wanted: list | None = None,
             focus: dict | None = None) -> dict[str, Any] | None:
    """The camera's first and last window on the picture that hold what counts in it (photo_focus.plan), for
    render_clip's `view`; None where today's window stands. `wanted`: what to hold, else photo_focus.holds of `focus`
    for this line and title. Only a head is shown as a band on the ground: a wide thing the line names ("mountain",
    behind the site) that no window holds gives way to the picture's head, else to today's window, which fills the
    frame (rc100 for the opening, rc104 for every shot)."""
    from . import photo_focus as pf
    wanted = pf.holds(focus, line, title) if wanted is None else wanted
    today = _today(path, preset, variant, box) if wanted else None
    if today is None:
        return None
    rgb, area, rest, zoom, pan = today

    def plan(holds: list) -> dict[str, Any] | None:
        return pf.plan((rgb.shape[1], rgb.shape[0]), (VIDEO_WIDTH, VIDEO_HEIGHT), rest, zoom, pan, holds,
                       [r["box"] for r in (focus or {}).get("heads") or []], area)
    view = plan(wanted)
    if view and view["ground"] and view["kind"] == "named":
        wanted = [h for h in wanted if h["kind"] != "named"]
        view = plan(wanted) if any(h["kind"] == "head" for h in wanted) else None
    return view


SAME_WINDOW = 0.7         # of overlap (IoU): two shots in a row over one map must differ by more


def _map_view(p: Path, line: str, title: str, preset: str, variant: int, focus,
              last: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The view over an old map (photo_focus.plan_map): the place the line names, else the land the title is about, else
    its most telling part, filling the 9:16 frame. None for every other picture, and in 16:9. `last`: the view of the
    shot before when that shows the same map: the first other window is taken (the tall one instead of the close one,
    then the next part), else the same way back."""
    from . import photo_focus as pf
    if not (focus or {}).get("map") or VIDEO_WIDTH >= VIDEO_HEIGHT:
        return None
    wanted = pf.map_holds(focus, line, title)
    today = _today(p, preset, variant) if wanted else None
    if today is None:
        return None
    rgb, area, rest, zoom, pan = today
    h, w = rgb.shape[:2]
    box = (focus.get("drawing") or {}).get("box")
    drawing = (box[0] * w, box[1] * h, box[2] * w, box[3] * h) if box else area

    def plan(first: int, closer: bool) -> dict[str, Any] | None:
        return pf.plan_map((w, h), (VIDEO_WIDTH, VIDEO_HEIGHT), rest, zoom, pan, wanted[first:],
                           [o["box"] for o in focus.get("ornaments") or []], drawing, area[3], closer)
    view = plan(0, True)
    if last is None or view is None:
        return view
    from .picture_coverage import iou
    for n in range(len(wanted)):
        for closer in (True, False):
            other = plan(n, closer)
            if other and max(iou(other[e], last["end"]) for e in ("start", "end")) <= SAME_WINDOW:
                return other
    return {**view, "start": last["end"], "end": last["start"]}


def framed(p: Path, line: str, title: str, preset: str, variant: int, chosen, beat: int = 0,
           last: dict[str, Any] | None = None):
    """(box, view) of a still: a reviewed region first, then what counts in the picture (photo_focus), then the window
    chosen for the line (`chosen()`: chosen_box), moved onto the telling part when that part is in it. The render and
    the plan's check of a crop against its photograph (shown_windows) both read this. `last`: the view of the shot
    before when it shows the same picture."""
    from . import foreground, photo_focus as pf, subject_region
    if foreground.prepared(p):
        return None, foreground.camera_view(p)
    box = None
    try:
        rec = subject_region.region(p)
        if subject_region.trusted(rec):
            wanted = [{"kind": "telling", "box": tuple(rec["box"]), "name": "the reviewed region"}]
            view = view_for(p, line, title, preset, variant, list(rec["box"]), wanted)
            if view:
                return list(rec["box"]), view
        focus = pf.of(p, title=title)
        view = _map_view(p, line, title, preset, variant, focus, last)
        if view:
            if beat:
                log.info("Window for beat %d (%s): over the map, %s.", beat, p.name, view["name"])
            return None, view
        if len((focus or {}).get("heads") or []) > 1:   # which of them the line is about: the look at the windows
            box = chosen()
        wanted = pf.holds(focus, line, title, box)
        if any(h["kind"] != "telling" for h in wanted):
            view = view_for(p, line, title, preset, variant, box, wanted, focus)
            if view:
                if beat:
                    log.info("Window for beat %d (%s): holds %s%s%s.", beat, p.name, view["name"],
                             ", on the ground" if view["ground"] else "",
                             f"; {view['cuts']} other head(s) at its edge" if view["cuts"] else "")
                return box, view
    except Exception as e:  # noqa: BLE001 - the window is a choice: today's stands
        log.warning("Window for %s not planned (%s).", p.name, e)
        wanted, focus = [], None
    box = box or chosen()
    told = [h for h in wanted if h["kind"] == "telling" and (
        box is None or box[0] <= (h["box"][0] + h["box"][2]) / 2 <= box[2])]
    return box, view_for(p, line, title, preset, variant, box, told, focus) if told else None


def shown_windows(p: Path, line: str, title: str, strip: Path, held: bool = False) -> list[tuple[float, ...]]:
    """What a still shows at the start and the end of its shot (fractions of the picture), for every move it may get:
    a beat's place in the plan, and so its move, may still change. `held`: the shot is held over another line too
    (fit_to_lines' macro drift). The look at the windows for its line is the render's own (kept: asked once)."""
    p = Path(p)
    known: list = []

    def chosen():
        if not known:
            known.append(chosen_box(p, line, strip))
        return known[0]
    out = []
    for preset in PRESETS:
        if preset == MACRO and not held:
            continue
        box, view = framed(p, line, title, preset, 0, chosen)
        today = _today(p, preset, 0, box)
        if today is None:
            return []
        rgb, _area, rest, zoom, pan = today
        h, w = rgb.shape[:2]
        if view:
            ends = [view["start"], view["end"]]
            if abs(ends[1][0] - ends[0][0]) > 0.2 * (ends[0][2] - ends[0][0]):    # along a map: what lies between too
                ends.append(tuple((a + b) / 2 for a, b in zip(*ends, strict=True)))
        else:
            ends = today_ends(rest, zoom, pan)
        out += [(x0 / w, y0 / h, x1 / w, y1 / h) for x0, y0, x1, y1 in ends]
    return out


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


def _ground(width: int, height: int):
    import numpy as np

    from . import brand
    return np.full((height, width, 3), brand.INK, np.uint8)


def _view_base(rgb, view: dict, out_w: int):
    """The part of the picture a view's windows show, at the frame's own size for the closest of them (as the working
    picture of a move without a view is made), its scale, and its corner in the picture."""
    import cv2
    h, w = rgb.shape[:2]
    a, b = view["start"], view["end"]
    x0, y0 = max(0, int(min(a[0], b[0])) - 4), max(0, int(min(a[1], b[1])) - 4)
    x1, y1 = min(w, int(max(a[2], b[2])) + 5), min(h, int(max(a[3], b[3])) + 5)
    scale = out_w / min(a[2] - a[0], b[2] - b[0])
    size = (max(1, round((x1 - x0) * scale)), max(1, round((y1 - y0) * scale)))
    return cv2.resize(rgb[y0:y1, x0:x1], size, interpolation=cv2.INTER_LANCZOS4), size[0] / (x1 - x0), (x0, y0)


def _view_record(view: dict) -> dict[str, Any]:
    return {"start": [round(v, 1) for v in view["start"]], "end": [round(v, 1) for v in view["end"]],
            "holds": view["name"], "kind": view["kind"], "ground": view["ground"]}


@bounded_encode
def render_clip(image_path: Path, out_path: Path, duration: float, preset: str = "push",
                fps: int = VIDEO_FPS, size=(VIDEO_WIDTH, VIDEO_HEIGHT), variant: int = 0, box=None,
                view: dict | None = None) -> Path:
    """Renders a parallax clip of `duration` seconds from one still; `box` (chosen_box): the window it is shown
    through, else the centred crop. `view` (view_for): the first and last window themselves, every edge moving on a
    straight line between them; with a "ground", the picture is a band of that height on the plain ground."""
    import cv2
    import numpy as np

    out_w, out_h = size
    bw, bh = int(out_w * OVERSCAN), int(out_h * OVERSCAN)
    bgr = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if bgr is None:
        raise OSError(f"Cannot read {image_path}")
    if view:
        base, scale_b, (left, top) = _view_base(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), view, out_w)
        band = int(view.get("ground") or out_h)
        ground = _ground(out_w, out_h) if band < out_h else None
        band_top = window_top(band) if band < out_h else 0
        gx, gy = np.meshgrid((np.arange(out_w, dtype=np.float32) + 0.5) / out_w,
                             (np.arange(band, dtype=np.float32) + 0.5) / band)
    else:
        base = repeat_crop(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), bw, bh, variant, box)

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
            if view:
                x0, y0, x1, y1 = ((a + (b - a) * e) for a, b in zip(view["start"], view["end"], strict=True))
                frame = cv2.remap(base, np.float32(((x0 - left) + gx * (x1 - x0)) * scale_b - 0.5),
                                  np.float32(((y0 - top) + gy * (y1 - y0)) * scale_b - 0.5), cv2.INTER_CUBIC,
                                  borderMode=cv2.BORDER_REPLICATE)
                if ground is not None:
                    whole = ground.copy()
                    whole[band_top:band_top + band] = frame
                    frame = whole
                proc.stdin.write(frame.tobytes())
                continue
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
    record_derived(out_path, [image_path], "parallax", {"preset": preset, "duration": duration, "fps": fps, "variant": variant, "mode": "subpixel_optical_ken_burns",
                                                         **({"view": _view_record(view)} if view else {})})
    return out_path


def render_scenes(scenes, durations, work_dir: Path, transition: float,
                  exempt_indices: Optional[Any] = None, lines: list | None = None, title: str = "") -> Optional[list]:
    """Parallax clip per still (videos, gap reconstructions and macro drifts pass through). Returns new media list, or None if unavailable.
    `lines`: each scene's narration line, `title` the topic's: a photo is shown through the window that holds what
    they name in it, else its subject's head (photo_focus), else the one chosen for the line (chosen_box)."""
    if not available():
        log.info("Parallax unavailable (OpenCV missing); using flat camera moves.")
        return None
    from .typography import is_video
    from .image_presentation import full_image
    from concurrent.futures import ThreadPoolExecutor

    from . import foreground, photo_focus as pf
    from .checkpoints import Checkpoints, file_inputs
    from .lineage import sidecar

    exempt_set = set(exempt_indices or [])
    budget: dict = {}   # this render's crop looks (chosen_box): failures in a row and seconds waited
    work_dir.mkdir(parents=True, exist_ok=True)
    renderer = file_inputs([Path(__file__)])

    def clip_for(i, scene, duration, preset, variant=0, box=None, view=None):
        # A clip is reused (QA re-plan, resume) only for the same still, subject box, timing, move,
        # size and renderer, and only while it and its lineage record are intact.
        clip = work_dir / f"scene_{i + 1:02d}.mp4"
        inputs = {"image": file_inputs([Path(scene)]), "subject": box, "duration": duration, "preset": preset,
                  "fps": VIDEO_FPS, "size": [VIDEO_WIDTH, VIDEO_HEIGHT], "renderer": renderer, "variant": variant,
                  **({"view": _view_record(view)} if view else {})}
        checkpoint = Checkpoints(work_dir / "stage_cache" / clip.stem)
        if checkpoint.reusable("clip", inputs):
            return clip, False
        clip.unlink(missing_ok=True)   # a new file: the pass kept beside this one may link the old one (best_pass)
        render_clip(Path(scene), clip, duration, preset, variant=variant, **({"box": box} if box else {}),
                    **({"view": view} if view else {}))
        try:
            checkpoint.complete("clip", inputs, [clip, sidecar(clip)])
        except (OSError, ValueError) as e:  # caching is an optimisation; the fresh clip stands
            log.debug("Parallax clip %s not cached: %s", clip.name, e)
        return clip, True

    jobs = {}
    with ThreadPoolExecutor(max_workers=4) as pool:  # OpenCV/NumPy release the GIL while warping
        shown: dict = {}   # photo -> how many times it has been shown
        before: tuple[str, Any] = ("", None)   # the still of the shot before, and its view
        moved: dict = {}   # photo -> the moves it was shown with
        for i, (scene, dur) in enumerate(zip(scenes, durations)):
            p = Path(scene)
            is_reconstruction = p.stem.startswith(("gap_gen_", "gen_"))
            is_macro = i in exempt_set and not foreground.prepared(p)
            last, before = (before[1] if before[0] == str(p) else None), ("", None)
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
                    repeats = [m for m in PRESETS if m not in (HOOK_PRESET, MACRO)]
                    moves = ([m for m in repeats if m not in had and m != preset]
                             or [m for m in repeats if m not in had] or repeats)
                    preset = moves[(variant - 1 + i) % len(moves)]
                moved.setdefault(str(scene), []).append(preset)
                line = (lines[i] if lines and i < len(lines) else "") or ""
                strip = work_dir / f"scene_{i + 1:02d}.choices.jpg"
                box, view = framed(p, line, title, preset, variant,   # serial: its looks are asked one by one
                                   partial(chosen_box, p, line, strip, i + 1, budget), i + 1, last)
                before = (str(p), view)
                jobs[i] = pool.submit(clip_for, i, scene, dur + 3 * transition, preset, variant, box, view)
            elif is_macro and not is_video(p) and not is_reconstruction and not full_image(p):
                # a held shot's deeper push stays the composer's (still_camera) unless a head or a named part would
                # leave its window: then it is drawn here, from the same window on
                line = (lines[i] if lines and i < len(lines) else "") or ""
                focus = pf.of(p, title=title)
                held = [h for h in pf.holds(focus, line, title) if h["kind"] != "telling"]
                view = _map_view(p, line, title, MACRO, 0, focus, last) or (
                    view_for(p, line, title, MACRO, 0, None, held, focus) if held else None)
                before = (str(p), view)
                if view:
                    jobs[i] = pool.submit(clip_for, i, scene, dur + 3 * transition, MACRO, 0, None, view)
        results = {i: job.result() for i, job in jobs.items()}
        out = [results[i][0] if i in results else scene for i, scene in enumerate(scenes)]
    rendered = sum(1 for _, fresh in results.values() if fresh)
    log.info("Parallax scene clips: %d rendered, %d reused unchanged.", rendered, len(results) - rendered)
    return out
