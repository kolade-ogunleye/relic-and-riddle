| row | reverted | failing tests |
|---|---|---|
| R1 | data face unit space (font_engine unit narrowing) | 6: test_data_label_unit_space_is_at_most_half_a_cap[100 KM] test_data_label_unit_space_is_at_most_half_a_cap[40 MI] test_data_label_unit_space_is_at_most_half_a_cap[0 M] test_data_label_unit_space_is_at_most_half_a_cap[200 KM] test_data_label_unit_space_is_at_most_half_a_cap[1,000 FT] test_data_label_measure_matches_its_draw  |
| R2a | role_font's check at creation | 1: test_role_font_refuses_a_size_off_the_tiers  |
| R2b | the check at every draw (FeaturedFont.getmask2) | 1: test_every_draw_of_a_role_font_is_checked  |
| R3 | carousel stack on tokens (multi_format at base) | 12: test_kicker_on_its_token_at_every_scale[0.92] test_kicker_on_its_token_at_every_scale[0.84] test_kicker_on_its_token_at_every_scale[0.76] test_kicker_on_its_token_at_every_scale[0.7] test_debate_heading_on_display_m_and_bone[1.0] test_debate_heading_on_display_m_and_bone[0.92] test_debate_heading_on_display_m_and_bone[0.84] test_stat_figure_on_the_figure_steps[1.0-0] test_stat_figure_on_the_figure_steps[0.92-1] test_long_span_figure_takes_its_unit_under_never_a_size_between_steps test_stat_heading_on_display_m test_stat_stack_keeps_out_of_the_photo_window  |
| R4 | W1_STOPS without the conjunctions (design_cards at base) | 1: test_myth_fact_never_ends_a_line_on_a_conjunction  |
| R5 | cover best balance (cover_design at base) | 1: test_cover_takes_the_legal_break_of_best_balance  |
| ALL | src at base 1a29f7ac | 0:  |

Row ALL: with src at base the test module fails to import (no typography.role_font), so every test errors at collection (0 FAILED lines, 30 errors).
