"""One line said again toward a photo the topic has, before a run is given up for that line (rc100).

A development run (Angkor, 27 December 2026) ended with its script, voice and music paid for: one line named a water
network no photo shows, the number card stood before it, and the shots after it had no time left (fewer_shots). Five
approved photos were unused. So, once in a run, that one sentence goes back to the writer to be said toward one of them.

What is taken is the same script with one other sentence that states the same facts: every other sentence word for word,
every number and name of the old one, the facts it was traced to, the fact checks passed again, and a photo that shows
it. Anything else, and the run ends as it would have. The attempt is recorded in the run's folder before it is made, so
a resume does not make another."""
from __future__ import annotations

import copy
import json
import logging
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

RECORD = "line_reworded.json"
ROOM_SECONDS = 20 * 60     # of a run's time that the writer, the fact checks and the new take may use


def asked_line(gate: Mapping[str, Any], beats: Sequence[Mapping[str, Any]], scenes: Sequence[Path],
               media: Sequence[Path]) -> dict[str, Any] | None:
    """The one line a refused plan has no photo for, and the topic's approved photos it does not show: {"beat" (from 1),
    "text", "unused"}. None where the plan gate names more than one line, another problem, or no photo is left."""
    again = {int(r["beat"]) for key in ("repeats", "crop_repeats") for r in gate.get(key) or []}
    holds = [[int(b) for b in h["beats"]] for h in gate.get("long_holds") or []]
    if not again and len(holds) == 1 and len(holds[0]) == 2:
        again = {holds[0][1]}
    if len(again) != 1:
        return None
    beat = next(iter(again))
    if any(beat not in h or len(h) < 2 for h in holds):
        return None
    return line_of(beat, beats, scenes, media)


def line_of(beat: int, beats: Sequence[Mapping[str, Any]], scenes: Sequence[Path], media: Sequence[Path]
            ) -> dict[str, Any] | None:
    """This beat's line and the photos left for it, as asked_line says them; None for the hook, or with none left."""
    from .scene_planner import picture_id, strong_shot
    if not 1 < beat <= len(beats):   # never the hook
        return None
    shown = {picture_id(Path(p)) for p in scenes}
    unused = [Path(p) for p in media if strong_shot(Path(p)) and picture_id(Path(p)) not in shown]
    return {"beat": beat, "text": str(beats[beat - 1].get("text") or ""), "unused": unused} if unused else None


def _tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", str(text or "").lower())


def sentence_of(narration: str, text: str) -> str:
    """The sentence of the narration that says most of a beat's words; "" when it does not say them."""
    from .prevoice_lines import sentences
    lines, beat = sentences(narration), _tokens(text)
    owner = [i for i, s in enumerate(lines) for _ in _tokens(s)]
    said = [t for s in lines for t in _tokens(s)]
    at = next((k for k in range(len(said) - len(beat) + 1) if beat and said[k:k + len(beat)] == beat), None)
    if at is None:
        return ""
    held = owner[at:at + len(beat)]
    return lines[max(sorted(set(held)), key=held.count)]


def brief(sentence: str, photos: Sequence[Mapping[str, str]]) -> str:
    """The writer's note."""
    return (f"One narration sentence has no picture: “{sentence}”. Say only this sentence again so that it names, in "
            "its first words, something one of the photos below shows. It must state the same verified facts, no more "
            "and no less, with every number, name and qualifier it has now and no other, at much the same length. "
            "Keep every other sentence word for word, and the title, the caption and the slides as they are. Photos: "
            + "; ".join(f"{i}. {p['text']}" for i, p in enumerate(photos, 1)) + ".")


def _caption(payload: Mapping[str, Any], share: str) -> str:
    """The caption as the writer wrote it: the pipeline's own credit lines out, its share line in."""
    from .credits import without_credit_lines
    from .script_engine import with_share_line
    return with_share_line(without_credit_lines(str(payload.get("caption") or "")), share)


