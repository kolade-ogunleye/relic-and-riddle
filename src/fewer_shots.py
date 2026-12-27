"""The last rung before a Reel's plan is refused (rc98): one shot fewer, the narration as it is.

A development run (26 December 2026) ended after its script, voice and music were paid for: ten photo beats, one line no
photo could show ("proved the peninsula was unbroken. Fellow Jesuit ..."), and the shot before held for 9.4 s. The
photos right for the lines before and after it had 11.4 s to fill and may fill 12. So the line needs no picture of its
own: the cut between its neighbours moves, on a word, and its words are said over them.

`recut` does that for each beat the plan gate names. It adds no picture, so none can be a wrong one. What each remaining
photo may be heard under:
- its own words, and more of a sentence it already stood under;
- the words after its own, within the hold limit: a shot held on claims nothing (the operator, 29 October 2026);
- the words before its own sentence, only where the light model says it shows its new line; when nobody could look, at
  most SPILL_SECONDS of them. Never against a no."""
from __future__ import annotations

import itertools
import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from . import config

log = logging.getLogger(__name__)

SHARED = "shared"          # an unshown line's "fallback": it is said over the shots beside it
WINDOW_MOST = 5            # shots one recut may touch, the one that goes included
SPILL_SECONDS = 1.5        # s of the sentence before that a photo may come in early for with no look
OWN_SHARE = 0.5            # of its own line's time a shot keeps
ASK_MOST = 4               # recuts of one beat asked about


class _Shot(NamedTuple):
    old: int               # its beat before (from 0)
    first: int             # its words, as [first, end) offsets into the voiceover's
    end: int
    start: float
    stop: float
    ask: bool              # its new line needs a yes
    early: float           # s of an earlier sentence it comes in for


class _Cut(NamedTuple):
    cost: tuple[bool, int, float]   # a line that had its right photo loses it; the shots touched; the words moved
    gone: int              # the beat (from 0) that has no shot of its own any more
    first: int             # the first beat of the window
    shots: tuple[_Shot, ...]


def _sentences(words: Sequence[Mapping[str, Any]]) -> list[int]:
    """Each word's sentence, numbered."""
    out, n = [], 0
    for w in words:
        out.append(n)
        n += str(w["word"]).rstrip("\"')\u201d ")[-1:] in (".", "!", "?")
    return out


def _shot(old: int, was: tuple[int, int], now: tuple[int, int], times: tuple[float, float], fit: bool,
          at: Callable[[int], float], sentence: Sequence[int]) -> tuple[_Shot, float] | None:
    """The shot of beat `old` with its new words, and what the change costs; None when it may not be."""
    first, end = now
    kept = at(min(end, was[1])) - at(max(first, was[0]))
    if kept < OWN_SHARE * (at(was[1]) - at(was[0])) - 1e-6:
        return None
    own = {sentence[i] for i in range(*was)}
    early = sum(at(i + 1) - at(i) for i in range(first, min(end, was[0])) if sentence[i] not in own)
    late = sum(at(i + 1) - at(i) for i in range(max(first, was[1]), end) if sentence[i] not in own)
    ask = early > 0 or (late > SPILL_SECONDS and not fit)   # a fill held on over a line it was not chosen for
    return _Shot(old, first, end, *times, ask, early), 2 * (early + late)


