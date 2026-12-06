"""Which photograph a run's cover, Stories and graphics are built on (2026-11-01).

The hero was the first still of the scene sequence, whatever it looked like: Gol Gumbaz's interior (grey, flat,
low resolution) made every cover style look weak, while its sharp, colourful exterior was in the same pool.
Each candidate is scored on what a 9:16 cover needs from a photograph, measured on its pixels:

- sharpness: the variance of the Laplacian (fine detail survives the crop);
- contrast: the RMS contrast of its luminance;
- colour: Hasler and Süsstrunk's colourfulness;
- exposure: a mid-key picture without large clipped areas;
- resolution: its pixels against a 1080x1920 cover;
- fitness (freeze cycle 5): whether a crop of it can fill the cover at full width (fills_cover).

Only strong photos compete (image_review.strong_stems: they show the topic, or you kept them), so a handsome
context shot never replaces the subject; one with a reviewed focus (cover_design.reviewed_focus) gets a bonus,
since its framing was art-directed. The sequence's first still stays the hero unless another scores at least
SWITCH_MARGIN higher: the storyboard put it first for a reason.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

log = logging.getLogger(__name__)

SWITCH_MARGIN = 0.12
FOCUS_BONUS = 0.08
UNFIT_PENALTY = SWITCH_MARGIN   # a hero that cannot fill the cover loses to any equal still that can
WEIGHTS = {"sharpness": 0.25, "contrast": 0.25, "colour": 0.2, "exposure": 0.15, "resolution": 0.15}
ANALYSIS_EDGE = 512


def _sat(x: float, full: float) -> float:
    """0..1, rising steadily and reaching 1 at `full`."""
    return float(min(1.0, max(0.0, x / full)))


def measures(path: Path) -> dict[str, float] | None:
    """Each criterion in 0..1 for the photo at `path`, or None when it cannot be read."""
    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            w, h = im.size
            im.thumbnail((ANALYSIS_EDGE, ANALYSIS_EDGE), Image.Resampling.LANCZOS)
    except OSError:
        return None
    rgb = np.asarray(im, dtype=np.float32)
    luma = (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]) / 255.0
    lap = (-4 * luma[1:-1, 1:-1] + luma[:-2, 1:-1] + luma[2:, 1:-1] + luma[1:-1, :-2] + luma[1:-1, 2:])
    rg = rgb[..., 0] - rgb[..., 1]
    yb = 0.5 * (rgb[..., 0] + rgb[..., 1]) - rgb[..., 2]
    colourful = float(np.hypot(rg.std(), yb.std()) + 0.3 * np.hypot(rg.mean(), yb.mean()))
    clipped = float(((luma < 0.02) | (luma > 0.98)).mean())
    exposure = max(0.0, 1 - abs(float(luma.mean()) - 0.45) / 0.45) * max(0.0, 1 - clipped / 0.25)
    return {"sharpness": _sat(float(lap.var()) * 1e4, 120.0),    # crisp photos measured 50-200 at 512 px, 13-37 blurred
            "contrast": _sat(float(luma.std()), 0.25),
            "colour": _sat(colourful, 60.0),                      # Hasler-Süsstrunk: ~60 is "quite colourful"
            "exposure": float(exposure),
            "resolution": _sat(w * h, 1080 * 1920)}


def score(path: Path, fitness: bool = True) -> float | None:
    """The weighted score in 0..1 (plus FOCUS_BONUS for a reviewed focus, less UNFIT_PENALTY when `fitness` and the
    photo cannot fill the cover or is toneless), or None when unreadable."""
    m = measures(path)
    if m is None:
        return None
    total = sum(WEIGHTS[k] * m[k] for k in WEIGHTS)
    from .cover_design import reviewed_focus
    if reviewed_focus(Path(path)) is not None:
        total += FOCUS_BONUS
    if fitness and (not fills_cover(Path(path)) or toneless(Path(path))):
        total -= UNFIT_PENALTY
    return total


TIER_RANK = {"topic": 2, "kept": 2, "context": 1}


def relevance(path: Path) -> tuple[int, float] | None:
    """How relevant the photo is to its topic, from its folder's credits (image_review.tier: shows the topic or kept,
    then context; then the search's relevance figure), or None when nothing is known about it."""
    try:
        from . import host_state
        from .image_review import _relevance, load_credits, tier
        from .visual_engine import _topic_folder
        folder = _topic_folder(Path(path))
        if not host_state.exists(folder / "credits.json"):   # this host's copy first (QF-111)
            return None
        stem = Path(path).stem
        for im in load_credits(folder).get("images", []):
            if im.get("file") and stem.startswith(Path(im["file"]).stem):
                return TIER_RANK.get(tier(im), 0), _relevance(im)
    except (OSError, ValueError, KeyError, ImportError):
        return None
    return None


