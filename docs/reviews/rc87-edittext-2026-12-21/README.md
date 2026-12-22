# rc87 lane: Edit text checks only what changed; every refused claim shown; disputed readings

Branch `claude/rc87-edittext`, base `v1.0.0-rc86` (0c5bb150).

## Defects (production, 21 Dec, a review of a hilltop-city run)

- **A.** Edit text replaced the Reel caption and re-ran both fact checks over the whole public copy. The checker is
  stricter and not deterministic, so the second edit was refused for three "untraceable" claims, the first being the
  unchanged opening line, which had passed at generation.
- **B.** The refusal was cut at 500 characters (`main.edit_copy`), and the review panel then cut it at 300
  (`ReviewPanel._edit_result`). Only the first refused claim was ever shown, and none was kept.
- **C.** The run's fact sheet held two conflicting readings of one set of carvings: war prisoners in some quotes,
  founding participants and chiefs in another. Neither was marked. The caption writer took one reading, the
  narration the other, and the checker refused the caption as contradicting the other fact.

## Root cause

- **A.** `edit_copy` called `_verify_final_copy(payload, topic)`, which runs `trace_check.check` and
  `evidence_check` on `surfaces(payload)`: every surface, every sentence. The copy's existing signed review (its
  `fact_review` check record) was never consulted, so a sentence's verdict depended on which check judged it last.
- **B.** The checkers return one summary string (`"N untraceable claim(s): 'c1' (...); 'c2' (...)"`). The edit
  reply sliced it to `[:500]`, and the panel notice clipped the whole reply to 300. No structured list existed to show
  or store.
- **C.** `fact_sheet.build` marks a fact `disputed` only when the writer says so for its own quotes, or when the
  automatic weak-source rule applies (dates and measures). Nothing let the writer say "these two facts are
  conflicting readings of one thing", and nothing held the copy to that. `anniversaries.py` already honours
  `disputed`, but the sheet never set it for a conflict between two facts.

## What changed

| File | What |
|---|---|
| `src/trace_check.py` | `edit_scope(approved, payload)`: the (surface, sentence) pairs an edit changed or added, matched by normalised text on the same surface. A headline (title, YouTube title, cover) is one unit. Removed or moved text gives `[]`; a change outside Edit text's surfaces gives `None` (full check). `check()`/`evidence_check()` take `only=`: they judge those sentences, give the rest of the copy as `<checked_copy>` context (user prompt only, so the rules fingerprint does not change), and skip questions. The number check and headline gate run on the changed sentences; the caption's headline is checked only when its first line changed. `Findings` (a `str` carrying each finding) and `FactCheckRefused` (a `ValueError` with `findings`). `disputed_readings()`: the deterministic gate for conflicting readings, run in `check()` (every surface) and `check_act()`. |
| `main.py` | `_edit_review()`: an edit is scoped only when the copy before it carries a current, signed, passing review on the same sheet file (`checked_fact_review` plus the sheet path). Otherwise the whole copy is checked, as before. `_verify_final_copy(..., approved=None)`: in scope, it judges the changed sentences only, or none when nothing new was written. It then signs a new record whose audits are the edit's plus the prior review's, whose summary says the unchanged copy keeps its review (prior fingerprint), and whose model is the prior one when no checker ran. Refusals raise `FactCheckRefused`. `edit_copy` passes the approved copy. On a refusal it keeps every claim with the run and replies with all of them. |
| `src/edit_refusal.py` (new) | The reply: a first line that stands on its own, then one bullet per claim. A claim is clipped to 200 characters and its reason to 160, each marked "…". Claims past 3,500 characters are counted ("…and N more: all N are kept with the run"), never cut mid-claim. Storage is `edit_refused.json` beside the run, keyed to the review revision. Panel blocks come from that file. |
| `src/review_panel.py` | The Posts page lists the kept refusal for the current revision (paged by `paginate`). The notice after an edit is the reply's text before its list, not the reply cut at 300. |
| `src/fact_sheet.py`, `src/models.py` | `DraftFact.conflicts_with`, and the writer is told to use it for conflicting readings. `mark_conflicts()` marks both kept facts `disputed`, gives each `conflicts_with` and a `dispute_note`, and adds a reading hedge ("one reading holds that …; interpretations differ.") when the writer gave none. `as_prompt` adds `[CONFLICTS with Fx: never state either reading as settled]`. `FACT_SCHEMA_VERSION` 3 → 4. |
| `src/script_engine.py` | MANDATORY HEDGES names a conflicting reading and how to say it. |
| `tests/test_rc87_edit_text_scope.py` (new) | 18 tests, listed below. |
| 6 test files | Stubs of `_verify_final_copy` accept the new keyword (`**kw`): `test_b1209_l3_batch_slot`, `test_qf165_review_input`, `test_qf42_credit_lines`, `test_telegram_release_safety` (4 stubs), `test_tg_g1_round3_2026_12_05`. |
| `.github/ruff_baseline.json` | Lowered: `src/trace_check.py` E501 34→32 and UP006 25→12 (the touched signatures now use built-in generics). The recorded ruff version is now the lock's 0.17.5. |

## The gate for conflicting readings (deterministic)

