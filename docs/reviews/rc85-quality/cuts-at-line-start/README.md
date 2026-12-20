# rc85: every cut lands at or before the first word of its line

## Defect

Production Borobudur run 58: the narration "the complex aligns ..." starts at 7.96 s (`words.json`), but the map
stays until about 8.7 s, so beat 3's caption shows over beat 2's map (the run's review proxy at 8.2 s and 8.6 s;
production frames are not committed, so this is recorded as times only). The video check blocked the run as a major. Run 57 shows the same lag at
8.2 s (frames only; no word timeline was copied).

## Root cause

`segment_beats` makes each beat run until the next line's first word, so every cut starts on a line. Then
`scene_planner.fit_graphic_beats` (FX-MOTION F01) lengthens a graphic that cannot be read on its beat even at
`graphic_timing.SPEED_MAX`: it moved the cut after it later, "onto the start of a word", to the first word at or
after `end + shortfall`. That word is inside the next line, whose text and caption do not move with it. Run 58's map
beat is 5.32 to 7.96 s (2.64 s); the map's timing record (dev Borobudur run, same map) is short by 0.27 s on it, so
the cut went to the first word at or after 8.23 s: "aligns", 8.72 s, 0.76 s into the next line. `measure.py`
reproduces exactly that with rc84's code on the production words (`measurements.json`,
`borobudur58_map_beat_short_0.27`: cuts 5.32, 8.72, 12.4). Inventory of every path that sets or moves a cut
(Reels, and the 16:9 documentary):

| mover | direction | bound | at or before the next line's first word? |
|---|---|---|---|
| `segment_beats` / `documentary_cuts` (16:9) | | the line's first word | yes |
| `fit_holds` (later) | cut before a still | `first word - HOLD_CUT_MARGIN` | yes |
| `fit_holds` (earlier), `hold_for_short_pool` | earlier, or merged lines | | yes |
| `repair_long_holds` | across whole words | the words move with the cut (`_respoken`) | yes |
| `fit_graphic_beats` (rc84) | cut after a graphic later | a word of the next line | **no** |
| `fit_graphic_beats` (rc85) | cut before a graphic earlier | the line before's last word `+ HOLD_CUT_MARGIN` | yes |
| `card_composition.chapter_cuts` (16:9) | adds a cut at each chapter start `+ CHAPTER_SECONDS` | the chapter card's reading time | **no, by design**: the chapter card holds its reading time into the narration; not changed here, and `late_cuts` is recorded only by the Reel producer |
| `compose_video` | frame rounding | half a frame | within half a frame |
| carousel, Stories | no time cuts | | n/a |

## Fix

`fit_graphic_beats` no longer moves the cut after a graphic. It lengthens the graphic only into the pause after
the line before: the cut before it moves earlier, `HOLD_CUT_MARGIN` clear of that line's last word, keeping the shot
before at `MIN_BEAT` and never taking from a graphic. There is no pause to take after the graphic: `segment_beats`
ends each beat at the next line's first word, so the pause before the next line is already inside the graphic's own
beat (review round 1: a "later" move bounded by that first word was in the first version of this fix and moved 0 of
3,940 placements here and 0 of 1,094 moves in the review's replay of 64 development narrations; it was deleted, and the measurements below
are unchanged without it). What the pause cannot cover is recorded `"cut": "kept"` with the shortfall left, and the
composer shows the build at `SPEED_MAX`, as it already did when there was no room. New `scene_planner.late_cuts` lists any cut after its line's first word
(a line's first word from its `word_span`); the run records it in `payload["late_cuts"]` and logs a warning.

## Measurements (`python measure.py <repo root> <words.json> ...`)

65 real narrations (production run 58 and every development run's `words.json`); each beat in turn a graphic short
by 0.1, 0.27, 0.5, 1.0 and 1.5 s: 3,940 placements.

| | before (rc84) | after |
|---|---|---|
| cuts after their line's first word | 3,010 | 0 |
| worst lateness | 2.65 s | 0 |
| run 58 map beat (short 0.27 s): cuts | 5.32, 8.72, 12.4 | 5.32, 7.96, 12.4 |
| placements still short after the fit | 930 | 3,293 |
| shortfall left / asked (s) | 855 / 2,656 | 2,193 / 2,656 |
| moves: later onto the next line / earlier / kept | 3,010 / 0 / 930 | 0 / 1,815 / 3,293 |

The cost: a graphic too long for its line no longer borrows the next line's time, so its last labels are up for
less than the 17 cps reading time more often (run 58's map: 0.27 s short at 2x). That is the trade the video check
asks for (the picture changes when its line starts); a line long enough for the graphic has to come from the plan.

## Open

- Graphics on lines too short for them: the planner (`lock_narrative_graphics` / `map_beat`) could prefer, or the
  script could give, a line as long as the graphic's reading at `SPEED_MAX`. Not changed here.
- `compose_video` rounds each cut to the nearest frame (up to half a frame, 17 ms, after the word): left as is.

Files: `measure.py`, `measurements.json`. Tests:
`tests/test_rc85_cuts_at_line_start.py` (production word timings only, words replaced by same-length placeholders,
`tests/fixtures/rc85_borobudur58_words.json`; 7
tests, 5 fail on rc84's `fit_graphic_beats`), `tests/test_fx_motion_2026_12_04.py` (the planner cases that asserted
the old move onto a word now assert that the cut after a graphic stays and the cut before it moves earlier; three
cases).
