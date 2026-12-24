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
   and by the edit. The edit takes each frame's photo from its own layout record and draws the changed frame at the
   set's recorded kicker step and at most its recorded title size (a longer line steps down, as at generation, so the
   two titles can differ in size: accepted by the lander); the other frame is copied byte for byte. Only when the words do not fit so
   are both drawn again at one new size, and the owner is told before the new card.
4. **Swap.** The set is drawn in a folder beside `stories/`; two renames and the database's compare-and-set commit put
   it in place. A journal written first lets `settle` finish or undo a swap a stopped process left, before a review is
   sent again or its wait resumes, and only while the review waits. One edit of a run at a time, across processes. The
   review is read again just before the swap. A set that is not whole binds nothing: no delivery, no approval.
5. **Binding.** The commit raises the revision and clears the card, as every edit does; the review fingerprint reads the
   new frames, the new delivery shows them, and an older Approve is refused.
6. **When.** Only while the review waits. Approved, booked and posted episodes are refused, each in its own words. Undo
   approval returns the review to waiting with a new revision, so it is edited like any other (`db.undo_review_decision`).
7. **Beside the panel.** The bot answers all updates on one thread, so an edit from the review panel held up every
   other tap until it was checked. Every panel edit now runs as a job, one at a time for a review: the panel answers at
   once, its Summary button works, and the edit's answer is said wherever the owner is by then.
8. **Stale findings.** The old frames' findings leave the run's audit record and the measured checks run on the new ones.
   The model look at the frames is not run again: the reply asks the owner to look at them under Pictures.

### Second part: a headline that says what the narration denies

Where consistency is checked: `trace_check.check` (the first fact check, one model call over the whole copy) and
`surface_disagreements` (depictions only, advisory). The first already receives the narration and every Story, cover
and title line, so its prompt now asks it to mark such a line "contradicts" (`SELF_CONSISTENCY_NOTE`). No new call.

The rule is in the prompt and not in `SYSTEM`: every stored fact review is signed under a fingerprint of `SYSTEM`, so
changing it would unsign booked episodes, and unsign new ones after a rollback. A test pins that fingerprint to
5618fc53's.

**Not measured; needs a live trial (paid calls, not run here).** Each case on both checkers' chain as configured:

1. True contradictions caught: on a whole script, and on an edit, counted apart.
2. Sound titles, covers and Stories refused.
3. Lines it must spare: a line that itself shows a belief as a belief or corrects it, questions, superlatives, and
   "nobody knows" over a narration that gives views or estimates. A bare myth stated as true is not spared, also when
   the narration goes on to correct it: count what that costs in hooks.
4. Rewrites a script costs, with the rule and without it.
5. Whether the note quotes a sentence the narration really has.
6. The same verdict when the same copy is checked again.
7. Any drop in the ordinary findings (figures, names, hedges).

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
| Edited | 5 | 73 to 87 files unchanged; only the Story files and the two records changed. In one, Story 2 changed too (before fix round 1) |
| Refused, correctly | 1 | "73 DAYS / UNDER SIEGE": the facts give the figure as an estimate. Only `edit_refused.json` was added |
| Refused, wrongly | 1 | The old frame already lacked a credit that fits, and the edit was blamed for it. Fixed: only a credit the new set loses is refused; the release gate holds the rest |
| Not tried | 1 | Today's figure gate refuses the run's own old words, so there was no "before" in today's design |

An edit took 50 to 70 seconds here, on a workstation at about 90% load, of which about 30 were the drawing.

**Same rules, same bytes.** A test edits a line, puts the old words back, and gets the run's first frames byte for byte.

**Rollback.** A run edited here was opened with the code of 5618fc53: the same review fingerprint, a current signed fact
review, two Stories booked and simulated as posted, the edited line on the frame, and the old single-frame redraw works.

**Tests.** The lane's file has 161. After fix round 2, the nearest 79 files (edit, panel, review, jobs, fact check,
figure gate): UTC 2,216 passed; local time 2,215 passed and 1 failed, a caption test that did not wait for the job an
edit now is. It waits now, and it passes with the lane's file, the panel's and every other file that names Edit text
(659 passed, local time and UTC). The drawing files ran after round 1 (2,140 passed in both); round 2 changed no
drawing. The rest of the suite was not run here: CI covers it.

