"""
src/picture_coverage.py
=======================
Every narrated line has a planned, honest visual (2026-11-02).

Renders failed the video check for "no photo for this beat": a line named something no approved photo showed, and
whatever stood under it was flagged. Two halves:

1. Before the voice (src/prevoice_lines.py) each sentence gets a planned visual class (VISUAL_CLASSES): a named
   subject needs a real photo of that very thing; a kind of thing takes a photo of the same kind and period; an
   abstract line (a number, time, comparison or question) is carried by a graphic or any topic photo.
2. At the render, a beat whose picture does not show its line is filled by the fallback cascade, in fixed order
   (TIERS): the exact photo, a photo of the same kind, a detail crop (punch-in) of one of the topic's strongest
   approved photos on a region not already shown, archive film, the locator map when the line names a place, one of
   our designed graphics, and last a labelled reconstruction (the existing image_gen path and its cap). Holding the
   previous shot (HELD) is what is left when nothing in the cascade could fill the beat; in a Reel, where the plan
   gate would refuse that hold, a declared stand-in (STAND_IN: a general view of the topic's own site) takes it.

The cascade follows the line's planned visual class (2026-11-02, illustration panel; src/scene_planner.fit_to_lines):
- named_subject: the exact photo, then a detail crop or archive film of the same subject, then a labelled
  illustration of that subject (only when the fact sheet gives physical descriptors, src/image_gen.spec_from_facts),
  then the map or a graphic, then a held shot. A same-kind photo is not used for a named subject: it would need an
  on-screen "COMPARABLE EXAMPLE" label, which the composer does not draw yet.
- kind_of_thing: the order above (TIERS), the illustration second to last.
- abstract: never an illustration.

Reliable depiction (operator, 2026-11-02): a named subject is illustrated only from an openly licensed reference
image of that very thing (src/image_gen.find_references). A beat that took an illustration carries its references
in its row ("illustration": {"references", "visual"}); a beat the illustration tier passed over carries why
("illustration_skipped"), e.g. no reference of the subject; why each reference was not shown as the exact photo
("references_not_shown"). The illustration's reason ("why_illustrated": a reconstruction, or every reference unfit
for the screen) is kept with it. A named subject's crop is located on the named feature (located_crop).

Which tier filled each beat is recorded in the run folder (COVERAGE_FILE), so the video check and the operator see
it: a beat a lower tier covered honestly is a warning, never a blocker (src/video_qa.coverage_severity), while a
beat showing a wrong or invented subject stays a blocker.
"""

import json
import logging
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from . import foreground, picture_sentence
from .picture_sentence import WORDS_FILE as WORDS_FILE
from .picture_sentence import _norm as _norm
from .picture_sentence import _voice_to_script as _voice_to_script
from .picture_sentence import _voice_words as _voice_words

log = logging.getLogger(__name__)

# ------------------------------------------------------------------ the per-line visual plan (before the voice)
NAMED_SUBJECT = "named_subject"   # needs a real photo of that very thing
KIND_OF_THING = "kind_of_thing"   # a photo of the same kind and period is honest
ABSTRACT = "abstract"             # nothing visible to identify: a graphic or a clearly identified topic photo
VISUAL_CLASSES = (NAMED_SUBJECT, KIND_OF_THING, ABSTRACT)

# ------------------------------------------------------------------ the fallback cascade (at the render)
EXACT = "exact"
OPERATOR = "operator"  # A requested photo still needs the final on-screen review, never a cascade downgrade.
SAME_KIND = "same_kind"
DETAIL_CROP = "detail_crop"
ARCHIVE_FILM = "archive_film"
MAP = "map"
GRAPHIC = "graphic"
RECONSTRUCTION = "reconstruction"
# In a Reel, where nothing above filled the beat and the held shot would be refused by the plan gate: a general view of
# the topic's own site or object, declared as one (src/scene_planner._stand_in, 2026-12-18).
STAND_IN = "stand_in"
TIERS = (EXACT, SAME_KIND, DETAIL_CROP, ARCHIVE_FILM, MAP, GRAPHIC, RECONSTRUCTION, STAND_IN)
LOWER_TIERS = TIERS[1:]
HELD = "held"            # beyond the cascade: the previous shot held on
UNJUDGED = "unjudged"    # no reliable decision for this frame against this sentence
COVERAGE_FILE = "beat_coverage.json"
DETAIL_OPERATION = "detail_crop"
DETAIL_DIR = "detail_crops"

# A punch-in: a window of the frame's shape, DETAIL_SCALE of the largest that fits the photo, at least
# config.DETAIL_CROP_MIN_WIDTH source pixels wide, overlapping any region already shown by at most DETAIL_MAX_IOU.
DETAIL_SCALE = 0.55
DETAIL_GRID = 4          # positions tried along each axis
DETAIL_MAX_IOU = 0.25


def tier_rank(tier: str) -> int:
    """Position in the cascade (0 = exact); HELD and UNJUDGED after every tier."""
    return TIERS.index(tier) if tier in TIERS else len(TIERS)


# ------------------------------------------------------------------ detail crops
Box = tuple[float, float, float, float]   # x0, y0, x1, y1 as fractions of the photo


