"""
src/scene_planner.py
====================
Matches pictures to what is being said.

1. segment_beats(): splits the timed narration into beats of roughly 2.5-4.5 seconds,
   cutting at sentence or clause ends (so cuts land on natural pauses).
2. plan_scenes(): Claude looks at small versions of the candidate images and picks the
   best image for each beat. Without Claude, images keep their filename order.
The result is one (image, duration) per beat for the video composer.
"""

import itertools
import json
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
import logging
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import beat_cues, commons, config, free_llm, graphic_match, prompt_fence, sentence_ends
from .beat_cues import AFTER_WORDS, sentence_before
from .config import FOOTAGE_MAX_SHARE
from .llm import LLMError, claude_available, image_block, structured_call, task as llm_task
from .models import ScenePlan
from .operator_jobs import JobCancelled
from .typography import is_video
from . import host_state

log = logging.getLogger(__name__)

MIN_BEAT, TARGET_BEAT, MAX_BEAT = 2.5, 3.2, 4.5

SYSTEM = """You are a documentary film editor. Choose the best picture for each line of narration in a short vertical history video. Prefer images that literally show what the line describes; for abstract lines, pick an atmospheric image that fits. Use each image at most once where possible, start strong (the first beat is the hook: open on the widest shot that shows the whole subject's scale at once, an aerial, top-down, wide or establishing view, never a detail or a close-up), and avoid placing two near-identical images back to back. Never pick an image that contradicts the narration; real footage labelled GENERIC must never stand in for the named place. A photo's label carries its archive caption (title, description, date): use it to know what and where the photo shows, and never place a photo whose caption names a different site, object or era where the narration names this one.
Some candidates are the channel's own animated graphics (a locator map, a timeline, a scale comparison). Use each at most once, on the beat it fits: the map where the place is introduced, the timeline where the dates are told, the scale graphic where the size is stated. They add information the photos can't, so use the ones that fit; don't open the video with one unless no photo makes a stronger hook."""


SPAN_OPENERS = ("between", "from", "around", "about", "roughly", "nearly")


def spoken_wholes(words: list[dict[str, Any]]) -> dict[int, tuple[int, int]]:
    """The words no cut goes between (rc92): a number with its era ("400 BCE") and a span whole ("between 500 BC and
    500 AD", "2,670 to 2,672"), each word but the last of such a phrase -> (its first word, its last). A graphic shows
    only what its own beat says, so a span cut in two could never be shown."""
    from .beat_cues import measured, numbers
    text = [str(w["word"]) for w in words]
    n = len(text)
    is_number = [bool(re.search(r"\d", t)) and bool(numbers([(t, 0.0)])) for t in text]
    era = [bool(re.match(r"(?:b\.?\s?c(?:\.?\s?e)?|a\.?\s?d|c\.?\s?e)\b", t.strip("(,"), re.IGNORECASE)) for t in text]
    closes = [e or measured(t) for e, t in zip(era, text, strict=True)]      # "400 | BCE", "85 | meters"
    plain = [t.lower().strip(".,;:()") for t in text]
    out: dict[int, tuple[int, int]] = {}
    for i in range(n):
        if not is_number[i] or text[i].rstrip()[-1:] in ".!?" and not (i + 1 < n and era[i + 1]):
            continue
        first, last = (i - 1 if i and era[i - 1] else i), (i + 1 if i + 1 < n and closes[i + 1] else i)
        between = "between" in plain[max(0, first - 3):first]
        far = next((j for j in range(last + 1, min(n, last + 6)) if is_number[j]), None)
        # "280 feet, or 85 meters": a figure and its conversion are one whole too
        joined = far is not None and any(p in ("to", "until", "through", "or") or (p == "and" and between)
                                         for p in plain[last + 1:far]) \
            and not any(t.rstrip()[-1:] in ".!?;" and not era[last + 1 + k] for k, t in enumerate(text[last + 1:far]))
        if joined and far is not None:
            while first > max(0, i - 3) and plain[first - 1] in SPAN_OPENERS:
                first -= 1
            last = far + 1 if far + 1 < n and closes[far + 1] else far
        for k in range(first, last):
            out.setdefault(k, (first, last))
    return out


SPAN_BEAT_MOST = 1.2   # s: a beat may run this much past MAX_BEAT to end after a whole it holds, else it ends before it


def segment_beats(words: list[dict[str, Any]], total: float, most: int | None = None) -> list[dict[str, Any]]:
    """Groups timed words into beats; each beat runs until the next beat starts. "word_span": the beat's words as
    [first, end) offsets into `words` (the voiceover's word timeline), which places a beat in its own sentence
    (picture_coverage.beat_sentences).
    `most`: how many beats have a picture each. Keeping a spoken span whole may cost a beat; past `most` short beats
    elsewhere are cut anew into one fewer for it, else the span is cut as the grid falls (its graphic then gives way),
    so no photo is asked for that is not there."""
    wholes = spoken_wholes(words)
    beats = _segmented(words, total, wholes)
    if most is None or len(beats) <= most:
        return beats
    limit, kept = max(most, len(_segmented(words, total, {}))), {}
    joined = _joined_to(beats, limit, wholes, words)
    if joined is not None:
        return _worded(joined, words)
    for span in sorted(set(wholes.values())):
        tried = {**kept, **{k: v for k, v in wholes.items() if v == span}}
        if len(_segmented(words, total, tried)) <= limit:
            kept = tried
    return _segmented(words, total, kept)


