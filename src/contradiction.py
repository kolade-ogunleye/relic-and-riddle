"""No picture says something else than its sentence (rc104). A metal railing stood under "crossed several rivers" and a
Triceratops under "the family of T. rex" (28 December 2026). The line check before the render looks at the whole photo,
and at its answer the plan had only two uses: it fits, or it does not and something is put in its place. The viewer sees
a tall piece of the photo: the T. rex of the second one was cropped away.

So the finished plan of a Reel is looked at once more, each still as it will stand on screen, before the render that
costs the time: does it fit, is it a neutral view of the topic, or is it something else? Something else gives way to a
general view of the topic, another photo of it, or one of our graphics; with none left the run stops here and says which
sentence and what was to be seen (or that line is said again toward a photo there is, src/line_rewording.py). A look
that cannot be made stops nothing: the video check after the render still looks."""
from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from . import config

log = logging.getLogger(__name__)

LOOKS_MOST = 18     # new looks one plan may cost: one for each photo beat of a Reel and a few for what takes a place
TRIES = 3           # pictures tried for one beat
WHOLE = 0.85        # of the photo on screen: the line check's own answer about it stands
KEY = "on screen v1|"
FITS, NEUTRAL, OTHER = "fits", "neutral", "other"
FOLDER = "on_screen"   # under the run's folder: the pieces that were looked at
ROWS = ("swapped", "graphic", "held", "related", "unshown", "tiers", "stand_in", "generated", "kept_fallback")


def question(line: str, subject: str) -> str:
    topic = subject or "history"
    return (f"This is what a viewer sees on screen in a short documentary about {topic} while the narrator says: "
            f"\"{line}\"\nJudge what is really to be seen, not what the picture may be part of.\n"
            "line: \"fits\" when it shows what the words speak of. \"neutral\" when it shows the documentary's "
            "subject, a part of it that a viewer knows as such, or its setting, and nobody would take it "
            "for something else the words name. "
            "\"other\" when its main thing is neither: another animal, person, object or place than the "
            "one the words name or the documentary is about, or an everyday thing (a railing, a sign, a car, a bare "
            "wall) that tells the viewer nothing of either.\n"
            f"shows_subject: true when the main thing is {topic} itself, a part of it or its setting, also where the "
            "words name something else.\nreason: name the main thing to be seen.")


def window(photo: Path, line: str, title: str, strip: Path) -> tuple[float, float, float, float]:
    """The piece of the photo that stands on screen (fractions), at the start of its shot."""
    from . import parallax
    try:
        shown = parallax.shown_windows(photo, line, title, strip) if parallax.available() else []
    except (OSError, ValueError) as e:
        log.info("What %s shows on screen is not known (%s); its middle is looked at.", photo.name, e)
        shown = []
    if shown:
        x0, y0, x1, y1 = shown[0]
        return max(0.0, x0), max(0.0, y0), min(1.0, x1), min(1.0, y1)
    with Image.open(photo) as im:
        w, h = ImageOps.exif_transpose(im).size
    part = min(1.0, h * config.VIDEO_WIDTH / config.VIDEO_HEIGHT / w)
    tall = min(1.0, w * config.VIDEO_HEIGHT / config.VIDEO_WIDTH / h)
    return (1 - part) / 2, (1 - tall) / 2, (1 + part) / 2, (1 + tall) / 2


def _piece(photo: Path, box: tuple[float, float, float, float], to: Path) -> Path:
    with Image.open(photo) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        piece = im.crop((round(box[0] * im.width), round(box[1] * im.height), round(box[2] * im.width),
                         round(box[3] * im.height)))
    piece.thumbnail((768, 768))
    to.parent.mkdir(parents=True, exist_ok=True)
    piece.save(to, "JPEG", quality=88)
    return to


