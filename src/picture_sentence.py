"""Locate the complete sentences that are being spoken while a picture is on screen."""

import json
from pathlib import Path
from typing import Any

WORDS_FILE = "words.json"
Plan = list[dict[str, Any]]


def _plain(text: str) -> str:
    return " ".join(text.split())


def neighbors(lines: list[str], first: int, past: int) -> str:
    """Only the neighboring sentences for this specific occurrence in the checked narration."""
    return "\n".join(part for part in (
        f"Sentence {first + 1}" if lines.count(lines[first]) > 1 else "",
        "Before: " + lines[first - 1] if first else "",
        "After: " + lines[past] if past < len(lines) else "") if part)


def read_plan(run_dir: Path) -> tuple[Plan, Plan]:
    """Use the verified words. A pre-voice record may add its decisions only to the same script in order."""
    from .prevoice_lines import RECORD_FILE, sentences

    try:
        raw = json.loads((run_dir / RECORD_FILE).read_text(encoding="utf-8"))
        rows, photos = raw.get("verdicts"), raw.get("photos")
    except (OSError, ValueError, AttributeError):
        rows, photos = None, None
    if not isinstance(photos, list) or not all(isinstance(p, dict) for p in photos):
        photos = []
    if not isinstance(rows, list) or not all(isinstance(v, dict) and isinstance(v.get("sentence"), str)
                                             and v["sentence"].strip() for v in rows):
        rows = []
    try:
        verified = json.loads((run_dir / "verified_script.json").read_text(encoding="utf-8"))
        narration = verified.get("narration_script")
    except FileNotFoundError:
        return rows, photos
    except (OSError, ValueError, AttributeError):
        return [], []
    if not isinstance(narration, str) or not narration.strip():
        return [], []
    lines = sentences(narration)
    if [_plain(line) for line in lines] == [_plain(v["sentence"]) for v in rows]:
        return rows, photos
    return [{"sentence": line, "visual": "named_subject", "script_only": True} for line in lines], []


def identify(folder: Path | None, sentence: str) -> str:
    """Give a pronoun or an unnamed object its neighbors. Never inherit a neighbor's visual verdict."""
    if folder is None or not sentence:
        return ""
    rows, _ = read_plan(Path(folder))
    lines = [_plain(row["sentence"]) for row in rows]
    target = _plain(sentence)
    spans = []
    for i, line in enumerate(lines):
        text = line
        end = i + 1
        while len(text) < len(target) and end < len(lines) and target.startswith(text + " "):
            text += " " + lines[end]
            end += 1
        if text == target:
            spans.append((i, end))
    if len(spans) != 1:
        return ""
    return neighbors(lines, *spans[0])


def _norm(text: object) -> str:
    return " ".join("".join(c.lower() if c.isalnum() else " " for c in str(text or "")).split())


