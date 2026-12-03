"""Freeze cycle 8, stream captype item 1 (panel 9 class 3; operator decision 2026-12-01, redesign by construction).

The 9:16 caption breaker builds phrases first (src/caption_construct.py): a row never ends on a closed word or inside
a bond, no row is one word unless that is the only way to keep a burst on screen for the dwell (recorded), the clip's
one size steps down the ladder before a phrase is broken, and composer_line_defect is empty because no faulted row is
ever formed. The 16:9 bursts are built by the same construction, one line each. Each guard here fails when the
construction is reverted (CAPTION_PHRASE_FIRST = False) or its rule is taken out."""
import json
from pathlib import Path

import pytest

from src import caption_construct as cc, video_composer as vc

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "docs" / "reviews" / "freeze-panel-2026-11-04" / "fixtures" / "runs"
FIX = ROOT / "tests" / "fixtures" / "text_c5"


def _timed(text: str, step: float = 0.42) -> list[dict]:
    return [{"word": w, "start": round(step * i, 3), "dur": round(step - 0.05, 3)} for i, w in enumerate(text.split())]


def _runs() -> list[tuple[str, list[dict], list[str] | None]]:
    out = []
    for run in sorted(RUNS.glob("run_*")):
        words = json.loads((run / "words.json").read_text(encoding="utf-8"))
        out.append((run.name, words, None))
    d = json.loads((FIX / "amber_caption_words.json").read_text(encoding="utf-8"))
    out.append(("amber_fixture", [dict(w) for w in d["words"]], d["emphasis_words"]))
    return out


RUN_IDS = [r[0] for r in _runs()]


def _drawn(words: list[dict], emphasis=None) -> tuple[list[tuple[tuple[str, ...], tuple]], dict]:
    vc._reel_caches_clear()
    phrases = vc.caption_phrases([dict(w) for w in words], emphasis)
    forms = vc.clip_forms()
    clip = dict(vc._clip_state() or {})
    out = []
    for p in phrases:
        raw = tuple(str(w["word"]) for w in p)
        out.append((raw, forms.get(raw, ("one", 0, clip.get("px")))))
    return out, clip


def _rows(raw, form) -> list[tuple[str, ...]]:
    return [raw[:form[1]], raw[form[1]:]] if form[0] == "two" else [raw]


@pytest.mark.parametrize("name", RUN_IDS)
def test_no_row_ends_on_a_closed_word_on_real_narration(name):
    """WHEN / KÖNIGSBERG CASTLE (panel 9 MO-C1, TY-R7-CAPBREAK): no row but a burst's last ends on a closed word (the
    ruled hedge row MORE THAN / 590 SQUARE FEET aside), on every committed real narration."""
    words, emphasis = next((w, e) for n, w, e in _runs() if n == name)
    drawn, _ = _drawn(words, emphasis)
    bad = []
    for raw, form in drawn:
        if form[0] != "two":
            continue
        k = form[1]
        if vc.never_end_end(raw[k - 1]) and not cc._hedge_row(vc._phrase_words(list(raw)), k) and not (
                vc._bare(raw[k - 1]) in vc.CAPTION_HEDGE_WORDS and vc.hedge_quantity(raw[k])) and not (   # round 10
                # round 11a (lander ruling on round 10, 2026-12-02: a preposition bonds forward to its noun phrase):
                # the preposition above its noun phrase, both on screen, where the phrase sets on no single row
                vc.lead_in_row_legal(vc._phrase_words(list(raw)), k)):
            bad.append(" ".join(raw[:k]) + " / " + " ".join(raw[k:]))
    assert bad == []


@pytest.mark.parametrize("name", RUN_IDS)
def test_one_word_rows_only_for_the_dwell_and_recorded(name):
    """No row is one word unless the burst is one word, except where every construction without it leaves a burst
    under the dwell; each such row is recorded (construct.lone_row) and is a content word."""
    words, emphasis = next((w, e) for n, w, e in _runs() if n == name)
    drawn, clip = _drawn(words, emphasis)
    recorded = {e["text"] for e in clip["construct"]["lone_row"]}
    for raw, form in drawn:
        rows = _rows(raw, form)
        if len(rows) < 2:
            continue
        for r, row in enumerate(rows):
            if len(row) == 1:
                text = " ".join(rows[0]) + " / " + " ".join(rows[1])
                assert text in recorded, text
                if r == 1 and vc.dimension_after_measure(list(raw), len(raw) - 1):
                    continue   # round 10 (R4): a measure's dimension word (AT 40 KILOMETRES / ACROSS,)
                assert not vc.never_end_end(row[0]) and vc._bare(row[0]) not in vc.FUNCTION_WORDS, text


