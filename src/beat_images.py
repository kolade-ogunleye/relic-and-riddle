"""
src/beat_images.py
==================
Per-beat image sourcing, so the picture matches what the narrator is saying.

For beats that name a concrete, photographable subject ("ventilation shafts", "rolling
stone doors"), Claude writes a precise Wikimedia Commons search; openly licensed,
title-matched, high-resolution results are downloaded into the run folder. The scene
planner then picks between the topic's reviewed images and these candidates, and the
reviewer sees them in the video before approving. CC BY images are credited.
"""

import logging
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, StrictFloat

from . import commons
from . import config
from . import museum_sources
from . import photo_pool
from . import foreground, picture_match, prompt_fence
from .llm import LLMError, degenerate_reason, structured_call, task as llm_task, verdict_reason
from .models import BeatQueries

log = logging.getLogger(__name__)

# Photos come from Wikimedia Commons and partner archives (Europeana, Openverse, The Met...); the old wording is
# still recognised so a caption written before rc68 has its line replaced, never doubled (rc68 review 3)
CREDIT_PREFIX = "📷 Images via Wikimedia Commons and partner archives:"
CREDIT_PREFIXES = (CREDIT_PREFIX, "📷 Images via Wikimedia Commons:")
MAX_BEATS = 5          # only the most concrete beats get their own search
PER_BEAT = 3           # candidates per beat (2 found "2 candidates for 5 beats" on three Kailasa runs, 2026-10-24)

SYSTEM = """You plan picture research for a short history documentary. For each narration beat that names a concrete, photographable subject (a specific place, structure, object, artefact or document), write one precise Wikimedia Commons search for it, plus 1-4 lowercase keywords that a relevant file title would contain (proper nouns are best). Skip abstract beats (ideas, numbers, open questions). Prefer the specific site, archaeological drill core, museum specimen, or scientific micrograph over generic scenic landscape look-alikes.
When a beat's subject stands somewhere other than the documentary's own site (a prototype or model it was based on, a museum holding the object, a rival city), set place to that place's name, exactly as a Commons category would spell it; otherwise leave place null."""


def verify_visual_relevance(cand_title: str, query: str = "") -> bool:
    """Rejects modern tourist photos, gift shops, unrelated street scenes, or generic signage."""
    text = (cand_title + " " + query).lower()
    reject_patterns = ("tourist", "souvenir", "ticket", "restaurant", "hotel", "cafe", "bus", "parking", "gift shop", "selfie", "modern street")
    return not any(p in text for p in reject_patterns)


TEXT_EDGES = ("none", "top", "bottom", "left", "right", "inside")
OBJECT_EDGES = ("none", "top", "bottom", "left", "right")
REASON_WORDS = 25   # asked of each reason; llm.degenerate_reason refuses one past llm.REASON_MAX_CHARS


def _every_field_required(schema: Dict[str, Any]) -> None:
    schema["required"] = list(schema.get("properties", {}))


class PictureVerdict(BaseModel):
    # Every field is required in the schema the model answers to, and the edges are enums (run audit 2026-10-29:
    # with defaults the model left edge and box out, "text: true, edge: none, box: []" was cached and the photo set
    # aside in every run since; a free-string edge and an unbounded reason came back as working notes). The Python
    # defaults stay: they keep verdicts written before these fields, and callers' stubs, valid.
    model_config = ConfigDict(json_schema_extra=_every_field_required)
    shows_subject: bool       # the picture shows what was searched for
    burned_in_text: bool = False  # a caption strip, scale bar, watermark, logo or other text printed into the picture
    # What the text is and where (2026-10-28): the run log said "set aside, it does not show the subject (burned-in
    # text: <a sentence about the subject>)" for a photo set aside for its museum label (Trepanation, Hal Saflieni).
    text_reason: str = Field("", description=f"What the text is and where; at most {REASON_WORDS} words, \"\" when "
                                             "there is none.")
    # "top"/"bottom"/"left"/"right": all of the text lies in a band along that edge; "inside"; "none" without text
    text_edge: str = Field("none", json_schema_extra={"enum": list(TEXT_EDGES)})
    text_box: List[float] = []  # [ymin, xmin, ymax, xmax] around all of the text, 0-1000
    # Something that is not part of the scene intruding along one edge (Nazca photo 6 on production, 2026-10-28: an
    # aircraft wing across the top 9%, which the judge after the render read as a "dark red strip" in the video).
    edge_object: str = ""     # what it is: "an aircraft wing", "a window frame", "a finger", "a lens hood"
    object_edge: str = Field("none", json_schema_extra={"enum": list(OBJECT_EDGES)})  # the edge it comes in from
    object_box: List[float] = []  # [ymin, xmin, ymax, xmax] around all of it, 0-1000
    reason: str = Field(description=f"One short sentence about the subject, from the picture itself; at most "
                                    f"{REASON_WORDS} words.")


class LineVerdict(PictureVerdict):
    """A photo may show the topic yet fail to show the words spoken over it."""
    shows_subject: bool = Field(strict=True)
    burned_in_text: bool = Field(strict=True)
    line: str = Field(json_schema_extra={"enum": list(picture_match.DECISIONS)})
    intruder: str = Field(json_schema_extra={"enum": list(foreground.KINDS)})
    intruder_box: list[StrictFloat] = Field(default_factory=list)
    needed_box: list[StrictFloat] = Field(default_factory=list)


class DetailVerdict(LineVerdict):
    """What the look at a detail crop answers beside the usual (rc98, picture_coverage.crop_question)."""
    something_to_see: bool = Field(strict=True)
    cut_off: bool = Field(strict=True)


PICTURE_SYSTEM = ("You judge whether a photograph shows the subject a documentary beat was looking for. Judge the picture "
                  "itself, not its title. A reconstruction, model, diagram, excavation or museum display of the subject "
                  "counts; an unrelated place or building, a modern street, people posing, signage or a souvenir does not. "
                  "Also say whether text is printed into or shown in the picture itself (a caption strip, a scale bar with "
                  "units, a watermark, a logo, a date stamp, a museum label, placard or specimen tag, an accession or "
                  "catalogue number on a tag): such a picture is cropped on screen and the text shows cut off. "
                  "Lettering that belongs to the object itself is not printed text when that object is what was "
                  "searched for or what the line speaks of: an inscription carved on a monument, the writing of a "
                  "manuscript, book page or document, the place names, title, cartouche, legend and scale of an "
                  "old map, sea chart, globe or plan, the legend of a coin. What was added to it or to its "
                  "picture later still is: a library or collection stamp, a shelf mark, a scanner's colour chart "
                  "or ruler, a modern caption, watermark or logo; so is a street sign, a placard or a map board "
                  "in a picture of something else. "
                  "When there is text: text_reason says what it is and where; text_edge is \"top\", "
                  "\"bottom\", \"left\" or \"right\" when all of it lies in a band along that edge of the picture, "
                  "otherwise \"inside\"; text_box is [ymin, xmin, ymax, xmax] around all of it, as integers from 0 to "
                  "1000. Text always comes with its text_box, or at least its text_edge; \"none\" and [] are for a "
                  "picture without text. Also say whether something that is not part of the scene intrudes along an edge of the picture: "
                  "part of the aircraft, vehicle or window the photo was taken from (a wing, a strut, a window frame, "
                  "a car's bonnet or mirror), a finger, a camera strap or a lens hood. When "
                  "there is: edge_object names it in a few words; object_edge is \"top\", \"bottom\", \"left\" or "
                  "\"right\", the edge it comes in from; object_box is [ymin, xmin, ymax, xmax] around all of it, as "
                  "integers from 0 to 1000. Part of the subject or its setting (a wall, a tree, the ground, the sky) "
                  "is not an intrusion: then edge_object stays empty. reason is about the subject only. Every reason "
                  "is one short sentence about the picture, never about the answer.")


UNAVAILABLE = "not looked at: the picture check could not run"
# One picture, one short answer at a low thinking level: 45 s per request, on the free and the billed key alike (a
# failed billed look cost about 250 s at the 120 s vision default, run audit 2026-10-29).
PICTURE_LOOK_TIMEOUT = 45.0


def look_problem(verdict: "PictureVerdict", asked: str = "") -> str:
    """Why an answer cannot stand as a look, or "" when it can: text with neither a box nor an edge (cached that way,
    a photo was set aside in every run, run audit 2026-10-29), or a reason that runs on, repeats itself, holds the
    model's working notes or repeats the question (llm.degenerate_reason). `asked`: the question's fixed wording."""
    edge = (verdict.text_edge or "none").strip().lower()
    if verdict.burned_in_text and not _box(verdict.text_box) and edge not in TEXT_EDGES[1:]:
        return "it says there is text but gives neither its box nor its edge"
    for said in (verdict.reason, verdict.text_reason, verdict.edge_object):
        problem = degenerate_reason(said, asked)
        if problem:
            return problem
    return ""


def _box(box) -> List[int]:
    box = list(box or [])
    ok = len(box) == 4 and all(isinstance(v, (int, float)) and 0 <= v <= 1000 for v in box) \
        and box[0] < box[2] and box[1] < box[3]
    return [int(v) for v in box] if ok else []


def _text_fields(verdict: "PictureVerdict") -> Dict[str, Any]:
    edge = (verdict.text_edge or "none").strip().lower()
    obj_edge = (verdict.object_edge or "none").strip().lower()
    return {"text_reason": verdict_reason(verdict.text_reason),
            "text_edge": edge if edge in ("top", "bottom", "left", "right", "inside") else "none",
            "text_box": _box(verdict.text_box),
            "edge_object": (verdict.edge_object or "").strip(),
            "object_edge": obj_edge if obj_edge in ("top", "bottom", "left", "right") else "none",
            "object_box": _box(verdict.object_box)}


