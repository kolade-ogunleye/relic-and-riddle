# rc90 lane "breaks": a measure in both units has a natural caption break, and an edit never damages a sentence

Base claude/rc90-int 13844c84, branch claude/rc90-breaks. Both modes: production's `main.py daemon` and development's
`main.py bot` write scripts and captions with this code. No model, network or paid call was made.

The defect (production, Borobudur, 2026-12-24). Draft: "about 27,000 square feet, or 2,500 square meters, of reliefs,
where surveys count either 2,670 or 2,672 carved stone panels". Voiced: "about 27,000 square feet of reliefs, 2,500
square meters, and there surveys count either 2,670 or 2,672 carved stone panels".

## 1. Why the captions had no natural break

The comma is a free break and "or 2,500 square meters," was wanted as its own caption, but that phrase had no legal form.
It is 654 px wide at the smallest size against a 640 px line, and every place to put it on two rows was barred: "or" may
not end a row, and a figure may not leave its unit. With no form, the search ended the caption before it on "or". The
same happened to "or about 13 centimeters", "or more than 10 meters" and the like, and where no "or" was near it cut the
measure itself in time ("about 27,000 square | feet of reliefs"), which no lint names.

What changed
- src/video_composer.py `measure_row_legal`, src/caption_construct.py tier `measure_rows`: a last-resort form that sets
  the whole measure in ONE caption on two rows, OR 2,500 / SQUARE METERS, or OR ABOUT / 13 CENTIMETERS. It is tried after
  every other form, ranks with `lead_rows` (under any cut in time or closed-word end, over a one-word row) and is recorded
  with its reason. A hedged measure
  breaks at its hedge, its dimension word stays with it (13 CENTIMETERS ACROSS), and one word stands alone on a row only
  as the hedge or the unit, at double weight.
- `dimension_after_pair`: "25 miles, or 40 kilometers, across." no longer counts "across." as a preposition without its
  object.
- MEASURE_UNITS gains the units the writer is given ready figures in and the list lacked: kilograms, liters, gallons, mph.

Decision (accepted by the lander as a last resort). The lane C ruling says no caption line breaks between a figure and its unit. This form does, inside
one caption, only where the alternative was to part them in time or to end a caption on "or". The precedent is round 11a
(a preposition above its object).

Measured
- Every ready figure of the committed sheets, said in both units in three sentences (171 texts): captions ending on a
  closed word 15 -> 0, measures cut from their unit in time 15 -> 0.
- 192 made-up measures (12 units, up to 12,500,000, plain, "approximately", "more than", ranges): 30 -> 1 and 48 -> 2.
  The three left are nine-digit areas or "approximately 4,800,000 square miles", which would need three rows.
- 77 real narrations (24 production sample, 53 development, nominal timing): 9 change, each by a caption or three.
  Measures cut from their unit 2 -> 0, closed ends 16 -> 16 (none of them a unit pair), fit findings 151 -> 151.

## 2 and 3. Which edits are kept

- `_fix_caption_fit` keeps an edit only when fewer sentences are flagged after it (it logged "2 before, 2 after" and kept
  it). `_fix_caption_breaks` already had that rule.
- `edit_damage(before, after)` (src/script_engine.py) names what an edit broke: two measures left without the word that
  joined them (`unit_trace.loose_measures`: one quantity in two units with no "or" or bracket, or a measure with a figure
  right after it); a where / which / who / whose / whom taken out while its clause stands ("and there surveys count"); a
  doubled word; a sentence that stops on "and", "the", "of" ... Only what the edit brought counts. A caption edit, which
  only regroups words, keeps every relative word.
- It guards the caption-fit, caption-break, length (both), opening, repeat and off-sheet edits. A refused caption edit
  ends caption edits of that narration and the text before it stays: no writer call. Any other refusal can cost ONE
  rewrite a run, and never the run (fix round 1, below). Every refusal, a caption edit's too, and every damaged edit
  that is kept is in the findings ledger (`script.edit_damage`). Fact revisions are not guarded.
- One rule in the existing edit prompt (REVISE_SYSTEM).

What code cannot see: a sentence that is whole but badly ordered (section 4, first two rows).

### Proposal, not built: ask the existing check

The evidence re-check (`trace_check.evidence_check`) already reads every sentence of the finished script. Its answer could
carry one more optional field, at no extra call:

    not_english: list[str]   # sentences of the narration that are not correct spoken English

Wording, added to that call's user prompt and not to its SYSTEM text: "Separately, list in not_english each sentence of
[narration] that a careful speaker would not say as it stands: a word missing or left over, a clause joined to nothing, an
order that hides who does what. Style, tone and short sentences are not faults. Copy each sentence exactly. This never
changes a verdict on a claim." SYSTEM must stay as it is: `review_rules_fingerprint` hashes it, so a change there would
void every review stamp and booked approval. Use it first as a note on the review card, never a refusal.
A live trial must measure, on at least 40 narrations: how many of the sentences in section 4 it names; false alarms per
narration on scripts the operator approved (target under 1 in 20); whether the fact verdicts are unchanged on the same
input, run twice with and without the field; and the added output tokens and seconds.

## 4. Sentences damaged in earlier runs

