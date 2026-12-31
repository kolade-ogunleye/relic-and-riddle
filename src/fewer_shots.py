"""The last rung before a Reel's plan is refused (rc98): one shot fewer, the narration as it is.

A development run (26 December 2026) ended after its script, voice and music were paid for: ten photo beats, one line no
photo could show ("proved the peninsula was unbroken. Fellow Jesuit ..."), and the shot before held for 9.4 s. The
photos right for the lines before and after it had 11.4 s to fill and may fill 12. So the line needs no picture of its
own: the cut between its neighbours moves, on a word, and its words are said over them.

`recut` does that for each beat the plan gate names. It adds no picture, so none can be a wrong one. What each remaining
photo may be heard under:
- its own words, and more of a sentence it already stood under;
- the words after its own, within the hold limit: a shot held on claims nothing (the operator, 29 October 2026). Over
  more than SPILL_SECONDS of another sentence the light model is asked, and the cut that gets a yes comes first;
- the words before its own sentence, only where the light model says it shows its new line; when nobody could look, at
  most SPILL_SECONDS of them, and none that hold a name or a number. Never against a no."""
from __future__ import annotations

import itertools
import logging
import math
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from . import config, sentence_ends

log = logging.getLogger(__name__)

SHARED = "shared"          # an unshown line's "fallback": it is said over the shots beside it
WINDOW_MOST = 5            # shots one recut may touch, the one that goes included
SPILL_SECONDS = 1.5        # s of another sentence a photo may stand under with no look
OWN_SHARE = 0.5            # of its own line's time a shot keeps
ASK_MOST = 4               # recuts of one beat asked about


class _Shot(NamedTuple):
    old: int               # its beat before (from 0)
    first: int             # its words, as [first, end) offsets into the voiceover's
    end: int
    start: float
    stop: float
    needs: bool            # its new line needs a yes
    asks: bool             # it is asked about: a yes is better, without one it may stand
    blind: bool            # with nobody to ask it may stand


class _Cut(NamedTuple):
    cost: tuple[bool, int, float]   # a line that had its right photo loses it; the shots touched; the words moved
    gone: int              # the beat (from 0) that has no shot of its own any more
    first: int             # the first beat of the window
    shots: tuple[_Shot, ...]


def _sentences(words: Sequence[Mapping[str, Any]]) -> list[int]:
    """Each word's sentence, numbered."""
    out, n, raw = [], 0, [str(w["word"]) for w in words]
    for k, word in enumerate(raw):
        out.append(n)
        n += word.rstrip("\"'’”)] ")[-1:] in (".", "!", "?", "…") and not sentence_ends.inner_at(raw, k)
    return out


def _names(words: Sequence[Mapping[str, Any]], first: int, end: int) -> bool:
    """Whether these words hold a name or a number: a capital or a digit (a sentence's first word may be a name too)."""
    return any(c.isupper() or c.isdigit() for i in range(first, end) for c in str(words[i]["word"])[:2])


def _shot(old: int, was: tuple[int, int], now: tuple[int, int], times: tuple[float, float], fit: bool,
          at: Callable[[int], float], sentence: Sequence[int], words: Sequence[Mapping[str, Any]]
          ) -> tuple[_Shot, float] | None:
    """The shot of beat `old` with its new words, and what the change costs; None when it may not be."""
    first, end = now
    kept = at(min(end, was[1])) - at(max(first, was[0]))
    if kept < OWN_SHARE * (at(was[1]) - at(was[0])) - 1e-6:
        return None
    own = {sentence[i] for i in range(*was)}
    early = sum(at(i + 1) - at(i) for i in range(first, min(end, was[0])) if sentence[i] not in own)
    late = sum(at(i + 1) - at(i) for i in range(max(first, was[1]), end) if sentence[i] not in own)
    needs = early > 0 or (late > SPILL_SECONDS and not fit)   # a fill held on over a line it was not chosen for
    blind = late <= SPILL_SECONDS and early <= SPILL_SECONDS and not (early and _names(words, first, was[0]))
    return _Shot(old, first, end, *times, needs, needs or late > SPILL_SECONDS, blind), 2 * (early + late)


