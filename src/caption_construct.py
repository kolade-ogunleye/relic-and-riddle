"""Freeze cycle 8, stream captype (panel 9 class 3; brief STREAMS_CYCLE8 "Stream captype" item 1): the 9:16 caption
breaker builds PHRASES FIRST, so a row fault is never formed (operator decision 2026-12-01: redesign by construction).

The cycle 1-7 builder formed bursts, then searched each for a legal row break, then repaired the ones it could not set
(re-cut, strand move, row rung, forced break), and the composer logged what was left (`composer_line_defect`): each new
narration found the next case. Here the order is reversed, and the faults are excluded before any burst exists:

1. Every word boundary of the narration is classed ONCE (boundary_classes):
   - HARD: inside a bond no line or burst may part: a proper name, a figure with its unit, a hedge with its figure, a
     range, a keep-together group, an atomic pair, a key term with its hedge (the existing bond predicates, unchanged);
   - SEAM: a ruled row seam: a range's joiner (BETWEEN 94 / AND 104), a multi-word hedge above its figure and unit
     (MORE THAN / 590 SQUARE FEET), an attribution hedge before its claim. A ROW may break there; a burst may not;
   - GLUE: a closed-class word (article, preposition, conjunction such as WHEN, auxiliary, pronoun) before the word it
     opens. Never a row end; a burst end only where nothing else is legal (recorded);
   - WEAK: inside a noun or verb phrase: a pre-modifier, a possessive or a hyphenated measure before its noun, a
     modifier and its noun, an adverb and its participle. A row may break there at a cost, a burst at a higher one;
   - FREE: a phrase boundary, ranked by strength (clause punctuation, before a closed word, neutral).
   So the phrases are the runs between FREE boundaries: WHEN KÖNIGSBERG CASTLE, MORE THAN 590 SQUARE FEET, AN
   ORIGINAL STONE MOSAIC.
2. A burst is a run of words. Its form at the clip's size is, in order: ONE line where its ink fits the budget within
   one burst's caps; else TWO rows broken at a phrase boundary, each row two words or more and within one burst's caps,
   both inside the ink budget and the plate inside the caption band; else one rung under the clip's size (the ruled
   per-burst step, at most CAPTION_FORCED_RUNG_MAX a clip, never under the burst's floor). A row never ends on a closed
   word or inside a bond, at any cost. A row of ONE word is built only where every construction without it is worse
   at a higher tier, only of a content word, and recorded ("lone_row", with the reason read from the construction:
   why_kept).
3. The bursts of each sentence are chosen by one dynamic programme, lexicographic in TIERS (round 3, ranked): a
   figure parted from its unit, a burst under the dwell, a name parted, a figure parted from its hedge, a closed word
   ending a burst, a one-word row (round 4: a word that must stand alone is its own burst), a name across the rows of
   one burst, a range or keep-together group cut at its joiner, a one-word burst, a phrase parted, a step under the
   clip's size; then a soft cost (one line before two rows,
   strong cuts, balanced rows, no clause straddled). Timing is the composer's own (burst_timings, per burst), so the
   dwell is met by construction.
4. The clip's ONE size (lander ruling 2026-11-26, unchanged) is the largest CAPTION_LADDER rung whose construction is
   fault-free for CAPTION_CLIP_MAJORITY of its bursts with at most CAPTION_FORCED_RUNG_MAX one rung under it, else the
   rung with the fewest faulted bursts: the ladder step belongs to the clip (no pumping).

Measurement stays a check (composer_line_defect, the row records), never a search: no pass re-cuts what this built.
"""
from __future__ import annotations

from typing import Any, NamedTuple

FREE, WEAK, GLUE, SEAM, HARD = 0, 1, 2, 3, 4
CLASS_NAMES = {FREE: "free", WEAK: "weak", GLUE: "glue", SEAM: "seam", HARD: "hard"}
CONSTRUCT_RULE = ("caption breaker by construction (freeze cycle 8, operator decision 2026-12-01): bursts are built "
                  "from whole phrases; a burst is one line at the clip's size, else two rows broken at a phrase "
                  "boundary with two words or more on each row, else one rung under the clip's size (at most two a "
                  "clip); a row never ends on a closed word or inside a bond; a one-word row only where every other "
                  "construction leaves a burst under 0.8 s (recorded); a phrase parted across bursts only where no "
                  "construction holds it (recorded)")