For each fact with `conflicts_with`, the gate takes the content words that only that reading has: words of at least
4 letters, stemmed, with stop words and hedge words removed. A sentence states the reading flatly when it has two of
those words (or the reading's single one), has no hedge wording, and is not a question. Hedge wording is
`narrative_hedges.markers`, or a reading phrase: "thought to", "interpreted as", "interpretations differ", "may",
"one reading", "some scholars", and similar. Such a sentence is refused with the other reading named. Sheets with no
`conflicts_with` give no finding, so every existing sheet and booking is unaffected.

## Measurements

- The rc87 behaviours were run against the base code with base-only APIs, using a scratch test that is not
  committed. All three fail on 0c5bb150 for the defect itself:
  - A: the edit is refused for the unchanged opening line.
  - B: the reply holds one claim (the 500-character cut).
  - C: a definite reading passes.
  On the tip, A and B pass. C passes only with a sheet whose conflict is marked; see deviations.
- New tests: 18 passed.
- Touched and importing tests: 276 files, 7,831 tests (every test file touched, plus every file that imports
  `main`, `trace_check`, `fact_sheet`, `models`, `script_engine`, `review_panel` or `edit_refusal`), run with 16
  workers.
  - Local time zone: 7,698 passed, 13 skipped and 6 failed in the main run. The 116 tests it did not reach before
    its time limit (6 files, run whole) gave 1,144 passed and 3 skipped. Of the 6 failures:
    - `test_empirical_claims::test_open_historical_debate_untraced_passes_check` was caused by the first commit. The
      second commit fixes it, and the file then passes 8 of 8.
    - 3 in `test_qf179_standalone_review` were load timing: the file passes 7 of 7 when run again on the tip.
    - `test_carousel_window_2026_11_03::…[02Nov-Mon09]` passes alone on both base and tip.
    - `test_tg_g5_intake::test_f4_a_wait_on_an_undelivered_review_ends_without_reminder_or_timeout` also fails
      alone on 0c5bb150 in the local zone, so it was failing before this change. It passes under TZ=UTC0.
  - TZ=UTC0: 7,797 passed, 14 skipped, 5 failed and 1 error, with 17 tests not reached before the time limit.
    Those 6 tests and the 5 files that held the unreached tests were run again (9 files, 274 tests): 273 passed,
    and every one of the 6 passed. The 1 failure was a different test in a file run again,
    `test_tg_g1_fix_2026_12_05::test_s1_2_…`, which waits 10 s on a review-video thread under load. Run alone under
    TZ=UTC0, that file passes 33 of 33.
- Lint: `scripts/lint_ratchet.py check` OK. `scripts/lint_ratchet.py pyright` gives 0 errors on the 20 new modules,
  including `src/edit_refusal.py`.

## Tests: which fail before the change and pass after

| Test | Before | After |
|---|---|---|
| `test_an_edit_judges_only_the_sentence_it_changed_and_keeps_the_unchanged_opening_s_verdict` | refused for the opening | passes; the record is current and signed, and the prior audits are carried |
| `test_an_edit_that_only_removes_a_sentence_asks_no_checker` | both checkers called | none called |
| `test_a_copy_with_no_current_review_is_checked_whole` | (guard) | the whole copy is checked |
| `test_edit_scope_is_by_sentence_on_the_same_surface_and_a_headline_is_one_unit`, `test_an_edit_scoped_check_skips_questions_and_judges_the_rest_with_the_copy_as_context` | new API | pass |
| `test_three_refused_claims_are_all_shown_whole_and_kept_with_the_run` | one claim, cut at 500; nothing kept | three claims, each whole and marked; kept; listed on Posts for this revision only |
| `test_a_long_list_is_counted_past_the_message_room_never_cut_mid_claim`, `test_the_panel_notice_is_the_refusal_s_line_not_its_list_cut_at_300` | notice cut at 300 | the first line, whole |
| `test_conflicting_readings_are_both_marked_disputed_with_a_note`, `test_a_reading_whose_other_side_was_not_kept_stands_as_it_is` | no marking | both disputed, with a note and hedges |
| `test_a_definite_reading_is_refused_and_a_hedged_one_accepted` (6 cases), `test_a_documentary_act_is_held_to_the_same_rule`, `test_a_sheet_with_no_conflict_refuses_nothing_new` | definite reading passes | refused; hedged, question and unrelated sentences pass |

## Deviations and open risks

1. **Conflicts are found when the sheet is built.** The fact-sheet writer flags a conflict (`conflicts_with`), and
   the code then marks both facts and enforces the rule deterministically. Sheets built before this change carry no
   flag, so the production run's existing sheet is unchanged until it is rebuilt (60-day age, or a fresh research).
   No deterministic text rule can say that two arbitrary statements conflict. A reading whose counterpart the sheet
   rules drop stands as it is.
2. **What a scoped edit's record says.** The record is still one signed check record per checker over the new
   public fingerprint. Its audits are the edit's plus the prior review's (including claims from removed sentences),
   and its summary says the unchanged copy keeps its review and gives the prior fingerprint. A reviewer should decide
   whether the gate's "check ran on this copy" wording needs to change.
3. **No partial check without a trusted prior review.** With no FACT_RECORD_KEY, a stale review (rules or sheet
   changed) or another sheet file, the whole copy is checked as before. On development without a key, every edit is
   a full check.
4. **Changed sentences are judged with context.** A changed sentence is judged with the rest of the copy as context,
   so a pronoun can be resolved. The checker could still list a context claim despite the instruction; that claim
   would then be judged. This is narrower than before, but not zero.
5. **The reading gate is a word-overlap rule.** A reading phrased with none of its own words is left to the LLM
   checker, which already marks a dropped hedge on a DISPUTED fact as "overstated". A hedge word anywhere in the
   sentence ("may") clears it.
6. **The refusal file.** `edit_refused.json` is written in the run folder. A later successful edit bumps the review
   revision, so a stale refusal is not shown.