class Looks:
    """The looks of one plan: what is known costs nothing, new ones stop at LOOKS_MOST or once the model is down."""

    def __init__(self, subject: str, run_dir: Path, cache: dict[str, Any], cancel: Callable[[], None] | None = None):
        self.subject, self.run_dir, self.cache, self.cancel = subject, Path(run_dir), cache, cancel
        self.made, self.stopped = 0, ""

    def __call__(self, photo: Path, line: str, beat: int) -> dict[str, Any] | None:
        """{"line": fits, neutral or other, "own": it is the topic all the same, "sees"} for the photo as beat `beat`
        (from 1) shows it, or None."""
        from . import beat_images
        from .credits import sha256_file
        digest = sha256_file(photo)
        if not digest:
            return None
        box = window(photo, line, self.subject, self.run_dir / "parallax" / f"scene_{beat:02d}.choices.jpg")
        area = (box[2] - box[0]) * (box[3] - box[1])
        whole = self.cache.get(beat_images.fit_key(digest, line))
        if area >= WHOLE and isinstance(whole, dict) and whole.get("fits") is True:
            return {"line": FITS, "sees": str(whole.get("reason") or "")}
        key = beat_images.fit_key(digest, KEY + ",".join(f"{v:.2f}" for v in box) + f"|{self.subject}|{line}")
        hit = self.cache.get(key)
        if isinstance(hit, dict) and hit.get("on_screen") in (FITS, NEUTRAL, OTHER):
            return {"line": hit["on_screen"], "own": bool(hit.get("own")), "sees": str(hit.get("reason") or "")}
        if self.stopped or self.made >= LOOKS_MOST:
            return None
        if self.cancel is not None:
            self.cancel()
        self.made += 1
        piece = _piece(photo, box, self.run_dir / FOLDER / f"beat_{beat:02d}_{photo.stem[:40]}.jpg")
        look = beat_images.picture_look(piece, self.subject, ask=question(line, self.subject),
                                        schema=beat_images.OnScreenVerdict)
        if not look.get("checked"):
            self.stopped = "the check could not run"
            return None
        said = str(look.get("line") or "").strip().lower()
        if said not in (FITS, NEUTRAL, OTHER):
            return None
        own = bool(look.get("shows"))
        if not look.get("invalid"):
            self.cache[key] = {"on_screen": said, "own": own, "fits": said == FITS,
                               "reason": str(look.get("reason") or ""), "file": photo.name, "line": line[:160],
                               "v": beat_images.FIT_VERSION}
        return {"line": said, "own": own, "sees": str(look.get("reason") or "")}


def mend(beats: Sequence[dict[str, Any]], scenes: Sequence[Path], durations: Sequence[float], fit: dict[str, Any],
         pool: Sequence[Path], reserve: Sequence[Path], subject: str, run_dir: Path,
         topic: dict[str, Any] | None = None, cancel: Callable[[], None] | None = None, look: Any = None
         ) -> tuple[list[Path], dict[str, Any], dict[str, Any]]:
    """(the scenes, the fit report, {"replaced", "kept", "left", "looks", "stopped"}) with every still that shows
    something else than its sentence replaced. "left": those that nothing could take the place of and that do not even
    show the topic: the run stops on them ("kept": those that do; of 29 pictures on past local runs whose stored answer
    was "does not show the line", each showed the topic, and to stop on that answer would have lost 7 of 41 runs). A
    detail crop had its own look, a drawing is declared as one, and film and graphics show what they declare: none is
    asked here."""
    from . import beat_images
    from . import scene_planner as sp
    out, fit = [Path(p) for p in scenes], dict(fit)
    said: dict[str, Any] = {"replaced": [], "kept": [], "left": [], "looks": 0, "stopped": ""}
    if config.VIDEO_WIDTH >= config.VIDEO_HEIGHT or not config.PICTURE_VISION_CHECK:
        return out, fit, said
    cache = beat_images.load_fit_cache()
    look = look or Looks(subject, run_dir, cache, cancel)
    where = (topic or {}).get("location") if isinstance((topic or {}).get("location"), dict) else {}
    places = " ".join(str(where.get(f) or "") for f in ("city", "region", "country"))
    for k, photo in enumerate(list(out)):
        line = " ".join(str(beats[k].get("text") or "").split()) if k < len(beats) else ""
        if not line or sp._shot_kind(photo) != "photo" or not photo.is_file():
            continue
        seen = look(photo, line, k + 1)
        if seen is None or seen["line"] != OTHER:
            continue
        row = {"beat": k + 1, "line": line, "picture": photo.name, "sees": seen["sees"]}
        got = _instead(k, line, beats, out, durations, pool, reserve, subject, places, cache, look)
        if got is None and seen.get("own"):   # the topic itself, at worst taken for what the words name: no lost run
            said["kept"].append(row)
            continue
        if got is None:
            said["left"].append(row)
            log.warning("Beat %d: %s shows something else than its line (%s), and nothing can take its place.", k + 1,
                        photo.name, seen["sees"])
            continue
        tier, picture = got
        out[k] = picture
        for key in ROWS:
            if fit.get(key):
                fit[key] = [r for r in fit[key] if not isinstance(r, dict) or r.get("beat") != k + 1]
        fit["fits"] = [b for b in fit.get("fits") or [] if b != k + 1]
        fit["tiers"] = [*(fit.get("tiers") or []), {"beat": k + 1, "tier": tier, "to": picture.name, "cascade": True}]
        fit["unshown"] = [*(fit.get("unshown") or []), {
            "beat": k + 1, "line": line, "picture": photo.name, "reason": seen["sees"], "fallback": tier,
            "filled_by": picture.name}]
        if tier == "stand_in":
            fit["stand_in"] = [*(fit.get("stand_in") or []), {
                "beat": k + 1, "from": photo.name, "to": picture.name, "instead_of": photo.name,
                "names": sp.line_names(line, subject)}]
        said["replaced"].append({**row, "by": picture.name, "tier": tier})
        log.info("Beat %d: %s shows something else than its line (%s); %s (%s) takes its place.", k + 1, photo.name,
                 seen["sees"], picture.name, tier)
    said["looks"], said["stopped"] = int(getattr(look, "made", 0)), str(getattr(look, "stopped", ""))
    if said["looks"]:
        beat_images.save_fit_cache(cache)
    return out, fit, said


