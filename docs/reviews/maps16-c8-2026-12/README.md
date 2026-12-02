# maps16, design freeze cycle 8: map labels by construction (evidence)

Base 1a29f7ac (claude/freeze-int6), tip 307c4de9 for every render below (render code frozen there; later commits are
tests and docs). Dev corpus: every unique dev-run map input (27 maps) plus the Amber route, both ratios, poster
only (the resting frame the gate judges), harness and measure scripts in the scratch folder qf-scratch-c8\maps16\.

## What changed
- **A known ground under every map name** (`GroundCalm`, `on_known_ground`): under each name's glyphs, grown by the
  measure's ring as delivered (`ground_reach`) and eased out over 12 px, the ground is calmed (light names: pixels
  brighter than the name's cap scaled down in linear light) or lifted (dark names, never past their own ground's
  90th percentile) to LABEL_GROUND_RATIO 6:1 as drawn. It fades with the name. Neighbour, sea, home (in fill and
  outside), base-drawn, APPROX and scale-figure names are planned on it.
- **The delivered measure is a check** (`next_boosts`): a short label is withheld and recorded at once; essential
  place labels (site, region, stop, APPROX) take the held plate at the gate once, then decline. The cycle-7 ladder
  (raised targets, sea-name rungs, close-up and home plate rungs, raised re-placement) is gone: graphics.py
  -226 / +50 lines in that commit (3a305edf).
- **J1:** the platform model (960 px, q70, 4:2:0) is judged at its own size; see the table below.
- **16:9 label floor** (fix-list item 7): `map_floored` puts TYPE_FLOOR's 16:9 label row (30 px) in force on maps
  and routes.
- **Scale bar:** the figures stand outside their ring of the bar (`scale_label_air`) and the bar is drawn over them,
  so no ground or plate covers the bar or its ticks (panel 9 TY-A1).
- **Plates** (where still used) hold the measure's whole ring (`plate_ring_extra`, c7 "plate measure at 24 px").
- **c7 acceptance:** B5/R3 for routes (home named off its ground, else recorded, declined beside a non-stop country);
  J2 absolute water-hue floor for land colours; ledger wording "made room for"; off-ground home names in GOLD_LIGHT;
  follow-up tests 1, 2 and 4 (N5 not reachable on synthetic worlds, see the hand-back).

## J1: the same delivered glyphs read two ways under the c7 measure
Flat ground, STONE_LT name, weight 600, tracked 0.2 em (exp\fp3.py):

| ratio | px (px at 960) | drawn | platform scaled back to the frame (c7) | platform at its own size (c8) |
|---|---|---|---|---|
| 16:9 | 48 (24) | 7.06 | 3.86 | 6.40 |
| 9:16 | 27 (24) | 7.06 | 4.57 | 6.32 |
| 16:9 | 36 (18) | 6.01 | 3.55 | 5.45 |
| 9:16 | 27 (24) | 6.01 | 3.88 | 5.28 |

