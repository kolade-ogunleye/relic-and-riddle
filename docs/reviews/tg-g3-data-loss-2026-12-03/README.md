# Telegram data-loss fixes · 2026-12-03

## QF-169 · Pictures opens the topic it names

Before the fix, two sets appeared as **01 — garden (2)** and **01 — topic (2)**. Garden was the third database topic. Entering the number printed beside it could remove a photo from the first topic.

Pictures now lists **#3 · Canal & Garden · 2 photos**. Open **📂 Photo sets**, tap **3**, then **🖼 Review the set**. The topic card and sheet both show **#3 · Canal & Garden**. **📎 Copy drop command** followed by a tile number changes Garden’s set. The first topic retains both files and both credit entries. If a preceding topic is removed, an existing picker button still opens Garden and shows its new serial. The topic card also offers **🔎 Fetch more**, **📎 Upload my image** and **🏠 Dashboard**.

The database order supplies the number. Callbacks and copied commands identify the topic independently of that order, including numeric IDs, long or multibyte IDs, and IDs such as `Review` that the command parser otherwise treats as verbs. An unlisted folder shows its ID under **Unlisted set**. [Pictures routing tests](../../../tests/test_qf169_picture_topics.py)

## QF-170 · Replaying Drop removes one photo

| Action on a nine-photo set | Before | After |
|---|---|---|
| Copy Drop and enter tile 2 | The bare command removed tile 2. | **Removed 1 photo. 8 remain.** The receipt offers **Undo drop**, **Open current set** and **🏠 Dashboard**. |
| Send exactly the same command again | Tile 3 had moved into position 2. The replay removed it, leaving seven. | **These photos changed. Open the current set.** Eight remain. The receipt still offers **Undo drop**. |
| Undo after reopening the handler | The file had been unlinked. | **Restored 1 photo to the set.** The file, credit row, position and associated source and sidecar files return. The receipt offers **Open current set** and **🏠 Dashboard**. |

Drop, Keep and Unkeep check the displayed tile identities and revision under the topic lock. The sheet offers **✅ Approve**, **← Topic pictures**, **📎 Copy drop command**, **📎 Copy keep command**, **🖼 Other topics** and **🏠 Dashboard**. The ten-minute Undo survives restart and refuses to overwrite a conflicting file. Tests exercise typed replay and the actual Undo callback with a fake Telegram transport. [Photo selection tests](../../../tests/test_qf170_photo_selection.py)

## QF-171 · Archive film approval follows the pictured film

Previously the A/B sheet offered a bare `/footage 1 use 1`. Sending it twice recorded a worldwide-rights attestation for both A and B. Replacing candidates at the same count could pair the old Telegram image with the new caption.

The card now reads **Archive film · #1 · Topic 1**, **Waiting for you (2)** and **Using a film records your approval as its worldwide rights basis. Check the licence, then copy and send your choice.** Each number has **Film 1 source**, **Film 1 licence** when available, **Copy Use 1** and **Copy Drop 1**. Two films fit on each page. Navigation preserves the global film numbers, followed by **🔎 Find film** and **🏠 Dashboard**.

The first Use reports **✅ In use: A**. Replaying it reports **Choose again from the current film sheet.** B stays pending. The recorded decision includes the accepted revision. Replacing either or both candidates at a fixed count uploads a different sheet. Opening an identical page reuses the Telegram photo. [Film decision and transport tests](../../../tests/test_qf171_film_choices.py)

## QF-172 · A late Remove preserves kept music

| Action | Before | After |
|---|---|---|
| Tap **✅ Keep Track**, then the original **🗑 Remove Track** | **🗑 Removed “Quiet Strings”.** Music reported 0 approved. The row and its audio had gone. | **Already kept “Quiet Strings”.** Music reports 1 approved and offers **← Music** and **🏠 Dashboard**. The row and audio remain. |
| Remove a pending track | Immediate deletion. | **Removed “Quiet Strings”.** The receipt offers **Undo removal (10 min)**. Music also shows **Last removed · Quiet Strings** and **Undo last removal**. |
| Undo | No recovery control. | **Restored “Quiet Strings” to review.** The original audio and metadata return. Fresh **✅ Keep Track** and **🗑 Remove Track** controls identify this admission to the library. |

