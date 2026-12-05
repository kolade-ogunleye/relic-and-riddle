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
| + light glyphs thresholded on the inverted image (round 1) | 19 | |
| round 2: + frame gap >= 0.25 x glyph height (M1), glyph contrast >= 60 (M2) | 11 | 0 content hits |

Round 1's 19 (corrected by the review, which looked at every triggering run): 12 printed marks or captions, 7 content
hits: Amber 15 (mirror frame, top 14.8 %), Wieliczka 20 (roof tiles), Aswan 14 (fence pickets), Gol Gumbaz 01 (leaf
litter), Gorgan 17 (grass), Odessa 19 (an in-scene sign, not a burned-in mark) and Trepanation 01's BOTTOM band (paper
grain, light polarity; its cut ran through the trepan crown, the one subject loss). The cap was also per clean()
pass, not per picture: Odessa 19 lost 0-199 then 199-448, Wieliczka 20 got a second band on its new foot.

Round 2: a run nearer the frame than MARK_FRAME_MIN (0.25) of its median glyph height is content running off the
frame (all six edge hits measured 0.00; true marks 0.70-5.77); a run whose glyph contrast is under MARK_CONTRAST_MIN
(60 levels) is texture (paper grain 45.5; the faintest true mark, Greek fire 01, 73.0); corner_marks runs on the
file's own corners only (clean()'s first pass), so the mark cut per edge stays within MARK_CUT_MAX of the original.
Pool result, 11 photos, all printed marks or captions over an edge: Richat 01, 02, 05 (provider logos), Richat 17
(USGS header), Greek fire 01 (manuscript line), Trepanation 01 (top page head only: the crown is kept), 07, 12, Hal
Saflieni 11-13 (plan titles; 12 and 13's clean boxes equal base). 0 content hits.
hero_window.clean() is now kept per picture (keyed by its pixels and the detectors in force, CLEAN_MEMO_MAX 32), so
every surface cleaning the same hero pays the detectors once.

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

## F09: reverted (round 2)

The first F09 build (masthead forced onto the INK band, larger head room, downward placement, a fallback that raised
the foot over seam-crossing labels) was rejected in review: it cut the subject country at both ends and ghosted
SENEGAL and MALI under the foot on both copies. It is reverted.

Round 2 redo, to the review's spec (F1 names under the foot withheld from their glyph masks, never ghosted; F2 the
foot fixed at the stack's clearance and the subject country whole above the fade where a cut allows; F3 Instagram's
place clears the scrim's reach, else the masthead stands on the INK band; Facebook keeps its own head room), drawn on
Richat slide 2 through the board runner (production's deck entry): no cut cleared the labels on either tree (both
fall back). Against base: Instagram's plate ink 204 -> 255 (gain), but the band took the map's top (Mauritania's north
cut) and SENEGAL, legible above the fade at base, was withheld; Facebook gained nothing and lost SENEGAL too. Not a
clear improvement on both copies, so the redo was NOT landed; F09 stays at base. The attempt's diff and renders are
kept in the builder's scratch (named in the hand-back), not in the tree.


## S10: the locator map on a slide whose copy is not about place

Cause: `carousel_diagram` gave the map to any slide with one word of `_DIAGRAM_WORDS["map"]`; Nazca slide 06
"MODERN DRONE VIEWS ... geoglyphs across the plateau" took it on "across".

Fix: words that name a place outright (`MAP_PLACE_WORDS`) count 2, the others 1; a slide needs `MAP_SAYS_MIN` (2).
The kept record carries a rule version, so a choice kept under the old rule is decided again.

Both Nazca decks (runs 1793247464, 1793251266): slide 06 now keeps its drone photographs of the geoglyphs; neither deck
has a slide whose copy reaches MAP_SAYS_MIN, so neither draws the locator map. Richat slide 2 (4 place words) keeps it.
Evidence: `S10_nazca_1793247464_slide06_before_after.jpg`, `S10_nazca_1793251266_slide06_before_after.jpg`.
