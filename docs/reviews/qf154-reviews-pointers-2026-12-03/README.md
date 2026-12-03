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

## Revert table

Each change was reverted alone in `src/control.py`, and the new test file was run against it.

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

Rendered by calling the command handler on temporary databases, at base `1cd045e1` and after. These are Telegram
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

⛔ 1 blocked at the release gate · see 🔔 Needs you
  • &quot;The Dancing Plague&quot; · 03 Dec 11:24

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
<i>Past the two-day window for post candidates; Post for real is on each one's page.</i>
  • &quot;The Dancing Plague&quot; · 01 Dec 04:24
  • &quot;Claw of Archimedes&quot; · 30 Nov 21:24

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

⛔ 1 blocked at the release gate · see 🔔 Needs you
  • &quot;The Dancing Plague&quot; · 03 Dec 11:24

2 earlier dry runs · in 📚 History
<i>Past the two-day window for post candidates; Post for real is on each one's page.</i>
  • &quot;Claw of Archimedes&quot; · 01 Dec 04:24
  • &quot;Great Wall of Gorgan&quot; · 30 Nov 21:24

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
<i>Past the two-day window for post candidates; Post for real is on each one's page.</i>
  • &quot;The Dancing Plague&quot; · 01 Dec 04:24
  • &quot;Claw of Archimedes&quot; · 30 Nov 21:24
  • &quot;Great Wall of Gorgan&quot; · 30 Nov 14:24
  • and 3 more

Buttons:
  [🚀 Newest dry run] → chist:1
  [📚 Review history] → chistory:
  [🏠 Dashboard] → cdash:
```

### History page of an old dry run (📚 → its number)

Before (1cd045e1):

```text
📄 <b>&quot;The Dancing Plague&quot; · 01 Dec 04:24</b>
Test run (not posted) · Run ID: <code>run_d0</code>

<b>How it did</b>
• self-audit: clean
• audience: no numbers yet (collected after publishing)

Buttons:
  [🏠 Dashboard] → cdash:
```

After:

```text
📄 <b>&quot;The Dancing Plague&quot; · 01 Dec 04:24</b>
Test run (not posted) · Run ID: <code>run_d0</code>

<b>How it did</b>
• self-audit: clean
• audience: no numbers yet (collected after publishing)

<b>Post for real</b>: a finished dry run. It asks you to confirm before anything is posted.

Buttons:
  [🚀 Post for real] → postreal:1
  [🏠 Dashboard] → cdash:
```
