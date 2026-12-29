"""The view a photo of a topic's set shows: the whole, an inside, a plan or a part (rc104). A sentence that no photo
shows gets a general view of the topic (scene_planner._stand_in), and only a photo whose record says what view it is may
be one. A museum's title and the review's sentence often do not say it, so good photos stayed unused, a shot was shown
twice and the plan gate ended three runs on 28 December 2026 with script and voice paid for.

Where the words say nothing, a portrait of the person the topic is about is a general view of that person (the review's
own answer, no new look). You can say of any photo what it shows, on the page of the topic's pictures (`say`). A small
look by the model (`look`: twelve to a call, LOOK_MOST a set, kept by the photo's bytes) is written but OFF
(config.PHOTO_VIEWS_LOOK) until its answers were measured on labelled pictures. `short` counts the photos that may stand
in, by the planner's own rule; it is only logged: nothing is refused for it."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from . import config, free_llm, prompt_fence
from .llm import LLMError, image_block
from .llm import task as llm_task

log = logging.getLogger(__name__)

KEY = "view_look"   # in a photo's row: {"view": one of VIEWS or "unclear", "sha256": the bytes looked at, "by"}
YOU = "operator"    # `by` of what you said: no look asks about it or writes over it
VIEWS = {"whole": "exterior", "inside": "interior", "plan": "plan", "part": "detail"}   # -> scene_planner's words
LOOK_MOST, LOOK_BATCH = 24, 12
# The most general views a Reel was seen to need, not what one must have: of 41 development Reels whose pictures are on
# record 39 had at most three photo beats that no photo of their own showed, and 14 had none (see
# docs/reviews/rc104-views-2026-12-29).
NEED = 3


class View(BaseModel):
    index: int
    view: Literal["whole", "inside", "plan", "part", "unclear"]


class Views(BaseModel):
    pictures: list[View]


SYSTEM = """You sort the pictures of one topic of a history channel by what a viewer sees at a glance. For each picture:
- view: "whole" when it shows the whole of what the topic is about, or the whole of one such thing (a building or site \
from outside), so that it could stand under any sentence about the topic. \
"inside" for a view into a room, hall, cave or passage. "plan" for a ground plan, a site plan or a \
scale model of the whole. "part" for a close-up, a piece or one detail, for a thing that only stands beside the topic, \
and for people or a landscape in which the topic is not what one sees first. "unclear" when it cannot be told.
Judge the picture itself; the caption is only what the archive says."""


def known(entry: dict[str, Any]) -> str:
    """The view a look recorded for the bytes the photo has now, in scene_planner's words; "" for none."""
    return VIEWS.get(str(entry[KEY].get("view") or ""), "") if _looked_at(entry) else ""


def _looked_at(entry: dict[str, Any]) -> bool:
    kept, now = entry.get(KEY), entry.get("source_sha256")
    return isinstance(kept, dict) and (not now or kept.get("sha256") == now)


def yours(entry: dict[str, Any]) -> bool:
    return _looked_at(entry) and entry[KEY].get("by") == YOU


def say(folder: Path, wanted: str, view: str) -> str:
    """Your word on what a picture shows ("" takes it back), bound to its bytes; returns the view it has now, in
    scene_planner's words. `wanted`: its token on the page (picture_set). Raises as picture_set.switch does."""
    from . import picture_set
    from .credits import load_credits, pool_lock, save_credits, sha256_file
    from .scene_planner import _folder_credits, _stand_in_view
    if view and view not in VIEWS:
        raise ValueError("That is no view of a picture.")
    with pool_lock(folder):
        data = load_credits(folder, include_missing=True)
        _, row = picture_set._find(folder, data, wanted)
        if view:
            row[KEY] = {"view": view, "sha256": sha256_file(Path(folder) / row["file"]), "by": YOU}
        else:
            row.pop(KEY, None)
        save_credits(folder, data)
    _folder_credits.cache_clear()
    return _stand_in_view(row)


def likeness(entry: dict[str, Any]) -> bool:
    """Whether the photo review found it to be the likeness of the person the topic is about, and little else."""
    v = entry.get("vision_review") if isinstance(entry.get("vision_review"), dict) else {}
    return v.get("portrait") is True and v.get("subject_kind") == "person" and v.get("shows_topic") == "yes"


