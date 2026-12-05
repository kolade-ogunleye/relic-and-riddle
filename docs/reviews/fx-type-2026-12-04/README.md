# FX-TYPE (pre-panel-10 type fixes), 2026-12-04

Base: int6 1de47495. Findings from the Fable pre-read (lander's GRILLED record). Every render is a real board input
(the run's own words and photo, through the board's surface renderer), drawn by the base tree and by this branch.
Tests: `tests/test_fx_type_2026_12_04.py` (7 fail on the base; 1 is a no-regression control).

## S4: cover title -> tagline gap
The gap under the lockup's last drawn row came from the spec row holding it (title_1: 10 px leading, title_2: 26 px
block gap). When the two fields are set as ONE heading (returned under line1) the tagline sat at the leading.
Now the last drawn row of the lockup always keeps `TITLE_BLOCK_GAP` (26).

| surface (Amber, the board's words) | title ink foot -> tagline cap (px) before | after |
|---|---|---|
| Reel cover | 11 | 27 |
| grid tile | 11 | 27 |
| Wieliczka Reel cover (two fields, control) | 27 | 27 (unchanged) |

Pixel diff over the 5 board covers x (reel, grid, youtube): only the Amber reel and grid change.
Evidence: `s4_amber_reel_cover_before_after.jpg`, `s4_amber_grid_tile_before_after.jpg`.

## S2: Story title lone last row
WOODEN STAKES / FOUND (Nazca run 1793247464, Story reveal): the two fields stacked left a one-word last row at balance
0.38 (characters). The Story now re-breaks such a title with the policy's own re-break (`line_policy.lone_last_rebreak`,
ruling R3) as ONE heading, each word keeping its field's colour: WOODEN / STAKES FOUND (FOUND gold), recorded on the
frame (`title_rebreak`: ruled rows, drawn rows, rule). The line record (`line_policy.line_block`) of a display role
(heading, title, stat, kicker, label: the instrument's display roles) now also reports `lone_last_row`, so a gate
reading the record sees the fault; body blocks are unchanged and name splits stay reported.
Pixel diff of the Nazca social job (decks + Stories): only the Story reveal frame changes.
Evidence: `s2_nazca_story_reveal_before_after.jpg`.

## S1 / F06: 9:16 caption one-word rows and the name split (not changed: measured)
Instrument (panel_measures ty2_from_bursts) on every 9:16 caption fixture, this branch = base (no caption change):
Amber 6 one-word rows (4 bursts) + 1 name across rows, Gol 1, Tunguska 2, Voynich 4 (bursts' rows), 0 on 16:9.
The construction (caption_construct) is an exact dynamic programme over every burst partition of each sentence and
ranks a one-word row (lone) ABOVE a one-word burst, a phrase parted and a size step, so a split into two one-line
bursts is already taken wherever the dwell allows. `s1_caption_lone_rows_probe.txt` lists, for each remaining lone row
and name split, every split into two bursts with each part's on-screen time: every one leaves a part under the ruled
0.8 s dwell (e.g. disassembled 0.68 s | the Amber Room 0.77 s; Documentation 0.79 s | tracking 0.47 s), or the only
other form is a closed-word burst end (glue: "... incinerated when | Königsberg Castle"; ranked above both by the
round 3-5 rulings), or the row does not fit the ink budget at the clip's size (when Königsberg Castle). The clip-size
trials show the other three clips already at the smallest rung (66). Removing these forms needs a ruling on the dwell
or the tier order (or a script edit at authoring); no re-chunking inside the gates exists.

## S7: chapter title with a recorded last resort
`design_cards.chapter_fit_problems(titles)` sets each act title by the chapter card's own rule (`_chapter_fit`, both
formats, the video's numeral column) at authoring; a title whose only fit is the recorded conjunction last resort (or no
fit) is named, and the deep dive's draft retry (main.py) asks for a retitle with the reason, as the cover fit does.
Past the last draft the card draws the recorded last resort as before. The declared ladder has no layout route for
this title (both columns, two and three rows exhausted; the AND-free three-row form leaves a one-word middle row,
banned by ruling 4). On the real Richat deep dive (run 1792740961_long) the check names exactly chapter 4,
"Archaeological Evidence and Refuted Claims" (ARCHAEOLOGICAL / EVIDENCE AND / REFUTED CLAIMS on 9:16); the other
four titles pass. No render changes (the fix is upstream of the card), so there is no image pair.

## Not done in the time box
S3 (stat slide figure size / unit treatment) and S11 (16:9 myth card name split, hairline rule, badge form).
