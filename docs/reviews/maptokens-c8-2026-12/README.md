# maptokens, freeze cycle 8 (post-merge stream, 2026-12-03)

Base: `claude/freeze-int6` at `1cd045e1` (captype and maps16 merged). Branch `claude/freeze-maptokens-c8`.
Scratch: `qf-scratch-c8\maptokens\` (collections, judge outputs, corpus renders, measures).

Scope (PANEL10-PREP, "Post-merge stream maptokens"; captype rulings "Map size ladders" and "16:9 step at 30 px";
maps16 merge rulings S3-2):
1. the map size ladders in the token table as map roles, one system;
2. the judge's frame record;
3. R8's drawn-plate keep-out extended to the bare scale bar (Aswan 16:9);
4. every maps16 gate held.

## 1. Map roles in the token table

`src/brand_system.py` now holds two map roles (`MAP_ROLES`), answered by `role_sizes` / `token_problem` like every
TYPE role. Their ladders are derived from the place tokens and the canvas floors (`map_steps`, `map_floor_px`,
`map_floored_px`), and graphics reads its place and site steps, its map floor, `MAP_DELIVERED_PX` and `PLACE_MIN_PX`
from there. There is one source: graphics no longer computes a ladder of its own.

| role | what draws it | tokens, 1080 x 1920 | tokens, 1920 x 1080 | rule |
|---|---|---|---|---|
| `map_label` | every word a map or route draws in the label face: the site's name and region line, a stop's name, the home's name (in its fill, outside, on its held plate), the neighbours' names (close-up and relief base), the seas' names | 48, 46, 44, 42, 40, 38, 36, 34, 32, 30, 28, 27 | 48, 46, 44, 42, 40, 38, 36 | `place.px` x `place.site_step` (48) down by `MAP_STEP_PX` (2) to the place labels' last step (`PLACE_MIN_PX` 28), each raised to the map floor; plus the map floor itself |
| `map_data` | the scale bar's figures (bare or on their plate) | 27 | 30 | the data-label floor (`TYPE_FLOOR`) |

The map floor is the frame's label floor raised to `MAP_DELIVERED_PX` (18 px) at the platform model's width: 27 px on
9:16, 36 on 16:9 (maps16 round 2, J9). The globe inset draws no text.

The label role's 16:9 step: `TYPE_FALLBACK["wide"]["label"] = 30`, the 16:9 label floor, as the label role's one
fallback tier on 16:9. The scale graphic's 16:9 line of meaning (`_render_scale_wide.mean_rows_at`, captype F1) now
steps under its band only to the label role's tiers (34, then 30), largest first, instead of a 1 px walk from the band
to 30. Next-larger proof: a tier is taken only when every larger tier under the band split the landmark line
(`test_the_wide_line_of_meaning_steps_only_to_label_tokens`).

### Sizes per site, before and after
Every map site draws exactly the sizes it drew at base: the roles changed and the ladder moved into the token table,
but no size moved. This is from the registry collection, every render_map / render_route key on both frames
(`maprecs_before.json`; the judge's per-key records at the tip):

| site (graphics) | before: role, px (9:16 / 16:9) | after: role, px |
|---|---|---|
| place_plate_set, marker_label_lines, label_plates_for, with_region_line, draw_plate (site and stop names) | label; 48, 34 / 48, 36 | map_label; the same |
| country_name, country_name_place, country_plate(s), country_spot, country_outside_place, `<lambda>` (home name) | label; 28 / 36 | map_label; the same |
| home_plate_plates, `<listcomp>` (held home plate) | label; 27, 28 / 36 | map_label; the same |
| close_neighbours, neighbour_plates, `_plan_thin` (neighbours) | label; 27 / 36 | map_label; the same |
| water_labels, `_italic_mask` (seas) | label; 27 / 36 | map_label; the same |
| relief_base, `_place_name` (names on the relief base) | label; 16, 42, 51 / 22, 65, 68 (base px) | map_label; the same (listed exception 1) |
| scale_bar_label_specs / `_scale_bar_plates` (bar figures) | data_label; 27 / 30 | map_data; the same |
| scale_bar (length rule, measure only) | data_label; 24 | map_data; 24 (listed exception 2) |
| `_render_scale_wide.mean_rows_at` (16:9 line of meaning's step) | label; 1 px walk from the band to 30 | label; 34 or 30 only |

### Listed exceptions (proposed for a ruling)
1. **`graphics:_place_name`, map_label (base names).** A neighbour's name drawn on the relief base, not on the frame.
   Its base px is the token `map_name_px` x the base's scale over the close-up's zoom
   (`_render_map`: `round(map_name_px * scale / zf)`), so at the close-up's rest on the frame it is the token (27 px on
   9:16, 36 on 16:9, within the base's rounding). The camera's zoom moves it through other sizes on the way in, as it
   moves the whole base.
2. **`graphics:ink_box`, map_data 24 (a measure, never drawn).** `scale_bar`'s length rule (a bar at least
   `SCALE_LABEL_HOLD` of its label's width) measures the figures at `SCALE_LABEL_PX` 24, under the token they are drawn
   at (27 / 30). Measuring at the drawn token changes which bar lengths hold, which is a render change, so it is
   proposed as a follow-up row.

## 2. The judge's frame record
`offtoken.py` (here; round 8's tool with the fix) collects the registry per registered surface (`registry|<key>`,
through `surface_registry.render_all(each=)`), so every draw is judged on the frame its key declares (tall 1080 x 1920,
wide 1920 x 1080, carousel 1440 x 1800). Round 8 collected the whole registry under one key and guessed: a layer at
least 480 px on its short side was its own frame (`ink_box` judged as a carousel canvas), and every line on a smaller
layer went unjudged. `font_engine._record_run_label` (draw_run's glyph path, which the scale bar's figures take)
now records its font's role, site and canvas. It was role None with no site: the registry's 188 "untagged" lines.

Counts on the same registry, judged both ways (`judge_both.py` in scratch; both trees collected per key):

| registry instrument | tree | draws | open off-token | ruled | untagged | colour |
|---|---|---|---|---|---|---|
| round 8 style (one key, guessed frames; 36,4xx lines unjudged) | int6 1cd045e1 | 55,345 | 6,917 | 207 | 188 | 0 |
| round 8 style | maptokens tip | 55,345 | 5,816 | 207 | 0 | 0 |
| per key, each surface on its own frame (the fixed record) | int6 1cd045e1 | 55,345 | 29,679 | 1,528 | 188 | 3,024 |
| per key | maptokens tip | 55,345 | 24,310 | 1,528 | 0 | 3,088 |

(Round 8 reported 7,996 open on captype's tree before maps16; 6,917 is the same instrument on int6.)

The fixed record judges every line, including the lines drawn on scratch layers (a plate, a measure, one glyph of a
tracked name), on its surface's frame, as the run surfaces were already judged. So the per-key count is larger than
round 8's. It is the honest figure: round 8 left 36,442 of these lines unjudged.

The +64 colour rows are the 16:9 line of meaning at 30 px, now on its label tier. Its STONE_LT-side tone (#b8b1a3)
is not one of the label role's colours (BONE, INK, GOLD), the same class as the 215 rows the 9:16 line of meaning
already has at 30 px. This is pre-existing, not changed here, and is listed for the colour ruling.

## 3. The bare bar's keep-out (R8 extended)
`furniture_scale_bar`: a bare place is clear only when its box grown by its figures' halo (`bare_footprint`,
`SCALE_LABEL_HALO_PX`, the box + 21 px that the merge review measured) covers no border and no coast (`hard | soft`,
the same marks R8's plate checks). Where no bare place is clear, R8's plate ladder is unchanged: own plate, legend
corner, then the ruled fallback.

Corpus result (`merge\barpx.py`, box + 21 px against the view's drawn country/coast edges):

| bar | maps16 merge (int6) | maptokens |
|---|---|---|
| bare bars with border/coast px under box + 21 | 17 renders: Amber 9:16 x5 (24), Greek fire 9:16 (18), Nazca 9:16 x2 (37), Odessa 9:16 x2 (19), Tunguska 16:9 (54), Aswan 16:9 x4 (41, 88) | **0**, but the ruled fallback below |
| Aswan 16:9 1792993374 / 1793056896 | ll, x 1473-1732, 88 px | ul, x 393-652, **0 px** |
| Aswan 16:9 1792985912 x2 | ll, x 1513-1676, 41 px | ll, x 1553-1716, **0 px** |
| Odessa 9:16 x2 | bare ll, 19 px | `fallback-bare-ll`, 19 px (no bare or plate place is clear; a plate would hide 21 px; same place as base) |
| plated bars | Richat 9:16 x3 0, Roman 9:16 x2 0; Kailasa 9:16 x3 189, Colossi 9:16 53 (ruled fallbacks) | the same |
| drawn / omitted | 81 / 1 | 81 / 1 |

The ruled fallback, added in this round: where no bare place and no plate place is clear, the bar takes the place,
bare or on its plate, whose footprint covers the fewest border/coast px. A tie keeps it bare, because a plate hides
the line it covers, while a bare bar's halo only lies over it. Without this, Odessa went from a bare bar over 19 px to a
plate hiding 21 px of border.

Crops (half size; red = the box + 21 px; left before, right after):
`aswan_1792993374_169_bar_before_after.jpg` (off the Red Sea coast to the upper-left, over the land; its figures
read 6.54 worst decile, against 9.93 at base) and `aswan_1792985912_169_bar_before_after.jpg` (40 px right, off
the coast).

## 4. Gates, re-measured on the 82-render corpus
Same corpus, probe, harness and measure scripts as the maps16 merge round (`qf-scratch-c8\maps16\r7c\` run.sh /
places.sh / probe.py / rmeasure.py / fields.py / platepx.py, `merge\barpx.py`). The renders are in
`qf-scratch-c8\maptokens\tip\`.

| gate | maps16 merge (int6) | maptokens |
|---|---|---|
| labels: delivered contrast rows under 4.5 (rmeasure, min of median and worst decile) | 0 of 617 | **0 of 617** |
| worst delivered (median / worst decile) | 5.07 / 4.88 | **5.07 / 4.88** |
| scale-bar rows, least | 6.56 | **6.48** (Tunguska 16:9's moved bar; 29 rows changed, all scale-bar rows of the 16 moved bars) |
| field edge step, frame fields: n / max / over 3 L* | 412 / 2.54 / 0 | **412 / 2.54 / 0** |
| field edge step, base fields | 18 / 0.93 / 0 | **18 / 0.93 / 0** |
| fields with more than one component; changed px outside own region | 0; 0 | **0; 0** |
| neighbour ink on flat LAND_TINT, 6:1 (`r7c\step1.py`) | 6.34 / 6.00 / 6.00 | **6.34 / 6.00 / 6.00** (default / second / second-colours) |
| land/sea CVD MIN_DE00 10 (r7d test) | pass | **pass** (test_freeze_c8_maps16.py, 40 selected incl. r7d: 40 passed) |
| microstate plates (LIECHTENSTEIN, SAN MARINO x 3 palettes): edge px under plate / plate + ring | 0 / 0 | **0 / 0** |
| bar plates | as the table above | the same |

Pixel diff against the merge corpus (`merge\pxdiff.py`): 66 of 82 renders are byte-identical. The 16 that changed
are the moved bars: Amber 9:16 x5, Greek fire 9:16, Nazca 9:16 x2, Tunguska 16:9, Aswan 16:9 x4 and Wieliczka 16:9
x2. Each diff's bounding box holds the old and the new bar only. No map label size moved: 0 site/size differences over
every registry site, before against after. So no snap was needed and no gate trade-off arose.

Not measured on real runs: the 16:9 line of meaning's step (a scale graphic, not in the map corpus). In the
registry, no surface reaches the step, so the registry sizes are unchanged. On a real run it now tries 34 and then
30, where it used to walk 1 px from the band. Where 35 held a landmark line whole before, it now sets at 34. The
reviewer should check Aswan and Wieliczka 16:9 (captype F1's pairs).

## Off-token count (registry)
Map surfaces (every registry render_map / render_route key): the only off-token draws left are the two listed
exceptions, the relief base's names (23 draws) and the scale bar's 24 px length measure (203 draws). Untagged lines:
188 before, 0 now.

Registry, per key (the fixed record): **29,679 open before, 24,310 after**. The remaining open rows are not map type.
Each needs a ruling or another stream's port. Proposed reasons:

| module (open draws at the tip) | what | proposed |
|---|---|---|
| masthead (7,590) | the YouTube second-palette masthead fit at 53.33 px (`<listcomp>`, `mk`, `_light_full_lift`): fit-ladder measures on scratch, judged on the frame now | measure-only sites (as `masthead:group_width`), or the masthead's declared YouTube step |
| graphics, non-map (12,005) | timelines (`ink_box`, `draw_plate`, `_plan_thin`, `_year_plates`, `_render_timeline_wide` 32 px), stat cards (`_stat_clip`, `_twin`, `frames`), cross sections (`_plan`, `compose`), the scale graphic (`<listcomp>` meaning lines 32-42, `quantity_plate`) | these ladders are lane A's graphics, not maps: the next port stream (timeline, stat, scale and section roles, the map roles' pattern) |
| design_cards (3,345) | `_plan` label 28 / credit / kicker 34 / display_m; `_ink` display_m | lane F's DEVIATIONS (hook/chapter ladders) extended, or ported |
| cover_design (476), youtube_thumbnail (132) | `_provenance` credit 30; `put` label 38/112 | lane B: declare the provenance credit step |
| callouts (432), then_now (90), end_card (11) | callout labels 38/44; then-now year figure 112/128 | owner streams |

This round brings the map type to 0 open, apart from the 2 listed exceptions. It does not bring the registry to 0.

## Tests and reverts
New: `tests/test_maptokens_c8.py` (8 tests). Each revert below was applied to the tip, its test run, and the file
restored (`revert.py` in scratch):

| revert | test | result |
|---|---|---|
| R1 role_sizes without its map-role branch | `test_map_roles_are_rows_of_the_token_table` | FAILS: 2 failed in 12.54s |
| R2 graphics' place ladder in 3 px steps again (its own, not the table's) | `test_map_roles_are_rows_of_the_token_table` | FAILS: 1 failed, 1 passed in 14.50s |
| R3 place_font tagged 'label' again | `test_no_map_draw_is_off_its_role_token` | FAILS: 1 failed in 102.26s (0:01:42) |
| R4 draw_run's run record without role and site | `test_no_map_draw_is_off_its_role_token` | FAILS: 1 failed in 101.09s (0:01:41) |
| R5 bare bar without the bare_footprint check | `test_bare_bar_keeps_its_halo_off_borders_and_coasts` | FAILS: 1 failed, 1 passed in 12.80s |
| R6 the 16:9 meaning step as a 1 px walk | `test_the_wide_line_of_meaning_steps_only_to_label_tokens` | FAILS: 1 failed in 17.41s |

Local runs: `tests/test_maptokens_c8.py` passes. The tree-scan set (test_brand_system*.py, test_freeze_lane_a_c4,
test_qf91_docs, the two identifier tests, the captype role tests, test_freeze_c8_maps16, lane A c3, scale bar,
captype F1) got 0 failures over the ~130 tests that ran before I stopped it to free the machine (shared, about 11 %
in 12 min). CI runs them all: see the hand-back.
`tests/fixtures/type_sizes_observed.json` is not regenerated: no size changed at any registry site (0 differences,
before against after, from the per-key draw records). observe_render was not re-run.
