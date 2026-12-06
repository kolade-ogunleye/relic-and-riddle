# Telegram review panel and approval safety

The checks below use temporary SQLite databases, distinct synthetic video bytes, and Telegram responses supplied by a test transport. Message numbers 102 and 103 identify messages in the fixture. The transport exercises the application's HTTP formatter for both attached files and cached Telegram file IDs. Each decision test checks the saved approval as well as the response the operator receives.

The original gate reproduction displayed **Release gate not run yet** above an active **Approve & post**. In the numbered-selection fixture the second list entry now opens the video captioned **Second review**. Its Approve tap changes only the second database row.

## Operator-visible acceptance

| Finding | Before | After and acceptance check |
|---|---|---|
| QF-157 · Release gate and post copy | An absent, malformed or empty report could leave **Approve & post** active. An errored copy could show **Ready to approve** on Summary while Posts said that approval would not post. | Summary and Posts both show **Release checks unavailable for this version** for missing gate evidence. **Recheck release gate** retries delivery. An errored copy shows **Posting held · post text needs attention**, with **Open Posts** and then **Resend for review**. A saved Approve tap leaves the run pending in all four cases. A matching passing report and current platform copy restore **Ready to approve** and **Approve & post**. Legacy and rich cards check the same evidence, including after Keep or Undo. |
| QF-158 · Which video is open | **2** could reopen the earliest review. A cached media switch could change the title and controls while the previous video's bytes stayed on screen. A failed first send could leave no recovery. A replacement message could still return the deleted ID. | The list says **Tap a number to open that video for review.** Selecting **2** displays its bytes and deciding it leaves the other review pending. A 429 preserves the previous visible video and keyboard. A refused first send leaves one **Review not delivered** item with **Resend for review**. Replacing 102 returns and saves 103. If Telegram may already have applied an edit when the connection fails, a newly acknowledged message retires the ambiguous controls. |
| QF-160 · What was delivered | A worker refresh, a failed resend or an edit of only the caption could give old visible media the replacement's fingerprint. A Story edited at the same path could reuse the old photo ID. | Replacing the master, Story, composition record, provenance ledger or captions leaves a saved tap pending. The panel answers **This copy is not verified or changed, or the review has closed. Resend it for review.** A caption redraw and a 429 preserve the old binding. An acknowledged resend transfers the reviewed bytes, permits approval and satisfies the coordinator's publication check. A subsequent change holds publication again. |
| QF-164 · Stale decision controls | A deleted card could reapprove after Undo. A saved **Facts or wording** button could execute the newer Regenerate question. A reason could decide after its deadline. | A stale tap answers **This review changed. Open its current card.** The old message, a reason from the wrong question and a reason 30 seconds late produce zero decisions. Message 103 accepts its own fresh tap. **Reject** and **Regenerate** each open their own reason question with **← Keep it**. **Redo without a note** belongs to Regenerate. Undo starts a new revision, and replaying the old V2 Approve preserves the current **↩️ Undo approval** button. |
| QF-165 · Typed edits and quoted reports | After **Edit text** on A, switching to B could assign the next caption to B. A reply on the shared message could file an issue on the last run associated with that message ID. | The review heading includes **Run #…**. **Edit the post text** also shows the delivery revision, **Copy current text** and **Cancel**. Switching dismisses A's input. B's saved payload stays unchanged. An earlier quoted prompt gets **That reply was for an earlier review. Send your text on the current prompt.** A quoted A files against A, including after the shared message shows B and when Telegram omits its keyboard. A legacy pasted edit carries its run and revision and belongs to the operator who opened it. |
| QF-179 · Standalone waiting | A worker waiting on A could consume B's update without recording or answering it. Opening Reject could settle A's run and topic while A's approval still said pending. | B's tap is answered and persisted once, including update redelivery. A stays pending through **Pick a reason within 5 minutes.** and **Kept.** Only its own saved terminal decision ends its decision wait. The same sequence works for the clean panel with navigation busy. A genuine review timeout retains the existing stale-review behavior. |
| QF-180 · Rich review delivery | The video and details could be visible while a failed Needs-you alert left them with legacy controls. The first **❌ Reject** could commit immediately. A normal rich delivery also sent a legacy album. | One video and one rich details message form the review. Both acknowledged IDs, the card kind and the copy and media bindings are saved before the alert. After an alert 503, **❌ Reject** opens reason choices and **← Keep it**. **🚀 Approve & post** offers **↩️ Undo approval** for its grace period. Restart retries the alert alone. A fallback records its video, plain card and any full-copy reply. |

