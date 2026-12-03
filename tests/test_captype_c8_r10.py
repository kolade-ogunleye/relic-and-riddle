"""Freeze cycle 8, stream captype round 10 (lander rulings on the re-review REVIEW-captype-c8-r2, R2-R4; 2026-12-02).

Counted over the 37 real dev narrations (the round-3 corpus fixture), as the composer delivers them:
- R2: a hedge of the composer's hedge list (video_composer.HEDGE_PHRASES) bonds to its figure like a unit: no burst
  parts them (Hal Saflieni: OF APPROXIMATELY | 7,000 INDIVIDUALS), and the composer's figure_split record is at the
  base's or below.
- R3: one closed-word list (video_composer.caption_closed_end) for the composer and the counters, the hedges in it.
- R4: no one-word burst is a closed word (Richat: AT 40 KILOMETRES | ACROSS,), and a measure keeps its dimension word."""
import pytest

import test_captype_c8_r3_2026_12_01 as r3
from src import video_composer as vc

BASE_FIGURE_SPLIT = 4   # the composer's own figure_split record at base (1a29f7ac), 9:16, the reviewer's collector


def _flat(run: str, wide: bool) -> list[tuple[tuple[str, ...], list]]:
    return [(raw, rows) for raw, rows, *_ in r3._delivered(run, wide)[0]]


def _is_figure(word: str) -> bool:
    return vc._is_figure_at([vc._norm(word)], 0)


def _hedge_end(words: list[str]) -> bool:
    toks = [vc._norm(w) for w in words]
    return not vc._ends_clause(words[-1]) and any(tuple(toks[-len(h):]) == h for h in vc.HEDGE_PHRASES)


def test_the_closed_word_list_is_one_and_holds_the_hedges():
    for word in ("approximately", "nearly", "roughly", "almost", "about", "over", "some", "around"):
        assert vc.never_end_end(word) and vc.caption_closed_end([word, "x"], 0), word
    assert not vc.never_end_end("estimated")          # a participle: AN ESTIMATED is read by the hedge row instead
    # a measure's dimension word is no closed end; the same word as a preposition still is
    assert not vc.caption_closed_end(["at", "40", "kilometres", "across", "though"], 3)
    assert vc.caption_closed_end(["40", "kilometres", "across", "the", "desert"], 2)
    assert vc.caption_closed_word("across,") and vc.caption_closed_word("approximately")


@pytest.mark.parametrize("wide", r3.RATIOS)
def test_no_burst_parts_a_hedge_from_its_figure_on_the_dev_corpus(wide):
    parted = []
    for run in r3.RUNS:
        bursts = _flat(run, wide)
        for (raw, _), (nxt, _) in zip(bursts, bursts[1:]):
            if _is_figure(nxt[0]) and _hedge_end(list(raw)):
                parted.append(f"{run}: {' '.join(raw)} | {' '.join(nxt)}")
    assert parted == []


def test_a_row_parts_a_hedge_from_its_figure_only_in_the_ruled_hedge_row():
    """Inside one burst both rows are read at once; the only hedge|figure row seam is the ruled hedge row: the hedge
    (and its lead-in) alone on row 1, its figure opening row 2 with its unit or the noun it counts."""
    words = {w for h in vc.HEDGE_PHRASES for w in h}
    other = []
    for run in r3.RUNS:
        for raw, rows in _flat(run, False):
            if len(rows) == 2 and _is_figure(rows[1][0]) and _hedge_end(list(rows[0])):
                lead = 0   # the hedge's lead-in: a preposition and/or an article (ACROSS AN ESTIMATED / 144-FOOT)
                while lead < min(2, len(rows[0]) - 1) and vc._norm(rows[0][lead]) not in words and (
                        vc._is_preposition(rows[0][lead]) or vc._bare(rows[0][lead]) in vc._ARTICLES):
                    lead += 1
                if len(rows[0]) < 2 or any(vc._norm(w) not in words for w in rows[0][lead:]) or len(rows[1]) < 2:
                    other.append(f"{run}: {' / '.join(' '.join(r) for r in rows)}")
    assert other == []


def test_hal_saflieni_keeps_approximately_with_7000():
    bursts = [" / ".join(" ".join(r) for r in rows) for _, rows in _flat("run_hal_saflieni_hypogeum_1792949304", False)]
    assert "of approximately / 7,000 individuals," in bursts, bursts
    assert not any(b.endswith("approximately") for b in bursts)


def test_the_composer_figure_split_record_is_at_the_base_or_below():
    total = 0
    for run in r3.RUNS:
        words, emphasis = r3._words(run)
        vc._reel_caches_clear()
        phrases = vc.caption_phrases([dict(w) for w in words], emphasis, widescreen=False)
        total += len(vc.figure_split_cuts(phrases))
    assert total <= BASE_FIGURE_SPLIT, total


@pytest.mark.parametrize("wide", r3.RATIOS)
def test_no_one_word_burst_is_a_closed_word_and_a_measure_keeps_its_dimension_word(wide):
    alone, parted = [], []
    for run in r3.RUNS:
        bursts = _flat(run, wide)
        for k, (raw, _) in enumerate(bursts):
            if len(raw) == 1 and k + 1 < len(bursts) and vc.caption_closed_word(raw[0]):
                alone.append(f"{run}: {raw[0]}")
            if k + 1 < len(bursts) and vc.dimension_after_measure(list(raw) + [bursts[k + 1][0][0]], len(raw)):
                parted.append(f"{run}: {' '.join(raw)} | {bursts[k + 1][0][0]}")
    assert alone == [] and parted == [], (alone, parted)
    if not wide:
        texts = [" ".join(raw) for raw, _ in _flat("run_richat_structure_sahara_eye_1792740961_long", False)]
        assert any(t.endswith("40 kilometres across,") for t in texts), texts