def _cuts(gone: int, plan: Any, limit: float) -> list[_Cut]:
    """Every way to give beat `gone`'s time to the photos beside it, the least change first."""
    from .scene_planner import MIN_BEAT, spoken_wholes
    beats, words, spans, still, fits = plan
    wholes, sentence, found = spoken_wholes(words), _sentences(words), []

    def at(i: int) -> float:
        return float(words[i]["start"]) if i < len(words) else float(words[-1]["start"]) + float(words[-1]["dur"])
    for size in range(2, WINDOW_MOST + 1):
        for a in range(max(1, gone - size + 1), min(gone, len(beats) - size) + 1):   # never the hook
            window = range(a, a + size)
            start, stop = float(beats[a]["start"]), float(beats[a + size - 1]["end"])
            if not all(still[i] and spans[i] for i in window) or stop - start > (size - 1) * limit + 1e-6:
                continue
            stay = [i for i in window if i != gone]
            least = [min(MIN_BEAT, float(beats[i]["end"]) - float(beats[i]["start"])) for i in stay]
            inside = [i for i in range(spans[a][0] + 1, spans[a + size - 1][1])
                      if not (i - 1 in wholes and wholes[i - 1][1] >= i)]
            for cuts in itertools.combinations(inside, size - 2):
                times = [start, *(at(c) for c in cuts), stop]
                lengths = [y - x for x, y in itertools.pairwise(times)]
                if any(x > limit + 1e-6 or x < m - 1e-6 for x, m in zip(lengths, least, strict=True)):
                    continue
                edges = [spans[a][0], *cuts, spans[a + size - 1][1]]
                made = [_shot(old, spans[old], now, t, old in fits, at, sentence) for old, now, t in
                        zip(stay, itertools.pairwise(edges), itertools.pairwise(times), strict=True)]
                if any(m is None for m in made):
                    continue
                ends = [str(words[c - 1]["word"])[-1:] for c in cuts]
                split = sum(e not in ".!?,;:" and (len(str(words[c - 1]["word"])) < 4 or any(
                    str(w["word"])[:1].isupper() for w in words[c - 1:c + 1]))   # after "the", or inside a name
                            for c, e in zip(cuts, ends, strict=True))
                cost = (sum(m[1] for m in made if m) + 0.3 * (max(lengths) - min(lengths))
                        - sum(1.5 if e in ".!?" else 0.8 if e in ",;:" else 0.0 for e in ends) + 0.8 * split)
                found.append(_Cut((gone in fits, size, cost), gone, a, tuple(m[0] for m in made if m)))
    return sorted(found, key=lambda c: c.cost)


def _named(gate: Mapping[str, Any]) -> list[list[int]]:
    """For each photo the gate says is shown twice or held over several beats: the beats (from 0) that may give way."""
    rows = [[r["beat"] - 1, r["first"] - 1] for key in ("repeats", "crop_repeats") for r in gate.get(key) or []]
    seen = {b for row in rows for b in row}
    rows += [[b - 1 for b in h["beats"][::-1]] for h in gate.get("long_holds") or []
             if len(h["beats"]) > 1 and not {b - 1 for b in h["beats"][1:]} & seen]
    return [[b for b in row if b > 0] for row in rows]


def _line(words: Sequence[Mapping[str, Any]], shot: _Shot) -> str:
    return " ".join(str(w["word"]) for w in words[shot.first:shot.end])


