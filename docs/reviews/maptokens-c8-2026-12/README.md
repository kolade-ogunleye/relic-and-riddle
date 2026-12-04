# Maptokens MT2 · freeze cycle 8

The MT2 comparison is against `eb6bef8a`. This checkout includes the map-data CI and lint changes from `09056c40` and the furniture change from `efa661d1`. The map corpus has 76 map/route cases and six microstate cases. The registry uses separate synthetic inputs, including two region-fallback maps.

## Rendering and type

| Role | 1080 × 1920 | 1920 × 1080 | Source |
|---|---|---|---|
| Map words (`map_label`) | 48 down to 28 by 2, then 27 | 48 down to 36 by 2 | `map_steps` and `map_floor_px` in `brand_system` |
| Bar figures (`map_data`) | 27 | 30 | Data-label floor |
| Line of meaning on the wide scale graphic | — | Fitted band, then 34, then declared 30 if the landmark still splits | `_render_scale_wide.mean_rows_at` |

**S1-1.** The region qualifier `APPROX. LOCATION` uses `map_floored`. At 16:9 it rose from 30 to 36 px, delivering 18 px at platform width 960. At 9:16 it still draws at 30 px. On the Pontus registry map the name clears the qualifier by 15 px at 9:16 and 16 px at 16:9. Its regression checks the rendered glyphs and the full line’s bounds. None of the 82 corpus inputs takes this branch.

**S3.** `MAP_ROLES` contains the two role names. `ROLE_COLOURS` applies the same colour checks that these words and figures had under `label` and `data_label`. The wide label tier is 34 px. Only the line of meaning asks for `label.line_of_meaning`, which admits exactly its 30 px floor at design width. The font that fits the landmark also draws it. The independent review’s Aswan scale graphic held “The Statue of Liberty: about 305 feet tall.” at 31 px before the port and at 30 px after it. Wieliczka and Colossi stayed in band.

## Scale-bar placement

**S1-2 and S2-2.** The furniture solver checks the bare bar’s box plus its figures’ 21 px halo and the plated bar’s drawn footprint. It prefers a clear location off the home fill. A clear location on the home fill precedes a border/coast fallback, including a plate when the bare halo crosses a line. Whole islands and lakes retain their plate protection. When every eligible location intersects a line, the solver compares covered pixels and records the winning corner and count. A tie stays bare. The tests construct two legal locations and check the corner, plate state and pixel count for strict wins and a tie.

**S2-1 · open after the freeze.** The length rule in `scale_bar.holds` measures the figures at 24 px. The bar draws them at 27/30 px. All 162 MT2 tick lengths still hold at least 0.6 of their own label’s drawn ink width. The minimum was 0.61486 on Richat 1792740961, 9:16 secondary, at 41.81 px of tick length for 68 px of ink. The follow-up is to measure length eligibility at the drawn size, then remeasure changed lengths and furniture against the corpus.

On Aswan 1792993374 at 16:9 the 200 MI bar moved from the upper-left home fill in Egypt to the lower-right Saudi land across the Red Sea. All 2,190 measured glyph pixels in the new bar fall in Saudi Arabia’s region. The bar’s covered border/coast count is zero in both positions. The red boxes show the measured footprint.

![Aswan before and after MT2, with the bar’s footprint outlined](aswan_mt2_before_after.jpg)

## Corpus gates

The maps16 harness and probe supplied the final poster, graded sidecar, label masks and fields. The measures use the original `rmeasure.py`, `fields.py`, `step1.py`, `platepx.py`, `barpx.py` and `pxdiff.py` scripts. Each reference PNG and probe JSON matched the independent reviewer’s copy of `eb6bef8a`. Diff counts compare decoded RGB pixels at full frame size.

The collection includes 66 finished renders from the clean MT2 snapshot at `efa661d1` and 16 from this checkout. All 82 had graded sidecars and completed probes. These inputs do not draw the region qualifier. A newly rendered Damascus poster and its probe, contrast, layout and delivered-label sidecars matched the reference byte-for-byte. The final clear-home plate rule was replayed on all seven fallback or omission cases. Their full-resolution country ID grids matched the captures, and none had an eligible clear on-home plate. The four Amber routes retained their bar rectangles and lengths even when the solver was given fewer obstacles than the render. The fresh wide default route matched the captured PNG, field probe, contrast and delivered-label JSON byte for byte. The remaining cases already selected a clear bar. These checks preserve the measured pixels and gates below.

