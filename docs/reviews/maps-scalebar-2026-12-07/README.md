# Map scale bar rebuilt as a two-sided ruler (D-14), and repairs that can reach a graphic (D-16), 2026-12-07

Branch `claude/rc-maps`, based on `72364944`. The defects are D-14 and D-16 from the dev run of 2026-12-07
(`run_nazca_lines_runway_paradox_1796698298`).

## D-14: what went wrong

The run's `graphic_map.mp4.scale.json` recorded 200 KM at 92.3 px and 60 MI at 44.6 px on a 1080-wide frame. Both
labels were wider than their runs. Each label was then centred on its own tick, so both started at the zero end and
stacked, and the bar read as "200 KM = 60 MI". Two root causes:

1. **The rule allowed it.** A run only had to hold 0.6 of its label's width (`SCALE_LABEL_HOLD`). A label wider than
   its run was centred on its tick.
2. **The font was measured at the wrong size.** `scale_bar()` measured the labels in a 24 px face, but they are drawn
   in `scale_label_font()`: 27 px on 9:16 and 30 px on 16:9. Labels 84 px wide passed runs as short as 46 px.

The old code did this on 13 of the 15 9:16 maps that drew a bar (table below: "30 MI" at 52 px, "150 KM" at 54 px,
"60 MI" at 42 px, and so on).

## Rules, as built

1. **Two-sided ruler.** One line with the primary unit above it and the secondary below it. The zero tick points up
   and down, the primary's end tick points up and the secondary's points down. Every label is anchored the same way:
   **the right edge of its ink sits on its own tick** (`scale_bar_label_specs`). Centring is gone.
2. **Long enough to read.** A unit's run must hold its own label: `scale_run_need` = the label's ink width in the
   drawn font + `SCALE_RUN_AIR` (12 px), and at least `SCALE_SHORT_MIN_PX`. `scale_bar()` measures in the frame's
   drawn font. `scale_bar_family()` offers a bar only if it is readable (`scale_bar_readable`). Dual-unit bars come
   first, then readable one-unit bars. The family ends with the shortest readable one-unit bar at a round value
   (`SCALE_SECONDARY_STEPS`, for example "250 KM"), because the 1-2-5 series jumps from a length too short for its
   label straight to one 2.5x longer. Where no length up to the range's top holds its label (a continent-scale map),
   the shortest one that does is used, one step over the top.
3. **Placement.** The ruled furniture search is unchanged (`furniture_scale_bar`). It starts at the lower-left corner
   of the content box (`get_text_box`). On 9:16 that is the Reel box's text column, x 137-824 and y 330-1090: above
   the caption band (`safe_zones.CAPTION_BAND`, which starts at y 1130), and left of the right-hand action rail
   (`safe_zones.REEL`, which ends at x 848). On 16:9 it is title-safe, with the lower-right corner tried last because
   of YouTube's timestamp. The search then tries the other corners. It keeps `SCALE_LABEL_PAD` from every word, the
   marker and its label, the globe inset and the water names, and it keeps clear of borders and coasts. It prefers a
   place off the home country's fill, within the unit order of rule 6.
4. **Contrast by construction.** Unchanged: figures on their known ground, then the overlay-label rule, then the
   bar's own held plate (`scale_bar_plate`) when no clear bare place exists. The `.contrast.json` record now also
   goes into `.scale.json`.
5. **Honest metadata.** `.scale.json` (maps and, new, routes) gains `labels[]`, each with `name`, `text`, `side`, ink
   `box`, `tick_x` and `run_px`. It also gains `anchor` ("ink_end_on_tick"), `zero_x`, `line_y`, `font_px`,
   `corner`, `content_box`, `contrast` and `faults`. `scale_bar_faults()` checks these rules:
   - each label's ink ends within 1 px of its tick;
   - each label starts at least `SCALE_RUN_AIR` past the zero tick;
   - the two labels never overlap;
   - the bar's box is inside the content box;
   - the bar is clear of the map's words and marker;
   - each figure measures at least `brand.TEXT_CONTRAST` (4.5:1).

   A test-suite fixture (`tests/conftest.py::scale_bar_layout_checked`) fails any test whose map or route draws a bar
   that breaks a rule.

