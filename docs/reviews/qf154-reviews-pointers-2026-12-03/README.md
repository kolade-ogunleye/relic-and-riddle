# QF-154: an empty Reviews points to what is related (2026-12-03)

**Reported by the operator:** development had an unapproved render, but 🎬 Reviews said only "No reviews are
waiting." The rule was right, since nothing awaited a decision, but the screen was a dead end. Two real cases:

- (a) a run that failed at the release gate: status `failed`, a "Blocked at the release gate" Needs-you item, no
  approval record. It cannot be approved below the bar, by design.
- (b) a finished dry run (`simulated`, auto-approved by development's auto-approve flag) older than the two-day
  post-candidate window (`post_candidates`). It left Reviews with no pointer, and its History page offered no
  Post for real.

**Change, all in `src/control.py`, topic-agnostic:**

- `reviews_pointers` adds short pointer lines after "No reviews are waiting." Only when something related exists;
  with nothing related the screen is unchanged, byte for byte.
  - `⛔ N blocked at the release gate · see 🔔 Needs you` plus the newest run's label, and a `⛔ Newest blocked run`
    button to its Details (`chist:<key>`, the callback the Needs-you item's own Details button uses). A run that
    stopped after rendering for another reason (failed or timed out with a video, no release-gate hold) reads
    `N stopped after rendering` (with `(G at the release gate)` when mixed) and the button `⛔ Newest stopped run`.
    The window is `RERENDER_HOURS` (48 h), the one the code already uses for late failures (the dashboard's
    Re-render). No new constant. The Details screen offers Make again at most, never Approve or Post.
  - `N earlier dry runs · in 📚 History` with a one-line reason, the newest three labels, then `and N more` (the
    dashboard's capped-list rule, `POINTER_SHOWN = 3`), and a `🚀 Newest dry run` button to its History page.
    The runs are counted from the same lists History shows (`history_runs`, now shared with `review_history`), so
    every run the pointer counts is in History.
- `history_details`: a finished dry run (`simulated` with a video) gets `🚀 Post for real` (`postreal:<key>`). That
  callback is the existing confirmation screen ("Post this for real?", then `✅ Yes, post it` → `promote:`). An
  approved or published run gets no such button.
- `POST_CANDIDATE_HOURS = 48` names the default of `post_candidates`. The window itself is unchanged.

**Not changed:** feature flags, auto-approve, anything that decides a review, the candidate window. No path approves
a render blocked below the bar. There is no new screen: the pointers reuse `chist:` and `chistory:`, which are already
in `telegram_ui.SCREENS`. Button labels are at most 21 characters, callback data at most 16 bytes, and there is one
🏠 per screen.

**Tests:** `tests/test_qf154_reviews_pointers_2026_12_03.py` (7, on temporary databases).

## Fix round (review FIX FIRST, 2026-12-03)

- **S2-1:** the blocked line says `see 🔔 Needs you` only when Needs you has an open `fail:<run>` or `gate:<run>`
  item for one of the counted runs (`notifications.has_open`). Otherwise it says `their Details say why`. The
  button still opens the newest run's Details.
- **S2-2 and the S3 cap (one rule):** "earlier dry runs" now means the finished dry runs History lists that are
  not among the post candidates Reviews lists. `post_candidates` now picks runs by when they finished, newest
  first: it filters by window and sorts by `updated_at`, where it used to stop at the first older row of the
  `created_at` order. Its window (48 h) and cap (3) are unchanged. A run re-rendered in place (old `created_at`,
  recent `updated_at`) is now a candidate, and a fourth candidate trails the list under the earlier-dry-runs
  pointer, so no finished render is in neither list.
- **S3-2:** a dry run's History page offers no Post for real when its own release-gate line failed.
- **S3-1:** the blocked pointer names up to three runs, then `and N more`, like the dry-run pointer.
- **S3-3:** the same pointers also trail a non-empty Reviews. They appear under the candidate list, and under the
  reviews-waiting list. That list shows no candidates, so all of History's dry runs are named there.
- History list pages are unchanged. No flags, decisions or windows change. Nothing approves a blocked run.

### Fix-round revert table

| Revert | Result | Failing tests |
|---|---|---|
| F1 'see Needs you' unconditional | 5 failed, 7 passed | a_failure_after_rendering_that_the_gate_did_not_hold_is_named_as_such, a_run_blocked_at_the_release_gate_is_pointed_to_with_its_details_and_no_approve, both_pointers_together, the_blocked_list_is_capped_at_three_then_and_n_more, the_pointers_trail_a_non_empty_reviews_list |
| F2a post_candidates stops at the first older row again | 1 failed, 11 passed | a_dry_run_rerendered_in_place_is_a_candidate_and_none_is_in_neither_list |
| F2b earlier dry runs by their own age test, not 'not a listed candidate' | 2 failed, 10 passed | a_fourth_candidate_trails_the_list_as_an_earlier_dry_run, the_pointers_trail_a_non_empty_reviews_list |
| F3 History Post for real despite a failed gate line | 1 failed, 11 passed | history_offers_no_post_for_real_where_its_release_gate_line_failed |
| F4 blocked pointer names only the newest | 2 failed, 10 passed | a_run_blocked_at_the_release_gate_is_pointed_to_with_its_details_and_no_approve, the_blocked_list_is_capped_at_three_then_and_n_more |
| F5a no pointers under the candidate list | 4 failed, 8 passed | a_dry_run_rerendered_in_place_is_a_candidate_and_none_is_in_neither_list, a_fourth_candidate_trails_the_list_as_an_earlier_dry_run, old_dry_runs_are_pointed_to_history, the_pointers_trail_a_non_empty_reviews_list |
| F5b no pointers under the reviews-waiting list | 1 failed, 11 passed | the_pointers_trail_a_non_empty_reviews_list |

## Revert table (first round)

First round: each change was reverted alone in `src/control.py`, and the new test file was run against it.

| Revert | Result | Failing tests |
|---|---|---|
| R1 creviews empty branch back to the bare line | 5 failed, 2 passed | a_failure_after_rendering_that_the_gate_did_not_hold_is_named_as_such, a_run_blocked_at_the_release_gate_is_pointed_to_with_its_details_and_no_approve, both_pointers_together, old_dry_runs_are_pointed_to_history, the_dry_run_list_is_capped_at_three_then_and_n_more |
| R2 History page without Post for real | 1 failed, 6 passed | history_offers_post_for_real_with_its_confirmation_for_an_old_dry_run |
| R3 no blocked/stopped runs found | 3 failed, 4 passed | a_failure_after_rendering_that_the_gate_did_not_hold_is_named_as_such, a_run_blocked_at_the_release_gate_is_pointed_to_with_its_details_and_no_approve, both_pointers_together |
| R4 blocked window ignored (any age) | 1 failed, 6 passed | nothing_related_keeps_the_plain_empty_screen |
| R5 release-gate hold not read | 3 failed, 4 passed | a_failure_after_rendering_that_the_gate_did_not_hold_is_named_as_such, a_run_blocked_at_the_release_gate_is_pointed_to_with_its_details_and_no_approve, both_pointers_together |
| R6 no earlier dry runs found | 3 failed, 4 passed | both_pointers_together, old_dry_runs_are_pointed_to_history, the_dry_run_list_is_capped_at_three_then_and_n_more |
| R7 dry-run age ignored (window not applied) | 1 failed, 6 passed | old_dry_runs_are_pointed_to_history |
| R8 list not capped | 1 failed, 6 passed | the_dry_run_list_is_capped_at_three_then_and_n_more |
| R9 dry-run pointer button removed | 3 failed, 4 passed | both_pointers_together, old_dry_runs_are_pointed_to_history, the_dry_run_list_is_capped_at_three_then_and_n_more |
| R10 blocked button removed | 3 failed, 4 passed | a_failure_after_rendering_that_the_gate_did_not_hold_is_named_as_such, a_run_blocked_at_the_release_gate_is_pointed_to_with_its_details_and_no_approve, both_pointers_together |

## Renders

Rendered by calling the command handler on temporary databases, at base `1cd045e1` and after the fix round. These are Telegram
HTML strings (`&quot;` is how the screen escapes the label's quotes), each followed by its buttons as
`[text] → callback_data`. The run labels show local times.

### Empty state

Before (1cd045e1):

```text
No reviews are waiting.

Buttons:
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

After:

```text
No reviews are waiting.

Buttons:
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

### Blocked only

Before (1cd045e1):

```text
No reviews are waiting.

Buttons:
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

After:

```text
No reviews are waiting.

⛔ 1 blocked at the release gate · their Details say why
  • &quot;The Dancing Plague&quot; · 03 Dec 13:05

Buttons:
  [⛔ Newest blocked run] → chist:1
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

### Old dry runs only

Before (1cd045e1):

```text
No reviews are waiting.

Buttons:
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

After:

```text
No reviews are waiting.

2 earlier dry runs · in 📚 History
<i>Not listed here as post candidates; Post for real is on each one's page.</i>
  • &quot;The Dancing Plague&quot; · 01 Dec 06:05
  • &quot;Claw of Archimedes&quot; · 30 Nov 23:05

Buttons:
  [🚀 Newest dry run] → chist:1
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

### Both

Before (1cd045e1):

```text
No reviews are waiting.

Buttons:
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

After:

```text
No reviews are waiting.

⛔ 1 blocked at the release gate · their Details say why
  • &quot;The Dancing Plague&quot; · 03 Dec 13:05

2 earlier dry runs · in 📚 History
<i>Not listed here as post candidates; Post for real is on each one's page.</i>
  • &quot;Claw of Archimedes&quot; · 01 Dec 06:05
  • &quot;Great Wall of Gorgan&quot; · 30 Nov 23:05

Buttons:
  [⛔ Newest blocked run] → chist:1
  [🚀 Newest dry run] → chist:2
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

### Six old dry runs

Before (1cd045e1):

```text
No reviews are waiting.

Buttons:
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

After:

```text
No reviews are waiting.

6 earlier dry runs · in 📚 History
<i>Not listed here as post candidates; Post for real is on each one's page.</i>
  • &quot;The Dancing Plague&quot; · 01 Dec 06:05
  • &quot;Claw of Archimedes&quot; · 30 Nov 23:05
  • &quot;Great Wall of Gorgan&quot; · 30 Nov 16:05
  • and 3 more

Buttons:
  [🚀 Newest dry run] → chist:1
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

### Post candidate with a blocked run and an older dry run (fix round)

Before (1cd045e1):

```text
🚀 <b>Post candidates</b> · finished dry runs of the last two days; each asks you to confirm.

1. &quot;Claw of Archimedes&quot; · 03 Dec 15:05

Buttons:
  [🚀 Post for real (1)] → postreal:2
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

After:

```text
🚀 <b>Post candidates</b> · finished dry runs of the last two days; each asks you to confirm.

1. &quot;Claw of Archimedes&quot; · 03 Dec 15:05

⛔ 1 blocked at the release gate · their Details say why
  • &quot;The Dancing Plague&quot; · 03 Dec 13:05

1 earlier dry run · in 📚 History
<i>Not listed here as post candidates; Post for real is on each one's page.</i>
  • &quot;Great Wall of Gorgan&quot; · 30 Nov 23:05

Buttons:
  [🚀 Post for real (1)] → postreal:2
  [⛔ Newest blocked run] → chist:1
  [🚀 Newest dry run] → chist:3
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

### History page of an old dry run (📚 → its number)

Before (1cd045e1):

```text
📄 <b>&quot;The Dancing Plague&quot; · 01 Dec 06:05</b>
Test run (not posted) · Run ID: <code>run_d0</code>

<b>How it did</b>
• self-audit: clean
• audience: no numbers yet (collected after publishing)

Buttons:
  [🏠 Dashboard] → cdash:
```

After:

```text
📄 <b>&quot;The Dancing Plague&quot; · 01 Dec 06:05</b>
Test run (not posted) · Run ID: <code>run_d0</code>

<b>How it did</b>
• self-audit: clean
• audience: no numbers yet (collected after publishing)

<b>Post for real</b>: a finished dry run. It asks you to confirm before anything is posted.

Buttons:
  [🚀 Post for real] → postreal:1
  [🏠 Dashboard] → cdash:
```