@llm_task("picture_check")   # the run's call log and timings name these calls (they were "other")
def picture_look(path: Path, query: str, size: int = 512, ask: str | None = None, own: str = "",
                 schema: type[PictureVerdict] = PictureVerdict, mark: str = "") -> dict[str, Any]:
    """One look at the pixels: {"checked", "shows", "burned_in_text", "reason", "text_reason", "text_edge",
    "text_box", "edge_object", "object_edge", "object_box"}, the picture sent at `size` px on its long side. A
    check that fails is asked once more (not when the billed key has already been tried twice: the same wait
    again); one that still cannot run says checked False and shows False: a picture nobody looked at is not used
    (operator, 2026-10-27: it was kept as showing its subject, and the gate is to be enforced). Turning the check
    off (PICTURE_VISION_CHECK=false) is the only way a picture goes unlooked at. An answer that cannot stand as a
    look (look_problem) is asked once more at once; a second such answer is used for this run with "invalid"
    saying why, and is never cached (without_burned_in_text, line_fit). `ask` replaces the question put with the
    picture (the line check before the render asks about a narration line, not a search). `own`
    (own_lettering.own): the picture is of an object that is itself the subject and has lettering of its own; the
    question says so, and an answer that names nothing but that lettering finds no text ("own_text" keeps it).
    `schema`: a PictureVerdict with more fields to answer in the same look; they are returned under their names."""
    from . import own_lettering
    if not config.PICTURE_VISION_CHECK:
        return {"checked": False, "shows": True, "burned_in_text": False, "reason": "not checked"}
    from . import free_llm
    from .llm import image_block
    import time
    question = (ask or f"Searched for: {query}\nDoes this picture show it?") + own_lettering.told(own)
    content = [{"type": "text", "text": question}, image_block(path, size)]
    asked = PICTURE_SYSTEM + " " + (question.replace(query, " ") if query else question)  # the fixed wording only
    verdict, problem, mine = None, "", ""
    for attempt in (1, 2):
        try:
            if free_llm.claude_engine():
                answer = structured_call(PICTURE_SYSTEM, content, schema, effort="low", max_tokens=400,
                                         models=config.LIGHT_TASK_MODELS)
            else:
                try:
                    with free_llm.claude_behind():   # Claude takes the look below when Gemini fails
                        answer = free_llm.structured(PICTURE_SYSTEM, content, schema, role="checker",
                                                     task_class="light", thinking="low",
                                                     request_timeout=PICTURE_LOOK_TIMEOUT)
                except free_llm.LLMError as err:
                    if free_llm.claude_fallback_ready():
                        log.warning("Gemini picture check failed (%s); using Claude fallback.", err)
                        answer = structured_call(PICTURE_SYSTEM, content, schema, effort="low", max_tokens=400,
                                                 models=config.LIGHT_TASK_MODELS)
                    else:
                        raise
        except Exception as e:  # unavailable or malformed
            if verdict is not None:   # the first answer could not stand; it is what there is
                break
            if attempt == 1 and not isinstance(e, free_llm.PaidFallbackFailed):
                log.info("Picture check for %s failed (%s); asking again in %.0f s.", path.name, e, config.PICTURE_CHECK_RETRY_SECONDS)
                time.sleep(config.PICTURE_CHECK_RETRY_SECONDS)
                continue
            log.warning("Picture check for %s could not run (%s); the picture is not used.", path.name, e)
            return {"checked": False, "shows": False, "burned_in_text": False, "reason": UNAVAILABLE}
        if mark:
            try:
                prompt_fence.check_reply(answer, mark)
            except prompt_fence.FenceEchoed:
                return {"checked": False, "shows": False, "reason": "repeated the picture record marker"}
        mine = ""
        if own and answer.burned_in_text and own_lettering.only_own(answer.text_reason):
            # the map's place names, the page's writing: told not to be text, and said to be it all the same
            mine = verdict_reason(answer.text_reason)
            answer = answer.model_copy(update={"burned_in_text": False, "text_box": [], "text_edge": "none",
                                               "text_reason": ""})
        verdict, problem = answer, look_problem(answer, asked)
        if not problem:
            break
        if attempt == 1:
            log.info("Picture check for %s gave an answer that cannot stand (%s); asking again.", path.name, problem)
    if problem:
        log.info("Picture check for %s: the answer still cannot stand (%s); used for this run, not kept.",
                 path.name, problem)
    return {"checked": True, "shows": bool(verdict.shows_subject), "burned_in_text": bool(verdict.burned_in_text),
            # whole (the card folds it), less a model's stray working notes (verdict_reason)
            "reason": verdict_reason(verdict.reason), **_text_fields(verdict),
            # one the model left out is None, never its default: it was not answered
            **{k: getattr(verdict, k) if k in verdict.model_fields_set else None for k in schema.model_fields
               if k not in PictureVerdict.model_fields},
            **({"invalid": problem} if problem else {}), **({"own_text": mine} if mine else {})}


UNCHECKED_FILE = "set_aside_unchecked.json"


def _note_unchecked(work_dir: Path, beat: int, cand: Dict[str, Any]) -> None:
    import json as _json
    path = Path(work_dir) / UNCHECKED_FILE
    try:
        found = _json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    except (OSError, ValueError):
        found = []
    found.append({"beat": beat, "title": cand.get("title"), "source_url": cand.get("source_url")})
    path.write_text(_json.dumps(found, indent=1, ensure_ascii=False), encoding="utf-8")