6. **Which bar (round 2, lander ruling of 2026-12-08: the audience is American and reads miles).** The bar is
   chosen by (a) readable (`scale_bar_faults` empty, every figure at least 4.5:1), then (b) dual-unit, then (c) off
   the home country's fill. `furniture_scale_bar` searches every dual-unit bar first: a clear bare place off the home's
   fill, a clear plate off it, then a clear place on it. Only where no dual bar has a legal place (clear of borders,
   coasts, words, the marker, the globe and the water names, on its plate if needed) does it try the one-unit bars, in
   the same order. A dual bar on the home's fill therefore beats a one-unit bar off it. Where no bar of either kind
   has a legal place, the ruled fallback (the fewest border and coast px) is unchanged and spans every bar.

## Measurements (real run data: each topic's latest run place and narration; 9:16 last frame, plus a 16:9 sample)

Every after-render has `faults: []`, and every bar figure measures at least 7.2:1 (the gate is 4.5:1). The after
renders are round 2 (the unit order above). Full records are in `measurements.json`.

| frame/topic | before: bar | after: bar | after: label ink boxes, tick x | after: contrast | after: placement | after: faults |
|---|---|---|---|---|---|---|
| 916/amber_room_heist | 100 KM 107 px / 30 MI 52 px | 100 KM 107 px | 100 KM [683, 985, 767, 1004] tick 767 | 7.3 | keepoff-ll box [657, 985, 770, 1038] | none |
| 916/damascus_steel_nanotubes | 100 KM 238 px / 40 MI 153 px | 100 KM 238 px / 40 MI 153 px | 100 KM [654, 330, 738, 349] tick 738; 40 MI [584, 394, 653, 413] tick 653 | 7.3, 7.2 | keepoff-ul box [497, 330, 741, 413] | none |
| 916/gol_gumbaz_whispering_gallery | 200 MI 115 px / 150 KM 54 px | 200 MI 115 px | 200 MI [411, 490, 495, 509] tick 495 | 7.3 | keepoff-ul box [377, 490, 498, 543] | none |
| 916/greek_fire_siphon | 100 KM 152 px / 40 MI 98 px | 100 KM 152 px / 40 MI 98 px | 100 KM [488, 995, 572, 1014] tick 572; 40 MI [449, 1059, 518, 1078] tick 518 | 7.3, 7.2 | keepoff-ll box [417, 995, 575, 1078] | none |
| 916/hal_saflieni_hypogeum | 10 KM 116 px / 4 MI 74 px | 10 KM 116 px / 4 MI 74 px | 10 KM [188, 995, 256, 1014] tick 256; 4 MI [162, 1059, 214, 1078] tick 214 | 14.7, 14.8 | ll box [137, 995, 259, 1078] | none |
| 916/kailasa_temple_monolith | 500 KM 182 px / 200 MI 117 px | 300 KM 109 px | 300 KM [164, 450, 250, 469] tick 249 | 10.5 | fallback-bare-ul box [137, 450, 252, 503] | none |
| 916/nazca_lines_runway_paradox | 200 KM 92 px / 60 MI 45 px | 250 KM 115 px | 250 KM [491, 370, 576, 389] tick 575 | 7.4 | keepoff-ul box [457, 370, 578, 423] | none |
| 916/odessa_catacombs | 200 KM 129 px / 80 MI 83 px | 150 KM 97 px | 150 KM [193, 1025, 277, 1044] tick 277 | 10.6 | ll box [177, 1025, 280, 1078] | none |
| 916/richat_structure_sahara_eye | 200 KM 87 px / 60 MI 42 px | 250 KM 108 px | 250 KM [164, 490, 249, 509] tick 248 | 14.7 | plate-ul box [137, 490, 251, 543] | none |
| 916/roman_self_healing_concrete | 100 KM 88 px / 30 MI 43 px | 150 KM 132 px | 150 KM [428, 330, 513, 349] tick 512 | 10.4 | ul box [377, 330, 515, 383] | none |
| 916/singing_colossi_of_memnon | 200 MI 144 px / 150 KM 67 px | 200 MI 144 px | 200 MI [480, 1025, 565, 1044] tick 564 | 10.4 | ll box [417, 1025, 567, 1078] | none |
| 916/trepanation_miracle | no bar (omitted, recorded) | 300 KM 108 px | 300 KM [723, 410, 808, 429] tick 808 | 10.7 | fallback-plate-ul box [697, 410, 811, 463] | none |
| 916/tunguska_event_1908 | 500 KM 135 px / 200 MI 87 px | 500 KM 135 px | 500 KM [631, 450, 715, 469] tick 715 | 7.3 | keepoff-ul box [577, 450, 718, 503] | none |
| 916/unfinished_obelisk_aswan | 200 MI 142 px / 150 KM 66 px | 200 MI 142 px | 200 MI [559, 1025, 643, 1044] tick 642 | 10.4 | ll box [497, 1025, 646, 1078] | none |
| 916/voynich_manuscript | 200 KM 144 px / 80 MI 93 px | 200 KM 144 px / 80 MI 93 px | 200 KM [560, 915, 644, 934] tick 644; 80 MI [525, 979, 593, 998] tick 593 | 14.8, 14.7 | ll box [497, 915, 647, 998] | none |
| 916/wieliczka_salt_mine | 200 KM 160 px / 80 MI 103 px | 200 KM 160 px / 80 MI 103 px | 200 KM [376, 490, 460, 509] tick 460; 80 MI [335, 554, 403, 573] tick 403 | 7.5, 7.4 | keepoff-ul box [297, 490, 463, 573] | none |
| 169/amber_room_heist | 100 KM 190 px / 40 MI 122 px | 100 KM 190 px / 40 MI 122 px | 100 KM [813, 703, 905, 724] tick 906; 40 MI [762, 787, 838, 808] tick 838 | 7.3, 7.3 | keepoff-ll box [713, 703, 909, 808] | none |
| 169/nazca_lines_runway_paradox | map not drawn | map not drawn |  |  |  |  |
| 169/richat_structure_sahara_eye | 200 KM 154 px / 80 MI 99 px | 200 KM 154 px / 80 MI 99 px | 200 KM [217, 703, 309, 724] tick 310; 80 MI [180, 787, 255, 808] tick 255 | 15.0, 15.0 | ll box [153, 703, 313, 808] | none |
| 169/singing_colossi_of_memnon | 200 MI 222 px / 150 KM 103 px | 200 MI 222 px | 200 MI [285, 744, 377, 765] tick 378 | 10.4 | ll box [153, 744, 381, 808] | none |