def iou(a: Box, b: Box) -> float:
    """Intersection over union of two boxes (fractions)."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _detail(gray, box_px: tuple[int, int, int, int]) -> float:
    """How much there is to see in a region: the mean edge strength of its grayscale pixels."""
    from PIL import ImageFilter, ImageStat
    region = gray.crop(box_px).filter(ImageFilter.FIND_EDGES)
    return float(ImageStat.Stat(region).mean[0])


def like(region: Box, taken: Sequence[Box]) -> bool:
    """Whether a crop of `region` would look like one of the `taken` windows: more than DETAIL_MAX_IOU of overlap, as
    cut or as the camera shows a crop (its middle, at rest and at the end of a push)."""
    from .parallax import OVERSCAN
    cx, cy = (region[0] + region[2]) / 2, (region[1] + region[3]) / 2
    w, h = region[2] - region[0], region[3] - region[1]
    return any(iou((cx - w * k / 2, cy - h * k / 2, cx + w * k / 2, cy + h * k / 2), t) > DETAIL_MAX_IOU
               for k in (1.0, 1 / OVERSCAN, 1 / OVERSCAN / 1.16) for t in taken)


def choose_region(size: tuple[int, int], aspect: float, used: Sequence[Box], gray=None,
                  min_width: int = 0, focus: dict[str, Any] | None = None, line: str = "",
                  taken: Sequence[Box] = ()) -> Box | None:
    """The first of regions(): the punch-in window, None when there is none."""
    return next(iter(regions(size, aspect, used, gray, min_width, focus, line, taken)), None)


def regions(size: tuple[int, int], aspect: float, used: Sequence[Box], gray=None,
            min_width: int = 0, focus: dict[str, Any] | None = None, line: str = "",
            taken: Sequence[Box] = ()) -> Iterator[Box]:
    """The punch-in windows (fractions), best first: those with the most detail among DETAIL_GRID x DETAIL_GRID
    positions, of the frame's `aspect` (width / height), that overlap none of `used` by more than DETAIL_MAX_IOU;
    none when no window is wide enough (min_width source pixels) or every one repeats a region already shown. `focus`
    (src/photo_focus.of): a window round the head or the part `line` names comes first (rc97: by detail alone the
    chest of a statue was shown without its head), and no window cuts through a head of the subject. `taken`: what
    the photograph itself shows on another beat (parallax.shown_windows): a window like one of those is left out, and
    the other named parts and the telling part are tried before the detail alone (rc97 review: a photo and its own
    crop looked the same)."""
    from . import config, photo_focus
    w, h = size
    if w <= 0 or h <= 0 or aspect <= 0:
        return
    fit_w = min(w, h * aspect)
    cw = fit_w * DETAIL_SCALE
    ch = cw / aspect
    if cw < min_width or ch > h:
        return

    def free(box: Box) -> bool:
        return not any(iou(box, u) > DETAIL_MAX_IOU for u in used) and not like(box, taken)
    frame = (config.VIDEO_WIDTH, config.VIDEO_HEIGHT)
    fits = abs(aspect - frame[0] / frame[1]) < 0.01
    for box in photo_focus.crop_windows(focus, size, frame, cw, line, others=bool(taken)) if fits else []:
        if free(box):
            yield box
    found = []
    for i in range(DETAIL_GRID):
        for j in range(DETAIL_GRID):
            x0 = (w - cw) * i / max(1, DETAIL_GRID - 1)
            y0 = (h - ch) * j / max(1, DETAIL_GRID - 1)
            box = (x0 / w, y0 / h, (x0 + cw) / w, (y0 + ch) / h)
            if not free(box) or photo_focus.cuts_head(focus, box):
                continue
            score = _detail(gray, (int(x0), int(y0), int(x0 + cw), int(y0 + ch))) if gray is not None else 0.0
            # Ties (a flat picture, or no pixels given) keep the most central window.
            centred = -abs(box[0] + box[2] - 1) - abs(box[1] + box[3] - 1)
            found.append((round(score, 9), centred, box))
    yield from (box for _score, _centred, box in sorted(found, key=lambda f: (-f[0], -f[1])))


def detail_crop(photo: Path, out_dir: Path, used: Sequence[Box], aspect: float,
                min_width: int = 0, line: str = "", taken: Sequence[Box] = (), title: str = ""
                ) -> tuple[Path, Box] | None:
    """A punch-in of `photo` on a region not already shown (regions; `taken`: what the photograph itself shows on
    another beat, checked against what the camera will show of the crop as cut), saved under out_dir/DETAIL_DIR/<n>/
    with the photo's stem and a PNG extension, and a checked lineage record
    back to it (operation DETAIL_OPERATION). (path, box), or None when no region qualifies or the photo can't be read."""
    from PIL import Image, ImageOps

    from . import photo_focus
    from .image_presentation import full_image
    if full_image(photo):
        return None
    try:
        with Image.open(photo) as raw:
            im = ImageOps.exif_transpose(raw).convert("RGB")
    except (OSError, ValueError) as e:
        log.debug("Detail crop: %s unreadable (%s).", Path(photo).name, e)
        return None
    gray = im.convert("L").reduce(4) if min(im.size) >= 64 else im.convert("L")
    scale = gray.size[0] / im.size[0]
    # Scored on the reduced copy (cheap), in fractions, then cut from the full photo.
    for box in regions(gray.size, aspect, used, gray=gray, min_width=int(min_width * scale),
                       focus=photo_focus.of(photo, title=title), line=line, taken=taken):
        out = _save_crop(photo, im, box, out_dir, {})
        if out is None:
            return None
        if not taken or overlap(out, line, title, photo_focus.in_original(photo, taken)) <= DETAIL_MAX_IOU:
            return out, box
        discard_crop(out)
    return None


def _final_windows(path: Path, line: str, title: str, strip: Path, index: int, total: int, macro: bool
                   ) -> list[tuple[Box, float]]:
    """Ordinary motion and its flat fallback can be chosen independently on each shot."""
    from . import config, parallax, photo_focus, still_camera

    normal = parallax.shown_windows(path, line, title, strip, held=macro)
    if not normal:
        raise ValueError("The final photograph and detail need measurable camera windows.")
    size = config.VIDEO_WIDTH, config.VIDEO_HEIGHT
    flat = still_camera.flat_windows(path, index, total, macro, size)
    extent, *views = photo_focus.in_original(path, [(0, 0, 1, 1), *normal, *(box for box, _ in flat)])
    area = (extent[2] - extent[0]) * (extent[3] - extent[1])
    if not flat or area <= 0:
        raise ValueError("Missing flat camera or source window.")
    result = [(v, (v[2] - v[0]) * (v[3] - v[1])) for v in views[:len(normal)]]
    result.extend((v, area * least) for v, (_, least) in zip(views[len(normal):], flat, strict=True))
    return result