def _drawn_source(path: Path):
    """The hero as the cover draws it (photo_hygiene.clean_hero: without its caption or label strip) and its trusted
    subject focus re-expressed on that picture (subject_region.placement_focus: a reviewed box by default), or None."""
    from .image_presentation import full_image
    from .photo_hygiene import clean_hero
    from .subject_region import placement_focus
    with Image.open(path) as im:
        src = ImageOps.exif_transpose(im).convert("RGB")
    src.info["essential_full_image"] = full_image(Path(path))
    return clean_hero(src, placement_focus(Path(path)))


def fills_cover(path: Path, judged: bool = True) -> bool:
    """Whether the photo fills the Reel cover at full width (freeze cycle 5; src/photo_fitness.py), judged on the
    photograph AS DRAWN (layout c8 review F2: after clean_hero) by the cover's own ladder (cover_design._filled).
    `judged` (the pick's question, review F1): a portrait photograph without a trusted subject box never counts as
    filling, since only a central stand-in would say where its subject is; `judged=False` answers what the cover
    draws (it frames such a portrait about the central region). A photo that cannot fill goes out in the contained
    window on INK: UNFIT_PENALTY. True when the photo cannot be read here (score() has already returned None)."""
    from .cover_design import COVER_TYPE_TOP, _filled
    try:
        src, focus = _drawn_source(Path(path))
        if judged and focus is None and src.size[1] > src.size[0]:
            return False
        return _filled(src, focus, COVER_TYPE_TOP, None) is not None
    except (OSError, ValueError):
        return True


def drawn_subject_area(path: Path) -> float | None:
    """The trusted subject's area as the Reel cover draws it (px on the 1080x1920 canvas): through the full-width
    crop when the photo fills (cover_design._filled's composition), else through the contained window above the
    type. None without a trusted subject box (review F1: never a central stand-in)."""
    from .cover_design import COVER_TYPE_TOP, _filled

    class _Lay:
        meta: dict = {}
    try:
        src, focus = _drawn_source(Path(path))
    except (OSError, ValueError):
        return None
    if focus is None:
        return None
    sw, sh = src.size
    fx0, fy0, fx1, fy1 = focus["focus_box"]
    lay = _Lay()
    lay.meta = {}
    if _filled(src, focus, COVER_TYPE_TOP, lay) is not None and lay.meta.get("composition"):
        bx0, by0, bx1, by1 = lay.meta["composition"]["source_box"]
        k = 1080 / max(1e-9, bx1 - bx0)
        ix = max(0.0, min(fx1 * sw, bx1) - max(fx0 * sw, bx0))
        iy = max(0.0, min(fy1 * sh, by1) - max(fy0 * sh, by0))
        return ix * iy * k * k
    k = min(1080 / sw, COVER_TYPE_TOP / sh)
    return (fx1 - fx0) * sw * (fy1 - fy0) * sh * k * k