| Gate | MT2 result |
|---|---|
| Delivered label contrast ≥4.5 | 0 of 617 under. Lowest median 5.07, lowest worst decile 4.88. The 162 scale rows reached at least 6.48. |
| Field median edge step ≤3 L* | 412 frame fields, max 2.54. 18 base fields, max 0.93. Zero fields over 3. |
| Field containment | Zero multi-component fields and zero changed pixels outside their own region. |
| Neighbour ink ≥6:1 on flat land | 6.33884 default, 6.00298 second, 6.00298 second-colours. |
| R7d land/sea colour vision | Passed all palettes and simulated visions, including the test’s one-step-darker failure control. |
| Microstate border/coast coverage | 0 px under plate and 0 px under plate plus ring for Liechtenstein and San Marino on all three palettes. |
| Bar plate border/coast coverage | **Four recorded exceptions to literal zero.** Kailasa 1792524470 at 9:16 covered 189 px on each of three palettes. Colossi 1792952878 at 9:16 default covered 53 px. All other bar plates covered 0 px. |

The R6/R7 ruling permits a recorded least-cover plate when every eligible corner covers a line. All four plated exceptions match the reference. The Odessa 9:16 bare fallback still measures 19 px under its halo on default and second-colours. The corpus drew 81 bars and retained the single Trepanation omission. The field script’s separate worst-sector diagnostic exceeded 3 on 14 frame fields, down from 15 at `eb6bef8a`.

**Changed renders against `eb6bef8a`**. Exactly four of 82 changed. All four are default-palette 16:9 maps. Each kept both scale values and shifted one bar field.

| Render | Change | Changed RGB pixels |
|---|---|---:|
| Greek Fire Siphon 1792735284, short | 100 KM moves from Türkiye’s home fill to Bulgaria | 59,989 |
| Unfinished Obelisk, Aswan 1792993374 | 200 MI moves from Egypt to Saudi land | 76,682 |
| Unfinished Obelisk, Aswan 1793056896 | Same 200 MI placement change | 76,682 |
| Voynich Manuscript 1792965308 | 200 KM moves from US land to Atlantic water | 66,577 |

Only the eight scale-label readings on those maps changed. Worst-decile contrast for the primary/secondary figures rose from 6.56/6.67 to 9.47/9.47 on Greek Fire, from 6.54/6.62 to 8.81/9.92 on both Aswans, and from 6.75/6.86 to 14.09/15.01 on Voynich.

Every changed pixel falls in the old/new bar rectangles plus halo or the measured alpha support of their ground fields. The feathered fields extend beyond the rectangles by 7,067 changed pixels on Greek Fire, 10,152 each on Aswan and 8,842 on Voynich. The other 78 decoded frames are identical. On 22 of those, the layout record gained a `home-` corner prefix to explain the same position. Those 22 are Amber routes ×4, Amber maps ×10, Damascus tall ×2, Gol Gumbaz tall, Greek Fire tall, Tunguska both canvases and Wieliczka tall ×2. Contrast/label records, masks, fields and scale geometry agree for the 78.

The earlier comparison, `1cd045e1` to `eb6bef8a`, had **67 identical and 15 changed**. Those changes were Amber 9:16 ×5, Greek fire 9:16, Nazca 9:16 ×2, Tunguska 16:9, Aswan 16:9 ×4 and Wieliczka 16:9 ×2. The two older Aswan images in this folder illustrate that earlier comparison.

## Draw-record instrument