WINDOW_WORDS = 10          # the longest burst the programme considers (two rows of one burst's caps, plus the extra)
COST_BURST = 1.0           # each burst: fewer, fuller bursts where the rest is equal
COST_TWO_ROWS = 1.5        # a two-row plate over a one-line plate (the plate keeps its height where it can)
COST_JOINED = 2.0          # a burst past one burst's caps (two rows each within the caps)
COST_STRADDLE = 1.0        # clause punctuation inside a burst
COST_PAUSE_INSIDE = 1.5    # a voiced pause after clause punctuation inside a burst (the cut belongs there)
COST_FAST = 4.0            # prefer a readable alternative even when it takes another line
COST_IMBALANCE = 1.0       # per budget width of difference between the two rows
CUT_COST = {"clause": 0.0, "opener": 0.5, "neutral": 1.2}
ROW_COST = {"clause": 0.0, "opener": 0.3, "neutral": 0.8, "seam": 0.6, "weak": 2.0, "name": 3.0}
# Round 3 (lander rulings on the independent review, F1-F3): the tiers are ranked, not one weight for every bond. A
# figure never leaves its unit (unit); then the dwell, a gate (short: no burst under CAPTION_SPLIT_MIN_S); then the
# bonds by rank: a name or key term (name), a figure with its hedge or an attribution with its claim (figure), a
# keep-together group or a range at its joiner (seam); then a closed word ending a burst (glue: a burst end is a line
# end to the viewer); then a one-word burst inside a sentence (oneword); then a one-word row (lone), a phrase parted
# (weak) and a step under the clip's size (step).
# Round 4 (lander ruling on round 3: one-word rows at or below the base's 96, 0 wherever a legal alternative exists;
# the cycle-8 brief: never a one-word row unless the burst is one word): a one-word row ranks above a name across rows,
# a seam cut and a one-word burst, so a word that must stand alone stands as its own burst. Measured on the 37 dev
# runs (fast.py, round 4): a word alone, as a row or a burst, cannot fall under about 135 while the closed-word burst
# ends stay at 8 (the lone tier merged with the one-word burst tier gives 138), so the one-word rows go 138 -> 94 and
# the one-word bursts 1 -> 44 (words alone 139 -> 138). Round 5 (lander ruling on round 4: one system): round 3's
# order (a one-word row beside a row of two) is no longer a runtime option.
# rc90: a measure on two rows, its figure above its whole unit (OR 2,500 / SQUARE METERS,) or its hedge above it (OR
# ABOUT / 13 CENTIMETERS,), only where it sets in no other form (video_composer.measure_row_legal): both rows are on
# screen at once, so it ranks as lead_rows does, under every cut that parts the measure in time or ends a burst on a
# closed word
TIERS = ("unit", "short", "name", "figure", "glue", "lead_rows", "measure_rows", "lone", "name_rows", "seam", "oneword",
         "weak", "step")
# Round 11a (lander ruling on round 10: articles and prepositions bond forward to their noun phrase): a burst cut after a
# preposition (HOUSED INSIDE | THE CATHERINE PALACE,) parts it from its object in time; where the prepositional phrase
# sets on no single row, the burst takes the preposition at the end of row 1 above its noun phrase on row 2, both on
# screen at once (video_composer.lead_in_row_legal), ranked under a closed burst end ("glue") and over every other
# fault, so it is built only where it removes a closed burst end
# Round 10 (re-review R2/R4): a hedge with its figure (OF APPROXIMATELY | 7,000) and a measure with its dimension word
# (40 KILOMETRES | ACROSS) are parted across bursts at the unit's rank: never to meet the dwell (a ruled hedge ROW, both
# rows on screen at once, stays a seam)
BOND_TIER = {"unit": "unit", "name": "name", "key_term": "name", "figure": "figure", "hedge": "unit",
             "hedge_figure": "unit", "hedge_quantity": "unit", "dimension": "unit",
             "claim": "figure", "keep_together": "seam", "atomic": "seam", "range_seam": "seam"}
COST_WIDE_LENGTH = 0.35    # 16:9: per word away from CAPTION_WIDE_TARGET_WORDS


class Form(NamedTuple):
    kind: str            # "one" or "two"
    k: int               # line 1 is the first k words ("two")
    size: int            # px
    cost: float          # the form's soft cost
    joined: bool = False  # past one burst's caps (two rows each within them)
    tag: str = ""        # "step" (one rung under the clip's size), "shrunk" (one word under the line), ""
    lone: bool = False   # a row of one word (built only for the dwell)


def _vc():
    from . import video_composer as vc
    return vc


def _raw(words: list[Any]) -> list[str]:
    return [str(w.get("word", "")) if isinstance(w, dict) else str(w) for w in words]


def _closes(word: str) -> bool:
    vc = _vc()
    return bool(vc.CLAUSE_PUNCT.search(word) or vc.TERMINAL_PUNCT.search(word))


def _hedge_seam(raw: list[str], k: int) -> bool:
    """Whether boundary k is the seam between a hedge of two words or more and its figure: a multi-word hedge (MORE
    THAN | 590), or a one-word hedge with the article or preposition leading into it (AN ESTIMATED | 720, FROM
    NEARLY | 1,090: the ruled hedge row, lander follow-up 2026-11-27)."""
    vc = _vc()
    toks = [vc._norm(w) for w in raw]
    if k + 1 >= len(raw) or not any(c.isdigit() for c in raw[k + 1]):
        return False
    for h in vc.HEDGE_PHRASES:
        lo = k + 1 - len(h)
        if lo >= 0 and tuple(toks[lo:k + 1]) == h:
            return len(h) > 1 or (lo >= 1 and not _closes(raw[lo - 1]) and (
                vc._bare(raw[lo - 1]) in vc._ARTICLES or vc._is_preposition(raw[lo - 1])))
    return False