def other_fields(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """The writer's fields, the narration and its trace aside, that `after` says otherwise."""
    from .models import ScriptPackage

    def plain(value: Any) -> Any:
        if isinstance(value, str):
            return " ".join(value.split())
        if isinstance(value, Mapping):
            return {k: plain(v) for k, v in value.items() if v is not None}
        return [plain(v) for v in value] if isinstance(value, (list, tuple)) else value
    share = str(before.get("caption_share") or "")
    was = {**before, "caption": _caption(before, share)}
    now = {**after, "caption": _caption(after, share)}
    return [k for k in ScriptPackage.model_fields if k not in ("narration_script", "sentence_trace")
            and (plain(was.get(k)) or None) != (plain(now.get(k)) or None)]


# Words that open a sentence and are no name, beside those the run's own texts write small
_OPENERS = {"above", "across", "after", "along", "although", "among", "around", "because", "before", "behind", "below",
            "beneath", "beside", "between", "beyond", "both", "despite", "down", "during", "even", "inside", "instead",
            "into", "just", "like", "near", "now", "once", "only", "out", "outside", "over", "since", "soon", "still",
            "such", "though", "through", "toward", "under", "until", "up", "upon", "while", "within", "without"}
# Words that turn or limit what a sentence states, beside its hedges
_LIMITS = re.compile(r"\b(?:not|no|never|none|neither|nor|without|hardly|only|at least|at most|more than|less than|"
                     r"fewer than|over|under|up to|may|might|could|legends?|legendary)\b")


def _names(sentence: str, texts: Sequence[str], facts: Sequence[str] = ()) -> set[str]:
    """The names in a sentence, its first word included unless that is plainly no name: written small somewhere in
    `texts` (the run's copy, its facts, the photos' descriptions), an opener, or a verb or adverb by its ending that
    `facts` never write large ("Beijing", "Sicily"). In doubt it is a name, so that a rewording that drops or brings one
    is refused."""
    from .prevoice_lines import _ENTITY_STOP, _bare, entities
    found = {w.lower() for w in entities(sentence)}
    first = next(iter(re.findall(r"[A-Za-z][A-Za-z'’-]*", sentence)), "")
    word = _bare(first).lower()
    if not first[:1].isupper() or first in _ENTITY_STOP or word in _OPENERS:
        return found
    small = {w.removesuffix("s") for t in texts for w in re.findall(r"(?<![\w'’-])[a-z][a-z'’-]*", t)}
    if word not in {w.lower() for t in texts for w in entities(t)} and (
            word.removesuffix("s") in small or (word.endswith(("ed", "ing", "ly")) and word not in {
                _bare(w).lower() for t in facts for w in re.findall(r"\b[A-Z][A-Za-z'’-]*", t)})):
        return found
    return found | {word}


def _numbers(sentence: str) -> tuple[Any, ...]:
    from .prevoice_lines import _NUMBER_WORDS, _figures
    return (_figures(sentence), Counter(w.lower() for w in _NUMBER_WORDS.findall(sentence)))


def _qualifiers(sentence: str) -> Counter[str]:
    """The words that weaken, limit or turn what a sentence states: its hedges (narrative_hedges), _LIMITS, and "cannot"
    or "didn't" as "not"."""
    from .narrative_hedges import markers
    said = re.sub(r"\bcan['’]t\b|\bcannot\b", "can not", " ".join(sentence.lower().split()))
    said = re.sub(r"\bwon['’]t\b", "will not", said)
    said = re.sub(r"n['’]t\b", " not", said)
    return Counter([m.lower() for m, _ in markers(sentence)] + _LIMITS.findall(said))


def _trace(payload: Mapping[str, Any], line: str) -> list[dict[str, Any]]:
    return [r for r in payload.get("sentence_trace") or [] if isinstance(r, dict)
            and _tokens(r.get("sentence") or "") == _tokens(line)]


def problem(before: Mapping[str, Any], after: Mapping[str, Any], sentence: str,
            texts: Sequence[str] = ()) -> tuple[str, str]:
    """(the sentence as it is said now, "") when `after` is `before` with only `sentence` said otherwise, stating the
    same: the same names, numbers, qualifiers and traced facts, none lost and none added; else ("", why it is not
    taken). `texts`: the fact sheet's statements and the photos' descriptions (_names)."""
    from . import prevoice_lines as pl
    was, now = str(before.get("narration_script") or ""), str(after.get("narration_script") or "")
    if after.get("origin") != before.get("origin"):
        return "", "the writer fell back to another script"
    if fields := other_fields(before, after):
        return "", f"it changed more than the narration ({', '.join(fields[:4])})"
    if changed := pl.other_lines_changed(was, now, [sentence]):
        return "", f"it changed another line too (“{pl.clip(changed[0], 60)}”)"
    old = {" ".join(s.split()) for s in pl.sentences(was)}
    new = [s for s in pl.sentences(now) if " ".join(s.split()) not in old]
    if len(new) != 1 or len(pl.sentences(now)) != len(pl.sentences(was)):
        return "", "it is not one sentence in place of one"
    if _numbers(sentence) != _numbers(new[0]):
        return "", "its numbers are not the same"
    if _qualifiers(sentence) != _qualifiers(new[0]):
        return "", "its qualifiers are not the same"
    known = [was, str(before.get("caption") or ""), *(str(c.get("body") or "") for c in
             before.get("carousel_slides") or [] if isinstance(c, dict)), *texts]
    names = _names(sentence, known, texts), _names(new[0], known, texts)
    if names[0] != names[1]:
        lost, came = sorted(names[0] - names[1]), sorted(names[1] - names[0])
        return "", " and ".join(w for w in (f"it lost {', '.join(lost)}" if lost else "",
                                            f"it added {', '.join(came)}" if came else "") if w)

    def facts(payload: Mapping[str, Any], line: str) -> tuple[set[str], set[str]]:
        rows = _trace(payload, line)
        return {str(i) for r in rows for i in r.get("fact_ids") or []}, {str(r.get("trace_type") or "") for r in rows}
    if facts(before, sentence) != facts(after, new[0]):
        return "", "it is not traced to the same facts"
    return new[0], ""


def with_sentence(before: Mapping[str, Any], after: Mapping[str, Any], sentence: str, new: str) -> dict[str, Any]:
    """The old script with that one sentence, its trace and the script stage's audits from the revision; every other
    field is the old one's own. It carries no fact review: that is made for this copy (main._verify_final_copy), by a
    provider that wrote neither the old script nor the sentence: both are its writers now."""
    from .script_engine import caption_break_record, models_note
    out = copy.deepcopy(dict(before))
    out["narration_script"] = str(after["narration_script"])
    rows = _trace(after, new)
    out["sentence_trace"] = [row for r in out.get("sentence_trace") or [] for row in (
        copy.deepcopy(rows) if isinstance(r, dict) and _tokens(r.get("sentence") or "") == _tokens(sentence) else [r])]
    if after.get("fact_audits"):
        out["fact_audits"] = copy.deepcopy(after["fact_audits"])
    out["word_count"] = len(out["narration_script"].split())
    out["caption_lint"] = {**caption_break_record(out["narration_script"], out.get("emphasis_words")),
                           "edit": (before.get("caption_lint") or {}).get("edit")}
    out.pop("fact_review", None)
    was, now = before.get("llm_models") or {}, after.get("llm_models") or {}
    if was or now:
        out["llm_models"] = {**copy.deepcopy(was), **copy.deepcopy(now)}
        for key in ("writer", "writer_named"):
            if both := list(dict.fromkeys([*(was.get(key) or []), *(now.get(key) or [])])):
                out["llm_models"][key] = both
        out.pop("models_note", None)
        if note := models_note(out["llm_models"]):
            out["models_note"] = note
    return out


def shown_by(verdicts: Sequence[Mapping[str, Any]] | None, sentence: str,
             photos: Sequence[Mapping[str, str]]) -> str:
    """The photo (its file) that shows the new sentence by prevoice_lines.judge's answer; "" when none does."""
    for v in verdicts or []:
        n = v.get("photo")
        if _tokens(v.get("sentence") or "") == _tokens(sentence) and v.get("kind") == "shown" \
                and isinstance(n, int) and 0 < n <= len(photos):
            return str(photos[n - 1]["file"])
    return ""


KEPT = "kept word for word"      # a record's outcome: no line of this run's script is ever said again
TAKEN = "taken"


def read(run_dir: Path) -> dict[str, Any]:
    """The run's record, {} when there is none. One that cannot be read counts as a try already made."""
    path = Path(run_dir) / RECORD
    if not path.exists():
        return {}
    try:
        said = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        said = None
    return said if isinstance(said, dict) and said else {"outcome": "unreadable"}


def record(run_dir: Path, **said: Any) -> None:
    """The attempt, written before it is made and again with its outcome; or that the script is kept (KEPT)."""
    (Path(run_dir) / RECORD).write_text(json.dumps({"at": datetime.now(UTC).isoformat(), **said}, indent=1,
                                                   ensure_ascii=False), encoding="utf-8", newline="\n")


def forget(run_dir: Path) -> None:
    """The try was not made after all: a provider outage stopped it."""
    (Path(run_dir) / RECORD).unlink(missing_ok=True)
