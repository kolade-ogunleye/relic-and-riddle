# maps16, design freeze cycle 8: map labels by construction (evidence)

Base 1a29f7ac (claude/freeze-int6), tip 307c4de9 for every render below (render code frozen there; later commits are
tests and docs). Dev corpus: every unique dev-run map input (27 maps) plus the Amber route, both ratios, poster
only (the resting frame the gate judges), harness and measure scripts in C:\tmp\qf-scratch-c8\maps16\.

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
home drop recorded; site plate-once; per-stop keys. Table: C:\tmp\qf-scratch-c8\maps16\revert.json.