`offtoken.py collect` records each registered surface under its own key. `judge` assigns composited scratch layers to the surface’s declared frame. The exempt measures are the masthead group-width mask, the light-ink validation frame and its planner calls, graphics’ `ink_box` and design cards’ `_ink`. Visible masthead calls remain in the count when they use the same planner. A draw is an entry from `font_engine.draw_records`, which already coalesces consecutive same-text, same-size halo passes. Unique lines use the full (surface, recorded text, px) tuple across sites. Tracked names can contribute individual glyphs. Repeated movie frames can contribute many draws for one tuple.

The two ruled map exceptions have size checks. The scale-bar length measure is exempt at 24 px. A relief-base name must have the rounded close-up token times base scale divided by final zoom. The recorded close-up viewport supplies that factor independently of the font. A name inside the close-up reaches the token at rest, within rounding. A name wholly outside the close-up is visible only during the camera movement.

The original 141-key collection was recounted from the archived per-key draws and checked against every archived open site/role subtotal. Each cell below gives draws / distinct lines. At `eb6bef8a`, 244 line identities appear in both a measure and a real draw. Each counts once in the original total. The MT2 collector adds the validation-stack and close-up geometry fields needed to judge new records.

| Historical registry | int6 (`1cd045e1`) | Before MT2 (`eb6bef8a`) |
|---|---:|---:|
| All recorded | 55,345 / 7,682 | 55,345 / 7,682 |
| Open under the old judge | 29,679 / 4,004 | 24,310 / 3,569 |
| Of those, reviewer-identified measures | 13,937 / 2,031 | 13,057 / 1,873 |
| Remaining drawn | 15,742 / 2,362 | 11,253 / 1,940 |
| Of the remaining drawn, excluding the ruled base names | 15,713 / 2,334 | 11,230 / 1,918 |
| Untagged | 188 / 55 | 0 / 0 |

At `eb6bef8a` the mistaken open counts were 7,557 / 7 from masthead validation, 4,555 / 943 from `ink_box` and 945 / 923 from `_ink`. The 33 actual `masthead:at` draws stayed in the frame count. The older single-key, guessed-frame instrument reported 6,917 open at int6 and 5,816 at `eb6bef8a`. Its frame heuristic left 36,442 draws unjudged. MT2 also removes the generic 30 px wide label tier and adds two keys, so its open total requires a fresh judgement.

| MT2 full collection, 143 surfaces, before the final route preference | Draws | Distinct lines |
|---|---:|---:|
| Recorded | 56,009 | 7,760 |
| Measure-only | 22,245 | 3,368 |
| Open off-token | 11,422 | 1,931 |
| Ruled off-token | 1,275 | 685 |
| Off-colour | 3,597 | 450 |
| Untagged | 0 | 0 |

The open size draws belong to graphics (7,848), design cards (2,400), cover design (476), callouts (432), YouTube thumbnails (132), then/now (90), masthead (33) and end card (11). Map size draws have **zero open**. Of 37 relief-base name records with viewport geometry, 31 draws / 28 lines used the camera-scaled size exception. Every key had a declared frame. There were zero refused surfaces and zero data spaces over limit.

Before the final route preference, of the original 141 keys, 138 have identical ordered text, site, size, role, fill and canvas records. Three map keys lost 72 bar measurements as the placement search took different paths. The two Pontus keys added 357 and 379 entries. The wide scale records and all 8,796 second-palette YouTube records matched their archived sequences. Regenerating the observed-size fixture with `tests/observe_render.py` added only the 66 px relief-base font seen at `graphics:_place_name` and `graphics:_text`.

Paired final renders of the four registry routes reproduced the archived non-measure records on the old solver and introduced no new site, role or size on the final solver. The tall bars now read 100 KM / 40 MI. Replacing their visible records and keeping the original cached measurements gives 56,009 draws / 7,764 distinct lines. The open, ruled, colour, untagged and word-space results all match the table, including the 32 map colour groups. The pre-route full collection and plain size observer matched byte for byte on the fixture. A fresh serial census of the final measurement cache was not completed.

Removing the generic 30 px wide label step accounts for 192 additional open draws. The 11,253 historical drawn rows, less the 23 then-ruled relief draws, plus 192 gives 11,422. The masthead classifier kept 1,254 visible `mk` and 66 visible `<listcomp>` calls.