def _hedge_row(shown: list[str], k: int) -> bool:
    """The ruled hedge row (round 2 rule 2): a multi-word hedge alone on row 1 above its figure with its unit on row 2
    (video_composer._hedge_line_legal), the unit also inside a hyphenated measure (AN ESTIMATED / 144-FOOT DOME)."""
    vc = _vc()
    if vc._hedge_line_legal(list(shown), k):
        return True
    if not 2 <= k < len(shown) or not vc.HYPHEN_MEASURE.match(shown[k].strip("\"'“”‘’()[]")):
        return False
    words = {w for h in vc.HEDGE_PHRASES for w in h}
    # the hedge's lead-in: an article, a preposition, or a preposition and its article (round 4, the Gol hook's
    # ACROSS AN ESTIMATED / 144-FOOT MASONRY: the hedge row whole, never ESTIMATED | 144-FOOT across bursts)
    lead = 0
    if vc._is_preposition(shown[0]) and len(shown) > 2 and vc._bare(shown[1]) in vc._ARTICLES:
        lead = 2
    elif vc._bare(shown[0]) in vc._ARTICLES or vc._is_preposition(shown[0]):
        lead = 1
    if lead and not (lead < k and vc._norm(shown[lead]) in words):
        lead = 0
    return not any(vc._norm(w) not in words or vc._ends_clause(w) for w in shown[lead:k]) and not any(
        vc._ends_clause(w) for w in shown[:lead + 1])


def boundary_classes(words: list[Any], emphasis: list[str] | None = None) -> list[tuple[int, str]]:
    """(class, reason) for each boundary k (between word k and word k + 1) of the narration, read once."""
    vc = _vc()
    raw = _raw(words)
    n = len(raw)
    dict_words = [w if isinstance(w, dict) else {"word": str(w)} for w in words]
    hard: dict[int, str] = {}

    def mark(ks, why: str) -> None:
        for k in ks:
            if 0 <= k < n - 1 and k not in hard:
                hard[k] = why
    mark(vc.name_bonds(raw), "name")
    # round 3 (F9): an acronym leading a capitalised name is part of it (UNESCO WORLD HERITAGE): name_bonds reads
    # title-case runs only
    mark({k for k in range(n - 1) if len(vc._bare(raw[k])) >= 2 and raw[k].strip("\"'“”‘’(),.;:").isupper()
          and raw[k].strip("\"'“”‘’(),.;:").isalpha() and not _closes(raw[k]) and raw[k + 1][:1].isupper()}, "name")
    mark(vc.unit_links(raw), "unit")
    mark({k - 1 for k in vc._line_policy.keep_together(raw)}, "keep_together")
    mark({k for k in range(n - 1) if vc._is_atomic_boundary(raw[k], raw[k + 1])}, "atomic")
    mark(vc.emphasis_bonds(dict_words, emphasis), "key_term")
    # round 3 (F2): whatever bond holds it, a figure (or its scale word) before its unit is the unit bond, the top rank
    # (104 | MILLION YEARS, 41.75 | METRES): a figure never parts from its unit, across rows or bursts
    lp = vc._line_policy
    unit_words = lp.UNITS | lp.SCALE_WORDS | lp.AREA_WORDS | lp.ERAS
    for k in list(hard):
        left = vc._bare(raw[k])
        if (any(c.isdigit() for c in raw[k]) or left in lp.SCALE_WORDS or left in lp.AREA_WORDS) and (
                vc._bare(raw[k + 1]) in unit_words):
            hard[k] = "unit"
    bonds = vc.caption_bonds(raw)
    claims = vc.claim_bonds(raw)
    seams = {k - 1 for k in vc._line_policy.range_seams(raw)}
    # a proper name past one burst's width (video_composer.name_bonds drops it: PODKAMENNAYA TUNGUSKA RIVER) is still a
    # name by its shape (line_policy.name_bonds): rows may part it, a burst cut there is a parted phrase
    long_names = {k - 1 for k in vc._line_policy.name_bonds(raw)}
    hedged = vc.hedge_figure_links(raw)
    dims = vc.dimension_links(raw)
    out: list[tuple[int, str]] = []
    for k in range(n - 1):
        w, nxt = raw[k], raw[k + 1]
        if k in seams:
            out.append((SEAM, "range_seam"))
        elif _hedge_seam(raw, k) and not _closes(w):
            out.append((SEAM, "hedge"))
        elif k in hedged:
            out.append((HARD, "hedge_figure"))
        elif vc._bare(w) in vc.CAPTION_HEDGE_WORDS and vc.hedge_quantity(nxt) and not _closes(w):
            out.append((SEAM, "hedge_quantity"))   # round 10: NEARLY / ONE-THIRD: a row may part them, a burst not
        elif k in dims:
            out.append((SEAM, "dimension"))   # round 10 (R4): rows may part a measure and its dimension word; bursts not
        elif k in claims:
            out.append((SEAM, "claim"))
        elif k in hard:
            out.append((HARD, hard[k]))
        elif k in bonds:
            out.append((HARD, "figure"))
        elif vc.caption_closed_end(raw, k) or vc.existential_there(raw, k):
            out.append((GLUE, "closed_word"))
        elif _closes(w):
            out.append((FREE, "clause"))
        elif k in long_names:
            out.append((WEAK, "long_name"))
        elif vc._dangles(w):
            out.append((WEAK, "pre_modifier"))
        elif vc.noun_phrase_cut(raw, k) is not None:
            out.append((WEAK, "phrase_unit"))
        elif vc._attributive_end(raw, k):
            out.append((WEAK, "attributive"))
        elif vc.never_end_end(nxt) or vc._line_policy.is_function(nxt):
            out.append((FREE, "opener"))
        else:
            out.append((FREE, "neutral"))
    return out