## Implementation references

| Finding | Decision or delivery boundary |
|---|---|
| QF-157 | [Shared gate assessment](../../../src/review_evidence.py#L37) and [checked platform copy](../../../src/publishable.py#L384) |
| QF-158 | [Acknowledging visible media](../../../src/review_panel.py#L876) and [swapping a reposted message](../../../src/layout_repost.py#L289) |
| QF-160 | [Content-bound transfer](../../../src/telegram_state.py#L125) and [coordinator publication check](../../../main.py#L5406) |
| QF-164 | [Checking the displayed decision](../../../src/review_panel.py#L1248) and [atomic decision and Undo](../../../src/db.py#L699) |
| QF-165 | [Consuming typed input](../../../src/review_panel.py#L1171), [recovering a quoted run](../../../src/telegram_bot.py#L6396) and [saving a revision-checked edit](../../../main.py#L1585) |
| QF-179 | [Standalone dispatcher](../../../src/telegram_bot.py#L6531) and [settling the recorded decision](../../../main.py#L1886) |
| QF-180 | [Saving the rich pair](../../../src/telegram_bot.py#L2665) and [retrying its alert](../../../src/telegram_bot.py#L2803) |

## Row-revert results

Three checks exercise changes that happen while an operator action is already in flight.

- Losing the gate or the copy record while the clean panel hashes the video leaves approval pending. Losing the gate during either rich-message upload withdraws the obsolete summary and offers **Recheck release gate** on the plain card.
- If a newer cut arrives between sending a replacement panel and swapping message IDs, the transaction preserves the latest acknowledged delivery. The test covers a renderer resend, a separate worker and replacement of the physical Telegram message.
- An operator can add a note to their Reject or Regenerate decision after the panel has been reposted twice. Replying to the deleted prompt leaves the record untouched. The original decision retains its media binding.

Each run below restores the indicated pre-fix behavior in a separate scratch copy, leaves the other rows active and exercises the same row test file. Passing cases on a revert are preserved positive controls or independent safeguards. The builder worktree retains the mutation runner at `_scratch/g1-reverts.cjs` and the per-case results in `_scratch/g1-run/`.

| Finding and test file | Fixed cases passed | Failed on revert | Passed on revert | Behavior restored for the revert |
|---|---:|---:|---:|---|
| [QF-157](../../../tests/test_qf157_review_evidence.py) | 34 | 31 | 3 | Accept unchecked gate and copy records at delivery and decision. |
| [QF-158](../../../tests/test_qf158_review_delivery.py) | 11 | 11 | 0 | Resolve numbered selections generically, save the view before acknowledgment, and use the old return, recovery and repost rules. |
| [QF-160](../../../tests/test_qf160_review_binding.py) | 18 | 11 | 7 | Bind from disk on a redraw and reuse path-based media handles. |
| [QF-164](../../../tests/test_qf164_review_callbacks.py) | 11 | 10 | 1 | Apply the decision to the current message or current question without its original prompt and expiry guard. |
| [QF-165](../../../tests/test_qf165_review_input.py) | 13 | 11 | 2 | Restore chat-wide input, the old paste routing and message-ID-only lookup for a quoted card. |
| [QF-179](../../../tests/test_qf179_standalone_review.py) | 7 | 6 | 1 | Filter incoming updates by the waited-for run and settle from a callback return value. |
| [QF-180](../../../tests/test_qf180_review_pair.py) | 8 | 7 | 1 | Persist the rich pair after the alert, send the extra album and use the former cleanup path. |

The seven isolated reverts produced 87 failing cases and 15 passing controls. All seven row files passed with their fixes restored.

## Inherited work

| Finding | Kept from the partial build | Changed or dropped during review |
|---|---|---|
| QF-157 | One shared review-evidence assessment. | Verify the actual posting mode, each platform string and the report delivered with the cut. Recheck at the decision and after an upload. Older cards can obtain the binding through Resend. |
| QF-158 | Explicit numbered selection and the delivery acknowledgment. | Dropped eager view writes and duplicate activation writes. A definitive refusal preserves the displayed pair. An ambiguous edit obtains a new receipt. The repost transaction verifies the old and new IDs before activating the copy. |
| QF-160 | Content fingerprints and cached media handles. | Capture media before checking the gate and upload those bytes. Dropped fingerprint updates on failed, off-page or caption-only delivery. Story and cover handles follow their own bytes. |
| QF-164 | Revision-qualified clean-panel controls. | Check the persisted prompt, decision verb and deadline again after hashing, in the deciding transaction. Undo advances the revision. A stale V2 tap preserves the current controls. |
| QF-165 | The run identity in the displayed review. | Bound input to the operator and delivered prompt. Removed the chat-wide fallback for revisioned pasted edits. An older quoted card retains its run even when the shared message has changed. |
| QF-179 | Shared polling and the terminal-decision guard. | The waiter dispatches decisions in order with navigation busy. Dropped settlement from an intermediate callback result. |
| QF-180 | The pre-alert V2 transaction. | Persist the pair, copy and retry marker together. Dropped the extra legacy album hook and unconditional reaper replacement. Preserve fallback receipts and recover the pending alert on restart. |

The revised fixtures use callback data from the delivered keyboard, distinct album receipts and the gate and copy required for a positive result.

## Verification

All 102 cases in the seven row files passed together on the final source. The same run included all 15 publishable-card regressions, for 117 passes. The short-card case verifies the displayed hashtags against the saved copy and the acknowledged video fingerprint.

The regression selection includes the named Telegram, UI, QF-15, identifier and documentation files, all modified test files, and test modules that directly import a changed module. The UI checks cover label and callback limits and the established Home navigation. QF-178 owns general update admission and recovery after a polling-process crash. QF-179 here covers standalone review dispatch and settlement.

- **Named and changed test files** covered 846 cases across 38 files. The final run and its serial child-process checks passed 844. The two skipped tests, `test_the_env_example_carries_placeholders_for_the_forum_topics` and `test_settings_are_documented`, read the protected environment template.
- **Lint** ran `python scripts/lint_ratchet.py update` and `python scripts/lint_ratchet.py check` with the locked Ruff 0.17.5. The baseline fell from 8,119 to 8,108 findings. Every file and rule stayed at or below its previous count.
- **Test isolation** was checked after a scratch-runner exclusion misclassified a new checkout file as ignored. Removing the exclusion restored the repository's own Git ownership checks. All 19 cases in `test_qf111_runtime_never_writes_tracked.py` passed on rerun. The five real-data UNESCO cases also passed using a read-only copy of the public dataset.

## Direct-import results

The import-based selection exercised 156 of 156 additional test files. Across 4,385 selected cases, 4,173 passed, 69 were skipped, 0 failed and 143 had no result at the time limit. Each case is counted once across the runs and retries.

| Reason for a skip | Cases |
|---|---:|
| A test opens or creates a protected environment file | 61 |
| A release-info fixture creates a Git commit | 7 |
| A test needs a saved run fixture unavailable in the isolated checkout | 1 |

| Test file with work left | Cases without a result |
|---|---:|
| [test_freeze_cards_2026_11_04.py](../../../tests/test_freeze_cards_2026_11_04.py) | 110 |
| [test_qf88_accessibility_gates.py](../../../tests/test_qf88_accessibility_gates.py) | 27 |
| [test_carousel_content_2026_10_28.py](../../../tests/test_carousel_content_2026_10_28.py) | 5 |
| [test_qf115_startup_pool_count.py](../../../tests/test_qf115_startup_pool_count.py) | 1 |

The startup-pool case launches two Python writers alongside pytest. The two-process render limit stayed in effect. The remaining graphics cases reached the time box.

The exact outstanding node IDs and skip reasons are in the worktree’s `_scratch/g1-run/targeted-remaining.tsv`. The full suite belongs to the lander’s CI run.