The restored map checks expose **573 map-label colour draws / 137 distinct lines**. All map-data RGB draws passed. The previous colour total of 3,088 lost 64 wide labels now judged off-size and gained these 573, giving 3,597. The instrument checks recorded RGB fills after a size qualifies. A scalar stencil has no RGB to judge. These colours remain visible in the report for the lander’s colour ruling.

| Draw site in graphics | Recorded RGB | Map-label draws |
|---|---|---:|
| `<lambda>` | `#26241e` | 264 |
| `<lambda>` | `#26231d` | 96 |
| `<lambda>` | `#b8b1a3` | 56 |
| `draw_plate` | `#b8b1a3` | 59 |
| `draw_plate` | `#26241e` | 12 |
| `<listcomp>` | `#b8b1a3` | 62 |
| `_plan_thin` | `#b8b1a3` | 18 |
| `home_plate_plates` | `#fad678` | 6 |

The two dark values are home-name inks mixed against the home fill. `#b8b1a3` is secondary text and `#fad678` is the held home plate’s GOLD_LIGHT. The evidence file lists all 32 surface/site/colour rows, the per-render pixel counts for both comparisons and the historical untagged counts per registry key. [Measurement counts](measurement-counts.json)

## Regression checks

| Change applied in isolation | Regression that detects it | Failures under revert |
|---|---|---:|
| Restore 30 px on the wide qualifier, or remove the region-fallback registry branch | `test_registered_region_qualifier_is_drawn_at_its_token` (wide) | 1 each |
| Remove the least-cover bare choice | `test_least_cover_compares_bare_halo_and_plate` | 2 |
| Always take the least-cover bare choice | Same | 1 |
| Give the plate the tie | Same | 1 |
| Ignore the home fill for bare bars | `test_bar_prefers_clear_off_home_then_clear_home_before_least_cover` | 3 |
| Take a home bar before an off-home clear plate | Same | 1 |
| Discard a clear home bar before least-cover comparison | Same | 1 |
| Discard a clear on-home plate, give it priority over a clear off-home plate, or allow it to cover a protected island | `test_home_plate_precedes_border_cover_and_preserves_islands` | 1 each |
| Omit the destination fill from the route solver | `test_route_passes_the_destination_fill_to_its_bar` | 1 |
| Count `ink_box`, `_ink`, `_light_full_lift` or the nested validation planner as visible | `test_frame_judge_counts_draws_and_distinct_lines_after_measures` | 1 each |
| Exempt every masthead planner call, count draws as lines, sum per-site unique measures, or truncate full text | Same | 1 each |
| Accept any size at the bar measure or at the relief-base name site, or accept a tagged font at the wrong camera scale | `test_frame_judge_limits_both_map_exceptions_to_the_ruled_size` | 1 each |
| Remove either map colour row, restore the unused rule, or restore the unused face values | `test_map_roles_have_checked_palette_rows` | 1 each |
| Restore the global 30 px label tier, remove the declaration, walk by 1 px, or use an ordinary label for the chosen font | `test_the_wide_line_of_meaning_steps_only_to_label_tokens` | 1 each |
| Report 66/16 again or restore 378 untagged draws | `test_review_counts_match_the_corpus_and_registry_records` | 1 each |

For the original port the independent and builder revert records also cover removing the map role branch from `role_sizes` (2 failures), changing the graphics ladder step (1), reverting the place font to `label` (1), stripping the role and site from glyph-run records (1), removing the bare footprint check (1), and restoring the wide 1 px walk (1).

The local verification covers `test_maptokens_c8`, maps16 including r7d, captype role/tokens and F1, CI shards, QF-91 docs, the identifier checks and the affected QF-153–155 suites. The QF-49 placeholder test directly opens the protected environment template and was deselected. Both identifier scans used Git path exclusions for the two protected environment filenames. Hosted CI and the full repository suite were outside this local run.

The pinned Ruff 0.17.5 ratchet passed with 8,118 known findings. The integration base carried over-budget Telegram findings. Its later lint-only changes in `d3fab712` supplied the applicable QF-153–155 hunks. The four adjusted baseline entries all decreased.
