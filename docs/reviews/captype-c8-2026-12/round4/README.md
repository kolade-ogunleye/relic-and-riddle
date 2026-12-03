# Captype c8, round 4 (lander rulings on round 3), 2026-12-01

Round-3 tip 3f645913, base 1a29f7ac. Caption counts are over the 37 dev runs at the A measure (640 px), both ratios,
collected with `docs/reviews/freeze-system-2026-11-15/corpus/captype_captions.py --collect`, judged with the reviewer's
counter (`rv_judge.py`) plus `extra.py` and the construction's own records (`recs.py`). Tools and data:
the stream's scratch folder `captype/r4/` (`corpus.sh`, `fast.py`, `lonefit.py`, `revert4.py`, `final_renders.sh`,
`stills_pairs4.py`, `r4.json`, `tip3.json`).

## Captions (9:16 unless named)

| measure | base | round 3 | round 4 |
|---|---|---|---|
| one-word rows (rv_judge) | 588 | 138 | **94** |
| one-word bursts mid-sentence (extra.py; record) | 12 | 1 | **43** (44 recorded) |
| words alone, rows plus bursts | - | 139 | **137** |
| bursts under 0.8 s, 9:16 / 16:9 | 23 / 4 | 0 / 0 | **0 / 0** |
| figure/unit splits, bursts / rows | 0 / 0 | 0 / 0 | **0 / 0** |
| closed-word burst ends, review list (app list) | 6 (12) | 5 (8) | **5 (8)** |
| rows ending on a closed word (ruled hedge rows apart) | 17 | 0 | **0** (5 ruled hedge rows) |
| composer_line_defect | 20 | 0 | **0** |
| words not on screen at their spoken start / late reveals (rv_sync, 4142 words) | - | 0 / 0 | **0 / 0** |
| capitalised name across the two rows of one burst (extra.py) | 8 | 13 | 14 (recorded; never beside a word alone) |
| clips 80 / 74 / 66 | 27 / 6 / 4 | 0 / 1 / 36 | 0 / 1 / 36 |

Every one-word row is recorded (`lone_row`, 81 bursts, 94 rows) with `why_kept`: 67 "no construction of the sentence
has fewer lone faults at the line budget", 10 "worse at a higher rank: glue", 4 "worse at a higher rank: short". Every
one-word burst is recorded: 41 "worse at a higher rank: lone", 2 "name_rows", 1 "glue".

### Decision: a word that must stand alone is its own burst (trade-off order; for the lander)
The round-4 marks are one-word rows at or below 96, words alone at or below 139, and one-word bursts no regression on
round 3's 1. They cannot all hold. Measured with `fast.py` (the construction alone, ranking experiments):

| tier order | one-word rows | one-word bursts | words alone | closed-word ends (app) |
|---|---|---|---|---|
| round 3 (lone below oneword) | 138 | 1 | 139 | 8 |
| lone above seam and name rows only | 135 | 1 | 136 | 8 |
| lone and oneword merged into one tier | 138 | 1 | 139 | 8 |
| **round 4 (lone above name rows, seam, oneword)** | **94** | **44** | **138** | **8** |
| lone above glue | 33 | 36 | 69 | 69 |

With the closed-word burst ends held (a higher rank, F3), a word alone, as a row or a burst, does not fall under about
135 on these runs: 67 of the round-4 one-word rows have no construction with fewer at the line budget (`lonefit.py`:
27 lone words are too wide to share a row with either neighbour at 66 px in 640 px). So rows at or below 96 needs about
40 one-word bursts. The brief's construction rule ("never leave a one-word row unless the burst is one word") and the
lander's restatement of it decide: the word stands as its own burst. `config.CAPTION_WORD_ALONE` /
`RR_CAPTION_WORD_ALONE=row` keeps round 3's order for comparison (default `burst`). F3's earlier bound on one-word
bursts (12) is restated in the test as the words-alone total; recorded here for the lander.

### Other caption changes
- `clip_size_pick`: the tiers down to a closed-word burst end (unit, dwell, name, hedge, closed end) are never traded
  for a larger rung. Pinned cases: DIVERS FOUND / THE HAL | SAFLIENI HYPOGEUM (a name parted at 80 px) and WHERE THE |
  PHARAOHS REST (an article ending a burst at 80 px) now set at the rung without them. Corpus unchanged (36 clips at
  66 already).