def _instead(k: int, line: str, beats: Sequence[dict[str, Any]], out: list[Path], durations: Sequence[float],
             pool: Sequence[Path], reserve: Sequence[Path], subject: str, places: str, cache: dict[str, Any], look: Any
             ) -> tuple[str, Path] | None:
    """(tier, picture) for beat k (from 0): a general view, another photo of the topic nobody sees yet, a graphic. Each
    photo is looked at as it would stand there; one nobody could look at is not taken."""
    from . import scene_planner as sp
    from .picture_coverage import ABSTRACT, EXACT, STAND_IN
    tried = {sp.picture_id(out[k])}
    shown = {sp.picture_id(p) for p in out}

    def views():
        while (view := sp._stand_in(k, line, out, list(pool), list(reserve), ABSTRACT, cache, subject, places,
                                    never=tried)) is not None:
            yield view
        for p in map(Path, [*pool, *reserve]):   # its own photos first: the pool's order
            if sp.strong_shot(p) and sp._shot_kind(p) == "photo" and sp.picture_id(p) not in shown and p.is_file():
                yield p
    looked = 0
    for photo in views():
        source = sp.picture_id(photo)
        if source in tried:
            continue
        tried.add(source)
        looked += 1
        seen = look(photo, line, k + 1)
        if seen is not None and seen["line"] != OTHER:
            return (EXACT if seen["line"] == FITS else STAND_IN), photo
        if looked >= TRIES:
            break
    graphic = sp._filler_graphic(k, dict(beats[k]), out, list(pool), list(durations))
    if graphic is None:
        return None
    from .picture_coverage import GRAPHIC, MAP
    return (MAP if sp._is_map(graphic) else GRAPHIC), graphic


def card_lines(check: Any) -> list[str]:
    """The pictures that were kept over another thing than their sentence names, one warning each for the review: they
    show the topic and nothing better was found, so whether a viewer is misled is yours to judge."""
    kept = check.get("kept") if isinstance(check, dict) else None
    return [f"⚠️ Picture and words differ at “{' '.join(str(r.get('line') or '').split())[:70]}”: the picture shows "
            f"{str(r.get('sees') or r.get('picture') or 'something else').rstrip('.')}. No better one was found."
            for r in kept or [] if isinstance(r, dict)]


def refusal(left: Sequence[dict[str, Any]]) -> str:
    """The run's failure, in plain words."""
    return ("A picture shows something else than its sentence: " + "; ".join(
        f"“{r['line'][:90]}” stands over {str(r['sees'] or r['picture']).rstrip('.')}" for r in left)
        + ". No other picture of the topic could take its place. What to do: add a photo in /photos that shows what "
        "the sentence says, or a general view of the topic; or reword the line with Regenerate. Then make the video "
        "again.")