@pytest.mark.parametrize("name", RUN_IDS)
def test_composer_line_defect_is_empty_by_construction(name, tmp_path):
    """composer_line_defect (reading_rates "line_defect") is empty on the caption file production writes, and the
    clip's record names the construction."""
    words, emphasis = next((w, e) for n, w, e in _runs() if n == name)
    comp = vc.VideoComposer()
    comp.build_subtitles([dict(w) for w in words], tmp_path / "c.ass", emphasis=emphasis,
                         first_frame_whole=vc.CAPTION_FIRST_FRAME_WHOLE_S)
    rate = comp.last_reading_rate
    assert rate["line_defect"] == []
    assert rate["clip_size"]["construct"]["rule"] == cc.CONSTRUCT_RULE


@pytest.mark.parametrize("name", RUN_IDS)
def test_no_burst_under_the_dwell_unrecorded(name):
    """Keep the dwell: no burst built on screen under CAPTION_SPLIT_MIN_S (burst_timings, as drawn) unless the
    construction records it."""
    words, emphasis = next((w, e) for n, w, e in _runs() if n == name)
    vc._reel_caches_clear()
    phrases = vc.caption_phrases([dict(w) for w in words], emphasis)
    clip = vc._clip_state()
    short = {e["text"].replace(" / ", " ") for e in clip["construct"]["short"]}
    timing = vc.burst_timings(phrases, first_frame_whole=vc.CAPTION_FIRST_FRAME_WHOLE_S, dwell=True)
    for p, (show, hide, _) in zip(phrases, timing):
        if hide - show < vc.CAPTION_SPLIT_MIN_S - 1e-6:
            assert " ".join(w["word"] for w in p) in short


def test_when_stays_with_its_clause():
    """The panel's case as a class: a conjunction never ends a row above the clause it opens; the clause keeps it."""
    words = _timed("The vault was sealed for decades when Dresden Castle was bombed by aircraft in the war.")
    drawn, _ = _drawn(words)
    for raw, form in drawn:
        if form[0] == "two":
            assert vc._bare(raw[form[1] - 1]) != "when", raw
        if "when" in [vc._bare(w) for w in raw[:-1]]:
            i = [vc._bare(w) for w in raw].index("when")
            assert i + 1 < len(raw), raw   # WHEN never ends a burst either


def test_a_hedge_keeps_its_figure_and_unit():
    """Hedges stay with their number and unit: a burst cut or a row break between MORE THAN and 590 SQUARE FEET is
    only the ruled hedge row (MORE THAN / 590 SQUARE FEET), never MORE THAN 590 / SQUARE FEET or a burst cut."""
    words = _timed("The completed room covered more than 590 square feet and held over 13,000 pounds of amber.")
    drawn, _ = _drawn(words)
    for raw, form in drawn:
        joined = " ".join(raw).lower()
        if "590" in joined:
            assert "more than 590 square feet" in joined
            if form[0] == "two":
                assert raw[form[1] - 1].lower() in ("than", "feet"), raw


def test_hedge_row_reads_a_hyphenated_measure():
    """AN ESTIMATED / 144-FOOT DOME is the ruled hedge row (the unit inside the hyphenated measure)."""
    shown = ["an", "estimated", "144-foot", "masonry", "dome"]
    assert cc._hedge_row(shown, 2)
    assert not cc._hedge_row(["the", "dome", "estimated", "144-foot", "masonry"], 3)


def test_hedge_seam_takes_a_lead_in_article():
    raw = ["covered", "an", "estimated", "720", "tons"]
    assert cc._hedge_seam(raw, 2)
    assert not cc._hedge_seam(["the", "room", "estimated", "720", "tons"], 2)
    # the ruled hedge row's lead-in (lander follow-up 2026-11-27) holds for a closed one-word hedge too: WITH OVER /
    # 13,000 POUNDS keeps the figure with its unit; the composer's record reads it as the ruled row (reel_line_defect)
    assert cc._hedge_seam(["held", "with", "over", "13,000", "pounds"], 2)
    assert vc._line_break_defect(["with", "over", "13,000", "pounds"], 2)