class _Run:
    """One narration's construction state at one clip size: the words, their boundary classes and the cached forms."""

    def __init__(self, words: list[dict[str, Any]], classes: list[tuple[int, str]], size: int):
        vc = _vc()
        self.vc = vc
        self.words = words
        self.raw = _raw(words)
        self.classes = classes
        self.size = size
        self.step = vc._rung_below(size)
        self.budget = vc._ink_budget()
        self.band = vc._caption_band_height()
        self.timed = all("start" in w for w in words)
        self.forms: dict[tuple[int, int], Form | None] = {}
        self.costs: dict[tuple[int, int, int, int], tuple | None] = {}
        self.banned_cuts: set[int] = set()                # round 3: the counterfactual (why_kept): no burst ends here
        self.banned_bursts: set[tuple[int, int]] = set()  # ... and no such burst

    # -- forms -------------------------------------------------------------------------------------------------------
    def _row_ok(self, shown: list[str], size: int) -> bool:
        vc = self.vc
        return (len(shown) <= vc.MAX_BURST_WORDS + vc.CAPTION_BOND_EXTRA_WORDS
                and len(" ".join(shown)) <= vc.MAX_BURST_CHARS + vc.CAPTION_BOND_EXTRA_CHARS
                and vc._caption_ink_width(shown, size) <= self.budget)

    def _closed(self, word: str, k: int | None = None) -> bool:
        """A closed word (the one list: video_composer.caption_closed_end, with its place k where known)."""
        vc = self.vc
        if k is not None and (vc.dimension_after_measure(self.raw, k) or vc.dimension_after_pair(self.raw, k)):
            return False
        return vc.never_end_end(word) or vc._bare(word) in vc.FUNCTION_WORDS

    def form_at(self, i: int, j: int, size: int, lone: bool = False, bond_rows: bool = False,
                lead_rows: bool = False, measure_rows: bool = False) -> Form | None:
        """The burst words i..j-1 at `size`: one line, else two legal rows of two words or more each (with `lone`:
        rows of which one is a single content word, for the dwell; with `bond_rows`: a proper name parted across the
        rows, the last resort before a name is parted across bursts); None where no such form sets."""
        vc = self.vc
        raw = self.raw[i:j]
        shown = vc._phrase_words(raw)
        n = j - i
        bonded = n > 1 and all(self.classes[q][0] >= SEAM for q in range(i, j - 1))
        wcap = vc.MAX_BURST_WORDS + (vc.CAPTION_BOND_EXTRA_WORDS if bonded else 0)
        ccap = vc.MAX_BURST_CHARS + (vc.CAPTION_BOND_EXTRA_CHARS if bonded else 0)
        chars = len(" ".join(shown))
        if not lone and vc._caption_ink_width(shown, size) <= self.budget and (n == 1 or (n <= wcap and chars <= ccap)):
            return Form("one", 0, size, 0.0)
        if n < 2 or not vc._two_line_clears_graphics(size):
            return None
        best = None
        ks = range(1, n) if lone or measure_rows else range(2, n - 1)
        for k in ks:
            if lone and not (k == 1 or k == n - 1):
                continue
            cls, why = self.classes[i + k - 1]
            # (the preposition's boundary: a closed word, or the lead-in bond into a name or figure: lead_in_bonds)
            lead = lead_rows and cls in (GLUE, HARD) and vc.lead_in_row_legal(list(shown), k)
            if lead_rows and not lead:
                continue
            above = measure_rows and vc.measure_row_legal(list(shown), k)
            if measure_rows and not above:
                continue
            if above:
                cost = ROW_COST["seam"]   # rc90: measure_row_legal
            elif lead:
                cost = ROW_COST["weak"]   # round 11a: a preposition above its noun phrase (lead_in_row_legal)
            elif cls == FREE:
                cost = ROW_COST[why]
            elif cls == SEAM:
                if why == "hedge" and not _hedge_row(shown, k):
                    continue
                cost = ROW_COST["seam"]
            elif cls == WEAK:
                cost = ROW_COST["weak"]   # a modifier and its noun on two rows (both on screen at once)
            elif cls == HARD and why in ("name", "key_term") and bond_rows:
                cost = ROW_COST["name"]   # last resort: a name or key term too wide for a row, on two rows
            else:
                continue   # never a row ending on a closed word or inside any other bond
            if self._closed(raw[k - 1], i + k - 1) and not (cls == SEAM and why == "hedge") and not (
                    vc.hedge_above_quantity(list(raw), k)) and not lead and not above:
                # whatever the class: a row never ends on a closed word (the ruled hedge row aside; round 10: a one-word
                # hedge above the quantity it hedges, BEEN NEARLY / ONE-THIRD LARGER, rows as before the hedges joined
                # the closed list, which is for burst ends)
                continue
            if lone:
                single, at = (raw[0], i) if k == 1 else (raw[-1], j - 1)
                if self._closed(single, at):
                    continue   # a closed word never stands alone on a row
            a = vc._line_shown(shown, k)[:k]
            b = shown[k:]
            if not (self._row_ok(a, size) and self._row_ok(b, size)):
                continue
            if vc._caption_two_line_geometry([a, b], size)[1] > self.band:
                continue
            wa, wb = vc._caption_ink_width(a, size), vc._caption_ink_width(b, size)
            cost += COST_TWO_ROWS + COST_IMBALANCE * abs(wa - wb) / self.budget
            joined = n > wcap or chars > ccap
            cost += COST_JOINED if joined else 0.0
            if best is None or cost < best.cost:
                best = Form("two", k, size, cost, joined, "measure_rows" if above else "lead_rows" if lead else
                            "name_rows" if cls == HARD else "",
                            lone)
        return best

    def form(self, i: int, j: int) -> Form | None:
        """The burst's form: at the clip's size, else one rung under it (never under its floor), else (a single word)
        shrunk to the line, else with a one-word row (dwell only, ranked by the programme); None where none sets."""
        key = (i, j)
        if key in self.forms:
            return self.forms[key]
        vc = self.vc
        got = self.form_at(i, j, self.size)
        multi = j - i > 1
        if got is None and multi and self.step is not None and self.step >= vc.burst_floor(self.raw[i:j]):
            low = self.form_at(i, j, self.step)
            if low is not None:
                got = low._replace(tag="step")
        if got is None and not multi:
            px = min(self.size - 1, vc._caption_fit_size(self.raw[i:j]))
            got = Form("one", 0, px, 0.0, False, "shrunk")
        if got is None and multi:
            got = self.form_at(i, j, self.size, lone=True)
        if got is None and multi:   # never a name across rows with a word alone (INSIDE THE CATHERINE / PALACE)
            got = self.form_at(i, j, self.size, bond_rows=True)
        if got is None and multi:   # round 11a: a preposition above its noun phrase (lead_in_row_legal)
            got = self.form_at(i, j, self.size, lead_rows=True)
        if got is None and multi:   # rc90: a measure on two rows (measure_row_legal)
            got = self.form_at(i, j, self.size, measure_rows=True)
        self.forms[key] = got
        return got

    # -- timing ------------------------------------------------------------------------------------------------------
    def on_screen(self, i: int, j: int) -> float:
        """How long burst words i..j-1 stay up when the next burst opens at word j (burst_timings for one burst,
        dwell on, the first frame whole for the opening burst as compose_video asks for 9:16)."""
        vc = self.vc
        if not self.timed:
            return 99.0
        lead = vc.CAPTION_LEAD_FRAMES / vc.VIDEO_FPS
        ws = self.words
        first = float(ws[i]["start"])
        last_end = vc._word_end(ws[j - 1])
        show = max(0.0, first - lead)
        reveal_last = max(show, float(ws[j - 1]["start"]) - lead)
        if i == 0 and first - lead <= vc.CAPTION_FIRST_FRAME_WHOLE_S + 1e-9:
            show, reveal_last = 0.0, 0.0
        if j < len(ws):
            next_first = float(ws[j]["start"])
            next_show = max(0.0, next_first - lead)
            hide = last_end + vc.CAPTION_PAUSE_TAIL if next_first - last_end > vc.CAPTION_PAUSE_GAP else next_show
            hide = min(hide, next_show)
        else:
            next_show = None
            hide = last_end + 0.10
        phrase = ws[i:j]
        need = max(vc.reading_need(phrase), vc.CAPTION_MIN_ON_SCREEN_S, vc.cps_need(phrase),
                   vc.CAPTION_DIGIT_MIN_S if vc._has_figure(phrase) else 0.0)
        if hide - show < need:
            hide = show + need if next_show is None else max(hide, min(show + need, next_show))
        want = reveal_last + vc.CAPTION_DWELL_AFTER_LAST_S
        if hide < want:
            hide = want if next_show is None else max(hide, min(want, next_show))
        hide = max(hide, reveal_last + 0.02)
        return hide - show

    # -- costs -------------------------------------------------------------------------------------------------------
    def burst_cost(self, i: int, j: int, lo: int, hi: int) -> tuple | None:
        """TIERS counts and the soft cost of burst words i..j-1 inside the span lo..hi-1, its own cut (after word j-1)
        included; None where the burst has no form."""
        key = (i, j, lo, hi)
        if key in self.costs:
            return self.costs[key]
        vc = self.vc
        form = self.form(i, j)
        if form is None:
            self.costs[key] = None
            return None
        tiers = dict.fromkeys(TIERS, 0)
        soft = COST_BURST + form.cost
        if j < hi:   # the cut after the burst (a span's end is a sentence's end: no cut cost)
            cls, why = self.classes[j - 1]
            if cls in (HARD, SEAM):
                # a bond parted across bursts weighs twice a name set on two rows read at once
                tiers[BOND_TIER.get(why, "seam")] += 2
            elif cls == GLUE:
                tiers["glue"] += 1
            elif cls == WEAK:
                tiers["weak"] += 1
            else:
                soft += CUT_COST[why]
                if vc._pause_break(self.words, j - 1):
                    soft -= 0.5
            if cls in (HARD, SEAM) and self._closed(self.raw[j - 1], j - 1) and not _closes(self.raw[j - 1]):
                tiers["glue"] += 1   # a bond cut on a closed word (94 AND | 104) also leaves the word ending a burst
        if j - i == 1 and hi - lo > 1:
            tiers["oneword"] += 1   # a one-word burst inside a sentence (a one-word sentence is its own burst)
            if vc.caption_closed_word(self.raw[i]) and not vc.dimension_after_pair(self.raw, i):
                tiers["glue"] += 1   # round 10 (R4): a closed word alone (ACROSS,) is a closed burst end to the viewer
        for k in range(i, j - 1):
            if _closes(self.raw[k]):
                soft += COST_STRADDLE
                if self.timed and vc._pause_break(self.words, k):
                    soft += COST_PAUSE_INSIDE
        seconds = self.on_screen(i, j)
        tiers["short"] = int(seconds < vc.CAPTION_SPLIT_MIN_S - 1e-6)
        # On timed Reels a short phrase may rush by while its neighbour
        # has ample time. Prefer a better division of the same spoken words
        # after all the grammar, dwell and sizing tiers. Keep the actual
        # reveal times and the independent delivered-rate checks intact.
        if self.timed and not isinstance(self, _WideRun) and seconds > 0:
            chars = len(" ".join(vc._phrase_words(self.words[i:j])))
            excess = chars / seconds - vc.CAPTION_MAX_CPS
            if excess > 1e-7:
                soft += COST_FAST + min(10.0, excess) ** 2
            # A settled opening shows *all* its words at time zero. Joining
            # another line can improve its average rate at the expense of
            # showing the punchline seconds before it is spoken. Count each
            # extra second of preview like one fast burst.
            if i == 0:
                lead = vc.CAPTION_LEAD_FRAMES / vc.VIDEO_FPS
                if float(self.words[0]["start"]) - lead <= vc.CAPTION_FIRST_FRAME_WHOLE_S + 1e-9:
                    early = float(self.words[j - 1]["start"]) - vc.CAPTION_FIRST_FRAME_WHOLE_S
                    soft += COST_FAST * max(0.0, early)
        tiers["lone"] = (int(form.k == 1) + int(form.k == j - i - 1)) if form.lone else 0   # each one-word row
        tiers["name_rows"] = int(form.tag == "name_rows")   # a name set across the two rows of one burst
        tiers["lead_rows"] = int(form.tag == "lead_rows")   # round 11a: a preposition above its noun phrase
        if form.tag == "measure_rows":   # rc90: a measure on two rows, a word alone on one of them the heavier
            tiers["measure_rows"] = 1 + int(vc.measure_row_lone(self.raw[i:j], form.k))
        tiers["step"] = int(form.tag == "step")
        got = tuple(tiers[t] for t in TIERS) + (soft,)
        self.costs[key] = got
        return got

    def span(self, lo: int, hi: int) -> tuple[tuple, list[tuple[int, int]]]:
        """The best bursts of words lo..hi-1 (one sentence) and their summed cost."""
        zero = (0,) * len(TIERS) + (0.0,)
        best: dict[int, tuple[tuple, list[tuple[int, int]]] | None] = {hi: (zero, [])}
        for i in range(hi - 1, lo - 1, -1):
            cand = None
            for j in range(i + 1, min(hi, i + WINDOW_WORDS) + 1):
                if (j < hi and j in self.banned_cuts) or (i, j) in self.banned_bursts:
                    continue
                rest = best.get(j)
                if rest is None:
                    continue
                c = self.burst_cost(i, j, lo, hi)
                if c is None:
                    continue
                total = tuple(a + b for a, b in zip(c, rest[0]))
                total = total[:-1] + (round(total[-1], 6),)
                if cand is None or total < cand[0]:
                    cand = (total, [(i, j)] + rest[1])
            best[i] = cand
        got = best[lo]
        if got is None:   # unreachable: every single word has a form; kept as a guard
            raise RuntimeError("caption construction found no form for a sentence")
        return got


