# QF-156: History tells the truth about held runs (2026-12-03)

**From the QF-155 review (S2-1, S3-1, S3-2, S3-3).** History listed a dry run its own release report held under
"✅ Approved · passed, with its self-audit" and counted it "approved", while its details page and, since QF-155,
Reviews said the release gate held it. A typed `/post <run>` or an old `postreal:` button still opened "Post this
for real?" for such a run. The Reviews pointer did not say which listed run was held, and its labels showed the
created time in lists ordered by finish time.

**Change, all in `src/control.py`, topic-agnostic:**

- `_gate_problems(run)`: the failed lines of the run's release report, read as History's details page reads them.
  `_held_by_release_gate` (and so `_postable`) now use it, and `_gate_line` joins the first three for the
  `postreal` refusal.
- History (`review_history`): a `simulated` or `approved` run whose gate failed goes in its own group,
  "⛔ Held by the release gate · finished, not posted: its own checks failed", between ⛔ Not posted and ✅ Approved.
  Its note is its first gate line. The header counts it as "N held", and "N approved" no longer includes it.
  When no run is held, the list page is unchanged: there is no held group and no "held" count. `history_runs` is
  unchanged, so the Reviews pointer still counts what History lists.
- `postreal` (button or typed `/post`): a held run, or a run without a video, gets "🚀 Not offered for posting",
  one line saying why, and 📄 Details (`chist:`) and 🏠. It has no Post button. A run that passes still gets the
  same confirmation as before. `promote_run`'s live gate is unchanged and stays the last guard.
- Reviews pointer (dry runs): a held run's label ends "· held". When the cap hides runs, the closing line says
  how many of them are held ("and 2 more, 1 held").
- `finish_label`: the lists ordered by finish time are the two pointer lists and the Reviews candidate list. In
  them, a run that finished 2 h or more after it was created (re-rendered or resumed in place) shows both times,
  "30 Nov 05:00 → 03 Dec 03:00". Every other run keeps its created label, the same label History, its details page
  and "Post this for real?" show. This follows the lander ruling of 2026-12-03; the first version showed the
  finish time alone. The lists stay ordered by finish time, so two runs a few minutes apart can appear slightly
  out of created order, which the ruling accepts.

Not changed: flags, review decisions, windows, caps, `promote_run`, the approve path, the details page, the
dashboard, Needs you. No new callback prefix (`chist:` only). The longest new label is "📄 Details", and each
screen has one 🏠.

## Scenario (rendered on a fixed clock, 03 Dec 18:00 UTC; times in the bot's zone)

| Run | Status | Created | Finished | Release report |
|-----|--------|---------|----------|----------------|
| ok | simulated | 3 h ago | same | none |
| held_new | simulated | 2 h ago | same | fails (visual_checks) |
| appr | approved | 30 h ago | same | fails |
| rerendered | simulated | 80 h ago | 10 h ago | none |
| held_old, held_x, held_y | simulated | 70, 90, 110 h ago | same | fails |
| old_ok | simulated | 100 h ago | same | none |
| rej | rejected | 5 h ago | same | none |

Before is the base (`cba915f3`); after is this commit. Run keys print as numbers (`chist:2`).

## 1. History list, page 1

Before:
```
📚 Review history · 1 blocked · 8 approved · page 1 of 2

⛔ Not posted · rejected by you, stopped by a check, or cancelled
1. "Topic 2" (X) · 03 Dec 08:00 · rejected
    no reason recorded · can be made again

✅ Approved · passed, with its self-audit
2. "Topic 2" (X) · 03 Dec 11:00 · test run (not posted)
    self-audit clean
3. "Topic 1" (X) · 03 Dec 10:00 · test run (not posted)
    self-audit clean
4. "Topic 3" (X) · 02 Dec 07:00 · approved
    self-audit clean
5. "Topic 2" (X) · 30 Nov 15:00 · test run (not posted)
    self-audit clean
[1] [2] [3] [4] [5] · [▶] · [🏠 Dashboard]
```