def test_a_name_too_wide_for_a_row_sets_on_two_rows_not_two_bursts():
    """A key-term name too wide for one row is drawn on two rows of one burst (both read at once) rather than parted
    across bursts."""
    words = _timed("A blast struck near the Podkamennaya Tunguska River in Central Siberia at dawn.", 0.5)
    drawn, _ = _drawn(words, ["Podkamennaya Tunguska River"])
    for raw, _ in drawn:
        low = [vc._bare(w) for w in raw]
        if "podkamennaya" in low:
            assert "tunguska" in low and "river" in low, raw


def test_clip_size_steps_down_the_ladder_before_breaking_a_phrase():
    """The clip's one size is the largest rung whose construction is fault-free for nine bursts in ten (the
    2026-11-26 majority, read on the bursts as built), else the rung with the fewest faulted bursts."""
    run = object()
    T = cc.Trial
    zero = (0,) * len(cc.TIERS) + (0.0,)
    trials = [T(80, zero, [(0, 1)] * 10, run, 3), T(74, zero, [(0, 1)] * 10, run, 1), T(66, zero, [(0, 1)] * 10, run, 0)]
    assert cc.clip_size_pick(trials).size == 74
    trials = [T(80, zero, [(0, 1)] * 10, run, 5), T(74, zero, [(0, 1)] * 10, run, 4), T(66, zero, [(0, 1)] * 10, run, 2)]
    assert cc.clip_size_pick(trials).size == 66
    steps = list(zero)
    steps[cc.TIERS.index("step")] = vc.CAPTION_FORCED_RUNG_MAX + 1
    trials = [T(80, tuple(steps), [(0, 1)] * 10, run, 0), T(74, zero, [(0, 1)] * 10, run, 0)]
    assert cc.clip_size_pick(trials).size == 74


def test_boundary_classes_read_phrases():
    words = _timed("the completed room covered more than 590 square feet when Allied bombers struck")
    raw = [w["word"] for w in words]
    cls = {raw[k]: c for k, (c, _) in enumerate(cc.boundary_classes(words))}
    assert cls["the"] == cc.GLUE and cls["when"] == cc.GLUE          # a closed word opens its phrase
    assert cls["completed"] == cc.WEAK                               # a modifier and its noun
    assert cls["than"] == cc.SEAM                                    # the ruled hedge row
    assert cls["590"] == cc.HARD and cls["square"] == cc.HARD        # a figure and its unit
    assert cls["room"] == cc.FREE and cls["feet"] == cc.FREE         # phrase boundaries


def test_wide_bursts_keep_noun_phrases_whole():
    """16:9 (one mechanism for both ratios): no burst ends on a closed word or cuts a modifier from its noun where a
    whole phrase fits the line."""
    words = _timed("Visible from space as a massive desert landmark, the concentric formation has served as a visual "
                   "reference point for space shuttle crews.", 0.3)
    phrases = vc.caption_phrases(words, widescreen=True)
    for p in phrases[:-1]:
        last = p[-1]["word"]
        assert not vc.never_end_end(last), [w["word"] for w in p]
        assert not vc._dangles(last), [w["word"] for w in p]


def test_key_term_name_alone_is_gold_at_every_mention():
    """R8-8 (panel 9 TY-R7-ACCENT): KÖNIGSBERG CASTLE gold, then KÖNIGSBERG alone bone, switched the accent inside one
    clip; a key term's proper name is gold wherever the narration names it."""
    words = _timed("The panels reached Königsberg Castle in 1944. Bombers later struck Königsberg at night.")
    gold, _, _ = vc.accent_plan(words, ["Königsberg Castle"])
    raw = [w["word"] for w in words]
    positions = [i for i, w in enumerate(raw) if w.startswith("Königsberg")]
    assert len(positions) == 2 and all(i in gold for i in positions)
    assert raw.index("Castle") in gold
    assert raw.index("night.") not in gold and raw.index("Bombers") not in gold


def test_the_ruled_hedge_row_is_no_line_defect_in_the_record():
    """WITH OVER / 13,000 POUNDS (the ruled hedge row with its lead-in, lander follow-up 2026-11-27) is built and the
    composer's record (reel_line_defect, read by composer_line_defect) does not name it."""
    words = _timed("Its panels were decorated with over 13,000 pounds of amber and gold leaf.")
    drawn, _ = _drawn(words)
    rows = [(raw, form) for raw, form in drawn if "13,000" in raw]
    assert rows and rows[0][1][0] == "two" and rows[0][0][rows[0][1][1] - 1] == "over"
    assert vc._line_break_defect(list(rows[0][0]), rows[0][1][1])   # the older predicate alone would name it
    assert not vc.reel_line_defect(list(rows[0][0]))