def final_overlap(scenes: list[Path], beats: list[dict[str, Any]], photo: int, detail: int, title: str,
                  work_dir: Path | None, held: Any) -> float:
    """An upper bound on intersection over union, including moves shorter than the camera preset."""
    def windows(i: int):
        path = Path(scenes[i])
        strip = Path(work_dir or path.parent) / "parallax" / f"scene_{i + 1:02d}.choices.jpg"
        return _final_windows(path, str(beats[i].get("text") or ""), title, strip, i, len(scenes), i in held)

    full, crop = windows(photo), windows(detail)
    peak = 0.
    for a, least_a in full:
        for b, least_b in crop:
            width = max(0., min(a[2], b[2]) - max(a[0], b[0]))
            height = max(0., min(a[3], b[3]) - max(a[1], b[1]))
            # The real intersection can only be smaller, and each real frame is at least its minimum area.
            common = width * height
            union = max(least_a, least_b, least_a + least_b - common)
            if union <= 0:
                raise ValueError("Empty camera window.")
            peak = max(peak, min(1., common / union))
    return peak


def overlap(crop: Path, line: str, title: str, taken: Sequence[Box]) -> float:
    """The most any window the camera shows of `crop` overlaps one of `taken` (both read as fractions of the photograph
    the crop's lineage starts from)."""
    from .parallax import shown_windows
    from .photo_focus import in_original
    seen = in_original(crop, shown_windows(crop, line, title, Path(crop).with_suffix(".choices.jpg")))
    return max((iou(a, b) for a in seen for b in taken), default=0.0)


# ------------------------------------------------------------------ located crops (named subjects, 2026-11-02)
# Operator refinement: a crop under a named-subject line must be OF the named thing. Its feature is located in the
# approved photo by a vision check (the callouts locator's schema and rule, src/callouts.Located: "high" confidence
# only, never a guess), the crop is cut around it, and a second look confirms the crop shows it; either check that
# cannot run, or answers otherwise, means no crop (fail closed). A crop chosen by detail alone (detail_crop) serves
# kind-of-thing and abstract lines only.
LOCATE_MARGIN = 1.6      # the crop spans this multiple of the located feature's extent (context around it)
LOCATE_SYSTEM = ("You locate one named feature in a photo for a history documentary. Say whether that exact feature "
                 "is visible and where: x, y as fractions of the width and height at its centre, w, h its extent as "
                 "fractions of the width and height. Use confidence \"high\" only when you are sure that exact feature "
                 "is what you point at; never guess. Return JSON with the fields label, visible, x, y, w, h, confidence.")


def locate_feature(photo: Path, subject: str, line: str = "") -> Box | None:
    """The named feature's box (fractions) in `photo`, from one vision call answered with src/callouts.Located;
    None unless it is visible with "high" confidence and a usable extent. Fails closed."""
    from . import free_llm
    from .callouts import Located
    from .llm import image_block
    try:
        if not free_llm.ready():
            return None
        prompt = f"Feature: {subject}" + (f"\nThe narration says: {line}" if line else "")
        v = free_llm.structured(LOCATE_SYSTEM, [prompt, image_block(Path(photo), 1024)], Located, role="checker",
                                task_class="light")
    except Exception as e:  # noqa: BLE001 - a locator that cannot run locates nothing
        log.info("Feature locator for %s could not run (%s).", Path(photo).name, e)
        return None
    if not isinstance(v, Located) or not v.visible or v.confidence != "high":
        return None
    w, h = max(0.0, min(1.0, float(v.w))), max(0.0, min(1.0, float(v.h)))
    if w <= 0 or h <= 0 or not (0.0 <= v.x <= 1.0 and 0.0 <= v.y <= 1.0):
        return None
    return (max(0.0, v.x - w / 2), max(0.0, v.y - h / 2), min(1.0, v.x + w / 2), min(1.0, v.y + h / 2))


def crop_shows(crop: Path, subject: str) -> bool:
    """The second check: a look at the crop itself says it shows `subject` (src/beat_images.picture_look). A look
    that could not run is a no."""
    from .beat_images import picture_look
    try:
        look = picture_look(Path(crop), subject)
    except (OSError, ValueError):
        return False
    return bool(look.get("checked") and look.get("shows") and not look.get("burned_in_text"))


def window_around(size: tuple[int, int], feature: Box, aspect: float, min_width: int = 0) -> Box | None:
    """A window of the frame's `aspect` centred on `feature` (fractions), LOCATE_MARGIN times its extent, inside
    the photo; None when it would be narrower than min_width source px or could not hold the whole feature."""
    w, h = size
    if w <= 0 or h <= 0 or aspect <= 0:
        return None
    fw, fh = (feature[2] - feature[0]) * w, (feature[3] - feature[1]) * h
    cw = max(fw * LOCATE_MARGIN, fh * LOCATE_MARGIN * aspect, float(min_width))
    ch = cw / aspect
    shrink = min(1.0, w / cw, h / ch)
    cw, ch = cw * shrink, ch * shrink
    if cw < min_width or cw < fw or ch < fh:
        return None
    cx, cy = (feature[0] + feature[2]) / 2 * w, (feature[1] + feature[3]) / 2 * h
    x0, y0 = min(max(0.0, cx - cw / 2), w - cw), min(max(0.0, cy - ch / 2), h - ch)
    return (x0 / w, y0 / h, (x0 + cw) / w, (y0 + ch) / h)