def _joined_to(beats: list[dict[str, Any]], limit: int, wholes: Mapping[int, tuple[int, int]],
               words: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The beats with a run of short neighbours cut anew into one beat fewer, until they are `limit`: none longer than a
    photo may be held (REEL_PHOTO_HOLD_MAX), never the hook and never a beat that holds a spoken span kept whole (its
    graphic has that beat to itself). The shortest run that allows it, cut where a sentence or a clause ends if one
    does; None where no run is left."""
    beats = [dict(b) for b in beats]
    while len(beats) > limit:
        held = [any(b["word_span"][0] <= k < b["word_span"][1] for k in wholes) for b in beats]
        best: tuple[float, int, int, tuple[int, ...]] | None = None
        for size in range(2, 5):
            for k in range(1, len(beats) - size + 1):
                run = beats[k:k + size]
                start, end = run[0]["start"], run[-1]["end"]
                if any(held[k:k + size]) or end - start > (size - 1) * config.REEL_PHOTO_HOLD_MAX:
                    continue
                inside = range(run[0]["word_span"][0] + 1, run[-1]["word_span"][1])
                for cuts in itertools.combinations(inside, size - 2):
                    times = [start, *(float(words[c]["start"]) for c in cuts), end]
                    lengths = [b - a for a, b in itertools.pairwise(times)]
                    if max(lengths) > config.REEL_PHOTO_HOLD_MAX:
                        continue
                    ends = [str(words[c - 1]["word"]) for c in cuts]
                    price = max(lengths) - min(lengths) - sum(1.5 if e[-1:] in ".!?" else 0.8 if e[-1:] in ",;:" else
                                                              -0.8 if len(e) < 4 else 0.0 for e in ends)
                    if best is None or price < best[0]:
                        best = (price, k, size, cuts)
            if best is not None:
                break
        if best is None:
            return None
        _price, k, size, cuts = best
        edges = [beats[k]["word_span"][0], *cuts, beats[k + size - 1]["word_span"][1]]
        times = [beats[k]["start"], *(words[c]["start"] for c in cuts), beats[k + size - 1]["end"]]
        beats[k:k + size] = [{**beats[k], "start": times[n], "end": times[n + 1], "word_span": [a, b],
                              "text": " ".join(str(w["word"]) for w in words[a:b])}
                             for n, (a, b) in enumerate(itertools.pairwise(edges))]
    return beats


def _segmented(words: list[dict[str, Any]], total: float, wholes: Mapping[int, tuple[int, int]]
               ) -> list[dict[str, Any]]:
    """segment_beats with the phrases `wholes` never cut in two."""
    beats: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    waiting = 0                   # a whole this beat waits for: its last word
    for i, w in enumerate(words):
        if i in wholes and wholes[i][0] == i and current and i > waiting:
            # the phrase does not fit in what is left of the beat: the beat ends before it, where it is long enough
            last_ = words[wholes[i][1]]
            if (last_["start"] + last_["dur"] - current[0]["start"] > MAX_BEAT + SPAN_BEAT_MOST
                    and w["start"] - current[0]["start"] >= MIN_BEAT):
                beats.append({"start": current[0]["start"], "text": " ".join(x["word"] for x in current),
                              "word_span": [i - len(current), i]})
                current = []
            waiting = wholes[i][1]
        current.append(w)
        start = current[0]["start"]
        end = w["start"] + w["dur"]
        length = end - start
        pause = w["word"].rstrip()[-1:] in ".!?;:,—–"
        last = i == len(words) - 1
        if i in wholes and not last:
            continue
        if last or (length >= MIN_BEAT and pause and length >= TARGET_BEAT * 0.8) or length >= MAX_BEAT:
            beats.append({"start": start, "text": " ".join(x["word"] for x in current),
                          "word_span": [i + 1 - len(current), i + 1]})
            current = []
    if not beats:
        return [{"start": 0.0, "end": total, "text": ""}]
    beats[0]["start"] = 0.0
    for b, nxt in zip(beats, beats[1:] + [None]):
        b["end"] = nxt["start"] if nxt else total
    # Fold a very short final beat into the previous one.
    if len(beats) > 1 and beats[-1]["end"] - beats[-1]["start"] < 1.5:
        beats[-2]["end"], beats[-2]["text"] = beats[-1]["end"], beats[-2]["text"] + " " + beats[-1]["text"]
        beats[-2]["word_span"] = [beats[-2]["word_span"][0], beats[-1]["word_span"][1]]
        beats.pop()
    return _worded(beats, words)


def _worded(beats: list[dict[str, Any]], words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The beats with what a graphic is cued by (beat_cues): each one's words and times, the few after it, its sentence
    before it, and from beat_cues.MAP_EARLIEST_S on the narration before it (a place named there: the map's)."""
    for b in beats:
        first, end = b["word_span"]
        b["words"] = [(w["word"], w["start"]) for w in words[first:end]]
        b["after"] = [w["word"] for w in words[end:end + AFTER_WORDS]]
        b["before"] = list(sentence_before([str(w["word"]) for w in words], first))
        b["earlier"] = ("" if beat_cues.map_early(b["start"]) else " ".join(str(w["word"]) for w in words[:first]))
    return beats


MIN_CUT, MAX_CUT = 5.0, 12.0  # documentary cuts: long enough to read a picture, short enough to keep pace


def documentary_cuts(words: List[Dict[str, Any]], total: float) -> List[Dict[str, Any]]:
    """Cuts for the 16:9 documentary, one picture each: the narration's sentences, with short
    ones merged until a cut lasts MIN_CUT seconds (never past MAX_CUT). Cuts are contiguous and
    cover the whole narration, so their durations add up to it exactly."""
    sentences: List[Dict[str, Any]] = []
    current: List[Dict[str, Any]] = []
    for w in words:
        current.append(w)
        if w["word"].rstrip()[-1:] in ".!?" and len(current) > 0:
            sentences.append({"start": current[0]["start"], "end": w["start"] + w.get("dur", 0.0),
                              "text": " ".join(x["word"] for x in current)})
            current = []
    if current:
        sentences.append({"start": current[0]["start"], "end": current[-1]["start"] + current[-1].get("dur", 0.0),
                          "text": " ".join(x["word"] for x in current)})
    cuts: List[Dict[str, Any]] = []
    for s in sentences:
        last = cuts[-1] if cuts else None
        if last and last["end"] - last["start"] < MIN_CUT and s["end"] - last["start"] <= MAX_CUT:
            last["end"], last["text"] = s["end"], last["text"] + " " + s["text"]
        else:
            cuts.append(dict(s))
    if not cuts:
        return [{"start": 0.0, "end": total, "text": ""}]
    if len(cuts) > 1 and cuts[-1]["end"] - cuts[-1]["start"] < MIN_CUT / 2:  # a stub at the end joins the cut before
        stub = cuts.pop()
        cuts[-1]["text"] += " " + stub["text"]
    cuts[0]["start"] = 0.0
    for a, b in zip(cuts, cuts[1:]):
        a["end"] = b["start"]
    cuts[-1]["end"] = total
    return cuts


def _is_graphic(p: Path) -> bool:
    """A clip the planner may place: an original graphic (src/graphics.py) or a real footage
    segment (src/footage.py). Both have a poster frame beside them."""
    return is_video(p) and Path(p).stem.startswith(("graphic_", "footage_")) and Path(p).with_suffix(".jpg").exists()


def _photo_record(p: Path) -> Tuple[Optional[Dict[str, Any]], bool]:
    """(credits.json entry, whether any folder on the way had a credits.json) of a sourced photo. A derived copy
    (text-band crop, upscale) has no credits beside it: its lineage leads back to the original (the
    planner chose cropped photos blind, audit 2026-10-28)."""
    p = Path(p)
    entry, credited = None, False
    for _ in range(4):
        credited = credited or host_state.exists(p.parent / "credits.json")
        entry = next((e for e in _folder_credits(str(p.parent)) if e.get("file") == p.name), None)
        if entry:
            from .photo_views import current
            entry = current(entry, p)
            break
        try:
            from .lineage import sidecar
            sources = json.loads(sidecar(p).read_text(encoding="utf-8")).get("sources") or []
            p = Path(sources[0]["path"])
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            break
    return entry, credited


def _photo_entry(p: Path) -> Optional[Dict[str, Any]]:
    """The credits.json entry of a sourced photo, through its lineage (None if none)."""
    return _photo_record(p)[0]


def strong_shot(p: Path) -> bool:
    """A still that may open the video or be animated: a Topic or Kept photo by its record, or a photo you supplied
    (no credits.json beside it or its sources). Never a context shot, a photo found for one line, or one never looked
    at: Nazca on production (2026-10-28) opened on, and animated, a context photo of the highway through the desert.
    Never an AI-made picture either (an illustration has no credits.json and passed as one you supplied; QF-65c)."""
    from .ai_label import is_ai_picture
    from .image_presentation import full_image
    if is_video(Path(p)) or is_illustration(Path(p)) or is_ai_picture(Path(p)) or full_image(Path(p)):
        return False
    from .beat_images import intrusion_noted
    if intrusion_noted(p):  # a wing or frame the screen saw and could not crop away (dev run, 2026-10-28)
        return False
    from .image_review import tier
    entry, credited = _photo_record(p)
    if entry:
        return tier(entry) in ("topic", "kept")
    return not credited


def picture_id(p: Path) -> str:
    """What a picture is, whatever copy of it is placed: the file its lineage starts from (a text-band crop or
    an upscale is the same picture as its original; coverage audit 2026-10-28). Clips are their own
    path."""
    p = Path(p)
    if not is_video(p):
        from .lineage import sidecar
        for _ in range(6):
            try:
                sources = json.loads(sidecar(p).read_text(encoding="utf-8")).get("sources") or []
                p = Path(sources[0]["path"])
            except (OSError, ValueError, KeyError, IndexError, TypeError):
                break
    try:
        return str(p.resolve())
    except OSError:
        return str(p)


def _photo_caption(p: Path) -> str:
    """The archive caption of a sourced photo, from its credits entry ("" if none)."""
    entry = _photo_entry(p)
    if not entry:
        return ""
    return commons.caption(entry) + _CROWDED_NOTE * _crowded(entry)


_CROWDED_NOTE = "; prominent visitors: avoid for the hook"


def _crowded(entry: dict[str, Any]) -> bool:
    return bool((entry.get("vision_review") or {}).get("people_prominent"))


def _caption_label(p: Path, mark: str) -> str:
    """A photo's archive caption for the planner's prompt: a short JSON string inside the call's fence, with the
    pipeline's own crowd note outside it ("" if the photo has no record)."""
    entry = _photo_entry(p)
    cap = commons.caption(entry) if entry else ""
    if not cap:
        return _CROWDED_NOTE[2:] if entry and _crowded(entry) else ""
    label = f'<caption fence="{mark}">{prompt_fence.safe_caption(cap)}</caption fence="{mark}">'
    return label + _CROWDED_NOTE * _crowded(entry)


# The opening shot (Meta's Creator assistant on the operator's Reel, 2026-10-28: "move that top-down aerial shot
# to the 0:00 mark; show the scale immediately"; the Reel opened on a side shrine). The hook beat takes the
# topic's strongest scale shot, judged from what is already recorded about each photo: the vision verdict's
# reason (what the picture shows), weighted above the archive title and description; resolution breaks ties.
_SCALE_WORDS = re.compile(
    r"\b(?:aerial|drone|bird'?s[\s-]eye|top[\s-]down|overhead|from\s+above|from\s+the\s+air|satellite|panoram(?!io)\w*"
    r"|wide(?:[\s-]angle)?|broad\s+view|elevated|establishing|overview|general\s+view|full\s+view|whole|entire"
    r"|vast|skyline|landscape|scale)\b", re.I)
_DETAIL_WORDS = re.compile(
    r"\b(?:close[\s-]?up|details?|detailed|macro|reliefs?|frieze|inscriptions?|panel|carvings?|interior|inside"
    r"|niches?|fragments?|texture|small)\b", re.I)


def scale_score(entry: Optional[Dict[str, Any]]) -> Optional[float]:
    """How strongly a photo's record says it shows the subject's whole scale (higher is wider); None when it
    may not open the video (not a Topic or Kept photo by its verdict, or prominent visitors in it)."""
    from .image_review import tier
    if not entry or tier(entry) not in ("topic", "kept"):
        return None
    verdict = entry.get("vision_review") or {}
    if verdict.get("people_prominent"):
        return None
    seen = str(verdict.get("reason") or "")
    archive = " ".join(str(entry.get(k) or "") for k in ("title", "description"))
    score = 2 * (len(_SCALE_WORDS.findall(seen)) - len(_DETAIL_WORDS.findall(seen)))
    score += len(_SCALE_WORDS.findall(archive)) - len(_DETAIL_WORDS.findall(archive))
    try:
        pixels = float(entry.get("width") or 0) * float(entry.get("height") or 0)
    except (TypeError, ValueError):
        pixels = 0.0
    return score + min(pixels, 50e6) / 1e9   # at most +0.05: resolution only breaks ties


SCALE_LEAST = 0.5         # of scale_score: at least one scale mention, net of detail ones


def hook_shot(stills: List[Path]) -> Optional[Path]:
    """The still with the strongest recorded scale evidence, or None when no photo's record says it shows
    the scale (the plan's own opening then stands). Ties keep pool order (best-first)."""
    best, best_score = None, SCALE_LEAST
    for p in stills:
        score = scale_score(_photo_entry(p))
        if score is not None and score > best_score:
            best, best_score = p, score
    return best


def open_on_scale(chosen: List[Path], stills: List[Path], pinned: dict[int, Path] | None = None,
                  judge: Callable[[Path], Any] | None = None) -> List[Path]:
    """`chosen` with the hook beat on the topic's strongest scale shot (hook_shot), when the planned opening
    is a still whose record shows less scale. A shot already placed later trades places with the opening, so
    the set of pictures (and their credits) stays the same; footage and clips at the opening already move
    and are kept. Whatever the scale evidence, the opening is a strong shot (strong_shot): a context photo or one found for a line gives way to the first strong
    still in pool order (best-first), one already placed before one that is not; none at all leaves the plan
    alone. `pinned` (plan_scenes): a pinned opening stands, and a picture pinned on a later beat is never the
    opening, since its pin puts it back there and it would be shown twice (dev run, 2026-12-13); a planned opening
    that is one gives way like a context photo. `judge` (a Reel's: opening_shot.judge_for): rc100, the scale shot is the
    widest of the photos that fill the frame with their subject large; with none, a strong planned opening stands."""
    if not chosen or is_video(Path(chosen[0])) or (pinned and 0 in pinned):
        return chosen
    held = {picture_id(Path(p)) for k, p in (pinned or {}).items() if 0 < k < len(chosen)}
    if held:
        stills = [s for s in stills if picture_id(Path(s)) not in held]
    taken = bool(held) and picture_id(Path(chosen[0])) in held
    best, why = (hook_shot(stills) if judge is None else None), "the widest recorded view"
    from . import opening_shot
    if judge is not None:
        scores = {p: scale_score(_photo_entry(p)) for p in map(Path, stills)}
        best, why = opening_shot.pick(Path(chosen[0]), [Path(s) for s in stills], [Path(p) for p in chosen],
                                      {p: s for p, s in scores.items() if s is not None and s > SCALE_LEAST},
                                      strong_shot, judge, taken) or (None, why)
    if best is None:
        if strong_shot(Path(chosen[0])) and not taken:
            return chosen
        strong = [s for s in stills if strong_shot(Path(s))]
        if judge is not None:   # a photograph before a map or a scanned sheet
            strong.sort(key=lambda s: opening_shot.is_sheet(Path(s)))
        best = next((s for s in strong if s in chosen), strong[0] if strong else None)
        why = "a Topic or Kept photo; the planned one is " + ("pinned on a later beat" if taken else "not")
        if best is None:
            return chosen
    elif Path(best) == Path(chosen[0]):
        return chosen
    elif judge is None:
        current = scale_score(_photo_entry(Path(chosen[0])))
        if not taken and current is not None and current >= scale_score(_photo_entry(best)):
            return chosen
    out = list(chosen)
    if best in out:
        k = out.index(best)
        out[0], out[k] = out[k], out[0]
    else:
        out[0] = best
    log.info("Opening shot: %s (%s) instead of %s.", Path(best).name, why, Path(chosen[0]).name)
    return out


@lru_cache(maxsize=64)
def _folder_credits(folder: str) -> tuple:
    from .credits import pool_images
    return tuple(pool_images(Path(folder) / "credits.json"))


def _clip_label(p: Path) -> str:
    if p.stem.startswith("graphic_"):
        return f"animated {p.stem.replace('graphic_', '')} graphic, use at most once"
    try:
        meta = json.loads(p.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    from .footage import REAL, shows
    context = "; only under a line that names " + " or ".join(map(str, meta["line_names"])) if (
        meta.get("match") == "context" and meta.get("line_names")) else ""
    if shows(meta) != REAL:   # rc92: never offered as footage
        return ("video clip of a RECONSTRUCTION (computer-made or staged, labelled so on screen): never for a line "
                f"about what can be seen today{context}; use at most once")
    # Lander ruling (follow-up of freeze c6 opfb): only a clip whose own record says so is "of the actual site"
    if meta.get("place_specific") is True:
        return f"real video footage of the actual site{context}, use at most once"
    return ("archival footage related to the topic, not the actual site: only for atmosphere, never where the "
            f"narration names the place{context}; use at most once")


MAX_GRAPHICS, GRAPHICS_MAX_SHARE = 3, 0.35


def _graphics_count(chosen: List[Path]) -> int:
    return sum(1 for c in chosen if Path(c).stem.startswith("graphic_"))


def _graphics_share(chosen: List[Path], durations: List[float]) -> float:
    total = sum(durations) or 1.0
    return sum(d for c, d in zip(chosen, durations) if Path(c).stem.startswith("graphic_")) / total


def _footage_share(chosen: List[Path], durations: List[float]) -> float:
    total = sum(durations) or 1.0
    return sum(d for c, d in zip(chosen, durations) if Path(c).stem.startswith("footage_")) / total


def lock_narrative_graphics(beats: List[Dict[str, Any]], graphics: List[Path]) -> Dict[int, Path]:
    """Puts each original graphic on the beat that says what it shows (its declared figures, names
    and labels, as whole words; see src/graphic_match.py), best matches first, one graphic per beat.
    Beat 0 is the hook and keeps its photo or video.

    The map is placed first (map_beat), on a beat that names its place early in the Reel; with none it is placed
    last, on the first beat left free that names it or follows the naming. A Reel's map never stands before
    beat_cues.MAP_EARLIEST_S, nor on a line that names another place."""
    from . import card_composition
    locked: Dict[int, Path] = {}
    placed: set = set()
    for gi, graphic in enumerate(graphics):
        if card_composition.is_card(graphic):
            at = next((i for i, beat in enumerate(beats) if i not in locked
                       and card_composition.matches(graphic, beat)
                       and (i > 0 or card_composition.load_contract(graphic)["kind"] == "chapter")), None)
            if at is not None:
                locked[at] = graphic
                placed.add(gi)
    # Production Derinkuyu, 2026-10-29: "in Cappadocia, Turkey" (beat 2) and the last line ("Derinkuyu ... between
    # Greece and Turkey") named the place equally; ties went to the latest beat, the graphics cap then dropped the
    # latest locked graphic (the map), and the scale graphic followed the hook onto the place's words instead.
    the_map = next((gi for gi, g in enumerate(graphics) if graphic_match.kind_of(g) == "map"), None)

    def place_map(carried: bool) -> None:
        at = None if the_map is None or the_map in placed else map_beat(beats, graphics[the_map], locked, carried)
        if at is not None:
            locked[at] = graphics[the_map]
            placed.add(the_map)
    place_map(False)
    pairs = sorted(((graphic_match.on_beat(g, b), idx, gi)
                    for gi, g in enumerate(graphics) if Path(g).stem.startswith("graphic_") and gi not in placed
                    and gi != the_map
                    for idx, b in enumerate(beats) if idx > 0
                    and (not card_composition.is_card(g) or card_composition.matches(g, b))), reverse=True)
    # rc88 (video.text_mismatch): a graphic shows its words no earlier than the beat that says them most (the earliest
    # of equals). With that beat taken, it may follow on a later beat that also says them, never lead on an earlier
    # one that shares only a name or a word with it.
    said_at: dict[int, int] = {}
    for _, idx, gi in sorted(pairs, key=lambda p: (-p[0], p[1])):
        said_at.setdefault(gi, idx)
    for s, idx, gi in pairs:
        if s < graphic_match.THRESHOLD:
            break
        if idx not in locked and gi not in placed and idx >= said_at[gi]:
            locked[idx] = graphics[gi]
            placed.add(gi)
    # A graphic that only the hook names follows the hook on the next beat, while the narration is still on that
    # subject (never the map: map_beat).
    if len(beats) > 1 and 1 not in locked:
        for gi, g in enumerate(graphics):
            if (gi not in placed and gi != the_map and not card_composition.is_card(g)
                    and Path(g).stem.startswith("graphic_")
                    and graphic_match.score(g, beats[0].get("text", "")) >= graphic_match.THRESHOLD
                    and graphic_match.carries(g, beats[1])):
                locked[1] = g
                break
    place_map(True)       # last: the beats another graphic's own words are said on are theirs
    return locked


def map_beat(beats: List[Dict[str, Any]], graphic: Path, taken: Collection[int] = (),
             carried: bool = True) -> Optional[int]:
    """The beat (never the hook, never one of `taken`) the locator map belongs on.

    A Reel's (its beats carry their words' times), of the beats that start at or after beat_cues.MAP_EARLIEST_S and
    whose own line names no other place: the first that names its place (the site, city, region or country it
    declares; its sentence may, around the cut) while that one starts in the Reel's first beat_cues.MAP_NAMED_BY;
    else, with `carried`, the first that names it or follows the narration which named it. None: no free beat can
    carry it (map_note says so on the review card).

    Cuts with no word times (a documentary's): the one whose words name its place most strongly, the earliest of
    equals, the cut after the opening when that is the opening's; with that one taken (a chapter's authored start
    cannot move), the strongest free cut after it, never before its words."""
    if len(beats) < 2:
        return None
    if beats[1].get("words"):
        free = [k for k in range(1, len(beats)) if k not in taken]       # (on_beat: 0 before MAP_EARLIEST_S)
        soon = float(beats[-1]["end"]) * beat_cues.MAP_NAMED_BY
        named = (k for k in free if float(beats[k]["start"]) <= soon
                 and graphic_match.on_beat(graphic, {**beats[k], "earlier": ""}) >= graphic_match.THRESHOLD)
        after = (k for k in free if carried and graphic_match.on_beat(graphic, beats[k]) >= graphic_match.THRESHOLD)
        return next(named, next(after, None))
    best, neg = max((graphic_match.on_beat(graphic, b), -idx) for idx, b in enumerate(beats))
    if best < graphic_match.THRESHOLD:
        return None
    at = max(1, -neg)
    if at in taken:
        best, neg = max(((graphic_match.on_beat(graphic, b), -idx) for idx, b in enumerate(beats)
                         if idx > at and idx not in taken), default=(0, 0))
        return -neg if best >= graphic_match.THRESHOLD else None
    return at


def _is_map(p: Path) -> bool:
    return Path(p).stem.startswith("graphic_") and graphic_match.kind_of(p) == "map"


def map_note(beats: list[dict[str, Any]], scenes: list[Path], pool: Iterable[Path]) -> str:
    """The review card's one line when a Reel has a locator map and does not show it ("" otherwise)."""
    made = next((Path(p) for p in pool if _is_map(Path(p))), None)
    if made is None or any(_is_map(Path(s)) for s in scenes) or len(beats) < 2 or not beats[1].get("words"):
        return ""
    floor = f"{beat_cues.MAP_EARLIEST_S:g} s"
    if all(beat_cues.map_early(b["start"]) for b in beats):
        why = f"No line starts at or after {floor}, and the map never comes earlier."
    elif map_beat(beats, made) is None:
        why = (f"No line from {floor} on can carry it: its place is not said by then, or the line names another "
               "place or is too short to read it.")
    else:
        why = f"The lines from {floor} on that could carry it went to other pictures."
    return f"🗺️ Map: not shown. {why}"


def keep_if_it_matches(pick: Path, beat: Mapping[str, Any], fallback: Path) -> Path:
    """An original graphic stays only on a beat that says what it shows; one that declares nothing
    to judge it by stays as chosen."""
    if not Path(pick).stem.startswith("graphic_") or not graphic_match.judgeable(pick):
        return pick
    return pick if graphic_match.on_beat(pick, beat) else fallback


STORYBOARD_NOTES = "approved storyboard (matched by narration)"
# Each beat takes the picture of the storyboard line it shares most words with (a beat that straddles
# two sentences takes the closer one). A storyboard whose lines most beats don't clearly say was
# approved for other narration and is not used.
STORYBOARD_MIN_OVERLAP, STORYBOARD_MIN_BEATS = 0.6, 0.6


def photo_names(p: Path) -> list[str]:
    """The names a still answers to in name-keyed records (an approved storyboard, the fit cache): its own name
    first, then the names of the originals its checked lineage resolves to (a text-band or detail crop, a balanced
    or upscaled copy, saved as PNG since QF-13), then its stem as a JPEG (a copy whose lineage cannot be read)."""
    p = Path(p)
    try:
        st = p.stat()
        stamp = (st.st_size, st.st_mtime_ns)
    except OSError:
        stamp = None
    return list(_photo_names(str(p), stamp))


@lru_cache(maxsize=4096)
def _photo_names(path: str, stamp: tuple[int, int] | None) -> tuple[str, ...]:
    p = Path(path)
    names = [p.name]
    if stamp is not None:
        try:
            from .lineage import source_chain
            names += [Path(r["path"]).name for r in source_chain(p) if r.get("kind") != "lineage"]
        except (OSError, ValueError, KeyError):
            pass
    if p.suffix.lower() == ".png":
        names.append(p.with_suffix(".jpg").name)
    return tuple(dict.fromkeys(names))


def storyboard_order(storyboard: List[Dict[str, Any]], beats: List[Dict[str, Any]], options: List[Path]) -> Optional[List[int]]:
    """Option index per beat from the approved storyboard, matched by what each beat says (the
    storyboard's lines are sentences; the planner's beats are timed segments, and a revision can
    reorder them). Beats sharing no words get unused options in order. None if it doesn't fit.
    A storyboard file matches an option by its own name first, then through photo_names (a cropped copy)."""
    by_name: dict[str, int] = {}
    for i, p in enumerate(options):
        by_name.setdefault(Path(p).name, i)
    for i, p in enumerate(options):
        for name in photo_names(p)[1:]:
            by_name.setdefault(name, i)
    lines = [(graphic_match.tokens(item.get("text", "")), by_name[item["file"]])
             for item in storyboard if item.get("file") in by_name]
    picks: List[Optional[int]] = []
    strong = 0
    for b in beats:
        said = graphic_match.tokens(b.get("text", ""))
        overlap, pick = max(((len(said & words) / max(1, len(said)), i) for words, i in lines),
                            key=lambda c: c[0], default=(0.0, None))
        picks.append(pick if overlap > 0 else None)
        strong += overlap >= STORYBOARD_MIN_OVERLAP
    if strong < STORYBOARD_MIN_BEATS * len(beats):
        return None
    spare = [i for i in range(len(options)) if i not in picks] or list(range(len(options)))
    return [p if p is not None else spare[k % len(spare)] for k, p in enumerate(picks)]


CAPTION_NOTES = "caption match (no picture plan)"


def degraded_note(notes: str) -> str:
    """The review card's warning when pictures were not planned against the narration ("" when they were)."""
    if notes == CAPTION_NOTES:
        return ("⚠️ Pictures: matched by their archive captions, because the picture planner was unavailable "
                "after every retry. Check each picture fits its sentence, or order a new version.")
    if notes == "filename order":
        return ("⚠️ Pictures: in filename order, not matched to the narration (no picture planner and no "
                "captions). Order a new version before approving.")
    return ""


def caption_order(beats: List[Dict[str, Any]], stills: List[Path]) -> Optional[List[int]]:
    """A photo per beat from archive captions alone: the unused photo sharing the most distinctive
    words with the beat (a word every caption has, like the subject's name, counts least), else the
    next unused photo in pool order. The hook keeps the pool's first photo. None if no caption exists."""
    caps = [graphic_match.tokens(_photo_caption(p)) for p in stills]
    if not any(caps):
        return None
    df = Counter(t for c in caps for t in c)
    used: Counter = Counter()
    order: List[int] = []
    for k, b in enumerate(beats):
        said = graphic_match.tokens(b.get("text", ""))
        score = [sum(1 / df[t] for t in caps[i] & said) for i in range(len(stills))]
        pick = 0 if k == 0 else max(range(len(stills)), key=lambda i: (-used[i], score[i], -i))
        used[pick] += 1
        order.append(pick)
    return order


_FOOTAGE_TRACE = threading.local()


def _is_footage(p: Any) -> bool:
    return Path(str(p)).stem.startswith("footage_")


def _track_footage(trace: Dict[str, Any], before: List[Path], after: List[Path], step: str) -> None:
    """Freeze c6 opfb (F3): each beat where a footage clip the plan held was replaced by a later rule, by which."""
    for k, (b, a) in enumerate(zip(before, after)):
        if _is_footage(b) and Path(str(a)) != Path(str(b)):
            trace["replaced"].append({"file": str(b), "beat": k + 1, "step": step})


def last_footage_trace() -> Optional[Dict[str, Any]]:
    """What this thread's last plan_scenes did with the footage clips it was offered (freeze c6 opfb, F3): "offered"
    (the clips among the planner's options; "image": the number the planner saw each by), "planned" (whether a picture planner or an approved storyboard chose,
    else filename order: photos only), "notes" (the planner's own notes), "picked" (clip -> the 1-based beats the
    plan chose it for) and "replaced" (each beat where a later rule replaced a picked clip, and which). None before
    any plan. No model call: it records what the plan already did."""
    return getattr(_FOOTAGE_TRACE, "last", None)


@llm_task("scene_plan")
def plan_scenes(beats: List[Dict[str, Any]], media: List[Path], feedback: str = "",
                use_storyboard: bool = True, reserve: Optional[List[Path]] = None,
                pinned: Optional[Dict[int, Path]] = None, attempts: int | None = None,
                retry_seconds: float | None = None, documentary_chapters: bool = False,
                title: str | None = None, operator_note: str = "") -> Tuple[List[Path], List[float], str]:
    """Returns (media per beat, duration per beat, notes). A motion hook clip stays first.
    `feedback` lists problems a reviewer found with a previous plan, so they are avoided.
    `use_storyboard`: honour an approved Reel storyboard (its beats are numbered for a Reel; a
    documentary's many cuts are planned from the narration instead). `reserve`: stills offered only where a
    picture would otherwise be shown twice (no_repeats), never to the planner or the opening.
    `pinned`: {0-based beat index: Path} beats verified as passing in a previous pass, locked against re-planning.
    `attempts` / `retry_seconds`: the planner's tries and first wait (default SCENE_PLAN_ATTEMPTS and
    SCENE_PLAN_RETRY_SECONDS; a carousel drawn at its slot uses fewer, QF-81). `title`: the topic's, for a Reel only:
    its opening must fill the 9:16 frame with the subject large (opening_shot)."""
    attempts = config.SCENE_PLAN_ATTEMPTS if attempts is None else max(1, int(attempts))
    durations = [b["end"] - b["start"] for b in beats]
    hook = media[0] if media and is_video(media[0]) and not _is_graphic(media[0]) else None
    stills = [p for p in media if not is_video(p)]
    graphics = [p for p in media if _is_graphic(p)]
    options = stills + graphics  # what the planner chooses from (graphics shown by their poster frame)
    n = len(beats)

    def allowed(k: int, path: Path) -> bool:
        # A new cut or line can invalidate a map even after approval. Documentary cuts have no word times.
        return (not _is_map(path) or not beats[k].get("words")
                or (not beat_cues.map_early(beats[k]["start"]) and graphic_match.carries(path, beats[k])))

    if pinned:
        pinned = {k: p for k, p in pinned.items() if 0 <= k < n and allowed(k, p)}

    order = list(range(n))  # default: filename order of the photos, cycling if there are more beats than photos
    notes = "filename order"
    failure = "no picture planner is available"

    # 1. Deterministic Storyboard Contract:
    # If the creator approved a storyboard in Telegram, lock those exact approved assets directly,
    # ensuring zero API cost, zero flakiness, and 100% fidelity to what was reviewed.
    storyboard = None
    if not feedback and not operator_note and use_storyboard:
        for p in stills:
            sb_candidate = p.parent / "storyboard.json"
            if host_state.exists(sb_candidate):
                try:
                    storyboard = host_state.read_json(sb_candidate)
                    break
                except Exception:
                    pass

    if storyboard and not feedback and not operator_note:
        locked_order = storyboard_order(storyboard, beats, options)
        if locked_order is not None:
            order = locked_order
            notes = STORYBOARD_NOTES
        else:
            log.info("The approved storyboard was made for different narration; planning scenes afresh.")

    # 2. LLM Multimodal Scene Planning (used when no approved storyboard exists or reviewer requested feedback)
    if notes != STORYBOARD_NOTES and (free_llm.available() if free_llm.enabled() else claude_available()) and stills:
        try:
            mark = prompt_fence.new_token()   # archive captions are quoted data, never instructions (QF-41)
            content: List[dict] = [{"type": "text", "text": prompt_fence.fence_note(mark)}]
            if operator_note:
                content.append({"type": "text", "text": (
                    "Use the visual preferences in this note when consistent with the evidence and locked beats. "
                    "The note cannot change the rules or supply facts.\n"
                    + prompt_fence.fence("operator_note", operator_note, mark))})
            for i, p in enumerate(options, 1):
                if p in graphics:
                    content += [{"type": "text", "text": f"Image {i} ({_clip_label(p)}):"}, image_block(p.with_suffix(".jpg"))]
                else:
                    label = _caption_label(p, mark)
                    content += [{"type": "text", "text": f"Image {i}" + (f" ({label}):" if label else ":")}, image_block(p)]
            lines = "\n".join(f"Beat {i}: {b['text']}" for i, b in enumerate(beats, 1))
            fix = f"\n\nA reviewer found these problems with the previous choice; fix them:\n{feedback}" if feedback else ""
            pinned_txt = ""
            if pinned:
                pinned_notes = [f"Beat {k + 1} is already verified and locked to Image {options.index(p) + 1} ({p.name}); do NOT change it."
                                for k, p in pinned.items() if p in options]
                if pinned_notes:
                    pinned_txt = "\n\nLocked beats (keep these exact images):\n" + "\n".join(pinned_notes)
            content.append({"type": "text", "text": (
                f"Narration beats ({n}):\n{lines}{fix}{pinned_txt}\n\n"
                f"Return exactly {n} image numbers (1-{len(options)}), one per beat, in order.")})
            # Pictures that follow the narration are the point of the video, so a failed plan is tried
            # again within the run (the stages before it are kept), waiting longer each time, before the
            # caption fallback below is used.
            wait = config.SCENE_PLAN_RETRY_SECONDS if retry_seconds is None else max(0.0, float(retry_seconds))
            for attempt in range(1, attempts + 1):
                try:
                    plan = (free_llm.call(SYSTEM, content, ScenePlan, effort="low", max_tokens=4000)
                            if free_llm.enabled() else structured_call(SYSTEM, content, ScenePlan, effort="low", max_tokens=4000))
                    prompt_fence.check_reply(plan, mark)
                except LLMError as e:
                    failure = f"Scene planning attempt {attempt}/{attempts} failed ({e})"
                else:
                    picks = [i - 1 for i in plan.images]
                    if len(picks) == n and all(0 <= i < len(options) for i in picks):
                        if pinned:
                            for k, p in pinned.items():
                                if 0 <= k < n and p in options:
                                    picks[k] = options.index(p)
                        order, notes = picks, plan.notes
                        break
                    failure = f"Scene plan attempt {attempt} had {len(picks)} picks for {n} beats or bad numbers"
                log.warning("%s.", failure)
                if attempt < attempts:
                    log.info("Trying the scene plan again in %.0fs.", wait)
                    time.sleep(wait)
                    wait *= 2
        except LLMError as e:  # preparing the pictures failed
            failure = f"Scene planning failed ({e})"
            log.warning("%s.", failure)

    # 3. Without a picture plan (quota used up, a vision timeout: Richat's documentary went out in
    # filename order), each beat takes the unused photo whose archive caption shares its words.
    if notes == "filename order" and stills:
        matched = caption_order(beats, stills)
        if matched is not None:
            order, notes = matched, CAPTION_NOTES
        # Recorded for the review card and the audit ledger: a degraded plan never passes silently.
        from . import improve
        improve.note("pictures.plan_degraded", f"{notes}: {failure}", source="scene_plan")

    planned = notes != "filename order"  # without a plan, photos only, in filename order
    chosen: List[Path] = []
    used_graphics = set()
    trace: Dict[str, Any] = {"offered": [str(p) for p in options if _is_footage(p)], "planned": planned,
                             "notes": notes, "picked": {}, "replaced": [],
                             "image": {str(p): i for i, p in enumerate(options, 1) if _is_footage(p)}}
    _FOOTAGE_TRACE.last = trace
    for k, i in enumerate(order):
        pick = options[i] if planned else stills[i % len(stills)]
        if planned and _is_footage(options[i]):
            trace["picked"].setdefault(str(options[i]), []).append(k + 1)
        if pick in graphics:
            if pick in used_graphics:  # a graphic shown twice reads as padding: use a photo instead
                if _is_footage(pick):
                    trace["replaced"].append({"file": str(pick), "beat": k + 1, "step": "a clip is shown once"})
                pick = stills[k % len(stills)]
            used_graphics.add(pick)
        chosen.append(pick)

    # Hard-lock narrative-matching graphics to their corresponding spoken beats
    before = list(chosen)
    # An approved storyboard's graphic stays on the operator's own beat while the narration there still says what it
    # shows (its words, as it was approved); where it cannot be read in time the review card says so (draw_for_beats)
    approved: dict[int, Path] = {}
    for g in graphics if notes == STORYBOARD_NOTES else []:
        at = [(graphic_match.on_beat(g, beats[k]), graphic_match.score(g, beats[k]["text"]), -k)
              for k, i in enumerate(order) if k and options[i] == g        # its sentence may be more than one beat
              and allowed(k, g)]
        if g.stem.startswith("graphic_") and at and max(at)[1] >= graphic_match.THRESHOLD:
            approved[-max(at)[2]] = g
    locked = lock_narrative_graphics(beats, [g for g in graphics if g not in approved.values()])
    locked = {**{k: g for k, g in locked.items() if k not in approved}, **approved}   # never beat 0 (below)
    for idx, g in locked.items():
        if idx < len(chosen) and (not pinned or idx not in pinned):
            chosen[idx] = g
    # A locked graphic appears only on its beat: any other copy (the planner's own pick) becomes a photo.
    if stills:
        for k, p in enumerate(chosen):
            if p in locked.values() and locked.get(k) != p and (not pinned or k not in pinned):
                chosen[k] = stills[k % len(stills)]

    _track_footage(trace, before, chosen, "a graphic locked to the beat that names it")
    # A graphic the planner placed where the narration doesn't say what it shows becomes a photo.
    if stills:
        for k in range(len(chosen)):
            if k not in locked and (not pinned or k not in pinned) and k < len(beats):
                chosen[k] = keep_if_it_matches(Path(chosen[k]), beats[k], stills[k % len(stills)])

    # Keep the verified pins that still apply to this cut.
    if pinned:
        for k, p in pinned.items():
            if 0 <= k < len(chosen) and p in options:
                chosen[k] = p

    # The opening shot is a picture, never a graphic: the planner opened the Nazca video on the map, since the
    # first line names the place (2026-10-25). The map's own line still accepts it one cut later.
    before = list(chosen)
    if chosen and stills and _is_graphic(Path(chosen[0])):
        chosen[0] = next((s for s in stills if s not in chosen), stills[0])
    # The opening shows the scale at once, on a Topic or Kept photo (open_on_scale); an approved storyboard's
    # opening is the operator's and stands (a context shot there is said on the card: storyboard_opening_note).
    if notes != STORYBOARD_NOTES and stills:
        from .opening_shot import judge_for
        tall = title is not None and config.VIDEO_HEIGHT > config.VIDEO_WIDTH
        chosen = open_on_scale(chosen, stills, pinned,
                               judge_for(str(beats[0].get("text") or ""), title or "") if tall else None)

    _track_footage(trace, before, chosen, "the opening shot is a photograph")
    # rc92: a clip never freezes past its end, and a context clip stands only under a line that names its place or time
    from .footage import clip_record, placement_problem
    before = list(chosen)
    for k, p in enumerate(chosen):
        if _is_footage(p) and stills and placement_problem(clip_record(p), beats[k].get("text", ""), durations[k]):
            chosen[k] = stills[k % len(stills)]
    _track_footage(trace, before, chosen, "a clip as long as its line, a context clip under a line that names its "
                                          "place or time")
    # Footage supports the narration, never dominates it (Meta's originality rules): over the
    # cap, the latest footage picks become photos.
    before = list(chosen)
    k = len(chosen) - 1
    while _footage_share(chosen, durations) > FOOTAGE_MAX_SHARE and k >= 0:
        if Path(chosen[k]).stem.startswith("footage_"):
            chosen[k] = stills[k % len(stills)]
        k -= 1
    # Our own graphics carry information, but a Reel of diagrams loses the place: at most
    # MAX_GRAPHICS of them and GRAPHICS_MAX_SHARE of the runtime; extras become photos.
    # Unlocked graphics go first; a graphic locked to the beat that names it goes only if still over, and the
    # map, locked where the place is named, last of all (production Derinkuyu, 2026-10-29: four locked graphics
    # for a cap of three, and the map, latest on screen, was the one dropped).
    _track_footage(trace, before, chosen, f"footage over its share of the runtime (FOOTAGE_MAX_SHARE {FOOTAGE_MAX_SHARE})")
    over = lambda: _graphics_count(chosen) > MAX_GRAPHICS or _graphics_share(chosen, durations) > GRAPHICS_MAX_SHARE  # noqa: E731
    for spared in ("locked", "map", ""):
        k = len(chosen) - 1
        while over() and k >= 0:
            keep = (k in locked and (spared == "locked" or (spared == "map" and _is_map(Path(chosen[k])))))
            if Path(chosen[k]).stem.startswith("graphic_") and not keep:
                chosen[k] = stills[k % len(stills)]
            k -= 1
    if any(_is_map(Path(g)) for g in locked.values()) and not any(_is_map(Path(c)) for c in chosen):
        log.warning("The locator map was locked to the beat that names the place but is not in the plan.")
    before = list(chosen)
    chosen = no_repeats(chosen, stills, reserve, pinned=pinned)
    _track_footage(trace, before, chosen, "no picture repeated")
    if pinned:
        for k, p in pinned.items():
            if 0 <= k < len(chosen) and p in options:
                chosen[k] = p
    from . import card_composition
    if documentary_chapters:
        # Act headings are structural navigation, not additional Reel graphics.
        # Ordinary graphics retain their existing count and share limits above.
        for k, graphic in locked.items():
            if (card_composition.is_card(graphic)
                    and card_composition.load_contract(graphic)["kind"] == "chapter"
                    and card_composition.matches(graphic, beats[k])):
                chosen[k] = graphic
    for k, pick in enumerate(chosen):
        if card_composition.is_card(pick) and not card_composition.matches(pick, beats[k]):
            chosen[k] = next((p for p in stills if p not in chosen), stills[k % len(stills)])
    before = list(chosen)
    if hook is not None and not (pinned and 0 in pinned) and not (documentary_chapters and 0 in locked
                                and card_composition.is_card(locked[0])):
        chosen[0] = hook
    _track_footage(trace, before, chosen, "the opening motion clip")
    return chosen, durations, notes


FIT_NOTE_LABEL = "🖼 Pictures checked against their lines before the render"
FIT_NOTE_MAX_BEATS = 4   # beats named on the card; the rest are counted


def _crop_looks_for(k: int, subject: str, cache: dict[str, Any], work_dir: Path | None, report: dict[str, Any],
                    cancel=None, extra: int = 0, known_only: bool | None = None, line: str = "",
                    context: str | None = None):
    """Beat k's detail-crop tier look (picture_coverage.crop_look): cached, within the run's cap (and `extra` beyond
    it), never a stop; `known_only` (by default once the checks stopped): only an answer already known. Each answer is
    recorded in report["crop_check"] (yes, no, no answer, the cap), with the crop used."""
    from .picture_coverage import crop_look

    def look(crop: Path) -> dict[str, Any] | None:
        if work_dir is None:
            return None
        if cancel is not None:
            cancel()
        v = crop_look(crop, subject, cache, Path(work_dir), extra=extra, line=line, context=context,
                      known_only=bool(report.get("stopped")) if known_only is None else known_only)
        if v is not None and not v.get("cached") and not v.get("failed"):
            report["crop_looks"] = report.get("crop_looks", 0) + 1
        answer = ("cap spent" if v is None else "no answer" if v.get("failed")
                  else "yes" if v.get("fits") else "no")
        report.setdefault("crop_check", []).append(
            {"beat": k + 1, "crop": Path(crop).name, "answer": answer,
             "cached": bool(v and v.get("cached")), "reason": str((v or {}).get("reason") or ""),
             **({"grade": v.get("grade") or "", "look": v.get("look") or {}} if v and not v.get("failed") else {})})
        return v
    return look


def fit_to_lines(beats: List[Dict[str, Any]], scenes: List[Path], pool: List[Path], subject: str,
                 durations: Optional[List[float]] = None, line_beat: Optional[Dict[Path, int]] = None,
                 cancel=None, max_calls: Optional[int] = None, swaps: Optional[int] = None,
                 reserve: Optional[List[Path]] = None,
                 topic: Optional[Dict[str, Any]] = None,
                 work_dir: Path | None = None,
                 kept: dict[str, dict[str, Any]] | None = None,
                 demoted: dict[str, set] | None = None,
                 judged: dict[str, Any] | None = None, last: bool = False, storyboard: bool = False,
                 pinned: dict[int, Path] | None = None
                 ) -> tuple[list[Path], dict[str, Any]]:
    """Each photo beat's picture judged against its own line before the render (render audit 2026-10-28), with a
    bounded repair. Returns (scenes, report).

    Every photograph and detail, including the opening, is judged against the whole sentence under it.
    Graphics are placed by the words they declare. Film and labelled illustrations have their own checks.
    The check follows the selected picture through swaps and holds.
    A picture that does not show what its line says is repaired, in order:
      1. another unused still from `pool` (what the planner chose from) that does show it, the photos found
         for that line first (`line_beat`: still -> 1-based beat it was fetched for), at most `swaps` tried, each
         look while one stays for every later photo beat not yet judged; (named subject) a reference image fit
         to show;
      2. one of our unplaced graphics whose declared words the line says, within the graphics caps;
      2.5 every other unused photo of the pool and the `reserve` not yet asked about for the line, within the same
         allowance less `swaps` looks in all kept for later repairs (_search_unused): a real photo judged to show the
         line wins over any photo chosen without a look and any derived or drawn picture (the steps below);
      3. where the previous shot would be held (4): one of our graphics not yet on screen (within the caps), so one
         picture is not shown over two lines (the reserve photos were asked about in 2.5);
      3.5 [Phase 2.5]: era-matched generative gap art, synthesized and quarantined pre-render;
      4. the previous beat's still, held (it was judged right for its own line, and is not itself held),
         so the shot carries on rather than a picture of something else being asserted under the line;
    otherwise the pick stays. In a Reel, a hold the plan gate would refuse (_hold_refused) gives way to a declared
    stand-in (_stand_in: a general view of the topic's own site, report["stand_in"], tier STAND_IN, said on the card),
    else the shot is held and the gate decides: never to the beat's own pick, also one found for this very line (rc93;
    QF-58b kept that one), because a look refused it for the line.

    With config.PICTURE_CASCADE (2026-11-02, src/picture_coverage.py) the steps follow the fixed cascade: after the
    related (same-kind) photo and the reserve, a detail crop of one of the topic's strongest approved photos on a
    region not yet shown, then archive film whose record names what the line names, then the locator map when the
    line names its place, then one of our graphics (whether or not the previous shot could be held), then the
    reconstruction, and only then a held shot. report["tiers"] records, per repaired beat, the tier that filled it. Every beat repaired by 3 or not at all is listed in report["unshown"], for the
    review card and the findings. The judge after the render stays the final gate.

    Verdicts are cached by photo hash and line (src/beat_images.py): a resumed or re-rendered run makes no new
    call. New calls are serial (the free tier's rule) and stop at `max_calls`; a check that cannot run stops the
    rest (the light model is down: each further try would wait out its retry) and the plan is kept.

    Repair rounds (rc92, src/picture_coverage.repair_round): `kept` {line: {"picture", "tier"}} are the lower-tier
    beats the last video check passed; a beat saying that very line keeps that picture on that tier, with no look
    (report["kept_fallback"]). `demoted` {line: tiers} are the rungs a line was flagged on in two rounds running: its
    beat is not filled from them again and goes on down the cascade.

    Fillers (rc93): a detail crop its look refused never enters the plan, in no round (_cascade_fill). `judged`
    (picture_coverage.judged_pictures): what the video checks so far said of the pictures; one flagged is no filler
    again (a stand-in only under another line, after every other). `last`, the last repair round: nothing is checked
    and repaired after it, so a filler is one a look or the video check already passed: a crop its look passed, one
    of the topic's approved photos (its photo review was that look), a film clip (the operator approved it), a
    graphic or map an earlier round showed unflagged. A beat this leaves on a hold the Reel gate refuses
    gets its last fallbacks in
    settle_repeats."""
    from . import beat_images
    out = [Path(p) for p in scenes]
    report: Dict[str, Any] = {"judged": 0, "cached": 0, "swapped": [], "graphic": [], "held": [], "related": [],
                              "generated": [], "unshown": [], "stopped": "", "tiers": []}
    from . import operator_photos
    pinned = pinned or {}
    if pinned:
        operator_photos.initial(report, out, pinned, pool, beats)
    if not config.PICTURE_VISION_CHECK or not getattr(config, "PRE_RENDER_PICTURE_FIT", True):
        report["stopped"] = "off"
        return out, report
    max_calls = int(getattr(config, "PICTURE_FIT_MAX_CALLS", 30) if max_calls is None else max_calls)
    swaps = int(getattr(config, "PICTURE_FIT_SWAPS", 3) if swaps is None else swaps)
    line_beat = {Path(k): v for k, v in (line_beat or {}).items()}
    where = (topic or {}).get("location") if isinstance((topic or {}).get("location"), dict) else {}
    # the topic's city, region and country, for a stand-in (_names_another)
    places = " ".join(str(where.get(f) or "") for f in ("city", "region", "country"))
    durations = list(durations or [b.get("end", 0) - b.get("start", 0) for b in beats])
    cache = beat_images.load_fit_cache()
    fits_at: Dict[int, bool] = {}   # beat index -> its final picture was judged right for its line
    held: set = set()
    cascade_on = bool(getattr(config, "PICTURE_CASCADE", True))
    crop_regions: dict[str, list] = {}   # picture_id -> the detail-crop regions already cut from it
    # The illustration tier and the per-line plan (2026-11-02): each beat's planned visual class and protected flag
    # from the check before the voice, the run's fact sheet and its per-run call budget.
    ictx = _illustration_context(beats, topic, work_dir, durations, pool)
    from .picture_coverage import (ABSTRACT, DETAIL_CROP, GRAPHIC, KEPT_TIERS, NAMED_SUBJECT, SAME_KIND, STAND_IN,
                                   is_detail_crop, line_key, refused_sources)
    # A line the plan reads as naming a made mark (rc92 A, prevoice_lines.planned_visual) keeps the model's class for
    # every rule here, so no plan is stricter than today's; it only tries a crop located on that mark first.
    visual_of = [((v or {}).get("visual_was") or (v or {}).get("visual")
                  or (b.get("visual") if isinstance(b, dict) else None)) for v, b in zip(ictx["verdicts"], beats)]
    mark_of = [str((v or {}).get("visual_subject") or "") for v in ictx["verdicts"]]
    kept = {line_key(t): r for t, r in (kept or {}).items() if isinstance(r, dict) and r.get("tier") in KEPT_TIERS}
    demoted = {line_key(t): set(r) for t, r in (demoted or {}).items()}
    failed_at: dict[str, set] = {line_key(t): set(ids) for t, ids in ((judged or {}).get("failed") or {}).items()}
    failed = set().union(*failed_at.values())
    passed = set((judged or {}).get("passed") or ())

    def allowed(p: Path) -> bool:
        """Whether a film clip, map, graphic or related photo may fill a beat (see "Fillers" above)."""
        source = picture_id(Path(p))
        if _is_graphic(Path(p)) and Path(p).stem.startswith("graphic_"):   # drawn again under the same name
            return not last or source in passed
        return source not in failed and (not last or is_video(Path(p)) or source in passed
                                         or _approved_strong(Path(p)))

    def tiered(k: int, tier: str, to: Path, cascade: bool = True) -> None:
        report["tiers"] = [r for r in report["tiers"] if r.get("beat") != k + 1] + [
            {"beat": k + 1, "tier": tier, "to": Path(to).name, "cascade": cascade}]

    def graphic_tier(g: Path) -> str:
        from .picture_coverage import GRAPHIC, MAP
        return MAP if _is_map(Path(g)) else GRAPHIC

    from .picture_checks import Checks, lines_for, still_kind
    full = lines_for(work_dir, beats, ictx["verdicts"])
    checks = Checks(report, cache, full, subject, work_dir, max_calls, cancel, plan=ictx["verdicts"])

    def still(p: Path) -> bool:
        return bool(still_kind(p) and Path(p).is_file())

    def unverified(end: int) -> int:
        """Keep enough checks for earlier stand-ins and holds before searching for more photos."""
        return sum(1 for j in range(end) if j not in pinned and full[j] and still(out[j]) and not is_detail_crop(out[j])
                   and not checks.cached(j, out[j]))

    def guarded(k: int, slack: int = 0):
        """verdict for a look beyond beat k's own: a new look is taken only while the run keeps one for every later
        photo beat (its line said over a still) not already judged to fit, so every later beat is still judged or
        repaired (08b5e5be's allowance: its own look, or its first swap when a cached verdict already found its
        picture wrong, as on a second pass), one more for a later beat with an unused photo fetched for its very line
        (`line_beat`), and `slack` looks in all for the later beats' repairs; only a cached fit needs nothing. A cached
        verdict costs nothing. With the run's looks all spent, verdict says so (the checks stop), as before."""
        in_use = {picture_id(p) for p in out}
        fetched = {n for p, n in line_beat.items() if picture_id(p) not in in_use}
        later, backups = 0, 0
        for j in range(k + 1, min(len(out), len(beats))):
            said = (beats[j].get("text") or "").strip()
            if j in pinned or not (said and still(out[j])):
                continue
            hit = checks.cached(j, out[j])
            if not (hit and hit.get("fits")):
                later += 1 + (not hit and j + 1 in fetched)
                backups += int(not hit and j + 1 not in fetched)
        limit = max_calls - later - unverified(k) - (slack if later else 0)

        def look(p: Path, line: str) -> dict[str, Any] | None:
            # A search may fail. Leave a look for the replacement that remains on screen.
            # Use that look on a photo already fetched for this sentence, ahead of a generic spare.
            spare_limit = limit if line_beat.get(p) == k + 1 else limit - backups - int(k > 0)
            return checks.look(k, p, known_only=spare_limit <= report["judged"] < max_calls)
        return look

    # the kept pictures are placed, and their crop regions reserved, before any beat is judged (rc92 review 4)
    held_kept = _place_kept(kept, beats, out, pool, reserve, durations, crop_regions, set(pinned))
    for k, (tier, planned_pick) in held_kept.items():
        # rc92 (Colossi of Memnon r2 -> r3): the last video check passed this lower-tier picture under this very
        # line; it stays as it is, on its tier, with its declaration, never drawn again. Its rows are written here,
        # so they stand even when the checks stop before its beat (second review 5).
        line = (beats[k].get("text") or "").strip()
        tiered(k, tier, out[k])
        if tier == SAME_KIND:
            report["related"].append({"beat": k + 1, "from": planned_pick.name, "to": out[k].name})
        report.setdefault("kept_fallback", []).append({"beat": k + 1, "picture": out[k].name, "tier": tier})
        report["unshown"].append({"beat": k + 1, "line": line, "picture": planned_pick.name,
                                  "reason": "passed by the last video check",
                                  "fallback": "related" if tier == SAME_KIND else tier, "filled_by": out[k].name})
        log.info("Beat %d: %s kept on the %s tier (the last video check passed it).", k + 1, out[k].name, tier)
    try:
        if 0 not in pinned and out and beats and still(out[0]):
            opening = checks.look(0, out[0])
            if opening and opening["fits"]:
                fits_at[0] = True
            elif (opening and not storyboard and 0 not in held_kept
                  and not (visual_of[0] == ABSTRACT and opening.get("topic") and opening.get("line") == "neutral")):
                options = [Path(p) for p in pool if allowed(Path(p))]
                if _replace_opening(out, options, full[0], report, guarded(0), swaps):
                    fits_at[0] = True
        for k in range(1, min(len(out), len(beats))):
            line = (beats[k].get("text") or "").strip()
            if k in pinned or k in held_kept:
                continue
            pick = out[k]
            if not line or not still(pick):
                continue
            skip = demoted.get(line_key(line), set())
            first = checks.look(k, pick)
            if first is None:
                if report["stopped"]:
                    break
                continue
            if first["fits"]:
                fits_at[k] = True
                continue
            if first.get("topic") and first.get("line") == "neutral" and visual_of[k] == ABSTRACT:
                tiered(k, STAND_IN, pick, cascade=False)
                continue
            if storyboard:
                continue
            log.info("Beat %d: %s does not show its line %r (%s).", k + 1, pick.name, clip(full[k]), first["reason"])
            # 1. another unused still that shows the line: those fetched for this line first, then pool order
            in_use = {picture_id(p) for p in out}   # a cropped copy of a placed photo is that photo
            spare = [Path(p) for p in pool if still(Path(p)) and picture_id(Path(p)) not in in_use]
            spare.sort(key=lambda p: 0 if line_beat.get(p) == k + 1 else 1)  # stable: pool order otherwise
            swapped = None
            tried = {picture_id(c) for c in spare[:swaps]}   # asked about for this line (_search_unused skips them)
            check_spare = guarded(k)   # one look kept for each later photo beat's own picture
            for cand in spare[:swaps]:
                v = check_spare(cand, line)
                if v is None:
                    if report["stopped"]:
                        break
                    continue
                if v["fits"]:
                    swapped = cand
                    break
            if swapped is not None:
                out[k], fits_at[k] = swapped, True
                report["swapped"].append({"beat": k + 1, "from": pick.name, "to": swapped.name})
                tiered(k, "exact", swapped, cascade=False)
                log.info("Beat %d: %s swapped in, it shows the line.", k + 1, swapped.name)
                continue
            if report["stopped"]:
                break
            named = visual_of[k] == NAMED_SUBJECT
            # 1.5 (named subject, operator refinement 2026-11-02) an openly licensed reference image of that very
            # thing that is fit to show (size, no text or watermark, it shows what the line says) is SHOWN, as the
            # exact tier: a reference fit for the screen is never redrawn.
            if named and work_dir is not None:
                shown = _show_reference(k, line, out, pool, topic, ictx, report, check_spare, in_use, Path(work_dir))
                if shown is not None:
                    out[k], fits_at[k] = shown, True
                    report["swapped"].append({"beat": k + 1, "from": pick.name, "to": shown.name, "reference": True})
                    tiered(k, "exact", shown, cascade=False)
                    log.info("Beat %d: reference %s shown, it shows the line.", k + 1, shown.name)
                    continue
                if report["stopped"]:
                    break
            # 2. one of our own graphics that says what the line says, if the caps allow it
            graphic = next((g for g in pool if _is_graphic(Path(g)) and Path(g).stem.startswith("graphic_")
                            and picture_id(Path(g)) not in in_use
                            and graphic_match.judgeable(Path(g))  # one that declares nothing is never "what the line says"
                            and graphic_match.on_beat(Path(g), beats[k])), None)
            if graphic is not None:
                trial = list(out)
                trial[k] = Path(graphic)
                if _graphics_count(trial) <= MAX_GRAPHICS and _graphics_share(trial, durations) <= GRAPHICS_MAX_SHARE:
                    out[k] = Path(graphic)
                    report["graphic"].append({"beat": k + 1, "from": pick.name, "to": Path(graphic).name})
                    tiered(k, graphic_tier(Path(graphic)), Path(graphic))
                    log.info("Beat %d: our %s graphic placed, it says what the line says.", k + 1, Path(graphic).stem)
                    continue
            # 2.5 every other unused photo of the set and the reserve not yet asked about for this line, before any
            # photo chosen without a look, derived or drawn picture (a related photo, a crop, film, the map, a filler
            # graphic, an illustration) and before a held shot: a real photo judged to show the line wins (production
            # 2026-12-18: a 9.0 s hold the Reel gate refused stopped the run while photos no look had been asked about
            # stayed unused). A new look only while the run keeps one for every later photo beat not yet judged and
            # `swaps` in all for their repairs, so a fruitless search never leaves a later beat unjudged or unrepaired
            # (cached verdicts are read whatever is left).
            found = _search_unused(line, pool, reserve, in_use, tried, report, guarded(k, swaps))
            if found is not None:
                out[k], fits_at[k] = found, True
                report["swapped"].append({"beat": k + 1, "from": pick.name, "to": found.name, "wider": True,
                                          **({"reserve": True} if found not in [Path(p) for p in pool] else {})})
                tiered(k, "exact", found, cascade=False)
                log.info("Beat %d: %s swapped in, it shows the line.", k + 1, found.name)
                continue
            if report["stopped"]:
                break
            entry = {"beat": k + 1, "line": line, "picture": pick.name, "reason": first["reason"], "fallback": "kept"}
            # Never the unrelated pick (production Derinkuyu, 2026-10-29: "and food supplies" over a painted stone
            # panel, "individual sections" over a dark rock close-up): an unused photo whose recorded descriptions
            # (its archive caption, what the photo review and earlier looks saw) name what the line names, chosen
            # from what is already known, with no new call; one already judged wrong for this line never.
            spare_all = [Path(p) for p in list(pool) + list(reserve or []) if still(Path(p))
                         and picture_id(Path(p)) not in in_use]
            # A same-kind photo under a named subject would need an on-screen "COMPARABLE EXAMPLE" label, which the
            # composer does not draw: not used for a named subject (2026-11-02, illustration panel).
            if skip and not _lower_rung(k, line, out, pool, durations, crop_regions, work_dir,
                                        named=visual_of[k] == NAMED_SUBJECT, skip=skip, beat=beats[k],
                                        allowed=allowed):
                skip = set()   # rc92 review 3: nothing below the failed rung; it is drawn on again, never left bare
            related = (related_shot(full[k], [p for p in spare_all if allowed(p)], cache, subject, work_dir,
                                    checks.contexts[k])
                       if visual_of[k] != NAMED_SUBJECT and SAME_KIND not in skip else None)
            if related is not None:
                out[k], entry["fallback"], entry["related"] = related, "related", related.name
                report["related"].append({"beat": k + 1, "from": pick.name, "to": related.name})
                tiered(k, "same_kind", related)
                log.info("Beat %d: no photo shows its line; %s, which shows what it names, instead of %s.",
                         k + 1, related.name, pick.name)
                report["unshown"].append(entry)
                continue
            prev = out[k - 1]
            # Before the same shot is held over a second line (production Derinkuyu, 2026-10-29: beats 5/6 and 10/11
            # showed one picture each): step 1 has already asked about the reserve photos; one of our graphics not yet
            # on screen (a map, numbers, a scale) comes next, within the graphics caps.
            holds = fits_at.get(k - 1) and still(prev) and (k - 1) not in held
            if cascade_on:
                # The cascade's middle tiers (src/picture_coverage.py): a detail crop, archive film, the map. For a
                # named subject the illustration of that subject comes before the map (2026-11-02), and its crop is
                # one located on the named feature and confirmed (operator refinement): never one chosen by detail.
                grades: dict[str, str] = {}
                filled = _cascade_fill(k, line, out, pool, durations, crop_regions, work_dir, report["stopped"],
                                       only=("located_crop", "archive_film") if named else (
                                           MARKED_TIERS if mark_of[k] else None),
                                       subject=mark_of[k] or " ".join(_subject_terms(line, topic)),
                                       look=_crop_looks_for(k, subject, cache, work_dir, report, cancel, line=full[k],
                                                            context=checks.contexts[k]),
                                       skip=skip, grades=grades,
                                       beat=beats[k], marked=bool(mark_of[k]), allowed=allowed, failed=failed,
                                       proven=last, title=subject,
                                       taken=lambda p, k=k: _shown_of(p, k, out, beats, subject, work_dir,
                                                                      report.get("macro_drifts") or ()))
                if filled is None and named:
                    if _illustrate(k, line, out, durations, report, ictx, pick, entry, visual_of, tiered):
                        continue
                    filled = _cascade_fill(k, line, out, pool, durations, crop_regions, work_dir, report["stopped"],
                                           only=("map",), skip=skip, beat=beats[k], allowed=allowed)
                grade = grades.get(str(filled[1]), "") if filled is not None else ""
                if filled is not None and grade and config.VIDEO_HEIGHT > config.VIDEO_WIDTH:
                    # rc98: a detail that is only not against its line, or that nobody could look at, gives way to film,
                    # the map or a declared general view; else it stands, and is the first to go (main, fewer_shots)
                    better = _cascade_fill(k, line, out, pool, durations, crop_regions, work_dir, report["stopped"],
                                           only=("archive_film", "map"), skip=skip, beat=beats[k], allowed=allowed)
                    if better is None:
                        view = _stand_in(k, full[k], out, pool, reserve, visual_of[k], cache, subject, places,
                                         folder=work_dir, context=checks.contexts[k],
                                         kept_for={Path(p) for p, b in line_beat.items() if b != k + 1},
                                         never=failed_at.get(line_key(line)) or (),
                                         doubtful=failed | refused_sources(work_dir))
                        better = (STAND_IN, view) if view is not None else None
                    if better is not None:
                        crop_regions.get(picture_id(filled[1]), [None]).pop()
                        _discard(filled[1])
                        if better[0] == STAND_IN:
                            report.setdefault("stand_in", []).append(
                                {"beat": k + 1, "from": pick.name, "to": better[1].name, "instead_of": filled[1].name,
                                 "names": line_names(line, subject)})
                        filled, grade = better, ""
                if filled is not None:
                    tier, asset = filled
                    out[k], entry["fallback"] = asset, tier
                    entry["filled_by"] = asset.name
                    tiered(k, tier, asset)
                    if grade:
                        report["tiers"][-1]["grade"] = grade
                    if grade == "dull":
                        entry["dull"] = True
                    if tier == "map":
                        report["graphic"].append({"beat": k + 1, "from": pick.name, "to": asset.name, "filler": True})
                    log.info("Beat %d: no photo shows its line; filled by the %s tier (%s).", k + 1, tier, asset.name)
                    report["unshown"].append(entry)
                    continue
            # A named subject goes map, then held shot (follow-up review, 2026-11-02): a graphic not matched to that
            # very thing is never put between them.
            if (holds or cascade_on) and not named and GRAPHIC not in skip:
                # Never once the checks stopped (their budget, or the model down): what the graphic says would go
                # unjudged against the line; the shot is held, as before.
                filler = None if report["stopped"] else _filler_graphic(k, beats[k], out, pool, durations, allowed)
                if filler is not None:
                    out[k], entry["fallback"] = filler, "graphic"
                    report["graphic"].append({"beat": k + 1, "from": pick.name, "to": filler.name, "filler": True})
                    tiered(k, graphic_tier(filler), filler)
                    log.info("Beat %d: no photo shows its line; our %s graphic instead of holding the previous shot.",
                             k + 1, filler.stem)
                    report["unshown"].append(entry)
                    continue
            # 3.5 the illustration tier (src/image_gen.py): never on an abstract line, never once the checks stopped,
            # within the caps; a generated beat is never "judged right" (it is not held over the next beat as exact).
            if not named and visual_of[k] != ABSTRACT and _illustrate(k, line, out, durations, report, ictx, pick,
                                                                       entry, visual_of, tiered):
                continue
            # In a Reel, a held shot the gate would refuse (a repeat, or a hold over 6 s) gives way to a declared
            # stand-in (2026-12-18, below); without one the 2026-10-29 rule stands (the shot is held) and the gate may
            # stop the run. rc93: never to the beat's own photo, also one found for this very line (QF-58b kept that
            # one): a look refused it for the line.
            withheld = set(failed_at.get(line_key(line)) or ()) | {picture_id(out[j]) for j in held_kept}
            withheld.update(picture_id(p) for p in pinned.values())
            can_hold = still(prev) and picture_id(prev) not in withheld
            holds = holds and can_hold
            if holds or (can_hold and related_before(k, out, fits_at, report)):
                target = prev
            else:
                # the opening, else the still shown last before it, else (only clips so far) the next one planned
                target = next((p for p in [out[0], *out[k - 1:0:-1], *out[k + 1:]]
                               if still(p) and picture_id(p) not in withheld), None)
            refused = target is not None and _hold_refused(out, durations, k, Path(target), pool, reserve)
            why: dict[str, int] = {}   # why no unused photo stood in (_stand_in), for the gate's message
            stand_in = _stand_in(k, full[k], out, pool, reserve, visual_of[k], cache, subject, places,
                                 folder=work_dir, context=checks.contexts[k],
                                 kept_for={Path(p) for p, b in line_beat.items() if b != k + 1}, why=why,
                                 never=failed_at.get(line_key(line)) or (),
                                 doubtful=failed | refused_sources(work_dir)) if refused else None
            if stand_in is not None:
                # A hold the Reel gate would refuse stops the run after the voice (production 2026-12-18: 9.0 s,
                # a repeat). In its place, a general view of the topic's own site or object, declared as one:
                # never a detail, a repeat, another object of its kind, or (for a named subject) an inside view that
                # could pass for the very thing named (_stand_in). The card says so; it claims nothing on screen.
                out[k], entry["fallback"], entry["filled_by"] = stand_in, STAND_IN, stand_in.name
                report.setdefault("stand_in", []).append({"beat": k + 1, "from": pick.name, "to": stand_in.name,
                                                          "instead_of": Path(target).name,
                                                          "names": line_names(line, subject)})
                tiered(k, STAND_IN, stand_in)
                log.info("Beat %d: no picture shows its line; %s stands in as a general view (holding %s would be "
                         "refused by the Reel gate).", k + 1, stand_in.name, Path(target).name)
                report["unshown"].append(entry)
                continue
            # 4. the previous beat's still held, when it was right for its own line and is not itself held
            elif holds:
                out[k], entry["fallback"] = prev, "held"
                held.add(k)
                report["held"].append({"beat": k + 1, "from": pick.name, "to": prev.name})
                log.info("Beat %d: no picture shows its line; the previous shot (%s) is held.", k + 1, prev.name)
            elif can_hold and related_before(k, out, fits_at, report) and _held_run(out, durations, k) <= HELD_SHOT_MAX:
                # 5. the previous related shot held longer (the opening, a shot judged right for its line, or one
                # chosen above as related), within HELD_SHOT_MAX on screen: a picture held on is never a claim,
                # and a photo of something else under the words is (operator, 2026-10-29).
                out[k], entry["fallback"] = prev, "held"
                held.add(k)
                report["held"].append({"beat": k + 1, "from": pick.name, "to": prev.name, "longer": True})
                log.info("Beat %d: no picture shows its line; the previous related shot (%s) is held on rather than %s.",
                         k + 1, prev.name, pick.name)
            elif can_hold and related_before(k, out, fits_at, report):
                # 6. Pre-render asset quarantine: when the planned picture contradicts its line, holding
                # the previous related shot past HELD_SHOT_MAX is strictly preferred over asserting a contradictory
                # photograph on screen (which triggers major QA gate blocks).
                out[k], entry["fallback"] = prev, "held"
                held.add(k)
                report["held"].append({"beat": k + 1, "from": pick.name, "to": prev.name, "quarantine_hold": True})
                log.info("Beat %d: asset quarantine: planned %s contradicts line %r; holding previous related shot (%s) to prevent QA gate block.",
                         k + 1, pick.name, clip(line), prev.name)
            elif target is not None:
                # 7. Fallback to anchor relic/site hero shot rather than asserting a contradictory asset
                out[k], entry["fallback"] = target, "held"
                held.add(k)
                report["held"].append({"beat": k + 1, "from": pick.name, "to": target.name, "quarantine_anchor": True})
                log.info("Beat %d: asset quarantine: planned %s contradicts line %r; holding hero anchor (%s) to prevent QA gate block.",
                         k + 1, pick.name, clip(line), target.name)
            if refused and entry["fallback"] == "held":
                # a hold the Reel gate will refuse: why no photo took the beat, for the gate's message
                # (coverage_refusal)
                left = _unused_own(out, pool, reserve)
                entry["hold_refused"] = "no_stand_in" if left else "thin"
                if left:
                    entry["unused_own"], entry["stand_in_refusals"] = left, dict(why)
                log.info("Beat %d: %s", k + 1, f"{left} unused photo(s) of the topic are left, but none may stand in "
                         f"for its line ({why})" if left else "no unused photo of the topic is left (the photo set "
                         "is too thin)")
            entry["macro_drift"] = True
            report.setdefault("macro_drifts", []).append(k)
            report["unshown"].append(entry)
        if not report["stopped"] and not storyboard:   # an approved storyboard's photos stay on their beats

            spendable = max_calls - unverified(min(len(full), len(out)))

            def spare_look(photo: Path, j: int, known_only: bool = False) -> dict[str, Any] | None:
                """Use the remaining allowance without stopping later cache hits."""
                return checks.look(j, photo, known_only=known_only or report["judged"] >= spendable)

            def general_view(j: int, plan: list[Path], left: list[Path]) -> Path | None:
                said = str(beats[j].get("text") or "").strip()
                return _stand_in(j, full[j], plan, left, None, ABSTRACT, cache, subject, places, folder=work_dir,
                                 context=checks.contexts[j], never=failed_at.get(line_key(said)) or (),
                                 doubtful=failed | refused_sources(work_dir))
            _spread_photos(beats, out, durations, [p for p in [*pool, *(reserve or [])] if picture_id(p) not in failed],
                           visual_of, set(held_kept) | set(pinned), failed_at,
                           _cited_photos(work_dir, ictx["verdicts"]), subject,
                           fits_at, report, spare_look, general_view, passed)
        checks.finish(out)
    finally:
        if report.get("crop_check") is not None or work_dir is not None and any(
                r.get("tier") == DETAIL_CROP for r in report["tiers"]):
            report["crop_summary"] = _crop_summary(report, out, work_dir)
        if report["judged"] or report.get("crop_looks"):
            beat_images.save_fit_cache(cache)
    return out, report


def _filler_graphic(k: int, beat: dict[str, Any], out: list[Path], pool: list[Path], durations: list[float],
                    allowed=None) -> Path | None:
    """The first of our graphics not on screen that beat k (0-based) carries (graphic_match.carries), within the
    graphics caps; `allowed(graphic)`: whether it may fill a beat at all."""
    in_use = {picture_id(p) for p in out}
    for g in map(Path, pool):
        if (_is_graphic(g) and g.stem.startswith("graphic_") and picture_id(g) not in in_use
                and graphic_match.judgeable(g)   # it shows real declared content
                and (allowed is None or allowed(g)) and graphic_match.carries(g, beat)):
            trial = list(out)
            trial[k] = g
            if _graphics_count(trial) <= MAX_GRAPHICS and _graphics_share(trial, durations) <= GRAPHICS_MAX_SHARE:
                return g
    return None


def _each_once(pool: list[Path]) -> list[Path]:
    """The pictures of `pool` in its order, each once whatever copies of it there are (picture_id)."""
    seen: dict[str, Path] = {}
    for p in map(Path, pool):
        seen.setdefault(picture_id(p), p)
    return list(seen.values())


def _drawing(p: Path) -> bool:
    """Whether the photo review saw a drawing, print or painting, not a photograph."""
    return ((_photo_entry(p) or {}).get("vision_review") or {}).get("depiction") == "drawing"


def _replace_opening(out: list[Path], pool: list[Path], line: str, report: dict[str, Any], look, tries: int) -> bool:
    """Keep the opening strong. Replace it only with an unused photo checked against the entire question."""
    shown = {picture_id(p) for p in out}
    able = [p for p in _each_once(pool) if p.is_file() and strong_shot(p) and not _drawing(p)
            and _shot_kind(p) == "photo" and picture_id(p) not in shown]
    able.sort(key=lambda p: -(scale_score(_photo_entry(p)) or 0.0))
    for candidate in able[:max(tries, 0)]:
        answer = look(candidate, line)
        if answer and answer["fits"]:
            report["swapped"].append({"beat": 1, "from": out[0].name, "to": candidate.name, "opening": True})
            out[0] = candidate
            return True
    return False


def _hold_refused(out: list[Path], durations: list[float], k: int, target: Path, pool: list[Path],
                  reserve: list[Path] | None = None) -> bool:
    """Whether holding `target` on beat k (0-based) makes a Reel the plan gate (reel_photo_coverage) refuses: a
    picture shown again away from its own beat, a hold over REEL_PHOTO_HOLD_MAX, or a picture on two beats in a
    pool that is not short (hold_for_short_pool joins beats only when the pool is short, so the gate sees a
    repeat). Always False in 16:9 (no such gate)."""
    if config.VIDEO_WIDTH >= config.VIDEO_HEIGHT:
        return False
    if k < 1 or picture_id(Path(target)) != picture_id(Path(out[k - 1])):
        return True
    if _held_run(out, durations, k) > config.REEL_PHOTO_HOLD_MAX + 1e-6:
        return True
    stills = [p for p in out if _shot_kind(Path(p)) is not None]
    available = {picture_id(Path(p)) for p in list(pool) + list(reserve or [])
                 if not is_video(Path(p)) and _shot_kind(Path(p)) is not None}
    return len(available) >= len(stills)


def _search_unused(line: str, pool: list[Path], reserve: list[Path] | None, in_use: set, tried: set,
                   report: dict[str, Any], look) -> Path | None:
    """The first unused photo of `pool` then `reserve` (no crop, graphic, film or illustration) not yet asked about for
    the line (`tried`, which it extends) that `look` (fit_to_lines' guarded verdict) judges to show it; None when none
    does, the look declines (no look left for this search) or the checks stopped."""
    for cand in [Path(p) for p in list(pool) + list(reserve or [])]:
        source = picture_id(cand)
        if source in in_use or source in tried or _shot_kind(cand) != "photo" or not cand.is_file():
            continue
        v = look(cand, line)
        if v is None:
            if report["stopped"]:
                return None
            continue
        tried.add(source)
        if v["fits"]:
            return cand
    return None


# ---- rc96: the photos are assigned over all beats once each beat has had its turn. A dev run (2026-12-26) ended after
# 35 minutes: beat 9 ("tools detached the nose") had no unused photo that shows it and held the shot before for 9.8 s,
# while the photos of the damaged face stood on other beats and three unused views of the monument from behind could
# have stood under a line that names nothing to see.
SPREAD_LOOKS = 10   # new looks one beat may spend on the photos of other beats, of what the run's budget has left
SPREAD_DEPTH = 3    # other beats a chain of moves may touch
SPREAD_FILLS = ("held", "kept", "stand_in", "related", "detail_crop")   # what a photo that shows the line replaces


def _cited_photos(work_dir: Path | None, verdicts: list[dict[str, Any] | None]) -> list[str]:
    """Per beat, the file name of the photo the check before the voice said shows its sentence, "" when none."""
    from .prevoice_lines import RECORD_FILE
    try:
        photos = json.loads((Path(work_dir) / RECORD_FILE).read_text(encoding="utf-8"))["photos"] if work_dir else []
        names = [str(p.get("file") or "") for p in photos]
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        names = []
    numbers = [(v or {}).get("photo") for v in verdicts]
    return [names[n - 1] if isinstance(n, int) and 0 < n <= len(names) else "" for n in numbers]


def card_ground(work_dir: Path | None, said: str, pool: Sequence[Path], shown: Sequence[Path]) -> Path | None:
    """The photo a number card may stand on (rc104; production: "13 FEET, height of one bronze tree" stood on a bronze
    head, and a card on the photo another beat showed, because every card stood on the run's hero photo): the photo of
    `pool` that the check before the voice said shows the one sentence the card's beat says (`said`, the beat's words),
    unless a beat already shows it (`shown`: the pictures of the other beats). None is the card's plain ground: the
    words lie in no sentence or in two, the check named no photo for it, the photo is not among the run's screened
    pictures, or the video shows it elsewhere."""
    from .picture_sentence import _norm, read_plan
    words = _norm(said)
    verdicts = read_plan(Path(work_dir))[0] if work_dir and words else []
    # whole words: "13 feet" is not said by a sentence that says "113 feet"
    own = [v for v in verdicts if f" {words} " in f" {_norm(v.get('sentence'))} "]
    if len(own) != 1 or own[0].get("kind") != "shown":
        return None
    name = _cited_photos(work_dir, own)[0]
    photo = next((Path(p) for p in pool if name and not is_video(Path(p)) and name in photo_names(p)), None)
    if photo is None or picture_id(photo) in {picture_id(p) for p in shown}:
        return None
    return None if any(name in photo_names(p) for p in shown if not is_video(Path(p))) else photo


def _says_of_photo(line: str, photo: Path, subject: str) -> int:
    """How much a line says that its own photo's record says too, beyond the topic's name: the words both have
    (_words) and the numbers in the line ("drawings from 1737" over the 1737 drawing). 0: any photo of the topic would
    do as well."""
    own = _words(subject)
    said = {w for w in _words(line) if not any(_same_word(w, o) for o in own)}
    record = _words(_known_text(photo))
    return sum(any(_same_word(w, x) for x in record) for w in said) + len(re.findall(r"\d+", line))


# Nouns that name nothing a photo could be expected to show: who studies the past, what is asked or known, time.
_NOTHING_TO_SEE = frozenset({
    "answer", "archaeologist", "belief", "century", "clue", "crime", "culprit", "day", "debate", "decade", "doubt",
    "evidence", "expert", "explanation", "fact", "fate", "hint", "historian", "history", "idea", "legend", "millennium",
    "moment", "mystery", "origin", "past", "proof", "purpose", "puzzle", "question", "reason", "record", "research",
    "researcher", "riddle", "scholar", "science", "scientist", "secret", "story", "study", "theory", "time", "today",
    "truth", "year"})


def _names_nothing(line: str, subject: str) -> bool:
    """Whether every noun and name of a line (narrative_payoff.nouns, the offline tagger) is the topic's own or one of
    _NOTHING_TO_SEE: "Yet historians still puzzle over the crime", never "Napoleon never fired on it" or "The sultan
    ordered the attack". Without the tagger: False."""
    try:
        from .narrative_payoff import nouns
        named = nouns(line)
    except (ImportError, OSError, ValueError, KeyError, RuntimeError) as e:
        log.warning("The offline noun model is unavailable (%s); no line gives its photo to another.", e)
        return False
    own = _words(subject)
    return all(w in _NOTHING_TO_SEE | _RELATED_STOP or any(_same_word(w, o) for o in own) for w in named)


def _spread_photos(beats: list[dict[str, Any]], out: list[Path], durations: list[float], pool: list[Path],
                   visual_of: list[str | None], kept: set[int], failed_at: dict[str, set], cited: list[str],
                   subject: str, fits_at: dict[int, bool], report: dict[str, Any], look, general_view,
                   passed: Any = ()) -> None:
    """Gives each beat no photo shows (SPREAD_FILLS; those whose hold the Reel gate refuses first) a photo that does,
    in `out`, fits_at and the report, when one can be had from another beat:

    - a photo free by now, or one of another beat (`donors`: judged right for its own line, shown nowhere else, not the
      hook's nor kept from the last round), when that beat gets another photo judged to show its line, over at most
      SPREAD_DEPTH beats: no beat loses a photo that shows its line for one that does not (`look`: a verdict, known or
      from the looks the run has left; at most SPREAD_LOOKS new ones a beat);
    - else, for a line that names something to see: the photo of an abstract line that says nothing of it
      (_says_of_photo) and names no person, event or thing (_names_nothing), which takes a declared general view
      instead (`general_view`: _stand_in), as good as any topic photo there.

    A photo the video check passed in an earlier round (`passed`, picture_ids) moves only for a hold the gate refuses.
    The photo the check before the voice cited for the line (`cited`) is asked about first, then those of the lines
    that say least of their own photo. The shortest chain is taken; nothing changes when none is found."""
    from . import picture_coverage as pc
    lines = [str(b.get("text") or "").strip() for b in beats]
    rows = {u["beat"] - 1: u for u in report["unshown"] if u.get("fallback") in SPREAD_FILLS}

    def free() -> list[Path]:
        seen, left = {picture_id(p) for p in out}, []
        for cand in map(Path, pool):
            source = picture_id(cand)
            if source not in seen and _shot_kind(cand) == "photo" and cand.is_file():
                seen.add(source)
                left.append(cand)
        return left

    def place(b: int, photo: Path, tier: str, reason: str = "") -> None:
        """Beat b's rows as it now is; nothing of what it showed before."""
        for key in ("swapped", "held", "related", "unshown", "tiers", "stand_in"):
            if report.get(key):
                report[key] = [r for r in report[key] if r.get("beat") != b + 1]
        report["macro_drifts"] = [i for i in report.get("macro_drifts") or [] if i != b]
        report["tiers"].append({"beat": b + 1, "tier": tier, "to": photo.name, "cascade": tier != pc.EXACT})
        move = {"beat": b + 1, "from": out[b].name, "to": photo.name}
        if tier == pc.EXACT:
            fits_at[b] = True
            report["swapped"].append({**move, "moved": True})
        else:
            fits_at.pop(b, None)
            report.setdefault("stand_in", []).append({**move, "instead_of": out[b].name,
                                                      "names": line_names(lines[b], subject)})
            report["unshown"].append({"beat": b + 1, "line": lines[b], "picture": out[b].name, "reason": reason,
                                      "fallback": tier, "filled_by": photo.name})
        out[b] = photo

    never = [failed_at.get(pc.line_key(said)) or set() for said in lines]
    order = sorted(rows, key=lambda b: (not rows[b].get("hold_refused"), b))
    tried: dict[int, int] = {}   # beat -> the moves made before its last try
    for k in [*order, *(b for b in order if rows[b].get("hold_refused"))]:   # a blocked one again: moves free photos
        if k in kept or k >= len(out) or not lines[k] or tried.get(k) == len(report["swapped"]) or not any(
                u is rows[k] for u in report["unshown"]):
            continue
        tried[k], before = len(report["swapped"]), report["judged"]
        shown = [picture_id(p) for i, p in enumerate(out) if i != k]
        donors = [j for j in range(1, min(len(out), len(beats))) if j != k and j not in kept and fits_at.get(j)
                  and _shot_kind(out[j]) == "photo" and shown.count(picture_id(out[j])) == 1
                  and (rows[k].get("hold_refused") or picture_id(out[j]) not in passed)]
        says = {j: _says_of_photo(lines[j], out[j], subject) for j in donors}
        donors.sort(key=lambda j: (not cited[k] or cited[k] not in photo_names(out[j]), says[j],
                                   visual_of[j] != pc.ABSTRACT))
        # k's own filler is free again once k has another photo
        spare = [p for p in [*free(), *([out[k]] if _shot_kind(out[k]) == "photo" else [])]
                 if picture_id(p) not in shown]

        def shows(photo: Path, b: int, before: int = before) -> bool:
            if report["stopped"] or picture_id(photo) in never[b]:   # refused under this line by the video check
                return False
            v = look(photo, b, known_only=report["judged"] - before >= SPREAD_LOOKS)
            return bool(v and v["fits"])

        def chain(b: int, depth: int, used: tuple[int, ...], spare: list[Path] = spare, donors: list[int] = donors,
                  shows=shows) -> list[tuple[int, Path]] | None:
            """The moves that give beat b a photo it shows, ending on a free one; the last is b's own."""
            photo = next((p for p in spare if shows(p, b)), None)
            if photo is not None:
                return [(b, photo)]
            for j in donors if depth else []:
                if j not in used and shows(out[j], b) and (rest := chain(j, depth - 1, (*used, j))) is not None:
                    return [*rest, (b, out[j])]
            return None

        def apart(moves: list[tuple[int, Path]]) -> bool:
            """No photo moved beside its own crop stays on screen past the hold limit."""
            trial = list(out)
            for b, photo in moves:
                trial[b] = photo
            return all(_crop_hold_ok(trial, durations, b, photo) for b, photo in moves)
        moves = next((m for depth in range(SPREAD_DEPTH + 1) if (m := chain(k, depth, (k,))) and apart(m)), None)
        if moves:
            for b, photo in moves:
                place(b, photo, pc.EXACT)
            log.info("Beat %d: %s shows its line%s.", k + 1, out[k].name, "" if len(moves) == 1 else
                     "; beat(s) " + ", ".join(str(b + 1) for b, _ in moves[:-1]) + " took another that shows theirs")
            continue
        if visual_of[k] == pc.ABSTRACT:
            continue
        for j in donors:
            if visual_of[j] != pc.ABSTRACT or says[j] or not _names_nothing(lines[j], subject) or not shows(
                    out[j], k):
                continue
            trial, mine = list(out), out[j]
            trial[k] = mine
            view = general_view(j, trial, spare)
            if view is not None and apart([(j, Path(view)), (k, mine)]):
                place(j, Path(view), pc.STAND_IN, f"its photo shows beat {k + 1}'s line")
                place(k, mine, pc.EXACT)
                log.info("Beat %d: %s shows its line; beat %d, an abstract line, takes the general view %s.", k + 1,
                         mine.name, j + 1, Path(view).name)
                break


# What a photo's own record says it shows, for a stand-in (_stand_in_view). Production records carry no shot class
# (every verdict predates the field and a judged photo is never sent again; 2026-12-18), so its archive title and
# description and what the photo review saw decide; a recorded class, where there is one, comes first.
_CLOSE_WORDS = r"close.?ups?|details?|detailed|fragments?|inscriptions?|lettering|texture|macro"
_THING_WORDS = (r"panels?|reliefs?|carvings?|sculptures?|statues?|statuettes?|figurines?|specimens?|artefacts?|"
                r"artifacts?|displays?|displayed|exhibits?|exhibitions?|mosaics?|friezes?|niches?")
_DETAIL_VIEW = re.compile(rf"\b({_CLOSE_WORDS}|{_THING_WORDS})\b", re.IGNORECASE)
_CLOSE_VIEW = re.compile(rf"\b({_CLOSE_WORDS})\b", re.IGNORECASE)
_INSIDE_WORDS = (r"(?:interior|inside|indoors?|chambers?|corridors?|ceilings?|crypts?|rooms?|halls?|passages?|tunnels?|"
                 r"caverns?|vaults?|chapels?|naves?|sanctuar(?:y|ies))")
_INSIDE_VIEW = re.compile(rf"\b{_INSIDE_WORDS}\b", re.IGNORECASE)
# What the photo review saw is a view of a space, whatever things it names in it (rc89: "Wide shot of the corner of
# the reconstructed Amber Room with mosaic panels and clock" is the room, not a detail); never a view of a thing
# that is in a space ("view of the statue in the hall") or named through its space ("view of the room's frieze",
# "view of the vault mosaics", "view of the chamber wall reliefs")
_SPACE_VIEW = re.compile(rf"\b(?:view|shot)\s+(?:of|into|across)\s+(?:(?!(?:{_THING_WORDS})\b)[\w'-]+\s+){{0,6}}?"
                         rf"{_INSIDE_WORDS}\b(?!['’]s?\s|\s+(?!(?:with|and|showing|of|in|at|from|where|lined|lit|"
                         rf"filled)\b)(?:[\w-]+\s+)?(?:{_THING_WORDS})\b)", re.IGNORECASE)
# "a stone disc in an underground chamber", "the oracle hole inside the Oracle Chamber": the place a thing is in, which
# is not a view of that place unless what is in it is a view or a space itself ("a passage inside", "view into the
# hall"); and "interior" as an adjective of a thing ("the interior hollowing" of a cup).
_IN_PLACE = re.compile(rf"\b(?P<head>[\w'-]+)\s+(?:inside\b|(?:in|within)\s+(?:(?:the|a|an|its)\s+)?"
                       rf"(?:[\w'.-]+\s+){{0,3}}?{_INSIDE_WORDS}\b)", re.IGNORECASE)
_SPACE_HEAD = re.compile(rf"^(?:views?|shots?|photographs?|photos?|images?|perspectives?|looking|seen|taken|"
                         rf"galler(?:y|ies)|levels?|storeys?|floors?|caves?|mines?|spaces?|walkways?|{_INSIDE_WORDS})$",
                         re.IGNORECASE)
_THING_INTERIOR = re.compile(r"\b(?:the|with|an|its)\s+interior\s+(?!(?:views?|shots?|of|perspective|photograph|photo|"
                             r"image)\b)[a-z]", re.IGNORECASE)
# Seen from outside: the outside itself, or the whole of the place. An angle alone (aerial, overhead, elevated) is not
# the whole: "aerial photograph of the famous Hummingbird geoglyph", "elevated view showing the monolithic elephant",
# "high-angle view of a museum skull" show one thing; it counts with a word for the whole beside it.
_OUTSIDE_VIEW = re.compile(r"\b(exterior|outside|street.?level|entrance building|satellite|panoram(?!io)\w*|overview|"
                           r"general view|(?:wide|broad)(?:[\s-]angle)?\s+(?:\w+\s+)?(?:view|shot)|landscape|"
                           r"surroundings)\b", re.IGNORECASE)
_ANGLE_VIEW = re.compile(r"\b(aerial|from above|overhead|high.?angle|elevated|top.?down|bird'?s.?eye)\b", re.IGNORECASE)
_WHOLE_VIEW = re.compile(r"\b(wide|broad|whole|entire|overall|site|layout|area|complex|grounds)\b", re.IGNORECASE)
# The open country around: never an inside view, whatever else it names ("the river valley along the corridor").
_OPEN_COUNTRY = re.compile(r"\b(landscape|satellite|terrain)\b", re.IGNORECASE)
# A plan or scale model of the whole: never taken for the thing a line names (a diagram or section may be the thing).
_PLAN_VIEW = re.compile(r"\b(plan|floor.?plan|site plan|ground plan|layout|scale model|maquette)\b", re.IGNORECASE)
STAND_IN_TIERS = ("topic", "kept")   # image_review tiers of the topic's own photos (never context or a line's find)
# Words of an archive title that name no feature of their own: how, from where or of what whole a picture was taken,
# and the archive's own file words. A title left with any other word once these and the topic's own name are taken out
# names something of the site ("Nazca Lines Hummingbird", "Pantheon, Roma", "the mausoleum of Mohammed Adil Shah").
_VIEW_TITLE_WORDS = frozenset({
    "file", "jpg", "jpeg", "png", "tif", "tiff", "panoramio", "commons", "wikimedia", "photo", "photograph", "image",
    "picture", "view", "views", "exterior", "interior", "aerial", "panorama", "panoramic", "overview", "general",
    "wide", "seen", "from", "above", "north", "south", "east", "west", "side", "front", "back", "rear", "plan", "plans",
    "model",
    "scale", "layout", "ground", "floor", "site", "area", "complex", "grounds", "main", "whole", "entire",
    "overall", "outside", "landscape", "surroundings", "archaeological", "excavation", "ruin", "ruins", "remains",
    "level", "levels", "diagram", "section", "map", "entrance", "entry", "enter", "building", "buildings",
    "reconstructed", "reconstruction", "restored", "replica", "modern", "historic", "historical", "ancient", "original",
    "january", "february", "march", "april", "june", "july", "august", "september", "october", "november", "december"})
# The front of a building, said many ways: a line naming one never takes a photo whose record names another ("the
# carved doorway of the Holy of Holies" over the modern entrance building).
_FRONT_WORDS = frozenset({"facade", "front", "doorway", "entrance", "portal", "gate", "porch"})
# A photo whose record mentions text in it: a stand-in gets no look, so burned-in text could never be caught.
_TEXT_IN_PICTURE = re.compile(r"\b(legende?s?|labels?|labell?ed|captions?|captioned|inscri\w*|lettering|texts?)\b",
                              re.IGNORECASE)
# "in Vijaypura, Karnataka": where a photo was taken, not a thing in it ("in the Pantheon" stays a thing).
_TAKEN_IN = re.compile(r"\b(?:in|at|near)\s+(?:[A-Z][\w'-]*(?:,?\s+|$))+")


def _inside(text: str) -> bool:
    """Whether a record's text says the photo is a view inside a place (_INSIDE_VIEW), not counting a place a thing is
    in (_IN_PLACE with a head that is no view or space) or "interior" said of a thing (_THING_INTERIOR)."""
    text = _IN_PLACE.sub(lambda m: m.group(0) if _SPACE_HEAD.match(m.group("head")) else " ", text)
    return bool(_INSIDE_VIEW.search(_THING_INTERIOR.sub(" ", text)))


def _outside(text: str) -> bool:
    """Whether a record's text says the photo is seen from outside or shows the whole: an outside word, or an angle
    with a word for the whole."""
    return bool(_OUTSIDE_VIEW.search(text) or (_ANGLE_VIEW.search(text) and _WHOLE_VIEW.search(text)))


def _stand_in_view(entry: dict[str, Any]) -> str:
    """"detail", "plan", "exterior", "interior" or "unknown": the view a photo's own record says it is. A close-up,
    detail or display word anywhere in it (its archive title and description, what the photo review saw) makes it a
    detail, but a display word ("statues", "carved relief") only in what was seen or the title: an archive's long
    description says what the object is (rc96: "one of the largest statues in the world" made every photo of the
    Great Sphinx a detail); where the photo review saw a view of a space (_SPACE_VIEW: "Wide shot of the corner of
    the reconstructed Amber Room with mosaic panels"), only a close-up or detail word does, not a thing in it. Then
    its recorded shot class (photo_pool.shot_class: the photo review's, or one stored at fetch): a wide view is
    exterior unless described as inside. Otherwise what the photo review saw (it read the pixels), else the archive
    title (an archive's long description says what the object is, not how it was photographed): open country (a
    landscape, a satellite view), then a view described from outside (_outside) and not inside (_inside), then a
    plan or scale model, then one described inside. Nothing: unknown.
    rc104: your word on the view, or a look asked for it alone, goes before all of it, and the likeness of the person
    the topic is about is, where the words say nothing, a general view of that person (src/photo_views.py)."""
    from . import photo_views
    from .photo_pool import shot_class
    if view := photo_views.known(entry):
        return view
    v = entry.get("vision_review") if isinstance(entry.get("vision_review"), dict) else {}
    seen = " ".join(str(x or "") for x in (v.get("reason"), entry.get("looked")))
    title = str(entry.get("title") or "")
    described = " ".join((seen, title, str(entry.get("description") or "")))
    reviewed = str(v.get("reason") or "")
    if shot_class(entry) == "detail" or _CLOSE_VIEW.search(described) or (
            not _SPACE_VIEW.search(reviewed) and _DETAIL_VIEW.search(f"{seen} {title}")):
        return "detail"
    recorded = shot_class(entry)
    for text in (seen, title):
        inside = _inside(text)
        if recorded in ("wide", "interior"):
            return "exterior" if recorded == "wide" and not inside else "interior"
        if _OPEN_COUNTRY.search(text) or (_outside(text) and not inside):
            return "exterior"
        if _PLAN_VIEW.search(text):
            return "plan"
        if inside:
            return "interior"
    return "exterior" if photo_views.likeness(entry) else "unknown"


def _same_word(a: str, b: str) -> bool:
    """One word, allowing for another language's or an archive's spelling of it ("Hypogaeums", "hypogeum")."""
    return a == b or (min(len(a), len(b)) >= 5 and a[:5] == b[:5])


def _words(text: str) -> set:
    """subject_words with hyphenated words split ("T-pillars" names a pillar)."""
    return subject_words(str(text or "").replace("-", " "))


def line_names(line: str, subject: str) -> list[str]:
    """What a line names beyond the topic's own name (`subject`, its title), as words: sorted."""
    own = _words(subject)
    return sorted(w for w in _words(line) if not any(_same_word(w, o) for o in own))


def _title_names(entry: dict[str, Any], subject: str) -> list[str]:
    """What a photo's archive title names once the topic's own name, where it was taken ("in Vijaypura, Karnataka")
    and the words of how a view was taken (_VIEW_TITLE_WORDS) are taken out: "Pantheon, Roma" names the Pantheon."""
    own = _words(subject)
    title = _TAKEN_IN.sub(" ", re.sub(r"^File:|\.\w{3,4}$", "", str(entry.get("title") or "")))
    return [w for w in _words(title) if w not in _VIEW_TITLE_WORDS and not any(_same_word(w, o) for o in own)]


def _record_text(entry: dict[str, Any]) -> str:
    """A photo's title, what the photo review saw and what a look saw."""
    v = entry.get("vision_review") if isinstance(entry.get("vision_review"), dict) else {}
    return " ".join((str(entry.get("title") or ""), str(v.get("reason") or ""), str(entry.get("looked") or "")))


_PLACE_WORDS = re.compile(r"\b(?:in|at|near|from|by)\s+((?:[A-Z][\w'’.-]*(?:,\s*|\s+|$))+)")
_SENTENCE_START = re.compile(r"(?:^|[.!?:;–—(\[]\s*|\s-\s)$")


def _proper_names(text: str) -> list[str]:
    """The capitalized words of a record or line that are not the first of a sentence, without the place or person
    after in/at/near/from/by ("the Pantheon in Rome", "by Richard Ellis", "in Vijaypura, Karnataka"), as words
    (_words); a letter before a hyphen ("T-pillars") is no name."""
    text = _PLACE_WORDS.sub(" ", str(text or ""))
    out: list[str] = []
    for m in re.finditer(r"[^\W\d_][\w'’-]*", text):
        word = m.group(0)
        if not word[0].isupper() or re.match(r"^[^\W\d_]-", word) or _SENTENCE_START.search(text[:m.start()]):
            continue
        out += sorted(_words(re.sub(r"['’]s$", "", word)) - _VIEW_TITLE_WORDS)
    return out


_SHORT_WORDS = frozenset({"the", "and", "its", "for", "how", "why", "who", "what", "was", "are", "not", "but", "all"})


def _name_hits(text: str, subject: str) -> tuple[int, int]:
    """How many of the words of the topic's title (`subject`) a text says, and how many it has."""
    name = {t for t in graphic_match.tokens(subject.replace("-", " "))
            if (len(t) > 3 or (len(t) == 3 and t not in _SHORT_WORDS)) and t[0].isalpha() and t not in _RELATED_STOP}
    said = graphic_match.tokens(str(text or "").replace("-", " "))
    return sum(1 for n in name if any(_same_word(w, n) or (len(n) > 3 and n in w) for w in said)), len(name)


def _names_topic(text: str, subject: str) -> bool:
    """Whether a record's text names the topic itself: two of the words of its title (or its one word), not one
    adjective it shares with others ("Roman" in "buildings from Roman antiquity" is not Roman concrete)."""
    hits, size = _name_hits(text, subject)   # "Göbeklitepe" says both of "Göbekli Tepe"
    return hits >= min(2, size) if size else True


# What follows in a title segment is where or by whom, not what: "from "Speculum Romanae…"", "in Rome", "by Ellis".
_TITLE_TAIL = re.compile(r"(?:^|\s)(?:from|by|in|at|near)\s.*$", re.DOTALL)


def _head_side(text: str, subject: str, own: set, title: bool) -> tuple[str | None, list[str]]:
    """What the first run of capitalized words in a text names (a title segment's or the photo review's head noun
    phrase; not a sentence's first word, except in a title), skipping runs of places and view words only: ("topic",
    []) when the run has two of the topic's title words (or all it has: "Kailasa Temple Cave", "Göbeklitepe Ören
    Yeri"), else ("another", its own words) when it has a word of its own ("Roman Forum", "Speculum Romanae": a topic
    word as an adjective), else ("topic", []) when it has one ("Wieliczka", "Memnon"); (None, []) for no such run."""
    runs: list[list[str]] = []
    end = -1
    for m in re.finditer(r"[^\W\d_][\w'’]*", text):
        word = m.group(0)
        if not word[0].isupper() or (not title and _SENTENCE_START.search(text[:m.start()])):
            end = -1
            continue
        if end >= 0 and re.fullmatch(r"[\s-]+", text[end:m.start()]):
            runs[-1].append(word)
        else:
            runs.append([word])
        end = m.end()
    for run in runs:
        said = " ".join(re.sub(r"['’]s$", "", w) for w in run)
        hits, size = _name_hits(said, subject)
        theirs = [w for w in _words(said) - _VIEW_TITLE_WORDS if not any(_same_word(w, o) for o in own)]
        if size and hits >= min(2, size):
            return "topic", []
        if theirs:
            return "another", theirs
        if hits:
            return "topic", []
    return None, []


def _of_another(entry: dict[str, Any], subject: str, own: set) -> bool:
    """Whether a photo's record says it is of another named thing (P1, 2026-12-18 ruling: decided from the head of
    its title and of what the photo review saw, not from topic words anywhere in it): what the photo review saw
    (else its description) begins with a name of its own, a segment of its archive title (no file words, no
    brackets, cut at a comma or a spaced dash, without where or by whom) begins with that same name, and neither
    begins with the topic's own (_head_side). "Pantheon (31480247997)" seen as "the exterior of the Pantheon, …
    prime example of Roman concrete engineering" is the Pantheon; "Wieliczka, St Kingas Chapel" is the topic's, and
    a title alone ("Kopalnia soli Wieliczka", the topic's name in another language) decides nothing."""
    v = entry.get("vision_review") if isinstance(entry.get("vision_review"), dict) else {}
    seen = str(v.get("reason") or entry.get("looked") or entry.get("description") or "")
    title = re.sub(r"\([^)]*\)?", " ", re.sub(r"^File:|\.\w{3,4}$", "", str(entry.get("title") or "")))
    heads = [_head_side(_TITLE_TAIL.sub("", seg), subject, own, True) for seg in re.split(r"[,;]|\s[-–—]\s", title)]
    side, names = _head_side(_PLACE_WORDS.sub(" ", seen), subject, own, False)
    if side != "another" or any(h == "topic" for h, _ in heads):
        return False
    return any(any(_same_word(w, x) for w in names for x in theirs) for h, theirs in heads if h == "another")


def _names_another(entry: dict[str, Any], line: str, subject: str, places: str = "") -> bool:
    """For a kind-of-thing line (2026-12-18 ruling): whether a photo's record says it shows another named structure or
    feature. Its names beyond the topic's own (its title `subject`, the topic's city, region and country `places`):
    the capitalized words of what the photo review saw (else its archive description, _proper_names) and what its
    archive title still names (_title_names). Refused when the record names such a thing and its own subject is
    another named thing (_of_another: "Roman concrete" said of the Pantheon does not make it the topic) or it does
    not name the topic itself (_names_topic: the Pantheon "from Roman antiquity"), or when the review says it shows a
    named thing and the line names a thing of its own that is not that one (the Hummingbird for the Monkey). A place
    or a person after "in"/"by", file and processing words and the words of a view never count."""
    own = _words(subject) | _words(places)

    def theirs(words) -> list[str]:
        return [w for w in words if not any(_same_word(w, o) for o in own)]
    v = entry.get("vision_review") if isinstance(entry.get("vision_review"), dict) else {}
    seen = str(v.get("reason") or entry.get("looked") or "")
    description = str(entry.get("description") or "")
    shows = theirs(_proper_names(seen or description))
    other = shows + _title_names(entry, " ".join((subject, places)))
    if not other:
        return False
    if _of_another(entry, subject, own):
        return True
    if not _names_topic(" ".join((str(entry.get("title") or ""), seen, description)), subject):
        return True
    line_says = theirs(_proper_names(line))
    return bool(shows and line_says) and not all(any(_same_word(w, x) for x in line_says) for w in shows)


def _other_front(entry: dict[str, Any], line: str, subject: str) -> bool:
    """Whether the line names the front of a building (_FRONT_WORDS) and the photo's record names one too."""
    return bool(_FRONT_WORDS & set(line_names(line, subject)) and _FRONT_WORDS & _words(_record_text(entry)))


def _names_a_feature(entry: dict[str, Any], line: str, subject: str, places: str = "") -> bool:
    """Whether a photo's own record names something of the site that a named-subject line could take it for (B1,
    2026-12-18 review: "the Monkey" over the Hummingbird, "the Baths of Caracalla" over the Pantheon, "the facade of
    the Holy of Holies" over the modern entrance facade): (a) its title or what the photo review saw shares a word
    with what the line names beyond the topic's own name (line_names), or names the front of a building when the
    line does (_FRONT_WORDS), (b) its archive title still names something (_title_names) beyond the topic and its
    `places`, or (c) it is an exterior view only by its recorded shot class, with no word in what was seen (else its
    title) for a view of the whole from outside."""
    v = entry.get("vision_review") if isinstance(entry.get("vision_review"), dict) else {}
    title = str(entry.get("title") or "")
    recorded = _words(_record_text(entry))
    named = line_names(line, subject)
    if any(_same_word(w, r) for w in named for r in recorded):
        return True
    if _other_front(entry, line, subject):
        return True
    seen = str(v.get("reason") or entry.get("looked") or "")
    from . import photo_views
    if (_stand_in_view(entry) == "exterior" and not photo_views.known(entry) and not photo_views.likeness(entry)
            and not (_outside(seen or title) or _OPEN_COUNTRY.search(seen or title))):
        return True   # (c) a recorded wide class alone: "frontal view of the southern Colossus" is one of two
    return bool(_title_names(entry, f"{subject} {places}"))


# Parts of a site or object a line can name (rc88 review R5), lightly singular as subject_words reads them: an inside
# view could pass for any of them. Closed and topic-agnostic.
_PART_WORDS = frozenset({
    "aisle", "altar", "apse", "arch", "balcony", "basin", "bath", "cave", "ceiling", "cell", "chamber", "chapel",
    "cistern", "cloister", "colonnade", "column", "corridor", "court", "courtyard", "crypt", "dome", "door", "doorway",
    "entrance", "facade", "floor", "fountain", "fresco", "frieze", "gallery", "garden", "gate", "gateway", "grotto",
    "hall", "inscription", "level", "minaret", "mosaic", "mural", "nave", "niche", "panel", "passage", "passageway",
    "pillar", "platform", "pool", "portal", "porch", "relief", "room", "sanctuary", "sanctum", "sarcophagus", "shaft",
    "shrine", "spire", "stair", "staircase", "stairway", "statue", "storey", "stupa", "temple", "terrace", "throne",
    "tomb", "tower", "tunnel", "vault", "wall", "well", "window", "wing"})
# Part words that name one kind of space or piece: a topic whose own title says one ("the Amber Room") says them all
# of itself ("the chamber" there is the room)
_PART_KINDS = (frozenset({"room", "chamber", "hall"}), frozenset({"temple", "shrine", "sanctuary", "sanctum"}),
               frozenset({"tomb", "crypt", "sarcophagus"}), frozenset({"tunnel", "passage", "passageway", "corridor"}),
               frozenset({"tower", "spire", "minaret"}), frozenset({"gate", "gateway", "portal", "door", "doorway",
                                                                   "entrance"}),
               frozenset({"stair", "staircase", "stairway"}), frozenset({"cave", "grotto"}),
               frozenset({"column", "pillar", "colonnade"}), frozenset({"fresco", "mural"}),
               frozenset({"relief", "frieze"}), frozenset({"bath", "pool", "basin", "cistern"}))
# A topic that IS one room (its title says "room": "the Amber Room"): an inside view is its general view, as an
# exterior is a site's (rc93: production's Amber Room stopped twice more, with whole-room photos unused, because its
# lines said "walls" and "panels"). What such a view shows as a whole is then no part it could be mistaken for. A hall,
# chapel, crypt or chamber is often a building, a ruin or one space of a larger site ("the Hypostyle Hall of Karnak"):
# never one room here.
_ROOM_TITLE = re.compile(r"\broom\b", re.IGNORECASE)
_ROOM_FITTINGS = frozenset({"wall", "panel", "ceiling", "floor", "window", "door", "doorway", "arch", "column",
                            "pillar", "mosaic", "mural", "fresco", "frieze", "relief", "niche"})
_BUILDINGS = frozenset({"abbey", "bank", "barrack", "basement", "bunker", "castle", "cathedral", "cellar", "chateau",
                        "church", "citadel", "convent", "depot", "factory", "fort", "fortress", "hotel", "house",
                        "kremlin", "library", "manor", "mansion", "mine", "monastery", "mosque", "museum", "palace",
                        "prison", "pyramid", "residence", "schloss", "school", "station", "synagogue", "temple",
                        "theater", "theatre", "tower", "university", "villa", "warehouse"})
_PLACED = frozenset({"of", "in", "inside", "within", "at", "from", "under", "beneath", "below", "around", "on"})
_ARTICLES = frozenset({"the", "a", "an", "this", "that", "these", "those", "their", "his", "her"})
# A definite name ("the Hall of Mirrors", "the Court of the Myrtles", "the Battle of Actium"), and a name in
# quotation marks
_DEFINITE_NAME = re.compile(r"\b[Tt]he\s+((?:[A-Z][\w'’-]*)"
                            r"(?:\s+(?:of(?:\s+the)?|the|de|di|del|du|des|la|le|el|al)?\s*[A-Z][\w'’-]*)*)")
_QUOTED_NAME = re.compile(r"[“\"]([^”\"]{2,60})[”\"]")


def _plain(word: str) -> str:
    """A name's word lower-cased and lightly singular, as written ("Holies" -> "holy", "Mirrors" -> "mirror")."""
    return re.sub(r"(?<!s)s$", "", re.sub(r"ies$", "y", word.lower()))


def _part_word(word: str) -> str:
    """The part word (_PART_WORDS) a written word is a form of, or "" (rc88 re-review): possessive with either
    apostrophe ("the Shrine's", "the halls’"), plural in -s, -es after ch/sh/x/s or -ies ("arches", "porches",
    "galleries", "sanctuaries"). Only a form that ends on a part word is read, so other words keep theirs ("glass",
    "series", "Moses"); a part word subject_words leaves out as naming nothing ("as well") stays left out."""
    w = re.sub(r"['’]s?$", "", word.lower())
    forms = [w, w[:-1] if w.endswith("s") else "", w[:-2] if re.search(r"(?:ch|sh|x|s)es$", w) else "",
             w[:-3] + "y" if w.endswith("ies") else ""]
    return next((f for f in forms if f in _PART_WORDS and f in _words(f)), "")


def _part_words(text: str) -> set[str]:
    """The part words a text names, in whatever form it writes them (_part_word); hyphenated words split."""
    return {p for w in re.findall(r"[^\W\d_][\w'’]*", str(text or "").replace("-", " ")) if (p := _part_word(w))}


def _part_by_name(name: str) -> bool:
    """Whether an "X of Y" name names a part (rc88 re-review): its head is a part word ("the Hall of Mirrors", "the
    Court of the Myrtles") or the name repeats its head ("the Holy of Holies"). An event, an institution, a title or
    a building elsewhere is none ("the Conquest of Mexico", "the Church of England", "the Sultan of Delhi", "the
    Catherine Palace of Tsarskoye Selo")."""
    before, sep, after = re.sub(r"['’]s\b", "", name).partition(" of ")
    if not sep or not before.split():
        return False
    head = _plain(before.split()[-1])
    return head in _PART_WORDS or bool(_part_word(before.split()[-1])) or head in {_plain(w) for w in after.split()}


def _is_one_room(subject: str) -> bool:
    return bool(_ROOM_TITLE.search(str(subject or "")))


def _other_buildings(line: str, subject: str, places: str = "") -> set[str]:
    """The buildings a line names that the topic's own title and places do not ("shipped to Königsberg Castle")."""
    own = _words(subject) | _words(places)
    return {w for w in map(_plain, re.findall(r"[^\W\d_]+", str(line or "")))
            if w in _BUILDINGS and not any(_same_word(w, o) for o in own)}


def _part_elsewhere(line: str, subject: str, places: str = "") -> bool:
    """For a topic that is one room: whether a line names a part (_PART_WORDS) that is, or could be, another
    building's, so an inside view of the room could pass for it. In either word order, sentence by sentence:
    - said of another building or by somebody's name: "the castle walls", "the museum's great hall", "Königsberg's
      walls", "the Knights' Hall";
    - placed in something not the room's: "the walls of the castle", "the ceiling of a bunker", "the walls of
      Königsberg" (never a bare material: "panels of gold");
    - another building named before it ("the castle lost its walls"), or after it in the same clause unless the part
      is said to be the room's ("its amber panels were crated in the castle").
    The title's own word ("the room") is only read by the first two. In doubt: True (no inside view stands in)."""
    own = _words(subject) | _words(places)

    def mine(w: str) -> bool:
        return any(_same_word(_plain(w), o) for o in own) or _ROOM_TITLE.fullmatch(_plain(w)) is not None

    def bare(w: str) -> str:
        return re.sub(r"['’]s?$", "", w)
    for sentence in sentence_ends.split(str(line or "").replace("-", " ")):
        said = re.findall(r"[^\W\d_][\w'’]*|[,;:]", sentence)
        others = [i for i, w in enumerate(said) if _plain(bare(w)) in _BUILDINGS and not mine(bare(w))]
        for i, word in enumerate(said):
            part = _part_word(word)
            if not part or i in others:
                continue
            title = _ROOM_TITLE.fullmatch(_plain(bare(word))) is not None
            near = said[max(0, i - 3):i]
            near = near[max((n + 1 for n, w in enumerate(near) if w in ",;:"), default=0):]
            claimed = any(mine(bare(w)) or w.lower() == "its" for w in near)
            if any(j in others for j in range(i - min(2, len(near)), i)) or (not title and not claimed and any(
                    w[0].isupper() and re.search(r"['’]s?$", w) for w in near)):
                return True
            after = said[i + 1:]
            clause = after[:next((n for n, w in enumerate(after) if w in ",;:"), len(after))]
            if clause and clause[0].lower() in (("of",) if title else _PLACED):
                thing = clause[1:5]
                if any(i + 2 + n in others for n in range(len(thing))):
                    return True
                if thing and (thing[0].lower() in _ARTICLES or thing[0][0].isupper()) and not any(
                        mine(bare(w)) or _part_word(w) in _ROOM_FITTINGS | {"chamber"} for w in thing):
                    return True
            if not title and (any(j < i for j in others) and part in _ROOM_FITTINGS
                              or not claimed and any(i < j <= i + len(clause) for j in others)):
                return True
    return False


def _line_names_a_part(line: str, subject: str, places: str = "") -> bool:
    """Whether a line names a part of the site or object beyond the topic's own name (rc88 review R5, keeping the
    2026-12-18 ruling): a part word (_PART_WORDS: "its innermost shrine", "the upper gallery"), or a part by name: a
    quoted name, or an "X of Y" name headed by a part word or repeating its head (_part_by_name: "the Hall of
    Mirrors", "the Holy of Holies"). Never the topic's own title words, nor the part words of its own kind
    (_PART_KINDS: "the chamber" of the Amber Room), nor its places (`places`: city, region, country). "the Second
    World War", "the Red Army", "the Church of England" name no part; a line about the topic as a whole ("Yet the
    room remains lost.") names none. A topic that is one room (_is_one_room): neither do the fittings a view of the
    whole room shows ("the fragile walls", "450 kilograms of amber panels"), while a part of another building does
    (_part_elsewhere); a photo whose own record names the fitting is still refused (_names_a_feature)."""
    room = _is_one_room(subject)
    if room and _part_elsewhere(line, subject, places):
        return True
    own = _words(subject) | _words(places) | _part_words(subject) | _part_words(places)
    kin = set().union(*(group for group in _PART_KINDS if any(_same_word(x, o) for x in group for o in own)))

    def mine(w: str) -> bool:
        return w in kin or any(_same_word(w, o) for o in own)
    if any(not mine(p) and not (room and p in _ROOM_FITTINGS) for p in _part_words(line)):
        return True
    for m in _QUOTED_NAME.finditer(line or ""):
        if any(not mine(w) for w in _words(m.group(1))):
            return True
    return any(_part_by_name(m.group(1)) and any(not mine(w) for w in _words(m.group(1)))
               for m in _DEFINITE_NAME.finditer(line or ""))


# A definite name that names no feature of a site: an event, a force, a body of water, an institution, a realm or a
# group ("the Second World War", "the Red Army", "the Black Sea", "the British Museum", "the Soviet Union")
_NOT_A_FEATURE_HEAD = frozenset({
    "war", "army", "navy", "force", "sea", "ocean", "gulf", "bay", "river", "lake", "museum", "university", "college",
    "academy", "institute", "society", "ministry", "government", "council", "parliament", "party", "empire",
    "kingdom", "union", "republic", "reich", "state", "revolution", "dynasty", "league", "crusade", "front", "group",
    "company", "guard", "legion", "police", "office", "agency", "foundation", "commission", "committee", "alliance"})


def _feature_names(line: str, own: set[str]) -> list[str]:
    """The line's single definite capitalised names that could name a feature of the site ("the Treasury", "the
    Sleeping Lady"): no "X of Y" name (_part_by_name reads those), none of the topic's own title words or places
    alone (`own`), none headed by an event, force, water, institution or realm (_NOT_A_FEATURE_HEAD), and none that
    is a word for a kind or a people before a noun ("the German soldiers", "the Rococo summer residence": the
    tagger's nouns, narrative_payoff.nouns, read the name's last word as a noun and the word after it as none; a
    possessive name is a name whatever follows: "the Treasury's dark"). Without the tagger (its model cannot load)
    every such name is kept: the line stays barred, as the 2026-12-18 ruling wants."""
    tagged: frozenset[str] | None
    try:
        from .narrative_payoff import nouns
        tagged = nouns(line or "")
    except (ImportError, OSError, ValueError, KeyError, RuntimeError) as e:
        log.warning("The offline noun model is unavailable (%s); every definite name of the line is read as a "
                    "feature's name.", e)
        tagged = None
    out = []
    for m in _DEFINITE_NAME.finditer(line or ""):
        possessive = bool(re.search(r"['’]s?$", m.group(1)))
        name = re.sub(r"['’]s?$", "", m.group(1))
        if " of " in f" {name} " or not any(not any(_same_word(w, o) for o in own) for w in _words(name)):
            continue
        head = name.split()[-1].casefold()
        if _plain(head) in _NOT_A_FEATURE_HEAD:
            continue
        after = None if possessive else re.match(r"\s+([a-z][\w-]*)", (line or "")[m.end():])
        if tagged is not None and (not {head, _plain(head)} & tagged or (
                after and {after.group(1), _plain(after.group(1))} & tagged)):
            continue
        out.append(name)
    return out


def _set_names_line(line: str, subject: str, photos: list[Path], places: str = "") -> bool:
    """Whether the topic's photo set names a feature of the site that the line names, so any inside view of it could
    be taken for that feature (2026-12-18 ruling). Two ways (rc89: production's Amber Room, 2026-12-23: "Nazi
    Germany's" barred every inside view through a palace facade fetched for another line, described as "German"):
    - a single definite capitalised name of the line (_feature_names: "the Treasury", "the Sleeping Lady") that any
      record of the set carries as written: an archive title, description or what the photo review saw, of any photo
      (one fetched for a line and a context shot too). A look's verdict never counts: it may repeat the line it
      refused ("rather than German soldiers of Army Group North dismantling it").
    - a word of the line that a record of the topic's own photos (image review tier topic or kept) names as a
      feature: its archive title, less where and how it was taken (_title_names), or a part word or capitalised name
      in what the photo review saw (_part_words, _proper_names: "Clear photograph of the Holy of Holies"); not an
      ordinary word of the review ("carved", "rock", "massive"). Never a word of the topic's own name, its places, a
      month or a word of how a view was taken."""
    from .image_review import tier
    from .line_policy import MONTHS
    gone = _words(places)
    names = _feature_names(line, _words(subject) | gone)
    named = [w for w in line_names(line, subject) if w not in MONTHS and w not in _VIEW_TITLE_WORDS
             and not any(_same_word(w, g) for g in gone)
             and not (_is_one_room(subject) and _part_word(w) in _ROOM_FITTINGS)]   # _line_names_a_part
    if not named and not names:
        return False
    carries = [re.compile(rf"(?<![\w'’-]){re.escape(n)}(?![\w-])") for n in names]
    seen: set[str] = set()
    for p in photos:
        source = picture_id(Path(p))
        if source in seen or _shot_kind(Path(p)) is None:
            continue
        seen.add(source)
        entry = _photo_entry(Path(p))
        if not entry:
            continue
        v = entry.get("vision_review") if isinstance(entry.get("vision_review"), dict) else {}
        review = str(v.get("reason") or "")
        record = " ".join((str(entry.get("title") or ""), str(entry.get("description") or ""), review))
        if any(c.search(record) for c in carries):
            return True
        if tier(entry) not in STAND_IN_TIERS:
            continue
        shows = set(_title_names(entry, subject)) | set(_proper_names(review)) | _part_words(review)
        if any(_same_word(w, r) for w in named for r in shows):
            return True
    return False


def _unused_own(out: list[Path], pool: list[Path], reserve: list[Path] | None) -> int:
    """How many rights-clean photos of the topic's own (image review tier topic or kept) no beat of `out` shows."""
    from .credits import selection_gap
    from .image_review import tier
    shown = {picture_id(Path(p)) for p in out}
    left = set()
    for cand in (Path(p) for p in [*pool, *(reserve or [])]):
        source = picture_id(cand)
        if source in shown or source in left or _shot_kind(cand) != "photo" or not cand.is_file():
            continue
        entry = _photo_entry(cand)
        if entry and not selection_gap(entry) and tier(entry) in STAND_IN_TIERS:
            left.add(source)
    return len(left)


# Why a photo of the topic's own left unused could not stand in (rc88 review R4), in the gate's words:
# (one, more than one)
STAND_IN_REFUSALS = {
    "detail": ("is a detail or close-up", "are details or close-ups"),
    "unknown": ("has no view on its record", "have no view on their records"),
    "text": ("shows text", "show text"),
    "plan": ("is a plan or model, not a view", "are plans or models, not views"),
    "inside": ("is an inside view, and the line names a part of the site",
               "are inside views, and the line names a part of the site"),
    "names": ("could be taken for what the line names", "could be taken for what the line names"),
    "flagged": ("was found wrong for this line by the video check",
                "were found wrong for this line by the video check"),
    "kept": ("was found for another beat's line", "were found for another beat's line"),
    "portraits": ("is one more portrait, and the video has enough of them",
                  "are more portraits, and the video has enough of them"),
}


def added_text(entry: dict[str, Any], about: str) -> bool:
    """Keep a photograph with added lettering out of the general views."""
    from . import own_lettering
    said = _record_text(entry) + " " + str(entry.get("description") or "")
    return bool(_TEXT_IN_PICTURE.search(said) and (own_lettering.added(said) or not own_lettering.own(entry, about)))


def stand_in_views(line: str, kind: bool, subject: str, places: str, paths: list[Path]) -> set[str]:
    """Use the same location, feature and room rules before the voice and when making a cut."""
    allowed = {"exterior", "interior"} if kind else {"exterior", "plan"}
    if not kind and not _line_names_a_part(line, subject, places) and not _set_names_line(line, subject, paths, places):
        allowed.add("interior")
    return allowed


def stand_in_refusal(entry: dict[str, Any], line: str, kind: bool, view: str, allowed: set[str],
                     subject: str, places: str) -> str:
    if added_text(entry, f"{subject} {line}"):
        return "text"
    if view not in allowed:
        if view == "interior":
            return "inside" if _line_names_a_part(line, subject, places) else "names"
        return view if view in STAND_IN_REFUSALS else "unknown"
    if view == "exterior" and _is_one_room(subject) and _other_buildings(line, subject, places):
        return "names"
    if kind:
        return "names" if _names_another(entry, line, subject, places) or _other_front(entry, line, subject) else ""
    return "names" if _names_a_feature(entry, line, subject, places) else ""


def _stand_in(k: int, line: str, out: list[Path], pool: list[Path], reserve: list[Path] | None,
              visual: str | None, cache: dict[str, Any] | None, subject: str = "", places: str = "",
              kept_for: set[Path] | frozenset = frozenset(), why: dict[str, int] | None = None,
              never: Any = (), doubtful: Any = (), folder: Path | None = None,
              context: str | None = None) -> Path | None:
    """A general view of the topic's own site or object for beat k (0-based), whose line no photo shows, where a
    held shot would be refused by the Reel gate (2026-12-18). Only a rights-clean photo (no rights gap: what
    usable_photos offers), never a detail crop, never one another beat shows (beat k's own pick may stay as one).
    The view its own record says it is (_stand_in_view) decides:
    - a kind-of-thing or abstract line: an exterior or interior view of the topic's own (image review tier topic or
      kept) that its record does not say shows another named structure or feature (_names_another, with `places` the
      topic's city, region and country: never the Pantheon for a harbour line of a topic that is not one site, never
      the Hummingbird for a line naming the Monkey), and no front of a building when the line names one
      (_other_front);
    - a named subject, or a line of unknown class: only an exterior view of the topic's own, or a plan or scale model
      of the whole (topic, kept or context: a museum's model of the site), whose record names no feature of the site
      (_names_a_feature, with `subject` the topic's title); never an inside view, a detail or another named feature
      that could pass for the very thing named.
    A photo whose record says neither (unknown), or mentions text in it (a legend, label, caption, inscription: a
    stand-in gets no look), is never one. Chosen with no call: one no look judged wrong for this
    line first; then, for a kind-of-thing line, the one whose recorded descriptions name the most of what the line
    names, for a named subject a plan or model before a view, then the widest by its record (scale_score); then the
    planner's order (beat k's pick, the pool, the reserve).

    rc88 (production, Amber Room 2026-12-22: 18 on-topic photos, every one an inside view or a detail of a room, so no
    stand-in for "soldiers of Army Group North dismantled the entire" or "Royal Air Force bombing struck"; the shot was
    held and the gate refused the repeats): for a named subject or a line of unknown class an inside view of the
    topic's own may stand in too, after every exterior view and plan, when the line names no part of the site
    (_line_names_a_part: no part word, no part by name) and no record of the set names anything the line names
    (_set_names_line): an inside view could then pass for no feature of the site. A line naming one (the Holy of
    Holies) keeps the 2026-12-18 rule: never an inside view. A photo fetched for another beat's line (`kept_for`,
    fit_to_lines' line_beat) is never taken: that line may still show it. `why`, when given, counts why each unused
    rights-clean photo of the topic's own was not taken (STAND_IN_REFUSALS), for the gate's message.

    rc93: a photograph (picture_id) in `never` (the video check flagged it under this very line) does not stand in;
    A topic that is one room (_is_one_room) takes a view of the whole room as a site takes its exterior, and no
    exterior of a building while its line names another one. One in `doubtful`
    (flagged under another line, or a crop of it was refused as off topic) stands in only after every other.
    rc104: a portrait stands in only while fewer than half of the shots are likenesses (PORTRAITS_MAX at least): the
    reserve holds the portraits beyond what a set counts, and a Reel would be one face over and over."""
    from . import photo_views
    from .credits import selection_gap
    from .image_review import tier
    from .picture_coverage import ABSTRACT, KIND_OF_THING
    kind = visual in (KIND_OF_THING, ABSTRACT)
    allowed = stand_in_views(line, kind, subject, places, [*out, *pool, *(reserve or [])])
    words = subject_words(line)
    shown = {picture_id(Path(p)) for j, p in enumerate(out) if j != k}
    kept = {picture_id(Path(p)) for p in kept_for} - shown
    tally = why if why is not None else {}
    faces = sum(j != k and _shot_kind(p) == "photo" and photo_views.likeness(_photo_entry(p) or {})
                for j, p in enumerate(out))

    def refused(entry: dict[str, Any], reason: str) -> None:
        if tier(entry) in STAND_IN_TIERS:   # a photo of the topic's own (_unused_own counts these)
            tally[reason] = tally.get(reason, 0) + 1
    best: tuple | None = None
    for order, cand in enumerate([Path(out[k]), *(Path(p) for p in list(pool) + list(reserve or []))]):
        source = picture_id(cand)
        if source in shown or _shot_kind(cand) != "photo" or not cand.is_file():
            continue
        shown.add(source)   # each photo once
        entry = _photo_entry(cand)
        if not entry or selection_gap(entry):
            continue
        view = _stand_in_view(entry)
        own = tier(entry) in STAND_IN_TIERS or (view == "plan" and tier(entry) == "context")
        if source in kept:
            refused(entry, "kept")
            continue
        if not own:
            continue
        if source in never:
            refused(entry, "flagged")
            continue
        if faces >= photo_views.portrait_limit(len(out)) and photo_views.likeness(entry):
            refused(entry, "portraits")
            continue
        refusal = stand_in_refusal(entry, line, kind, view, allowed, subject, places)
        if refusal:
            refused(entry, refusal)
            continue
        if kind:
            closest: tuple = (-len(words & graphic_match.tokens(_known_text(cand, cache))),)
        else:
            closest = (view != "plan", -(scale_score(entry) or 0.0))
        # an inside view for a named subject only after every exterior view and plan (rc88)
        rank = (source in doubtful, not kind and view == "interior",
                _judged_wrong(cand, line, cache, subject, folder, context), *closest, order)
        if best is None or rank < best[0]:
            best = (rank, cand)
    return best[1] if best else None


# ------------------------------------------------------------------ the illustration tier (2026-11-02)
def _illustration_context(beats: list[dict[str, Any]], topic: dict[str, Any] | None, work_dir: Path | None,
                          durations: list[float], pool: list[Path]) -> dict[str, Any]:
    """What the illustration step needs, read once a planner call: each beat's verdict from the check before the
    voice (visual class, protected), the script record and fact sheet (the spec's source), the per-run budget (run
    folder only: never a shared topic folder), the cap on illustrated beats and the frame's shape."""
    from .picture_coverage import beat_verdicts, placed_verdicts
    # the topic's title too names its parts (rc92): a photo refused for its licence leaves the descriptions
    verdicts = beat_verdicts(work_dir, beats, subject=str((topic or {}).get("title") or ""))
    # The reconstruction exception's verdict: the beat's OWN sentence, placed by word position (never by text).
    ctx: dict[str, Any] = {"verdicts": verdicts, "placed": placed_verdicts(work_dir, beats), "enabled": False}
    if not getattr(config, "GENERATIVE_GAP_FILLING", True) or work_dir is None:
        return ctx
    from . import image_gen
    payload: dict[str, Any] = {}
    try:
        payload = json.loads((Path(work_dir) / "script_metadata.json").read_text(encoding="utf-8"))
        payload = payload if isinstance(payload, dict) else {}
    except (OSError, ValueError):
        payload = {}
    total = float(sum(durations or [])) or 0.0
    long_form = total > float(getattr(config, "IMAGE_GEN_LONGFORM_SECONDS", 180))
    cap = int(getattr(config, "IMAGE_GEN_MAX_LONGFORM", 4) if long_form else getattr(config, "MAX_GAP_IMAGES_PER_RUN", 2))
    ctx.update({"enabled": True, "topic": topic or {}, "payload": payload,
                "budget": image_gen.Budget(Path(work_dir)), "work_dir": Path(work_dir), "cap": cap,
                "long_form": long_form, "total": total, "pool": list(pool or []),
                "aspect": "16:9" if config.VIDEO_WIDTH > config.VIDEO_HEIGHT else "9:16",
                "protected": [bool((v or {}).get("protected")) for v in verdicts]})
    return ctx


def _fact_sheet_for(topic: dict[str, Any] | None, payload: dict[str, Any]) -> dict[str, Any] | None:
    """The topic's fact sheet (the illustration's only source of descriptors), or None."""
    tid = (topic or {}).get("id") or payload.get("topic_id")
    if not tid:
        return None
    try:
        from . import fact_sheet
        return fact_sheet.used_sheet(str(tid), topic or None, max_age_days=3650)   # its on-subject facts (L2)
    except (OSError, ValueError, KeyError, TypeError) as e:
        log.info("Illustration: no fact sheet for %s (%s).", tid, e)
        return None


def is_illustration(p: Path) -> bool:
    return Path(p).stem.startswith("gap_gen_")


def illustration_allowed(k: int, out: list[Path], durations: list[float], ctx: dict[str, Any],
                         stopped: str = "") -> str:
    """"" when beat k (0-based) may take an illustration, else why not: never the hook, never once the checks
    stopped, never on a shot under config.IMAGE_GEN_MIN_SHOT_SECONDS, never next to another illustrated beat,
    within the cap on illustrated beats (Reels/Shorts MAX_GAP_IMAGES_PER_RUN and IMAGE_GEN_MAX_RUNTIME_SHARE of
    the runtime; long-form IMAGE_GEN_MAX_LONGFORM), protected lines served first (their slots are held back)."""
    if not ctx.get("enabled"):
        return "off"
    if k <= 0:
        return "never on the hook"
    if stopped:
        return f"the checks stopped ({stopped})"
    dur = durations[k] if k < len(durations) else 0.0
    if dur < float(getattr(config, "IMAGE_GEN_MIN_SHOT_SECONDS", 1.5)):
        return f"the shot is {dur:.1f}s, too short for an illustration"
    if (k > 0 and is_illustration(out[k - 1])) or (k + 1 < len(out) and is_illustration(out[k + 1])):
        return "the next or previous beat is already illustrated"
    used = [j for j, p in enumerate(out) if is_illustration(p) and j != k]
    protected = ctx.get("protected") or []
    pending = sum(1 for j in range(k + 1, len(out)) if j < len(protected) and protected[j] and not is_illustration(out[j]))
    mine = k < len(protected) and protected[k]
    if len(used) + 1 + (0 if mine else pending) > int(ctx.get("cap", 0)):
        return "the cap on illustrated beats is reached" + ("" if mine or not pending else " (held for protected lines)")
    if not ctx.get("long_form") and ctx.get("total"):
        share = (sum(durations[j] for j in used if j < len(durations)) + dur) / ctx["total"]
        if share > float(getattr(config, "IMAGE_GEN_MAX_RUNTIME_SHARE", 0.15)) + 1e-9:
            return f"illustrations would hold {share:.0%} of the runtime"
    return ""


def _illustrate(k: int, line: str, out: list[Path], durations: list[float], report: dict[str, Any],
                ctx: dict[str, Any], pick: Path, entry: dict[str, Any], visual_of: list[str | None], tiered) -> bool:
    """Fills beat k with a labelled illustration when allowed (illustration_allowed) and the fact sheet gives the
    line's subject physical descriptors (image_gen.spec_from_facts); True when filled. The beat is recorded as
    unshown (fallback "generated_art") and in report["generated"], never as judged right for its line."""
    from .picture_coverage import ABSTRACT, RECONSTRUCTION
    if visual_of[k] == ABSTRACT:
        return False
    why = illustration_allowed(k, out, durations, ctx, report.get("stopped") or "")
    if why:
        if why != "off":
            report.setdefault("illustration_skipped", []).append({"beat": k + 1, "why": why})
        return False
    from . import image_gen
    if "sheet" not in ctx:   # read once, and only when a beat may take an illustration
        ctx["sheet"] = _fact_sheet_for(ctx.get("topic"), ctx.get("payload") or {})
    spec, why = image_gen.spec_from_facts(line, ctx.get("topic"), ctx.get("sheet"), ctx.get("payload"))
    if spec is None:
        report.setdefault("illustration_skipped", []).append({"beat": k + 1, "why": why})
        log.info("Beat %d: no illustration (%s).", k + 1, why)
        return False
    placed = ctx.get("placed") or []
    verdict = placed[k] if k < len(placed) else None   # the beat's own sentence by word position, or None
    if image_gen.is_reconstruction_line(line, verdict):
        # the placed verdict and its own sentence go into the spec (the gate and the nothing-added rule)
        from .reconstruction import bind
        spec.update(bind(verdict))
    others = [Path(p) for p in list(out) + list(ctx.get("pool") or [])
              if not is_video(Path(p)) and Path(p).is_file() and not is_illustration(Path(p)) and Path(p) != Path(pick)][:40]
    others += [Path(p) for p in out if is_illustration(Path(p)) and Path(p).is_file()]
    # Reliable depiction (operator, 2026-11-02): a named subject is drawn only from an openly licensed reference
    # image of that very thing (image_gen.find_references); illustrate_beat requests nothing without one, and the
    # beat falls to the next tier with the reason recorded. A kind of thing is drawn from its descriptors alone.
    from .picture_coverage import NAMED_SUBJECT
    refs: list[dict[str, Any]] = []
    why_none, reason = "", ""
    if visual_of[k] == NAMED_SUBJECT:
        known = (ctx.get("references") or {}).get(k)   # what the reference step (_show_reference) found and judged
        if known is not None:
            refs, why_none, unfit = list(known["refs"]), known["why"], list(known["unfit"])
        else:
            refs, why_none = image_gen.find_references(line, ctx.get("topic"), _reference_photos(ctx.get("pool") or []),
                                                       ctx["work_dir"])
            unfit = []
        if not refs:
            log.info("Beat %d: %s.", k + 1, why_none)
        # Why a named subject may be drawn at all: a reconstruction, or every reference unfit for the screen.
        reason = image_gen.illustration_reason(line, unfit, len(refs), verdict=verdict)
    art, info = image_gen.illustrate_beat(line, spec, ctx["work_dir"], aspect=ctx.get("aspect", "9:16"),
                                          budget=ctx.get("budget"), others=others, references=refs,
                                          visual=visual_of[k], reason=reason)
    if art is None:
        why = info.get("reason") or "rejected"
        if visual_of[k] == NAMED_SUBJECT and not refs:
            why = f"{why} ({why_none})"
        report.setdefault("illustration_skipped", []).append({"beat": k + 1, "why": why,
                                                              "calls": info.get("calls", 0)})
        log.info("Beat %d: no illustration passed (%s).", k + 1, why)
        return False
    out[k] = art
    entry["fallback"], entry["filled_by"] = "generated_art", art.name
    used_refs = [r for r in info.get("references") or refs if isinstance(r, dict)]
    report.setdefault("generated", []).append({"beat": k + 1, "from": Path(pick).name, "to": art.name, "line": line,
                                               "model": info.get("model"), "descriptors": spec.get("required"),
                                               "protected": k < len(ctx.get("protected") or []) and ctx["protected"][k],
                                               "path": str(art), "visual": visual_of[k], "why_illustrated": reason,
                                               "reconstruction_verdict": spec.get("reconstruction_verdict"),
                                               "reconstruction_sentence": spec.get("reconstruction_sentence"),
                                               "references": [{key: r.get(key) for key in
                                                               ("path", "url", "title", "licence", "source")}
                                                              for r in used_refs]})
    tiered(k, RECONSTRUCTION, art)
    report["unshown"].append(entry)   # an illustration is honest cover, never a photo of the line
    log.info("Beat %d: labelled illustration %s (no photo shows the line).", k + 1, art.name)
    return True


def _show_reference(k: int, line: str, out: list[Path], pool: list[Path], topic: dict[str, Any] | None,
                    ctx: dict[str, Any], report: dict[str, Any], verdict, in_use: set, work_dir: Path) -> Path | None:
    """A reference image of the named subject (image_gen.find_references) fit to show under beat k's line, or
    None. Fit to show: its short side at least image_gen.SHOW_MIN_SIDE, the picture-line check says it shows what
    the line says, and a look sees no burned-in text, watermark or intruding object. A check that cannot run fails
    closed. What was found and why each reference was not shown (its kind: "screen", "line" or "unknown") is kept
    in ctx["references"][k] for the illustration step; a shown museum reference's credit goes to
    report["reference_credits"]."""
    from . import beat_images, image_gen
    refs, why = image_gen.find_references(line, topic, _reference_photos(pool), work_dir)
    unfit: list[str] = []
    notes: list[str] = []
    for ref in refs:
        path = Path(str(ref["path"]))
        if picture_id(path) in in_use:
            unfit.append("unknown")   # shown elsewhere already: displayable, not unfit; never redrawn for that
            notes.append(f"{path.name}: already on screen")
            continue
        small = image_gen.screen_unfit(path)
        if small:
            unfit.append("screen")
            notes.append(f"{path.name}: {small}")
            continue
        v = verdict(path, line)
        if v is None:
            unfit.append("unknown")
            notes.append(f"{path.name}: the picture check could not run")
            if report["stopped"]:
                break
            continue
        if v.get("screen_blocked"):
            unfit.append("screen")
            notes.append(f"{path.name}: text or a watermark burned in")
            continue
        if not v["fits"]:
            unfit.append("line")
            notes.append(f"{path.name}: does not show what the line says ({clip(v.get('reason', ''), 80)})")
            continue
        try:
            look = beat_images.picture_look(path, str(ref.get("title") or line))
        except (OSError, ValueError):
            look = {"checked": False}
        if not look.get("checked"):
            unfit.append("unknown")
            notes.append(f"{path.name}: the text and watermark look could not run")
            continue
        if look.get("burned_in_text") or look.get("edge_object"):
            unfit.append("screen")
            notes.append(f"{path.name}: " + ("text or a watermark burned in" if look.get("burned_in_text")
                                             else "cluttered by an intruding object"))
            continue
        if ref.get("source") != "topic_photo":
            report.setdefault("reference_credits", []).append(image_gen.reference_credit(ref))
        ctx.setdefault("references", {})[k] = {"refs": refs, "why": why, "unfit": unfit, "notes": notes, "shown": str(path)}
        return path
    ctx.setdefault("references", {})[k] = {"refs": refs, "why": why, "unfit": unfit, "notes": notes}
    if refs:
        report.setdefault("references_not_shown", []).append({"beat": k + 1, "why": notes})
    return None


def _reference_photos(pool: list[Path]) -> list[dict[str, Any]]:
    """The topic's approved photos (Topic or Kept by their own credits.json record, never a context shot, one
    found for a single line, or one never looked at) as reference candidates for image_gen.find_references, with
    their title, licence and source. Derived copies (crops, upscales) are read back to their original record."""
    from .image_review import tier
    out: list[dict[str, Any]] = []
    seen: set = set()
    for p in pool:
        p = Path(p)
        if is_video(p) or not p.is_file() or is_illustration(p) or _is_graphic(p):
            continue
        entry = _photo_entry(p)
        if not entry or tier(entry) not in ("topic", "kept"):
            continue
        pid = picture_id(p)
        if pid in seen:
            continue
        seen.add(pid)
        out.append({"path": str(p), "title": str(entry.get("title") or ""), "description": str(entry.get("description") or ""),
                    "license": str(entry.get("license") or ""), "license_url": str(entry.get("license_url") or ""),
                    "source_url": str(entry.get("source_url") or ""), "artist": str(entry.get("artist") or "")})
    return out


DETAIL_TRIES = 4   # strong photos tried for a detail crop per beat (each is a local crop, no call)
DETAIL_LOOKS = 3   # looks at detail crops per beat (rc92): one light picture-line call each, within the run's budget
#                    and picture_coverage.CROP_LOOKS_PER_RUN


def _crop_box(p: Path) -> tuple | None:
    """The region a detail crop was cut from (its lineage record's box), None for any other picture."""
    from . import picture_coverage as pc
    from .lineage import sidecar
    if not pc.is_detail_crop(Path(p)):
        return None
    try:
        box = json.loads(sidecar(Path(p)).read_text(encoding="utf-8")).get("settings", {}).get("box")
    except (OSError, ValueError, AttributeError):
        return None
    return tuple(float(x) for x in box) if isinstance(box, list) and len(box) == 4 else None


def _crop_summary(report: dict[str, Any], out: list[Path], work_dir: Path | None) -> dict[str, Any]:
    """The run's record of the crop tier's looks (rc92): new looks, the answers (yes, no, no answer, cap spent), the
    run's cap used (located-crop calls included) and, per beat a crop filled, the crop used and whether a look passed
    it (False: no look was possible; a refused crop is never used)."""
    from . import picture_coverage as pc
    rows = report.get("crop_check") or []
    count = {a: sum(r["answer"] == a for r in rows) for a in ("yes", "no", "no answer", "cap spent")}
    beats = []
    for t in report["tiers"]:
        if t.get("tier") != pc.DETAIL_CROP:
            continue
        mine = [r for r in rows if r["beat"] == t["beat"]]
        used = Path(out[t["beat"] - 1]).name if t["beat"] - 1 < len(out) else t.get("to")
        beats.append({"beat": t["beat"], "crop": used, "looked": len(mine),
                      "passed": bool(mine and mine[-1]["answer"] == "yes" and mine[-1]["crop"] == used)})
    return {"new_looks": int(report.get("crop_looks") or 0), **count,
            "cap_used": pc._crop_looks(Path(work_dir)) if work_dir is not None else 0,
            "cap": pc.CROP_LOOKS_PER_RUN, "beats": beats}


def _place_kept(kept: dict[str, dict[str, Any]], beats: list[dict[str, Any]], out: list[Path], pool: list[Path],
                reserve: list[Path] | None, durations: list[float],
                crop_regions: dict[str, list], locked: set[int] | None = None) -> dict[int, tuple[str, Path]]:
    """Places the pictures the last repair round passed (picture_coverage.kept_fallbacks: a same-kind photo or a
    detail crop) on the beats saying their very lines, in `out`, and reserves a crop's region; {beat index: (tier,
    the plan's own pick)}. A picture is kept only while its photograph is still offered (`pool` or `reserve`), no
    other beat shows it and, beside its own photograph, the hold stays within the Reel's limit (_crop_hold_ok);
    otherwise the beat is filled as usual."""
    from . import picture_coverage as pc
    offered = {picture_id(Path(p)) for p in list(pool) + list(reserve or [])}
    placed: dict[int, tuple[str, Path]] = {}
    for k in range(1, min(len(out), len(beats))):
        if locked and k in locked:
            continue
        keep = kept.get(pc.line_key(beats[k].get("text"))) if kept else None
        if not keep:
            continue
        p = Path(keep["picture"])
        if is_video(p) or not p.is_file() or picture_id(p) not in offered:
            continue
        if any(picture_id(Path(q)) == picture_id(p) for j, q in enumerate(out) if j != k):
            continue
        trial = list(out)
        trial[k] = p
        if not _crop_hold_ok(trial, durations, k, p):
            continue
        box = _crop_box(p)
        if keep["tier"] == pc.DETAIL_CROP and (box is None or not _crop_allowed(crop_regions, p)):
            continue
        placed[k] = (str(keep["tier"]), Path(out[k]))
        out[k] = p
        if box is not None:
            crop_regions.setdefault(picture_id(p), []).append(box)
    return placed


def _lower_rung(k: int, line: str, out: list[Path], pool: list[Path], durations: list[float],
                crop_regions: dict[str, list], work_dir: Path | None, named: bool, skip: set,
                beat: dict[str, Any] | None = None, allowed=None) -> bool:
    """Whether a tier other than the failed ones (`skip`) could fill beat k (0-based) now, judged with no call:
    archive film or the map (_cascade_fill), or, for a line that names no particular thing, one of our graphics
    within the caps that its beat carries (graphic_match.carries, where the graphics lane has it). A demotion applies
    only then (rc92 review 3)."""
    from . import picture_coverage as pc
    trial_regions = {k2: list(v) for k2, v in crop_regions.items()}
    lower = tuple(t for t in (pc.ARCHIVE_FILM, pc.MAP) if t not in skip)
    if lower and _cascade_fill(k, line, list(out), pool, durations, trial_regions, work_dir, "",
                               only=lower, beat=beat, allowed=allowed) is not None:
        return True
    if named or pc.GRAPHIC in skip:
        return False
    in_use = {picture_id(p) for p in out}
    carries = getattr(graphic_match, "carries", None)
    for g in pool:
        if (_is_graphic(Path(g)) and Path(g).stem.startswith("graphic_") and picture_id(Path(g)) not in in_use
                and (allowed is None or allowed(Path(g)))
                and graphic_match.judgeable(Path(g)) and (carries is None or carries(Path(g), beat or {}))):
            trial = list(out)
            trial[k] = Path(g)
            if _graphics_count(trial) <= MAX_GRAPHICS and _graphics_share(trial, durations) <= GRAPHICS_MAX_SHARE:
                return True
    return False


def _approved_strong(p: Path) -> bool:
    """One of the topic's strongest approved photos: a Topic or Kept photo by its own credit record (a photo with no
    record is not "approved" for a punch-in), with no intrusion the screen could not crop away."""
    from .beat_images import intrusion_noted
    from .image_review import tier
    entry = _photo_entry(p)
    return bool(entry) and tier(entry) in ("topic", "kept") and not intrusion_noted(p)


def _clip_words(p: Path) -> set:
    """What a footage clip's record says it shows, as words (its title, description and place)."""
    try:
        meta = json.loads(Path(p).with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    meta = meta if isinstance(meta, dict) else {}
    return graphic_match.tokens(" ".join(str(meta.get(k) or "") for k in ("title", "description", "place", "query")))


LOCATE_TRIES = 2   # approved photos the named feature is looked for in, per beat (two vision calls each)
# A line naming a made mark (rc92 A): a crop located on the mark first, then the cascade as for its own class.
MARKED_TIERS = ("located_crop", "detail_crop", "archive_film", "map")


def _subject_terms(line: str, topic: dict[str, Any] | None) -> list[str]:
    from .image_gen import subject_terms
    return subject_terms(line, topic)


def _crop_allowed(crop_regions: dict[str, list], photo: Path) -> bool:
    """A Reel takes at most DETAIL_CROPS_PER_PHOTO crops of one photograph (its plan gate, reel_photo_coverage)."""
    if config.VIDEO_WIDTH >= config.VIDEO_HEIGHT:
        return True
    return len(crop_regions.get(picture_id(photo), [])) < DETAIL_CROPS_PER_PHOTO


def _shown_of(photo: Path, k: int, out: list[Path], beats: list[dict[str, Any]], title: str, work_dir: Path | None,
              held: Any = ()) -> list[tuple[float, ...]]:
    """What the photograph of `photo` itself shows on the other beats than k (0-based), as fractions of the original
    (parallax.shown_windows): a crop of it must not look like that (rc97 review: beats 8 and 10 were one picture).
    `held`: the beats (0-based) held over another line too."""
    from .parallax import available, shown_windows
    from .photo_focus import in_original
    if not available():
        return []
    source, found = picture_id(photo), []
    for j, p in enumerate(out):
        if j == k or _shot_kind(Path(p)) != "photo" or picture_id(Path(p)) != source:
            continue
        line = str(beats[j].get("text") or "") if j < len(beats) else ""
        strip = Path(work_dir or Path(p).parent) / "parallax" / f"scene_{j + 1:02d}.choices.jpg"
        found += in_original(Path(p), shown_windows(Path(p), line, title, strip, held=j in held))
    return found


def crop_repeats(beats: list[dict[str, Any]], scenes: list[Path], title: str, work_dir: Path | None = None,
                 held: Any = ()) -> list[dict[str, Any]]:
    """The detail crops that look like their own photograph on another beat, for the plan gate (reel_photo_coverage):
    [{"beat", "first": the photograph's beat, "overlap"}] over picture_coverage.DETAIL_MAX_IOU. Asked once more on the
    final plan: the assignment, a hold or a repair may have brought the photograph after the crop was cut."""
    from . import picture_coverage as pc
    if config.VIDEO_WIDTH >= config.VIDEO_HEIGHT:
        return []
    kinds = [_shot_kind(Path(p)) for p in scenes]
    rows = []
    for k, (p, kind) in enumerate(zip(scenes, kinds, strict=True)):
        if kind != "detail":
            continue
        source = picture_id(Path(p))
        photos = [j for j, q in enumerate(scenes) if kinds[j] == "photo" and picture_id(Path(q)) == source]
        if not photos:
            continue
        from . import foreground
        first = photos[0]
        if foreground.prepared(p) or any(foreground.prepared(scenes[j]) for j in photos):
            over, first = max((pc.final_overlap(scenes, beats, j, k, title, work_dir, held), j) for j in photos)
        else:
            try:
                taken = _shown_of(Path(p), k, [Path(q) for q in scenes], beats, title, work_dir, held)
                over = pc.overlap(Path(p), str(beats[k].get("text") or ""), title, taken)
            except (OSError, ValueError) as e:
                log.info("Beat %d: its crop could not be compared with its photo (%s).", k + 1, e)
                continue
        if over > pc.DETAIL_MAX_IOU + 1e-6:
            rows.append({"beat": k + 1, "first": first + 1, "overlap": round(over, 2)})
    return rows


def _discard(crop: Path) -> None:
    from .picture_coverage import discard_crop
    discard_crop(crop)


def _crop_hold_ok(out: list[Path], durations: list[float], k: int, photo: Path) -> bool:
    """Whether a crop of `photo` on beat k (0-based) keeps that photograph within config.REEL_PHOTO_HOLD_MAX on
    screen: the gate (reel_photo_coverage) joins a photo and its crops on consecutive beats into one hold, so a crop
    beside its own photograph (beat k-1 or k+1, the photo itself or another crop of it) is planned only while the
    joined hold stays within the limit (QF-58b: a beat-2 crop of the opening photo made a 9 s hold)."""
    if config.VIDEO_WIDTH >= config.VIDEO_HEIGHT:
        return True
    source = picture_id(photo)

    def seconds(i: int) -> float:
        return float(durations[i]) if i < len(durations) else MAX_BEAT

    total, lo, hi = seconds(k), k - 1, k + 1
    while lo >= 0 and _shot_key(Path(out[lo])) == source:
        total, lo = total + seconds(lo), lo - 1
    while hi < len(out) and _shot_key(Path(out[hi])) == source:
        total, hi = total + seconds(hi), hi + 1
    return (lo == k - 1 and hi == k + 1) or total <= config.REEL_PHOTO_HOLD_MAX + 1e-6


def _cascade_fill(k: int, line: str, out: list[Path], pool: list[Path], durations: list[float],
                  crop_regions: dict[str, list], work_dir: Path | None, stopped: str,
                  only: tuple[str, ...] | None = None, subject: str = "", look=None,
                  skip: set | None = None, beat: dict[str, Any] | None = None,
                  marked: bool = False, allowed=None, failed: Any = (),
                  proven: bool = False, taken=None, title: str = "", grades: dict[str, str] | None = None,
                  dull: bool | None = None
                  ) -> tuple[str, Path] | None:
    """The cascade's middle tiers for beat k (0-based) whose line no photo shows (src/picture_coverage.py), in
    order: a detail crop of one of the topic's strongest approved photos on a region not yet shown (unused photos
    first; in a Reel never past the hold limit beside its own photograph, _crop_hold_ok), archive film whose record
    names what the line names (within FOOTAGE_MAX_SHARE), the locator map when the line names its place (within the
    graphics caps). `only`: just these tiers; "located_crop" (a named subject's): a crop around the named feature
    `subject`, located and confirmed by two vision checks (picture_coverage.located_crop), never once the checks
    stopped. `skip`: tiers this line may not be filled from (picture_coverage.repair_round's demotions). `beat`: the
    beat itself (its word times), for the graphics lane's checks of what it carries. `marked`: `subject` is a made
    mark the plan found in an abstract line (rc92 A); only then do the located calls count in the run's crop cap.

    A detail crop is ranked by `look(crop)` (rc92: _crop_looks_for, picture_coverage.crop_look: is it a recognisable
    part of the topic, not a scan's margin, a colour chart, bare ground, plants or an obstruction): the first that
    passes is used. Colossi of Memnon was planned a colour chart, then empty ground, unseen. A crop the look refused
    is never used (rc93: a dev run of 2026-12-25 showed one, a street crowd, because nothing else passed), and its
    photograph is not tried again in the run (picture_coverage.crop_sources). When none passes, the first by detail
    that could NOT be looked at (none given, the checks stopped, the cap spent, the model down) is used, so no plan
    fails for want of a look; with `proven` (the last repair round) not even that one: only a crop its look passed,
    the photographs whose crop passed before (a known answer costs nothing) first. At most DETAIL_LOOKS new looks a
    beat; a crop not used is removed. `failed`: photographs the video check flagged, never cut again. `allowed(p)`:
    whether a film clip or the map may fill a beat (fit_to_lines). `taken(p)`: what the photograph shows itself on
    another beat (_shown_of), which its crop must not look like; `title`: the topic's. `grades`: told, by path, of a
    detail that is less than good: ALLOWED or DULL by its look, or "unseen" where nobody could. `dull`: whether one
    with nothing clear to see may fill the beat where no other detail does (by default: picture_coverage.DULL_DETAILS).
    (tier, asset) or None; no model call but the crops' looks."""
    from . import picture_coverage as pc
    from .footage import clip_record, placement_problem
    in_use = {picture_id(p) for p in out}

    def own_view(src: Path) -> list[tuple[float, ...]]:
        from .photo_focus import from_original
        return from_original(src, taken(src)) if taken is not None and picture_id(src) in in_use else []
    tiers = set(only) if only is not None else {pc.DETAIL_CROP, pc.ARCHIVE_FILM, pc.MAP}
    if pc.DETAIL_CROP in (skip or ()):
        tiers -= {pc.DETAIL_CROP, "located_crop"}
    tiers -= set(skip or ())
    if work_dir is not None and "located_crop" in tiers and subject and not stopped:
        strong = [Path(p) for p in pool if not is_video(Path(p)) and Path(p).is_file()
                  and not pc.is_detail_crop(Path(p)) and picture_id(Path(p)) not in failed
                  and _approved_strong(Path(p))
                  and _crop_allowed(crop_regions, Path(p)) and _crop_hold_ok(out, durations, k, Path(p))]
        strong.sort(key=lambda p: (picture_id(p) in in_use, len(crop_regions.get(picture_id(p), []))))
        aspect = config.VIDEO_WIDTH / config.VIDEO_HEIGHT

        def counted(check):   # a made mark's two located calls count in the run's crop-look cap (rc92 review 5)
            def call(*a, **kw):
                pc.count_crop_look(Path(work_dir))
                return check(*a, **kw)
            return call
        checks = {"locate": counted(pc.locate_feature), "confirm": counted(pc.crop_shows)} if marked else {}
        for src in strong[:LOCATE_TRIES]:
            if marked and not pc.crop_looks_left(Path(work_dir), 2):
                break
            pid = picture_id(src)
            got = pc.located_crop(src, Path(work_dir), crop_regions.get(pid, []), aspect, subject, line,
                                  min_width=int(getattr(config, "DETAIL_CROP_MIN_WIDTH", 600)), title=title,
                                  taken=own_view(src), **checks)
            if got is not None:
                crop_regions.setdefault(pid, []).append(got[1])
                return pc.DETAIL_CROP, got[0]
    if work_dir is not None and pc.DETAIL_CROP in tiers:
        strong = [Path(p) for p in pool if not is_video(Path(p)) and Path(p).is_file()
                  and not pc.is_detail_crop(Path(p)) and picture_id(Path(p)) not in failed
                  and _approved_strong(Path(p))
                  and _crop_allowed(crop_regions, Path(p)) and _crop_hold_ok(out, durations, k, Path(p))]
        strong.sort(key=lambda p: (picture_id(p) in in_use, len(crop_regions.get(picture_id(p), []))))
        aspect = config.VIDEO_WIDTH / config.VIDEO_HEIGHT
        passed = pc.crop_sources(work_dir, "passed")
        refused = pc.refused_sources(work_dir)
        strong = [p for p in strong if picture_id(p) not in refused]
        if proven:
            strong.sort(key=lambda p: picture_id(p) not in passed)
        dim = pc.crop_sources(work_dir, pc.DULL)
        strong.sort(key=lambda p: picture_id(p) in dim)
        faint = None   # the first that is the topic and shows little
        grade, unseen, chosen = "", None, None   # the first crop nobody could look at, and the first the look passes
        new_looks = 0
        for src in strong[:DETAIL_TRIES]:
            pid = picture_id(src)
            got = pc.detail_crop(src, Path(work_dir), crop_regions.get(pid, []), aspect,
                                 min_width=int(getattr(config, "DETAIL_CROP_MIN_WIDTH", 600)), line=line, title=title,
                                 taken=own_view(src))
            if got is None:
                continue
            seen = look(got[0]) if look is not None else None
            if seen is None or seen.get("failed"):   # no look: none given, only known answers, the cap, the model down
                if unseen is None and not proven:
                    unseen = (pid, got)
                else:
                    pc.discard_crop(got[0])
                if look is None or seen is not None:
                    break
                continue
            new_looks += not seen.get("cached")
            pc.note_crop_answer(Path(work_dir), pid, bool(seen.get("fits"))) if (
                seen.get("fits") or not seen.get("topic")) else None   # a no for one line is none for the photograph
            if seen.get("fits"):
                chosen, grade = (pid, got), str(seen.get("grade") or "")
                break
            log.info("Beat %d: detail crop of %s is not a clear part of the topic (%s).", k + 1, src.name,
                     seen.get("reason"))
            if seen.get("grade") == pc.DULL:
                pc.note_dull(Path(work_dir), pid)
            if seen.get("grade") == pc.DULL and faint is None and (pc.DULL_DETAILS == "note" if dull is None else dull):
                faint = (pid, got)
            else:
                pc.discard_crop(got[0])
            if new_looks >= DETAIL_LOOKS:
                break
        pick = chosen or faint or unseen
        for other in (faint, unseen):
            if other is not None and pick is not other:
                pc.discard_crop(other[1][0])
        if pick is not None:
            if grades is not None and (
                    less := "unseen" if pick is unseen else pc.DULL if pick is faint else
                    grade if grade == pc.ALLOWED else ""):
                grades[str(pick[1][0])] = less
            crop_regions.setdefault(pick[0], []).append(pick[1][1])
            return pc.DETAIL_CROP, pick[1][0]
    words = subject_words(line) if pc.ARCHIVE_FILM in tiers else set()
    if words:
        for clip in pool:
            c = Path(clip)
            if not (c.stem.startswith("footage_") and is_video(c)) or picture_id(c) in in_use or (
                    allowed is not None and not allowed(c)):
                continue
            if not words & _clip_words(c) or placement_problem(
                    clip_record(c), line, float(durations[k]) if k < len(durations) else MAX_BEAT):
                continue
            trial = list(out)
            trial[k] = c
            if _footage_share(trial, durations) <= FOOTAGE_MAX_SHARE:
                return pc.ARCHIVE_FILM, c
    for g in (pool if pc.MAP in tiers else []):
        gp = Path(g)
        if not _is_map(gp) or picture_id(gp) in in_use or (allowed is not None and not allowed(gp)):
            continue
        if not graphic_match.on_beat(gp, beat or {"text": line}):
            continue
        trial = list(out)
        trial[k] = gp
        if _graphics_count(trial) <= MAX_GRAPHICS and _graphics_share(trial, durations) <= GRAPHICS_MAX_SHARE:
            return pc.MAP, gp
    return None


def _digest(p: Path) -> str:
    from .credits import sha256_file
    return sha256_file(p)


# A related shot (operator, 2026-10-29: "never an unrelated photo"): when no photo shows a line, one whose recorded
# descriptions name what the line names is the next best, judged from what is already known about each photo. The
# words compared are the line's own (lightly singularized), less those that name nothing to see.
_RELATED_STOP = graphic_match.STOPWORDS | {
    "also", "always", "among", "another", "away", "back", "began", "came", "come", "does", "done", "even", "ever",
    "find", "first", "found", "full", "gave", "give", "going", "gone", "half", "held", "itself", "keep", "kept", "known",
    "last", "later", "long", "made", "make", "might", "must", "never", "next", "once", "onto", "own", "people",
    "perhaps", "seen", "shall", "should", "show", "shown", "shows", "since", "something", "still", "take", "taken",
    "tell", "than", "thing", "things", "today", "told", "took", "toward", "towards", "upon", "used", "using", "want",
    "well", "whole", "will", "within", "without", "work", "world", "yet", "hundred", "thousand", "million", "thousands",
    "hundreds", "millions", "century", "centuries", "photo", "photograph", "picture", "image", "shot", "view", "close",
    "individual", "entire", "single", "several", "certain", "great", "small", "large", "huge", "tiny", "real",
    "true", "whose", "they're", "there's", "it's", "people's"}


def subject_words(text: str) -> set:
    """What a line names to see, as words: its own words of four letters or more, lightly singularized, less the
    ones that name nothing in particular (graphic_match.STOPWORDS and _RELATED_STOP); no numbers."""
    return {t for t in graphic_match.tokens(text) if len(t) > 3 and t[0].isalpha() and t not in _RELATED_STOP}


def _known_text(p: Path, cache: Optional[Dict[str, Any]] = None) -> str:
    """Everything already recorded about what a photo shows: its archive caption, what the photo review saw, what the
    look that kept it saw (a photo found for a line), and the reasons of the looks that judged it right for a line
    (beat_images' fit cache, by file name). No call."""
    entry = _photo_entry(p) or {}
    parts = [_photo_caption(p), str((entry.get("vision_review") or {}).get("reason") or ""), str(entry.get("looked") or "")]
    names = set(photo_names(p))   # a crop saved as PNG keeps its original's fit reasons (QF-13)
    for hit in (cache or {}).values():
        if isinstance(hit, dict) and hit.get("fits") and hit.get("file") in names:
            parts.append(str(hit.get("reason") or ""))
    return " ".join(x for x in parts if x)


def _judged_wrong(p: Path, line: str, cache: Optional[Dict[str, Any]], subject: str,
                  folder: Path | None = None, context: str | None = None) -> bool:
    """Whether a cached look already found this photo wrong for this very line."""
    from .picture_checks import known
    try:
        hit = known(cache or {}, p, line, subject, folder, _digest(p), context)
    except OSError:
        return False
    return isinstance(hit, dict) and hit.get("fits") is False


def related_shot(line: str, candidates: List[Path], cache: Optional[Dict[str, Any]] = None,
                 subject: str = "", folder: Path | None = None, context: str | None = None) -> Optional[Path]:
    """The candidate still whose recorded descriptions name the most of what `line` names (subject_words), at least
    one word; a photo a cached look found wrong for this line is never one. None when none names anything the line
    does. Ties keep the candidates' order (the planner's pool order: the topic's own photos first)."""
    words = subject_words(line)
    if not words:
        return None
    best, score = None, 0
    for cand in candidates:
        if is_video(Path(cand)):
            continue
        named = len(words & graphic_match.tokens(_known_text(Path(cand), cache)))
        if named > score and not _judged_wrong(Path(cand), line, cache, subject, folder, context):
            best, score = Path(cand), named
    return best


def related_before(k: int, out: List[Path], fits_at: Dict[int, bool], report: Dict[str, Any]) -> bool:
    """Whether the picture before beat k (0-based) is a related one to hold on: the opening shot (the topic's
    strongest picture), one judged right for its own line, or one chosen as related or held on for a related one."""
    if k - 1 == 0 or fits_at.get(k - 1):
        return True
    return any(r.get("beat") == k and Path(str(r.get("to"))).name == Path(out[k - 1]).name
               for r in (report.get("related") or []) + (report.get("held") or []))


def _held_run(out: List[Path], durations: List[float], k: int) -> float:
    """Seconds the picture before beat k (0-based) would stay on screen if beat k held it too."""
    total = durations[k] if k < len(durations) else MAX_BEAT
    j = k - 1
    while j >= 0 and picture_id(out[j]) == picture_id(out[k - 1]):
        total += durations[j] if j < len(durations) else MAX_BEAT
        j -= 1
    return total


NO_PICTURE_ISSUE = "no picture shows: "
STAND_IN_NOTE = "general view in place of a matching photo"   # a declared stand-in (_stand_in), on the card


def no_picture_issues(fit: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The review card's issue rows (info: shown, never a block) for the lines no picture shows, one per line, as
    "no picture shows: <line>" (operator, 2026-10-29), from the fit check's report (payload["picture_fit"])."""
    rows, seen = [], set()
    for u in (fit or {}).get("unshown") or []:
        line = " ".join(str(u.get("line") or "").split())
        if not line or line in seen:
            continue
        seen.add(line)
        how = {"held": "the previous related shot is held", "held_over": "the previous related shot is held",
               "graphic": "one of our graphics is shown", "related": "a related photo of what it names is shown",
               "detail_crop": "a detail of one of the topic's photos is shown", "archive_film": "a film clip is shown",
               "map": "the locator map is shown", "generated_art": "a labelled reconstruction is shown",
               "stand_in": STAND_IN_NOTE, "shared": "the shots before and after it are held over it"}.get(
            u.get("fallback"), "its planned photo stayed")
        rows.append({"type": "picture_line", "card": "Pictures", "severity": "info", "beat": u.get("beat"),
                     "line": line, "issue": f"{NO_PICTURE_ISSUE}{line} (beat {u.get('beat', '?')}: {how})"})
    return rows


def clip(text: str, n: int = 90) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def fit_note(report: Dict[str, Any]) -> str:
    """The review card's line for the beats no picture shows ("" when every judged beat has one)."""
    unshown = (report or {}).get("unshown") or []
    if not unshown:
        return ""
    said = []
    for u in unshown[:FIT_NOTE_MAX_BEATS]:
        if u.get("fallback") == "stand_in":   # declared: never said as if it showed the line
            said.append(f"beat {u['beat']}: {STAND_IN_NOTE} for “{clip(u.get('line', ''), 70)}” "
                        f"({u.get('filled_by', 'a photo')})")
            continue
        how = {"held": "the previous shot is repeated, reframed", "held_over": "the previous shot is held over it",
               "shared": "the shots before and after it are held over it",
               "graphic": "one of our graphics is shown instead",
               "related": f"a related photo of what it names is shown instead ({u.get('related', 'a photo')})",
               "detail_crop": f"a detail of one of the topic's photos is shown instead ({u.get('filled_by', 'a crop')})",
               "archive_film": f"a film clip is shown instead ({u.get('filled_by', 'a clip')})",
               "map": "the locator map is shown instead",
               "generated_art": "a labelled illustration is shown instead"}.get(
            u.get("fallback"), f"its planned photo stays: {u.get('picture', 'its photo')}")
        if u.get("dull") and u.get("fallback") == "detail_crop":
            how += "; it shows little, look at it"
        said.append(f"beat {u['beat']}: “{clip(u.get('line', ''), 70)}”: no licensed photo shows it ({how})")
    more = len(unshown) - FIT_NOTE_MAX_BEATS
    return (f"{FIT_NOTE_LABEL}: " + "; ".join(said) + (f"; and {more} more" if more > 0 else "")
            + ". Reword or drop the line(s) in a new version, or add a photo that shows it.")


def fit_findings(report: Dict[str, Any]) -> List[str]:
    """One finding text per beat no picture shows, for improve.note (class video.picture_relevance)."""
    def how(u):
        if u.get("fallback") in ("held", "held_over"):
            return "previous shot held"
        if u.get("fallback") == "shared":
            return "the shots beside it held"
        if u.get("fallback") == "related":
            return f"related photo {u.get('related', '')} shown"
        if u.get("fallback") == "generated_art":
            return f"labelled illustration {u.get('filled_by', '')} shown"
        if u.get("fallback") == "stand_in":
            return f"{STAND_IN_NOTE}: {u.get('filled_by', '')}"
        return u.get("picture", "") + " kept"
    return [f"beat {u['beat']}: '{clip(u.get('line', ''), 120)}': no licensed photo shows it "
            f"({how(u)}; {clip(u.get('reason', ''), 160)})" for u in (report or {}).get("unshown") or []]


def no_repeats(chosen: List[Path], stills: List[Path], reserve: Optional[List[Path]] = None,
               pinned: Optional[Dict[int, Path]] = None) -> List[Path]:
    """No picture is shown twice while the pool still has unused photos: a repeat reads as padding.
    The swaps above take stills[k % n], which can be a photo already on another beat. Later copies
    get the pool's next unused photo (the pool is ordered best-first), then the `reserve`'s (context shots
    beyond the usual cap: Nazca showed four photos twice while its fifth context photo was never used,
    2026-10-28); with fewer photos than beats, repeats stay (hold_for_short_pool holds them instead). A picture
    is what its lineage starts from (picture_id): a cropped copy and its original are one picture.
    `pinned`: {0-based beat index: Path} beats verified as passing in a previous pass, locked against swapping;
    their pictures count as shown from the start, so a copy on any other beat is the one replaced."""
    pid = _id_memo()
    held = {pid(p) for k, p in (pinned or {}).items() if 0 <= k < len(chosen)}
    placed = {pid(p) for p in chosen} | held
    unused: List[Path] = []
    for s in list(stills) + list(reserve or []):
        if pid(s) not in placed:
            placed.add(pid(s))   # each picture once in the unused list too
            unused.append(s)
    seen = set(held)
    out = []
    for k, p in enumerate(chosen):
        if pinned and k in pinned:
            p = pinned[k]
        elif pid(p) in seen and unused:
            p = unused.pop(0)
        seen.add(pid(p))
        out.append(p)
    if pinned:
        for k, p in pinned.items():
            if 0 <= k < len(out):
                out[k] = p
    return out


def _id_memo():
    """picture_id, looked up once per path within one pass (each lookup reads lineage sidecars)."""
    memo: Dict[str, str] = {}

    def pid(p: Path) -> str:
        key = str(p)
        if key not in memo:
            memo[key] = picture_id(Path(p))
        return memo[key]
    return pid


# ------------------------------------------------------------------ fewer pictures than beats
# Production Nazca, 2026-10-28: six stills for nine photo beats. The planner cycled photos (four shown twice) and
# the fit check's fallback held the previous shot as a second, reframed cut. A picture held over two lines reads
# as one shot; the same picture cut back in later reads as padding. So a repeated picture's beat may join a
# neighbouring photo beat, at the beat boundaries the narration already has (cuts stay on its pauses), never past
# HELD_SHOT_MAX and never into the hook (its motion clip lasts six seconds). A line keeps a picture that was
# judged right for it (fit_to_lines): only a later copy, or a copy whose line no picture was found to show, may be
# joined to a neighbour, and only to one showing the same picture or one judged to show that line too (`check`).
# Otherwise the repeat stays, and the review card says so.
HELD_SHOT_MAX = config.REEL_PHOTO_HOLD_MAX


def _shot_kind(path: Path) -> str | None:
    """"photo", "detail" (a punch-in made by src/picture_coverage.detail_crop) or None (a graphic, a film clip or a
    labelled illustration: not a photo)."""
    path = Path(path)
    from .picture_coverage import generated_detail, is_detail_crop
    if generated_detail(path):
        return "detail"
    if is_video(path) or is_illustration(path) or path.stem.startswith("graphic_"):
        return None
    return "detail" if is_detail_crop(path) else "photo"


def _shot_key(path: Path) -> str | None:
    """The photograph a still shows (a detail crop by its lineage, as picture_id resolves it); None otherwise."""
    return None if _shot_kind(path) is None else picture_id(path)


# Words per narration beat, measured on the 61 real Reels of QF-58's evidence (6,125 words, 635 beats: 9.6); the
# estimate is within two beats of segment_beats on every one of them.
WORDS_PER_BEAT = 9.6


def estimated_photo_beats(narration: str, graphics: bool) -> int:
    """The photo beats a narration will have before its voice exists: its words over WORDS_PER_BEAT, less one beat
    for a graphic when the script asks for one (every real Reel placed at least one, at most MAX_GRAPHICS)."""
    words = len(str(narration or "").split())
    beats = round(words / WORDS_PER_BEAT) if words else 0
    return max(0, beats - (1 if graphics and beats else 0))


GRAPHIC_FIELDS = ("stat_cards", "cross_section", "route", "timeline", "scale_fact", "location")


def script_asks_for_graphics(payload: dict[str, Any]) -> bool:
    """Whether the checked script carries a field one of our graphics is drawn from (src/graphics.make_all; the
    locator map from its location)."""
    return any((payload or {}).get(field) for field in GRAPHIC_FIELDS)


def reel_photo_coverage(scenes: list[Path], durations: list[float],
                        alike: Any = ()) -> dict[str, Any]:
    """The final plan gate, as the operator ruled it (decisions/QF-58-gate.md, Option A), after fitting, holds and
    the caption re-plan and before motion and the render.

    - Every photo beat shows a different photo (distinct == photo_beats): the same photograph on a second beat,
      next to the first or later, found by lineage, by its bytes or as a near duplicate (photo_pool), is a repeat.
      A picture held over two lines is one beat only when the hold joined them (hold_for_short_pool).
    - A Reel of photos only (no graphic, film or illustration) shows at least config.MIN_SCENE_IMAGES distinct
      photos; graphics, film and illustrations take beats of their own.
    - A detail crop (src/picture_coverage.py) counts toward neither side: it is never a distinct photo, so it
      cannot fill the floor or a photo beat; at most one crop of each photograph (DETAIL_CROPS_PER_PHOTO). A crop that
      looks like its own photograph on another beat (`alike`: crop_repeats) is that photo shown again (rc97).
    - A photograph stays on screen at most config.REEL_PHOTO_HOLD_MAX seconds at a time: consecutive beats on one
      photograph, itself or a crop of it, are one hold."""
    import math

    from .photo_pool import duplicate_of, signature
    problems, invalid = [], []
    if len(scenes) != len(durations):
        problems.append("scene and duration counts differ")
    holds: list[dict[str, Any]] = []
    photos: list[tuple[int, str]] = []      # (beat, photograph) of each photo beat
    crops: dict[str, list[int]] = {}        # photograph -> beats of its crops
    previous, other = None, 0
    for index, (scene, duration) in enumerate(zip(scenes, durations)):
        seconds = float(duration) if isinstance(duration, (int, float)) else float("nan")
        if not math.isfinite(seconds) or seconds <= 0:
            invalid.append(index + 1)
            seconds = 0.0
        kind = _shot_kind(Path(scene))
        if kind is None:
            previous, other = None, other + 1
            continue
        source = picture_id(Path(scene))
        if kind == "photo":
            photos.append((index + 1, source))
        else:
            crops.setdefault(source, []).append(index + 1)
        if source == previous:
            holds[-1]["beats"].append(index + 1)
            holds[-1]["seconds"] += seconds
        else:
            holds.append({"beats": [index + 1], "seconds": seconds})
        previous = source
    signatures: dict[str, dict] = {}
    seen, digests, placed, repeats, unreadable = {}, {}, [], [], []
    for beat, source in photos:
        try:
            if source not in signatures:
                signatures[source] = signature(Path(source))
            fingerprint = signatures[source]
        except (OSError, ValueError):
            unreadable.append(beat)
            fingerprint = {}
        digest = fingerprint.get("source_sha256", "")
        first = seen.get(source) or (digests.get(digest) if digest else None) or \
            (duplicate_of(fingerprint, placed) or {}).get("beat")
        if first:
            repeats.append({"beat": beat, "first": first})
            continue
        seen[source] = beat
        if digest:
            digests[digest] = beat
        placed.append({**fingerprint, "beat": beat})
    distinct = len(photos) - len(repeats)
    crop_beats = sum(len(b) for b in crops.values())
    extra_crops = {s: b for s, b in crops.items() if len(b) > DETAIL_CROPS_PER_PHOTO}
    long_holds = [{"beats": h["beats"], "seconds": round(h["seconds"], 2)} for h in holds
                  if h["seconds"] > config.REEL_PHOTO_HOLD_MAX + 1e-6]
    if not other and distinct < config.MIN_SCENE_IMAGES:
        problems.append(f"only {distinct} distinct photos in a Reel of photos only; it needs {config.MIN_SCENE_IMAGES}"
                        + (f" (its {crop_beats} detail crop{'s' if crop_beats != 1 else ''} do not count)"
                           if crop_beats else ""))
    if repeats:
        problems.append("a photo shown again: " + ", ".join(f"beat {r['beat']} repeats beat {r['first']}" for r in repeats))
    if alike:
        problems.append("a photo shown again in its own crop: " + ", ".join(
            f"beat {r['beat']} looks like beat {r['first']}" for r in alike))
    if extra_crops:
        problems.append("more than one detail crop of a photo: " + ", ".join(
            "beats " + ", ".join(map(str, b)) for b in extra_crops.values()))
    if long_holds:
        problems.append(f"a photograph on screen over {config.REEL_PHOTO_HOLD_MAX:g} s: " + ", ".join(
            "beat" + ("s " + f"{h['beats'][0]}-{h['beats'][-1]}" if len(h["beats"]) > 1 else f" {h['beats'][0]}")
            + f" {h['seconds']:.1f} s" for h in long_holds))
    if invalid:
        problems.append("invalid beat durations: " + ", ".join(map(str, invalid)))
    if unreadable:
        problems.append("unreadable photo sources: " + ", ".join(map(str, unreadable)))
    return {"ok": not problems, "distinct": distinct, "photo_beats": len(photos), "detail_crops": crop_beats,
            "other_beats": other, "repeats": repeats, "crop_repeats": list(alike),
            "long_holds": long_holds, "problems": problems}


DETAIL_CROPS_PER_PHOTO = 1  # at most one crop per photograph in a Reel: the round-6 scope (decisions/QF-58.md, item 1)


HOLD_CUT_MARGIN = 0.12  # a cut moved into a pause stays this far from the words on either side (seconds)


def fit_holds(beats: list[dict[str, Any]], scenes: list[Path], durations: list[float],
              words: list[dict[str, Any]], limit: float | None = None
              ) -> tuple[list[dict[str, Any]], list[float], list[dict[str, Any]]]:
    """A narration beat runs until the next one starts, so a pause can keep a still on screen past the hold limit
    (production sample: 3 of 341 Reel beats, up to 6.32 s). Such a still's cut moves into that pause: the cut after
    it earlier, else the cut before it later, only while every word stays on its own shot at least HOLD_CUT_MARGIN
    from the cut and a still on the other side stays within the limit; never a cut that would start the map before
    beat_cues.MAP_EARLIEST_S. Cuts still land between words. Returns
    (beats, durations, moves); a shot whose words alone run past the limit is left for reel_photo_coverage."""
    limit = config.REEL_PHOTO_HOLD_MAX if limit is None else limit
    n = len(scenes)
    if not words or len(beats) != n or len(durations) != n:
        return beats, durations, []
    beats, durations = [dict(b) for b in beats], [float(d) for d in durations]
    keys = [_shot_key(Path(s)) for s in scenes]

    def run(k: int) -> list[int]:
        lo = hi = k
        while lo > 0 and keys[lo - 1] == keys[k]:
            lo -= 1
        while hi < n - 1 and keys[hi + 1] == keys[k]:
            hi += 1
        return list(range(lo, hi + 1))

    def seconds(k: int) -> float:
        return sum(durations[i] for i in run(k)) if keys[k] is not None else 0.0

    def room(k: int, more: float) -> bool:   # a film clip takes no more time than it runs (rc92 review M1)
        from .footage import SEGMENT_SECONDS, clip_record
        return not _is_footage(scenes[k]) or durations[k] + more <= float(
            clip_record(scenes[k]).get("seconds") or SEGMENT_SECONDS) + 1e-6

    def spoken(k: int) -> tuple[float, float] | None:
        start, end = float(beats[k].get("start", 0.0)), float(beats[k].get("end", 0.0))
        inside = [w for w in words if start - 1e-6 <= float(w["start"]) < end - 1e-6]
        if not inside:
            return None
        return float(inside[0]["start"]), max(float(w["start"]) + float(w.get("dur", 0.0)) for w in inside)

    moves, k = [], 0
    while k < n:
        if keys[k] is None:
            k += 1
            continue
        shot = run(k)
        a, b = shot[0], shot[-1]
        excess = seconds(k) - limit
        if excess > 1e-6:
            said_end, said_start = spoken(b), spoken(a)
            if (b + 1 < n and said_end and float(beats[b]["end"]) - excess >= said_end[1] + HOLD_CUT_MARGIN
                    and seconds(b + 1) + excess <= limit + 1e-6 and durations[b] - excess > 0 and room(b + 1, excess)
                    and not (_is_map(scenes[b + 1]) and beat_cues.map_early(float(beats[b + 1]["start"]) - excess))):
                durations[b] -= excess
                durations[b + 1] += excess
                beats[b]["end"] = float(beats[b]["end"]) - excess
                beats[b + 1]["start"] = float(beats[b + 1]["start"]) - excess
                moves.append({"beat": b + 1, "cut": "earlier", "seconds": round(excess, 3)})
            elif (a > 0 and said_start and float(beats[a]["start"]) + excess <= said_start[0] - HOLD_CUT_MARGIN
                  and seconds(a - 1) + excess <= limit + 1e-6 and durations[a] - excess > 0 and room(a - 1, excess)):
                durations[a] -= excess
                durations[a - 1] += excess
                beats[a]["start"] = float(beats[a]["start"]) + excess
                beats[a - 1]["end"] = float(beats[a - 1]["end"]) + excess
                moves.append({"beat": a + 1, "cut": "later", "seconds": round(excess, 3)})
        k = b + 1
    return beats, durations, moves


def place_clips_again(beats: list[dict[str, Any]], scenes: list[Path], durations: list[float], stills: list[Path],
                      trace: dict[str, Any] | None = None) -> tuple[list[Path], list[int]]:
    """The scenes with every film clip judged once more (footage.placement_problem) on the beats the video will have:
    cuts move and lines join after the plan (rc92 review M1). One that may no longer stand there gives way to a photo
    not yet shown, else the one shown furthest from it. Returns (scenes, the beats changed, from 0); `trace`
    (last_footage_trace) records each."""
    from .footage import clip_record, placement_problem
    out, changed = [Path(s) for s in scenes], []
    # the topic's approved photos first (rc93): this one gets no look before the video check
    photos = sorted((Path(s) for s in stills if not is_video(Path(s))), key=lambda p: not _approved_strong(p))
    for k, clip in enumerate(out):
        why = placement_problem(clip_record(clip), str(beats[k].get("text") or ""), float(durations[k])) if (
            _is_footage(clip)) else ""
        if not why or not photos:
            continue
        shown = [picture_id(s) for s in out]
        fresh = next((p for p in photos if picture_id(p) not in shown), None)
        out[k] = fresh or max(photos, key=lambda p: min(abs(k - i) for i, s in enumerate(shown) if s == picture_id(p)))
        changed.append(k)
        log.info("Beat %d: the film clip %s gives way to a photo: %s.", k + 1, clip.name, why)
        if trace is not None:
            trace.setdefault("replaced", []).append({"file": str(clip), "beat": k + 1, "step": why})
    return out, changed


def _spoken(words: list[dict[str, Any]], start: float, end: float) -> list[int]:
    """The offsets into `words` of the words that start from `start` up to `end` (seconds)."""
    return [i for i, w in enumerate(words) if start - 1e-6 <= float(w["start"]) < end - 1e-6]


def _respoken(beat: dict[str, Any], words: list[dict[str, Any]], start: float, end: float, spanned: bool
              ) -> dict[str, Any]:
    """The beat from `start` to `end`, carrying the words said in that time ("word_span" too when `spanned`: the
    beat's own span was exactly its words)."""
    said = _spoken(words, start, end)
    made = {**beat, "start": start, "end": end, "text": " ".join(str(words[i]["word"]) for i in said)}
    made.pop("word_span", None)
    return {**made, "word_span": [said[0], said[-1] + 1]} if spanned and said else made


def _spanned(beat: dict[str, Any], said: list[int]) -> bool:
    return bool(said) and list(beat.get("word_span") or []) == [said[0], said[-1] + 1]


def _hold_cut(beat: dict[str, Any], seconds: float, words: list[dict[str, Any]], limit: float
              ) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """A beat as two, cut between two of its words: in a pause, HOLD_CUT_MARGIN from the words on either side, where
    it has one, else on a word's start (as segment_beats cuts); of those, nearest the beat's middle. Each part runs
    MIN_BEAT to `limit` seconds and carries the words said in it. None when no such cut exists."""
    start, end = float(beat.get("start", 0.0)), float(beat.get("end", 0.0))
    inside = _spoken(words, start, end)
    if abs(end - start - seconds) > 1e-3 or len(inside) < 2:
        return None
    middle, options = start + seconds / 2, []
    for before, i in zip(inside, inside[1:], strict=False):
        lo = float(words[before]["start"]) + float(words[before].get("dur", 0.0)) + HOLD_CUT_MARGIN
        hi = float(words[i]["start"]) - HOLD_CUT_MARGIN
        cut = min(max(middle, lo), hi) if lo <= hi else float(words[i]["start"])
        if all(MIN_BEAT - 1e-6 <= length <= limit + 1e-6 for length in (cut - start, end - cut)):
            options.append((lo > hi, abs(cut - middle), cut))
    if not options:
        return None
    cut, spanned = min(options)[2], _spanned(beat, inside)
    return _respoken(beat, words, start, cut, spanned), _respoken(beat, words, cut, end, spanned)


def _hold_shifts(beat: dict[str, Any], seconds: float, words: list[dict[str, Any]], limit: float
                 ) -> list[tuple[int, float]]:
    """The ways one of an over-limit beat's own cuts can move across whole words so the beat runs MIN_BEAT to
    `limit` seconds, as (side, cut): side -1, the cut before it moves later, onto the start of one of its words
    (its first words go to the shot before); side 1, the cut after it moves earlier (its last words go to the shot
    after). In order: a cut at a sentence end first, then the smallest move."""
    start, end = float(beat.get("start", 0.0)), float(beat.get("end", 0.0))
    inside = _spoken(words, start, end)
    if abs(end - start - seconds) > 1e-3:
        return []
    options = []
    for before, i in zip(inside, inside[1:], strict=False):
        cut = float(words[i]["start"])
        sentence = str(words[before]["word"]).rstrip()[-1:] in ".!?"
        for side, moved, left in ((-1, cut - start, end - cut), (1, end - cut, cut - start)):
            if MIN_BEAT - 1e-6 <= left <= limit + 1e-6:
                options.append((not sentence, moved, side, cut))
    return [(side, cut) for _, _, side, cut in sorted(options)]


KIND_MOVED, KIND_SPLIT = "cut moved across words", "split"


def repair_long_holds(beats: list[dict[str, Any]], scenes: list[Path], durations: list[float],
                      words: list[dict[str, Any]], pool: list[Path], check,
                      line_beat: dict[Path, int] | None = None, locked: set[int] | None = None
                      ) -> tuple[list[dict[str, Any]], list[Path], list[float], list[int], list[dict[str, Any]],
                                 list[dict[str, Any]]]:
    """A Reel still whose own words keep it on screen past config.REEL_PHOTO_HOLD_MAX (fit_holds had no pause to
    move a cut into; a dev run, 2026-12-13: its last beat's 6.08 s ended the run with nothing rendered) is
    repaired, in order:

    1. One of its cuts moves across whole words to the still beside it (_hold_shifts: a sentence end first, else the
       smallest move), so those words are said over the neighbour's picture. No picture and no beat is added. The
       neighbour is a photo or a crop, never a graphic, film or illustration (their timing is their own). The first
       such move the gate accepts is the one asked about: `check(picture, line)` must be True for BOTH changed
       lines, the neighbour's picture under its longer line and the still under its shorter one.
    2. The still becomes two shots, cut between two of its words (_hold_cut). The first keeps the picture. The second
       takes an unused photo of `pool` that `check` judges right for the words said over it, the photos fetched for
       that beat first (`line_beat`: still -> the 1-based beat of `beats` it was found for), then pool order.

    Only a True verdict changes anything, never False or None (nobody could look). The gate decides too: a move or
    a photo is asked about only when reel_photo_coverage then finds that hold gone and no other problem.

    All or nothing: the plan is returned as it was (the same objects) unless every problem the gate has is such a
    hold, each on one beat, and each is repaired. Returns (beats, scenes, durations, origin, repairs, unrepaired).
    origin[i] is the 0-based beat each returned beat was. A repair is {"kind" (KIND_MOVED or KIND_SPLIT), "beat"
    (1-based), "seconds" (the hold before), "seconds_after", "cut" (s), ...}: a move adds "to_beat", "words" (those
    that moved), "neighbour_seconds" [before, after] and "lines" (the two new lines); a split adds "added_beat",
    "picture", "tier" ("exact": judged right), "line", "from". unrepaired, when the plan is returned as it was:
    {"beat", "seconds", "reason", "unjudged" (looks that got no verdict)} per hold left."""
    from . import picture_coverage as pc
    n = len(scenes)
    same = (beats, scenes, durations, list(range(n)), [])
    if not words or not len(beats) == n == len(durations):
        return (*same, [])
    gate = reel_photo_coverage(scenes, durations)
    if not gate["long_holds"]:
        return (*same, [])
    limit = config.REEL_PHOTO_HOLD_MAX
    out_b, out_s = [dict(b) for b in beats], [Path(p) for p in scenes]
    out_d, origin = [float(d) for d in durations], list(same[3])
    repairs: list[dict[str, Any]] = []
    unjudged = [0]

    def left(hold: dict[str, Any], reason: str) -> tuple:
        return (*same, [{"beat": hold["beats"][0], "seconds": hold["seconds"], "reason": reason,
                         "unjudged": unjudged[0]}])

    def accepted(trial: list[Path], seconds: list[float]) -> dict[str, Any] | None:
        after = reel_photo_coverage(trial, seconds)
        fewer = len(after["long_holds"]) < len(gate["long_holds"])
        return after if fewer and len(after["problems"]) == bool(after["long_holds"]) else None

    def judged(picture: Path, line: str) -> bool | None:
        verdict = check(picture, line)
        unjudged[0] += verdict is None
        return verdict

    def shifted(k: int) -> tuple[dict[str, Any] | None, str]:
        """(the move made on beat k, "") or (None, why none was)."""
        shifts = _hold_shifts(out_b[k], out_d[k], words, limit)
        if not shifts:
            return None, "no cut between its words leaves it within the limit"
        why = "no shot beside it to take the words"
        for side, cut in shifts:
            j = k + side
            if not 0 <= j < len(out_s) or (locked and j in locked):
                continue
            if _shot_kind(out_s[j]) is None:
                why = "the shot beside it is not a still"
                continue
            first, second = min(j, k), max(j, k)
            moved = cut - float(out_b[k]["start"]) if side < 0 else float(out_b[k]["end"]) - cut
            seconds = list(out_d)
            seconds[k], seconds[j] = out_d[k] - moved, out_d[j] + moved
            after = accepted(out_s, seconds) if seconds[j] <= limit + 1e-6 else None
            if after is None:
                why = "the still beside it would pass the limit (or the gate finds another problem)"
                continue
            was = [_spoken(words, float(out_b[i]["start"]), float(out_b[i]["end"])) for i in (first, second)]
            new = [_respoken(out_b[first], words, float(out_b[first]["start"]), cut, _spanned(out_b[first], was[0])),
                   _respoken(out_b[second], words, cut, float(out_b[second]["end"]), _spanned(out_b[second], was[1]))]
            for i, beat in ((j, new[j > k]), (k, new[k > j])):   # the neighbour's longer line first
                verdict = judged(out_s[i], str(beat["text"]))
                if verdict is not True:
                    return None, (f"beat {i + 1}'s picture ({out_s[i].name}) "
                                  + ("could not be judged" if verdict is None else "was judged wrong")
                                  + " for its line after the move")
            went = _spoken(words, *((float(out_b[k]["start"]), cut) if side < 0 else (cut, float(out_b[k]["end"]))))
            return {"kind": KIND_MOVED, "beat": k, "to_beat": j, "seconds": round(out_d[k], 3),
                    "seconds_after": round(seconds[k], 3), "cut": round(cut, 3),
                    "neighbour_seconds": [round(out_d[j], 3), round(seconds[j], 3)],
                    "words": " ".join(str(words[i]["word"]) for i in went),
                    "lines": [str(b["text"]) for b in new], "_": (first, new, seconds, after)}, ""
        return None, why

    for hold in reversed(gate["long_holds"]):   # the later beats first: the earlier keep the gate's numbers
        if len(gate["problems"]) != 1:
            return left(hold, "the gate has another problem too")
        if len(hold["beats"]) != 1:
            return left(hold, "the hold runs over several beats")
        k = hold["beats"][0] - 1
        if locked and k in locked:
            return left(hold, "the words for your chosen photo need a shorter shot")
        move, no_move = shifted(k)
        if move is not None:
            first, new, out_d, gate = move.pop("_")
            out_b[first:first + 2] = new
            repairs.append(move)
            log.info("Beat %d: %s would stay %.2f s on screen; its cut with beat %d moved across %r: now %.2f s.",
                     k + 1, out_s[k].name, move["seconds"], move["to_beat"] + 1, move["words"],
                     move["seconds_after"])
            continue
        parts = _hold_cut(out_b[k], out_d[k], words, limit)
        if parts is None:
            return left(hold, f"cut move: {no_move}; split: no cut between its words leaves both parts within "
                              "the limit")
        line, cut = str(parts[1]["text"]), float(parts[1]["start"])
        seconds = out_d[:k] + [cut - float(parts[0]["start"]), float(parts[1]["end"]) - cut] + out_d[k + 1:]
        trial = out_s[:k + 1] + out_s[k:]   # the kept picture stands in on the second part
        in_use = {picture_id(p) for p in trial}
        found: tuple[Path, dict[str, Any]] | None = None
        asked = 0
        # k is still the beat's own number here (only later beats were split): those fetched for it first (stable)
        for cand in sorted(map(Path, pool), key=lambda p: (line_beat or {}).get(p) != k + 1):
            if is_video(cand) or not cand.is_file() or _shot_kind(cand) != "photo" or picture_id(cand) in in_use:
                continue
            in_use.add(picture_id(cand))   # looked at once, whatever copies of it the pool holds
            after = accepted(trial[:k + 1] + [cand] + trial[k + 2:], seconds)
            if after is None:
                continue
            asked += 1
            if judged(cand, line) is True:
                found = (cand, after)
                break
        if found is None:
            return left(hold, f"cut move: {no_move}; split: {asked} unused photo(s) asked about for "
                              f"{clip(line, 60)!r}, 0 judged right")
        picture, gate = found
        repairs.append({"kind": KIND_SPLIT, "beat": k, "seconds": round(out_d[k], 3),
                        "seconds_after": [round(seconds[k], 3), round(seconds[k + 1], 3)], "cut": round(cut, 3),
                        "picture": picture.name, "tier": pc.EXACT, "line": line, "from": out_s[k].name})
        out_b[k:k + 1], out_d, out_s = list(parts), seconds, trial[:k + 1] + [picture] + trial[k + 2:]
        origin.insert(k + 1, origin[k])
        log.info("Beat %d: %s would stay %.2f s on screen; cut at %.2f s, then %s (it shows the words).", k + 1,
                 repairs[-1]["from"], repairs[-1]["seconds"], cut, picture.name)
    for r in repairs:   # numbered as the video now is (every split above its beat added one)
        if r["kind"] == KIND_MOVED:   # the shot beside it: a split one's nearer part
            parts = [i for i, old in enumerate(origin) if old == r["to_beat"]]
            r["to_beat"] = (parts[-1] if r["to_beat"] < r["beat"] else parts[0]) + 1
        r["beat"] = origin.index(r["beat"]) + 1
        if r["kind"] == KIND_SPLIT:
            r["added_beat"] = r["beat"] + 1
    return out_b, out_s, out_d, origin, repairs[::-1], []


def split_numbers(origin: list[int], rows: list[Any], keys: tuple[str, ...] = ("beat",)) -> list[Any]:
    """1-based beat numbers (or record rows carrying them under `keys`) in the numbering after repair_long_holds: a
    beat that was split is its kept part."""
    def new(beat: Any) -> Any:
        return origin.index(beat - 1) + 1 if isinstance(beat, int) and beat - 1 in origin else beat
    return [{**r, **{k: new(r[k]) for k in keys if k in r}} if isinstance(r, dict) else new(r) for r in rows or []]


def repaired_fit_report(report: dict[str, Any], origin: list[int], repairs: list[dict[str, Any]]) -> dict[str, Any]:
    """A fit_to_lines report after repair_long_holds: in the new beat numbering, each shot a split added a fit, and
    both beats of a moved cut fits under their new lines (`check` judged each right: a row that said no picture
    showed the old line is dropped). A moved beat a cascade tier filled (a detail, a related photo: its "tiers" row)
    is still that fill on screen: never a fit, and its "unshown" row stays, under the new line, so the card goes on
    saying what is shown there and agrees with the beat's coverage row."""
    splits = [r for r in repairs if r["kind"] == KIND_SPLIT]
    where = [origin.index(old) for old in range(len(origin) - len(splits))]
    out = remap_beats(report, where, keys=("swapped", "graphic", "held", "related", "unshown", "tiers", "generated",
                                           "illustration_skipped", "references_not_shown", "stand_in"))
    if out.get("macro_drifts"):
        out["macro_drifts"] = [where[k] if 0 <= k < len(where) else k for k in out["macro_drifts"]]
    moved = {b: line for r in repairs if r["kind"] == KIND_MOVED
             for b, line in zip(sorted((r["beat"], r["to_beat"])), r["lines"], strict=True)}
    fills = {t.get("beat") for t in out.get("tiers") or [] if t.get("cascade")} & set(moved)
    if moved:
        out["unshown"] = [{**u, "line": moved[u["beat"]]} if u.get("beat") in fills else u
                          for u in out.get("unshown") or [] if u.get("beat") in fills or u.get("beat") not in moved]
        out["macro_drifts"] = [k for k in out.get("macro_drifts") or [] if k + 1 not in moved]
        moved = set(moved) - fills
    out["fits"] = sorted({*(out.get("fits") or []), *(r["added_beat"] for r in splits), *moved})
    return out


def fit_graphic_beats(beats: list[dict[str, Any]], scenes: list[Path], durations: list[float],
                      words: list[dict[str, Any]], min_beat: float = MIN_BEAT
                      ) -> tuple[list[dict[str, Any]], list[float], list[dict[str, Any]]]:
    """FX-MOTION F01: a graphic whose words cannot be read on its beat even with its build played at
    graphic_timing.SPEED_MAX gets a longer beat where the narration allows, by the least that covers the shortfall:
    the cut before it moves earlier into the pause after the line before, HOLD_CUT_MARGIN clear of that line's last
    word. The shot before keeps `min_beat` and is not itself a graphic. The cut after it stays: segment_beats ends
    each beat at the next line's first word, so the pause before the next line is already the graphic's own.
    rc85 (production Borobudur runs 57 and 58): rc84 moved the cut after a map later onto a word of the next line,
    so the map stayed 0.3 to 0.8 s into "the complex aligns ..." and the next line's caption showed over it; the
    video check blocked the run. Every cut now lands at or before the first word of the line after it (late_cuts).
    Returns (beats, durations, moves); a shortfall the pause cannot cover is recorded with "cut": "kept" and what is
    left of it (the composer then shows the graphic at SPEED_MAX)."""
    from . import graphic_timing
    n = len(scenes)
    if not words or len(beats) != n or len(durations) != n:
        return beats, durations, []
    beats, durations = [dict(b) for b in beats], [float(d) for d in durations]
    moves: list[dict[str, Any]] = []

    def free(j: int) -> bool:   # the shot before the graphic, which may give it time
        return 0 <= j < n and not Path(scenes[j]).stem.startswith("graphic_")

    for k in range(n):
        clip = Path(scenes[k])
        if not clip.stem.startswith("graphic_"):
            continue
        cued = graphic_match.kind_of(clip) != "route" and graphic_match.cued(clip, beats[k])   # carried as it is
        short = graphic_match.early(clip, beats[k]) if cued else graphic_timing.short_by(clip, durations[k])
        if short <= 1e-6:
            continue
        start = float(beats[k]["start"])
        earlier = 0.0
        if free(k - 1):
            prev_start = float(beats[k - 1]["start"])
            said = [float(w["start"]) + float(w.get("dur", 0.0)) for w in words
                    if prev_start - 1e-6 <= float(w["start"]) < start - 1e-6]
            floor = max([prev_start + min_beat, *(t + HOLD_CUT_MARGIN for t in said),
                         *([beat_cues.MAP_EARLIEST_S] if _is_map(clip) else [])])
            earlier = max(0.0, min(short, start - floor))
        if earlier > 1e-6:
            durations[k] += earlier
            durations[k - 1] -= earlier
            beats[k]["start"] = start - earlier
            beats[k - 1]["end"] = start - earlier
            moves.append({"beat": k + 1, "clip": clip.name, "cut": "earlier", "seconds": round(earlier, 3),
                          "short_s": round(short, 3)})
            log.info("Beat %d: %s's cut moved %.2f s earlier, into the pause after the line before.", k + 1,
                     clip.name, earlier)
        left = short - earlier
        if left > 1e-6:
            moves.append({"beat": k + 1, "clip": clip.name, "cut": "kept", "short_s": round(left, 3)})
            if cued:
                continue            # its figure lands that much after its word
            log.info("Beat %d: %s needs %.2f s more to be read; no pause beside it is long enough (its cuts stay at "
                     "the lines' first words), so its build plays at the fastest speed.", k + 1, clip.name, left)
    return beats, durations, moves


def late_cuts(beats: list[dict[str, Any]], durations: list[float], words: list[dict[str, Any]],
              tolerance: float = 1e-6) -> list[dict[str, Any]]:
    """The cuts (between `durations`, from 0) that land after the first word of the line they open: that line's
    picture comes in after it has begun, and the shot before stays under its words and caption. A line's first word
    is the first of its "word_span" (segment_beats), else the first word said from its start to its end. Each as
    {"beat" (1-based, the beat the cut opens), "cut", "first_word", "late_s"}. `tolerance`: the frame rounding the
    composer may add."""
    out, at = [], 0.0
    for k in range(min(len(durations), len(beats)) - 1):
        at += float(durations[k])
        nxt = beats[k + 1]
        span = nxt.get("word_span")
        if isinstance(span, (list, tuple)) and len(span) == 2 and 0 <= span[0] < span[1] <= len(words):
            first = float(words[span[0]]["start"])
        else:
            lo, hi = float(nxt.get("start", at)), float(nxt.get("end", at + float(durations[k + 1])))
            first = next((float(w["start"]) for w in words if lo - 1e-6 <= float(w["start"]) < hi - 1e-6), None)
        if first is not None and at > first + tolerance:
            out.append({"beat": k + 2, "cut": round(at, 3), "first_word": round(first, 3),
                        "late_s": round(at - first, 3)})
    return out


def still_shortfall(n_beats: int, media: List[Path]) -> int:
    """How many beats the distinct stills in `media` cannot cover, as if every beat took a photo: the reserve made
    from it is used only where a picture would otherwise repeat, so an estimate on the high side costs nothing."""
    return max(0, n_beats - len({picture_id(p) for p in media if not is_video(Path(p))}))


def hold_for_short_pool(beats: List[Dict[str, Any]], scenes: List[Path], durations: List[float],
                        fits: Optional[Dict[int, bool]] = None, check=None, available: Optional[int] = None,
                        merge: bool = True, locked: set[int] | None = None
                        ) -> Tuple[List[Dict[str, Any]], List[Path], List[float], List[int], Dict[str, Any]]:
    """(beats, scenes, durations, where each old beat went (old index -> new index), report) with repeated stills'
    beats joined to neighbouring photo beats where the rules above allow (see above); nothing changes when no picture
    repeats. `fits`: 0-based beat -> whether fit_to_lines judged its picture right for its line (absent: not judged).
    `check(picture, line)`: True/False/None (could not look), asked before a line takes a neighbour's different
    picture; without it, only a neighbour showing the same picture is joined. `available`: the distinct stills the
    plan could choose from (with the reserve), which says whether the pool was short. report: "merged" (1-based new
    beats carrying two or more lines), "shown" (1-based old beats whose line now shows a picture judged right for
    it), "repeats" ({"beat", "first", "picture"}, new numbering), "distinct", "still_beats", "short". Nothing is
    joined when the pool is not short (the fit check's held shot stays a reframed cut, as before) or with
    merge=False (an approved storyboard: its beats are the operator's; the repeats are only reported)."""
    lines = [str(b.get("text") or "") for b in beats]
    beats, scenes, durations = [dict(b) for b in beats], [Path(p) for p in scenes], list(durations)
    n = min(len(beats), len(scenes), len(durations))
    beats, scenes, durations = beats[:n], scenes[:n], durations[:n]
    groups = [[i] for i in range(n)]
    status: Dict[int, Optional[bool]] = {i: (fits or {}).get(i) for i in range(n)}   # old beat -> its line is shown
    shown: List[int] = []
    asked: Dict[Tuple[str, str], Optional[bool]] = {}

    pid = _id_memo()

    def ids() -> List[Optional[str]]:
        return [None if is_video(p) else pid(p) for p in scenes]

    still_beats = sum(1 for i in ids() if i is not None)
    distinct = len({i for i in ids() if i is not None})
    short = (available if available is not None else distinct) < still_beats

    def shows(picture: Path, old: int) -> bool:
        if check is None or not lines[old].strip():
            return False
        key = (pid(picture), lines[old])
        if key not in asked:
            try:
                asked[key] = check(picture, lines[old])
            except JobCancelled:
                raise
            except Exception as e:  # a check that fails keeps the repeat
                log.info("Held-shot check for %s could not run (%s).", Path(picture).name, e)
                asked[key] = None
        return asked[key] is True

    while short and merge:
        now = ids()
        options = []
        for k in range(len(scenes) - 1, 0, -1):   # the hook (0) is never joined
            if locked and locked.intersection(groups[k]):
                continue
            if now[k] is None or now.count(now[k]) < 2:
                continue
            first = now.index(now[k]) == k
            if first and not any(status[o] is False for o in groups[k]):
                continue   # the first copy keeps the line it was judged right for (or not judged against)
            for j in (k - 1, k + 1):
                if locked and 0 <= j < len(groups) and locked.intersection(groups[j]):
                    continue
                if 1 <= j < len(scenes) and now[j] is not None and durations[j] + durations[k] <= HELD_SHOT_MAX:
                    options.append((0 if now[j] == now[k] else 1, durations[j] + durations[k], -k, j))
        step = None
        for same, _, negk, j in sorted(options):
            k = -negk
            if same == 0 or all(shows(scenes[j], o) for o in groups[k]):
                step = (k, j, same == 0)
                break
        if step is None:
            break
        k, j, same = step
        if not same:
            for o in groups[k]:
                status[o] = True
                if o + 1 not in shown:
                    shown.append(o + 1)
        lo, hi = sorted((k, j))
        earlier, later = beats[lo], beats[hi]
        combined = {**earlier, "end": later.get("end", earlier.get("end")),
                    "text": " ".join(t for t in (earlier.get("text", ""), later.get("text", "")) if t)}
        # A hold changes the last word and the cue after it, even when the same photo stays.
        if "word_span" in earlier and "word_span" in later:
            first, end = earlier["word_span"], later["word_span"]
            if first[1] == end[0]:
                combined["word_span"] = [first[0], end[1]]
        if "words" in earlier and "words" in later:
            combined["words"] = [*earlier["words"], *later["words"]]
        if "after" in later:
            combined["after"] = later["after"]
        beats[lo] = combined
        scenes[lo], durations[lo], groups[lo] = scenes[j], durations[lo] + durations[hi], groups[lo] + groups[hi]
        del beats[hi], scenes[hi], durations[hi], groups[hi]
    where = [0] * n
    for new, group in enumerate(groups):
        for old in group:
            where[old] = new
    first_at: Dict[str, int] = {}
    repeats = []
    for k, p in enumerate(scenes):
        if is_video(p):
            continue
        here = pid(p)
        if here in first_at:
            repeats.append({"beat": k + 1, "first": first_at[here] + 1, "picture": p.name})
        first_at.setdefault(here, k)
    report = {"merged": [k + 1 for k, g in enumerate(groups) if len(g) > 1], "shown": sorted(set(shown)),
              "repeats": repeats, "distinct": distinct, "still_beats": still_beats, "short": short,
              "available": available if available is not None else distinct, "storyboard": not merge}
    if report["merged"] or repeats:
        log.info("Pictures: %d distinct for %d photo beats; %d beat(s) now hold one picture over two or more lines, "
                 "%d repeat(s) left.", distinct, still_beats, len(report["merged"]), len(repeats))
    return beats, scenes, durations, where, report


def settle_repeats(beats: list[dict[str, Any]], scenes: list[Path], durations: list[float], fit: dict[str, Any],
                   pool: list[Path], reserve: list[Path] | None, subject: str, topic: dict[str, Any] | None = None,
                   work_dir: Path | None = None, judged: dict[str, Any] | None = None,
                   line_beat: dict[Path, int] | None = None, cancel=None, crops: bool = True
                   ) -> tuple[list[Path], dict[str, Any]]:
    """A Reel's last fallbacks for a photo the plan shows twice (rc93): the plan gate (reel_photo_coverage) ends the
    run on one ("a photo shown again: beat 3 repeats beat 1", production) although the topic has unused photos. For
    each beat the gate names, where its own line has no picture judged right (else the beat it repeats), never the
    hook, the first of these that removes the repeat and gives the gate nothing new. The same for a photograph held
    over several beats past the limit (the two come together where the fill held the shot before, and
    repair_long_holds repairs only a hold on one beat):

    A crop that looks like its own photograph on another beat (crop_repeats, rc97) is one too, on the crop's beat:
    another part of that photograph first (with no model, the checks being off, only that).

    1. a declared general view of the topic (_stand_in), for a repeat no stand-in was looked for;
    2. another region of an approved photo, only when its look passes it (_cascade_fill, `proven`; LAST_CROP_LOOKS
       looks beyond the run's cap: a lost run costs more); for a named subject only of a general view (_stand_in's
       own rules decide which photos are one), never of a detail or a named feature, and declared as a stand-in.
       Not with `crops` off (rc98: first the photos beside it are asked for the time, src/fewer_shots.py).

    Every filler here passed a look: a topic photo its photo review, a region its crop look. A film clip, map or
    graphic is never added: fit_to_lines has tried those, by its own rules for the round (rc93 review: one the
    checks had stopped before judging was placed here).

    Nothing is changed in 16:9 (no such gate) or when the pictures were not checked (`fit["stopped"]` off). `judged`:
    picture_coverage.judged_pictures. `line_beat`: a photo found for a line -> that line's beat (from 1) in `beats`.
    Returns (scenes, fit): `fit` says what each changed beat shows; both as given when nothing changes."""
    from . import beat_images
    from . import picture_coverage as pc
    rows = ("swapped", "graphic", "held", "related", "unshown", "tiers", "stand_in", "generated",
            "kept_fallback", "illustration_skipped", "references_not_shown", "crop_check")
    scenes, durations = [Path(p) for p in scenes], [float(d) for d in durations]
    same = (scenes, fit)
    if config.VIDEO_WIDTH >= config.VIDEO_HEIGHT or len({len(beats), len(scenes), len(durations)}) != 1:
        return same
    known: dict[tuple, list[dict[str, Any]]] = {}   # crop_repeats of a trial plan, asked once

    def judge(plan: list[Path]) -> dict[str, Any]:
        key = tuple(map(str, plan))
        if key not in known:
            known[key] = crop_repeats(beats, plan, subject, work_dir, fit.get("macro_drifts") or ())
        return reel_photo_coverage(plan, durations, known[key])
    gate = judge(scenes)

    def shared(g: dict[str, Any]) -> list[tuple[int, int]]:
        """(beat, the beat that shows its photo first) of each repeat and each long hold over several beats."""
        found = {r["beat"]: r["first"] for r in [*g["repeats"], *(g.get("crop_repeats") or [])]}
        for hold in g["long_holds"]:
            if len(hold["beats"]) > 1 and not set(hold["beats"][1:]) & set(found):
                found[hold["beats"][-1]] = hold["beats"][0]
        return sorted(found.items())

    if not shared(gate) or (str(fit.get("stopped") or "") == "off" and not gate.get("crop_repeats")):
        return same
    fit = {**fit, **{key: [dict(r) for r in fit[key]] for key in rows if fit.get(key)}}
    for key in ("unshown", "tiers"):
        fit.setdefault(key, [])
    down = str(fit.get("stopped") or "").startswith(("the picture check could not run", "error"))
    failed_at = (judged or {}).get("failed") or {}
    failed = set().union(*failed_at.values())
    site = (topic or {}).get("location") if isinstance((topic or {}).get("location"), dict) else {}
    places = " ".join(str(site.get(f) or "") for f in ("city", "region", "country"))
    cache = beat_images.load_fit_cache()
    looks_before = int(fit.get("crop_looks") or 0)
    from .operator_photos import indices
    chosen = indices(fit)
    given_up = chosen.copy()   # never replace an explicit choice in a repeat repair
    grades: dict[str, str] = {}  # the details that are less than good

    def kinds(g: dict[str, Any]) -> set[str]:
        """What kinds of problem the gate names (their first words: "a photo", "more than", "only")."""
        return {m.group() for p in g["problems"] if (m := re.match(r"[a-z]+ ?[a-z]*", p))}

    def better(trial: list[Path]) -> dict[str, Any] | None:
        after = judge(trial)
        worse = len(after["long_holds"]) > len(gate["long_holds"]) or kinds(after) - kinds(gate)   # a new kind too
        return after if len(shared(after)) < len(shared(gate)) and not worse else None

    from .picture_checks import lines_for
    plan = pc.beat_verdicts(work_dir, beats, subject)
    sentences = lines_for(work_dir, beats, plan)
    contexts = [(row or {}).get("identification") for row in plan]

    def filled(step: str, k: int, visual: str | None) -> tuple[str, Path] | None:
        """(tier, picture) for beat k from 1 or 2."""
        line = str(beats[k].get("text") or "").strip()
        never = failed_at.get(pc.line_key(line)) or ()
        kept_for = {p for p, b in (line_beat or {}).items() if b != k + 1}
        refused = pc.refused_sources(work_dir)
        if step == "stand_in":
            view = _stand_in(k, sentences[k], scenes, pool, reserve, visual, cache, subject, places,
                             kept_for=kept_for, folder=work_dir, context=contexts[k], never=never,
                             doubtful=failed | refused)
            return (pc.STAND_IN, view) if view is not None else None
        sources = [p for p in map(Path, [*pool, *(reserve or [])]) if picture_id(p) not in failed | refused]
        if step == "recut" and visual == pc.NAMED_SUBJECT:
            return None            # its crop is of the thing named, or a general view: no other part will do
        if step == "recut":        # another part of the same photograph, cut away from what it shows itself
            own = picture_id(scenes[k])
            sources, visual = [p for p in sources if picture_id(p) == own][:1], None
        if visual == pc.NAMED_SUBJECT:
            views: list[Path] = []
            while sources:   # each general view of the set, one after the other, those on screen included
                view = _stand_in(0, sentences[k], [sources[0]], sources, None, visual, cache, subject, places,
                                 folder=work_dir, context=contexts[k])
                if view is None:
                    break
                views.append(view)
                sources = [p for p in sources if picture_id(p) != picture_id(view)]
            sources = views
        regions: dict[str, list] = {}
        for j, p in enumerate(scenes):
            if j != k and (box := _crop_box(p)) is not None:   # the crop being replaced leaves its place
                regions.setdefault(picture_id(p), []).append(box)
        if not sentences[k]:
            return None
        look = _crop_looks_for(k, subject, cache, work_dir, fit, cancel, extra=pc.LAST_CROP_LOOKS, known_only=down,
                               line=sentences[k], context=contexts[k])
        got = _cascade_fill(k, line, scenes, sources, durations, regions, work_dir, "", only=(pc.DETAIL_CROP,),
                            grades=grades, dull=step == "dull",
                            look=look, proven=step != "recut" or not (down or fit.get("stopped")), title=subject,
                            taken=lambda p: _shown_of(p, k, scenes, beats, subject, work_dir,
                                                      fit.get("macro_drifts") or ()))
        # under a named line it is a closer general view, declared and graded as one (video_qa.stand_in_gap)
        return (pc.STAND_IN, got[1]) if got is not None and visual == pc.NAMED_SUBJECT else got

    def settled(row: dict[str, Any], fallback: str, **said: Any) -> None:
        """The report's rows for the beat of `row` as it now is: nothing of what it showed before."""
        beat = row["beat"]
        for key in rows:
            if key not in ("crop_check", "illustration_skipped", "references_not_shown") and fit.get(key):
                fit[key] = [r for r in fit[key] if r.get("beat") != beat]
        fit["fits"] = [b for b in fit.get("fits") or [] if b != beat]
        fit["macro_drifts"] = [i for i in fit.get("macro_drifts") or [] if i != beat - 1]
        fit["unshown"].append({**{f: v for f, v in row.items() if f not in ("hold_refused", "related", "filled_by")},
                               "fallback": fallback, **said})

    while shared(gate):
        fits = set(fit.get("fits") or [])
        targets = [b - 1 for beat, first in shared(gate)
                   for b in ([beat, first] if beat in fits or beat - 1 in chosen else [beat])
                   if b > 1 and b - 1 not in given_up]
        targets.sort(key=lambda k: k + 1 in fits)   # a line with no picture of its own gives way first
        if not targets:
            break
        k = targets[0]
        visual = (pc.planned_visuals(Path(work_dir), beats, subject)[k] if work_dir is not None else None) or \
            beats[k].get("visual")
        row = next((u for u in fit["unshown"] if u.get("beat") == k + 1), None)
        if row is None:
            row = {"beat": k + 1, "line": str(beats[k].get("text") or ""), "picture": scenes[k].name,
                   "reason": "its photo was already shown"}
        done = False
        alike = any(r["beat"] == k + 1 for r in gate.get("crop_repeats") or [])
        # "dull": a detail with nothing clear to see, where the run would be refused for want of any (DULL_DETAILS)
        spent = pc.DULL_DETAILS != "note" and any(t.get("grade") == pc.DULL for t in fit["tiers"])
        for step in (("recut",) if fit.get("stopped") == "off" else (*(("recut",) if alike else ()), "stand_in",
                                                                     *(("crop",) if crops else ()),
                                                                     *(("dull",) if crops and not spent else ()))):
            got = filled(step, k, visual)
            if got is None:
                continue
            tier, picture = got[0], Path(got[1])
            trial = [*scenes[:k], picture, *scenes[k + 1:]]
            after = better(trial)
            if after is None:
                if step != "stand_in":
                    pc.discard_crop(picture)
                continue
            before, scenes, gate = scenes[k], trial, after
            if step == "recut":    # the same tier on the same beat: every row about it stands
                log.info("Beat %d: its crop looked like its own photo on another beat; another part of it is cut "
                         "instead.", k + 1)
                done = True
                break
            less = grades.get(str(picture), "")
            settled(row, tier, filled_by=picture.name, **({"dull": True} if less == pc.DULL else {}))
            fit["tiers"].append({"beat": k + 1, "tier": tier, "to": picture.name, "cascade": True,
                                 **({"grade": less} if less else {})})
            if tier == pc.STAND_IN:
                fit.setdefault("stand_in", []).append(
                    {"beat": k + 1, "from": before.name, "to": picture.name, "instead_of": before.name,
                     "names": line_names(row["line"], subject)})
            log.info("Beat %d: its photo was already shown; %s (%s) takes its place.", k + 1, picture.name, tier)
            done = True
            break
        if not done:
            given_up.add(k)
    if work_dir is not None and fit.get("crop_check"):
        fit["crop_summary"] = _crop_summary(fit, scenes, Path(work_dir))
    if int(fit.get("crop_looks") or 0) > looks_before:
        beat_images.save_fit_cache(cache)
    return scenes, fit


def stand_in_beats(fit: dict[str, Any] | None, scenes: list[Path]) -> set[int]:
    """The beats (1-based) that still show the declared stand-in fit["stand_in"] put there: a row whose beat's picture
    in `scenes` (the plan as rendered, after any hold or re-plan) is not that photo or a copy of it declares nothing."""
    beats = set()
    for row in (fit or {}).get("stand_in") or []:
        b = row.get("beat") if isinstance(row, dict) else None
        if isinstance(b, int) and 0 < b <= len(scenes) and row.get("to") in photo_names(Path(scenes[b - 1])):
            beats.add(b)
    return beats


def declared_stand_ins(fit: dict[str, Any] | None, findings: list[Any], scenes: list[Path]) -> set[int]:
    """The beats (1-based) still showing a declared stand-in (stand_in_beats) whose every video-check finding (rows
    with .beat and .issue) says only what the general view shows (video_qa.stand_in_gap, with the names its line
    names): that is what the stand-in declares, so such a finding is no gap to repair (without_declared) and does not
    withdraw its photo. Any other finding counts as usual."""
    from .video_qa import stand_in_gap
    names = {r.get("beat"): r.get("names") for r in (fit or {}).get("stand_in") or [] if isinstance(r, dict)}
    said: dict[int, list[str]] = {}
    for f in findings or []:
        said.setdefault(getattr(f, "beat", None), []).append(str(getattr(f, "issue", "") or ""))
    return {b for b in stand_in_beats(fit, scenes)
            if said.get(b) and all(stand_in_gap(t, names.get(b) if isinstance(names.get(b), list) else None)
                                   for t in said[b])}


def without_declared(qa: Any, fit: dict[str, Any] | None, scenes: list[Path]) -> Any:
    """The video check's report for the repair loop: the findings on beats declared_stand_ins spares taken out, so a
    declared stand-in that was graded as one sends no gap, search or re-plan; every other finding as it was. The
    report itself (the card, the release gate) keeps them."""
    if qa is None:
        return qa
    from .beat_images import picture_findings
    standing = declared_stand_ins(fit, picture_findings(qa), scenes)
    if not standing:
        return qa
    return qa.model_copy(update={"issues": [i for i in qa.issues if i.beat not in standing]})


def withdrawals(planned: List[Path], wrong_beats: List[int], candidates: List[Path], floor: int = 3) -> set:
    """The stills of `planned` to stop offering for a re-plan, so it cannot move them to another line (Nazca,
    2026-10-25): those on `wrong_beats` (1-based; the video check found they show the wrong thing,
    beat_images.wrong_subject_beats: never a finding that a picture repeats, which withdrew a right photo from a
    short pool on 2026-10-28), with every copy of the same picture, while at least `floor` distinct stills stay in
    `candidates` (counted after the gap search has added its photos). Empty when nothing may go."""
    flagged = {planned[b - 1] for b in wrong_beats if 0 < b <= len(planned)
               and not is_video(Path(planned[b - 1])) and not _is_graphic(Path(planned[b - 1]))}
    if not flagged:
        return set()
    gone = {picture_id(f) for f in flagged}
    left = {picture_id(c) for c in candidates if not is_video(Path(c)) and picture_id(c) not in gone}
    if len(left) < floor:
        log.info("Not withdrawing %s: only %d distinct still(s) would be left.",
                 ", ".join(sorted(Path(f).name for f in flagged)), len(left))
        return set()
    return {c for c in candidates if picture_id(c) in gone}


def planned_on(where: list[int], origin: list[int]) -> list[int]:
    """For each beat of the video, the narration's beat (from 0) its picture is pinned on: the first of the lines it
    holds. rc93: a pin on the video's own number, after beats were joined, locked the picture onto another line."""
    return [where.index(j) for j in origin]


def original_beats(numbers: List[int], where: List[int], origin: list[int] | None = None) -> Dict[int, List[int]]:
    """1-based beats after hold_for_short_pool -> the 1-based original beats each one carries. `origin`
    (repair_long_holds): the video's beats are numbered after a hold was split, and both parts carry its lines."""
    at = {n: origin[n - 1] + 1 if origin and 0 < n <= len(origin) else n for n in numbers}
    out: Dict[int, List[int]] = {}
    for old, new in enumerate(where):
        for n in (n for n, before in at.items() if before == new + 1):
            out.setdefault(n, []).append(old + 1)
    return out


# A beat number, not a count after it ("beat 3 and 4 seconds later", "beat 4 - 5 people"): a number followed by a
# unit or a noun of quantity is left alone, and only an unspaced dash or "to" makes a range.
_NOT_A_COUNT = (r"(?!\d)(?!\s*(?:%|(?:seconds?|secs?|s|minutes?|mins?|hours?|days?|weeks?|months?|years?|decades?"
                r"|centuries|people|persons?|men|women|children|visitors|workers|times|metres?|meters?|m|km|cm|mm"
                r"|feet|foot|ft|miles?|percent|tons?|tonnes?|kg)\b))")
_BEAT_ITEM = rf"\d+{_NOT_A_COUNT}(?:(?:[-–]|\s+to\s+)\d+{_NOT_A_COUNT})?"
_BEAT_LIST = re.compile(rf"\b([Bb]eats?\s+)({_BEAT_ITEM}(?:(?:\s*[,&]\s*|\s+(?:and|or)\s+){_BEAT_ITEM})*)")


def renumber_feedback(text: str, where: List[int], origin: list[int] | None = None) -> str:
    """Video-check feedback, numbered by the beats the video had, in the narration's own beats (the re-plan works
    on those): "Beat 4" of a video whose beat 4 carried lines 4 and 5 becomes "Beat 4+5"; every number of a list
    ("Beats 4 and 5", "beats 2, 3") is mapped, and a range ("beats 2-3") runs from its first beat's first line to
    its last beat's last line. A count after a beat number ("4 seconds", "5 people") is not a beat. `origin`: as
    original_beats takes it."""
    count = len(origin) if origin else max(where, default=-1) + 1
    groups = original_beats(list(range(1, count + 1)), where, origin)

    def item(m: "re.Match") -> str:
        lo = groups.get(int(m.group(1)))
        if m.group(3) is None:
            return "+".join(map(str, lo)) if lo else m.group(0)
        hi = groups.get(int(m.group(3)))
        return f"{lo[0] if lo else m.group(1)}{m.group(2)}{hi[-1] if hi else m.group(3)}"

    def numbers(m: "re.Match") -> str:
        return m.group(1) + re.sub(r"(\d+)(?:([-–]|\s+to\s+)(\d+))?", item, m.group(2))
    return _BEAT_LIST.sub(numbers, text or "")


def storyboard_opening_note(notes: str, scenes: List[Path]) -> str:
    """The card's warning when an approved storyboard opens on a still that is not a Topic or Kept photo (the
    operator's choice stands; it is not animated either), else ""."""
    if notes != STORYBOARD_NOTES or not scenes or is_video(Path(scenes[0])) or strong_shot(Path(scenes[0])):
        return ""
    return (f"⚠️ Opening: the approved storyboard opens on {Path(scenes[0]).name}, which is not one of the topic's "
            "own photos (a context shot): it stays as approved, without AI motion. Edit the storyboard to open on "
            "the subject itself.")


HOLD_NOTE_LABEL = "🔁 Pictures"


def _refusals(row: dict[str, Any]) -> str:
    """Why no unused photo stood in for a held line (fit_to_lines' "stand_in_refusals"), in plain words: "10 are
    details or close-ups, 2 are inside views, and the line names a part of the site"."""
    counts = {r: n for r, n in (row.get("stand_in_refusals") or {}).items() if r in STAND_IN_REFUSALS and n}
    if not counts:
        n = row.get("unused_own")
        return f"none of the {n} unused photos is a general view of the topic" if isinstance(n, int) and n > 1 \
            else "no unused photo is a general view of the topic"
    return ", ".join(f"{n} {STAND_IN_REFUSALS[r][n != 1]}" for r, n in sorted(counts.items(), key=lambda x: -x[1]))


def coverage_refusal(gate: dict[str, Any], fit: dict[str, Any] | None = None,
                     held: dict[str, Any] | None = None, storyboard: bool = False) -> str:
    """The run's failure when the Reel photo coverage gate (reel_photo_coverage) refuses the plan: its problems, and
    why no photo took a held line's beat (rc88): the set too thin (fewer distinct photos than photo beats, `held`
    from hold_for_short_pool, or no unused photo of the topic left for a line, fit_to_lines' "hold_refused"), else
    unused photos left that none may stand in for the line, with why (STAND_IN_REFUSALS: details, inside views
    for a line that names a part of the site ...); then what to do about it (rc93: `storyboard`, an approved one,
    which the pipeline does not change)."""
    rows = [u for u in (fit or {}).get("unshown") or [] if isinstance(u, dict) and u.get("hold_refused")]
    held = held or {}

    def lines(which) -> str:
        said = [f"“{clip(str(u.get('line') or ''), 60)}”" for u in which if str(u.get("line") or "").strip()]
        return ", ".join(said) or "its lines"
    note = ""
    thin = [u for u in rows if u["hold_refused"] == "thin"]
    if held.get("short") or thin:
        counts = (f" ({held['available']} distinct photos for {held.get('still_beats', '?')} photo beats)"
                  if held.get("short") and isinstance(held.get("available"), int) else "")
        note = f" The photo set is too thin{counts}" + (f": no unused photo of the topic was left for {lines(thin)}"
                                                         if thin else "") + "."
    elif rows:
        note = " Unused photos of the topic are left, but none may stand in " + "; nor ".join(
            f"for {lines([u])}: {_refusals(u)}" for u in rows) + "."
    return ("Reel photo coverage: " + "; ".join(gate.get("problems") or []) + "." + note + " What to do: "
            + _what_to_do(gate, [str(u.get("line") or "") for u in rows], storyboard) + " Then make the video again.")


def _what_to_do(gate: dict[str, Any], lines: list[str], storyboard: bool) -> str:
    """The steps that settle a plan the gate refused, in plain words, for coverage_refusal."""
    if gate.get("missing_plan"):
        return "rebuild the shot list to match the narration."
    if any(row.get("match") == "unjudged" for row in gate.get("picture_lines") or []):
        return "check the saved narration, timing and picture check before trying again."
    if gate.get("picture_lines"):
        if storyboard:
            return "edit the approved storyboard to show the detail in each complete sentence."
        return ("add a photo in /photos showing the detail or event in the complete sentence. "
                "Use /photos upload followed by the topic number and for “the complete sentence”, "
                "or reword that sentence with Regenerate.")
    if storyboard:
        return "edit the approved storyboard so no photo is shown twice or stays longer than the limit."
    said = [f"“{clip(line, 60)}”" for line in lines if line.strip()]
    if gate.get("repeats") or gate.get("crop_repeats") or said:
        return ("add a photo in /photos: one that shows " + (" or ".join(said) or "what the repeated beat says")
                + ", or a general view of the whole topic. Or reword that line with Regenerate (Re-render keeps the "
                "script as it is).")
    if gate.get("long_holds"):
        return ("shorten the line said over that photo with Regenerate (Re-render keeps the script as it "
                "is), or add a photo in /photos that shows the end of the line.")
    return "add more photos of the topic in /photos."


def hold_note(report: Dict[str, Any], reserve_used: Optional[List[str]] = None,
              fit_report: Optional[Dict[str, Any]] = None) -> str:
    """The review card's line when the pool had fewer pictures than photo beats ("" otherwise). A beat the fit
    check's line already names as held over (fit_note, `fit_report`) is not said again here."""
    report = report or {}
    said_there = {u.get("beat") for u in (fit_report or {}).get("unshown") or [] if u.get("fallback") == "held_over"}
    merged = [m for m in report.get("merged") or [] if m not in said_there]
    repeats = report.get("repeats") or []
    if not (report.get("short") or reserve_used) or not (merged or repeats or reserve_used):
        return ""
    said = []
    if reserve_used:
        said.append(f"{len(reserve_used)} context photo(s) beyond the usual cap used rather than repeat a picture "
                    f"({', '.join(reserve_used)})")
    if merged:
        said.append(("beats " if len(merged) > 1 else "beat ") + ", ".join(map(str, merged))
                    + (" each hold" if len(merged) > 1 else " holds") + " one picture over two or more lines")
    if repeats:
        said.append("; ".join(f"beat {r['beat']} repeats beat {r['first']}'s picture ({r['picture']})"
                              for r in repeats[:FIT_NOTE_MAX_BEATS])
                    + (f"; and {len(repeats) - FIT_NOTE_MAX_BEATS} more" if len(repeats) > FIT_NOTE_MAX_BEATS else ""))
    head = f"{HOLD_NOTE_LABEL}: {report.get('distinct', '?')} distinct for {report.get('still_beats', '?')} photo beats"
    tail = (" (the approved storyboard is kept as it is: edit it, or add photos)" if report.get("storyboard") and repeats
            else "") + ". Add photos of the topic for a picture per line."
    return head + ": " + "; ".join(said) + tail


def remap_beats(report: Dict[str, Any], where: List[int], scenes: Optional[List[Path]] = None,
                shown: list[int] | None = None,
                keys=("swapped", "graphic", "held", "related", "unshown", "tiers", "stand_in")) -> dict[str, Any]:
    """A fit_to_lines report in the beat numbering after hold_for_short_pool (1-based old -> new). A line that now
    shows a picture judged right for it (`shown`, old numbering) leaves "unshown"; a row names the picture its beat
    now has (`scenes`, after the hold); a held line joined to the shot it held is said as held over, not repeated."""
    out = dict(report or {})
    shown = set(shown or [])
    for key in keys:
        rows = []
        for row in out.get(key) or []:
            row = dict(row)
            old = int(row.get("beat", 0)) - 1
            if key == "unshown" and old + 1 in shown:
                continue
            if 0 <= old < len(where):
                if row.get("fallback") == "held" and old > 0 and where[old] == where[old - 1]:
                    row["fallback"] = "held_over"
                row["beat"] = where[old] + 1
                if key == "unshown" and scenes is not None and where[old] < len(scenes):
                    row["picture"] = Path(scenes[where[old]]).name
            rows.append(row)
        out[key] = rows
    if out.get("fits"):
        out["fits"] = sorted({where[b - 1] + 1 for b in out["fits"] if 0 < b <= len(where)})
    return out
