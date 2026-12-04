# FX-MOTION (pre-panel-10 fixes, 2026-12-04)

Base: int6 1de47495, branch claude/fx-motion. Real inputs only: the Richat dev run (map beat 2, 3.533 s) and the
Memnon dev run's then-and-now photographs (then_0, now_0_5; unregistered pair, as on the board).

## F01: a graphic's words are read on its beat

`src/graphic_timing.py` (new). Every map, route, timeline (both renderers and the dense one), number card and
scale drawing writes `<clip>.timing.json`: each text item's start, landing and characters, and `settle_s` (the
last landing). `fit(record, seconds)` reads with the house model (`end_card.reading_need`, 17 cps from
`tok("motion.caption_cps")`) plus a 1.2 s rest after the last landing, and decides:

- as designed: the clip plays as drawn;
- retimed: only the build [0, settle_s] plays faster, by the least factor, never more than 2.0x;
- short: the planner moves the cut after the graphic later onto a word's start
  (`scene_planner.fit_graphic_beats`), while the next shot keeps MIN_BEAT and is not a graphic.

The composer applies `retime_filter` (setpts, picture only; the narration is untouched) and writes every
decision to the composition record (`graphic_timing`).

Measured on the Richat map beat (`f01_measurements.json`, `f01_richat_map_beat_before_after_half.jpg`; top: as
shipped, bottom: after; one tile every 8 frames):

| | beat | build speed | site plate fully on | scale figures on |
|---|---|---|---|---|
| as shipped | 3.533 s | 1.0 (trimmed) | 0.58 s | 0.33 s |
| after | 4.477 s (cut moved 0.944 s later, onto a word) | 1.99 | 2.99 s | 2.87 s |

At 3.533 s even a 2x build leaves the reading 0.935 s short (42 characters land together at 2.95 s), so the planner
step is needed. The next beat (photo, 4.834 s) drops to 3.890 s.

## F03: map names hold or never appear

`graphics.map_label_plan`: a name that the zoom cuts is drawn only when it stays up at least
`TRANSIENT_NAME_MIN_S` (1.2 s) x `SPEED_MAX` (2.0). That is longer than the 2.2 s travel, so in practice a cut name
never appears. On the Richat opening (dev master frames 0-12) PORTUGAL and MALI were up for about 0.3-0.4 s before
they faded. Evidence: `f03_richat_map_opening_before_after_half.jpg` (frames 0-21, every third frame; top: the dev master's clip, bottom: the same site re-rendered on this branch, with no PORTUGAL or MALI). The resting frame's names are the same set as the dev master's (contrast records: OUADANE, MAURITANIA, MOROCCO, ALGERIA, SENEGAL, M A L I, 200 KM / 60 MI). The region line ADRAR PLATEAU, MAURITANIA is missing only because the evidence call passed no region (an input difference, not this change).

## F04: then-and-now 9:16, the THEN photograph in its own pane

`then_now._then_pane`: for an unregistered 9:16 pair, the THEN photograph is fitted to the rows its pane can show,
centred on the subject mask where one is known. Below it, a blurred and darkened copy (40 px blur, 0.45 brightness)
fills the rows the dwell and the wipe show, as `_now_pane` already does for NOW. In the strip
(`f04_thennow_memnon916_before_after_half.jpg`, one tile every 15 frames), before: through the 1.5 s dwell the band
lies across the colossus, and at rest the 1876 statue is cut at the waist. After: both colossi are whole above the
band from frame 0 to the end. Registered pairs, the only kind production draws, are unchanged (see the handback).

## F15: the video check and islets

`video_qa.SYSTEM` now states that a map draws every island as land, so the check does not report it as a stray
mark. A real mark on a map (a letter fragment, a cut word, a line through a name) is still reported. Note: the Richat
flag ("a stray mark resembling a T or minus sign, upper-left ocean, 0:04-0:07") matches the scale bar drawing in
without its figures on that too-short beat (F01), not the islets.