def _save_crop(photo: Path, im, box: Box, out_dir: Path, settings: dict[str, Any]) -> Path | None:
    from .lineage import record_derived
    px = (round(box[0] * im.size[0]), round(box[1] * im.size[1]), round(box[2] * im.size[0]), round(box[3] * im.size[1]))
    n = 1
    while (Path(out_dir) / DETAIL_DIR / str(n) / Path(photo).with_suffix(".png").name).exists():
        n += 1
    out = Path(out_dir) / DETAIL_DIR / str(n) / Path(photo).with_suffix(".png").name
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        im.crop(px).save(out, "PNG")
        # Use the exact pixels cut, including rounding on large photographs.
        extent = [v / im.size[i % 2] for i, v in enumerate(px)]
        record_derived(out, [photo], DETAIL_OPERATION, {"box": extent, **settings})
    except (OSError, ValueError) as e:
        log.debug("Crop of %s not saved (%s).", Path(photo).name, e)
        return None
    return out


def located_crop(photo: Path, out_dir: Path, used: Sequence[Box], aspect: float, subject: str, line: str = "",
                 min_width: int = 0, locate=None, confirm=None, taken: Sequence[Box] = (), title: str = ""
                 ) -> tuple[Path, Box] | None:
    """A crop of `photo` around the named feature (locate_feature, then window_around), not repeating a region
    already shown (`taken`: by the photograph itself on another beat), that a second look confirms shows it
    (crop_shows); (path, box) or None. `locate` / `confirm`
    replace the two checks (tests). A crop the second look rejects is removed."""
    from PIL import Image, ImageOps
    locate = locate or locate_feature
    confirm = confirm or crop_shows
    from .image_presentation import full_image
    if full_image(photo):
        return None
    try:
        with Image.open(photo) as raw:
            im = ImageOps.exif_transpose(raw).convert("RGB")
    except (OSError, ValueError):
        return None
    feature = locate(Path(photo), subject, line)
    if feature is None:
        return None
    box = window_around(im.size, feature, aspect, min_width)
    if box is None or any(iou(box, u) > DETAIL_MAX_IOU for u in used):
        return None
    out = _save_crop(photo, im, box, out_dir, {"located": subject, "feature": [round(x, 4) for x in feature]})
    if out is None:
        return None
    from .photo_focus import in_original
    if taken and overlap(out, line, title, in_original(photo, taken)) > DETAIL_MAX_IOU:   # the photo itself shows it
        discard_crop(out)
        return None
    if not confirm(out, subject):
        log.info("Located crop of %s does not show %r on a second look; not used.", Path(photo).name, subject)
        discard_crop(out)
        return None
    return out, box


# The looks at crops chosen by detail alone (rc92, src/scene_planner._cascade_fill): new calls a run may make, over all
# its repair rounds and re-plans (a cached look is free). One light picture-line call each (~1,560 tokens in, ~110 out).
CROP_LOOKS_PER_RUN = 6
CROP_LOOKS_FILE = "looks.json"   # under the run's DETAIL_DIR
# rc93: looks beyond the cap, only for a beat whose repeated picture would otherwise end the run
# (scene_planner.settle_repeats): two light calls against a whole run lost.
LAST_CROP_LOOKS = 2