INK on the full gold home fill (8.0:1, the palette's maximum) read 3.7-4.0 on 16:9 under the c7 reading (exp\fp4.py):
no ground construction can meet it there, only a dark plate.

## Corpus, default palette, 56 renders (27 maps x 2 ratios + the route x 2)

| measure | base | tip |
|---|---|---|
| labels drawn | 279 | 341 |
| halos drawn | 68 | 0 |
| held plates drawn | 118 | 51 |
| names withheld for contrast (ledger) | 99 | 13 |
| maps declined | 3 (Aswan x3, 9:16) | 6 (Aswan x3; Kailasa 9:16; Richat 1793474843 and 1796046522 16:9) |
| labels under 4.5, independent measure, c8 gate (platform at its size) | 16 | 6 (worst 4.36) |
| labels under 4.5, independent measure, c7 gate (platform scaled back) | 0 | 177 |
| runtime per map, median / max / total | 730 s / 2990 s / 13.8 h | 265 s / 964 s / 4.4 h |

By ratio:

| | labels | halos | plates | withheld | declined | under 4.5 (c8) | median s |
|---|---|---|---|---|---|---|---|
| 16:9 base | 113 | 4 | 79 | 99 | 0 | 16 | 943 |
| 16:9 tip | 189 | 0 | 23 | 7 | 2 | 6 | 212 |
| 9:16 base | 166 | 64 | 39 | 0 | 3 | 0 | 498 |
| 9:16 tip | 152 | 0 | 28 | 6 | 4 | 0 | 308 |

**9:16 does not measure equal or better** on names drawn (-14), withheld (0 -> 6) and declined (+1, Kailasa); it is
better on halos, plates and runtime. By the brief, 9:16 should not move over as it stands: see the hand-back.

Second palette (partial: 4 renders in both trees, Amber and Damascus, both ratios): labels 21 -> 27, halos 5 -> 0,
plates 6 -> 4, withheld 8 -> 3, worst independent reading 5.08 -> 4.64. Second-colours: not rendered (stopped for
machine time).

The independent measure (deliver.py: the system's ring reading and the ink-against-ground median, the lower) and the
renderer's own check differ by up to about 0.2 on thin letter-spaced names: the 6 tip labels at 4.36-4.44 passed the
renderer's check.

## Pairs (half size, base | tip)
`pairs\`: Amber 16:9 and 9:16, Damascus 16:9 and 9:16, Odessa 16:9, Nazca 16:9, Richat 1793272675 16:9, the Amber
route 16:9, Amber and Damascus 16:9 in the second palette. Damascus 16:9: base names no neighbour and no sea in its own
colour; tip names CYPRUS, ISRAEL, JORDAN, IRAQ and the Mediterranean, the home in its fill, the scale figures clear of
the bar.

## Revert table (each guard reverted alone, its test run: `revert.py`, all 15 FAIL when reverted)
known ground; dark lift bound; platform at its own size; 16:9 floor; scale air; plate holds the ring; J2 floor; sea
drops recorded; no raised target; APPROX plate at the gate; check withholds at once; route home off its ground; route
home drop recorded; site plate-once; per-stop keys. Table: the scratch folder qf-scratch-c8\maps16\revert.json.

## Round 2 (rulings M1-M6, 2026-12-01)

Render code 09781df4. Scripts in the scratch folder qf-scratch-c8\maps16\round2\ (calib.py, calib2.py, kdiag.py, deliver2.py,
revert2.py, compare.py).

### M1: the platform reading, calibrated
Synthetic map names of known drawn contrast (3.0, 4.5, 6.0, 8.0:1; grey ink on a flat gold and a flat navy ground;
"E S T O N I A" letter-spaced and "MAURITANIA" solid, weight 500) through the platform model (960 px, q70, 4:2:0).
Error of each reading against the drawn ratio, worst and best over grounds, ratios and both names (flat grounds):

| frame | px (at 960) | c7: model scaled back up | c8 r1: own size, surround from 1 px | **M1: own size, encoded-frame surround** | rejected: plain coverage + M1 surround |
|---|---|---|---|---|---|
| 16:9 | 30 (15.0) | -59 .. -36 % | -33 .. -9 % | **-32 .. -8 %** | -23 .. -9 % |
| 16:9 | 32 (16.0) | -57 .. -34 % | -16 .. -7 % | **-16 .. +0 %** | -14 .. -5 % |
| 16:9 | 34 (17.0) | -54 .. -30 % | -14 .. -4 % | **-14 .. -4 %** | -12 .. -5 % |
| 16:9 | 36 (18.0) | -48 .. -24 % | -10 .. -3 % | **-7 .. -2 %** | -9 .. -3 % |
| 16:9 | 40 (20.0) | -51 .. -24 % | -13 .. -5 % | **-9 .. -3 %** | -10 .. -4 % |
| 16:9 | 48 (24.0) | -50 .. -22 % | -11 .. +0 % | **-9 .. -2 %** | -11 .. +0 % |
| 9:16 | 27 (24.0) | -23 .. -12 % | -10 .. -1 % | **-8 .. +3 %** | -11 .. +3 % |
| 9:16 | 30 (26.7) | -35 .. -16 % | -9 .. +1 % | **-7 .. +1 %** | -7 .. +1 % |
| 9:16 | 34 (30.2) | -31 .. -10 % | -6 .. -2 % | **-6 .. +3 %** | -4 .. +2 % |

- Every reading ranks the four ratios correctly on every size and ground, flat and textured (0 violations in 72
  series). The c7 reading (the model's frame scaled back up) is 22-59 % low on every 16:9 size and 10-35 % low on 9:16.
- The M1 reading (the model's own size; a glyph's surround from 2 px, its first px band at its median: the caption
  gate's reading of an encoded frame, lander ruling 2026-11-28) recovers every case within 10 % from 18 px at the
  model's width (16:9 36 px, every 9:16 size). Round 1's own-size reading (surround from 1 px) is 10-13 % low at 40-48
  px on 16:9 and at 27 px on 9:16.
- Under 18 px at the model's width no reading recovers it: at 30 px (15 delivered) a 6:1 name reads 8-32 % low, and
  the same reading of the same frame encoded at q95 instead of q70 reads within 5 %. The loss is the encode's, not the
  instrument's. So map labels are floored at 18 px at the model's width (`MAP_DELIVERED_PX`): **36 px on 16:9** (was
  30); 9:16 keeps TYPE_FLOOR's 27 (24 delivered). Judgement J9 (below): this changes an accepted base item.
- Tried and rejected: the plain coverage for the label's mask (rows joined by their maximum, d92b4307): solid names
  read up to 11 % low at 40-48 px (16:9) and 27 px (9:16). Round 1's compositing is kept.
- Tests: `test_m1_the_native_reading_recovers_known_drawn_contrast_at_every_map_label_size` (both ratios, the floor
  and the largest name, the c7 reading shown to fail), `test_m1_the_16x9_map_floor_is_where_the_encode_keeps_the_drawn_contrast`.
- Proposed amendment to the c7 decision text (R1): "16:9 and 9:16 frames are gated on the project's platform model
  (960 px, q70, 4:2:0) read at its own size, with the encoded-frame surround (2 px, first band at its median); map
  labels are at least 18 px at the model's width."

### M4: a label's own marks are not its ground
`own_marks_between` takes the pixels a label's own marker (dot, pin, target, area disc) and leader change on the
judged frame (the frame drawn again without them); `measure_scaled` leaves them, spread 2 px, out of that label's ring
and glyph surround on every view (typography's `exclude`, opt-in, default unchanged). Other labels' marks stay ground.
16:9 "five" now names **5 of 5** (re-pinned 4 -> 5 in test_r4_graphics); s4242 random routes pass both ratios.

### M2: the three newly declined maps
- **Richat 16:9** (1793474843): made at 09781df4, its home name in its fill at 85 % ink (6.04:1 as drawn). The
  plate-once alternative for home names is in (`home_plate_plates`: short on its first check, the held INK plate,
  bone on it, where it stands, at the gate; a second shortfall declines); test
  `test_m2_the_home_name_short_once_takes_the_held_plate_where_it_stands`.
- **Kailasa 9:16** root cause: inside the ring was the light gold relief below the plate. The site's name is set on
  two rows (KAILASA TEMPLE, / ELLORA CAVES) on the held plate, and the plate is cut into one band a row at the
  midpoint between rows, each as wide as its own row. The comma at the end of the longer first row hangs within a
  ring of that cut, and past the second row's end the band below it is not plate. Not the pin or the region line.
  Fix by construction: each row's width is carried a ring deep across the cut (`plate_ring_extra`). Test
  `test_m2_a_several_row_plate_holds_the_ring_past_its_longer_rows_end` (1.70 on the platform view without it).
  Evidence: round2/kailasa_comma_ring_r1plate_x4.jpg (the first-check frame, 4x).

### M3 and the corpus, base -> tip (default palette, all 56 renders)
Base 1a29f7ac (corpus_base), tip 09781df4 (corpus_tip3), poster only, 2 workers. "Under 4.5" is the independent
measure (round2/deliver2.py on every chain: drawn, x264, the platform model at its own size with the M1 surround, the
9:16 slide; plain coverage and the label's own marks left out: stricter than the gate by up to 11 %), the same
instrument on both trees (the base has no own-mark records, so its pins count as ground).

| | base | tip |
|---|---|---|
| 9:16 (28): names drawn / withheld for contrast / declined | 166 / 0 / 3 | **201 / 0 / 0** |
| 9:16: halos / plates / under 4.5 (worst) | 64 / 39 / 5 (1.89) | **0 / 38 / 0 (4.68)** |
| 16:9 (28): names drawn / withheld for contrast / declined | 113 / 99 / 0 | **198 / 0 / 0** |
| 16:9: halos / plates / under 4.5 (worst) | 4 / 79 / 36 (1.89) | **0 / 25 / 0 (4.92)** |
| median / worst / total runtime | 728 s / 2990 s / 13.8 h | **166 s / 576 s / 2.7 h** |

- **9:16 measures better** (M3): every 9:16 render draws at least as many names as the base except one; the three
  Aswan maps the base declined are drawn (11 names each); Kailasa 9:16 is drawn (8 names, base 7); Richat's ALGERIA
  (withheld at round 1, 4.37 on the slide) is drawn on all six Richat 9:16 maps. No ladder code came back.
- The one 9:16 loss: **Singing Colossi 9:16 has no scale bar** (10 -> 8 names): with its figures 19 px off the bar
  (ruling M6, binding) no corner of the content box holds the bar clear of the names, pin and coasts at any round
  length; recorded on the ledger. Scale bars omitted on 9:16: 10 base -> 11 tip; on 16:9: 7 -> 0.
- The 4.68 worst is a label at the gate's own check (the independent reading is stricter); no label reads under 4.5
  on any chain.
- Per-render rows: round2/compare_default.txt; summaries round2/sum_base_r2.json, round2/sum_tip3.json.

### Revert table (round 2)
Each guard reverted alone in a clean tree, its test run (round2/revert2.py; rows 1-15 are round 1's, re-run):
all 15 round-1 guards FAIL their test when reverted (proven). Round 2:

| revert | test | result |
|---|---|---|
| M1 surround from 1 px | test_m1_the_native_reading_recovers_known_drawn_contrast_at_every_map_label_size | FAILS (proven, at 09781df4: 10.0 % low on the 9:16 floor's 8:1 case) |
| MAP_DELIVERED_PX 0 (16:9 floor 30) | test_m1_the_16x9_map_floor_is_where_the_encode_keeps_the_drawn_contrast | FAILS (proven) |
| own marks ignored | test_m4_a_labels_own_dot_is_left_out_of_its_ring_on_every_view | FAILS (proven) |
| home plate never reaches | test_m2_the_home_name_short_once_takes_the_held_plate_where_it_stands | FAILS (proven) |
| cross-cut row boxes dropped | test_m2_a_several_row_plate_holds_the_ring_past_its_longer_rows_end | FAILS (proven: 1.70) |
| platform view scaled back up (c7) | test_the_platform_model_is_judged_at_its_own_size | FAILS (proven) |

### Judgement calls (round 2)
- J9: the 16:9 map label floor rises from 30 to 36 px (18 px at the model's width), forced by M1's pass mark: under
  it the q70 encode itself takes the drawn contrast down. The lander accepted 30 px as base; one constant reverts it.
  Its cascade: observed type sizes re-declared; place steps on 16:9 start at 36; the site's step stays from
  place.px (48, 1.33x the place labels); rr8 16:9 now names its home and is drawn (re-pinned).
- J10: the plain-coverage mask (d92b4307) was reverted after the calibration (09781df4); its corpus (corpus_tip2)
  is superseded.
- J11: the independent measure keeps the plain coverage (stricter than the gate) so the base's re-measure stands.
- typography gained an opt-in `exclude` (ring and glyph surround); every caller that does not pass it is unchanged.

### Other palettes (M5, stated subset)
- **second** palette, 4 renders (Amber 1792790550 and Damascus 1792732472_short, both ratios), same instrument both
  trees: names drawn 21 -> 29, withheld for contrast 8 -> 0, halos 5 -> 0, plates 6 -> 4, under 4.5 1 -> 0 (worst
  4.02 -> 5.13), declined 0 -> 0, median 546 -> 201 s. 9:16: 13 -> 13 names.
- **second-colours**: not run in round 2 (time box; the base needs about 12 min a render). Open.

## Round 3 (review F1, F2, F3, F10; tip 72dcbf58, render code f65436f7)

Scratch: `the scratch folder qf-scratch-c8\maps16\round3\` (the reviewer's corpus, harness and measure, copied with paths only
changed; geo cache private). Corpus `corpus_r3`: 56 default renders, 7 second, 10 second-colours.

**F3, root cause (proved before the fix).** An instrumented render (`dbg_harness.py`; its PNGs are byte-identical to
the review's sc_tip) logged every GroundCalm made and drawn (`dbg/*.calm.jsonl`):
- every known ground drawn into a map's base came from `_place_name`'s frames-only branch (Odessa 9:16 sc: 38 of 38;
  Kailasa 16:9 sc: 21 of 21; none from the drawn-into-base branch). Those names are drawn by the frames only while
  wholly inside the safe box and then fade; their calm stayed in the base on every later frame: the ghost pills.
  No frame-space calm meets any ghost box (`calm_at.py`).
- `GroundCalm` calmed every pixel of its footprint whatever region it was in: the stains over borders and coasts.
- Intervention: with the fix, ghost.py finds 0 regions against base on Kailasa 16:9 sc and Odessa 9:16 sc
  (agreement 1.000), and against round 2 exactly the reviewer's three Odessa boxes, now lighter.

**Fix by construction.** The known ground is clipped to the regions under the name's ink (`GroundRegions`, the resting
frame's countries and sea, set once per plan), 3 px short of their edge; a base name to its own land; a frames-only
name's ground is drawn with it on each frame (`transient_ground`), its halo found on a calmed copy.

**F2.** Shorter round bars are tried first (Colossi 9:16 has no dual-unit one: 100 MI has no KM tick that reads); then
the bar and its figures on their own held plate (a land border may pass under it); then the legend corner. M6 air
kept. 12 renders now take a plate (3 plate, 9 legend corner), 11 of them 9:16 maps with no bar at base or round 2.

**F10.** Rimini to Guaita Tower is drawn at both ratios; SAN MARINO on the held plate (16:9 16.7:1, 9:16 10.9:1).

Pairs (`round3/`): f3_kailasa_169_second-colours, f3_kailasa_916_second-colours, f3_odessa_916_second-colours,
f3_wieliczka_169_default (round 2 | round 3); f2_colossi_916_default and f10_sanmarino_169_default (base | round 2 |
round 3).

**Open (regression found by the no-regression run, not fixed):** 5 neighbour-name instances are now withheld for
contrast, all 16:9: CYPRUS on Damascus (default 3.56, second 3.49) and BRAZIL on Nazca (1792961797 default 2.29,
1793247464 default 2.29 and second 2.11). Their measured ring
reaches the light border or coast line beside them; round 2's calm dimmed that line. Proposed: placement keeps a name's
ring inside its own region (the neighbour and base-name placement air from 6 px to the delivered ring), then rerun the
corpus.

## Round 5 and 5v (render code 2eda398c; verification round 5v, no code changes)

Round 5 fixed the Aswan pin under its plate by placement (`round5/aswan_169_pin_r4_vs_r5.jpg`) and diagnosed the Hal
Saflieni 16:9 faint region as a base artefact (`round5/hal_saflieni_169_faint_region.jpg`). Round 5v ran the full
corpus at 2eda398c (56 default + 7 second + 10 second-colours renders, 3 workers; 76 render files made, 0 errors) and
the reviewer's measures over it. CI 46826706382 (2eda398c): green, all 8 shards and `test`.

### Counts base -> round 3 -> round 5 (compare5.py; same stems as base)
| set | ratio | n | declined | names | withheld (contrast) | bars | rmeasure worst / < 4.5 | bars lost vs base |
|---|---|---|---|---|---|---|---|---|
| default | 9:16 | 28 | 3 -> 0 -> 0 | 133 -> 156 -> 156 | 0 -> 0 -> 0 | 15 -> 27 -> 22 | 5.67 / 0 | 0 |
| default | 16:9 | 28 | 0 -> 0 -> 0 | 70 -> 136 -> 138 | 99 -> 3 -> 1 | 21 -> 28 -> 28 | 5.74 / 0 | 0 |
| second | 9:16 | 4 | 0 -> 0 -> 0 | 21 -> 21 -> 21 | 0 -> 0 -> 0 | 3 -> 4 -> 4 | 5.27 / 0 | 0 |
| second | 16:9 | 3 | 0 -> 0 -> 0 | 9 -> 18 -> 18 | 12 -> 1 -> 1 | 2 -> 3 -> 3 | 5.33 / 0 | 0 |
| second-colours | 9:16 | 5 | 1 -> 0 -> 0 | 25 -> 32 -> 32 | 0 -> 0 -> 0 | 3 -> 5 -> 5 | 5.28 / 0 | 0 |
| second-colours | 16:9 | 5 | 0 -> 0 -> 0 | 13 -> 28 -> 28 | 21 -> 0 -> 0 | 4 -> 5 -> 5 | 5.33 / 0 | 0 |

Median seconds per render (shared machine): default 9:16 498 -> 185 -> 209, 16:9 943 -> 190 -> 191.
Default 9:16 bars 27 -> 22 against round 3: Roman 9:16 x2 and Richat 9:16 x3 have none now (neither had one at base);
each refused legend corner is logged ("would cover N px of the home, an island or a lake").

### Reviewer-measure pass marks (round 3 -> round 5)
| measure | pass mark | round 3 | round 5 |
|---|---|---|---|
| labels under 4.5 (rmeasure) | 0 | 0 (575 rows, worst 5.27) | 0 (568 rows, worst 5.27) |
| declined | 0 | 0 | 0 |
| withheld names that round 2 drew | 0 (CYPRUS only with proof) | 5 (CYPRUS x2, BRAZIL x3) | 2, both CYPRUS (Damascus 16:9 default 3.56, second 3.49), each with the log "no place on its land holds its ring (... eroded by every form is empty)" |
| scale bars lost against base | 0 | 0 | 0 (Colossi 9:16 keeps its bar, legend lr) |
| bar plates over named places, islands or lakes at or above the floor | 0 | not measured | 0 of 7 plated bars over a drawn label (barmeasure.py); the 7 crops show no whole island or lake under a plate |
| ghost regions (ghost.py, framings that agree) | 0 | 0 named (Hal Saflieni region open) | 0 (default 53 pairs, second 7, second-colours 9) |
| calm crossing a boundary (stain.py, aligned frames >= 0.97) | 0 | second-colours 0; default 10 held-plate rows + Damascus LEBANON | second and second-colours 0; default 9 aligned rows >= 200 px, the same labels as round 3 at equal or fewer px: Richat ADRAR PLATEAU (region plate), Amber CATHERINE PALACE (site plate, map and route 9:16), KHOLAT SYAKHL (route 9:16 plate), and Amber route 16:9 CATHERINE / PALACE / KHOLAT SYAKHL (ink, no plate: 2342 / 2342 / 3684 px, unchanged since round 3, cause not diagnosed) |
| own pin under a site plate (f4measure.py) | 0 | not measured | 0 (default 58 plates, second 9, second-colours 12); Aswan 9:16 QUARRIES row 0 px |

### Confirmations (`round5/round5v_confirmations.jpg`, `round5/roman_916_no_bar.jpg`, `round5/round5v_plated_bars.jpg`)
- CYPRUS: withheld on Damascus 16:9 default (3.56) and second (3.49). The log has the proof: "no place on its land
  holds its ring (25 px: the land eroded by every form is empty)".
- BRAZIL: drawn on Nazca 1793247464 16:9 default and second, and on 1792961797 default.
- Colossi 9:16: its bar is drawn, on a plate at the legend corner lr, over a mainland coast.
- Roman 9:16 (1793161347, 1795857682): no bar. The ll corner would cover 6484 px of the home and ul 191 px of a
  feature, so both are refused. That matches base, where Roman 9:16 had no bar either.
- Aswan 9:16 row 2 (QUARRIES): 0 own-mark px under the plate in default and second-colours
  (`round5/aswan_916_r3_vs_r5.jpg`).
- Hal Saflieni 16:9: the leader layout at round 3 and at round 5 (`round5/hal_saflieni_169_leader_r3_vs_r5.jpg`). Its
  log records "no clear place for the site's name on a leader; set at the first inside the box".