def why_kept(run: _Run, lo: int, hi: int, chosen: tuple, tier: str, cuts: set[int] = frozenset(),
             bursts: set[tuple[int, int]] = frozenset()) -> str:
    """Round 3 (F9, a record reason true for the case): the reason a recorded fault stands, read from the
    construction itself: the best construction of the sentence without it (no burst ending at `cuts`, none of
    `bursts`), and the first tier it would make worse; or, where that construction holds as many faults of the same
    `tier`, that no construction of the sentence avoids one. Nothing is re-cut: the record only."""
    saved = run.banned_cuts, run.banned_bursts
    run.banned_cuts, run.banned_bursts = set(cuts), set(bursts)
    try:
        alt = run.span(lo, hi)[0]
    except RuntimeError:
        return "no other construction of the sentence sets"
    finally:
        run.banned_cuts, run.banned_bursts = saved
    own = TIERS.index(tier)
    if alt[own] >= chosen[own] and all(alt[n] == chosen[n] for n in range(own)):
        return f"no construction of the sentence has fewer {tier} faults at the line budget"
    for n, name in enumerate(TIERS):
        if alt[n] != chosen[n]:
            more = alt[n] > chosen[n]
            return (f"every other construction of the sentence is worse at a higher rank: {name} "
                    f"{chosen[n]} -> {alt[n]}" if more else f"ranked: {name} {chosen[n]} -> {alt[n]}")
    return "every other construction ties on the tiers; the soft cost decides"


