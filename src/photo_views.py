"""The view a photo of a topic's set shows: the whole, an inside, a plan or a part (rc103). A sentence that no photo
shows gets a general view of the topic (scene_planner._stand_in), and only a photo whose record says what view it is may
be one. A museum's title and the review's sentence often do not say it, so good photos stayed unused, a shot was shown
twice and the plan gate ended three runs on 28 December 2026 with script and voice paid for.

Where the words say nothing, a portrait of the person the topic is about is a general view of that person (the review's
own answer, no new look); any other photo gets one small look: twelve to a call, LOOK_MOST a set, the answer kept in its
row. `short` counts the photos that may stand in, by the planner's own rule, before a run is started or its voice
paid."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from . import config, free_llm, prompt_fence
from .llm import LLMError, image_block
from .llm import task as llm_task

log = logging.getLogger(__name__)

KEY = "view_look"   # in a photo's row: {"view": one of VIEWS or "unclear", "sha256": the bytes looked at}
VIEWS = {"whole": "exterior", "inside": "interior", "plan": "plan", "part": "detail"}   # -> scene_planner's words
LOOK_MOST, LOOK_BATCH = 24, 12
# General views a set must have. Of 41 development Reels whose pictures are on record 39 had at most three photo beats
# that no photo of their own showed (docs/reviews/rc103-views-2026-12-28).
NEED = 3


class View(BaseModel):
    index: int
    view: Literal["whole", "inside", "plan", "part", "unclear"]


class Views(BaseModel):
    pictures: list[View]


SYSTEM = """You sort the pictures of one topic of a history channel by what a viewer sees at a glance. For each picture:
- view: "whole" when it shows the whole of what the topic is about, or the whole of one such thing (a building or site \
from outside, an object, a statue, a person's likeness, a sheet or page), so that it could stand under any sentence \
about the topic. "inside" for a view into a room, hall, cave or passage. "plan" for a ground plan, a site plan or a \
scale model of the whole. "part" for a close-up, a piece or one detail, for a thing that only stands beside the topic, \
and for people or a landscape in which the topic is not what one sees first. "unclear" when it cannot be told.
Judge the picture itself; the caption is only what the archive says."""


def known(entry: dict[str, Any]) -> str:
    """The view a look recorded for the bytes the photo has now, in scene_planner's words; "" for none."""
    return VIEWS.get(str(entry[KEY].get("view") or ""), "") if _looked_at(entry) else ""


def _looked_at(entry: dict[str, Any]) -> bool:
    kept, now = entry.get(KEY), entry.get("source_sha256")
    return isinstance(kept, dict) and (not now or kept.get("sha256") == now)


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


def due(images: list[dict[str, Any]], subject: str = "") -> list[dict[str, Any]]:
    """The photos to look at: those whose record says no view, and, while too few may stand in, those called a detail
    only for a word of a thing in their record ("statue")."""
    from .scene_planner import _stand_in_view, only_a_thing_word
    asked = [im for im in _own(images) if not _looked_at(im)]
    few = len(general(images, subject)) < NEED
    return [im for im in asked if _stand_in_view(im) == "unknown" or (few and only_a_thing_word(im))][:LOOK_MOST]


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


def look(topic: dict[str, Any], folder: Path | None = None) -> int:
    """Records the view of the set's photos that need one (`due`), once each. Returns how many. Never raises: without an
    answer the plan is made as before."""
    from .credits import load_credits, photo_identity, pool_lock, save_credits
    from .scene_planner import _folder_credits
    folder = Path(folder or config.ASSETS_DIR / topic["id"])
    try:
        images = due(load_credits(folder).get("images") or [], str(topic.get("title") or ""))
        bytes_ = {f: digest for f, digest, _ in photo_identity(folder, images)}
        said: dict[str, str] = {}
        for at in range(0, len(images), LOOK_BATCH):
            batch = images[at:at + LOOK_BATCH]
            answer = _ask(topic, folder, batch)
            if not answer:
                break
            said |= {batch[i]["file"]: view for i, view in answer.items()}
        if not said:
            return 0
        with pool_lock(folder, wait=60):
            data = load_credits(folder, include_missing=True)
            for row in data["images"]:
                name = row.get("file")
                if name in said and photo_identity(folder, [row])[0][1] == bytes_.get(name):
                    row[KEY] = {"view": said[name], "sha256": bytes_[name]}
            save_credits(folder, data)
        _folder_credits.cache_clear()   # the planner reads the records through a cache
    except Exception as e:  # noqa: BLE001 - as said above
        log.warning("The views of %s's photos were not recorded: %s", topic.get("id"), e)
        return 0
    log.info("The view of %d photo(s) of %s recorded: %s.", len(said), topic["id"],
             ", ".join(f"{f} {v}" for f, v in said.items()))
    return len(said)


def short(topic: dict[str, Any], folder: Path | None = None) -> str:
    """Why a Reel of this set would most likely end at the plan gate, "" when it need not: fewer than NEED photos may
    stand under a sentence no photo shows. "" too while a view is still not known (the model was down), and for a set
    without a record. Never raises."""
    from .credits import load_credits
    folder = Path(folder or config.ASSETS_DIR / topic["id"])
    try:
        images, title = load_credits(folder).get("images") or [], str(topic.get("title") or "")
        have = len(general(images, title))
        if not images or have >= NEED or due(images, title):
            return ""
    except Exception as e:  # noqa: BLE001 - a set that cannot be read is refused elsewhere, in its own words
        log.warning("The general views of %s could not be counted: %s", topic.get("id"), e)
        return ""
    return (f"{have or 'none'} of its photos show{'s' if have < 2 else ''} the whole of the topic; a video needs "
            f"{NEED} such for the sentences that no photo shows")