def toneless(path: Path) -> bool:
    """Whether the photo's cover view is mostly a near-white or near-black field (photo_fitness "tone"; panel 6
    PHOTO-08: a near-white vitrine and a low-key mine gave flat grey and murky tiles that lose in the feed). Such a
    photo leads only when no strong still of the run does better (UNFIT_PENALTY)."""
    from dataclasses import replace

    from . import photo_fitness as pf
    from .cover_design import cover_windows
    try:
        window = replace(cover_windows()[0][1], checks=("tone",))
        return "tone" in pf.place(Path(path), window, fixed=True)["problems"]
    except (OSError, ValueError):
        return False


def pick(scene_media: list[Path], strong_stems: set | None = None, avoid=None) -> Path:
    """The hero for a run: the sequence's first still, unless another strong still scores SWITCH_MARGIN higher.

    avoid(path) -> reason | None (REL-LEDGER, content_ledger.photo_in_use): a still another post showed as its hero,
    cover or card within PHOTO_REUSE_DAYS is passed over, and the next still of the sequence leads in its place. When
    every still is in use they all stay candidates (the booking's gate then says why it is not posted)."""
    from .image_review import only_strong
    from .typography import is_video
    stills = [Path(p) for p in scene_media if not is_video(p)]
    if not stills:
        raise StopIteration("no still image in the scene sequence")
    if avoid is not None:
        used = {p: why for p in stills if (why := avoid(p))}
        if used and len(used) < len(stills):
            for p, why in used.items():
                log.info("Hero photo: %s passed over (%s).", p.name, why)
            stills = [p for p in stills if p not in used]
        elif used:
            log.warning("Hero photo: every still was shown by another post recently; none passed over.")
    first = stills[0]
    candidates = only_strong(stills, strong_stems)
    pool = list(dict.fromkeys([first, *candidates]))
    raw = {p: s for p in pool if (s := score(p, fitness=False)) is not None}
    if first not in raw or len(raw) < 2:
        return first
    fit = {p: s for p in raw if (s := score(p)) is not None}
    rel = {p: relevance(p) for p in raw}

    def beats(p: Path) -> float | None:
        """By how much `p` outscores the first still: the cover-fitness penalty (UNFIT_PENALTY) counts only where both
        relevances are known and `p`'s is at least the first's (lander ruling, second review: it may order
        photographs of equal relevance and never promote one lower on the topic: a Göbekli Tepe landscape without
        the site had replaced the excavated enclosure); otherwise the scores compare without it, as before."""
        ranked = rel[p] is not None and rel[first] is not None and rel[p] >= rel[first]
        gain = (fit[p] - fit[first]) if ranked else (raw[p] - raw[first])   # unknown relevance: no penalty either
        return gain if gain >= SWITCH_MARGIN else None

    wins = {p: g for p in raw if p != first and (g := beats(p)) is not None}
    if not wins and not fills_cover(first):
        # Design freeze cycle 8, stream LAYOUT (lander ruling R3, amended by the review's F1): a first still the Reel
        # cover can only show as the contained inset gives way, with no margin, to a strong still of the run's own pool
        # that FILLS the cover, of relevance known and at least the first's, ONLY where both carry a trusted subject
        # box and the candidate's subject, as the cover draws it, is at least as large as the first's (relevance says
        # a photo is about the topic, not that the cover shows it: the Richat Eye had given way to an orbital view
        # where the Eye is a speck). No trusted box: the storyboard's hero stays.
        first_area = drawn_subject_area(first)
        filling = [] if first_area is None else [
            p for p in raw if p != first and rel[p] is not None and rel[first] is not None and rel[p] >= rel[first]
            and fills_cover(p) and (drawn_subject_area(p) or 0.0) >= first_area]
        if filling:
            best = max(filling, key=lambda p: (rel[p], fit.get(p, raw[p])))
            log.info("Hero photo: %s over the first still %s (the first is contained on the Reel cover; this one "
                     "fills it with its subject at least as large).", best.name, first.name)
            return best
    if not wins:
        return first
    best = max(wins, key=lambda p: wins[p])
    log.info("Hero photo: %s over the first still %s (by %.2f).", best.name, first.name, wins[best])
    return best