The library lock covers both the pending-state check and the decision. An old callback cannot remove a restored or newly downloaded track. A pending row that refers to the same audio as a kept row cannot delete their shared file. [Music decision and recovery tests](../../../tests/test_qf172_music_removal.py)

## Revert evidence

Each red run replaced only the row’s implementation with its pre-fix behavior from `d3fab712` in a disposable import overlay. The regression tests stayed at their working versions. Assets and databases were temporary fixtures.

| Row | Scope of isolated revert | Fixed | Reverted | Observed failure |
|---|---|---:|---:|---|
| QF-169 | Pictures display, topic resolution, pickers and upload handoffs | 5 passed | 5 failed | Garden appeared as 01, saved picker numbers changed destination, and an absent ID matched another folder’s suffix. |
| QF-170 | Photo manifest, selection, edit and recovery handlers | 13 passed | 13 failed | Replay removed two distinct photos. The receipt offered no Undo. |
| QF-171 | Archive film module, footage handler, help and pager routing | 14 passed | 14 failed | Replay could attest two films. Changed candidates reused the earlier Telegram photo ID. |
| QF-172 | Music library decisions, review handler and recovery controls | 9 passed | 9 failed | Late Remove deleted the kept row and audio. Pending removal offered no recovery. |

## Review of the inherited edits

| Row | Kept | Changed or removed during review |
|---|---|---|
| QF-169 | Database serials, stable picker and upload references, compact IDs and folder confinement. | Encoded command-word IDs, used the canonical folder when selecting the lock, and passed its stable ID through dispatch. Fixed the interrupted revert probe and added a command-word regression. |
| QF-170 | Revision-bearing copied commands, topic lock, durable Undo archive, credit-row preservation and the eleven original regression cases. | Extended revision checks and recovery to the preserved source and quality, presentation and lineage files. Added sidecar conflict recovery and Telegram dispatch tests. |
| QF-171 | Rights and media revision, per-topic lock, per-page sheet and cache identity, durable decision journal and pager. | Replaced the archive-ID-only component of the choice tag with the numbered file in the sheet revision. Removed the unconditional still rename for films with no extracted frame. Corrected the receipt assertion to check visible text and exercised one- and two-candidate replacements and duplicate archive IDs. |
| QF-172 | Locked decisions, recoverable removal, expiring receipts, fresh review keys and Undo controls. | Replaced literal filename comparison with resolved-path comparison. Added regressions for shared audio aliases and re-download after expiry. |

Existing control, image-review and archive-film tests now use the revision-bearing interfaces. The row tests follow the actions on the rendered sheets. The photo Undo archives have a targeted Git ignore rule. Ruff 0.17.5 lowered seven file/rule baselines by 15 findings in total.

## Targeted verification

The targeted pytest runs covered 159 files, with **3,858 passed, 11 skipped by pytest and zero unresolved failures**. The table below includes the four new row files, every modified test, direct importers of changed modules, and the requested Telegram, UI, identifier and documentation patterns. It counts each test case once across reruns. All 41 new row cases passed on the integrated tree and failed under their respective isolated reverts.

Nine individual template checks were excluded to honor the prohibition on reading environment files. The backup-freshness and provider-watch tests that use a synthetic environment fixture ran with the fixture basename `settings.fixture` under scratch. All 35 backup-freshness cases passed on rerun after the file-access guard blocked the original fixture name. The identifier scans covered the permitted repository files and a separate scan checked all changed and new files, including their LF endings.

One additional concurrency case, `test_qf115_startup_pool_count.py::test_two_processes_writing_the_record_lose_nothing`, normally needs pytest plus two worker interpreters. A Node supervisor ran the original fixture builder and the two original Python writers within the two-interpreter limit. Both writers exited successfully, all 24 signatures survived and no temporary record remained. This behavioral pass is separate from the pytest count. The standard three-interpreter invocation and full-suite run are left to CI.

`python scripts/lint_ratchet.py update` and `python scripts/lint_ratchet.py check` passed with the pinned Ruff 0.17.5. The updated baseline equals the tree at 8,104 known findings, down 15. `git diff --check` passed.

The nine template checks below require opening the protected environment template. The repository identifier scans excluded both protected environment filenames.

