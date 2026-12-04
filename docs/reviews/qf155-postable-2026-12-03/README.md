# QF-155: one check decides where Post for real is offered (2026-12-03)

**From the QF-154 round-2 review (S3-1, S3-2, S3-3).** After QF-154, History withheld 🚀 Post for real from a dry
run whose own release-gate line failed, but Reviews, the dashboard's single Post candidate and the Needs-you
candidate item still offered it. The dry-run pointer also said "Post for real is on each one's page", which was
false for that run. Nothing could post through it, because `promote_run` runs the live gate and refuses, but the
offer was false.

**Change, all in `src/control.py`, topic-agnostic:**

- `_postable(run)`: the run is `simulated`, has a video, and its own release-gate line did not fail
  (`_held_by_release_gate`, the reading History already used). It is the only rule for offering Post for real:
  - `post_candidates` filters on it. That feeds the Reviews candidate list, the dashboard's 🚀 Post for real, and
    `notice_conditions`' Post candidate item.
  - `history_details` offers Post for real on it. Its behaviour is the same as QF-154's guard; the two lists now
    agree by construction.
- The dry-run pointer. A held dry run stays listed there and is not called stopped. Why: its status is `simulated`
  (it finished), History lists it under ✅ Approved, and its page says "Test run (not posted)". Calling it stopped
  would contradict History, and leaving it out would bring back a finished render that is in neither list
  (QF-154 rule 2). Instead, the italic line only promises what is true:
  - none held: unchanged, "Post for real is on each one's page."
  - some held: "Post for real is on each one's page, except the N held by the release gate."
  - all held: "the release gate held it: its page says why." / "the release gate held them: their pages say why."
  - The button reads `📄 Newest dry run` when the newest is held, and `🚀 Newest dry run` otherwise.
- "Newest" buttons open the run that finished last. `stopped_after_render` and `earlier_dry_runs` sort by
  `updated_at` (else `created_at`), the stamp `post_candidates` already uses. The labels under them are in the
  same order. A label still carries the run's created time, so a run re-rendered in place can sit above a label
  with a later time (scenario E/F below: run_ok).
- Wording: "N earlier dry runs" becomes "N finished dry runs" on every Reviews page. Why every page, not only
  the reviews-waiting one: with held runs leaving the candidate list, a held run of the last two days now appears
  under the pointer on the empty and candidate pages too, and "earlier" would be false there as well. The italic
  "Not listed here as post candidates" still says why each is there.

**Unchanged:** flags, review decisions, the 48 h window, the cap of three, `POINTER_SHOWN`, `promote_run` and its
live gate. No approve path for a blocked run: the pointer buttons are `chist:` only. History list pages are
byte-identical (scenario C below, and every `chistory` page in the tests). A history details page changes for
no run: `_postable` gives the same answer as QF-154's guard.

**Tests:** `tests/test_qf155_postable_2026_12_03.py` (6 tests, revert table in its docstring; every fix
reverted on its own fails at least one). `tests/test_qf154_reviews_pointers_2026_12_03.py`: only "earlier dry
run" → "finished dry run" in 8 assertions.

## Renders, before (`89926dff`) and after