Both sets of the reviewer's probes were run again. The first (85): only the intended answers changed. Of the second, the
heading sets: Story 2 byte for byte the same in 40 of 40 headings and 8 of 8 edits.

## Fix round 1 (independent review of c85b8c55)

| | Now | Test (`tests/test_rc90_story_edit.py`) |
|---|---|---|
| F1 | A hidden or control character, or more than two accents on a letter, is refused in every field, with where it is | `test_f1_*` |
| F2 | Any error gives a plain refusal and the buttons back; details go to the log | `test_f2_*` |
| F3 | A Story set that is not whole is neither delivered nor approved | `test_f3_*` |
| F4 | Pending and revision are read again under the lock, before the swap | `test_f4_*` |
| F5 | The small heading meets the figure gate line 1 meets, and gets its hedge | `test_f5_*` |
| F6 | The rule names both places the narration can be, and spares myths and open questions | `test_f6_*` |
| F7 | A figure on the other Story is named as that Story's; normally that Story is not judged at all | `test_f7_*` |
| F8 | Only words that do not fit are called too long | `test_f8_*` |
| F9 | The other Story stays byte for byte; if both must move, the owner is told first | `test_f9_*` |
| F10 | The Posts page names fields as the edit card does | `test_f10_*` |
| F11 | A near-miss label never becomes the caption; a caption that only contains such words saves | `test_f11_*`, `test_a_mistyped_*` |
| F12 | A half-made swap is left alone once the review is decided | `test_f12_*` |
| Taps | A Story edit runs beside the panel, one at a time | `test_a_story_edit_runs_beside_*` |

Also fixed: a notice under a full Posts page was cut to its first words, which hid most of a refusal.

**The reviewer's probes, run again:** 85 passed (they record, so their answers were read too). Hidden characters are
refused in each case; stopped at each step of the swap, one whole set matching the copy is left; a second fault delivers
nothing; decisions during the check move no file.

**Nine sample runs, 27 small edits:** 20 made, 6 refused, 1 had nothing to change. Files a run: 68 to 93. Only the edited
Story's files, `script_metadata.json`, `release_report.json` and `edit_refused.json` changed; the other Story changed in
none (0 of 27; before, 30% to 43% of such edits moved the shared size). The six refusals are the two title lines
overlapping, now said as such: the layout rule is older than this lane and holds a generated Story too.

Two older runs with a figure today's gate refuses on the other Story are still refused, because their records are from
before one shared size and the set must be drawn again; the reply names that Story and what to change.

## Fix round 2 (the reviewer's check of 531e0e5f)

| | Now | Test |
|---|---|---|
| R1 | "X CRUSHED Y" over "X cannot crush Y" is named as a contradiction; a belief is spared only when the line shows it as one or corrects it | `test_r1_*` |
| R2 | Every panel edit runs beside, one at a time; its answer is never dropped | `test_r2_*`, `test_a_story_edit_runs_beside_*` |
| R3 | A restart during an edit is said, and the panel is free again | `test_r3_*` |
| R4 | Joiners, direction marks and pointed letters of other scripts are kept; what hides or turns words is refused in every script. A Story refuses such writing only because no font here draws it, and says so | `test_r4_*` |
| R5 | Cancel job before the swap changes nothing and says so | `test_r5_*` |
| R6 | A run that began during the drawing keeps the checkers; the edit is asked for again later | `test_r6_*` |
| R7 | After an approval a broken swap is put back to the approved set | `test_f12_r7_*` |
| R8 | The recorded title size is a maximum: said here and in the code | `test_r8_*` |
| Limits | "Over 12 metres" for 12 metres is refused on an edited Story as in a title; "under" too, which a title's rule lets pass | `test_a_limit_*` |

A generated Story still rests on the model checks for such limits: that needs its own row, with a false-refusal count.

## Limits

- A run whose frames have no layout record, or whose photo is gone, offers no Story text or says so; Regenerate remains.
- A later Regenerate that keeps the script starts from the script as first verified, so a Story edit is not carried over.
  This was already so for a title or caption edit.
- Deviation: the owner sees the hedge the figure gate adds ("ABOUT 280 FT") only in the reply and the picture; the copy
  keeps the words as typed, as at generation.
