# Layout c8, round 7 (builder r7, 2026-12-01): CI and revert table, F9 divider band, round-3 leftovers

Base 1a29f7ac; round 6 code 6298a75f (docs 7c40097d); round 7 code fc9d70e1, tests 5ebca3ab (+ this docs commit).
Measure: the reviewer's marker-colour method (scratch C:\tmp\qf-scratch-c8\layout\r7\: mk_social.py, analyze.py,
compare4.py, copied from r6). Default palette = the measure, second = the check. No API call, no spend, no
third-party call, no production write.

Files: `thennow_records.json` (F9 layout records, band geometry, planned contrast), `markers_reencode.json` (F9
markers on the H.264 frame and after the re-encode), `l5_grid_tiles.json` (L5), `revert_table.md`, `pairs\`.

## 1. CI and the revert table
- CI 46799360508 (6298a75f) and 46800861891 (7c40097d) failed: 7 tests in 6 files probed the Story body, which the
  accepted budget now withholds whole on their grounds. The r6 test's "budget off" assertion was also wrong (the
  drawn body sends the frame to copy_bottom at 470, not a lower copy_top edge).
- Restated, dated 2026-12-01 under the budget ruling (each names it in a comment). The tests that guard the body's
  drawing draw it with `STORY_COPY_BUDGET` False: test_no_cut_text, test_brand_system[band.body_gap_tall],
  test_still_layout (Antikythera), test_brand_overhaul (Story frame), test_freeze_c5_plates (hook pointer),
  test_r3_social (typeset glyphs). test_covers_carousel_round2 accepts a withheld body (no plates). test_layout_c8_r6
  asserts the copy_bottom construction.
- CI 46805124251 (fc9d70e1) then failed on 37 then-and-now tests: they pin the documented-place search, which the
  band replaced (F9). Restated (dated): the three then-and-now modules take an autouse fixture that runs them on
  the band flag set False (flag and place search deleted in r8) (the place search, kept until panel 10 judges the band), and the two callout tests that
  render then-and-now set it too. 133 passed locally on those files.
- Revert table: `revert_table.md`. Every guard fails when its rule is reverted.

## 2. F9: the divider ink band (src/then_now.py `_render_band`, `band_geometry`, `insert_band`, `band_panes`)
Construction, topic-agnostic:
- The divider is widened into a band of known INK that holds both markers. The photographs are framed by
  `frame_pair` on the canvas the band leaves, and the band is inserted at the canvas's resting split. So the band
  hides no photo pixel and no marker lies on a photograph, at rest or in motion.
- 9:16: a horizontal band at the split, THEN at the text column's left and NOW at its right, on one row.
  16:9: a vertical band at the split, THEN above NOW, centred, from the top of title-safe.
- The band's size is the markers' measured ink + `DIVIDER_BAND_PAD` (32 px at 1080) each side: 228 px (9:16),
  266 px (16:9) on the fixtures. It changes with the years' widths and the brand's faces, never with the photo.
- The band is static from the first frame: THEN is read on it while the old photo holds alone, and the divider wipes
  on the band's far side to the band's edge. The NOW marker enters on `thennow.marker_in` after the landing, as before.
- Type: kicker.colour / figure.colour where they hold contrast.high (7.0) on INK, else BONE (recorded in
  `band.fills`). No plate, halo, paper gate or place search is needed on a known ground.
- Records: `pane_records(..., panes=band_panes(...), ground="then_now_band")`. Each pane's subject is its own
  visible photograph's (the photo system's mask where one is known, else that pane's central region).
- the band flag set False (flag and place search deleted in r8) keeps the place search, for the revert test and until panel 10 judges the band
  (lean-code follow-up: delete it once the band is accepted).

| case | THEN covered share | NOW | r6 (THEN / NOW) | lowest marker after re-encode | on the H.264 frame |
|---|---|---|---|---|---|
| Memnon 9:16 | **0.0** | **0.0** | 0.103 / 0.048 | 7.64 | 10.0-10.1 |
| Memnon 16:9 | **0.0** | **0.0** | 0.044 / 0.037 | 4.97 | 10.0 |
| Roman 9:16 | **0.0** | **0.0** | 0.104 / 0.048 | 7.63 | 10.05 |
| Roman 16:9 | **0.0** | **0.0** | 0.073 / 0.072 | 4.95 | 10.04 |

Re-encode = the frame at 960 px wide, JPEG q70 4:2:0, scaled back, each line re-measured with TextPlate.measure
(`measure_tn.py`). The 16:9 kicker is the lowest line (4.95-4.97; it is drawn at its token size, small at half
scale). Planned contrast on INK: 10.6 for every line.

Costs, recorded:
- The photographs are framed on a smaller canvas: 1080x1692 (9:16) and 1654x1080 (16:9).
- On 9:16 the old photo's pane is 677 rows (768 before). On Memnon its colossus is still cut at the pane's foot, as
  at the 768 split.
- Pairs: `pairs\thennow_<topic>_<ratio>__r6_r7.jpg`.

## 3. Round-3 leftovers
### L5: the grid tile from the cover's photo zone (src/visual_engine.py `grid_tile`)
- The subject is production's: `cover_layout_records`, i.e. subject_region.region through the cover's composition.
  It is the central region where no box is reviewed. No corpus box is used.
- Subject whole in the centre square: the tile is that square, pixel for pixel.
- Otherwise, on a cover whose photo zone ends inside the square above an INK type band: the tile keeps the square's
  rows from the photo zone's foot down (the hook type at its own pixels, size and place). It scales the whole photo
  zone to fit the rows above, bottom-set on INK.
- The one ruled fallback (a full-bleed cover, or type on the photo zone) is the centre square, recorded with
  `subject_whole_share`.
- Both delivery paths use it (generate_thumbnails, redraw). The record is the cover's `layout_record_grid` with
  `grid_rule`.

| run | rule | subject whole in tile | centre square held |
|---|---|---|---|
| Aswan 1792985912 / 1792993374 / 1793056896 | photo_zone_fitted | 1.0 / 1.0 / 1.0 | see l5_grid_tiles.json |
| Richat 1793272675 / 1796046522 | photo_zone_fitted | 1.0 / 1.0 | |
| Wieliczka 1792974672 | photo_zone_fitted | 1.0 | |
| Tunguska 1792930600 | centre_square (whole in it) | 1.0 | 1.0 |

On pixels (`pairs\l5_grid_tiles__r7.jpg`, `pairs\l5_aswan_1792985912_grid__r6_r7.jpg`), the Aswan obelisk and the
quarry's top edge are whole. Cost: the fitted tiles show the photo zone at 0.62-0.66 scale with INK gutters of
185-217 px a side.

### End screens and Gol Gumbaz s02 (`endcard_records.json`, `panel_measures_owned.json`)
| case | subject (production region) | text | covered share | pass mark 0.02 |
|---|---|---|---|---|
| endscreen 0 Richat 16:9 | photo zone x 1172-1788 | x 154-1000 | **0.0** | met |
| endscreen 6 Wieliczka 16:9 | same | same | **0.0** | met |
| endscreen 7 Aswan 16:9 | same | same | **0.0** | met |
| endscreen 8 Roman 16:9 | same | same | **0.0** | met |
| Gol Gumbaz 1793278143 carousel s02 | central [0,152,1440,842] | block [114,745,615,1178] | **0.049** (501 x 97 / 1440 x 690) | **NOT MET** |

- Gol Gumbaz s02: the slide's text block starts at row 745, inside the split photo's central region, which ends at
  842. It was not changed this round (time box). The fix belongs to the carousel's split construction: the
  block's top at the region's foot, or the region read from the upper photo's own pane.
- The end screens' records come from the light endcard renderer (first frame); the zone is the round-6
  construction.

### panel_measures (owned render at fc9d70e1, 18 jobs)
- **88/88 measured** on AD3 and CD1: 87 at 9.5, **1 at 8.0** (Gol Gumbaz s02, above). NOT MET (target 0 at 8.0).
- The 4 end screens moved from 8.0 to 9.5. The then-and-now records (4 cases at 0.0) sit outside the 88-case board.

### Re-render once: carousel, FB, covers, masthead (pixels)
| item | pass mark | r7 | note |
|---|---|---|---|
| type/credit/masthead on the labelled subject (glyph_tip) | 0 | **0** default (87 placements), **0** second (35) | met |
| exceptions (< 0.75x base) | <= 15, each drawn whole | **15** default (carousel 9, FB 6); 9 second | count met. **2 not drawn**: Richat 1793272675 s02 (the ISS) in the carousel and FB, 12,690 px at base -> 0 (unchanged since r5; the third "lost" row, s07 cyan, is the natural-cyan false positive). 13 are drawn smaller (0.46-0.67x). |
| masthead after re-encode | >= 4.5 | **6.97** default, **6.63** second (44 frames each) | met |
| Reel covers that fill | >= 15 | **15** of 29 | met |
| cover picks differing | 0 | **0** of 29 | met |
| band tops per ratio | 2 | IG 900/1080, FB 747/927; fallbacks 0 | met |

- Pixel identity: the default carousel/FB renders are byte-identical to round 5's final (`car_d2`), 76/76. The
  second-palette renders are identical to `tip_s`, 76/76.
- Not re-rendered this round: Story (unchanged since r6) and YouTube.
