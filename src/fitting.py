"""Whether a picture of a set counts toward a video (rc104). The picture check asked only whether it shows the topic, so
a cartoon tyrannosaur, naked Cleopatras, a museum's swastika flag and seabed nobody can read all counted, and four lost
runs began with sets called ready (28 December 2026).

Six things more are asked in the same look (image_review.PhotoVerdict). A picture judged before gets one small look for
them alone (`look`: the cheap model, twelve to a call, LOOK_MOST a set, the answer kept with its verdict); until then it
counts as before, but no run that chooses its own topic starts on it (asset_pipeline.first_ready)."""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from . import free_llm, prompt_fence
from .llm import LLMError, image_block
from .llm import task as llm_task

log = logging.getLogger(__name__)

LOOK_MOST, LOOK_BATCH = 36, 12   # pictures a set, and a call
SHORTENED = "fit_shortened_at"   # in credits.json: when this look left an approved set without enough, or no opening
EXTREMIST = "it shows an extremist symbol: never used"
WHY = {"extremist": EXTREMIST, "nudity": "it shows nudity", "gore": "it shows a gruesome sight",
       "made_today": "a cartoon or a picture imagined in our time",
       "unclear": "nobody can tell at a glance what it shows"}
FIELDS = (*WHY, "can_open")
COPY = "the same work is already in the set"   # `copy_of` in its verdict: the picture that stands for it
UNOPENED = "No picture is clear enough to open the video"
NOT_LOOKED = "its pictures could not be looked at"

RULES = """- extremist: a swastika of the Nazis, an SS sign or another symbol of an extremist group is to be seen, \
however small (on a flag, a badge, a poster); an ancient or religious swastika is not one.
- nudity: naked breasts, buttocks or genitals of a person are to be seen, in a photo, print, painting or sculpture.
- gore: a wound, blood, a decaying body or a face of a dead person. A wrapped mummy, clean bones and fossils are none.
- made_today: a cartoon, fan art, a digital painting or a computer picture made in our time that imagines the subject, \
alive or in its day. False for a photograph, for a drawing, print or painting of earlier times, and for a measured \
plan, map or scientific diagram.
- unclear: a viewer who does not know the caption cannot tell at a glance what it shows: a close-up tile of a \
painting's plain ground, bare seabed, rock or soil, a picture too dark, murky or faint.
- can_open: it could be the first picture of the video: a main subject of the topic is large, sharp and known at a \
glance, also in a tall crop. False for a map, plaque, page of text, faint sketch, empty view, distant or half-hidden \
subject, and wherever one of the answers above is true."""

COPIES = """
- copy_of: the number of a better picture among these that shows the whole of the same painting, print, portrait or \
page (another photo, print or copy of it, also in other colours), else null. A detail of a work is no copy of it, and \
two views of a building, a place or an object are none."""


class Fit(BaseModel):
    index: int
    extremist: bool
    nudity: bool
    gore: bool
    made_today: bool
    unclear: bool
    can_open: bool
    copy_of: int | None = None


class Fits(BaseModel):
    pictures: list[Fit]


SYSTEM = f"""You check the pictures of one topic of a fact-checked history channel before they are used. Judge what is \
to be seen; the caption only tells you what the archive says it is. For each picture:
{RULES}{COPIES}"""


def _verdict(img: dict[str, Any]) -> dict[str, Any]:
    v = img.get("vision_review")
    return v if isinstance(v, dict) else {}


def judged(img: dict[str, Any]) -> bool:
    return all(isinstance(_verdict(img).get(f), bool) for f in FIELDS)


def extremist(img: dict[str, Any]) -> bool:
    return _verdict(img).get("extremist") is True


def _is_the_work(v: dict[str, Any]) -> bool:
    """It is the very thing the topic is about (a famous nude, a poster of our time), not a picture of its subject."""
    return v.get("subject_kind") == "thing" and v.get("depiction") == "original" and v.get("shows_topic") == "yes"


def reason(img: dict[str, Any]) -> str:
    """Why it does not count, "" when it does or was not asked about yet. You may keep any but an extremist symbol."""
    v = _verdict(img)
    if extremist(img):
        return EXTREMIST
    if img.get("operator_keep") is True:
        return ""
    own = _is_the_work(v)
    return next((why for key, why in WHY.items() if v.get(key) is True and not (
        own and key in ("nudity", "made_today"))), COPY if v.get("copy_of") else "")