- `_hedge_row`: a preposition and its article may lead a hedge row (ACROSS AN ESTIMATED / 144-FOOT MASONRY on the Gol
  hook; was ACROSS AN ESTIMATED | 144-FOOT MASONRY | DOME?, the hedge parted from its figure across bursts).

## CI fixes (each with its ruling in the test or code)
- ROLE_COLOURS: `token_problem` also allows the palette role the active brand's `<role>.colour` token names, so a
  brand's retuned kicker (TEAL) draws (test_brand_system_r3 kicker.colour).
- Declared sizes for r4: `_rows` 293.3 / 346.7 px and `_stack` 293.3 px (the figure's steps, now role fonts), and the
  `_rows.unit_font` site (figure.unit) in `type_sizes_observed.json` and `RUNTIME_SIZE_SITES`.
- Pinned caption cases: `test_synthetic_names_with_connectors_stay_whole` (Valley, Hypogeum) and
  `test_listed_names_sit_in_one_burst` pass by the size rule; the Gol figure group passes by the hedge lead;
  `test_under_the_rashtrakuta_dynasty_breaks_before_the_article` restated (its old form UNDER THE RASHTRAKUTA /
  DYNASTY is a name beside a word alone, ruled out in round 3: no burst or row ends on THE, never UNDER THE alone);
  `test_a_bonded_run_shrinks_rather_than_leave_its_figure_at_80_px` restated (the hedge may part only for the dwell,
  recorded; the figure never leaves its unit); `test_incomprehensibilities_remain_splits_or_fits_at_74` passes.
  775 caption tests pass locally (all caption, captype, operator-batch and composer files).

## F4: Gol Gumbaz stat slide 02 in three palettes (production's deck entry)
Found in round 4: round 3's raised ink read the stack's own row y as the slide's, so `ink_from_y` was 0 and the ink
covered the WHOLE photo on every stat slide no scale kept off the window (Gol slide 02, IG and FB, every palette: the
dome was gone). Fixed (`stat_ground` now starts 24 design px above the copy); the S1 guard asserts it.

| "under 4.5:1 after a platform re-encode" 'stat' on Gol slide 02 | base | round 4 |
|---|---|---|
| default, IG / FB | stat / - | **- / -** |
| second, IG / FB | stat / stat | **- / -** |
| second-colours, IG / FB | stat / - | - / **kicker, stat (NEW)** |

Default and second: 0 new 'stat' failures (3 base failures gone). **Second-colours FB slide 02 still logs
['kicker', 'stat'] where base does not** (round 3 logged it too); the pixels match base's layout (photo above, copy on
the ink), so the failing row is at the ink's fade over the photo. OPEN: not fixed in round 4 (tool budget); next step
is to measure the hedge row (ESTIMATED) and the kicker plate against the fade at 960 px q70 in that palette.

Pairs (base, round 3 render, round 4; half size): `stills/gol_stat_{ig,fb}_{default,second,second-colours}_base_r3_r4.jpg`.