class _WideRun(_Run):
    """The 16:9 construction (freeze cycle 8: one mechanism for both ratios): a burst is ONE line (a 16:9 burst never
    breaks), within CAPTION_WIDE_MAX_WORDS and inside the line (_fits_wide; a bonded group past the characters, as
    the cycle 1-7 builder allowed a name); fuller bursts near CAPTION_WIDE_TARGET_WORDS read as sentences do. The
    same boundary classes and tiers decide where each burst ends."""

    def __init__(self, words: list[dict[str, Any]], classes: list[tuple[int, str]], max_width: int):
        super().__init__(words, classes, _vc().FONT_SIZE)
        self.max_width = max_width
        self.step = None

    def form(self, i: int, j: int) -> Form | None:
        key = (i, j)
        if key in self.forms:
            return self.forms[key]
        vc = self.vc
        n = j - i
        bonded = n > 1 and all(self.classes[q][0] >= SEAM for q in range(i, j - 1))
        got = None
        if n == 1 or (n <= vc.CAPTION_WIDE_MAX_WORDS
                      and vc._fits_wide(self.raw[i:j], self.max_width,
                                        max_chars=None if bonded else vc.CAPTION_WIDE_MAX_CHARS)):
            got = Form("one", 0, self.size, COST_WIDE_LENGTH * abs(n - vc.CAPTION_WIDE_TARGET_WORDS))
        self.forms[key] = got
        return got

    def on_screen(self, i: int, j: int) -> float:
        """burst_timings for one 16:9 burst (no dwell, no whole first frame: a documentary line appears with its
        narration)."""
        vc = self.vc
        if not self.timed:
            return 99.0
        lead = vc.CAPTION_LEAD_FRAMES / vc.VIDEO_FPS
        ws = self.words
        first = float(ws[i]["start"])
        last_end = vc._word_end(ws[j - 1])
        show = max(0.0, first - lead)
        reveal_last = max(show, float(ws[j - 1]["start"]) - lead)
        if j < len(ws):
            next_first = float(ws[j]["start"])
            next_show = max(0.0, next_first - lead)
            hide = last_end + vc.CAPTION_PAUSE_TAIL if next_first - last_end > vc.CAPTION_PAUSE_GAP else next_show
            hide = min(hide, next_show)
        else:
            next_show = None
            hide = last_end + 0.10
        phrase = ws[i:j]
        need = max(vc.reading_need(phrase), vc.CAPTION_MIN_ON_SCREEN_S, vc.cps_need(phrase))
        if hide - show < need:
            hide = show + need if next_show is None else max(hide, min(show + need, next_show))
        hide = max(hide, reveal_last + 0.02)
        return hide - show


