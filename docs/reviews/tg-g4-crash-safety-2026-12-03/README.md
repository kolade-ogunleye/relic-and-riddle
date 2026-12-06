# Telegram screen recovery for QF-181 through QF-184

The examples use a temporary topic bank, booking database and asset folders. The before render used `d3fab71268b8`. Each child screen keeps one Dashboard button.

## QF-181 · Dashboard

**Before.** A timing file containing `[null]` or `{"stages":[]}` raised `AttributeError` before the Dashboard could return its keyboard. With readable timings, a heartbeat without a UTC offset still raised `TypeError` on redraw.

**After.** A complete 12-minute sample beside a damaged file renders the following lines. A partly readable 30-minute run beside a valid 12-minute run produces a 21-minute median.

```text
⏱ median 12 min · Timing data unreadable in 1 run · self-audit clean
💓 Heartbeat time unreadable
```

The audit phrase comes from the fixture's separate findings query. Render, Queue, Reviews, Posting, Pictures, Music, Status, Help and Pause remain available. The parser measures the latest session using readable stages and counts each damaged run once. A missing file is normal before the first stage. A naive, unparsable or future heartbeat cannot support the running status. [Timing parser](../../../src/card_ledger.py#L81) · [Health line](../../../src/control.py#L747) · [Heartbeat](../../../src/control.py#L2151) · [Tests](../../../tests/test_tg_g4_crash_safety.py#L44)

## QF-182 · Pictures

**Before.** One damaged `credits.json` aborted Pictures. Selecting a bank topic without a fetched folder failed at folder resolution. The panel showed “⚠️ Could not open this screen. Please try again.” with **Try again** and **🏠 Dashboard**. Retry encountered the same record.

**After.** With a damaged first set and a readable second set, Pictures shows the ordinary readiness count and identifies the affected topic.

```text
Photo sets · 0 approved · 0 to review · 1 short

Photo credits unreadable · 1
  • Topic 1
```

**📂 Photo sets**, **🎨 Covers**, **🎞 Footage** and **🏠 Dashboard** stay available. Topic 1 opens with “Photo credits unreadable.”, **← Photo sets** and **🏠 Dashboard**. The healthy topic keeps **🔎 Fetch more**, **📎 Upload my image** and **🖼 Review the set**. The formatted keyboards also show **📎 Copy /photos N fetch** on Pictures and **📎 Copy /photos N keep** on the healthy set.

```text
🖼 Topic 3

No photos yet.

New images need human review.
```

The empty topic has **🔎 Fetch photos**, **📎 Upload my image**, **← Photo sets** and **🏠 Dashboard**. The test delivers the Upload tap through the fake Telegram transport, completes the rights prompts, and checks the saved credit. Fetch uses the real handler and a fixture provider that writes a photo. Both flows also run with bank ID `1` in the third row and a similarly named folder beside it. The Fetch receipt reopens the selected set.

