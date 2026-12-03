# captype c8, round 5 (lander rulings on round 4): CI, F4 root cause, Nazca pair, one word-alone order

Tree: `claude/freeze-captype-c8`, round-4 tip fe37eec0 -> round 5. Base 1a29f7ac. Tools in this folder (copies of
the stream's scratch folder `captype/r5/`): `probe_f4.py` (production's deck entry, Gol Gumbaz, with every plate's delivered
and platform ratio dumped, each re-encode step apart, and a vertical-phase sweep), `newfail.py`, `pairs5.py`.

## 1. CI
Runs 46786857941 (9e654835), 46789132577 (30bbbe00) and 46792396063 (fe37eec0) each failed one test, shard 6:
`test_brand_system_r4::test_every_observed_type_size_is_on_the_ladder_or_declared`, "declared sizes no longer made:
MultiFormatGenerator._rows [168.0]". Ruling recorded for the test change: the fixture drops 168.0 (the size the
round-4 code no longer makes; the test's own rule, "nothing gone"). Skips: base run 46617589580 skipped 409 over 8 shards.

## 2. F4 (second-colours, Gol Gumbaz Facebook slide 02): root cause, proven
Measured on the plates themselves (probe_f4.py; second-colours accent 48,182,242 on the split panel's INK2):

| FB slide 02, platform ratio | base | round 4 | round 5 |
|---|---|---|---|
| kicker THE WHISPERING VAULT (45.3 px) | 4.68 | 4.49 | 4.49 |
| stat unit FT | 4.83 (126 px) | 4.37 (88 px) | 4.49 (123 px) |
| stat 144 | 5.12 | 5.45 | 5.45 |

Each step of the re-encode apart (kicker, round 4 FB): delivered 7.31 -> downscale to 960 only 5.22 -> + q70 4:4:4
5.20 -> + 4:2:0 4.49. JPEG q70 at full size alone: 6.55. The loss is the 2/3 downscale (about 30 %), then the chroma
subsampling (about 0.4-0.7). The same pixels moved down k = 0..23 px (one chroma block at 960 is 24 px here):
- base kicker: 4.40 - 4.84, under 4.5 at 1 of 24 phases;
- base FT: 4.38 - 4.95, under 4.5 at **11 of 24** phases (period 3 px, the 2/3 resample);
- round 5 FT (123 px): 4.34 - 4.59, under at 20 of 24; round 5 kicker 4.43 - 4.89, under at 2 of 24.

**Root cause:** in second-colours the accent reaches only 7.3-7.6 on the panel's INK2 (8.32 even on INK, under the
block family's encode bar 8.40: the "palette finding" every render logs). After the platform re-encode an accent run
of kicker or unit size lands at 4.4-4.95, and which side of 4.5 it falls on is decided by its vertical sub-pixel
phase. Base passes on slide 02 by phase (its FT fails at 11 of 24 placements); round 4 moved the kicker 12 px (the
stack's height changed) and shrank FT 126 -> 88 px, and both landed under. The round-3/4 raised ink is not the
cause: on FB slide 02 it does not fire (the copy sits on the split panel, as base's does); a probe with the raised
ink switched to INK changed no number on that slide.

**Done:** the unit keeps its size (a referent sets as its own bone lockup after the unit; FT 88 -> 123 px, base 126).
**Not done (red):** FB slide 02 still logs ['kicker', 'stat'] in second-colours. No construction this round lifts an
accent run of 45-126 px over the phase-worst 4.5 on INK2 in this palette. The construction that would: the ground
under accent runs (the split panel itself, deck-wide) takes INK where the palette's accent is short of the encode
bar on INK2 (default gold reaches it: unchanged). It changes every second/second-colours carousel slide's panel,
so it is left for the lander's ruling, with the measure: on INK the accent delivers 8.3, about 4.8 phase-worst.

## 3. Nazca and the A/B switch
- `stills/nazca_cover_{fb,ig}_r2_r4_r5.jpg`: Nazca 1793247464 covers, round 2 | round 4 | round 5, production's deck
  entry, default palette (the base renders drew no Nazca deck).
- `RR_CAPTION_WORD_ALONE` / `config.CAPTION_WORD_ALONE` and `TIERS_ROW_ALONE` removed: one tier order
  (`caption_construct.TIERS`). The one-word pin now asserts the ruled marks: words alone <= 137, one-word rows <= 94,
  one-word bursts <= 43, each >= 0.8 s and never a closed word (ruling recorded in the test).

## No-regression (37 dev runs, reviewer's counter rv_judge.py, extra.py, rv_sync.py), round 5
| measure | mark | round 5 |
|---|---|---|
| bursts under 0.8 s, 9:16 / 16:9 | 0 / 0 | 0 / 0 |
| figure/unit splits | 0 | 0 |
| closed-word burst ends (review) | <= 5 | 5 |
| composer_line_defect | 0 | 0 / 0 |
| closed-word row ends | 0 | 0 |
| words alone | <= 137 | 137 |
| one-word rows | <= 94 | 94 |
| one-word bursts (each >= 0.8 s, none closed: pinned) | <= 43 | 43 |
| A/V sync late / not on screen (4142 words) | 0 / 0 | 0 / 0 |

## Renders (production's deck entry, `final_renders.sh`; stills/ half size)
- `stills/gol_stat_{ig,fb}_{default,second,second-colours}_base_r4_r5.jpg`: base | round 4 | round 5. S1 holds in all
  three palettes: the dome and the photo window are clear above the kicker; the ink starts at the copy.
- Re-encode logs (`newfail.py`): the log names a slide file but not its copy (IG or FB), and a slide with no failure
  writes no line, so matching by log order is approximate. What the probe confirms per plate is the second-colours FB
  slide 02 above (kicker, stat: NEW vs base, red). From the log order: default has no new kicker/stat failure, and
  base's IG slide 02 'stat' is gone; second shows one slide-02 'kicker' line that base does not have (as in round 4).
  The order-matching cannot tell IG from FB for that line. Run `probe_f4.py <tree> <out> second` to read it per plate.
