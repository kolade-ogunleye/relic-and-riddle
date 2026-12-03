# Captype c8, round 3 (lander rulings on the independent review F1-F11), 2026-12-01

Round-2 tip f8da1ea2, base 1a29f7ac. Every caption count is over the 37 dev runs at the A measure (640 px), both
ratios, collected with `docs/reviews/freeze-system-2026-11-15/corpus/captype_captions.py --collect` and judged with
the reviewer's own counter (`rv_judge.py`, no app vocabulary) plus a supplementary counter in the same vocabulary
(`extra.py`: one-word bursts, figure/unit splits on rows and bursts, names across rows). Tools and data:
the stream's scratch folder `captype/r3/` (`corpus.sh`, `extra.py`, `recs.py`, `alt.py`, `t4.json`).

## Captions (9:16 unless named)

| measure | base | round 2 | round 3 |
|---|---|---|---|
| bursts under 0.8 s (9:16 / 16:9) | 23 / 4 | 3 / 0 | **0 / 0** |
| figure/unit splits, bursts (rows) | 0 (0) | 1 (0) | **0 (0)** |
| closed-word burst ends, review list (app list) | 6 (12) | 12 (14) | **5 (8)** |
| one-word bursts mid-sentence | 12 | 56 | **1** |
| composer_line_defect | 20 | 0 | **0** |
| rows ending on a closed word (ruled hedge rows apart) | 17 | 0 | **0** |
| one-word rows | 588 | 96 | 138 |
| capitalised words parted across rows (extra.py) | 8 | 12 | 13 |
| clips 80 / 74 / 66 | 27 / 6 / 4 | 0 / 2 / 35 | 0 / 1 / 36 |
| words on screen at their spoken start (rv_sync, 4142 words) | - | all | **all** (0 late) |

Mechanism: `caption_construct.TIERS` is ranked (unit, short, name, figure, glue, name_rows, seam, oneword, lone, weak,
step), not one weight for every bond. A figure (or scale word) before a unit word is the unit bond whatever bond held
it. A closed word cut on a bond counts as a closed end too. Each recorded fault (lone row, name across rows, closed
end, one-word burst) carries `why_kept`: the best construction of the sentence without it and the tier it would
worsen, or "no construction has fewer". No three-row form was built (see "Decisions").

Pairs (round-2 tip above, round-3 tip below, production-encoded time strips, half size), `captions/`:
`f1_aswan_from` (FROM 0.19 s -> FROM NEARLY / 1,090 TONNES | TO 1,168 TONNES), `f2_aswan_range_unit` (41.75 | METRES ->
41.75 METRES | AND 42 METRES), `f3_amber_when` (INCINERATED WHEN | -> WHEN KÖNIGSBERG / CASTLE WAS BOMBED),
`f9_amber_housed_catherine` (HOUSED 0.43 s and INSIDE THE CATHERINE / PALACE -> HOUSED INSIDE | THE CATHERINE PALACE),
`f3_gol_hook`.

## Decisions (trade-off order, recorded)
1. **No third row.** The caption band holds 220 px; a three-row plate at 66 px is 271 px (two-row 196), so it rises
   51 px over the band top into the graphics box, a ruled gate. Every sub-dwell burst resolves without it once the
   dwell outranks seams and closed words but not a unit (FROM NEARLY / 1,090 TONNES | TO 1,168 TONNES: the range splits
   at its joiner, each figure with its unit, F2's legal split).
2. **Closed-word burst ends rank above a name set across the two rows of one burst.** At the 640 px measure the
   rulings F3 (WHEN on the real Amber run; closed burst ends never above base 6) and F9 (a name never parts across
   rows) cannot both hold: WHEN KÖNIGSBERG CASTLE is 663 px. A name across two rows is read at once; a closed word
   left ending a burst hangs alone for the burst. So the name rows take it, recorded with their reason, and never
   beside a word alone (the Catherine / PALACE form is removed). Measured alternative (name_rows above glue): closed
   burst ends 10 (review list), name rows 3. **For the lander.**
3. **One-word bursts rank above one-word rows** (F3): one-word bursts 56 -> 1, one-word rows 96 -> 138; words set
   alone (rows plus bursts) 152 -> 139 on the corpus, 53 -> 52 on the committed narrations.

## F4 Gol Gumbaz stat slide (production's deck entry, `render_surfaces.py`, job `social run_gol_gumbaz_..._1793278143`)
`STAT_PHOTO_KEEP` 2/3 -> 1.0 (the stack keeps off the whole photo window; the kicker, on its own plate, is not held
by the keep), and where no scale keeps it off, the split's ink rises under the stack (`lay.meta["stat_ground"]`).

| "under 4.5:1 after a platform re-encode" | base | round 2 | round 3 |
|---|---|---|---|
| IG slide 02 | stat, header_brand | stat, header_brand | header_brand |
| FB slide 02 | - | **stat** | - |

`gol_stat_ig_base_r2_r3.jpg`, `gol_stat_fb_base_r2_r3.jpg` (base, round 2, round 3). 14 of 16 deck surfaces are
pixel-identical to round 2 (only the two stat slides change).

## F5 token guard
Every carousel stack draw is a role's font (kicker fallback `kicker.whole_step`, stat units `figure.unit`, Story
figure and pair `figure` / `figure.pair`: declared, recorded rules in `brand_system.DECLARED_SIZES`), and the colour
is checked where the draw passes one (`font_engine.check_colour` in `draw_run` and `plan_text`). Synthetic signed
deck (`rv_offtoken.py`, 6 slides): untagged off-token draws 0; role-tagged draws off the TYPE tiers are all declared
exceptions (figure units 45, kicker step 7424 glyph draws). Not covered: the other surface modules' 190-odd
`get_font` sites (cards, covers, thumbnail, end card, graphics, captions) are untagged, measured by the size registry
(`tests/fixtures/type_sizes_observed.json`, test_brand_system_r4), not refused at render. `display_l` / `display_m`
take GOLD in ROLE_COLOURS (the quantity run and the ruled debate lockup draw it; which run is gold stays the accent
rule's check).

## F6, F7, F8, F9, F11
- F6: `figures.stat_referent` falls back to the run's signed narration (`signed_referent`, one reader shared with the
  cover). Unnamed stat figures 2 -> 0 on Wieliczka (DEPTH) and Nazca (ACROSS) where the narration is passed; the
  Nazca hero "6 IN" stays withheld with its reason.
- F7: a carousel cover takes the stacked wordmark where the one-line group is over `masthead.hook_ratio_max` of its
  first title row (`masthead.STACK_WHERE_LINE_BREAKS`); the YouTube thumbnail keeps one line (C3).
- F8: the stat lockup is recorded row by row as drawn (ESTIMATED / 144 FT EXTERNAL / DIAMETER); the Story records its
  kicker and its pointer line.
- F9: an acronym leads its name (UNESCO WORLD HERITAGE); the long name past a row is now a recorded cut (`parted`,
  long_name); record reasons from `why_kept`.
- F11 (wording): the motion proof is **1064 frame hashes plus 4 hook timing values** (both equal), not "1068 frames".
  A map's `type_records` hold every scale-bar step the fitter tried, not only the drawn label.