After:
```
📚 Review history · 1 blocked · 5 held · 3 approved · page 1 of 2

⛔ Not posted · rejected by you, stopped by a check, or cancelled
1. "Topic 2" (X) · 03 Dec 08:00 · rejected
    no reason recorded · can be made again

⛔ Held by the release gate · finished, not posted: its own checks failed
2. "Topic 2" (X) · 03 Dec 11:00 · test run (not posted)
    release gate: visual_checks: beat 2: caption clipped at the edge
3. "Topic 3" (X) · 02 Dec 07:00 · approved
    release gate: visual_checks: beat 2: caption clipped at the edge
4. "Topic 2" (X) · 30 Nov 15:00 · test run (not posted)
    release gate: visual_checks: beat 2: caption clipped at the edge
5. "Topic 3" (X) · 29 Nov 19:00 · test run (not posted)
    release gate: visual_checks: beat 2: caption clipped at the edge
[1] [2] [3] [4] [5] · [▶] · [🏠 Dashboard]
```

Page 2, after: item 6 is the last held run (held_y, 28 Nov 23:00), followed by ✅ Approved with ok (03 Dec 10:00),
rerendered (30 Nov 05:00) and old_ok (29 Nov 09:00), all "self-audit clean". The number buttons open the same runs
that the numbers name. When no run is held, the page is the same as the base (`test_history_does_not_call_a_held_run_approved`).

## 2. A held run's details page (unchanged)

Before and after:
```
📄 "Topic 2" (X) · 03 Dec 11:00
Test run (not posted) · Run ID: run_held_new

How it did
• self-audit: clean
• release gate: visual_checks: beat 2: caption clipped at the edge
• audience: no numbers yet (collected after publishing)
[🏠 Dashboard]
```
The approved-status run (appr) is the same apart from its status, "Approved". Neither page offers Post for real.

## 3. postreal for a held run (button or typed `/post`)

Before (held_new; appr was the same):
```
🚀 Post this for real?

"Topic 2" (X) · 03 Dec 11:00

It will be booked into the next free posting slot (Stories after it, the carousel in its next slot) on
Facebook, Instagram and YouTube, after the release checks run in live mode. ...
[✅ Yes, post it] · [⚡ Post now instead] · [🏠 Dashboard]
```

After:
```
🚀 Not offered for posting

"Topic 2" (X) · 03 Dec 11:00

The release gate held this run: visual_checks: beat 2: caption clipped at the edge
[📄 Details → chist:2] · [🏠 Dashboard]
```
The run that passes (ok) still gets "Post this for real?" with `promote:` and `postnow:`, the same as before.

## 4. Reviews: candidate list and dry-run pointer

Before:
```
🚀 Post candidates · finished dry runs of the last two days; each asks you to confirm.

1. "Topic 1" (X) · 03 Dec 10:00
2. "Topic 1" (X) · 30 Nov 05:00

5 finished dry runs · in 📚 History
Not listed here as post candidates; Post for real is on each one's page, except the 4 held by the release gate.
  • "Topic 2" (X) · 03 Dec 11:00
  • "Topic 2" (X) · 30 Nov 15:00
  • "Topic 3" (X) · 29 Nov 19:00
  • and 2 more
[🚀 Post for real (1)] · [🚀 Post for real (2)] · [📄 Newest dry run] · [📚 Review history] · [🏠 Dashboard]
```

After:
```
🚀 Post candidates · finished dry runs of the last two days; each asks you to confirm.

1. "Topic 1" (X) · 03 Dec 10:00
2. "Topic 1" (X) · 30 Nov 05:00 → 03 Dec 03:00

5 finished dry runs · in 📚 History
Not listed here as post candidates; Post for real is on each one's page, except the 4 held by the release gate.
  • "Topic 2" (X) · 03 Dec 11:00 · held
  • "Topic 2" (X) · 30 Nov 15:00 · held
  • "Topic 3" (X) · 29 Nov 19:00 · held
  • and 2 more, 1 held
[🚀 Post for real (1)] · [🚀 Post for real (2)] · [📄 Newest dry run] · [📚 Review history] · [🏠 Dashboard]
```
Candidate 2 was re-rendered in place: it was created on 30 Nov and finished on 03 Dec, which is why it is listed
second. The buttons are unchanged.

## Tests

`tests/test_qf156_history_truth_2026_12_03.py` (4 tests; the revert table is in its docstring). The two label
assertions in `tests/test_qf155_postable_2026_12_03.py` now expect finish-time labels (dated note in the test).
