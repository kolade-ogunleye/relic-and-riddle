# Revert table (round 7)

Each source file reverted alone in a scratch export (git archive) of the named tree; scripts revert.sh / revert7.sh in C:	mp\qf-scratch-c8\layout7\.

## Round-6 rules: tests/test_layout_c8_r6.py, src files at f0cb0696

Fast rows at fc9d70e1 (`-k "not wide_end_screen"`):

| reverted | result | failing |
|---|---|---|
| none@f0cb0696 | 4 passed, 1 deselected in 17.07s | - |
| src/multi_format.py@f0cb0696 | 2 failed, 2 passed, 1 deselected in 16.05s | test_the_story_copy_budget_draws_a_body_whole_or_withholds_it_whole; test_a_zoned_story_frame_over_the_budget_withholds_its_body_and_lifts_the_band_e |
| src/end_card.py@f0cb0696 | 4 passed, 1 deselected in 16.98s | - |
| src/then_now.py@f0cb0696 | 1 failed, 3 passed, 1 deselected in 18.68s | test_the_then_and_now_clip_records_both_panes_and_the_worse_one_is_measured |
| src/video_qa.py@f0cb0696 | 1 failed, 3 passed, 1 deselected in 18.29s | test_a_withheld_body_is_not_a_shortened_text_on_the_release_check |

The end-screen test alone (`-k wide_end_screen`, tree 6298a75f; 15-19 min a row):

| reverted | result | failing |
|---|---|---|
| none | 1 passed, 4 deselected in 996.36s (0:16:36) | - |
| src/multi_format.py | 1 passed, 4 deselected in 906.32s (0:15:06) | - |
| src/end_card.py | 1 failed, 4 deselected in 952.30s (0:15:52) | test_the_wide_end_screen_draws_its_text_column_on_an_ink_zone_and_records_the_ph |
| src/then_now.py | 1 passed, 4 deselected in 1149.54s (0:19:09) | - |
| src/video_qa.py | 1 passed, 4 deselected in 907.70s (0:15:07) | - |

## Round-7 rules: tests/test_layout_c8_r7.py at fc9d70e1, src files at 7c40097d

| reverted | result | failing |
|---|---|---|
| none@7c40097d | 4 passed in 10.54s | - |
| src/then_now.py@7c40097d | 2 failed, 2 passed in 13.34s | test_the_markers_sit_on_the_divider_band_and_off_both_photographs; test_the_band_hides_no_photo_pixel - Attri... |
| src/visual_engine.py@7c40097d | 2 failed, 2 passed in 11.00s | test_the_grid_tile_keeps_the_subject_whole_from_the_photo_zone; test_the_grid_tile_is_the_centre_square_when_the_subject_is_whole_in_it_and_the_ |

Every guard fails when its rule is reverted:
- multi_format: the Story budget, 2 tests.
- end_card: the end-screen zone (the end-screen test).
- then_now: the round-6 two-pane record, and the round-7 band (2 tests).
- video_qa: a withheld body on the release check.
- visual_engine: the grid tile, 2 tests.

The baseline passes on every test file. At 6298a75f the fast baseline failed one test: its own wrong "budget off" assertion, restated in fc9d70e1.