def sentence_spans(words: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """(lo, hi) of each sentence: every new sentence starts a new burst."""
    vc = _vc()
    out, lo, raw = [], 0, _raw(words)
    for k in range(len(words)):
        if vc.ends_sentence_at(raw, k):
            out.append((lo, k + 1))
            lo = k + 1
    if lo < len(words):
        out.append((lo, len(words)))
    return out


class Trial(NamedTuple):
    size: int
    total: tuple          # TIERS counts and the soft cost, summed
    cuts: list            # (i, j) of each burst
    run: _Run
    faulted: int          # bursts with any tier fault but a step


def clip_size_pick(trials: list[Trial]) -> Trial:
    """The clip's ONE size from the per-rung constructions: the largest rung at which at least CAPTION_CLIP_MAJORITY
    of the bursts are built with no fault and at most CAPTION_FORCED_RUNG_MAX bursts step one rung under it (the
    ruling of 2026-11-26 read on the bursts as constructed); where no rung reaches it, the rung with the fewest faulted
    bursts, the larger on a tie."""
    vc = _vc()
    step = TIERS.index("step")
    # round 4 (pinned cases: DIVERS FOUND / THE HAL | SAFLIENI HYPOGEUM, a name parted, and WHERE THE | PHARAOHS
    # REST, a closed-word burst end, both to keep 80 px): the gate and bond tiers down to a closed-word burst end (a
    # unit or name parted, a burst under the dwell, a figure from its hedge, ruling F3's closed end "0 wherever a legal
    # alternative exists") are never traded for size: a rung qualifies only with the fewest of them any rung reaches
    gate = TIERS.index("glue") + 1
    least = min(t.total[:gate] for t in trials)
    for t in trials:   # CAPTION_LADDER order: the largest first
        if t.total[:gate] == least and t.total[step] <= vc.CAPTION_FORCED_RUNG_MAX and t.cuts and (
                1 - t.faulted / len(t.cuts) >= vc.CAPTION_CLIP_MAJORITY - 1e-9):
            return t
    return min(trials, key=lambda t: (t.total[:gate], t.faulted, t.total[step] > vc.CAPTION_FORCED_RUNG_MAX, -t.size))


def construct(words: list[dict[str, Any]], emphasis: list[str] | None = None,
              wide_max: int | None = None) -> tuple[list[list[dict[str, Any]]], dict[tuple, tuple], dict]:
    """The clip's bursts, each burst's form {raw words: (kind, k, size)} and the clip's record. With `wide_max`: the
    16:9 one-line bursts inside that plate width (_WideRun)."""
    vc = _vc()
    words = list(words)
    if not words:
        return [], {}, {"px": vc.FONT_SIZE, "rule": CONSTRUCT_RULE, "trials": {}, "under": [], "steps": [],
                        "two_line": [], "parted": [], "short": [], "lone_row": [], "name_rows": [],
                        "closed_end": [], "one_word_burst": [], "lead_rows": [], "measure_rows": []}
    classes = boundary_classes(words, emphasis)
    spans = sentence_spans(words)
    span_of = {i: (lo, hi) for lo, hi in spans for i in range(lo, hi)}
    step = TIERS.index("step")
    trials = []
    for size in ((vc.FONT_SIZE,) if wide_max is not None else vc.CAPTION_LADDER):
        run = _Run(words, classes, size) if wide_max is None else _WideRun(words, classes, wide_max)
        total = (0,) * len(TIERS) + (0.0,)
        cuts: list[tuple[int, int]] = []
        for lo, hi in spans:
            cost, got = run.span(lo, hi)
            total = tuple(a + b for a, b in zip(total, cost))
            cuts += got
        faulted = sum(any(c for n, c in enumerate(run.burst_cost(i, j, *span_of[i])[:len(TIERS)]) if n != step)
                      for i, j in cuts)
        trials.append(Trial(size, total, cuts, run, faulted))
    pick = clip_size_pick(trials)
    size, run = pick.size, pick.run
    bursts = [words[i:j] for i, j in pick.cuts]
    forms: dict[tuple, tuple] = {}
    under, steps, two_line, parted, short, lone = [], [], [], [], [], []
    name_rows, closed_end, one_word, lead_rows, measure_rows = [], [], [], [], []
    chosen = {sp: run.span(*sp)[0] for sp in spans}
    for i, j in pick.cuts:
        lo, hi = span_of[i]
        f = run.form(i, j)
        raw = tuple(run.raw[i:j])
        forms[raw] = (f.kind, f.k, f.size)
        text = " ".join(raw[:f.k]) + " / " + " ".join(raw[f.k:]) if f.kind == "two" else " ".join(raw)
        at = round(float(words[i].get("start", 0.0)), 2)
        if f.tag == "step":
            row = {"text": " ".join(vc._phrase_words(list(raw))), "px": f.size, "clip_px": size,
                   "rule": CONSTRUCT_RULE, "why": "no legal form at the clip's size; legal one rung under"}
            steps.append(row)
            under.append(dict(row))
        elif f.tag == "shrunk":
            under.append({"text": " ".join(vc._phrase_words(list(raw))), "px": f.size})
        if f.kind == "two":
            two_line.append({"text": " ".join(raw), "why": [f.tag if f.tag.endswith("_rows") else
                                                            "lone_row" if f.lone else
                                                            "joined" if f.joined else "phrase_rows"]})
        # round 3 (F9): each recorded fault names the reason it stands, read from the construction (why_kept)
        if f.tag == "name_rows":
            name_rows.append({"at": at, "text": text, "rule": CONSTRUCT_RULE,
                              "why": why_kept(run, lo, hi, chosen[(lo, hi)], "name_rows", bursts={(i, j)})})
        if f.tag == "lead_rows":
            lead_rows.append({"at": at, "text": text, "rule": CONSTRUCT_RULE,
                              "why": why_kept(run, lo, hi, chosen[(lo, hi)], "lead_rows", bursts={(i, j)})})
        if f.tag == "measure_rows":
            measure_rows.append({"at": at, "text": text, "rule": CONSTRUCT_RULE,
                              "why": why_kept(run, lo, hi, chosen[(lo, hi)], "measure_rows", bursts={(i, j)})})
        if f.lone:
            lone.append({"at": at, "text": text, "rule": CONSTRUCT_RULE,
                         "why": why_kept(run, lo, hi, chosen[(lo, hi)], "lone", bursts={(i, j)})})
        if j - i == 1 and hi - lo > 1:
            one_word.append({"at": at, "text": text, "rule": CONSTRUCT_RULE,
                             "why": why_kept(run, lo, hi, chosen[(lo, hi)], "oneword", bursts={(i, j)})})
        if j < hi and run._closed(run.raw[j - 1], j - 1) and not _closes(run.raw[j - 1]):
            closed_end.append({"at": at, "text": text, "next": " ".join(run.raw[j:j + 3]), "rule": CONSTRUCT_RULE,
                               "why": why_kept(run, lo, hi, chosen[(lo, hi)], "glue", cuts={j})})
        if j < len(words):
            cls, why = run.classes[j - 1]
            if cls != FREE:
                parted.append({"at": at, "text": text, "next": " ".join(run.raw[j:j + 3]),
                               "class": CLASS_NAMES[cls], "bond": why})
        if run.on_screen(i, j) < vc.CAPTION_SPLIT_MIN_S - 1e-6:
            short.append({"at": at, "text": text, "on_screen_s": round(run.on_screen(i, j), 2)})
    record = {"px": size, "rule": CONSTRUCT_RULE,
              "trials": {str(t.size): {**{name: t.total[n] for n, name in enumerate(TIERS)},
                                       "soft": round(t.total[-1], 2), "bursts": len(t.cuts), "faulted": t.faulted}
                         for t in trials},
              "under": under, "steps": steps, "two_line": two_line, "parted": parted, "short": short,
              "lone_row": lone, "name_rows": name_rows, "closed_end": closed_end, "one_word_burst": one_word,
              "lead_rows": lead_rows, "measure_rows": measure_rows}
    return bursts, forms, record