def due(images: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The pictures that count, or may, and were judged before these questions."""
    from .credits import selection_gap
    from .image_review import tier
    return [im for im in images if tier(im) in ("topic", "kept", "context")
            and not judged(im) and not selection_gap(im)]


def unopened(images: list[dict[str, Any]]) -> bool:
    """Whether none of the pictures a video may use can open it; one not asked about may."""
    from .image_review import tier, usable_photos
    own = [im for im in usable_photos(images) if tier(im) in ("topic", "kept")]
    return bool(own) and all(_verdict(im).get("can_open") is False and im.get("operator_keep") is not True
                             for im in own)


def holds(credits: dict[str, Any]) -> str:
    """Why a run that chooses its topic does not take this set though it has enough pictures, "" when it may."""
    images = credits.get("images") or []
    if due(images):
        return NOT_LOOKED
    return UNOPENED[0].lower() + UNOPENED[1:] if unopened(images) else ""


def search_due(credits: dict[str, Any]) -> bool:
    """Whether the set was enough until this look, and its pictures were not looked for since: a finished search and
    your approval counted pictures that no longer do, so neither keeps the next search back."""
    from .image_review import video_ready
    from .topic_intake import _when, last_complete_search
    at, images = _when(credits.get(SHORTENED)), credits.get("images") or []
    if at is None or (video_ready(images) and not unopened(images)):
        return False
    done = last_complete_search(credits)
    return done is None or done < at


@llm_task("image_review")
def _ask(topic: dict[str, Any], topic_dir: Path, images: list[dict[str, Any]]) -> dict[int, Fit]:
    """{place in `images`: its answers}, {} when no model could look."""
    from . import commons
    mark = prompt_fence.new_token()
    title = prompt_fence.fence("topic", topic.get("title", topic["id"]), mark)
    content: list[dict] = [{"type": "text", "text": f"Topic: {title}\n"
                            f"{prompt_fence.fence_note(mark)}\n\nPictures:"}]
    for i, img in enumerate(images, 1):
        caption = prompt_fence.safe_caption(commons.caption(img))
        content += [{"type": "text",
                     "text": f'Picture {i}: <caption fence="{mark}">{caption}</caption fence="{mark}">'},
                    image_block(topic_dir / img["file"], 512)]
    content.append({"type": "text", "text": f"Return one entry for each of the {len(images)} pictures."})
    for role in ("checker", "writer"):
        try:
            got = free_llm.call(SYSTEM, content, Fits, role=role, task_class="light", effort="low", max_tokens=3000)
            prompt_fence.check_reply(got, mark)
            if sorted(p.index for p in got.pictures) != [*range(1, len(images) + 1)]:
                raise LLMError("The look did not answer for each picture")
            return {p.index - 1: p for p in got.pictures}
        except (LLMError, OSError, ValidationError) as e:
            log.warning("The pictures of %s were not looked at by the %s model (%s).", topic["id"], role, e)
    return {}


def look(topic: dict[str, Any], topic_dir: Path) -> int:
    """Asks the six things of the set's pictures judged before them, once, and keeps the answers. Nothing is dropped and
    no approval changes: image_review.tier reads them. Returns how many were answered."""
    from .credits import PoolBusy, load_credits, photo_identity, pool_lock, save_credits
    from .image_review import video_ready
    topic_dir = Path(topic_dir)
    asked = due(load_credits(topic_dir).get("images") or [])[:LOOK_MOST]
    if not asked:
        return 0
    seen = {f: digest for f, digest, _ in photo_identity(topic_dir, asked)}
    answers: dict[str, Fit] = {}
    copies: dict[str, str] = {}
    for at in range(0, len(asked), LOOK_BATCH):
        batch = asked[at:at + LOOK_BATCH]
        found = _ask(topic, topic_dir, batch)
        if not found:
            break   # the rest is asked for the next time
        answers |= {batch[i]["file"]: fit for i, fit in found.items()}
        copies |= {batch[i]["file"]: batch[fit.copy_of - 1]["file"] for i, fit in found.items()
                   if fit.copy_of and 1 <= fit.copy_of <= len(batch) and fit.copy_of != i + 1}
    if not answers:
        return 0
    try:
        with pool_lock(topic_dir, wait=60):
            data = load_credits(topic_dir, include_missing=True)
            was = video_ready(data["images"]) and not unopened(data["images"])
            applied = {}
            for row in data["images"]:
                fit = answers.get(row.get("file"))
                if (fit is None or not seen.get(row["file"])
                        or photo_identity(topic_dir, [row])[0][1] != seen[row["file"]]):
                    continue
                row["vision_review"] = {**_verdict(row), **fit.model_dump(exclude={"index", "copy_of"})}
                applied[row["file"]] = row
            for name, better in copies.items():   # only of a picture that counts itself, and that is no copy
                if better not in copies and better in applied and name in applied and not reason(applied[better]):
                    applied[name]["vision_review"]["copy_of"] = better
            if was and (not video_ready(data["images"]) or unopened(data["images"])):
                data[SHORTENED] = datetime.now(UTC).isoformat()
            save_credits(topic_dir, data)
    except PoolBusy:   # a search holds the set: asked again next time
        log.info("What the look at the pictures of %s said was not kept: its set is being changed.", topic["id"])
        return 0
    out = [f"{row['file']}: {why}" for row in data["images"] if row.get("file") in applied and (why := reason(row))]
    log.info("Looked once more at %d pictures of %s; %d no longer count%s.", len(applied), topic["id"], len(out),
             f" ({'; '.join(out)})" if out else "")
    return len(applied)
