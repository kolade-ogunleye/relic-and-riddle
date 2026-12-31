"""Exclude foreground distractions while keeping the part the narration identifies in view."""
from __future__ import annotations

import json
from math import ceil, floor, gcd, isfinite
from pathlib import Path
from typing import Any

from PIL import Image

from . import config

Row = dict[str, Any]
Rect = tuple[int, int, int, int]
KINDS = ("none", "visitors", "photographer", "vehicle")
QUESTION = (
    "intruder: name a distracting foreground intrusion. Use visitors for modern bystanders or tourists, "
    "photographer for the photographer's shadow, reflection or body, vehicle for an unrelated vehicle, "
    "none for a clean view. Ignore tiny distant figures and people or vehicles that are themselves the subject. "
    "Include all distracting objects in one intruder_box. In needed_box include everything essential to show "
    "the sentence, including whole heads. For both boxes use [top, left, bottom, right] from 0 to 1000 "
    "relative to this image. Leave both lists empty for none."
)


def _box(coords: Any, width: int, height: int) -> Rect | None:
    """Round the two regions outwards to whole source pixels. Never clip a bad answer into range."""
    if (not isinstance(coords, list) or len(coords) != 4
            or any(type(v) not in (int, float) or not 0 <= v <= 1000 or not isfinite(v) for v in coords)):
        return None
    y, x, b, r = coords
    if x >= r or y >= b:
        return None
    return floor(x * width / 1000), floor(y * height / 1000), ceil(r * width / 1000), ceil(b * height / 1000)


