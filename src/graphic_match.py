"""
src/graphic_match.py
====================
Which narration a graphic belongs to. Every graphic records (in its lineage sidecar) the spec it
was drawn from, so its terms are the numbers, names and labels it actually shows on screen. A beat
matches when it says those terms as whole words: substring checks fired on "air" in "stairs" and
"era" in "several", and their keyword lists were one topic's (Derinkuyu's) vocabulary.
"""

import json
import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Dict, Iterable

from .lineage import sidecar
from .unesco import _distinctive, _fold

log = logging.getLogger(__name__)

# Weighted so one shared figure or place name is enough, but one common word is not.
THRESHOLD = 2
NUMBER_WEIGHT, NAME_WEIGHT, WORD_WEIGHT = 2, 2, 1

# Payload field each builder draws from (src/graphics.py make_all).
SPEC_KEYS = {"numbers": "stat_cards", "cross-section": "cross_section", "route": "route", "timeline": "timeline",
             "scale": "scale_fact"}
_STEM_KINDS = {"section": "cross-section"}

STOPWORDS = {
    "about", "above", "after", "again", "also", "around", "because", "been", "before", "being", "below",
    "between", "both", "could", "down", "during", "each", "estimated", "every", "from", "have", "here",
    "into", "just", "least", "less", "like", "many", "more", "most", "much", "only", "other", "over",
    "same", "some", "such", "than", "that", "their", "them", "then", "there", "these", "they", "this",
    "those", "through", "under", "until", "very", "were", "what", "when", "where", "which",
    "while", "with", "would", "years", "your", "approximately", "roughly", "nearly", "almost",
    "illustrative", "concept", "detail", "view", "section",  # generic diagram wording
}


def _number(token: str) -> str:
    """'20,000' -> '20000', '85.0' -> '85'."""
    plain = token.replace(",", "")
    return plain[:-2] if plain.endswith(".0") else plain


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith("ss") else word


def tokens(text: str) -> set:
    """Whole words (lightly singularized) and whole numbers in a piece of narration."""
    out = set()
    for t in re.findall(r"\d[\d,]*(?:\.\d+)?|[a-z][a-z'-]*", _fold(str(text))):
        out.add(_number(t) if t[0].isdigit() else _stem(t.strip("'-")))
    return out


def _leaves(obj: Any) -> Iterable[str]:
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _leaves(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _leaves(v)
    elif isinstance(obj, bool) or obj is None:
        return
    elif isinstance(obj, float):
        yield f"{obj:g}"
    else:
        yield str(obj)


def kind_of(path: Path) -> str:
    stem = Path(path).stem
    kind = stem[len("graphic_"):] if stem.startswith("graphic_") else ""
    return _STEM_KINDS.get(kind, kind)


def _declaration(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(sidecar(path).read_text(encoding="utf-8"))["settings"]["inputs"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def terms(path: Path) -> Dict[str, int]:
    """Weighted terms the graphic shows; empty when it declares nothing to judge it by."""
    inputs = _declaration(path)
    kind = inputs.get("builder") or kind_of(path)
    weighted: Dict[str, int] = {}
    if kind == "map":
        place = inputs.get("place") or {}
        # The region and city too ("London", "Nevşehir / Cappadocia"): a line that places the site by its city or region is the map's line.
        for word in _distinctive(" ".join(str(place.get(k, "")) for k in ("label", "name", "country", "region", "city"))):
            weighted[_stem(word)] = NAME_WEIGHT
        return weighted
    if kind not in SPEC_KEYS:
        return weighted
    spec = (inputs.get("payload") or {}).get(SPEC_KEYS[kind])
    texts = list(_leaves(spec)) if spec else []
    if kind == "scale" and isinstance(spec, dict) and isinstance(spec.get("value"), (int, float)):
        factor = 0.3048 if spec.get("unit") == "ft" else 1 / 0.3048 if spec.get("unit") == "m" else None
        if factor:  # the narration may give the other unit ("280 feet (85 m)")
            texts.append(f"{round(spec['value'] * factor)}")
    for text in texts:
        for t in tokens(text):
            if t[0].isdigit():
                weighted[t] = NUMBER_WEIGHT
            elif len(t) > 3 and t not in STOPWORDS:
                weighted.setdefault(t, WORD_WEIGHT)
    return weighted


def place_of(path: Path) -> Mapping[str, Any]:
    """The place a map declares it was drawn for ({} for none)."""
    return _declaration(path).get("place") or {}


def score(path: Path, text: str) -> int:
    said = tokens(text)
    return sum(w for t, w in terms(path).items() if t in said)


def on_beat(path: Path, beat: Mapping[str, Any]) -> int:
    """score() of the graphic on a beat of the scene plan, 0 where the beat cannot carry it (carries)."""
    said = score(path, str(beat.get("text") or ""))
    if beat.get("words") and _declaration(path).get("builder") == "map":      # a map is judged by the place itself
        return max(said, THRESHOLD) if carries(path, beat) else 0
    return said if said >= THRESHOLD and carries(path, beat) else 0


def _plan(path: Path, beat: Mapping[str, Any]) -> Any:
    """beat_cues.plan of the graphic on the beat, or None where either says nothing to judge by."""
    from . import beat_cues, graphic_timing
    cut, inputs = beat_cues.Beat.of(beat), _declaration(path)
    kind = inputs.get("builder")
    if cut is None or not kind:
        return None
    if kind == "map" and beat_cues.map_early(beat["start"]):          # (a beat with word times is a Reel's)
        return beat_cues.Plan(cut, why=beat_cues.MAP_EARLY)
    spec = inputs.get("place") if kind == "map" else (inputs.get("payload") or {}).get(SPEC_KEYS.get(kind, ""))
    return beat_cues.plan(kind, spec, cut, graphic_timing.read(path))


def early(path: Path, beat: Mapping[str, Any]) -> float:
    """How much earlier (s) the beat must begin for the graphic's figure to be in on its word (beat_cues.Plan)."""
    plan = _plan(path, beat)
    return plan.early if plan is not None and plan.holds else 0.0


def cued(path: Path, beat: Mapping[str, Any]) -> bool:
    """Whether the graphic's own words are cued by the beat's (beat_cues.Plan), and it holds there."""
    plan = _plan(path, beat)
    return plan is not None and plan.holds


def carries(path: Path, beat: Mapping[str, Any]) -> bool:
    """Whether the beat says what the graphic shows, in time for it to be read (beat_cues.plan). A beat with no word
    times (the documentary's cuts) and a graphic that declares no spec are not judged here: True."""
    plan = _plan(path, beat)
    if plan is None:
        return True
    if not plan.holds:
        log.info("%s is not for the beat %r: %s.", Path(path).name, str(beat.get("text") or "")[:60], plan.why)
    return plan.holds


def judgeable(path: Path) -> bool:
    return bool(terms(path))