def _voice_words(run_dir: Path) -> list[str] | None:
    try:
        words = json.loads((Path(run_dir) / WORDS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(words, list) or not all(isinstance(w, dict) and isinstance(w.get("word"), str) for w in words):
        return None
    return [w["word"] for w in words]


def _occurrences(seq: list[str], part: list[str]) -> int:
    n = len(part)
    return sum(seq[i:i + n] == part for i in range(len(seq) - n + 1)) if n else 0


def _untimed_measurement(tokens: list[str]) -> bool:
    """The timing service may omit a figure and its unit. Missing prose is not the same recording."""
    units = {"mm", "cm", "m", "km", "mi", "ft", "in", "g", "kg", "lb", "lbs", "oz", "yd", "mph", "kmh"}
    numbers = tokens[:-1] if tokens and tokens[-1] in units else tokens
    return bool(numbers) and all(n.isdecimal() for n in numbers)


def _earliest(script: list[str], voice: list[str]) -> list[int]:
    """Leftmost script positions of all spoken tokens in order."""
    positions: list[int] = []
    for index, token in enumerate(script):
        if len(positions) == len(voice):
            break
        if token == voice[len(positions)]:
            positions.append(index)
    return positions


def _voice_to_script(script: list[str], voice: list[str]) -> dict[int, int]:
    """Voice token position -> script token position, only where the alignment is certain: the identity when the
    two token streams are equal; otherwise only inside matching blocks whose tokens occur exactly once in each
    stream (a dropped or respoken word, e.g. a number the voice timeline leaves out, leaves its neighbourhood
    unplaced: no guess)."""
    if script == voice:
        return {i: i for i in range(len(voice))}
    from difflib import SequenceMatcher
    out: dict[int, int] = {}
    for tag, a, end, b, stop in SequenceMatcher(None, script, voice, autojunk=False).get_opcodes():
        part = script[a:end]
        if tag == "equal":
            if _occurrences(script, part) == 1 and _occurrences(voice, part) == 1:
                out.update({b + i: a + i for i in range(stop - b)})
        elif tag != "delete" or not _untimed_measurement(part):
            # Shared phrases cannot establish that a stale or abridged recording follows this script.
            return {}
    # A unique matching block can end in the same figure that starts the next sentence.
    # Reject any token that could occupy another position, even inside that block.
    left = _earliest(script, voice)
    right = _earliest(script[::-1], voice[::-1])
    if len(left) != len(voice) or len(right) != len(voice):
        return {}
    return {i: j for i, j in out.items() if left[i] == j == len(script) - 1 - right[-i - 1]}


def _tokens(lines: list[str]) -> tuple[list[str], list[int]]:
    tokens: list[str] = []
    owner: list[int] = []
    for i, line in enumerate(lines):
        part = _norm(line).split()
        tokens.extend(part)
        owner.extend([i] * len(part))
    return tokens, owner


def _unique_start(tokens: list[str], part: list[str]) -> int | None:
    if not part or _occurrences(tokens, part) != 1:
        return None
    return next(i for i in range(len(tokens)) if tokens[i:i + len(part)] == part)


def _start(beat: dict[str, Any], part: list[str], voice: list[str], offsets: list[int],
           alignment: dict[int, int]) -> int | None:
    span = beat.get("word_span")
    if not (part and isinstance(span, (list, tuple)) and len(span) == 2
            and all(type(n) is int for n in span) and 0 <= span[0] < span[1] < len(offsets)):
        return None
    lo, hi = offsets[span[0]], offsets[span[1]]
    if voice[lo:hi] != part:
        return None
    start = alignment.get(lo)
    if start is None or any(alignment.get(pos) != start + pos - lo for pos in range(lo, hi)):
        return None
    return start


def positions(lines: list[str], words: list[str], beats: Plan, *, for_picture: bool) -> list[tuple[int, ...]]:
    """The complete ordered sentence indices for each shot."""
    return [tuple(dict.fromkeys(s)) for s in word_owners(lines, words, beats, for_picture=for_picture)]


def word_owners(lines: list[str], words: list[str], beats: Plan, *, for_picture: bool) -> list[tuple[int, ...]]:
    """One sentence index per aligned token, or () where there is no certain match.

    A missing span permits a unique whole-word match only for a picture look. Never repair a bad span
    by searching the text. Reconstruction permission takes neither text guesses nor pronunciation changes.
    """
    literal, owners = _tokens(lines)
    voice: list[str] = []
    offsets = [0]
    for word in words:
        voice.extend(_norm(word).split())
        offsets.append(len(voice))
    script = literal
    if for_picture and voice != literal:
        from .audio_engine import normalize_speech_text
        spoken, spoken_owners = _tokens([normalize_speech_text(line) for line in lines])
        if spoken == voice:
            script, owners = spoken, spoken_owners
    alignment = _voice_to_script(script, voice)
    if voice and not alignment:
        return [()] * len(beats)
    result: list[tuple[int, ...]] = []
    for beat in beats:
        part = _norm(beat.get("text")).split() if isinstance(beat, dict) else []
        if for_picture and part and "word_span" not in beat:
            start = _unique_start(script, part)
        else:
            start = _start(beat, part, voice, offsets, alignment) if part else None
        result.append(tuple(owners[start:start + len(part)]) if start is not None else ())
    return result