def _own(images: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from .credits import rights_gap
    from .image_review import distinct_photos, tier
    from .scene_planner import STAND_IN_TIERS
    return distinct_photos([im for im in images if tier(im) in STAND_IN_TIERS and not rights_gap(im)])


def general(images: list[dict[str, Any]], subject: str = "") -> list[dict[str, Any]]:
    """The set's own photos that may stand under a sentence no photo shows (scene_planner._stand_in's rule for the photo
    itself; what a sentence names may still rule one out)."""
    from .scene_planner import _stand_in_view, added_text
    return [im for im in _own(images) if _stand_in_view(im) in ("exterior", "interior", "plan")
            and not added_text(im, subject)]


def due(images: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The photos to look at: those whose record says no view."""
    from .scene_planner import _stand_in_view
    return [im for im in _own(images) if not _looked_at(im) and _stand_in_view(im) == "unknown"][:LOOK_MOST]


@llm_task("photo_views")
def _ask(topic: dict[str, Any], folder: Path, images: list[dict[str, Any]]) -> dict[int, str]:
    from . import commons
    mark = prompt_fence.new_token()
    content: list[dict] = [{"type": "text", "text": f"Topic: {topic.get('title', topic['id'])}\n"
                            f"{prompt_fence.fence_note(mark)}\n\nPictures:"}]
    for i, im in enumerate(images, 1):
        caption = prompt_fence.safe_caption(commons.caption(im))
        content += [{"type": "text",
                     "text": f'Picture {i}: <caption fence="{mark}">{caption}</caption fence="{mark}">'},
                    image_block(folder / im["file"], 512)]
    content.append({"type": "text", "text": f"Return one entry for each of the {len(images)} pictures."})
    for role in ("checker", "writer"):
        try:
            got = free_llm.call(SYSTEM, content, Views, role=role, task_class="light", effort="low", max_tokens=2000)
            prompt_fence.check_reply(got, mark)
            if sorted(p.index for p in got.pictures) != [*range(1, len(images) + 1)]:
                raise LLMError("The look did not answer for each picture")
            return {p.index - 1: p.view for p in got.pictures}
        except (LLMError, OSError, ValidationError) as e:
            log.warning("The views of %s's photos were not told by the %s model (%s).", topic["id"], role, e)
    return {}


def _cache_key(topic: dict[str, Any], digest: str) -> str:
    from .beat_images import fit_key
    return fit_key(digest, f"view v1|{topic['id']}")


def look(topic: dict[str, Any], folder: Path | None = None) -> int:
    """Records the view of the set's photos that need one (`due`), once each: after each batch, and in the cache first,
    so an answer is not paid for twice where a search holds the set. A photo whose bytes are not those of its record
    is left alone. Returns how many were recorded; 0 while config.PHOTO_VIEWS_LOOK is off. Never raises."""
    from .beat_images import load_fit_cache, save_fit_cache
    from .credits import PoolBusy, load_credits, photo_identity
    if not config.PHOTO_VIEWS_LOOK:
        return 0
    folder, done = Path(folder or config.ASSETS_DIR / topic["id"]), 0
    try:
        images = due(load_credits(folder).get("images") or [])
        digests = {f: digest for f, digest, _ in photo_identity(folder, images)}
        images = [im for im in images if digests.get(im["file"]) and (
            im.get("source_sha256") or digests[im["file"]]) == digests[im["file"]]]
        cache = load_fit_cache()
        known_ = {im["file"]: hit["view"] for im in images
                  if isinstance(hit := cache.get(_cache_key(topic, digests[im["file"]])), dict) and hit.get("view")}
        if known_:
            done += _record(folder, known_, digests)
        asked = [im for im in images if im["file"] not in known_]
        for at in range(0, len(asked), LOOK_BATCH):
            batch = asked[at:at + LOOK_BATCH]
            answer = _ask(topic, folder, batch)
            if not answer:
                break
            said = {batch[i]["file"]: view for i, view in answer.items()}
            save_fit_cache({_cache_key(topic, digests[f]): {"view": view, "file": f} for f, view in said.items()})
            done += _record(folder, said, digests)
            log.info("The view of %d photo(s) of %s: %s.", len(said), topic["id"],
                     ", ".join(f"{f} {v}" for f, v in said.items()))
    except PoolBusy:
        log.info("The views of %s's photos were not recorded: its set is being changed. They are kept.", topic["id"])
    except Exception as e:  # noqa: BLE001 - without an answer the plan is made as before
        log.warning("The views of %s's photos were not recorded: %s", topic.get("id"), e)
    return done


def _record(folder: Path, said: dict[str, str], digests: dict[str, str]) -> int:
    """Writes these answers in the rows of the photos that still hold the bytes that were looked at."""
    from .credits import load_credits, photo_identity, pool_lock, save_credits
    from .scene_planner import _folder_credits
    n = 0
    with pool_lock(folder, wait=60):
        data = load_credits(folder, include_missing=True)
        for row in data["images"]:
            name = row.get("file")
            if name in said and not yours(row) and photo_identity(folder, [row])[0][1] == digests.get(name):
                row[KEY] = {"view": said[name], "sha256": digests[name]}
                n += 1
        save_credits(folder, data)
    _folder_credits.cache_clear()   # the planner reads the records through a cache
    return n


def short(topic: dict[str, Any], folder: Path | None = None) -> str:
    """What a Reel of this set may lack, "" when nothing: fewer than NEED photos may stand under a sentence no photo
    shows. For the log alone: most Reels need fewer. "" too while the look is on and a view is not known yet, and for
    a set without a record. Never raises."""
    from .credits import load_credits
    folder = Path(folder or config.ASSETS_DIR / topic["id"])
    try:
        images, title = load_credits(folder).get("images") or [], str(topic.get("title") or "")
        have = len(general(images, title))
        if not images or have >= NEED or (config.PHOTO_VIEWS_LOOK and due(images)):
            return ""
    except Exception as e:  # noqa: BLE001 - a set that cannot be read is refused elsewhere, in its own words
        log.warning("The general views of %s could not be counted: %s", topic.get("id"), e)
        return ""
    return (f"{have or 'none'} of its photos show{'s' if have < 2 else ''} the whole of the topic; a video may need "
            f"up to {NEED} such for the sentences that no photo shows")
