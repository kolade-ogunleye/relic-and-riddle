"""One line said again toward a photo the topic has, before a run is given up for that line (rc100).

A development run (Angkor, 27 December 2026) ended with its script, voice and music paid for: one line named a water
network no photo shows, the number card stood before it, and the shots after it had no time left (fewer_shots). Five
approved photos were unused. So, once in a run, that one sentence goes back to the writer to be said toward one of them.

What is taken is the same script with one other sentence that states the same facts: every other sentence word for word,
every number and name of the old one, the facts it was traced to, the fact checks passed again, and a photo that shows
it. Anything else, and the run ends as it would have. The attempt is recorded in the run's folder before it is made, so
a resume does not make another."""
from __future__ import annotations

import json
import logging
import re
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
    from .scene_planner import picture_id, strong_shot
    again = {int(r["beat"]) for key in ("repeats", "crop_repeats") for r in gate.get(key) or []}
    holds = [[int(b) for b in h["beats"]] for h in gate.get("long_holds") or []]
    if not again and len(holds) == 1 and len(holds[0]) == 2:
        again = {holds[0][1]}
    if len(again) != 1:
        return None
    beat = next(iter(again))
    if any(beat not in h or len(h) < 2 for h in holds) or not 1 < beat <= len(beats):   # never the hook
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
            "and no less, with every number, name and qualifier it has now, at about the same length. Keep every other "
            "sentence word for word, and the title, the caption and the slides as they are. The photos: "
            + "; ".join(f"{i}. {p['text']}" for i, p in enumerate(photos, 1)) + ".")


def problem(before: Mapping[str, Any], after: Mapping[str, Any], sentence: str) -> tuple[str, str]:
    """(the sentence as it is said now, "") when `after` is `before` with only `sentence` said otherwise and nothing
    of its facts lost; else ("", why it is not taken)."""
    from . import prevoice_lines as pl
    was, now = str(before.get("narration_script") or ""), str(after.get("narration_script") or "")
    if after.get("origin") != before.get("origin"):
        return "", "the writer fell back to another script"
    if changed := pl.other_lines_changed(was, now, [sentence]):
        return "", f"it changed another line too (“{pl.clip(changed[0], 60)}”)"
    old = {" ".join(s.split()) for s in pl.sentences(was)}
    new = [s for s in pl.sentences(now) if " ".join(s.split()) not in old]
    if len(new) != 1 or len(pl.sentences(now)) != len(pl.sentences(was)):
        return "", "it is not one sentence in place of one"
    if lost := pl.lost_facts(sentence, new[0]):
        return "", f"it lost {', '.join(lost[:4])}"

    def facts(payload: Mapping[str, Any], line: str) -> set[str]:
        return {str(i) for r in payload.get("sentence_trace") or [] if isinstance(r, dict)
                and _tokens(r.get("sentence") or "") == _tokens(line) for i in r.get("fact_ids") or []}
    if gone := facts(before, sentence) - facts(after, new[0]):
        return "", f"it no longer states {', '.join(sorted(gone))}"
    return new[0], ""


def shown_by(verdicts: Sequence[Mapping[str, Any]] | None, sentence: str,
             photos: Sequence[Mapping[str, str]]) -> str:
    """The photo (its file) that shows the new sentence by prevoice_lines.judge's answer; "" when none does."""
    for v in verdicts or []:
        n = v.get("photo")
        if _tokens(v.get("sentence") or "") == _tokens(sentence) and v.get("kind") == "shown" \
                and isinstance(n, int) and 0 < n <= len(photos):
            return str(photos[n - 1]["file"])
    return ""


def tried(run_dir: Path) -> bool:
    return (Path(run_dir) / RECORD).exists()


def record(run_dir: Path, **said: Any) -> None:
    """The attempt, written before it is made and again with its outcome."""
    (Path(run_dir) / RECORD).write_text(json.dumps({"at": datetime.now(UTC).isoformat(), **said}, indent=1,
                                                   ensure_ascii=False), encoding="utf-8", newline="\n")