def unchecked(work_dir: Path) -> List[Dict[str, Any]]:
    """The pictures this run left out because their check could not run."""
    import json as _json
    try:
        return _json.loads((Path(work_dir) / UNCHECKED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _text_verdict(look: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A picture_look as the screen's verdict ({"text", "reason", "edge", "box", "object", "object_edge",
    "object_box", "shows", "subject"}, and "invalid" when the answer could not stand), None when nobody looked.
    "object" is "" when nothing intrudes."""
    if not look.get("checked"):
        return None
    text = bool(look["burned_in_text"])
    obj = str(look.get("edge_object") or "").strip()
    return {"text": text, "reason": (look.get("text_reason") or look["reason"]) if text else look["reason"],
            "edge": look.get("text_edge", "none"), "box": look.get("text_box") or [],
            "object": obj, "object_edge": look.get("object_edge", "none") if obj else "none",
            "object_box": (look.get("object_box") or []) if obj else [],
            "shows": bool(look["shows"]), "subject": look["reason"],
            **({"invalid": look["invalid"]} if look.get("invalid") else {})}


def unusable_verdict(verdict: Dict[str, Any]) -> str:
    """Why a cached screen verdict is looked at again, or "": text with neither a box nor an edge (Derinkuyu's
    rolling-stone-door photos, cached so in screen 3 and set aside in every run since, run audit 2026-10-29), or a
    reason that cannot stand (Richat's cached reason runs to 21,768 characters)."""
    if verdict.get("invalid"):
        return str(verdict["invalid"])
    if verdict.get("text") and not _box(verdict.get("box")) and str(verdict.get("edge") or "none") not in TEXT_EDGES[1:]:
        return "text with neither a box nor an edge"
    return degenerate_reason(verdict.get("reason"))


def screened_picture(path: Path, query: str, record: dict[str, Any] | None = None) -> tuple[bool, str, Path]:
    """(shows, why, the file to use) for a picture found for a beat. The pool screen's look (audit 2026-10-28): at
    TEXT_SCREEN_SIZE, where a museum label or accession number is seen (at 512 px Trepanation photo 14's label
    was missed), and text in an edge band, or a foreign object along an edge, is cropped away and the copy looked
    at again (clear_edges), so a found photo with a label strip or a wing tip is kept cropped rather than set
    aside. The crop's own look decides whether it shows the subject; it is kept beside its original
    (src/lineage.py), whose credit it resolves to. `record`: the found photo's own title and description; one that is a
    map by its record, found by a search for a map, is asked about as a map (own_lettering.own)."""
    from . import own_lettering
    path = Path(path)
    own = own_lettering.own(record, query)
    asked = {"own": own} if own else {}
    look = picture_look(path, query, TEXT_SCREEN_SIZE, **asked)
    seen = _text_verdict(look)
    if seen is None or not (seen["text"] or seen["object"]):
        return look["shows"], look["reason"], path
    if not look["shows"]:  # the wrong picture: no crop makes it right
        return False, (TEXT_PREFIX + seen["reason"]) if seen["text"] else look["reason"], path
    use, final, why = clear_edges(path, seen,
                                  lambda c: _text_verdict(picture_look(c, query, TEXT_SCREEN_SIZE, **asked)))
    if use is None:
        return False, why, path
    return final["shows"], final["subject"], use


TEXT_PREFIX = "burned-in text: "
OBJECT_PREFIX = "foreign object along an edge: "


# The picture against its narration line, before the render (render audit 2026-10-28): Roman concrete x3 on
# production was blocked after a full render for Pantheon photos under "modern infrastructure" lines, and the
# repair after the render picked the Pantheon again. The same light-model look as above, asked about the line.
# Each verdict is kept by the photo's hash and the line's words, so a resume, a re-render or a regeneration
# that keeps the script pays nothing again. FIT_VERSION changes when the question does.
FIT_VERSION = 5
FIT_CACHE_FILE = config.BASE_DIR / "cache" / "picture_fit.json"
_fit_lock = threading.Lock()


def fit_question(line: str, subject: str, evidence: str = "", mark: str = "", context: str = "") -> str:
    """The file record helps identify an object or event. It cannot make an invisible detail visible."""
    mark = mark or prompt_fence.new_token()
    return "\n".join((
        prompt_fence.fence_note(mark),
        prompt_fence.fence("documentary_topic", subject or "history", mark),
        prompt_fence.fence("narration", line.strip(), mark),
        prompt_fence.fence("archive_record", evidence or "(none)", mark),
        prompt_fence.fence("identification_only", context, mark) if context else "",
        "Use neighboring sentences only to identify a reference such as 'this stone' or 'the photographs'. "
        "Require that same object, even if it is named only in the next sentence. Judge only the narration "
        "over this picture. Do not require a picture of what happens before or after it.",
        "Judge only the visible frame. Use the record and readable labels as evidence of which object, event, "
        "date and place it shows. A title or earlier review cannot supply a missing detail. Compare dates in "
        "context. A photograph made earlier can be shown later. A different flight is a different event.",
        "Read the complete sentence or sentences. Questions, numbers and comparisons can name something visible. "
        "When the words name an object, part, action or event, a picture of the documentary's subject is not enough. "
        "Check the particular object and distinctive details, or the stated kind and period for a general example. "
        "A mask and a sculpted head are different. A view of a site alone does not show a discovery there.",
        "shows_subject: does the image show the topic or what the narration names? "
        "line: fits if it visibly shows what the words name, neutral if it shows only the topic, "
        "against if it is unrelated, another object or contradicts the words. For a purely abstract line "
        "with nothing visible to identify, a clear view of the subject is neutral. "
        "Never report fits for a different object, even another part of the same site.",
        foreground.QUESTION,
    ))


def _line_words(line: str) -> str:
    return " ".join((line or "").lower().split())


def fit_key(digest: str, line: str, subject: str = "", evidence: str = "", view: str = "photo",
            context: str = "") -> str:
    return picture_match.key(FIT_VERSION, digest, line, subject, evidence, view, context)


def fit_record(cache: dict[str, Any], key: str, path: Path) -> dict[str, Any] | None:
    """An incomplete, incompatible or contradictory cache row is a miss, even under a current key."""
    row = cache.get(key)
    if (not isinstance(row, dict) or row.get("v") != FIT_VERSION or row.get("key") != key
            or row.get("line_fit") not in picture_match.DECISIONS or type(row.get("topic")) is not bool
            or type(row.get("screen_blocked")) is not bool
            or type(row.get("fits")) is not bool or not isinstance(row.get("reason"), str)):
        return None
    frame = row.get("foreground")
    if not foreground.valid_for(path, frame) or row["topic"] and not foreground.clear(frame):
        return None
    if row["screen_blocked"] and (row["topic"] or row["line_fit"] != "fits"):
        return None
    if row["fits"] != (row["topic"] and row["line_fit"] == "fits"):
        return None
    return {"fits": row["fits"], "line": row["line_fit"], "reason": row["reason"], "topic": row["topic"],
            "key": key, "cached": True, "foreground": frame,
            "screen_blocked": row.get("screen_blocked") is True}


def cached_fit(cache: dict[str, Any], path: Path, digest: str, line: str, subject: str,
               context: str = "") -> dict[str, Any] | None:
    evidence = picture_match.record(path)
    if not digest or evidence is None:
        return None
    result = fit_record(cache, fit_key(digest, line, subject, evidence, context=context), path)
    return picture_match.checked_fit(result, line, evidence, subject) if result else None


def load_fit_cache() -> Dict[str, Any]:
    import json as _json
    path = Path(FIT_CACHE_FILE)
    try:
        found = _json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def save_fit_cache(cache: Dict[str, Any]) -> None:
    """Merged with what is on disk (another run may have added verdicts since), then replaced atomically."""
    from .atomic_files import write_json
    with _fit_lock:
        try:
            write_json(FIT_CACHE_FILE, {**load_fit_cache(), **cache})
        except OSError as e:
            log.debug("Could not save the picture-line verdicts: %s", e)


def line_fit(path: Path, line: str, subject: str, cache: Dict[str, Any],
             digest: Optional[str] = None, *, context: str = "") -> Optional[Dict[str, Any]]:
    """Only an explicit fit on the actual frame and sentence earns exact. Neutral means topic only."""
    from .credits import sha256_file
    digest = digest or sha256_file(path)
    evidence = picture_match.record(Path(path))
    if not digest or not line.strip() or evidence is None:
        return None
    key = fit_key(digest, line, subject, evidence, context=context)
    hit = fit_record(cache, key, path)
    if hit:
        return picture_match.checked_fit(hit, line, evidence, subject)
    mark = prompt_fence.new_token()
    try:
        look = picture_look(Path(path), line, ask=fit_question(line, subject, evidence, mark, context),
                            schema=LineVerdict, mark=mark)
    except (OSError, ValueError) as e:
        log.info("Picture %s could not be looked at against its line (%s).", Path(path).name, e)
        return None
    answer = picture_match.decision(look)
    frame = foreground.assess(Path(path), look)
    if answer is None or frame is None:
        return None
    topic = look["shows"] and not look["burned_in_text"] and foreground.clear(frame)
    reason = verdict_reason(str(look.get("reason") or ""))
    if not foreground.clear(frame):
        reason = "Foreground obstruction: " + frame["intruder"]
    fit = topic and answer == "fits"
    blocked = bool(look["shows"] and not topic and answer == "fits")
    cache[key] = {"fits": fit, "topic": topic, "line_fit": answer, "reason": reason, "file": Path(path).name,
                  "screen_blocked": blocked, "foreground": frame,
                  "line": _line_words(line)[:160], "v": FIT_VERSION, "key": key}
    result = {"foreground": frame, "fits": fit, "line": answer, "reason": reason, "topic": topic,
              "key": key, "cached": False, "screen_blocked": blocked}
    return picture_match.checked_fit(result, line, evidence, subject)


# The 9:16 window a wide photo is shown through (Q-01, lander ruling 2026-12-08): the Reel's centred crop cut the sign
# that made a road photo show its line. The candidate windows (src/parallax.chosen_box) are shown side by side as they
# will be shown, lettered, with the line; one light look picks one, kept by the photo's bytes, the line, the frame size
# and the windows' layout. CROP_CHOICE_VERSION changes with the question (CROP_SYSTEM / crop_question) or the strip.
CROP_CHOICE_FILE = config.BASE_DIR / "cache" / "crop_choice.json"
CROP_CHOICE_VERSION = 2
CROP_LETTERS = ("A", "B", "C", "D", "E")
CROP_SYSTEM = ("You choose how a wide photograph is cropped to a tall 9:16 frame of a short documentary. Its candidate "
               "windows are shown side by side as they will be shown, lettered above each. Choose the window that "
               "best shows what the narration line says and keeps the element that makes the photograph fit the line "
               "(a sign, a monument, the object the line names). When the windows show it about equally, choose the "
               "centre window named in the question. Never choose a window whose edge cuts through a person's face or "
               "body, or through readable text. Answer \"none\" only when no window shows it. reason is one short "
               f"sentence about the picture; at most {REASON_WORDS} words.")


class CropChoice(BaseModel):
    model_config = ConfigDict(json_schema_extra=_every_field_required)
    window: str = Field(json_schema_extra={"enum": [*CROP_LETTERS, "none"]})
    reason: str


def crop_key(digest: str, line: str, size, layout) -> str:
    """The cached answer's key: the photo's bytes, the line, the frame size and the windows' `layout` (their left
    edges, width and the tile size), under CROP_CHOICE_VERSION."""
    import hashlib
    return hashlib.sha256(f"{CROP_CHOICE_VERSION}|{digest}|{_line_words(line)}|{size[0]}x{size[1]}|{layout}"
                          .encode()).hexdigest()


def _crop_answer(hit, count: int, cached: bool) -> dict[str, Any] | None:
    letter = hit.get("window") if isinstance(hit, dict) else None
    if letter not in (*CROP_LETTERS[:count], "none"):
        return None
    return {"window": CROP_LETTERS.index(letter) if letter != "none" else None, "letter": letter,
            "reason": str(hit.get("reason") or ""), "cached": cached}


def _crop_cache() -> dict[str, Any]:
    import json as _json
    try:
        found = _json.loads(Path(CROP_CHOICE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def crop_cached(key: str, count: int) -> dict[str, Any] | None:
    """A kept answer for `key` (crop_key) among `count` windows, as crop_choice gives it; None when there is none."""
    return _crop_answer(_crop_cache().get(key), count, True)


def crop_can_ask() -> bool:
    """Whether crop_choice can make its look (the picture check is on and a model is there to ask)."""
    from . import free_llm
    return bool(config.PICTURE_VISION_CHECK) and (free_llm.claude_engine() or free_llm.ready())


@llm_task("crop_choice")
def crop_choice(strip: Path, line: str, count: int, key: str) -> dict[str, Any] | None:
    """{"window": 0-based index, or None for "none fits", "letter", "reason", "cached": False} for the `count` lettered
    windows drawn in `strip` under `line`, from one light look on the free key, which the failover module (free_llm)
    moves to the capped billed key by its own rule; no Claude look behind it. Kept under `key` (crop_key). None when
    there is no answer (the look failed or answered off the list): the caller keeps the centred crop."""
    from . import free_llm
    from .llm import image_block
    centre = CROP_LETTERS[count // 2]
    content = [{"type": "text", "text": f"Narration line: \"{line.strip()}\"\nWindows A-{CROP_LETTERS[count - 1]}; the "
                                        f"centre window is {centre}. Which window shows it?"},
               image_block(strip, 1024)]
    try:
        if free_llm.claude_engine():
            answer = structured_call(CROP_SYSTEM, content, CropChoice, effort="low", max_tokens=200,
                                     models=config.LIGHT_TASK_MODELS)
        else:
            answer = free_llm.structured(CROP_SYSTEM, content, CropChoice, role="checker", task_class="light",
                                         thinking="low", request_timeout=PICTURE_LOOK_TIMEOUT)
    except Exception as e:  # noqa: BLE001 - no answer: the centred crop
        log.info("Crop choice for %s could not run (%s); the centred crop is kept.", Path(strip).name, e)
        return None
    hit = {"window": str(answer.window).strip(), "reason": verdict_reason(answer.reason), "v": CROP_CHOICE_VERSION}
    got = _crop_answer(hit, count, False)
    if got is not None:
        from .atomic_files import write_json
        with _fit_lock:
            try:
                write_json(CROP_CHOICE_FILE, {**_crop_cache(), key: hit})
            except OSError as e:
                log.debug("Could not save the crop choice: %s", e)
    return got


@llm_task("beat_queries")
def plan_queries(beats: List[Dict[str, Any]], topic: Dict[str, Any]) -> BeatQueries:
    lines = "\n".join(f"Beat {i}: {b['text']}" for i, b in enumerate(beats, 1))
    loc = topic.get("location", {})
    prompt = f"Topic: {topic.get('title', '')} ({loc.get('name', '')}, {loc.get('country', '')})\n{lines}\n\nAt most {MAX_BEATS} beats."
    from . import free_llm
    if free_llm.claude_engine():
        return structured_call(SYSTEM, prompt, BeatQueries, effort="low", max_tokens=3000,
                               models=config.LIGHT_TASK_MODELS)
    return free_llm.structured(SYSTEM, prompt, BeatQueries, role="writer", task_class="light")


def source(beats: List[Dict[str, Any]], topic: Dict[str, Any], work_dir: Path, plan=None) -> Tuple[List[Path], List[Dict[str, Any]]]:
    """Returns (downloaded image paths, their credit records). Never raises: extra images are optional."""
    if not config.BEAT_IMAGES_ENABLED:
        return [], []
    from . import free_llm
    if not free_llm.ready():
        return [], []
    if plan is None:
        try:
            plan = plan_queries(beats, topic)
        except LLMError as e:
            log.warning("Beat image planning failed: %s", e)
            return [], []
    paths, credits = _download(plan.items[:MAX_BEATS], topic, work_dir, set(), "beat")
    log.info("Beat images: %d candidates for %d beats.", len(paths), len(plan.items))
    return paths, credits


GAP_SYSTEM = """You plan picture research for a short history documentary. The video check found that these beats' pictures do not show what the narration says. For each beat, write one precise Wikimedia Commons search for what that sentence is about, plus 1-4 lowercase keywords that a relevant file title would contain. Stay on the documentary's subject: the thing named, or the same kind of thing from the same civilisation or period (for "Roman aqueducts", a Roman aqueduct; for "modern concrete cracking", a photograph of cracked concrete), never a look-alike from another subject. Prefer a specific named example (a named aqueduct, harbour, specimen or document) over a generic scene.
When the thing named stands somewhere other than the documentary's own site (a prototype it was modelled on, a museum, another city), set place to that place's name as a Commons category would spell it; otherwise leave place null.
Set outside_topic true only when the sentence is about something that is NOT the documentary's subject or site at all (in a video about Roman concrete, "modern concrete crumbles within decades"; in a video about a Greek mechanism, "European astronomical clocks appeared in the 14th century"; in a video about a temple, "today's skyscrapers"); then set broad to a 2-3 word general Commons search for that thing ("cracked concrete", "medieval astronomical clock"). For anything about the subject itself, however generic the words (a gallery, a dome, a door of the site), outside_topic is false and broad null."""


@llm_task("beat_gap_queries")
def plan_gap_queries(beats: List[Dict[str, Any]], gap_beats: List[int], topic: Dict[str, Any], notes: str = "") -> BeatQueries:
    lines = "\n".join(f"Beat {i}: {beats[i - 1]['text']}" for i in gap_beats if 1 <= i <= len(beats))
    loc = topic.get("location", {})
    prompt = (f"Topic: {topic.get('title', '')} ({loc.get('name', '')}, {loc.get('country', '')})\n{lines}"
              + (f"\n\nWhat the video check found:\n{notes}" if notes else "") + "\n\nOne search per beat listed.")
    from . import free_llm
    if free_llm.claude_engine():
        return structured_call(GAP_SYSTEM, prompt, BeatQueries, effort="low", max_tokens=3000,
                               models=config.LIGHT_TASK_MODELS)
    return free_llm.structured(GAP_SYSTEM, prompt, BeatQueries, role="writer", task_class="light")


def source_gaps(beats: List[Dict[str, Any]], gap_beats: List[int], topic: Dict[str, Any], work_dir: Path,
                seen: set, notes: str = "", prefix: str = "gap",
                deadline: Optional[float] = None, searched: set[int] | None = None
                ) -> tuple[list[Path], list[dict[str, Any]]]:
    """Pictures for the beats the video check found mismatched, when the first pictures did not cover them:
    a search for what each of those sentences says, from Wikimedia Commons, through the same licence,
    title-keyword, relevance and visual filters as the first search. `prefix` names the files (the check before
    the voice searches for narration sentences: "line"); `searched`, when given, receives the beats whose search ran
    to its end (not one Commons could not be asked for). Never raises."""
    if not gap_beats or not config.BEAT_IMAGES_ENABLED:
        return [], []
    from . import free_llm
    if not free_llm.ready():
        return [], []
    try:
        plan = plan_gap_queries(beats, gap_beats, topic, notes)
    except LLMError as e:
        log.warning("Gap picture planning failed: %s", e)
        return [], []
    wanted = set(gap_beats)
    # A repair comes at the end of a long run: its downloads may wait out a rate limit (90 s, not 30).
    paths, credits = _download([i for i in plan.items if i.beat in wanted], topic, work_dir, seen, prefix, wait=90,
                               **({"searched": searched} if searched is not None else {}),
                               **({"deadline": deadline} if deadline is not None else {}))
    log.info("Gap pictures: %d candidates for beats %s.", len(paths), ", ".join(map(str, sorted(wanted))))
    return paths, credits


GATE_SEARCH_FILE = "gate_search.json"   # beside the found photos: {line: {"at": epoch seconds, "found": [records]}}
GATE_SEARCH_SECONDS = 24 * 3600


def _gate_searches(work_dir: Path) -> dict[str, dict[str, Any]]:
    """The lines a refused plan was searched for within the day (GATE_SEARCH_FILE)."""
    import json
    import time
    now = time.time()
    try:
        record = json.loads((Path(work_dir) / GATE_SEARCH_FILE).read_text(encoding="utf-8"))
        return {k: v for k, v in record.items() if isinstance(v, dict) and isinstance(v.get("at"), (int, float))
                and 0 <= now - v["at"] < GATE_SEARCH_SECONDS}
    except (OSError, ValueError, AttributeError):
        return {}


def gate_search_due(beats: list[dict[str, Any]], gap_beats: list[int], work_dir: Path) -> bool:
    """Whether source_gaps_once would ask for any of these beats' lines."""
    known = _gate_searches(work_dir)
    return any(" ".join(str(beats[b - 1].get("text") or "").split()) not in known for b in gap_beats
               if 0 < b <= len(beats))


def source_gaps_once(beats: list[dict[str, Any]], gap_beats: list[int], topic: dict[str, Any], work_dir: Path,
                     seen: set, notes: str = "") -> tuple[list[Path], list[dict[str, Any]]]:
    """source_gaps for the lines a refused plan has no picture for (rc93), each line searched at most once a day: a
    resumed or re-rendered run gets what the earlier search found for it (the photos still there, not in `seen`)
    without asking again, less those the topic has as its own since (_held, as a fresh find is compared). Beats saying
    the same words are one line: its finds are filed under the first of them. A search that found nothing because it
    could not run to its end is not remembered. Never raises."""
    import time

    from .atomic_files import write_json
    from .picture_sources import side_search_ready
    record_file, now, record = Path(work_dir) / GATE_SEARCH_FILE, time.time(), _gate_searches(work_dir)
    first_of: dict[str, int] = {}
    for b in gap_beats:
        if 0 < b <= len(beats):
            first_of.setdefault(" ".join(str(beats[b - 1].get("text") or "").split()), b)
    line_of = {b: line for line, b in first_of.items()}
    known = [{**c, "beat": b} for b, line in line_of.items() for c in (record.get(line) or {}).get("found") or []
             if isinstance(c, dict) and c.get("title") not in seen and Path(str(c.get("file") or "")).is_file()]
    if known:
        names, prints = _held(topic)
        known = [c for c in known if side_search_ready(Path(work_dir).parent, c)
                 and not _source_names(c) & names and not _copy_of(c, prints)]
    asked = [b for b, line in line_of.items() if line not in record]
    if len(asked) < len(line_of):
        log.info("Gap pictures: beat(s) %s searched within the last day; %d photo(s) found then.",
                 ", ".join(str(b) for b in line_of if b not in asked), len(known))
    searched: set[int] = set()
    paths, found = source_gaps(beats, asked, topic, work_dir, seen | {c.get("title") for c in known}, notes,
                               searched=searched)
    if searched or found:
        for b in searched | {c["beat"] for c in found}:
            record[line_of[b]] = {"at": now, "found": [dict(c) for c in found if c["beat"] == b]}
        try:
            Path(work_dir).mkdir(parents=True, exist_ok=True)
            write_json(record_file, record)
        except (OSError, ValueError, TypeError) as e:
            log.warning("The search for new pictures is not remembered (%s).", e)
    return [Path(c["file"]) for c in known] + list(paths), known + list(found)


def _pool_records(topic: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The credit records of the topic's usable photos (Topic, Kept, Context): which Commons category is the
    topic's own is read from them (commons.topic_anchor). [] without a pool."""
    try:
        from .credits import load_credits
        from .image_review import tier
        images = load_credits(Path(config.ASSETS_DIR) / str(topic.get("id") or "")).get("images", [])
        return [im for im in images if tier(im) in ("topic", "kept", "context")]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _other_names(topic: Dict[str, Any]) -> List[str]:
    """The topic's other names: the Commons searches its photo pool was fetched with (image_queries.json), so a
    category named after the object rather than the title is found (commons.topic_anchor). [] without them."""
    try:
        from .topic_store import read_queries
        specs = read_queries(Path(config.TOPICS_DIR) / "image_queries.json")   # with this host's own (QF-111)
        spec = specs.get(str(topic.get("id") or "")) or {}
        return [str(q) for q in spec.get("queries") or [] if isinstance(q, str)]
    except (OSError, ValueError, AttributeError):
        return []


def _topic_names(topic: Dict[str, Any]) -> List[str]:
    """The topic's own names (title, id, place, country): what every file of its category says, so never a beat's
    own subject (commons.beat_words). Not the pool's searches (image_queries.json): those name subjects too."""
    loc = topic.get("location") or {}
    return [str(v) for v in (topic.get("title"), str(topic.get("id") or "").replace("_", " "), loc.get("name"),
                             loc.get("country")) if v]


def _source_names(row: dict[str, Any]) -> set[str]:
    """What names a photo's source: its title, its page, and its file's address without the query."""
    return {str(v) for v in (row.get("title"), row.get("source_url"),
                             commons.without_query(row.get("download_url"))) if v}


def _held(topic: dict[str, Any]) -> tuple[set[str], list[dict]]:
    """(source names, fingerprints) of the photos a line search must not bring in again: the topic's own photos the
    video already has (image_review.usable_photos), and those the operator dropped. A second copy under a new name is
    another picture to the planner, which may place both, and the coverage check then refuses the plan for showing a
    photo twice (dev 2026-12-10, 45 minutes into a run). Never raises: a record or a photo that cannot be read is one
    warning, and the search goes on as it did before this comparison (nothing held)."""
    names, prints = set(), []
    try:
        from .credits import load_credits
        from .image_review import usable_photos
        folder = Path(config.ASSETS_DIR) / str(topic.get("id") or "")
        record = load_credits(folder)
        for row in usable_photos(record["images"]):
            names |= _source_names(row)
            prints.append(photo_pool.signature(folder / row["file"]))
        for row in record.get("rejected_by_review") or []:
            if row.get("operator_drop"):   # a screening's rejection is not held: the line's own look judges it again
                names |= _source_names(row)
                prints.append(row)
    except Exception as e:  # noqa: BLE001 - a damaged record or file: the search as it was
        log.warning("Line photos are not compared with the topic's own photos (%s); a copy of one may be found "
                    "again.", str(e)[:200])
        return set(), []
    return names, prints


# Photos set aside in a row before a beat's search stops: past that the search is not finding the beat's subject,
# and each look costs time (run audit 2026-10-29: 20 in a row, about 5 minutes, for one beat).
SET_ASIDE_IN_A_ROW = 4


def _copy_of(record: dict[str, Any], held: list[dict]) -> bool:
    """Whether a kept photo's own file is a copy of one of the `held` fingerprints (_held)."""
    try:
        mark = photo_pool.signature(Path(str(record.get("cropped_from") or record.get("file") or "")))
    except (OSError, ValueError):
        return False
    return bool(photo_pool.duplicate_of(mark, held))


def _folder_records(folder: Path) -> list[dict[str, Any]]:
    """The records of the photos earlier searches kept in `folder` (its credits.json)."""
    from .credits import pool_record
    try:
        rows = pool_record(folder / "credits.json").get("images")
    except (OSError, ValueError, AttributeError):
        return []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _stored_name(record: dict[str, Any]) -> str:
    """The name a kept photo's own file has in its folder (a cropped copy's original)."""
    return Path(str(record.get("cropped_from") or record.get("file") or "")).name


def _free_name(folder: Path, stem: str, cand: dict[str, Any], kept: list[dict[str, Any]]) -> Path:
    """Where a photo found for a beat is downloaded: "<stem>_<n>.png" with the first n no kept photo (`kept`) and no
    picture in the folder has; the file it had when an earlier search kept this very photo (same title and source),
    unless another photo's record names that file too (before rc93 a second search wrote over the first's find)."""
    def same(r: dict[str, Any]) -> bool:
        return r.get("title") == cand.get("title") and r.get("source_url") == cand.get("source_url")
    own = next((_stored_name(r) for r in kept if same(r)), "")
    if own.startswith(stem + "_") and all(same(r) for r in kept if Path(_stored_name(r)).stem == Path(own).stem):
        return folder / Path(own).with_suffix(".png")
    taken = {Path(_stored_name(r)).stem for r in kept} | {p.stem for p in folder.glob(f"{stem}_*")
                                                         if p.suffix.lower() in (".png", ".jpg", ".jpeg")}
    n = 1
    while f"{stem}_{n}" in taken:
        n += 1
    return folder / f"{stem}_{n}.png"


def _download(items, topic: Dict[str, Any], work_dir: Path, seen: set, prefix: str,
              wait: int = 30, deadline: Optional[float] = None, searched: set[int] | None = None
              ) -> tuple[list[Path], list[dict[str, Any]]]:
    """Downloads the best openly licensed, on-subject Commons results for each planned search; records them
    in the folder's credits.json (added to, so a later search keeps the earlier records). `deadline`
    (time.monotonic()): no further search or look once it has passed; what was found by then is kept. `searched`:
    source_gaps. No photo an earlier search kept is ever written over (rc93: a second search for a beat replaced the
    first find's file, and withdrawing the one withdrew the other): each find takes the beat's next free number; only
    the very same file, fetched again by a resumed run, keeps its own name."""
    import time as _time
    late = lambda: deadline is not None and _time.monotonic() > deadline  # noqa: E731
    work_dir.mkdir(parents=True, exist_ok=True)
    loc = topic.get("location") or {}
    place = ({"lat": loc["latitude"], "lon": loc["longitude"]}
             if loc.get("latitude") and loc.get("longitude") else None)
    paths, credits = [], []
    earlier = _folder_records(work_dir)   # what earlier searches kept there
    names = _topic_names(topic)
    held_names, held = _held(topic)
    from . import own_lettering
    from .credits import is_share_alike, missing_credit_author, share_alike_kept
    share_alike = share_alike_kept()
    unasked: set[int] = set()   # beats whose search was cut short: a source, a download or the look not to be had
    for item in items:
        if late():
            log.info("Picture search stopped at its time budget; %d photo(s) found by then.", len(paths))
            break
        try:
            found = 0
            # A beat about a place other than the topic's site (a prototype, a museum) is ranked by that
            # place's name, not by distance from the site: the right photo of the Virupaksha Temple at
            # Pattadakal, 430 km from Ellora, scored 3/10 for being where Pattadakal is (2026-10-24).
            keywords, near = item.keywords, place
            elsewhere = (getattr(item, "place", None) or "").strip()
            if elsewhere and elsewhere.lower() not in (loc.get("name") or "").lower():
                keywords = list(item.keywords) + [w for w in commons.normalize(elsewhere).split() if len(w) > 3]
                near = None
            # Short wait cap: a rate-limited Commons shouldn't stall a production run. Results are
            # ranked by what their metadata says they show (commons.relevance), best first. A precise query that
            # finds almost nothing is tried shorter, within the topic's (or the beat's place's) Commons category or
            # coordinates (commons.search_widened, dev Nazca 2026-10-28): more candidates only, through the same
            # filters and looks below.
            try:
                results, tried = commons.search_widened(
                    item.query, lambda: commons.topic_anchor(topic, elsewhere, photos=_pool_records(topic),
                                                             aliases=_other_names(topic)),
                    list(item.keywords), limit=30, max_wait=60)
            except requests.RequestException as e:   # held (rc89), too busy (rc92): the museums below are still asked
                log.info("Beat %d: Commons not searched (%s).", item.beat, e)
                results, tried = [], []
                unasked.add(item.beat)
            broad = (getattr(item, "broad", None) or "").strip()
            if getattr(item, "outside_topic", False) and broad and len(results) < commons.WIDEN_BELOW:
                # A line about something outside the topic: its subject is not in the topic's category, so every
                # wider form finds nothing it can use (production Roman concrete, 30 Oct: 0 candidates). Its own
                # general search, unrestricted; the keyword filter and the looks below still judge every file.
                have = {r.get("pageid") or r.get("title") for r in results if isinstance(r, dict)}
                try:
                    broader = commons.search(broad, limit=30, max_wait=60)
                except requests.RequestException:   # as above
                    broader = []
                extra = [r for r in broader
                         if not isinstance(r, dict) or (r.get("pageid") or r.get("title")) not in have]
                results = list(results) + extra
                tried = list(tried) + [(broad, len(extra))]
            ranked = commons.best_first(list(commons.candidates(results, keywords, share_alike)),
                                        keywords, near)
            left_out = 0 if share_alike else sum(
                1 for c in commons.candidates(results, keywords, True) if is_share_alike(str(c.get("license") or "")))
            relevant, verified, looked_away, in_a_row, off_beat = 0, 0, 0, 0, 0
            museum = []

            def batches():
                yield ranked
                # Commons kept nothing for this line: the museums and archives with open-access APIs are asked
                # next (production Derinkuyu, 2026-10-29: three lines had no Commons photo and were shown over
                # unrelated pictures). Their results go through the same looks below; cached per search.
                if not found and not late() and getattr(config, "MUSEUM_LINE_SEARCH", True):
                    museum[:] = museum_sources.cached_search(item.query, list(item.keywords), deadline=deadline)
                    if museum:
                        yield commons.best_first(museum, keywords, near)

            for batch in batches():
                in_a_row = 0   # a new source: its set-asides are counted afresh
                for cand in batch:
                    if late():
                        break
                    form = cand.pop("widened", "")   # the wider search that found it (commons.search_widened), if any
                    if cand["title"] in seen or cand["relevance"] <= 0:
                        continue
                    if missing_credit_author(cand):
                        log.info("Beat %d: author missing from credit, skipping before inspection.", item.beat)
                        continue
                    if _source_names(cand) & held_names:   # the topic has this file already: the next one, no download
                        log.info("Beat %d: %r is a photo the topic has; not fetched.", item.beat, cand["title"][:70])
                        continue
                    # A file from the whole category (a wider search naming only the topic) counts as relevant on the
                    # topic's name alone: it must name the beat's own subject before a look is paid for (run audit
                    # 2026-10-29: a beat about a church set aside 20 underground photos in a row, about 5 minutes).
                    if form and commons.anchor_only(form, names):
                        own = commons.beat_words(item.query, item.keywords, names + [form])
                        if own and not commons.mentions(cand, own):
                            off_beat += 1
                            continue
                    relevant += 1
                    if not verify_visual_relevance(cand["title"], item.query):
                        continue
                    verified += 1
                    dest = _free_name(work_dir, f"{prefix}{item.beat:02d}", cand, earlier + credits)
                    try:
                        hosts = {"provider": cand["provider"]} if cand.get("provider") else {}  # its provider's hosts
                        commons.download_jpeg(cand["download_url"], dest, max_wait=wait, **hosts)
                        dest = commons.stored(dest)   # the kept source JPEG, or the decoded PNG (QF-13)
                    except commons.RateLimited as e:   # rc89: its host is held: the next source, if any, is asked
                        log.info("Beat %d: %s not downloaded (%s).", item.beat, cand["title"][:80], e)
                        unasked.add(item.beat)
                        break
                    # Not on its provider's hosts, or a hop inside (url_guard.RefusedURL, QF-44); or a file over the
                    # download cap or not a readable picture (commons raises a plain ValueError): that one is skipped.
                    except ValueError as e:
                        log.warning("Beat %d: %s not downloaded (%s).", item.beat, cand["title"][:80], e)
                        continue
                    # The same bytes, or the same photo by the coverage check's own test (photo_pool.duplicate_of), as
                    # one of the topic's photos or one this search kept: the copy goes, before any look is paid for.
                    try:
                        mark = photo_pool.signature(dest)
                    except (OSError, ValueError) as e:
                        log.warning("Beat %d: %s not compared with the topic's photos (%s).", item.beat, dest.name, e)
                        mark = {}
                    if photo_pool.duplicate_of(mark, held):
                        log.info("Beat %d: %r is a copy of a photo the video already has; not kept.", item.beat,
                                 cand["title"][:70])
                        dest.unlink(missing_ok=True)
                        Path(str(dest) + ".quality.json").unlink(missing_ok=True)   # its download's own record
                        continue
                    # The pool screen's look (1024 px, an edge band of text cropped away and looked at again): a found
                    # photo with a label strip was set aside at 512 px, uncropped (audit 2026-10-28).
                    lettered = {"record": cand} if own_lettering.kinds(item.query) else {}
                    shows, why, use = screened_picture(dest, item.query, **lettered)
                    if why == UNAVAILABLE:  # nobody looked: left out, and said on the card (found again next run)
                        _note_unchecked(work_dir, item.beat, cand)
                        unasked.add(item.beat)
                        dest.unlink(missing_ok=True)
                        continue
                    if not shows:  # the pixels say otherwise: not this one
                        if why.startswith(TEXT_PREFIX):
                            log.info("Beat %d: %r set aside, it has text printed into it (%s).", item.beat, cand["title"][:70],
                                     why[len(TEXT_PREFIX):])
                        else:
                            log.info("Beat %d: %r set aside, it does not show the subject (%s).", item.beat, cand["title"][:70], why)
                        dest.unlink(missing_ok=True)
                        looked_away += 1
                        in_a_row += 1
                        if in_a_row >= SET_ASIDE_IN_A_ROW:   # the search is not finding this subject: no more looks
                            log.info("Beat %d: %d photos in a row set aside by the look; no more looked at for this beat.",
                                     item.beat, in_a_row)
                            break
                        continue
                    in_a_row = 0
                    seen.add(cand["title"])
                    held.append(mark)
                    # A cropped copy is what the video uses; its original stays here, where the folder's credits.json
                    # names it and the copy's lineage points (its credit and rights resolve to the original).
                    cand.update(file=str(use), beat=item.beat, looked=why, **({"cropped_from": str(dest)} if use != dest else {}))
                    paths.append(use)
                    credits.append(cand)
                    found += 1
                    if found >= PER_BEAT:
                        break
                if found >= PER_BEAT:
                    break
            if off_beat:
                log.debug("Beat %d: %d file(s) from the whole category left unlooked at, they do not name the beat's "
                          "subject.", item.beat, off_beat)
            # The run's record of why a beat got pictures or none: "0 candidates for 5 beats" on production
            # (2026-10-24, Antikythera) could not be told apart from a broken search without these counts.
            searches = "; ".join(f"{q!r}: {n}" for q, n in tried)
            log.debug("Beat %d %r: %d Commons results (%s), %d usable (share-alike %s), %d relevant, %d verified, "
                      "%d set aside by the look, %d kept.",
                      item.beat, item.query[:80], len(results), searches, len(ranked),
                      "allowed" if share_alike else f"left out: {left_out}", relevant, verified, looked_away, found)
            if searched is not None and item.beat not in unasked:
                searched.add(item.beat)
            if museum:
                log.debug("Beat %d: %d museum and archive candidate(s) after Commons kept none.", item.beat, len(museum))
        except (requests.RequestException, OSError, Image.DecompressionBombError) as e:
            log.warning("Beat %d image search failed (%s); continuing.", item.beat, e)
    if credits:  # the same record a topic folder keeps, so the scene planner can caption these too
        import json
        # a cropped copy's record names its original, which sits beside this file (QF-13: the copy is .png)
        new = [{**c, "file": _stored_name(c)} for c in credits]
        again = {c["file"] for c in new}   # the same photo fetched again: one record of it
        (work_dir / "credits.json").write_text(json.dumps(
            {"reviewed": False, "images": [c for c in _folder_records(work_dir) if c.get("file") not in again] + new},
            indent=2, ensure_ascii=False), encoding="utf-8")
        from .scene_planner import _folder_credits
        _folder_credits.cache_clear()  # the planner reads captions through a cache: show it the new ones
    return paths, credits


def used_credits(scenes: List[Path], credits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Credit records for the beat images the scene plan actually put in the video."""
    from .lineage import source_chain
    chosen = {Path(p).resolve() for p in scenes}
    for scene in scenes:
        chosen.update(Path(item["path"]).resolve() for item in source_chain(scene)
                      if item.get("kind") != "lineage")
    return [c for c in credits if Path(c["file"]).resolve() in chosen
            or Path(c.get("upscaled") or c["file"]).resolve() in chosen]


def shown_credits(topic_dir: Path, shown: list[Path]) -> dict[str, Any]:
    """The topic set's credit records of the pictures in `shown` (a plan's scenes and the cover's photo), found along
    their lineage as used_credits finds a beat image's (rc97: the caption named every photo of the set, also those
    the rule on licences keeps out of a new video). A picture that cannot be traced: every photo the video may show,
    so a credit that may be due is never left out."""
    from .credits import load_credits, retired_licence
    images = [{**c, "file": str(Path(topic_dir) / str(c.get("file") or ""))}
              for c in load_credits(topic_dir).get("images", [])]
    try:
        return {"images": used_credits(shown, images)}
    except (ValueError, KeyError, OSError) as e:
        log.warning("Which photos of the set are shown could not be read (%s); all it may show are credited.", e)
        return {"images": [c for c in images if not retired_licence(c)]}


def credit_caption(caption: str, topic_credits: Dict[str, Any], extra: List[Dict[str, Any]]) -> str:
    """Replaces the caption's image credit line with one covering the topic images (shown_credits) and beat images used.
    Idempotent, so a resumed run doesn't stack credit lines."""
    from .credits import caption_credit_line
    new = caption_credit_line({"images": topic_credits.get("images", []) + extra})
    kept = [ln for ln in caption.split("\n") if not ln.startswith(CREDIT_PREFIXES)]
    body = "\n".join(kept).rstrip()
    return f"{body}\n\n{new}" if new else body


# "visual"/"display": Roman concrete's beat 9 ("the visual displays the interior dome") matched none of the
# older words, so the mismatch was never repaired.
# Word stems: "shows", "showing" and "show" all count (a finding that said "the video continues to show
# the Kailasa Temple ... rather than the prototype temple mentioned" matched nothing and went unrepaired,
# production 2026-10-24).
PICTURE_WORDS = ("image", "picture", "photo", "show", "depict", "match", "contradict", "unrelated", "irrelevant",
                 "visual", "display", "footage", "scene", "video", "frame", "b-roll", "clip")
CAPTION_ONLY = ("caption", "subtitle")  # a finding about the text on screen, unless it is also about the picture


# A minor finding counts only when it says the picture contradicts what is said (Roman concrete's beat 8:
# "...the Pantheon while the narration describes modern concrete cracking"), not a quality note ("soft").
MISMATCH_WORDS = ("narration", "voiceover", "contradict", "unrelated", "irrelevant", "instead of", "does not show")


def _picture_findings(report) -> list:
    """QA findings about what a beat shows (not its captions or text): major/critical ones, and minor ones
    that report a mismatch with the narration or a repeated view that holds the release."""
    if report is None:
        return []
    out = []
    for i in report.issues:
        text = i.issue.lower()
        if i.beat <= 0 or not _about_picture(text):
            continue
        if i.severity in ("major", "critical") or shown_again(text) or any(w in text for w in MISMATCH_WORDS):
            out.append(i)
    return out


def _about_picture(text: str) -> bool:
    """Whether a finding's words (lower case) are about what is shown, not only about the captions."""
    return any(w in text for w in PICTURE_WORDS) and not (
        any(w in text for w in CAPTION_ONLY)
        and not any(w in text for w in ("video", "footage", "frame", "image", "photo", "picture", "show")))


def picture_findings(report) -> list:
    """The video check's findings about what a beat shows (_picture_findings): the ones a repair answers."""
    return _picture_findings(report)


def picture_issues(report) -> str:
    """QA findings about what a beat shows, as planner feedback. Minor ones count too: a picture that does
    not show what is said is a mismatch whatever its rating (beat 8 of Roman concrete was "minor")."""
    return "\n".join(f"Beat {i.beat}: {i.issue}" for i in _picture_findings(report))


def mismatched_beats(report) -> List[int]:
    """The beats whose picture does not show what is said, for a targeted picture search."""
    return sorted({i.beat for i in _picture_findings(report)})


# A finding that the picture is shown again ("an identical reuse of the wide shot from Beat 1 and Beat 5", Nazca
# 2026-10-28) is about the plan, not the photo: the photo was right where it was first used.
_REPEAT = re.compile(r"\b(?:re-?us(?:e|ed|es|ing)|repeat\w*|identical|duplicat\w*|(?:shown|used|appears?) (?:twice|again)"
                     r"|same (?:\w+ )?(?:shot|image|photo|photograph|picture|footage|frame|view|still|clip))\b", re.I)


# A pattern visible within a single shot does not say that the shot was reused.
_PATTERN_IN_VIEW = re.compile(
    r"\b(?:of|shows?|showing|depicts?|depicting|with)\s+(?:repeated|repeating|identical|duplicated)\s+"
    r"(?=arches|columns|pillars|tiles|patterns|motifs|windows|rows|shapes|lines|symbols)\b", re.I)


def repeat_finding(text: str) -> bool:
    """True when a video-check finding says a picture is shown again (a repeat), whatever else it says."""
    return bool(_REPEAT.search(_PATTERN_IN_VIEW.sub(" ", text or "")))


def shown_again(text: str) -> bool:
    """True when a video-check finding says a picture (not a caption, a word or a date) is shown again: the viewer
    sees one photograph twice, whatever severity the judge gave it (src/release.holding)."""
    return repeat_finding(text) and _about_picture(str(text or "").lower())


def wrong_subject_beats(report) -> List[int]:
    """The mismatched beats (mismatched_beats) with a finding that is not about a repeat: only these say the photo
    itself shows the wrong thing, so only these may withdraw it (src/scene_planner.withdrawals)."""
    return sorted({i.beat for i in _picture_findings(report) if not repeat_finding(i.issue)})


TEXT_SCREEN_FILE = ".picture_text.json"  # per topic folder: {sha256: {"text": bool, "reason": str, ...}}
# Screen 2 (2026-10-28): the picture is sent at 1024 px, not 512, and museum labels and accession numbers are named:
# at 512 px Trepanation photo 14 (Wellcome L0035690, "A650847" on a label at the bottom edge) was screened text: False
# and the late judge blocked the run. Verdicts from an older screen are looked at again, once.
# Screen 3 (2026-10-28): the same look also names a foreign object along an edge (Nazca photo 6's aircraft wing), so
# every photo is looked at once more; a screen-2 verdict stands (no object) while the new look cannot run.
TEXT_SCREEN_VERSION = 3
# Answer check 1 (run audit 2026-10-29): a look whose answer cannot stand (look_problem) is never cached, and a verdict
# cached before this that cannot stand (unusable_verdict: text with neither box nor edge, a run-on reason) is looked at
# again, once; the rest of the screen-3 verdicts stand.
ANSWER_CHECK = 1
TEXT_SCREEN_SIZE = 1024   # the same light-model call; the picture costs about four times the image tokens
# Text in a band along one edge (a label under a specimen, a logo in a corner strip, a scale bar) is cropped away
# rather than the photo dropped (production Richat x3, Hal Saflieni, dev Trepanation, 2026-10-26/27). Trepanation
# photo 14's label starts 87% of the way down, so the band is 15%, not 12%.
TEXT_CROP_MAX = 0.15       # of the side the band is cut from
TEXT_CROP_MARGIN = 0.015   # beyond the text box: its estimate is approximate
TEXT_CROP_DIR = config.BASE_DIR / "cache" / "text_crop"
# A foreign object along an edge (a wing, a window frame, a finger) is cut the same way, within the same band: a
# larger one takes too much of the picture, which is then not used (Nazca photo 6's wing: the top 9%).
EDGE_OBJECT_CROP = "edge_object_crop"


# Bands tried, in turn, when the screen names an object's edge but not its extent; the last is TEXT_CROP_MAX.
OBJECT_TRY_BANDS = (0.06, 0.10, TEXT_CROP_MAX)
TEXT_TRY_BANDS = OBJECT_TRY_BANDS   # the same for text named at an edge without its box (run audit 2026-10-29)


def _edge_box(edge: str, fraction: float) -> List[int]:
    """The box (0-1000) whose band along `edge` is `fraction` of the picture, margin included (_crop_band)."""
    k = int(round((fraction - TEXT_CROP_MARGIN) * 1000))
    return {"top": [0, 0, k, 1000], "bottom": [1000 - k, 0, 1000, 1000],
            "left": [0, 0, 1000, k], "right": [0, 1000 - k, 1000, 1000]}[edge]


def intrusion_noted(path: Path) -> bool:
    """Whether the screen saw a foreign object in this very file and it was not cropped away (a cropped copy has its
    own file): such a photo may still fill a beat, but never opens the video or is animated (dev run, 2026-10-28:
    the wing photo opened as "the widest recorded view")."""
    from .credits import sha256_file
    from .lineage import sidecar
    import json as _json
    path = Path(path)
    for _ in range(6):  # an upscaled or balanced copy is judged by the photo it was made from; an edge crop is clear
        try:
            record = _json.loads(sidecar(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            break
        if record.get("operation") in (EDGE_OBJECT_CROP, PLATE_FRAME_CROP):
            return False
        try:
            path = Path(record["sources"][0]["path"])
        except (KeyError, IndexError, TypeError):
            break
    try:
        cache = _json.loads((path.parent / TEXT_SCREEN_FILE).read_text(encoding="utf-8"))
        return bool((cache.get(sha256_file(path)) or {}).get("object"))
    except (OSError, ValueError, AttributeError):
        return False


def _crop_band(edge: str, box: List[int]) -> float:
    """The fraction of the picture to cut from `edge` to remove all of the text in `box` (0-1000)."""
    ymin, xmin, ymax, xmax = (v / 1000 for v in box)
    return {"bottom": 1 - ymin, "top": ymax, "right": 1 - xmin, "left": xmax}[edge] + TEXT_CROP_MARGIN


def verified_caption_band(source: Path, copy: Path, proof: dict[str, Any]) -> bool:
    """The chosen subject must survive. Only a single bounded caption band made by crop_text_band qualifies."""
    from .image_presentation import full_image
    from .lineage import legacy_key, source_key

    operation, settings = proof["operation"], proof["settings"]
    if (operation not in ("text_crop", CAPTION_STRIP_CROP) or not isinstance(settings, dict)
            or copy.parent.parent != TEXT_CROP_DIR.resolve() or copy.name != source.with_suffix(".png").name
            or full_image(source)):
        return False
    edge, pixels = settings["edge"], settings["pixels"]
    box = settings["text_box" if operation == "text_crop" else "object_box"]
    if (edge not in ("top", "bottom", "left", "right") or not isinstance(box, list) or len(box) != 4
            or any(type(v) not in (int, float) or not 0 <= v <= 1000 for v in box)
            or box[0] >= box[2] or box[1] >= box[3]):
        return False
    fraction = round(_crop_band(edge, box), 4)
    if not TEXT_CROP_MARGIN < fraction <= TEXT_CROP_MAX or fraction != settings["fraction"]:
        return False
    with Image.open(source) as im:
        area, k = _band_area(im.size, edge, fraction)
    if k <= 0 or pixels != list(area):
        return False
    key = source_key(source, edge, str(k), operation)
    previous = legacy_key(source, edge, str(k), *(() if operation == "text_crop" else (operation,)))
    return copy.parent.name in (key, previous) and exact_crop(source, copy, pixels)


def _band_area(size: tuple[int, int], edge: str, cut: float) -> tuple[tuple[int, int, int, int], int]:
    w, h = size
    k = int(round(cut * (h if edge in ("top", "bottom") else w)))
    area = {"bottom": (0, 0, w, h - k), "top": (0, k, w, h), "right": (0, 0, w - k, h), "left": (k, 0, w, h)}[edge]
    return area, k


def crop_text_band(path: Path, edge: str, box: List[int], operation: str = "text_crop",
                   why: str = "") -> Optional[Path]:
    """A copy of `path` without the band along `edge` that holds the text in `box`, or None when the text is not
    in an edge band of at most TEXT_CROP_MAX, or the copy would fall below the resolution a found photo needs
    (src/commons.py) while the original met it. The PNG copy keeps its file stem (an approved storyboard and the
    strong-photo list match by name and stem), sits in its own folder under cache/text_crop, and records its
    source (src/lineage.py), so its credit and rights evidence resolve to the original. `operation` names the cut
    in that record (EDGE_OBJECT_CROP for a foreign object along the edge, `why` saying what it is)."""
    path = Path(path)
    from .image_presentation import full_image
    if full_image(path):
        return None
    if edge not in ("top", "bottom", "left", "right") or len(box) != 4:
        return None
    cut = round(_crop_band(edge, box), 4)  # 0.135 + 0.015 is a hair over 0.15 in floating point
    if cut <= TEXT_CROP_MARGIN or cut > TEXT_CROP_MAX:
        return None
    with Image.open(path) as im:
        area, k = _band_area(im.size, edge, cut)
        settings = {"edge": edge, "fraction": round(cut, 4), "text_box": list(box), "pixels": list(area)}
        if operation != "text_crop":
            settings.update(object=why, object_box=settings.pop("text_box"))
        return _cropped_copy(path, im, area, operation, settings, (edge, str(k), operation),
                             (edge, str(k), *(() if operation == "text_crop" else (operation,))))


def _crop_exif(image: Image.Image) -> bytes | None:
    """Compare the complete TIFF payload. WebP can omit the wrapper that Pillow adds to a PNG."""
    value = image.info.get("exif")
    if value is not None and not isinstance(value, bytes):
        raise ValueError("Unreadable photo metadata")
    if value and value.startswith((b"Exif\x00\x00II*\x00", b"Exif\x00\x00MM\x00*")):
        return value[6:]
    return value


def exact_crop(source: Path, output: Path, pixels: Any) -> bool:
    """Verify the stored pixels against the current source, including when the source changed during a write."""
    if (not isinstance(pixels, (list, tuple)) or len(pixels) != 4 or
            any(type(x) is not int for x in pixels)):
        return False
    left, top, right, bottom = pixels
    try:
        with Image.open(source) as original, Image.open(output) as crop:
            if not (0 <= left < right <= original.width and 0 <= top < bottom <= original.height):
                return False
            if (crop.format != "PNG" or crop.size != (right - left, bottom - top) or crop.mode != "RGB"
                    or _crop_exif(original) != _crop_exif(crop)
                    or original.info.get("icc_profile") != crop.info.get("icc_profile")):
                return False
            return original.crop(tuple(pixels)).convert("RGB").tobytes() == crop.tobytes()
    except (OSError, ValueError, Image.DecompressionBombError):
        return False


def _cropped_copy(path: Path, im: Image.Image, area: tuple[int, int, int, int], operation: str,
                  settings: dict[str, Any], key: tuple[str, ...], old_key: tuple[str, ...] = ()) -> Path | None:
    """`im`, the opened `path`, cut to `area` and saved under TEXT_CROP_DIR with its lineage record (crop_text_band),
    or None when the cut takes it below the resolution a found photo needs while the original met it."""
    from . import commons
    from .lineage import cached_copy, legacy_key, record_derived, source_key
    w, h = im.size
    cw, ch = area[2] - area[0], area[3] - area[1]
    met = w * h >= commons.MIN_PIXELS and h >= commons.MIN_HEIGHT
    if met and not (cw * ch >= commons.MIN_PIXELS and ch >= commons.MIN_HEIGHT):
        return None
    # Keyed by the source's own identity (lineage.source_key: its path and bytes) and the cut, and reused only
    # when its record names this very file (rc87): a byte-identical photo elsewhere gets its own copy. A copy
    # made before rc87 from this very file is reused where it is (lineage.legacy_key, the key it had then: delete
    # this fallback once retention has aged out those folders).
    name = path.with_suffix(".png").name
    out = TEXT_CROP_DIR / source_key(path, *key) / name
    hit = cached_copy(path, out, *((TEXT_CROP_DIR / legacy_key(path, *old_key) / name,) if old_key else ()))
    if hit is not None:
        return hit if exact_crop(path, hit, area) else None
    out.parent.mkdir(parents=True, exist_ok=True)
    cropped = im.crop(area)
    extra = {k: im.info[k] for k in ("exif", "icc_profile") if im.info.get(k)}  # same orientation, colours
    cropped.convert("RGB").save(out, "PNG", **extra)
    record_derived(out, [path], operation, settings)
    if source_key(path, *key) != out.parent.name or not exact_crop(path, out, area):
        return None
    return out


def cropped_clear(path: Path, edge: str, box: List[int], look_again, operation: str = "text_crop",
                  why: str = "") -> Tuple[Optional[Path], Optional[Dict[str, Any]]]:
    """(crop, its verdict): crop_text_band's copy of `path` (None when no band could be cut) and look_again(copy), a
    verdict with "text" and "reason", or None when nobody looked. The caller uses the copy only when that second
    look finds no text left. One rule for the pool screen and the photos found per beat (audit 2026-10-28)."""
    try:
        crop = crop_text_band(Path(path), edge, box, operation, why)
    except (OSError, ValueError) as e:
        log.info("Photo %s: its %s band could not be cropped (%s).", Path(path).name,
                 "text" if operation == "text_crop" else "edge", e)
        return None, None
    return (crop, look_again(crop)) if crop is not None else (None, None)


def clear_edges(path: Path, verdict: Dict[str, Any], look_again) -> Tuple[Optional[Path], Dict[str, Any], str]:
    """_clear_bands' answer; a photo it gives up is cut to the picture on its sheet, when it is a scan of
    one (clear_frame: a plate with a printed title above and a caption below has no one band to cut), and what that
    look still finds along an edge is cleared in turn."""
    use, final, why = _clear_bands(path, verdict, look_again)
    if use is not None:
        return use, final, why
    crop, again = clear_frame(path, verdict, look_again)
    if crop is None:
        return use, final, why
    cleared, seen, still = _clear_bands(crop, again, look_again)
    return (use, final, why) if seen.get("shows") is False else (cleared, seen, still)


def _clear_bands(path: Path, verdict: dict[str, Any], look_again) -> tuple[Path | None, dict[str, Any], str]:
    """(the file to use, its verdict, why not) for a photo whose screen verdict (_text_verdict's keys) found text
    or a foreign object: text in an edge band is cropped away first, then a foreign object along an edge, each copy
    looked at again (look_again) and kept only when that look finds neither left. None and the reason when text
    could not be cropped away (inside the picture, a band larger than TEXT_CROP_MAX, the copy too small, the look
    still finds it: "burned-in text: ...") or a foreign object lies in a valid edge band larger than TEXT_CROP_MAX
    ("foreign object along an edge: ..."). An object that cannot be placed in a band, or whose crop fails or is
    not looked at again, leaves the photo as it is: a doubtful intrusion never costs a good photo. One rule for the
    pool screen and the photos found per beat."""
    use = Path(path)
    if verdict.get("text") and verdict.get("edge") in ("top", "bottom", "left", "right") and not _box(verdict.get("box")):
        # Its edge without its extent, as for a foreign object below (run audit 2026-10-29: text cached with no box
        # was set aside uncropped): a growing band is cut from that edge, looked at again after each, up to the band
        # that may be cut; still seen there, the photo is not used.
        why, edge = TEXT_PREFIX + verdict_reason(verdict.get("reason", "")), verdict["edge"]
        for fraction in TEXT_TRY_BANDS:
            crop, again = cropped_clear(use, edge, _edge_box(edge, fraction), look_again)
            if crop is None or not again:
                log.info("Photo %s: text along the %s edge could not be cropped or looked at again.", use.name, edge)
                return None, verdict, why
            if not again.get("text"):
                log.info("Photo %s has text printed into it (%s); cropped away: the %s %.0f%%.", use.name,
                         why[len(TEXT_PREFIX):], edge, 100 * fraction)
                use, verdict = crop, again
                break
        else:
            log.info("Photo %s: text along the %s edge is still seen with the %s %.0f%% cut.", use.name, edge, edge,
                     100 * TEXT_TRY_BANDS[-1])
            return None, verdict, why
    if verdict.get("text"):
        why = TEXT_PREFIX + verdict_reason(verdict.get("reason", ""))
        crop, again = cropped_clear(use, verdict.get("edge", "none"), verdict.get("box") or [], look_again)
        if crop is None or not again or again.get("text"):
            if crop is not None:
                log.info("Photo %s: text is still there after its %s band was cropped (%s).", use.name,
                         verdict.get("edge"), (again or {}).get("reason", "not looked at"))
            return None, verdict, why
        log.info("Photo %s has text printed into it (%s); cropped away: the %s %.0f%%.", use.name, why[len(TEXT_PREFIX):],
                 verdict["edge"], 100 * _crop_band(verdict["edge"], verdict["box"]))
        use, verdict = crop, again
    if verdict.get("object"):
        what, edge, box = str(verdict["object"]), verdict.get("object_edge", "none"), verdict.get("object_box") or []
        if edge in ("top", "bottom", "left", "right") and len(box) != 4:
            # The edge without its extent: the light model names the side but often gives no box (Nazca photo 6's
            # wing, top edge, empty box, then opened the dev run of 2026-10-28). Cut a growing band from that edge,
            # looking again after each, up to the band that may be cut; still seen there, the photo is not used.
            for fraction in OBJECT_TRY_BANDS:
                crop, again = cropped_clear(use, edge, _edge_box(edge, fraction), look_again, EDGE_OBJECT_CROP, what)
                if crop is None or not again:
                    log.info("Photo %s: %s along the %s edge could not be cropped or looked at again; kept as it is.",
                             use.name, what, edge)
                    return use, verdict, ""
                if not again.get("object"):
                    log.info("Photo %s: %s along the %s edge; cropped away: the %s %.0f%%.", use.name, what, edge,
                             edge, 100 * fraction)
                    return crop, again, ""
            log.info("Photo %s: %s along the %s edge is still seen with the %s %.0f%% cut; not used.", use.name, what,
                     edge, edge, 100 * OBJECT_TRY_BANDS[-1])
            return None, verdict, OBJECT_PREFIX + what
        if edge not in ("top", "bottom", "left", "right"):
            # Named but on no edge: the photo stays as it is (a wrong guess must not cost a good photo), but it
            # never opens the video or is animated (intrusion_noted).
            log.info("Photo %s: %s noted, not along one edge in a band that can be cut; kept as it is.", use.name, what)
            return use, verdict, ""
        if _crop_band(edge, box) > TEXT_CROP_MAX:   # it takes too much of the picture: not used
            log.info("Photo %s: %s along the %s edge takes %.0f%% of it, more than the %.0f%% that may be cut.",
                     use.name, what, edge, 100 * _crop_band(edge, box), 100 * TEXT_CROP_MAX)
            return None, verdict, OBJECT_PREFIX + what
        crop, again = cropped_clear(use, edge, box, look_again, EDGE_OBJECT_CROP, what)
        if crop is None or not again or again.get("object"):
            log.info("Photo %s: %s along the %s edge %s; kept as it is.", use.name, what, edge,
                     "is still seen after its band was cropped" if crop is not None and again else
                     "could not be cropped away or looked at again")
            return use, verdict, ""
        log.info("Photo %s: %s along the %s edge; cropped away: the %s %.0f%%.", use.name, what, edge, edge,
                 100 * _crop_band(edge, box))
        use, verdict = crop, again
    return use, verdict, ""


CAPTION_STRIP_CROP = "caption_strip_crop"
PLATE_FRAME_CROP = "plate_frame_crop"


def crop_to_frame(path: Path, side: int = 0) -> Path | None:
    """A copy of `path` cut to the one picture on its sheet (photo_hygiene.picture_frame), or None when it is no such
    sheet or the copy would fall below the resolution a found photo needs. The printed titles, captions, plate numbers
    and colour charts in the margins go; nothing of the picture does (rc97: two engravings of the Description de
    l'Égypte were set aside for the lines above and below them). A picture a book's fold runs through is
    cut to one side of it: the larger, or the other with `side` 1. Kept, named and recorded as crop_text_band's copy."""
    from .image_presentation import full_image
    from .photo_hygiene import fold_sides, picture_frame
    path = Path(path)
    if full_image(path):
        return None
    with Image.open(path) as im:   # the stored pixels, as crop_text_band cuts them
        area = picture_frame(im)
        area = (fold_sides(im, area) + [None])[side] if area else None
        return _cropped_copy(path, im, area, PLATE_FRAME_CROP, {"pixels": list(area)}, ("frame", *map(str, area))) \
            if area else None


def _frame_copy(path: Path) -> bool:
    """Whether a file is a crop_to_frame copy (its lineage record's operation)."""
    from .lineage import sidecar
    import json as _json
    try:
        return _json.loads(sidecar(Path(path)).read_text(encoding="utf-8")).get("operation") == PLATE_FRAME_CROP
    except (OSError, ValueError, AttributeError):
        return False


def clear_frame(path: Path, verdict: dict[str, Any], look_again) -> tuple[Path | None, dict[str, Any]]:
    """(the copy cut to the picture on its sheet, its verdict) when a second look finds no text left in it and says it
    still shows the subject ("shows": a doorway or one painting of a wall may be framed like a plate), else (None,
    `verdict`). With a fold, the smaller side is looked at when the larger one does not do."""
    for side in (0, 1):
        try:
            crop = crop_to_frame(path, side)
        except (OSError, ValueError) as e:
            log.info("Photo %s: no picture could be cut from its sheet (%s).", Path(path).name, e)
            return None, verdict
        again = look_again(crop) if crop is not None else None
        if again and not again.get("text") and again.get("shows") is True:
            log.info("Photo %s: cut to the picture itself, off its printed sheet (%s).", Path(path).name,
                     verdict_reason(verdict.get("reason", "")))
            return crop, again
        if again:
            log.info("Photo %s: the picture cut from its sheet is not used (%s).", Path(path).name,
                     verdict_reason(again.get("reason", "")))
    return None, verdict


def without_caption_strips(photos: list[Path]) -> list[Path]:
    """`photos` with each provider caption bar printed along a top or bottom edge cropped away (photo_hygiene: no
    model, so it holds when the picture screen is off or cannot run; Richat's "Copernicus Sentinel data" bar went
    out on two posts, 2026-11-01). The copy is crop_text_band's (lineage, credit and resolution rules kept);
    a photo whose strip cannot be cut within those rules stays as it is. Videos and unreadable files are kept."""
    from .photo_hygiene import caption_strip
    out = []
    for p in photos:
        p = Path(p)
        if p.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp") or not p.is_file():
            out.append(p)
            continue
        try:
            with Image.open(p) as im:
                found = caption_strip(im)  # stored orientation: crop_text_band cuts the stored pixels
                h = im.size[1] if found else 1
        except OSError:
            found = None
        if not found:
            out.append(p)
            continue
        edge, px = found
        depth = round(1000 * px / h)
        box = [0, 0, depth, 1000] if edge == "top" else [1000 - depth, 0, 1000, 1000]
        crop = crop_text_band(p, edge, box, CAPTION_STRIP_CROP, "provider caption strip")
        if crop is not None:
            log.info("Photo %s: a caption strip along its %s edge (%d px) was cropped away.", p.name, edge, px)
        out.append(crop or p)
    return out


def without_burned_in_text(photos: list[Path], subject: str, minimum: int, about: str = "",
                           *, cached_only: bool = False) -> list[Path]:
    """The topic's reviewed photos without those that carry text printed into the picture (a museum placard,
    a caption strip, a scale bar): cropped on screen, the text shows cut off or under the captions (the
    Tunguska development run, 2026-10-25). Text in a band along one edge is cropped away instead (the copy is
    looked at again, and used only when its text is gone), and so is a foreign object along an edge (a wing, a
    window frame, a finger; Nazca 2026-10-28), when it lies within the band that may be cut (clear_edges); a larger
    one sets the photo aside. Each photo is looked at once; the verdict is cached beside it by its hash, so later
    runs pay nothing. Videos are kept. Never leaves fewer than `minimum` items: when it would, the photos stay and
    the run log says which carry text or an intrusion. `about` (own_lettering.about; else `subject`): what the topic is
    about. A picture of an object that is itself that subject (an old map of a topic about maps) keeps its own
    lettering. An older text verdict is renewed once. Before a recording, cached_only applies the same
    screen without making or renewing any model request."""
    from . import own_lettering
    from .credits import sha256_file
    import json as _json
    # The screen cache stays beside the topic's own photos: a caption-strip copy lives under cache/text_crop
    # (PR review, 2026-11-02: the whole pool's cache followed the first photo there).
    folder = Path(photos[0]).parent if photos else None
    own_of = {Path(p): own_lettering.of_file(Path(p), about or subject) for p in photos}
    photos = [p if own_of[Path(p)] else without_caption_strips([p])[0] for p in photos]   # a map's title is no strip
    if not config.PICTURE_VISION_CHECK or not photos:
        return list(photos)
    cache_path = folder / TEXT_SCREEN_FILE
    try:
        cache = _json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    except (OSError, ValueError):
        cache = {}
    changed, down = False, cached_only

    def _logged(verdict: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        # A cached reason is said without a model's stray notes or a run-on (llm.verdict_reason); the cache is as it was
        return {**verdict, "reason": verdict_reason(verdict.get("reason"))} if isinstance(verdict, dict) else verdict

    def verdict_for(p: Path) -> Optional[Dict[str, Any]]:
        nonlocal changed, down
        digest = sha256_file(p)
        verdict = cache.get(digest)
        # A verdict cached before answers were checked (ANSWER_CHECK) that cannot stand (unusable_verdict) is looked
        # at again, as an older screen's is: only those photos, not the whole pool (no screen-version bump).
        bad = unusable_verdict(verdict) if isinstance(verdict, dict) and not verdict.get("answer_check") else ""
        if bad and not down:
            log.info("Photo %s: its cached screen verdict is looked at again (%s).", p.name, bad)
        # A picture cut from its sheet is used only when its look says it shows the subject: one without is renewed
        unsaid = isinstance(verdict, dict) and "shows" not in verdict and _frame_copy(p)
        own = own_lettering.of_file(p, about or subject)
        older = bool(own) and isinstance(verdict, dict) and verdict.get("text") and (
            verdict.get("own_rule") != own_lettering.RULE)
        if (verdict is None or verdict.get("screen", 1) < TEXT_SCREEN_VERSION or bad or unsaid or older) and not down:
            seen = _text_verdict(picture_look(p, subject, TEXT_SCREEN_SIZE, **({"own": own} if own else {})))
            if seen is None:
                # Not looked at: an older verdict stands, or none (kept, asked again next run). The rest of this
                # pool is not asked now: each look would wait out its retry (a screen-version bump asks them all).
                down = True
                log.info("Picture screen could not run for %s; the other photos keep their verdicts this run.", p.name)
                return _logged(verdict)
            verdict = {"text": seen["text"], "reason": seen["reason"], "edge": seen["edge"], "box": seen["box"],
                       "shows": seen.get("shows"), "screen": TEXT_SCREEN_VERSION, "answer_check": ANSWER_CHECK}
            if own:
                verdict["own_rule"] = own_lettering.RULE
            if seen["object"]:   # written only when there is one: the record stays as it was for the rest
                verdict.update(object=seen["object"], object_edge=seen["object_edge"], object_box=seen["object_box"])
            if seen.get("invalid"):   # used this run, never cached: looked at again next run
                return {**verdict, "invalid": seen["invalid"]}
            cache[digest], changed = verdict, True
        return _logged(verdict)

    flagged, cropped = [], {}
    for p in photos:
        p = Path(p)
        if p.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp") or not p.is_file():
            continue
        verdict = verdict_for(p)
        if not verdict or not (verdict.get("text") or verdict.get("object")):
            continue
        use, _, why = clear_edges(p, verdict, verdict_for)
        if use is not None:
            cropped[p] = use
        else:
            flagged.append((p, why))
    if changed:
        try:
            with open(cache_path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(_json.dumps(cache, indent=1))
        except OSError as e:
            log.debug("Could not save the picture-text screen: %s", e)
    out = [cropped.get(Path(p), p) for p in photos]
    kept = [p for p in out if Path(p) not in {f for f, _ in flagged}]
    for p, why in flagged:
        log.info("Photo %s: %s%s.", p.name, why, "; set aside" if len(kept) >= minimum else "; kept, too few photos otherwise")
    return kept if len(kept) >= minimum else out