The production sample holds no run.log, so its edits cannot be traced. Of the development runs, 37 have a log with a
narration edit and a saved script. The text before an edit is not saved, so which edit did it is an inference from the
log; the damage itself is what the final narration says.

| Run | Edits in its log | Sentence |
|---|---|---|
| nazca_lines ..1797860713 | fit (3 flagged, 2 after), facts | "To the opening question, looking across this arid plateau always returns travelers." |
| nazca_lines ..1798118641 | fit (3, 2), facts x2 | "Corroborating that simple equipment guided these desert figures, surveys discovered wooden stakes." |
| nazca_lines ..1797708055 | fit (3, 2), facts x2 | "Across this arid plateau, looking always returns travelers to the opening question." |
| richat ..1796776253 | fit (1, 1), facts | "... when suspected shock mineral coesite was identified as mislabeled barite." (its article is gone) |
| richat ..1796776253, nazca ..1796759558 | fit | "Its concentric rings still prompt viewers to ask.", "... prompts visitors to ask." (ask what?) |
| toxic_rivers ..1796879186 | fit, length | "In atmospheric mercury, the release of processed mercury can lead to a progressive increase." |
| derinkuyu ..1798074519 | break, length, facts x2 | "Derinkuyu was permanently abandoned in 1923 until a local homeowner opened a wall ..." |
| derinkuyu ..1798074519 | break, length, facts x2 | "... underwent major expansion in Arab–Byzantine wars." ("during the" is gone) |
| tunguska ..1792930600 | facts | "a cataclysm struck ." (the space has been tidied since) |

7 of the 18 fit edits kept in these logs left as many sentences flagged as before (nazca ..1796654372, ..1796759558,
..1796781903, richat ..1796776253, toxic_rivers ..1796853806 twice, ..1796950436), and so did Borobudur's in production.
All would now be refused. The first three rows above had one fewer flagged sentence and would still be kept.

## Tests

tests/test_rc90_edit_damage.py: 84 tests; on 13844c84, 34 fail and 50 pass (figures that already had a break). On
7575fa4a (pytest -n 2, --dist loadfile):

| Set | Result |
|---|---|
| 45 files: every test of the caption breaker, and the nearest of the short edits, units and fact sheets, local | 1867 passed |
| 25 of them (without five heavy caption files and the caption-only rest), TZ=UTC0 | 991 passed |

Lint ratchet OK. tests/test_fx_type2_2026_12_04.py: the test that held "kept whatever its flag count" now holds the new
rule. video_composer.py and script_engine.py are imported by many more test files; those are left to CI.

## Open risks

- The guard reads words, not grammar. Badly ordered sentences pass it, as section 4 shows; only the proposal reaches them.
- Fewer caption edits are kept, so more captions ship with a one-word row or a split name than before.
- The nominal pace gives a figure 0.7 of the time the sample's voices took over it (77 figures, 1.43 times the nominal
  gap; other words 0.93), so the lint can call a figure's caption too short to read when it is not. Not changed here.
- Damage that a fact revision brings is not guarded.

## Fix round 1 (2026-12-24, after the independent review)

- The guard let too little through: it refused 38 of the reviewer's 57 sound edits. Each rule now names only what cannot
  be read as sense. A which / who clause counts only behind a bare comma that closes no aside and parts no list ("which
  rise 40 feet" may become "They rise 40 feet"); where / whose / whom keep the list of splices. Two units of one quantity
  count only with nothing, a comma or "and" between them, after at most "of <noun>" or the dimension word. A bare figure
  after a measure counts only when nothing follows it to count. "of", "so" and "that" may end a sentence; "had had", "that
  that" and doubled names are words. New: "either 2,670, 2,672 panels", a doubled number, a sentence ending on "an".
  Result: 1 of 57 sound edits refused, "The men dug by hand, their names are lost to time.", a comma splice that is
  arguably a fault. 21 of the reviewer's 39 damaged ones caught (19 before), and every case of this lane's own list, the
  real sentence included.
- A refusal never costs the run. Only a writer attempt with another after it refuses, once a run; every other damaged edit
  is kept, logged and named on the review card ("🔍 Copy check: “...” (narration): an automatic edit may have broken this
  sentence; read it aloud"), as long as the narration says it. If the drafts after a refusal fail for another reason, the
  refused edit is held to the draft checks and delivered, as it would have been without the guard. `_settled` and
  `repair_blocked` never refuse, so a finished fact revision or a repair is not thrown away. Off-sheet and fact faults
  block as before. Tests run the real `generate_script` loop (tests/test_rc90_edit_damage.py). The reviewer's scenario now
  takes 1 writer call and 1 edit, as on base; an edit that damages every time takes 2 writer calls and is delivered.
- `_R4_MEASURE_UNITS` (the frozen phrasing of HEAD 0036b18) leaves out the units this lane added.
- tests/test_fx_type2_2026_12_04.py: a second test holds "kept only if fewer are flagged" through generate_script; it fails
  on base.

Tests on 4b0c7ac6 (pytest -n 2, --dist loadfile): the 45 files above with tests/test_rc88_review_facts.py, 1909 passed
locally and 1909 with TZ=UTC0. On 13844c84 the new cases of both touched test files fail. Lint ratchet OK, pyright 0 errors.