## F7: the Nazca pair
`stills/nazca_cover_ig_r2_r4.jpg` (round-2 tip | round 4, Nazca 1793247464 IG cover, production's deck entry).
The two are the same: on this cover the one-line wordmark is within `masthead.hook_ratio_max` of the first title row,
so the stacking rule (STACK_WHERE_LINE_BREAKS) does not fire and the mark stays one line. The wing behind the mark is
the layout stream's masthead ground (cross-stream). The FB cover render was cut at hand-back (stopped processes).

## F5: role tags at every panel-surface font site (OPEN)
- `get_font(..., role=)` names a site's type role; every draw of it is recorded with that role
  (`font_engine.draw_records`). `untagged_font_sites.py` lists the untagged sites in the panel-surface modules.
- Tagged by hand this round: end card (7), masthead (1), then/now (1), callouts (2), dense timeline (6).
- **165 remain untagged** (multi_format 23, cover_design 13, youtube_thumbnail 20, graphics 49, video_composer 9,
  design_cards 40, and the measuring helpers in brand_system 4 and typography 7). A heuristic tagger was tried and
  rejected: it named map labels "body" and badges "masthead"; each site needs its role read from its surface.
- Off-token draws on the corpus: not measured this round (needs the canvas per draw record). Out of scope, listed:
  Telegram cards, the analytics chart, the operator contact sheet (`credits.write_contact_sheet`).

## Revert table
Run by `revert4.py` on `C:	mp\qf-w-captype-c8-rev3` (each mechanism reverted alone, its tests run, the file restored): rows T1-T5, S2-S5 and R4a-R4d at 9e654835; T4, S1 and R4e at 30bbbe00 (`revert4b.md`), after the T4 guard moved to a case the reverted rule builds and the S1 guard to the whole photo window. Every row fails.

| row | mechanism reverted | tests run | failing |
|---|---|---|---|
| T1 | tiers one weight (round-2 order) | test_captype_c8_r3_2026_12_01.py | 3: test_no_burst_under_the_dwell_on_the_dev_corpus[916], test_one_word_rows_and_bursts_stay_within_the_ruled_counts_and_are_recorded, test_no_name_across_rows_beside_a_word_alone |
| T2 | unit override off | test_captype_c8_r3_2026_12_01.py | 1: test_a_figure_never_parts_from_its_unit_on_the_dev_corpus[916] |
| T3 | acronym name off | test_captype_c8_r3_2026_12_01.py::test_an_acronym_leads_its_name | 1: test_an_acronym_leads_its_name |
| T4 | name rows beside a lone word allowed again | test_captype_c8_r3_2026_12_01.py::test_no_name_across_rows_beside_a_word_alone, test_captype_c8_r3_2026_12_01.py::test_a_name_too_wide_for_a_row_is_never_set_beside_a_word_alone | 1: test_a_name_too_wide_for_a_row_is_never_set_beside_a_word_alone |
| T5 | one-word burst tier off | test_captype_c8_r3_2026_12_01.py | 1: test_one_word_rows_and_bursts_stay_within_the_ruled_counts_and_are_recorded |
| S1 | stat keep 2/3 | test_captype_c8_tokens_2026_12_01.py::test_stat_stack_keeps_out_of_the_photo_window | 1: test_stat_stack_keeps_out_of_the_photo_window |
| S2 | stat lockup joined in one line | test_captype_c8_round2_2026_12_01.py::test_a_carousel_stat_slide_records_heading_body_and_its_figure_lockup | 1: test_a_carousel_stat_slide_records_heading_body_and_its_figure_lockup |
| S3 | referent without the signed copy | test_captype_c8_r3_2026_12_01.py::test_a_stat_referent_may_come_from_the_signed_narration | 1: test_a_stat_referent_may_come_from_the_signed_narration |
| S4 | wordmark stacking off | test_captype_c8_copy_2026_12_01.py::test_one_wordmark_form_per_surface_type | 2: test_one_wordmark_form_per_surface_type[carousel, test_one_wordmark_form_per_surface_type[Facebook |
| S5 | colour check off | test_captype_c8_r3_2026_12_01.py::test_a_role_font_in_an_off_palette_colour_is_refused | 1: test_a_role_font_in_an_off_palette_colour_is_refused |
| R4a | word alone as a row again (round-3 order) | test_captype_c8_r3_2026_12_01.py::test_one_word_rows_and_bursts_stay_within_the_ruled_counts_and_are_recorded | 1: test_one_word_rows_and_bursts_stay_within_the_ruled_counts_and_are_recorded |
| R4b | gate tiers traded for size again | test_freeze_captions_2026_11_04.py::test_synthetic_names_with_connectors_stay_whole | 2: test_synthetic_names_with_connectors_stay_whole[Far, test_synthetic_names_with_connectors_stay_whole[Divers |
| R4c | hedge lead of a preposition and its article off | test_lane_c_captions_cycle3.py::test_every_figure_group_cut_left_is_one_no_burst_can_set_and_is_recorded | 1: test_every_figure_group_cut_left_is_one_no_burst_can_set_and_is_recorded[gol_gumbaz_whispering_gallery |
| R4d | role colour token not read | test_brand_system_r3.py::test_kicker_tokens_change_the_complete_surfaces | 2: test_kicker_tokens_change_the_complete_surfaces[kicker.colour-TEAL-carousel], test_kicker_tokens_change_the_complete_surfaces[kicker.colour-TEAL-facebook] |
| R4e | raised ink read on the stack's own y (round 3) | test_captype_c8_tokens_2026_12_01.py::test_stat_stack_keeps_out_of_the_photo_window | 1: test_stat_stack_keeps_out_of_the_photo_window |