def test_one_word_rows_stay_rare_on_the_committed_narrations():
    """A word alone is a last resort, never a cheaper form. Restated 2026-12-01 (lander ruling F3 on the independent
    review: a burst boundary is a line end to the viewer, so a one-word BURST is a word alone too, and one-word bursts
    rank above one-word rows): over the committed real narrations the words set alone, one-word rows plus mid-sentence
    one-word bursts, are 52 (round 3: 51 rows and 1 burst; round 2: 31 rows and 22 bursts, 53); without the lone tier
    the programme takes many more."""
    total = 0
    for _, words, emphasis in _runs():
        drawn, _ = _drawn(words, emphasis)
        for n, (raw, form) in enumerate(drawn):
            rows = _rows(raw, form)
            if len(rows) > 1:
                total += sum(len(r) == 1 for r in rows)
            prev = drawn[n - 1][0][-1] if n else "."
            if len(raw) == 1 and n + 1 < len(drawn) and not (vc.TERMINAL_PUNCT.search(prev)
                                                             and vc.TERMINAL_PUNCT.search(raw[0])):
                total += 1
    assert total <= 52


def test_wide_bursts_rarely_end_inside_a_phrase_on_real_narration():
    """16:9 on the committed real narrations: bursts ending mid-sentence on a closed word or inside a noun phrase are
    2 with the construction (2026-12-01, cycle 8 tip; the cycle 1-7 builder: 22)."""
    total = 0
    for _, words, emphasis in _runs():
        phrases = vc.caption_phrases([dict(w) for w in words], emphasis, widescreen=True)
        flat = [w["word"] for w in words]
        k = -1
        for p in phrases[:-1]:
            k += len(p)
            if vc.TERMINAL_PUNCT.search(flat[k]):
                continue
            total += bool(vc.never_end_end(flat[k]) or vc.noun_phrase_cut(flat, k) is not None or vc._dangles(flat[k]))
    assert total <= 2


def test_the_renderer_records_drawn_lines_and_data_label_spaces():
    """Lander ruling V1 (PANEL-INSTRUMENT-2026-12-01): every still line drawn is recorded (font_engine.draw_records, the
    one rasteriser), and a data-face label's figure-to-unit ink gap is measured over its cap height (TY4, K3)."""
    from PIL import Image, ImageDraw

    from src import brand, font_engine, typography
    face = typography.get_font(brand.active().font("data"), 40)
    with font_engine.draw_records() as rows:
        d = ImageDraw.Draw(Image.new("RGB", (600, 120)))
        d.text((10, 10), "100 KM", font=face)
        d.text((10, 60), "2019 CC", font=face)
    texts = [r["text"] for r in rows]
    assert "100 KM" in texts and "2019 CC" in texts
    lab = next(r["data_label"] for r in rows if r["text"] == "100 KM")
    assert lab and 0 < lab["word_space_cap"] <= 0.5 and lab["cap_px"] > 0
    assert next(r["data_label"] for r in rows if r["text"] == "2019 CC") is None
    assert not getattr(font_engine._DRAWS, "on", False)     # off outside the block


def test_caption_lines_carry_their_last_resort_flag(tmp_path):
    """Ruling V1: row07_captions_cps.json bursts[].lines[].last_resort, from the composer's own record: the rows the
    construction recorded (a one-word row for the dwell) are flagged, the clean ones are not."""
    import sys
    sys.path.insert(0, str(ROOT / "docs" / "reviews" / "freeze-system-2026-11-15"))
    import board_evidence
    d = json.loads((FIX / "amber_caption_words.json").read_text(encoding="utf-8"))
    comp = vc.VideoComposer()
    ass = comp.build_subtitles([dict(w) for w in d["words"]], tmp_path / "c.ass", emphasis=d["emphasis_words"],
                               first_frame_whole=vc.CAPTION_FIRST_FRAME_WHOLE_S)
    rates = board_evidence.caption_rates(d["words"], ass.read_text(encoding="utf-8"), comp.last_reading_rate)
    lines = [ln for b in rates["bursts"] for ln in b["lines"]]
    assert lines and all("last_resort" in ln for ln in lines)
    lone = comp.last_reading_rate["clip_size"]["construct"]["lone_row"]
    flagged = [b for b in rates["bursts"] if any(ln["last_resort"] for ln in b["lines"])]
    assert len(flagged) >= len(lone)
    assert any(not ln["last_resort"] for ln in lines)