Notes on the table:

- **Corner names.** `ll`/`ul` = clear, bare, off the home country's fill. `plate-*` = on the bar's held plate.
  `keepoff-*` = clear, but on the home country's fill (no clear place off it). `fallback-*` = the least border or
  coast px under it.
- **Nazca on 16:9.** The map is declined before and after ("the site's name 'NAZCA' is under the gate"). That is a
  separate defect and is not touched here.

## Both units: where they show, and why not elsewhere

Dual-unit bars: **5 of 16 on 9:16** (Damascus, Greek fire, Hal Saflieni, Voynich, Wieliczka; round 1 had 4) and
**2 of 3 on 16:9** (Amber, Richat). Round 2 brought Damascus ("100 KM / 40 MI", 238 px, on Syria's fill, upper left)
and Greek fire ("100 KM / 40 MI", 152 px, on Turkey's fill, lower left) back from one-unit bars off the home fill
("40 KM" and "60 KM" in round 1).

The 11 one-unit bars on 9:16 have one of two reasons, checked on the same renders (the dual tier placed alone):

| map | readable dual bars in the family | the dual tier alone | drawn |
|---|---|---|---|
| Gol Gumbaz, Colossi, Tunguska, Aswan (and Colossi 16:9) | none: no dual length both reads apart and holds each label | - | one unit, clear |
| Amber | 200 KM / 80 MI, 214 px | no place inside the content box clear of the words | 100 KM, keepoff-ll |
| Richat | 500 KM / 200 MI, 216 px | no place | 250 KM, plate-ul |
| Roman concrete | 200 KM / 80 MI, 176 px | no place | 150 KM, ul |
| Trepanation | 500 KM / 200 MI, 180 px | no place | 300 KM, fallback-plate-ul |
| Odessa | 200 KM / 80 MI, 129 px | only the ruled fallback, over 21 border/coast px | 150 KM, ll |
| Nazca | 500 KM / 200 MI, 231 px | only the ruled fallback, over 104 border/coast px | 250 KM, keepoff-ul |
| Kailasa | 500 KM / 200 MI, 182 px | only the ruled fallback, over 342 border/coast px | 300 KM, fallback-bare-ul (68 px) |

So no one-unit bar is drawn where a readable dual bar had a legal place.

The lower-left of the content box holds the bar clear and off the home fill in 5 of the 16 9:16 maps (Hal Saflieni,
Odessa, Colossi, Aswan, Voynich) and in 2 of the 3 16:9 ones (Richat, Colossi); Amber and Greek fire take the
lower-left on the home fill. Elsewhere the ruled search moves the bar to the upper band, where the lower-left is taken
by the locator globe, a sea's name or a border.

## Worst case, honestly

- **Kailasa and Trepanation 9:16: no bar of either kind has a legal place.** Both draw the ruled fallback: Kailasa
  "300 KM" bare with 68 border/coast px under its halo (the dual bar's least would be 342 px), Trepanation "300 KM" on
  its plate over 362 px. One unit, and not clear of the lines R6/R7 protect.
- **Nazca 9:16.** One readable unit, "250 KM" at 115 px, on Peru's fill (`keepoff-ul`, accepted by the lander). The
  only dual bar, "500 KM / 200 MI" at 231 px, reaches a place only over 104 px of border and coast. The lower-left holds
  the globe and SOUTH PACIFIC OCEAN.
- **Seven bars sit on the home country's fill** (Amber, Damascus, Gol Gumbaz, Greek fire, Nazca, Tunguska,
  Wieliczka), now by rule for Damascus and Greek fire: a dual bar there beats a one-unit bar off it.

## Option B, considered and rejected

Option B fixed the bar to the lower-left corner on its held plate, letting the plate cover a coast or a border
(Google Maps' convention). It reached the corner on 10 of the 16 9:16 maps; Nazca (globe and ocean name), Gol Gumbaz,
Kailasa and Wieliczka fell back to the ruled search, and Richat, Roman and Trepanation drew no bar (it ran on a
snapshot without the short one-unit fallback). It breaks the lander rulings R6/R7 ("boundaries are truth"), and the
lander rejected it on 2026-12-08. Its renders are not kept.

## D-16: repairs that can reach a graphic

The scene planner locks each of our graphics to the beat that names it (`lock_narrative_graphics`). A re-plan
"replacing the flawed map" with a photo therefore still showed the map. Three passes, about 40 minutes, ended blocked
on the same finding. The new `src/graphic_repair.py` works through the real loop in `main.py`:

1. **Locate.** Each video-check finding (`beat_images.picture_findings`) is placed on the plan's source for its beat,
   with its time span and its bytes' sha256.
2. **Redraw or drop.** A finding on one of our graphics either redraws it or withdraws it:
   - If it names a known defect (`GRAPHIC_FIXES`: a map's or a route's scale bar), the graphic is redrawn with the
     fix. `make_all(only=[name])` runs with `payload["graphic_repairs"]`, so the bar is withheld and the omission is
     recorded. The fix is part of the cache key, so the faster (retimed) draws carry it too.
   - Otherwise, or if the redraw did not change the bytes, the graphic is withdrawn from the planner's choices, and
     the re-planned photo shows.
3. **Stop on an identical span.** After the next plan, if every flagged span still shows the same source with the
   same bytes, and no audit defect is being repaired, the loop stops before rendering. The review shows the last
   render, and the card's first note says which finding the repair could not change.

## Files

- `916_<topic>.jpg`: before/after, half-size 9:16 last frame, the bar boxed, with the bar at full size underneath.
- `169_<topic>.jpg`: the 16:9 sample pairs.
- `contact_after_916.jpg`, `contact_after_169.jpg`: every after.
- `measurements.json`: every record.

Renders were made with `render_map` on each topic's latest run (place and narration from its lineage record). The
before renders used `72364944`; the after renders used this branch (round 2).