def _position(low: int, high: int, start: int, end: int, span: int) -> int | None:
    # A margin on both sides of the subject leaves room for the camera's push.
    margin = ceil(0.08 * span)
    first = max(low, end + margin - span)
    last = min(high - span, start - margin)
    if first > last:
        return None
    return max(first, min(last, (start + end - span) // 2))


def window(size: tuple[int, int], out: tuple[int, int], avoid: Any, keep: Any, minimum: int) -> list[int]:
    """Largest native-pixel view of the requested aspect with the subject safely clear of the distraction."""
    w, h = size
    u, v = out
    if min(w, h, u, v) <= 0:
        return []
    intruder, subject = _box(avoid, w, h), _box(keep, w, h)
    if not intruder or not subject:
        return []
    x1, y1, x2, y2 = intruder
    left, top, right, bottom = subject
    pad_x, pad_y = ceil(w * 0.02), ceil(h * 0.02)
    dx, dy = u // gcd(u, v), v // gcd(u, v)
    best: list[int] = []
    # Every rectangle clear of another rectangle lies on at least one of its four sides.
    for a, b, c, d in ((0, 0, x1 - pad_x, h), (x2 + pad_x, 0, w, h),
                       (0, 0, w, y1 - pad_y), (0, y2 + pad_y, w, h)):
        units = min((c - a) // dx, (d - b) // dy)
        width, height = units * dx, units * dy
        if units <= 0 or width < minimum or best and width <= best[2] - best[0]:
            continue
        x = _position(a, c, left, right, width)
        y = _position(b, d, top, bottom, height)
        if x is not None and y is not None:
            best = [x, y, x + width, y + height]
    return best


def assess(path: Path, look: Row) -> Row | None:
    """None means the check was incomplete. An empty pixel list means this picture needs a replacement."""
    from .image_presentation import full_image

    kind = look.get("intruder")
    if kind not in KINDS:
        return None
    if kind == "none":
        return {"intruder": kind} if not look.get("intruder_box") else None
    blocked = {"intruder": kind, "pixels": []}
    try:
        if full_image(path):
            return blocked
        with Image.open(path) as image:
            # The checker receives the stored pixels. Never guess if a decoder could rotate the view.
            if image.getexif().get(274, 1) != 1:
                return blocked
            size = image.size
    except (OSError, ValueError, TypeError, KeyError):
        return blocked
    # Only the aspect controls the native source rectangle. Preview and final sizes share the same check.
    common = gcd(config.VIDEO_WIDTH, config.VIDEO_HEIGHT) or 1
    out = (config.VIDEO_WIDTH // common, config.VIDEO_HEIGHT // common)
    avoid, keep = look.get("intruder_box"), look.get("needed_box")
    pixels = window(size, out, avoid, keep, config.DETAIL_CROP_MIN_WIDTH)
    if not pixels:
        return blocked
    return {"intruder": kind, "intruder_box": avoid, "needed_box": keep, "pixels": pixels,
            "size": list(size), "output": list(out), "minimum": config.DETAIL_CROP_MIN_WIDTH}


def clear(frame: Any) -> bool:
    """Replay the geometry of the approved window from the coverage record, even after a restart."""
    if frame == {"intruder": "none"}:
        return True
    if not isinstance(frame, dict) or frame.get("intruder") not in KINDS[1:]:
        return False
    size, out, minimum = (frame.get(k) for k in ("size", "output", "minimum"))
    if not (type(minimum) is int and isinstance(size, list) and isinstance(out, list) and len(size) == len(out) == 2
            and all(type(n) is int and 0 < n <= 1_000_000 for n in [*size, *out, minimum])):
        return False
    pixels = window((size[0], size[1]), (out[0], out[1]), frame.get("intruder_box"),
                    frame.get("needed_box"), minimum)
    return bool(pixels and pixels == frame.get("pixels") and all(type(v) is int for v in frame["pixels"]))


def valid_for(path: Path, frame: Any) -> bool:
    return isinstance(frame, dict) and frame == assess(path, frame) and (not frame.get("pixels") or clear(frame))


# The crop leaves 8% on each edge for the move. A 1.10x push consumes less than 5% on each side.
CAMERA_ZOOM = 1.10


def prepared(path: Path) -> bool:
    """Only the private output tree made by render_frames needs the constrained move."""
    return Path(path).parent.parent.name == "clear_frames"


def camera_view(path: Path) -> Row:
    """Both ends of the move in the cleared picture, with no overscan, pan or secondary crop."""
    with Image.open(path) as image:
        w, h = image.size
    edge = (1 - 1 / CAMERA_ZOOM) / 2
    return {"name": "the required subject", "kind": "foreground", "ground": None, "cuts": 0,
            "start": (0, 0, w, h), "end": (w * edge, h * edge, w * (1 - edge), h * (1 - edge))}


def projection(path: Path, detail: bool) -> str:
    """Bind every step back to the source photo. A missing mapping cannot mean the full image."""
    from PIL import ImageOps

    from . import photo_focus
    from .checkpoints import fingerprint
    from .lineage import sidecar, source_chain

    try:
        chain = source_chain(path)
        if detail:
            record = json.loads(sidecar(path).read_bytes())
            if record.get("operation") != "detail_crop":
                return ""
        steps = 0
        while sidecar(path).is_file():
            steps += 1
            if steps > 6:
                return ""
            data = json.loads(sidecar(path).read_bytes())
            mapped = photo_focus._source(path)
            if not mapped or len(data["sources"]) != 1:
                return ""
            parent, view, settings = mapped
            if view and not (0 <= view[0] < view[2] <= 1 and 0 <= view[1] < view[3] <= 1):
                return ""
            if data["operation"] == "detail_crop":
                if not detail or not view or not all(type(x) in (int, float) for x in settings["box"]):
                    return ""
                # Recut the saved detail. Even a well-formed box can be for a different part of the photo.
                with Image.open(parent) as raw, Image.open(path) as crop:
                    source = ImageOps.exif_transpose(raw)
                    px = (round(view[0] * source.width), round(view[1] * source.height),
                          round(view[2] * source.width), round(view[3] * source.height))
                    if (crop.size != (px[2] - px[0], px[3] - px[1])
                            or crop.convert("RGB").tobytes() != source.crop(px).convert("RGB").tobytes()):
                        return ""
                detail = False
            path = parent
        return "" if detail else fingerprint([str(path.resolve()), chain])
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError, RecursionError):
        return ""


def render_frames(folder: Path, scenes: list[Path], record: Row) -> list[Path]:
    """Feed the cleared pixels to motion, parallax and flat fallback. Keep the plan and original credits intact."""
    from .credits import sha256_file
    from .lineage import record_derived, sidecar, source_chain

    result = list(scenes)
    for k, (source, row) in enumerate(zip(scenes, record["beats"], strict=True)):
        if not row.get("image"):
            continue
        if row["image"] == "detail" or "projection" in row:
            if not row.get("projection") or row["projection"] != projection(source, row["image"] == "detail"):
                raise ValueError(f"Beat {k + 1} lost its checked detail mapping.")
        if row.get("tier") == "operator":
            from .operator_photos import valid
            if not valid(row, k + 1) or sha256_file(source) != row.get("sha256"):
                raise ValueError("The selected photo changed")
            continue
        frame = row.get("foreground")
        if not clear(frame) or not valid_for(source, frame) or sha256_file(source) != row.get("sha256"):
            raise ValueError(f"Beat {k + 1} no longer has its checked picture and window.")
        if frame["intruder"] == "none":
            continue
        # A different crop or a repaired source must never overwrite a prior attempt's media.
        from .checkpoints import fingerprint
        key = fingerprint([k, frame, row["match_key"], str(source.resolve())])
        dest = Path(folder) / "clear_frames" / key[:24] / (source.stem + ".png")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(source) as image:
            clipped = image.crop(tuple(frame["pixels"])).convert("RGB")
        if dest.exists():
            with Image.open(dest) as saved:
                if saved.mode != "RGB" or saved.size != clipped.size or saved.tobytes() != clipped.tobytes():
                    raise ValueError(f"Beat {k + 1} lost its cleared pixels.")
        else:
            clipped.save(dest, format="PNG")
            record_derived(dest, [source], "foreground_crop", {"pixels": frame["pixels"]})
        # Photo focus projects its boxes through this record. Checking the file alone cannot prove the view.
        proof = json.loads(sidecar(dest).read_text(encoding="utf-8")) if sidecar(dest).is_file() else None
        if (not isinstance(proof, dict) or proof.get("operation") != "foreground_crop"
                or proof.get("sources") != [{"path": str(source.resolve()), "sha256": row["sha256"]}]
                or proof.get("settings") != {"pixels": frame["pixels"]}
                or not source_chain(dest)):
            raise ValueError(f"Beat {k + 1} lost its cleared picture's source.")
        result[k] = dest
    return result