The credit reader accepts legacy image lists. Pictures isolates failures per set and excludes that set from readiness totals. Picker callbacks carry an explicit bank ID. Typed topic numbers retain their existing meaning. [Credit reader](../../../src/credits.py#L1283) · [Set status](../../../src/control.py#L372) · [Picker and detail](../../../src/control.py#L3281) · [Topic lookup](../../../src/telegram_images.py#L17) · [Upload completion](../../../src/image_upload.py#L131) · [Tests](../../../tests/test_tg_g4_crash_safety.py#L74)

## QF-183 · Slots

**Before.** An invalid Reel time produced `None`, and the calendar tried to convert it to the audience timezone. The renderer raised `AttributeError` before it returned the dated bookings or week controls. It also kept only the first Reel on a given day.

**After.** The calendar identifies the undated episode and displays both dated Reels on their day. The ellipses below abbreviate the run-creation times in the fixture labels.

```text
🎬 Reel · "Topic 2" (X) · … · Booking time unreadable

Sun 06 Dec
  🎬 Reel 12:00 EST · "Topic 1" (X) · … · posted
  🎬 Reel 12:00 EST · "Topic 3" (X) · … · posted
```

The first week keeps **Later ▶**, **← Posting** and **🏠 Dashboard**. The following week also offers **◀ Earlier**. A dated Story keeps its booking even when its Reel has an unreadable time. An undated active Reel makes the free count unavailable. A past, published booking with a damaged time leaves future availability visible. A waiting carousel may legitimately have no assigned time. When sensitive-topic spacing depends on an unreadable booking, that spacing stays unconfirmed and the forecast can still place an independent carousel. [Calendar](../../../src/posting_view.py#L688) · [Spacing check](../../../src/topic_policy.py#L223) · [Tests](../../../tests/test_tg_g4_crash_safety.py#L177)

## QF-184 · Digest

**Before.** A recent record missing `text` raised `KeyError`. An invalid timestamp produced the empty-state message “None yet: it comes on Monday mornings.” A valid digest displayed its saved body.

**After.** All these Digest screens retain **← Status** and **🏠 Dashboard**.

| Saved record | Visible text below the Weekly digest heading |
| --- | --- |
| Recent, missing or unusable body | Weekly digest unavailable. Saved text unreadable. |
| Invalid, missing or timezone-less timestamp | Weekly digest unavailable. Saved timestamp unreadable. |
| Invalid JSON or a top-level list | Weekly digest unavailable. Saved record unreadable. |
| Current fixture with a usable body | 3 findings |
| Absent or expired | No digest recorded in the last 7 days. |

The Dashboard offers **📰 Weekly digest** for a damaged saved digest and shows the reason. A valid digest missing its display label uses the date of the saved record. The ready notification receives only a readable, current digest. [Record validation](../../../src/control.py#L2171) · [Digest command](../../../src/control.py#L3137) · [Tests](../../../tests/test_tg_g4_crash_safety.py#L238)

## Revert checks

Each run reverses one row's application hunks to the base revision in a scratch copy. It runs all cases in `tests/test_tg_g4_crash_safety.py` with the final tests and the other three fixes present. The shared timestamp parser stays available to the remaining consumer.

| Restored to base | Row cases failing | Other cases passing |
| --- | ---: | ---: |
| QF-181 | 9 | 23 |
| QF-182 | 8 | 24 |
| QF-183 | 6 | 26 |
| QF-184 | 9 | 23 |

## Verification

The 32 row-specific cases passed. Their keyboards are checked for callback byte lengths, label lengths and a single Home on each child screen. Across the formatted screen examples, the longest label was 22 characters and the longest transmitted callback was 22 bytes. The root Dashboard has no self-link. All four isolated reverts failed exactly their own cases.

The pinned Ruff ratchet passed with 8,108 findings. Updating the baseline lowered five file/rule counts by eleven findings in total.

## Inherited edits

| Row | Disposition |
| --- | --- |
| QF-181 | Kept stage-by-stage timing validation, the existing duration API and the Dashboard damage count. Extended the heartbeat guard to future timestamps. |
| QF-182 | Kept per-set isolation, legacy credit-list support and the empty-state actions. Tightened review-field validation and replaced ambiguous picker references with explicit bank IDs through lookup, Fetch and Upload. The regression completes the upload, verifies the destination and follows the Fetch receipt. |
| QF-183 | Kept per-day lists and the episode-specific unreadable line. Removed the inferred Story row when displaying actual bookings. Limited uncertainty about free capacity to active bookings and handled unreadable dates in the sensitive-carousel spacing lookup. |
| QF-184 | Kept the inherited validation shared by Digest, Dashboard and its notification, including date-label recovery. Added coverage for a missing timestamp value. |

The inherited regression file was kept and expanded to 32 cases. The Ruff baseline was regenerated from the final sources. The code and test assertions were checked against the consolidated acceptance rows. The earlier builder's partial broad-suite logs were superseded by the resumed verification.

## Targeted regression run

The selection covered 134 files and 4,284 pytest cases. Final recorded outcomes were **4,181 passed, 0 failed, 34 setup errors, 0 skipped**. 58 cases had no completed result at the time limit. Ten additional cases read the protected environment template. One requires three simultaneous Python interpreters.

The selection includes the new acceptance file, the Telegram, UI and QF-15 pattern families, the two identifier scans, the QF-91 documentation check and direct references to each changed application module. Across the 24 explicitly named files and filename patterns, 641 tests passed and two protected-template cases were excluded. Tests used an isolated worktree copy with the changed sources verified byte for byte. The identifier tests used the public index with the environment template omitted. All changed files received a separate identifier and LF check.

The 34 stock setup errors came from a backup fixture that writes a dummy environment file. The protected-file guard blocked that write. A second run omitted only the dummy write in the scratch fixture and passed all 35 tests in `test_qf72_backup_freshness.py`, including all 34 affected cases. The stock invocations stay visible in the table. Five UNESCO cases and a photo crop case passed after read-only copies of the public registry and the checksum-matched test image were supplied to the scratch checkout.

Unfinished at hand-back were `test_carousel_content_2026_10_28.py` (9), `test_review_once_map_labels_2026_10_29.py` (1), `test_design_cards_2026_11_03.py` (43), `test_qf25_card_composition.py` (5).

Seven cases that launch a Python child passed in isolation. Two early tests briefly started a third interpreter before the Windows launcher guard was corrected. The concurrency check in QF-115 used its original two Python writers and input images with a Node coordinator. Both exited successfully, all 24 signatures were present, and no temporary writes remained. CI still owns the stock three-interpreter invocation.

<details>
<summary>Results by test file</summary>

Counts are unique pytest items. Protected template reads and the stock three-interpreter case are listed under Excluded. Adapted backup-fixture results, where applicable, are documented separately above.

| Test file under tests/ | Passed | Fail or error | Skipped | Unfinished | Excluded |
| --- | ---: | ---: | ---: | ---: | ---: |
| test_analytics_dashboard_2026_10_28.py | 29 | — | — | — | — |
| test_archive_film_e2e.py | 3 | — | — | — | — |
| test_asset_pipeline.py | 3 | — | — | — | — |
| test_attribution_evidence.py | 2 | — | — | — | — |
| test_audience.py | 6 | — | — | — | — |
| test_bot_hardening.py | 15 | — | — | — | — |
| test_capgate_c6_reporting_2026_11_28.py | 28 | — | — | — | — |
| test_carousel_content_2026_10_28.py | 12 | — | — | 9 | — |
| test_carousel_window_2026_11_03.py | 1017 | — | — | — | — |
| test_chart_and_story_release_2026_10_29.py | 15 | — | — | — | — |
| test_commons_credit_2026_10_28.py | 10 | — | — | — | — |
| test_control.py | 50 | — | — | — | — |
| test_credits.py | 17 | — | — | — | — |
| test_daemon_wiring.py | 38 | — | — | — | — |
| test_design_cards_2026_11_03.py | 130 | — | — | 43 | — |
| test_fact_check_every_script_2026_11_04.py | 15 | — | — | — | — |
| test_fact_evidence.py | 7 | — | — | — | — |
| test_gap_engine.py | 9 | — | — | — | — |
| test_held_and_protected.py | 6 | — | — | — | — |
| test_illustration_fidelity_2026_11_02.py | 32 | — | — | — | — |
| test_illustration_tier_2026_11_02.py | 42 | — | — | — | — |
| test_image_review.py | 10 | — | — | — | — |
| test_improve.py | 10 | — | — | — | — |
| test_lineage.py | 3 | — | — | — | — |
| test_log_hygiene.py | 9 | — | — | — | — |
| test_music.py | 9 | — | — | — | — |
| test_no_operator_identifiers.py | 2 | — | — | — | — |
| test_operator_chat_fixes_2026_10_25.py | 7 | — | — | — | — |
| test_operator_jobs_upload.py | 15 | — | — | — | — |
| test_operator_navigation.py | 55 | — | — | — | — |
| test_ops1_posting_status.py | 6 | — | — | — | — |
| test_ops1_round2.py | 18 | — | — | — | — |
| test_panel_digest.py | 3 | — | — | — | — |
| test_photo_orientation.py | 4 | — | — | — | — |
| test_photo_readiness_2026_10_28.py | 49 | — | — | — | — |
| test_picture_checks_2026_10_29.py | 28 | — | — | — | — |
| test_post_candidate.py | 5 | — | — | — | — |
| test_post_schedule.py | 15 | — | — | — | — |
| test_posting_panel.py | 20 | — | — | — | — |
| test_provider_status_and_health.py | 4 | — | — | — | — |
| test_public_commands.py | 3 | — | — | — | — |
| test_qa_graphics_2026_10_27.py | 7 | — | — | — | — |
| test_qf103_posts_story_frames.py | 15 | — | — | — | — |
| test_qf10_picture_gate.py | 26 | — | — | — | — |
| test_qf110_posting_survives_updates.py | 40 | — | — | — | — |
| test_qf111_runtime_never_writes_tracked.py | 19 | — | — | — | — |
| test_qf115_startup_pool_count.py | 15 | — | — | — | 1 |
| test_qf126_cc_by_credits.py | 46 | — | — | — | — |
| test_qf126b_credits_fit.py | 30 | — | — | — | 1 |
| test_qf126c_story_tasl_credit.py | 13 | — | — | — | — |
| test_qf127_voice_licence_gate.py | 194 | — | — | — | 2 |
| test_qf13_lossless_intermediates.py | 18 | — | — | — | — |
| test_qf14_hook_enforcement.py | 47 | — | — | — | — |
| test_qf150_caption_break_lint.py | 22 | — | — | — | — |
| test_qf153_item_nav_2026_12_03.py | 17 | — | — | — | — |
| test_qf154_reviews_pointers_2026_12_03.py | 12 | — | — | — | — |
| test_qf155_postable_2026_12_03.py | 6 | — | — | — | — |
| test_qf156_history_truth_2026_12_03.py | 4 | — | — | — | — |
| test_qf15_narrative_payoff.py | 35 | — | — | — | — |
| test_qf23_checked_copy.py | 27 | — | — | — | — |
| test_qf25_card_composition.py | 6 | — | — | 5 | — |
| test_qf33_content_id_music.py | 46 | — | — | — | 2 |
| test_qf42_caption_room.py | 4 | — | — | — | — |
| test_qf42_credit_lines.py | 11 | — | — | — | — |
| test_qf46_illustration_spend.py | 4 | — | — | — | — |
| test_qf47_dry_run_docs.py | 15 | — | — | — | — |
| test_qf49_identifier_scrub.py | 5 | — | — | — | 1 |
| test_qf52_essential_images.py | 12 | — | — | — | — |
| test_qf53_pool_diversity.py | 16 | — | — | — | — |
| test_qf53b_real_pools.py | 30 | — | — | — | — |
| test_qf55_category_anchor.py | 25 | — | — | — | — |
| test_qf56_photo_merit.py | 14 | — | — | — | — |
| test_qf57_image_rights.py | 39 | — | — | — | — |
| test_qf58_photo_readiness.py | 25 | — | — | — | — |
| test_qf65c_illustration_stills.py | 16 | — | — | — | — |
| test_qf65d_older_stills_provenance.py | 20 | — | — | — | — |
| test_qf69_undo_never_cancels_a_posting_reel.py | 16 | — | — | — | — |
| test_qf69b_photo_cancel.py | 14 | — | — | — | — |
| test_qf70_stale_review.py | 25 | — | — | — | — |
| test_qf72_backup_freshness.py | 1 | 34 | — | — | — |
| test_qf73_topic_bank.py | 91 | — | — | — | 1 |
| test_qf73b_carousel_spacing.py | 25 | — | — | — | — |
| test_qf74_run_deadlines.py | 38 | — | — | — | — |
| test_qf81_lazy_carousels.py | 42 | — | — | — | — |
| test_qf82_cover_freeze.py | 14 | — | — | — | — |
| test_qf83_shorts_follow.py | 12 | — | — | — | 1 |
| test_qf84_music_mood_uses.py | 18 | — | — | — | — |
| test_qf91_docs.py | 21 | — | — | — | — |
| test_qf94_glyph_fallback.py | 101 | — | — | — | — |
| test_quality_audit.py | 16 | — | — | — | — |
| test_queue_batch_2026_10_28.py | 3 | — | — | — | — |
| test_regenerate_reason_2026_10_28.py | 9 | — | — | — | — |
| test_regeneration_effects.py | 10 | — | — | — | — |
| test_release_blocked_review.py | 8 | — | — | — | — |
| test_release_gate.py | 25 | — | — | — | — |
| test_release_gate_hook_graphic_2026_10_29.py | 5 | — | — | — | — |
| test_release_info.py | 10 | — | — | — | — |
| test_release_integrity.py | 9 | — | — | — | — |
| test_rerender.py | 13 | — | — | — | — |
| test_review_fixes_2026_10_25.py | 8 | — | — | — | — |
| test_review_history.py | 3 | — | — | — | — |
| test_review_once_map_labels_2026_10_29.py | 21 | — | — | 1 | — |
| test_review_package.py | 12 | — | — | — | — |
| test_review_rounds_2026_10_28.py | 163 | — | — | — | — |
| test_screen_fixes_2026_10_25.py | 19 | — | — | — | — |
| test_script_library.py | 20 | — | — | — | — |
| test_self_audit.py | 8 | — | — | — | — |
| test_shot_pool_2026_10_28.py | 39 | — | — | — | — |
| test_signed_records_2026_11_03.py | 30 | — | — | — | 1 |
| test_story_credits_2026_10_29.py | 30 | — | — | — | — |
| test_telegram_and_ops.py | 12 | — | — | — | — |
| test_telegram_cards_v2.py | 7 | — | — | — | — |
| test_telegram_operator_fixes.py | 22 | — | — | — | — |
| test_telegram_presentation.py | 11 | — | — | — | — |
| test_telegram_release_safety.py | 50 | — | — | — | — |
| test_telegram_ux.py | 27 | — | — | — | — |
| test_text_crop_2026_10_28.py | 25 | — | — | — | — |
| test_tg_g4_crash_safety.py | 32 | — | — | — | — |
| test_topic_proposer.py | 14 | — | — | — | — |
| test_trace_false_positives_2026_10_29.py | 21 | — | — | — | — |
| test_ui01a_notifications_panel.py | 101 | — | — | — | 1 |
| test_ui01b_dashboard_in_place.py | 22 | — | — | — | — |
| test_ui01c_progress_panel.py | 15 | — | — | — | — |
| test_ui01d_operator_messages_leave.py | 20 | — | — | — | — |
| test_ui01e_review_panel.py | 32 | — | — | — | — |
| test_ui01f_repost.py | 50 | — | — | — | — |
| test_ui01g_panel_followups.py | 61 | — | — | — | — |
| test_ui01h_hold_advice.py | 27 | — | — | — | — |
| test_ui02_receipt_and_v2_card.py | 60 | — | — | — | — |
| test_ui_consistency.py | 15 | — | — | — | — |
| test_ui_overhaul.py | 8 | — | — | — | — |
| test_unesco_and_upgrades.py | 12 | — | — | — | — |
| test_verdicts_and_rights.py | 5 | — | — | — | — |
| test_video_formats_and_shorts.py | 11 | — | — | — | — |

</details>

## Fix round TG-G4-FIX (2026-12-05)

The independent review ruled the first build do-not-merge. Each finding below is closed for its class. The tests are in [test_tg_g4_fix.py](../../../tests/test_tg_g4_fix.py). They drive the bot's own dispatch, using taps and typed replies through `_process_update` into the real command handler, and they assert the saved ledgers. On the pre-fix commit, 28 of these cases fail, including both cases of the rewritten stable-ID test.

| Finding | Before | After |
|---|---|---|
| S1-1 wrong topic | Sheet, receipt and copied commands carried the bare bank ID. `1` resolved to row 1, so Approve changed row 1's identical set. | Every button and copied command carries `t:<bank ID>`. The image lock resolves the set once and passes the locked ID to the handler. An old sheet with a bare ID asks for a fresh sheet and changes nothing. |
| S1-2 malformed flags | `"false"` read as true. A nine-photo pool counted as approved and authoritative, and a damaged set stopped selection. | `credits.record_problem` checks every decision field by type for the normal reader and for the raw reader (`topic_engine`). `tier` and `readiness` accept only a real `True`. Selection skips a damaged set and reaches a healthy sibling. Legacy shapes still read. |
| S1-3 drop then fail | A photo file was deleted, then a `null` history raised. The ledger still listed the missing file. | History and paths are checked first. The ledger is saved before any file is deleted, so a failed save deletes nothing. |
| S1-4 lost receipt | `[null]` in `timings.json` raised from timing code after a successful upload. | One validated reader (`stage_timer.stage_rows`) serves the budgets, digest, Dashboard and resumed writes. Timing and budget failures are logged, and the upload's own result is returned. |
| S1-5 conflicting decisions | The card forecast "now", booking raised, and the release gate reported idle. | Booking times come from one parser (`post_schedule.booking_time`). The card keeps "slot" with a scheduling hold, booking refuses with the same words, and the release gate treats an unreadable or unplaceable pending time as busy. |
| S2-1 Slots | An active carousel with no time was dropped. A year-9999 Reel overflowed. Status crashed, and the Episode slot was blank. | Such a carousel is listed as "Booking time unknown", and its slots are not offered as free. An unplaceable time is unreadable. Status and Episode show "time unreadable". |
| S2-2 Fetch | Fetch was offered on topics without a curated search, then refused. Typed and tapped Fetch started two jobs. | Those topics show the hold and offer Upload. Fetch jobs use the canonical topic ID, so a second request is refused as already running. |
| S2-3 digest surrogate | An unpaired surrogate passed as readable text. | Text must encode as UTF-8. An unreadable label is derived from the saved time. |
| S3 lean | Two identical booking parsers plus a third conversion. `PHOTO_RECORD_ERRORS` caught rendering bugs. | One parser remains (`posting_view._dt` is deleted). Photo errors are narrowed to `OSError`, `ValueError` and `RecursionError`. |

## Integration round TG-G4-INTEG (2026-12-05)

Merged into the first-release candidate beside TG-G1 and TG-G3, then the second review's findings were fixed. The tests are in [test_tg_g4_integ.py](../../../tests/test_tg_g4_integ.py). On the merge commit before the fixes, 31 of their 57 cases fail.

| Finding | Before | After |
|---|---|---|
| Merge: topic references | TG-G3 gave buttons a compact topic token; TG-G4 gave them `t:<bank ID>`. | One form: the compact token (`telegram_images.topic_ref`, at most 21 characters). `t:<bank ID>` is still read. TG-G3's sheet digest binds the topic folder, so an old or renumbered sheet is refused and changes nothing. |
| N1 64-byte buttons | The queue's Render, Bump and Drop, Back to the queue and the cover buttons carried the full topic ID or run folder name. A long ID made Telegram refuse the whole message. | Every button that names a topic carries the compact token, and covers name the run by its short key. A test drives each screen for all 39 bank topics, a 64-character ID, a numeric ID and a verb-like ID. It uses a fake Telegram that refuses buttons over 64 bytes, and checks that each button acts on its own topic. |
| N2 damaged booking's own fix | Next free slot answered "That booking id is not valid." or raised. The due pass logged a crash every minute. | Next free slot books an unreadable or unplaceable time from now, and its Stories move with it. The due pass holds the booking once, in plain words naming Next free slot or Cancel booking. |
| Q3 (lander ruling) | One unreadable Reel held every new slot booking. | It holds only itself. Other Reels book normally, and the review card adds a note naming the damaged booking. The release gate still reports busy, naming the fix. |
| N3a timings | `typical_run_seconds` parsed timings itself; `"at": 5` or deep nesting broke the progress card. | It reads through `stage_timer.stage_rows` and passes over a damaged file. |
| N3b rejection history | A `null` history crashed `review_pool` after its vision call and stopped topic selection. | `credits.record_problem` checks `rejected_by_review` and `diversity_reserve`. `review_pool` returns before any vision call, and `not_ready_reason` names the damage. `first_ready` skips the damaged set (`PHOTO_RECORD_ERRORS`). |