def _crop_record(run_dir: Path) -> dict[str, Any]:
    try:
        data = json.loads((Path(run_dir) / DETAIL_DIR / CROP_LOOKS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_crop_record(run_dir: Path, record: dict[str, Any]) -> None:
    from .atomic_files import write_json
    (Path(run_dir) / DETAIL_DIR).mkdir(parents=True, exist_ok=True)
    write_json(Path(run_dir) / DETAIL_DIR / CROP_LOOKS_FILE, record)


def _crop_looks(run_dir: Path) -> int:
    n = _crop_record(run_dir).get("looks")
    return n if isinstance(n, int) and n >= 0 else 0


def crop_looks_left(run_dir: Path, need: int = 1, extra: int = 0) -> bool:
    """Whether the run may still make `need` new looks at crops (CROP_LOOKS_PER_RUN, and `extra` beyond it)."""
    return _crop_looks(run_dir) + need <= CROP_LOOKS_PER_RUN + extra


def crop_sources(run_dir: Path | None, answer: str) -> set[str]:
    """The photographs (scene_planner.picture_id) a crop of which got `answer` ("passed" or "refused") from its look
    in this run, over all its rounds (rc93: one refused is not tried again for another beat)."""
    found = _crop_record(run_dir).get(answer) if run_dir is not None else None
    return {str(x) for x in found} if isinstance(found, list) else set()


def refused_sources(run_dir: Path | None) -> set[str]:
    """The photographs every looked-at crop of which was refused as off topic in this run: never cut again in it. One
    that passed once stays (another region of it may be asked about)."""
    return crop_sources(run_dir, "refused") - crop_sources(run_dir, "passed")


def note_crop_answer(run_dir: Path, source: str, fits: bool) -> None:
    """Records a crop look's answer for the photograph it was cut from (crop_sources). Never raises."""
    record, key = _crop_record(run_dir), "passed" if fits else "refused"
    known = [str(x) for x in record.get(key) or []] if isinstance(record.get(key), list) else []
    if source in known:
        return
    try:
        _write_crop_record(run_dir, {**record, key: [*known, source]})
    except (OSError, ValueError, TypeError) as e:
        log.warning("Detail-crop answer not recorded (%s).", e)


# What the detail-crop tier claims (rc92 review 1): a recognisable part of the topic, not that it shows the line (the
# whole photo already failed that). rc98: of 37 details in finished videos half were such a part and poor all the same
# (bare ground, a crack in plaster, the Sphinx without its head, a crowd under "mortar that hardened"), so the same
# look answers three things more: whether there is something to see, whether it goes with the line, whether something
# is cut off. Its own cache key, beside the picture-line verdicts (beat_images' fit cache); an answer to the older
# question is not read, and asked for anew when its crop is.
CROP_QUESTION_KEY = "crop-tier v3|"
GOOD, ALLOWED, DULL = "good", "allowed", "dull"   # goes with its line; only not against it; nothing clear to see
# What a DULL detail may do. "note" (the first release, to measure the model's answers): the first to give way to
# anything better, else it stands and the card says so. "refuse": only one a video, before its plan would be refused.
# The other reasons refuse for good: no part of the topic, text in the photo, against its line, cut off.
DULL_DETAILS = "note"


def crop_question(subject: str, line: str = "", evidence: str = "", mark: str = "", context: str = "") -> str:
    from . import beat_images
    return (beat_images.fit_question(line, subject, evidence, mark, context)
            + "\nThis is a close-up. Judge this crop alone, never infer that what its parent shows is visible. "
            "A margin, a chart, bare ground, an obstruction or a blur does not show the subject. "
            "something_to_see: does the viewer see one clear thing at once? False for a blank, dark or soft area. "
            "cut_off: true if an edge cuts off a head or the part the words name, or leaves only a corner.")


def note_dull(run_dir: Path, source: str) -> None:
    """A photograph whose detail showed little: the last to be cut again in this run. Never raises."""
    record = _crop_record(run_dir)
    try:
        _write_crop_record(run_dir, {**record, DULL: sorted({*crop_sources(run_dir, DULL), source})})
    except (OSError, ValueError, TypeError) as e:
        log.warning("Detail-crop answer not recorded (%s).", e)


def crop_look(crop: Path, subject: str, cache: dict[str, Any], run_dir: Path, extra: int = 0,
              known_only: bool = False, line: str = "", context: str | None = None) -> dict[str, Any] | None:
    """{"fits", "grade", "topic", "reason", "look", "cached"} for a detail crop against crop_question under `line`, from
    `cache` when known (free, whatever the cap); else one light look counted against the run's cap (and `extra` beyond
    it): None when the cap is spent or only a known answer is asked for (`known_only`: the checks stopped),
    {"failed": True} when the model could not look (never cached; the caller skips the crop, the check goes on).
    `grade`: GOOD or ALLOWED for one that fits, DULL for one refused only for showing little; `topic`: whether the
    photograph may be cut for another line; `look`: every answer as it was given, for the run's record."""
    from . import beat_images, own_lettering, picture_match, prompt_fence
    from .credits import sha256_file
    digest = sha256_file(Path(crop))
    evidence = picture_match.record(Path(crop))
    if not digest or evidence is None:
        return {"failed": True}
    own = own_lettering.of_file(Path(crop), subject)
    if context is None:
        context = picture_sentence.identify(run_dir, line)
    key = beat_images.fit_key(digest, line, subject, evidence, CROP_QUESTION_KEY + own, context)
    hit = cache.get(key)
    if (isinstance(hit, dict) and hit.get("v") == beat_images.FIT_VERSION and hit.get("key") == key
            and isinstance(hit.get("look"), dict) and isinstance(hit.get("reason"), str)
            and type(hit.get("fits")) is bool and type(hit.get("topic")) is bool):
        saved = _detail_answer(crop, {**hit["look"], "checked": True})
        if (not saved.get("failed") and all(hit.get(k) == saved.get(k) for k in (
                "fits", "grade", "topic", "reason", "foreground"))):
            return picture_match.checked_fit({**saved, "key": key, "cached": True}, line, evidence, subject)
    if known_only or not crop_looks_left(run_dir, extra=extra):
        return None
    # Lost or altered source records can change the cache key. A new answer cannot repair them.
    if is_detail_crop(crop) and not foreground.projection(Path(crop), True):
        return {"failed": True, "reason": "cannot verify the source of this detail"}
    count_crop_look(run_dir)
    mark = prompt_fence.new_token()
    try:
        ask = crop_question(subject, line, evidence, mark, context)
        look = beat_images.picture_look(Path(crop), subject, ask=ask,
                                        own=own, schema=beat_images.DetailVerdict, mark=mark)
    except (OSError, ValueError):
        return {"failed": True}
    answer = _detail_answer(crop, look)
    if answer.get("failed"):
        return answer
    cache[key] = {**answer, "key": key, "file": Path(crop).name, "line": "crop tier", "v": beat_images.FIT_VERSION}
    return picture_match.checked_fit({**answer, "key": key, "cached": False}, line, evidence, subject)


def _detail_answer(crop: Path, look: dict[str, Any]) -> dict[str, Any]:
    from .picture_match import decision
    words = decision(look, detail=True)
    fields = {k: "missing" if look.get(k) is None else look[k] for k in (
        "shows", "burned_in_text", "text_reason", "reason", "something_to_see", "line", "cut_off")}
    frame = foreground.assess(crop, look)
    fields.update({k: look[k] for k in ("intruder", "intruder_box", "needed_box") if k in look})
    if words is None or frame is None:
        return {"failed": True, "fits": False, "grade": "", "topic": False, "look": fields}
    wrong = [said for bad, said in (
        (not look["shows"], "no part of the topic"), (look["burned_in_text"], "text in the photo"),
        (not look["something_to_see"], "nothing clear to see"), (words == "neutral", "only the topic"),
        (words == "against", "it goes against its line"), (look["cut_off"], "cut off")) if bad]
    if not foreground.clear(frame):
        wrong.append("foreground obstruction")
    grade = (DULL if wrong == ["nothing clear to see"] else "") if wrong else GOOD
    return {"fits": not wrong, "grade": grade, "foreground": frame,
            "topic": look["shows"] and not look["burned_in_text"] and foreground.clear(frame),
            "reason": "; ".join([*wrong, str(look.get("reason") or "")]), "look": fields}


def count_crop_look(run_dir: Path) -> None:
    """Counts one new look at a detail crop against the run's cap. A count that cannot be written is logged; the
    cap then holds within this plan only (DETAIL_LOOKS a beat)."""
    try:
        _write_crop_record(run_dir, {**_crop_record(run_dir), "looks": _crop_looks(run_dir) + 1})
    except (OSError, ValueError, TypeError) as e:
        log.warning("Detail-crop look not counted (%s).", e)


def discard_crop(crop: Path) -> None:
    """Removes a crop a look rejected, and its lineage record."""
    from .lineage import sidecar
    Path(crop).unlink(missing_ok=True)
    sidecar(Path(crop)).unlink(missing_ok=True)


def generated_detail(p: Path) -> bool:
    """The run owns this output tree. A lost record cannot turn its contents into ordinary photos."""
    folder = Path(p).parent
    return folder.parent.name.casefold() == DETAIL_DIR and folder.name.isdecimal()


def is_detail_crop(p: Path) -> bool:
    """Recognize the run's own details and copies carrying an explicit source record."""
    from .lineage import sidecar
    if generated_detail(p):
        return True
    try:
        rec = json.loads(sidecar(Path(p)).read_text(encoding="utf-8"))
        if rec.get("operation") == "foreground_crop":
            parent = Path(rec["sources"][0]["path"])
            if generated_detail(parent):
                return True
            rec = json.loads(sidecar(parent).read_text(encoding="utf-8"))
        return rec.get("operation") == DETAIL_OPERATION
    except (OSError, ValueError, AttributeError, KeyError, IndexError, TypeError):
        return False


# ------------------------------------------------------------------ the record
def _by_asset(p: Path) -> str:
    """The tier a scene file is by what it is (no fit-check row says otherwise)."""
    stem = Path(p).stem
    if stem.startswith("gap_gen_"):
        return RECONSTRUCTION
    if stem.startswith("footage_"):
        return ARCHIVE_FILM
    if stem.startswith("graphic_"):
        from .scene_planner import _is_map
        return MAP if _is_map(Path(p)) else GRAPHIC
    if is_detail_crop(Path(p)):
        return DETAIL_CROP
    return UNJUDGED


# Only placed_verdicts may grant the reconstruction exception, by literal word position (QF-60).
PLACEMENT_KEY = "placement"
PLACEMENT_BY = "word_position"


def _across_cut(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Keep the strictest visual requirement. No single photo or reconstruction claim covers a cut."""
    if len(rows) == 1:
        return rows[0]
    from .prevoice_lines import plan_visual
    classes = {plan_visual(str(v.get("kind") or ""), v.get("visual")) for v in rows}
    strongest = next((key for key in VISUAL_CLASSES if key in classes), NAMED_SUBJECT)
    combined: dict[str, Any] = {"sentence": " ".join(v["sentence"] for v in rows), "visual": strongest,
                                "protected": any(v.get("protected") for v in rows)}
    marks = [str(v["visual_subject"]) for v in rows if v.get("visual_subject")]
    if marks:
        combined["visual_subject"] = " ".join(marks)
    return combined


def beat_verdicts(run_dir: Path | None, beats: list[dict[str, Any]], subject: str = "") -> list[dict[str, Any] | None]:
    """The complete sentences under each shot, with pre-voice decisions belonging to that exact script."""
    if run_dir is None:
        return [None] * len(beats)
    from .prevoice_lines import planned_visual

    rows, photos = picture_sentence.read_plan(Path(run_dir))
    if not rows:
        return [None] * len(beats)
    clean = [planned_visual({k: x for k, x in v.items() if k != PLACEMENT_KEY}, photos, subject) for v in rows]
    lines = [" ".join(r["sentence"].split()) for r in rows]
    owners = picture_sentence.positions(lines, _voice_words(Path(run_dir)) or [], beats, for_picture=True)
    # The same words can name a different object the second time they occur. Only a placed span
    # identifies the right neighbours. Never use a context field supplied by a saved verdict.
    return [{**_across_cut([clean[i] for i in ids]),
             "identification": picture_sentence.neighbors(lines, ids[0], ids[-1] + 1)} if ids else None
            for ids in owners]


def _literal_positions(run_dir: Path, rows: list[dict[str, Any]], beats: list[dict[str, Any]]) -> list[int | None]:
    words = _voice_words(run_dir)
    if not rows or not words or any(row.get("script_only") for row in rows):
        return [None] * len(beats)
    owners = picture_sentence.positions([v["sentence"] for v in rows], words, beats, for_picture=False)
    return [ids[0] if len(ids) == 1 else None for ids in owners]


def beat_sentences(run_dir: Path | None, beats: list[dict[str, Any]]) -> list[int | None]:
    """Index of the single pre-voice sentence at this literal word span, never a guess or a cross-cut."""
    if run_dir is None:
        return [None] * len(beats)
    rows, _ = picture_sentence.read_plan(Path(run_dir))
    return _literal_positions(Path(run_dir), rows, beats)


def placed_verdicts(run_dir: Path | None, beats: list[dict[str, Any]]) -> list[dict[str, Any] | None]:
    """A reconstruction may use only its own sentence's verdict placed by the voice timeline."""
    if run_dir is None:
        return [None] * len(beats)
    verdicts, _ = picture_sentence.read_plan(Path(run_dir))
    out: list[dict[str, Any] | None] = []
    for b, i in zip(beats, _literal_positions(Path(run_dir), verdicts, beats)):
        if i is None:
            out.append(None)
            continue
        v = {k: x for k, x in verdicts[i].items() if k != PLACEMENT_KEY}
        out.append({**v, PLACEMENT_KEY: {"by": PLACEMENT_BY, "sentence_index": i, "beat": str(b.get("text") or "")}})
    return out


def planned_visuals(run_dir: Path, beats: list[dict[str, Any]], subject: str = "") -> list[str | None]:
    """Each beat's planned visual class from the check before the voice (prevoice_lines.RECORD_FILE's verdicts):
    the class of the sentence that carries the beat's words (the sentence the beat starts in), None when unknown. A
    line naming a made mark keeps the model's class (visual_was), so a finding on its beat is graded as today."""
    out: list[str | None] = []
    for v in beat_verdicts(run_dir, beats, subject):
        vis = (v or {}).get("visual_was") or (v or {}).get("visual")
        out.append(vis if vis in VISUAL_CLASSES else None)
    return out


def coverage(beats: list[dict[str, Any]], scenes: list[Path], fit: dict[str, Any] | None,
             visuals: list[str | None] | None = None) -> list[dict[str, Any]]:
    """One row per beat of the video: {"beat", "line", "picture", "tier", "cascade", "planned_visual"}. The tier is
    the fit check's own record (fit["tiers"]) when it names the picture the beat now has; otherwise it is read from
    the picture (a judged fit is EXACT, a held shot HELD, a reconstruction, film, map or graphic by its file).
    "cascade": the tier was chosen because no photo showed the line (only those may turn a finding into a warning)."""
    fit = fit or {}
    rows_by_beat: dict[int, dict[str, Any]] = {}
    for row in fit.get("tiers") or []:
        if isinstance(row, dict) and isinstance(row.get("beat"), int):
            rows_by_beat[row["beat"]] = row
    fits = set(fit.get("fits") or [])
    held = {r.get("beat") for r in fit.get("held") or [] if isinstance(r, dict)}
    drawn = {g.get("beat"): g for g in fit.get("generated") or [] if isinstance(g, dict)}
    passed_over = {r.get("beat"): str(r.get("why") or "") for r in fit.get("illustration_skipped") or []
                   if isinstance(r, dict)}   # the last reason per beat
    unshown_refs = {r.get("beat"): list(r.get("why") or []) for r in fit.get("references_not_shown") or []
                    if isinstance(r, dict)}
    out = []
    for i, (beat, pic) in enumerate(zip(beats, scenes), 1):
        name = Path(pic).name
        row = rows_by_beat.get(i)
        if row and Path(str(row.get("to") or "")).name == name:
            tier, cascade = str(row.get("tier")), bool(row.get("cascade", row.get("tier") != EXACT))
        elif i in held:
            tier, cascade = HELD, False
        else:
            tier = _by_asset(Path(pic))
            if tier == UNJUDGED and i in fits:
                tier = EXACT
            cascade = False
        try:
            seconds = max(0.0, float(beat.get("end", 0) or 0) - float(beat.get("start", 0) or 0))
        except (TypeError, ValueError):
            seconds = 0.0
        row = {"beat": i, "line": " ".join(str(beat.get("text") or "").split()), "picture": name,
               "tier": tier, "cascade": cascade, "seconds": round(seconds, 3),
               "planned_visual": (visuals[i - 1] if visuals and i <= len(visuals) else None) or beat.get("visual")}
        g = drawn.get(i)
        if g is not None and Path(str(g.get("to") or "")).name == name:
            row["illustration"] = {"references": [dict(r) for r in g.get("references") or [] if isinstance(r, dict)],
                                   "visual": g.get("visual"), "why_illustrated": g.get("why_illustrated") or ""}
        elif i in passed_over:
            row["illustration_skipped"] = passed_over[i]
        if i in unshown_refs:
            row["references_not_shown"] = unshown_refs[i]
        if tier == STAND_IN:   # what its line names, for the video check's grading (video_qa.stand_in_gap)
            said = next((r.get("names") for r in fit.get("stand_in") or [] if isinstance(r, dict)
                         and r.get("beat") == i and r.get("to") == name and isinstance(r.get("names"), list)), None)
            if said is not None:
                row["stand_in_names"] = list(said)
        out.append(row)
    return out


# ------------------------------------------------------------------ repair rounds (rc92)
# Colossi of Memnon (2026-12-25): beat 7's line no photo showed took a new detail crop in each of three rounds; the
# second passed the video check and was replaced in the third (only pictures among the candidates were pinned), and the
# third failed. A round's record lets the next keep what passed and leave a rung that failed twice.
def line_key(text: Any) -> str:
    """A narration line as the rounds compare it: its words, whitespace folded."""
    return " ".join(str(text or "").split())


def repair_round(beats: Sequence[dict[str, Any]], pictures: Sequence[Path], flagged: Any,
                 fit: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """One rendered round, per beat of its video: {"beat", "line", "picture" (path), "tier", "flagged"}. The tier is
    the coverage record's (coverage: the fit check's row for that beat when it names that picture, else what the
    picture is), never read by file name alone (a crop carries its photograph's name). `flagged`: the beat numbers
    (1-based) the video check or the audit found at fault."""
    bad = {int(b) for b in flagged or [] if isinstance(b, int) or str(b).isdigit()}
    rows = coverage([dict(b) for b in beats], [Path(p) for p in pictures], fit)
    return [{"beat": r["beat"], "line": line_key(r["line"]), "picture": str(p), "tier": r["tier"],
             "flagged": r["beat"] in bad} for r, p in zip(rows, pictures, strict=False)]


# Only these are kept between rounds (rc92 review 2): a stand-in, an illustration, film, a map or a graphic carries
# declarations and caps of its own, and is placed again by its own rules.
KEPT_TIERS = (SAME_KIND, DETAIL_CROP)


def kept_fallbacks(rounds: Sequence[list[dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    """{line: {"picture", "tier"}} for the next round: each same-kind photo or detail crop of the last round the
    checks did not flag, kept on its tier for the beat that says that very line (a reworded line is not kept;
    scene_planner._place_kept decides whether it can stand)."""
    out: dict[str, dict[str, Any]] = {}
    for r in (rounds[-1] if rounds else []):
        if not r["flagged"] and r["tier"] in KEPT_TIERS and r["line"] and Path(r["picture"]).is_file():
            out[r["line"]] = {"picture": Path(r["picture"]), "tier": r["tier"]}
    return out


def demotions(rounds: Sequence[list[dict[str, Any]]]) -> dict[str, set[str]]:
    """{line: tiers} a line may no longer be filled from: a lower tier its beat was flagged on in two rounds running
    (any picture), so the next fill moves down the cascade instead of drawing again on the same rung."""
    out: dict[str, set[str]] = {}
    for before, now in zip(rounds, rounds[1:], strict=False):
        failed = {(r["line"], r["tier"]) for r in before if r["flagged"] and r["tier"] in LOWER_TIERS}
        for r in now:
            if r["flagged"] and (r["line"], r["tier"]) in failed:
                out.setdefault(r["line"], set()).add(r["tier"])
    return out


def judged_pictures(rounds: Sequence[list[dict[str, Any]]]) -> dict[str, Any]:
    """What the video checks of the rounds so far said of the pictures themselves (scene_planner.picture_id; a crop is
    its photograph), for the choice of a filler (rc93): {"failed": {line: ids flagged under it}, "passed": ids shown
    and never flagged}."""
    from .scene_planner import picture_id
    failed: dict[str, set[str]] = {}
    shown: set[str] = set()
    for r in (r for rows in rounds for r in rows):
        source = picture_id(Path(r["picture"]))
        if r["flagged"]:
            failed.setdefault(r["line"], set()).add(source)
        else:
            shown.add(source)
    return {"failed": failed, "passed": shown - set().union(*failed.values())}


def flagged_unchanged(rounds: Sequence[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """The beats of the last round flagged with the very picture under the very line the round before passed: the
    check judged an unchanged beat differently. Recorded for the operator and the measurement; the finding stands
    (rc92 E: the conservative rule, no gate is weakened)."""
    if len(rounds) < 2:
        return []
    passed = {(r["line"], r["picture"]) for r in rounds[-2] if not r["flagged"]}
    return [{"beat": r["beat"], "picture": Path(r["picture"]).name, "line": r["line"]}
            for r in rounds[-1] if r["flagged"] and (r["line"], r["picture"]) in passed]


def summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    """Beats per tier, in cascade order."""
    counts: dict[str, int] = {}
    for r in sorted(rows, key=lambda r: tier_rank(r.get("tier", ""))):
        counts[r["tier"]] = counts.get(r["tier"], 0) + 1
    return counts


def sentence_problems(record: dict[str, Any], *, before_windows: bool = False) -> list[int]:
    """Unproven photos and details, including the opening. A topic view suffices only for an abstract line."""
    from .picture_checks import context, view_key
    problems = []
    for n, row in enumerate(record.get("beats") or [], 1):
        if not isinstance(row, dict):
            problems.append(n)
            continue
        if row.get("tier") in (MAP, GRAPHIC, ARCHIVE_FILM, RECONSTRUCTION) and not row.get("image"):
            continue
        if row.get("tier") == OPERATOR:
            from .operator_photos import valid
            if row.get("planned_visual") not in VISUAL_CLASSES or not valid(row, n):
                problems.append(n)
            continue
        valid = (row.get("beat") == n and row.get("image") in ("photo", "detail")
                 and row.get("planned_visual") in VISUAL_CLASSES
                 and isinstance(row.get("sentence"), str) and row["sentence"].strip()
                 and row.get("projection", row["image"] != "detail")
                 and all(isinstance(row.get(field), str) and len(row[field]) == 64 for field in ("sha256", "match_key"))
                 and row.get("topic") is True and foreground.clear(row.get("foreground")))
        grade = row.get("tier")
        if not (valid and (row.get("match") == "fits" or (context(row) and grade != EXACT))
                and grade in (EXACT, STAND_IN, HELD, DETAIL_CROP, SAME_KIND)
                and (grade == DETAIL_CROP) == (row.get("image") == "detail")):
            problems.append(n)
    if not problems and not before_windows and (key := view_key(record.get("beats") or [])):
        if (any(not r.get("projection") for r in record["beats"] if r.get("image"))
                or record.get("checked_views") != key):
            return [i for i, r in enumerate(record["beats"], 1) if r.get("image") == "detail"]
    return problems


def assessed(run_dir: Path, beats: list[dict[str, Any]], scenes: list[Path],
             fit: dict[str, Any] | None, subject: str = "") -> dict[str, Any]:
    """The final decisions for this cut, reconstructed without a model request."""
    from . import beat_images, picture_checks
    rows = coverage(beats, scenes, fit, planned_visuals(run_dir, beats, subject))
    picture_checks.record(run_dir, beats, scenes, fit or {}, subject, rows)
    checked = (fit or {}).get("checked_views")
    return {"tiers": list(TIERS), "beats": rows, "summary": summary(rows), "match_version": beat_images.FIT_VERSION,
            **({"checked_views": checked} if checked else {})}


def write(run_dir: Path, beats: list[dict[str, Any]], scenes: list[Path],
          fit: dict[str, Any] | None, subject: str = "") -> dict[str, Any]:
    """Records the decisions for this exact plan in run_dir/COVERAGE_FILE and returns them. On an I/O error,
    a record that cannot be written is logged and still returned."""
    record = assessed(run_dir, beats, scenes, fit, subject)
    try:
        from .atomic_files import write_json
        write_json(Path(run_dir) / COVERAGE_FILE, record)
    except (OSError, ValueError, TypeError) as e:
        log.warning("Beat coverage not recorded (%s).", e)
    return record


def load(run_dir: Path) -> dict[str, Any]:
    """The run's coverage record, {} when none or unreadable."""
    try:
        data = json.loads((Path(run_dir) / COVERAGE_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def cascade_beats(record: dict[str, Any] | None) -> dict[int, str]:
    """{beat: tier} of the beats a lower cascade tier filled because no photo showed the line."""
    return {int(r["beat"]): str(r["tier"]) for r in (record or {}).get("beats") or []
            if isinstance(r, dict) and r.get("cascade") and r.get("tier") in LOWER_TIERS and isinstance(r.get("beat"), int)}
