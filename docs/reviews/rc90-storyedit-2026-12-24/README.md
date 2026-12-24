# rc90 storyedit: Edit text changes the words on the drawn Stories

Base: 5618fc53. Affects both bots (`main.py daemon` on production, `main.py bot` in development).

## Root cause

A Story's words are drawn once, while the episode is made. Edit text reached only what is typed into a post (title,
caption, carousel caption, first comment), so a wrong line on a Story needed Regenerate: voice, music and pictures
again, and one of the two new versions. The words also passed the fact check because each surface is traced to the fact
sheet on its own: nothing asked whether a Story says what the narration denies.

## What it does now

`src/story_edit.py` (new) holds the fields, the rules, the redraw and the swap. `main.edit_copy` stays the one path.

1. **Fields.** `story 1 small heading`, `line 1`, `line 2`, `sentence`, and the same for Story 2, one a line. Offered:
   the frames `release.story_frames` posts (hook and reveal). The script's third slide is the poll's and is never
   drawn, so it is not offered. In the review panel, Edit text has a "Story text" button that sends the block; on the
   older card the fields are in the template, or on a second card of their own when the first would pass 3,900
   characters. A mistyped Story label is refused; it never becomes the caption.
2. **Protections, in this order.** The script's rules for a Story slide (ask or clickbait, banned phrases, three body
   lines, a whole sentence); the real layout (fit, characters no font draws); the pre-draw figure gate (number, unit,
   hedge, range); the credits; the measured Story audit; then the edit's one fact check, on the changed sentences only
   (`trace_check.edit_scope` now reads Stories, each frame on its own). Words that cannot be drawn cost no check. A
   refusal says why, changes nothing, and is kept for the Posts page (`edit_refusal`, `drawn`).
3. **Redraw.** `MultiFormatGenerator._draw_story_set` is the body of the existing Story function, now called by the run
   and by the edit. The edit takes each frame's photo from its own layout record. The two frames share one title size
   and one kicker step, so changing Story 1 can also change the size on Story 2.
4. **Swap.** The set is drawn in a folder beside `stories/`; two renames and the database's compare-and-set commit put
   it in place. A journal written first lets `settle` finish or undo a swap a stopped process left, before a review is
   sent again or its wait resumes. One edit of a run at a time, across processes.
5. **Binding.** The commit raises the revision and clears the card, as every edit does; the review fingerprint reads the
   new frames, the new delivery shows them, and an older Approve is refused.
6. **When.** Only while the review waits. Approved, booked and posted episodes are refused, each in its own words. Undo
   approval returns the review to waiting with a new revision, so it is edited like any other (`db.undo_review_decision`).
7. **Stale findings.** The old frames' findings leave the run's audit record and the measured checks run on the new ones.
   The model look at the frames is not run again: the reply asks the owner to look at them under Pictures.

### Second part: a headline that says what the narration denies

Where consistency is checked: `trace_check.check` (the first fact check, one model call over the whole copy) and
`surface_disagreements` (depictions only, advisory). The first already receives the narration and every Story, cover
and title line, so its prompt now asks it to mark such a line "contradicts" (`SELF_CONSISTENCY_NOTE`). No new call.

The rule is in the prompt and not in `SYSTEM`: every stored fact review is signed under a fingerprint of `SYSTEM`, so
changing it would unsign booked episodes, and unsign new ones after a rollback. A test pins that fingerprint to
5618fc53's. Not measured: how often the live model applies it, or refuses a line it should not (that needs paid calls).

## Evidence

![Story 1 before and after, half size](story1-before-after.jpg)

One run of the read-only production sample, copied to a scratch folder, its Stories first drawn in today's design, then
line 1 and line 2 of Story 1 changed through `edit_copy`. Sockets blocked; the fact check was replaced by a stand-in.

| SHA-256 of the run's files | Count |
|---|---|
| Before / after | 83 / 83 |
| Unchanged | 78 |
| Changed | 5 |

Changed: `stories/story_01_hook.jpg`, `stories/layout.json`, `stories/still_layout.json`, and the two records every text
edit rewrites, `script_metadata.json` and `release_report.json`. Unchanged: the master, the voice, the music, all five
covers and tiles, both carousel copies, the graphics, and Story 2.

**Eight sample runs** (made October to November, before today's design), edited the same way in scratch copies:

| Result | Runs | What happened |
|---|---|---|
| Edited | 5 | 73 to 87 files unchanged; only the Story files and the two records changed. In one, the shared title size also changed Story 2 |
| Refused, correctly | 1 | "73 DAYS / UNDER SIEGE": the facts give the figure as an estimate. Only `edit_refused.json` was added |
| Refused, wrongly | 1 | The old frame already lacked a credit that fits, and the edit was blamed for it. Fixed: only a credit the new set loses is refused; the release gate holds the rest |
| Not tried | 1 | Today's figure gate refuses the run's own old words, so there was no "before" in today's design |

An edit took 50 to 70 seconds here, on a workstation at about 90% load, of which about 30 were the drawing.

**Same rules, same bytes.** A test edits a line, puts the old words back, and gets the run's first frames byte for byte.

**Rollback.** A run edited here was opened with the code of 5618fc53: the same review fingerprint, a current signed fact
review, two Stories booked and simulated as posted, the edited line on the frame, and the old single-frame redraw works.

**Tests.** `tests/test_rc90_story_edit.py` (37). The edit, review, Story, figure-gate and fact-check files (55 files,
1,511 tests): local time 1,508 passed, 1 failed, 2 skipped by existing conditions; the failure was two missing rows in the drawn-figure
inventory, added since, and that test passes. UTC: 1,509 passed, 2 skipped. Not run: the other 408 test files that import a changed
module, most of them only through `main.py`; the workstation was shared and a full pass would have taken hours.


## Limits

- A run whose frames have no layout record, or whose photo is gone, offers no Story text or says so; Regenerate remains.
- A later Regenerate that keeps the script starts from the script as first verified, so a Story edit is not carried over.
  This was already so for a title or caption edit.
- Deviation: the owner sees the hedge the figure gate adds ("ABOUT 280 FT") only in the reply and the picture; the copy
  keeps the words as typed, as at generation.