def _cuts(gone: int, plan: Any, limit: float, refused: list[str] | None = None,
          *, locked: set[int] | None = None) -> list[_Cut]:
    """Every way to give beat `gone`'s time to the photos beside it, the least change first. `refused` gets, for each
    window of shots that has none, why."""
    from .scene_planner import MIN_BEAT, spoken_wholes
    beats, words, spans, still, fits = plan
    wholes, sentence, found = spoken_wholes(words), _sentences(words), []

    def at(i: int) -> float:
        return float(words[i]["start"]) if i < len(words) else float(words[-1]["start"]) + float(words[-1]["dur"])
    for size in range(2, WINDOW_MOST + 1):
        for a in range(max(1, gone - size + 1), min(gone, len(beats) - size) + 1):   # never the hook
            window = range(a, a + size)
            start, stop = float(beats[a]["start"]), float(beats[a + size - 1]["end"])
            named, why = f"beats {a + 1}-{a + size}", refused if refused is not None else []
            if locked and locked.intersection(window):
                why.append(f"{named}: a selected photo must keep its own words")
                continue
            if moving := [i + 1 for i in window if not still[i]]:
                why.append(f"{named}: beat {' and '.join(map(str, moving))} is no photo")
                continue
            if silent := [i + 1 for i in window if not spans[i]]:
                why.append(f"{named}: beat {' and '.join(map(str, silent))} has no words")
                continue
            if stop - start > (size - 1) * limit + 1e-6:
                why.append(f"{named}: {stop - start:.1f} s for {size - 1} photo(s), {(size - 1) * limit:.1f} s at most")
                continue
            had, no_time = len(found), 0
            stay = [i for i in window if i != gone]
            least = [min(MIN_BEAT, float(beats[i]["end"]) - float(beats[i]["start"])) for i in stay]
            inside = [i for i in range(spans[a][0] + 1, spans[a + size - 1][1])
                      if not (i - 1 in wholes and wholes[i - 1][1] >= i)]
            for cuts in itertools.combinations(inside, size - 2):
                times = [start, *(at(c) for c in cuts), stop]
                lengths = [y - x for x, y in itertools.pairwise(times)]
                if any(x > limit + 1e-6 or x < m - 1e-6 for x, m in zip(lengths, least, strict=True)):
                    no_time += 1
                    continue
                edges = [spans[a][0], *cuts, spans[a + size - 1][1]]
                made = [_shot(old, spans[old], now, t, old in fits, at, sentence, words) for old, now, t in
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
            if len(found) == had:
                why.append(f"{named}: " + (f"no cut on a word leaves each photo {min(least):.1f} to {limit:.1f} s"
                                           if no_time == math.comb(len(inside), size - 2) else
                                           "every cut takes more than half of its own line from a photo"))
    return sorted(found, key=lambda c: c.cost)


def _named(gate: Mapping[str, Any]) -> list[list[int]]:
    """For each photo the gate says is shown twice or held over several beats: the beats (from 0) that may give way."""
    rows = [[r["beat"] - 1, r["first"] - 1] for key in ("repeats", "crop_repeats") for r in gate.get(key) or []]
    seen = {b for row in rows for b in row}
    rows += [[b - 1] for b in gate.get("weak") or []]
    rows += [[b - 1 for b in h["beats"][::-1]] for h in gate.get("long_holds") or []
             if len(h["beats"]) > 1 and not {b - 1 for b in h["beats"][1:]} & seen]
    return [[b for b in row if b > 0] for row in rows]


def _line(words: Sequence[Mapping[str, Any]], shot: _Shot) -> str:
    return " ".join(str(w["word"]) for w in words[shot.first:shot.end])


def _reasons(refused: Sequence[str]) -> str:
    """What `recut` refused, for the log: each reason once, with the shots or the cuts it was said of."""
    said: dict[str, list[str]] = {}
    for row in refused:
        what, _, why = row.partition(": ")
        said.setdefault(why, []).append(what)
    return "; ".join(f"{', '.join(dict.fromkeys(what))}: {why}" for why, what in said.items()) or "Nothing beside it"


def _said(cut: _Cut) -> str:
    """A cut as the log names it: its shots, with how long each would stay."""
    return "cut into " + " + ".join(f"beat {s.old + 1} for {s.stop - s.start:.1f} s" for s in cut.shots)


def recut(beats: list[dict[str, Any]], scenes: list[Path], durations: list[float], words: list[dict[str, Any]],
          fits: set[int], judge: Callable[..., dict[str, Any]], check: Callable[[Path, str], bool | None] | None = None,
          strict: bool = False, *, locked: set[int] | None = None
          ) -> tuple[list[dict[str, Any]], list[Path], list[float], list[int], list[dict[str, Any]]] | None:
    """The plan with every beat the gate names (a photo shown again, or held past the limit over several beats) given to
    the photos beside it: (beats, scenes, durations, where each old beat went, rows). None, and nothing changed, unless
    all of them could be. `fits`: the beats (from 0) whose photo was judged right for its line. `judge(beats, scenes,
    durations)`: the plan gate (reel_photo_coverage with crop_repeats). `check(photo, line)`: True, False or None
    (nobody could look). `strict`: only a cut no photo of which stays long into another sentence without a yes (for a
    plan the gate would pass: judge's "weak", details that only do no harm). A row: {"beat" (from 1, as it was), "line",
    "seconds", "over" (the shots, from 1 as they are now, that carry its words), "cuts" (s)}.
    `locked`: preserve the selected pictures and their word boundaries, even after earlier cuts renumber them."""
    from .scene_planner import _shot_kind, _spoken, _worded
    if config.VIDEO_WIDTH >= config.VIDEO_HEIGHT or not words or len({len(beats), len(scenes), len(durations)}) != 1:
        return None
    limit = config.REEL_PHOTO_HOLD_MAX
    beats, scenes, durations = [dict(b) for b in beats], [Path(p) for p in scenes], [float(d) for d in durations]
    where, fits, gone_rows = list(range(len(beats))), set(fits), []
    old_of = list(where)   # each shot's own beat before
    gate = judge(beats, scenes, durations)
    problems = len(_named(gate))
    if not problems:
        return None
    asked: dict[tuple[str, str], bool | None] = {}
    said_at: dict[int, list[int]] = {}   # the words of each beat that went

    def look(photo: Path, shot: _Shot) -> bool | None:
        key = (str(photo), _line(words, shot))
        if key not in asked:
            asked[key] = check(photo, key[1]) if check is not None else None
        return asked[key]

    while _named(gate):
        found = [_spoken(words, float(b["start"]), float(b["end"])) for b in beats]
        spans = [(f[0], f[-1] + 1) if f else None for f in found]
        plan = (beats, words, spans, [_shot_kind(p) is not None for p in scenes], fits)
        again = {row[0] for row in _named(gate) if row}   # the later gives way where neither line loses more
        refused: dict[int, list[str]] = {b: [] for row in _named(gate) for b in row}
        fixed = {i for i, old in enumerate(old_of) if locked and old in locked}
        options = sorted((c for b in refused for c in _cuts(b, plan, limit, refused[b], locked=fixed)),
                         key=lambda c: (c.cost[0], c.gone not in again, *c.cost[1:]))
        done, fallback, tried = None, None, 0
        for cut in options:
            sure = True
            if any(s.asks for s in cut.shots):
                if tried >= ASK_MOST:
                    refused[cut.gone].append(f"every other cut: not looked at, {ASK_MOST} were")
                    continue
                tried += 1
                said = [(s, look(scenes[s.old], s)) for s in cut.shots if s.asks]
                if noes := [(s, yes) for s, yes in said
                            if s.needs and yes is not True and not (yes is None and s.blind)]:
                    refused[cut.gone] += [f"{_said(cut)}: {scenes[s.old].name} "
                                          + ("does not show" if yes is False else "could not be looked at for")
                                          + f" “{_line(words, s)}”" for s, yes in noes]
                    continue
                sure = all(yes is True or s.needs for s, yes in said)
            a, size = cut.first, len(cut.shots) + 1
            made = [{**beats[s.old], "start": s.start, "end": s.stop, "text": _line(words, s),
                     "word_span": [s.first, s.end]} for s in cut.shots]
            if all("words" in b for b in made):
                made = _worded(made, words)
            trial = ([*beats[:a], *made, *beats[a + size:]], [*scenes[:cut.gone], *scenes[cut.gone + 1:]],
                     [*durations[:a], *(s.stop - s.start for s in cut.shots), *durations[a + size:]])
            after = judge(*trial)
            if len(_named(after)) < problems and len(after["problems"]) <= len(gate["problems"]):
                fallback = fallback or (cut, trial, after)
                if sure:   # else a photo stays long into another sentence without a yes: only where no cut does better
                    done = (cut, trial, after)
                    break
                refused[cut.gone].append(f"{_said(cut)}: a photo would stay over a sentence it does not show")
            else:
                refused[cut.gone].append(f"{_said(cut)}: the plan would still fail ({'; '.join(after['problems'])})")
        done = done or (None if strict else fallback)
        if done is None:
            for b, why in refused.items():   # rc100: a run ended here with no word of why
                log.info("Beat %d: its words cannot go to the photos beside it. %s.", b + 1, _reasons(why))
            return None
        cut, trial, gate = done
        old = beats[cut.gone]
        first, end = spans[cut.gone] or (0, 0)
        shares = [max(0, min(s.end, end) - max(s.first, first)) for s in cut.shots]
        most = cut.first + shares.index(max(shares))
        said_at[old_of[cut.gone]] = found[cut.gone]
        gone_rows.append({"beat": old_of.pop(cut.gone) + 1, "line": str(old.get("text") or ""),
                          "seconds": round(float(old["end"]) - float(old["start"]), 2),
                          "cuts": [round(s.start, 2) for s in cut.shots[1:]]})
        log.info("Beat %d: no shot of its own; its words are said over the shots beside it (%s), one shot fewer.",
                 cut.gone + 1, ", ".join(f"{scenes[s.old].name} {s.stop - s.start:.1f} s" for s in cut.shots))
        where = [most if w == cut.gone else w - (w > cut.gone) for w in where]
        fits = {f - (f > cut.gone) for f in fits if f != cut.gone}
        beats, scenes, durations = trial
        problems = len(_named(gate))
    for row in gone_rows:   # as the video now is: a later cut may have moved these words again
        gone = set(said_at[row["beat"] - 1])
        row["over"] = [i + 1 for i, b in enumerate(beats) if gone & set(_spoken(words, b["start"], b["end"]))]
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
