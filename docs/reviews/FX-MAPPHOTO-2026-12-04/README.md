# FX-MAPPHOTO (2026-12-04): photo hygiene and map/slot fixes before panel 10

Base: claude/freeze-int6 1de47495. Findings from the Fable pre-read, as the lander graded them (S8, S9, F09, S10 done
here; F07 and F08 open, see the hand-back). Every image below is a real run's input drawn by
`docs/reviews/quality-fixes-2026-11/QF-35a/render_surfaces.py` (covers) and through the board's runner
`docs/reviews/freeze-system-2026-11-15/run_surfaces.py` (decks, production's `generate_carousel_sequence`), base tree
on the left, this branch on the right, half size.

## S8: a provider logo burned into the Richat cover photo

Cause: the Richat Reel cover (lower-third style) contains `assets/richat_structure_sahara_eye/05_commons.jpg` whole.
Its "sentinelhub" logotype sits over the bottom-left corner with no strip behind it, so no hero-window detector found
it (caption_strips needs a flat strip; photo_text needs a line of 10 % of the width, the logo is 7 %, and mixed-case
glyphs chain poorly at its analysis size). The decks only missed it because their 4:5 windows cut the left side.

Fix: one more hero-window detector, `hero_window.corner_marks` (registered in `DETECTORS`), so every surface that
crops from the clean region (covers via `clean_hero`, decks, cards, Stories, then-and-now, callouts) drops the mark's
edge band. One system: no cover-only crop. Credits are untouched (the crop is the same photograph, same credit).

Measured on the 545 pool photographs of the dev checkout (`assets/*/*_commons.jpg`):

| version of the rule | photos with a band | notes |
|---|---|---|
| first cut (baseline runs anywhere in a corner) | 64 | most were text, many were documents and hatching |
| + document guard, width CV, at most 3 runs per corner | 48 | rows of windows, roof tiles, crowds still hit |
| + the run starts within 8 % of both corner edges | 15 | the Copernicus marks on Richat 01/02 still missed (light glyphs) |
| + light glyphs thresholded on the inverted image (final) | 19 | |

Final 19: 14 are printed marks or captions over an edge (Richat 01, 02, 05 provider logos; Richat 17 USGS header;
Trepanation 01, 02, 07, 12 page headers and captions; Greek fire 01 manuscript line; Hal Saflieni 11-13 plan titles;
Tunguska 11 axis figures). 5 are false hits on picture content: Amber 15 (top 14.8 %), Wieliczka 20 (top 8.2 %),
Aswan 14 (top 4.3 %), Gol Gumbaz 01 (bottom 2.3 %), Gorgan 17 (bottom 3.3 %): 0.9 % of the pool, each costing an edge
band of at most MARK_CUT_MAX (15 %), the photograph kept.

Evidence: `S8_richat_reel_cover_before_after.jpg`, `S8_richat_grid_tile_before_after.jpg` (the logo gone; the clean
region of 05 ends at row 4940 of 5190).

## S9: INK bars on grid tiles whose subject is only the central region

Cause: `visual_engine.grid_tile` fitted the whole photo zone whenever the subject box left the centre square. With no
reviewed box the subject is `subject_region.CENTRAL` (confidence 0), which always leaves the square, so Amber and
Wieliczka tiles got 200 px INK bars each side.

Fix: the fitted tile only for `subject_source == "reviewed"` (derived boxes never stand, photo_subject.ACCEPT 1.01);
otherwise the centre square, recorded `grid_rule: "centre_square_unreviewed"`.

Measured (columns of the tile at least 70 % INK, left half / right half): Amber 200/201 -> 0/0, Wieliczka 203/203 ->
0/0, Richat 48/48 -> 48/48 (its contained landscape photo; the cover's own layout, unchanged).
Evidence: `S9_amber_grid_tile_before_after.jpg`, `S9_wieliczka_grid_tile_before_after.jpg`.

## F09: the Instagram masthead dimmed the locator map's place

Cause: the masthead's top-edge scrim (masthead.draw, reach baseline + 300 design px) ran over the map's place plate
and pin on the Instagram copy only (Facebook interior slides draw no masthead).

Fix: a locator-map slide's masthead always stands on the INK header band (`MASTHEAD_BAND`), never on the scrim; the
map slide's head room is that band's bottom plus its fade plus MAP_GAP for the post's masthead form, the same on both
copies; when no lift clears it the map may sit lower (MAP_DROP_MAX); the fallback cut (no cut clears) still applies the
foot's label rule, so no name is drawn half into the fade.

Measured on Richat slide 2 (run 1793272675, production's deck entry): brightest pixel of the place plate's ink,
Instagram 204/203/199 -> 255/255/255, Facebook 255/255/255 both (the copies now match). SENEGAL no longer sits on the
fade's seam: with the map at its resting cut, it and MALI lie under the full ink foot (0.94), where they still show as
faint ghosts; the edge islets on the left are untouched (graphics-level, open). Evidence:
`F09_richat_slide02_ig_before_after.jpg`, `F09_richat_slide02_fb_before_after.jpg`.

## S10: the locator map on a slide whose copy is not about place

Cause: `carousel_diagram` gave the map to any slide with one word of `_DIAGRAM_WORDS["map"]`; Nazca slide 06
"MODERN DRONE VIEWS ... geoglyphs across the plateau" took it on "across".

Fix: words that name a place outright (`MAP_PLACE_WORDS`) count 2, the others 1; a slide needs `MAP_SAYS_MIN` (2).
The kept record carries a rule version, so a choice kept under the old rule is decided again.

Both Nazca decks (runs 1793247464, 1793251266): slide 06 now keeps its drone photographs of the geoglyphs; neither deck
has a slide whose copy reaches MAP_SAYS_MIN, so neither draws the locator map. Richat slide 2 (4 place words) keeps it.
Evidence: `S10_nazca_1793247464_slide06_before_after.jpg`, `S10_nazca_1793251266_slide06_before_after.jpg`.