def recut(beats: list[dict[str, Any]], scenes: list[Path], durations: list[float], words: list[dict[str, Any]],
          fits: set[int], judge: Callable[..., dict[str, Any]], check: Callable[[Path, str], bool | None] | None = None,
          ) -> tuple[list[dict[str, Any]], list[Path], list[float], list[int], list[dict[str, Any]]] | None:
    """The plan with every beat the gate names (a photo shown again, or held past the limit over several beats) given to
    the photos beside it: (beats, scenes, durations, where each old beat went, rows). None, and nothing changed, unless
    all of them could be. `fits`: the beats (from 0) whose photo was judged right for its line. `judge(beats, scenes,
    durations)`: the plan gate (reel_photo_coverage with crop_repeats). `check(photo, line)`: True, False or None
    (nobody could look). A row: {"beat" (from 1, as it was), "line", "seconds", "over" (the shots, from 1 as they are
    now, that carry its words), "cuts" (s)}."""
    from .scene_planner import _shot_kind, _spoken, _worded
    if config.VIDEO_WIDTH >= config.VIDEO_HEIGHT or not words or len({len(beats), len(scenes), len(durations)}) != 1:
        return None
    limit = config.REEL_PHOTO_HOLD_MAX
    beats, scenes, durations = [dict(b) for b in beats], [Path(p) for p in scenes], [float(d) for d in durations]
    where, fits, gone_rows = list(range(len(beats))), set(fits), []
    gate = judge(beats, scenes, durations)
    problems = len(_named(gate))
    if not problems:
        return None
    asked: dict[tuple[str, str], bool | None] = {}

    def right(photo: Path, shot: _Shot) -> bool:
        key = (str(photo), _line(words, shot))
        if key not in asked:
            asked[key] = check(*(photo, key[1])) if check is not None else None
        return asked[key] is True or (asked[key] is None and shot.early > 0 and shot.early <= SPILL_SECONDS)

    while _named(gate):
        found = [_spoken(words, float(b["start"]), float(b["end"])) for b in beats]
        spans = [(f[0], f[-1] + 1) if f else None for f in found]
        plan = (beats, words, spans, [_shot_kind(p) is not None for p in scenes], fits)
        again = {row[0] for row in _named(gate) if row}   # the later gives way where neither line loses more
        options = sorted((c for b in {b for row in _named(gate) for b in row} for c in _cuts(b, plan, limit)),
                         key=lambda c: (c.cost[0], c.gone not in again, *c.cost[1:]))
        done, tried = None, 0
        for cut in options:
            if any(s.ask for s in cut.shots):
                if tried >= ASK_MOST:
                    continue
                tried += 1
                if not all(right(scenes[s.old], s) for s in cut.shots if s.ask):
                    continue
            a, size = cut.first, len(cut.shots) + 1
            made = [{**beats[s.old], "start": s.start, "end": s.stop, "text": _line(words, s),
                     "word_span": [s.first, s.end]} for s in cut.shots]
            if all("words" in b for b in made):
                hook = beats[1].get("hook")
                made = _worded([{}, *made] if False else made, words)
                for b in made:
                    b.pop("hook", None)
                if a == 1 and hook is not None:
                    made[0]["hook"] = hook
            trial = ([*beats[:a], *made, *beats[a + size:]], [*scenes[:cut.gone], *scenes[cut.gone + 1:]],
                     [*durations[:a], *(s.stop - s.start for s in cut.shots), *durations[a + size:]])
            after = judge(*trial)
            if len(_named(after)) < problems and len(after["problems"]) <= len(gate["problems"]):
                done = (cut, trial, after)
                break
        if done is None:
            return None
        cut, trial, gate = done
        old, line = beats[cut.gone], [s for s in cut.shots]
        first, end = spans[cut.gone] or (0, 0)
        shares = [max(0, min(s.end, end) - max(s.first, first)) for s in line]
        most = cut.first + shares.index(max(shares))
        gone_rows.append({"beat": where.index(cut.gone) + 1, "line": str(old.get("text") or ""),
                          "seconds": round(float(old["end"]) - float(old["start"]), 2),
                          "over": [cut.first + i for i, n in enumerate(shares) if n],
                          "cuts": [round(s.start, 2) for s in cut.shots[1:]]})
        log.info("Beat %d: no shot of its own; its words are said over the shots beside it (%s), one shot fewer.",
                 cut.gone + 1, ", ".join(f"{scenes[s.old].name} {s.stop - s.start:.1f} s" for s in cut.shots))
        where = [most if w == cut.gone else w - (w > cut.gone) for w in where]
        fits = {f - (f > cut.gone) for f in fits if f != cut.gone}
        beats, scenes, durations = trial
        problems = len(_named(gate))
    for row in gone_rows:   # numbered as the video now is
        row["over"] = sorted({b + 1 for b in row["over"]})
    return beats, scenes, durations, where, gone_rows


def shared_report(fit: dict[str, Any], where: list[int], beats: list[dict[str, Any]], scenes: list[Path],
                  rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The fit report (scene_planner.fit_to_lines) after `recut`, in its numbering: nothing said of a shot that went
    stays but its line, unshown, which the shots beside it now carry (SHARED)."""
    from .scene_planner import remap_beats
    gone = {r["beat"]: r for r in rows}
    lists = ("swapped", "graphic", "held", "related", "unshown", "tiers", "generated", "illustration_skipped",
             "references_not_shown", "stand_in", "crop_check", "kept_fallback")
    out = {**fit, **{k: [r for r in fit[k] if k == "unshown" or r.get("beat") not in gone] for k in lists
                     if fit.get(k)},
           "fits": [b for b in fit.get("fits") or [] if b not in gone]}
    unshown = []
    for r in out.get("unshown") or []:
        r = dict(r)
        if r.get("beat") in gone:
            r["fallback"] = SHARED
            for key in ("hold_refused", "unused_own", "stand_in_refusals", "filled_by", "related"):
                r.pop(key, None)
        unshown.append(r)
    out["unshown"] = unshown
    out = remap_beats(out, where, scenes, keys=lists)
    drifts = [i for i in fit.get("macro_drifts") or [] if i + 1 not in gone and 0 <= i < len(where)]
    if "macro_drifts" in fit:
        out["macro_drifts"] = sorted({where[i] for i in drifts})
    out["shared"] = rows
    return out