The reviewer's `sim_failgate`: s1 is `simulated`, created 2 h ago, with a failing `visual_checks` release report;
d1 is the same at 72 h. E adds run_ok, created 80 h ago, finished 1 h ago, passed. F adds a review waiting. The
same script ran on both trees with a temporary database (`tests/conftest.py`'s `db`); labels carry the time as
HH:MM.

### A. Reviews (s1 held, 2 h; d1 held, 72 h)

**Before**

```text
🚀 <b>Post candidates</b> · finished dry runs of the last two days; each asks you to confirm.

1. &quot;Topic 1&quot; (X) · 03 Dec 17:09

1 earlier dry run · in 📚 History
<i>Not listed here as post candidates; Post for real is on each one's page.</i>
  • &quot;Topic 2&quot; (X) · 30 Nov 19:09
```

Buttons: `🚀 Post for real (1)` → `postreal:1` | `🚀 Newest dry run` → `chist:2` | `📚 Review history` → `chistory:` | `🏠 Dashboard` → `cdash:`

**After**

```text
No reviews are waiting.

2 finished dry runs · in 📚 History
<i>Not listed here as post candidates; the release gate held them: their pages say why.</i>
  • &quot;Topic 1&quot; (X) · 03 Dec 17:09
  • &quot;Topic 2&quot; (X) · 30 Nov 19:09
```

Buttons: `📄 Newest dry run` → `chist:1` | `📚 Review history` → `chistory:` | `🏠 Dashboard` → `cdash:`

### B. Dashboard: its lines naming Post or candidate, and its Post for real buttons

**Before**

```text
🚀 <b>Post candidate</b>
🗓 Posting: next free Reel slot Fri 04 Dec 12:00 EST · nothing waiting to post
```

Buttons: `🚀 Post for real` → `postreal:1`

Needs-you candidate items: `['cond:candidate:run_s1']`

**After**

```text
🗓 Posting: next free Reel slot Fri 04 Dec 12:00 EST · nothing waiting to post
```

Buttons: none offering Post for real

Needs-you candidate items: `[]`

### C. History list, page 1

Before and after: identical.

```text
📚 <b>Review history</b> · 0 blocked · 2 approved
Tap a number for its reasons, its checks and, once posted, its audience.

✅ <b>Approved</b> · passed, with its self-audit
1. &quot;Topic 1&quot; (X) · 03 Dec 17:09 · test run (not posted)
    <i>self-audit clean</i>
2. &quot;Topic 2&quot; (X) · 30 Nov 19:09 · test run (not posted)
    <i>self-audit clean</i>
```

Buttons: `1` → `chist:1` | `2` → `chist:2` | `🏠 Dashboard` → `cdash:`

### D. History details: run_s1

Before and after: identical.

```text
📄 <b>&quot;Topic 1&quot; (X) · 03 Dec 17:09</b>
Test run (not posted) · Run ID: <code>run_s1</code>

<b>How it did</b>
• self-audit: clean
• release gate: visual_checks: beat 2: caption clipped at the edge
• audience: no numbers yet (collected after publishing)
```

Buttons: `🏠 Dashboard` → `cdash:`

### D. History details: run_d1

Before and after: identical.

```text
📄 <b>&quot;Topic 2&quot; (X) · 30 Nov 19:09</b>
Test run (not posted) · Run ID: <code>run_d1</code>

<b>How it did</b>
• self-audit: clean
• release gate: visual_checks: beat 2: caption clipped at the edge
• audience: no numbers yet (collected after publishing)
```

Buttons: `🏠 Dashboard` → `cdash:`

### E. Reviews with run_ok (created 80 h ago, finished 1 h ago, passed)

**Before**

```text
🚀 <b>Post candidates</b> · finished dry runs of the last two days; each asks you to confirm.

1. &quot;Topic 3&quot; (X) · 30 Nov 11:09
2. &quot;Topic 1&quot; (X) · 03 Dec 17:09

1 earlier dry run · in 📚 History
<i>Not listed here as post candidates; Post for real is on each one's page.</i>
  • &quot;Topic 2&quot; (X) · 30 Nov 19:09
```

Buttons: `🚀 Post for real (1)` → `postreal:3` | `🚀 Post for real (2)` → `postreal:1` | `🚀 Newest dry run` → `chist:2` | `📚 Review history` → `chistory:` | `🏠 Dashboard` → `cdash:`

**After**

```text
🚀 <b>Post candidates</b> · finished dry runs of the last two days; each asks you to confirm.

1. &quot;Topic 3&quot; (X) · 30 Nov 11:10

2 finished dry runs · in 📚 History
<i>Not listed here as post candidates; the release gate held them: their pages say why.</i>
  • &quot;Topic 1&quot; (X) · 03 Dec 17:09
  • &quot;Topic 2&quot; (X) · 30 Nov 19:09
```

Buttons: `🚀 Post for real (1)` → `postreal:3` | `📄 Newest dry run` → `chist:1` | `📚 Review history` → `chistory:` | `🏠 Dashboard` → `cdash:`

### F. Reviews waiting, with those dry runs

**Before**

```text
🎬 <b>Reviews waiting</b> · 1
Tap a number to get that review card again at the bottom of the chat, with its video.

1. &quot;Topic 1&quot; (X) · 03 Dec 18:09

3 earlier dry runs · in 📚 History
<i>Not listed here as post candidates; Post for real is on each one's page.</i>
  • &quot;Topic 1&quot; (X) · 03 Dec 17:09
  • &quot;Topic 2&quot; (X) · 30 Nov 19:09
  • &quot;Topic 3&quot; (X) · 30 Nov 11:09
```

Buttons: `1` → `resend:4` | `🚀 Newest dry run` → `chist:1` | `📚 Review history` → `chistory:` | `🏠 Dashboard` → `cdash:`

**After**

```text
🎬 <b>Reviews waiting</b> · 1
Tap a number to get that review card again at the bottom of the chat, with its video.

1. &quot;Topic 1&quot; (X) · 03 Dec 18:10

3 finished dry runs · in 📚 History
<i>Not listed here as post candidates; Post for real is on each one's page, except the 2 held by the release gate.</i>
  • &quot;Topic 3&quot; (X) · 30 Nov 11:10
  • &quot;Topic 1&quot; (X) · 03 Dec 17:09
  • &quot;Topic 2&quot; (X) · 30 Nov 19:09
```

Buttons: `1` → `resend:4` | `🚀 Newest dry run` → `chist:3` | `📚 Review history` → `chistory:` | `🏠 Dashboard` → `cdash:`