- `tests/test_qf49_identifier_scrub.py::test_the_env_example_carries_placeholders_for_the_forum_topics`
- `tests/test_ui01a_notifications_panel.py::test_settings_are_documented`
- `tests/test_qf126b_credits_fit.py::test_the_setting_turns_the_lookup_off`
- `tests/test_qf127_voice_licence_gate.py::test_the_paid_tier_is_not_declared_by_default`
- `tests/test_qf127_voice_licence_gate.py::test_the_licence_requirement_is_on_unless_the_operator_turns_it_off`
- `tests/test_qf33_content_id_music.py::test_the_shipped_default_monetises_every_video_platform`
- `tests/test_qf33_content_id_music.py::test_the_voice_reserve_defaults_to_ten_runs_of_narration`
- `tests/test_qf73_topic_bank.py::test_the_weekly_research_cap_is_a_documented_setting`
- `tests/test_signed_records_2026_11_03.py::test_settings_are_documented`

<details><summary>Per-file pytest results</summary>

| Test file | Passed | Skipped by pytest | Unresolved failures |
|---|---:|---:|---:|
| `test_analytics_dashboard_2026_10_28.py` | 29 | 0 | 0 |
| `test_archive_film.py` | 6 | 0 | 0 |
| `test_archive_film_e2e.py` | 3 | 0 | 0 |
| `test_asset_pipeline.py` | 3 | 0 | 0 |
| `test_attribution_evidence.py` | 2 | 0 | 0 |
| `test_audience.py` | 6 | 0 | 0 |
| `test_audit_gaps_2026_10_28.py` | 43 | 0 | 0 |
| `test_blocked_sentence_trim.py` | 7 | 0 | 0 |
| `test_bot_hardening.py` | 15 | 0 | 0 |
| `test_capgate_c6_reporting_2026_11_28.py` | 28 | 0 | 0 |
| `test_card_and_resume_2026_10_29.py` | 10 | 0 | 0 |
| `test_carousel_content_2026_10_28.py` | 21 | 0 | 0 |
| `test_chart_and_story_release_2026_10_29.py` | 15 | 0 | 0 |
| `test_chat_tidiness.py` | 8 | 0 | 0 |
| `test_commons_credit_2026_10_28.py` | 10 | 0 | 0 |
| `test_control.py` | 50 | 0 | 0 |
| `test_credits.py` | 17 | 0 | 0 |
| `test_daemon_wiring.py` | 38 | 0 | 0 |
| `test_design_cards_2026_11_03.py` | 173 | 0 | 0 |
| `test_documentary_review_card.py` | 4 | 0 | 0 |
| `test_fact_check_every_script_2026_11_04.py` | 15 | 0 | 0 |
| `test_fact_evidence.py` | 7 | 0 | 0 |
| `test_figure_hedge_gate.py` | 25 | 0 | 0 |
| `test_freeze_cards_2026_11_04.py` | 125 | 3 | 0 |
| `test_freeze_int4_ledger_callers.py` | 7 | 0 | 0 |
| `test_freeze_sys_3.py` | 34 | 0 | 0 |
| `test_gap_engine.py` | 9 | 0 | 0 |
| `test_held_and_protected.py` | 6 | 0 | 0 |
| `test_illustration_fidelity_2026_11_02.py` | 32 | 0 | 0 |
| `test_illustration_tier_2026_11_02.py` | 42 | 0 | 0 |
| `test_image_review.py` | 10 | 0 | 0 |
| `test_improve.py` | 10 | 0 | 0 |
| `test_integrity_gates.py` | 29 | 1 | 0 |
| `test_lineage.py` | 3 | 0 | 0 |
| `test_log_hygiene.py` | 9 | 0 | 0 |
| `test_music.py` | 9 | 0 | 0 |
| `test_music_library_write_2026_11_02.py` | 1 | 0 | 0 |
| `test_no_operator_identifiers.py` | 2 | 0 | 0 |
| `test_operator_chat_fixes_2026_10_25.py` | 7 | 0 | 0 |
| `test_operator_jobs_upload.py` | 15 | 0 | 0 |
| `test_operator_navigation.py` | 55 | 0 | 0 |
| `test_ops1_posting_status.py` | 6 | 0 | 0 |
| `test_ops1_round2.py` | 18 | 0 | 0 |
| `test_orchestrator.py` | 17 | 0 | 0 |
| `test_paid_fallback.py` | 5 | 0 | 0 |
| `test_panel_digest.py` | 3 | 0 | 0 |
| `test_photo_orientation.py` | 4 | 0 | 0 |
| `test_photo_readiness_2026_10_28.py` | 49 | 0 | 0 |
| `test_picture_checks_2026_10_29.py` | 28 | 0 | 0 |
| `test_post_candidate.py` | 5 | 0 | 0 |
| `test_post_schedule.py` | 15 | 0 | 0 |
| `test_posting_panel.py` | 20 | 0 | 0 |
| `test_provider_status_and_health.py` | 4 | 0 | 0 |
| `test_public_commands.py` | 3 | 0 | 0 |
| `test_qa_graphics_2026_10_27.py` | 7 | 0 | 0 |
| `test_qf05_whoosh_placement.py` | 4 | 0 | 0 |
| `test_qf103_posts_story_frames.py` | 15 | 0 | 0 |
| `test_qf10_picture_gate.py` | 26 | 0 | 0 |
| `test_qf10b_old_master_note.py` | 14 | 0 | 0 |
| `test_qf110_posting_survives_updates.py` | 40 | 0 | 0 |
| `test_qf111_runtime_never_writes_tracked.py` | 19 | 0 | 0 |
| `test_qf115_startup_pool_count.py` | 15 | 0 | 0 |
| `test_qf126_cc_by_credits.py` | 46 | 0 | 0 |
| `test_qf126b_credits_fit.py` | 30 | 0 | 0 |
| `test_qf127_voice_licence_gate.py` | 194 | 0 | 0 |
| `test_qf13_lossless_intermediates.py` | 18 | 0 | 0 |
| `test_qf14_hook_enforcement.py` | 47 | 0 | 0 |
| `test_qf150_caption_break_lint.py` | 22 | 0 | 0 |
| `test_qf153_item_nav_2026_12_03.py` | 17 | 0 | 0 |
| `test_qf154_reviews_pointers_2026_12_03.py` | 12 | 0 | 0 |
| `test_qf155_postable_2026_12_03.py` | 6 | 0 | 0 |
| `test_qf156_history_truth_2026_12_03.py` | 4 | 0 | 0 |
| `test_qf15_narrative_payoff.py` | 35 | 0 | 0 |
| `test_qf169_picture_topics.py` | 5 | 0 | 0 |
| `test_qf16_hedge_rule.py` | 52 | 0 | 0 |
| `test_qf170_photo_selection.py` | 13 | 0 | 0 |
| `test_qf171_film_choices.py` | 14 | 0 | 0 |
| `test_qf172_music_removal.py` | 9 | 0 | 0 |
| `test_qf23_checked_copy.py` | 27 | 0 | 0 |
| `test_qf25_card_composition.py` | 11 | 0 | 0 |
| `test_qf33_content_id_music.py` | 46 | 0 | 0 |
| `test_qf42_caption_room.py` | 4 | 0 | 0 |
| `test_qf42_credit_lines.py` | 11 | 0 | 0 |
| `test_qf43_publishable_card.py` | 15 | 0 | 0 |
| `test_qf46_illustration_spend.py` | 4 | 0 | 0 |
| `test_qf47_dry_run_docs.py` | 15 | 0 | 0 |
| `test_qf49_identifier_scrub.py` | 5 | 0 | 0 |
| `test_qf52_essential_images.py` | 12 | 0 | 0 |
| `test_qf53_pool_diversity.py` | 16 | 0 | 0 |
| `test_qf53b_real_pools.py` | 30 | 0 | 0 |
| `test_qf55_category_anchor.py` | 25 | 0 | 0 |
| `test_qf56_photo_merit.py` | 14 | 0 | 0 |
| `test_qf57_image_rights.py` | 39 | 0 | 0 |
| `test_qf58_photo_readiness.py` | 25 | 0 | 0 |
| `test_qf65a_ai_label.py` | 33 | 0 | 0 |
| `test_qf65b_ai_label_follow_up.py` | 20 | 0 | 0 |
| `test_qf65c_illustration_stills.py` | 16 | 0 | 0 |
| `test_qf65d_older_stills_provenance.py` | 20 | 0 | 0 |
| `test_qf69_undo_never_cancels_a_posting_reel.py` | 16 | 0 | 0 |
| `test_qf70_stale_review.py` | 25 | 0 | 0 |
| `test_qf71_quiet_notifications.py` | 21 | 0 | 0 |
| `test_qf72_backup_freshness.py` | 35 | 0 | 0 |
| `test_qf73_topic_bank.py` | 91 | 0 | 0 |
| `test_qf74_run_deadlines.py` | 38 | 0 | 0 |
| `test_qf77_provider_watch.py` | 55 | 0 | 0 |
| `test_qf81_lazy_carousels.py` | 42 | 0 | 0 |
| `test_qf82_cover_freeze.py` | 14 | 0 | 0 |
| `test_qf84_music_mood_uses.py` | 18 | 0 | 0 |
| `test_qf88_accessibility_gates.py` | 79 | 0 | 0 |
| `test_qf91_docs.py` | 21 | 0 | 0 |
| `test_qf94_glyph_fallback.py` | 101 | 0 | 0 |
| `test_quality_audit.py` | 16 | 0 | 0 |
| `test_queue_batch_2026_10_28.py` | 3 | 0 | 0 |
| `test_regenerate_reason_2026_10_28.py` | 9 | 0 | 0 |
| `test_regeneration_effects.py` | 10 | 0 | 0 |
| `test_release_blocked_review.py` | 8 | 0 | 0 |
| `test_release_gate.py` | 25 | 0 | 0 |
| `test_release_gate_hook_graphic_2026_10_29.py` | 5 | 0 | 0 |
| `test_release_info.py` | 10 | 0 | 0 |
| `test_release_integrity.py` | 9 | 0 | 0 |
| `test_rerender.py` | 13 | 0 | 0 |
| `test_review_fixes_2026_10_25.py` | 8 | 0 | 0 |
| `test_review_history.py` | 3 | 0 | 0 |
| `test_review_once_map_labels_2026_10_29.py` | 21 | 1 | 0 |
| `test_review_package.py` | 12 | 0 | 0 |
| `test_review_rounds_2026_10_28.py` | 163 | 0 | 0 |
| `test_runtime_fixes_2026_10_25.py` | 13 | 0 | 0 |
| `test_runtime_fixes_2026_10_25b.py` | 7 | 0 | 0 |
| `test_scene_planning.py` | 9 | 0 | 0 |
| `test_screen_fixes_2026_10_25.py` | 19 | 0 | 0 |
| `test_script_library.py` | 20 | 0 | 0 |
| `test_self_audit.py` | 8 | 0 | 0 |
| `test_shot_pool_2026_10_28.py` | 39 | 0 | 0 |
| `test_signed_records_2026_11_03.py` | 30 | 0 | 0 |
| `test_story_credits_2026_10_29.py` | 30 | 0 | 0 |
| `test_telegram_and_ops.py` | 12 | 0 | 0 |
| `test_telegram_cards_v2.py` | 7 | 0 | 0 |
| `test_telegram_operator_fixes.py` | 22 | 0 | 0 |
| `test_telegram_presentation.py` | 11 | 0 | 0 |
| `test_telegram_release_safety.py` | 50 | 0 | 0 |
| `test_telegram_ux.py` | 27 | 0 | 0 |
| `test_text_crop_2026_10_28.py` | 24 | 1 | 0 |
| `test_topic_proposer.py` | 14 | 0 | 0 |
| `test_trace_false_positives_2026_10_29.py` | 21 | 0 | 0 |
| `test_type_r8.py` | 21 | 0 | 0 |
| `test_ui01a_notifications_panel.py` | 101 | 0 | 0 |
| `test_ui01b_dashboard_in_place.py` | 22 | 0 | 0 |
| `test_ui01c_progress_panel.py` | 15 | 0 | 0 |
| `test_ui01d_operator_messages_leave.py` | 20 | 0 | 0 |
| `test_ui01e_review_panel.py` | 32 | 0 | 0 |
| `test_ui01f_repost.py` | 50 | 0 | 0 |
| `test_ui01g_panel_followups.py` | 61 | 0 | 0 |
| `test_ui01h_hold_advice.py` | 27 | 0 | 0 |
| `test_ui02_receipt_and_v2_card.py` | 60 | 0 | 0 |
| `test_ui_consistency.py` | 15 | 0 | 0 |
| `test_ui_overhaul.py` | 8 | 0 | 0 |
| `test_unesco_and_upgrades.py` | 7 | 5 | 0 |
| `test_verdicts_and_rights.py` | 5 | 0 | 0 |
| `test_video_formats_and_shorts.py` | 11 | 0 | 0 |

</details>
