Revert table at 532f6025 (tests/test_layout_c8_r3.py; each file reverted alone to f31cfb3c; a new file removed):
| reverted | result | failing tests |
|---|---|---|
| none | 13 passed in 38.09s |  |
| src/subject_region.py | 8 failed, 5 passed in 26.65s | two_agreeing_boxes_give_their_padded_union_and_disagreeing_boxes_give_none,the_adopted_rule_is_claude_and_dino_and_a_named_json_or_none_rule_is_configuration,an_agreed_record_is_trusted_only_under_a_configured_rule_and_below_the_frame_cover_cap,the_store_ships_the_cached_boxes_and_every_named_rule_is_measured,a_trusted_subject_the_text_and_credit_clear_keeps_the_full_bleed_story,a_frame_grounded_surface_is_recorded_as_photo_grounded_not_photo_absent,a_photos_sidecar_is_its_cache_only_for_the_same_file_and_nothing_is_asked_while_live_is_off,live_asks_each_missing_source_once_and_caches_it_and_a_failing_source_leaves_zones |
| src/multi_format.py | 3 failed, 10 passed in 28.78s | an_untrusted_story_frame_puts_its_text_and_credit_on_ink_above_a_two_position_band_edge,a_trusted_subject_the_text_and_credit_clear_keeps_the_full_bleed_story,a_busy_strip_under_the_masthead_gets_the_ink_header_band_and_a_calm_one_does_not |
| src/visual_engine.py | 1 failed, 12 passed in 38.16s | the_reel_cover_and_its_grid_tile_carry_layout_records |
| src/youtube_thumbnail.py | 1 failed, 12 passed in 38.17s | the_youtube_thumbnail_records_the_window_its_photograph_is_drawn_in |
| data/subject_agreement.json | 1 failed, 12 passed in 42.10s | the_store_ships_the_cached_boxes_and_every_named_rule_is_measured |
| docs/reviews/layout-c8-2026-12/l1_agreement.json | 1 failed, 12 passed in 38.15s | the_store_ships_the_cached_boxes_and_every_named_rule_is_measured |
| src/subject_boxes.py (removed) | 5 failed, 8 passed in 35.99s | an_agreed_record_is_trusted_only_under_a_configured_rule_and_below_the_frame_cover_cap,a_trusted_subject_the_text_and_credit_clear_keeps_the_full_bleed_story,a_photos_sidecar_is_its_cache_only_for_the_same_file_and_nothing_is_asked_while_live_is_off,live_asks_each_missing_source_once_and_caches_it_and_a_failing_source_leaves_zones,the_dino_weights_are_refused_unless_the_manifest_holds_their_hashes |
