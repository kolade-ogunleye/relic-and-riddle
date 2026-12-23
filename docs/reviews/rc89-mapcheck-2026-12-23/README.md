# rc89 lane: a false "graphic runs into the captions" finding blocked approval (2026-12-23)

Builder's evidence. Not a review: an independent review follows. Base `v1.0.0-rc88` (2e1bebbd).
Production run: run_ruina_montium_las_medulas_1798030832.

## Root causes

1. **The check never looked for what it claims.** `video_qa.audit_rendered_timeline` read the strip between the
   graphics' floor (y 1090) and the captions (y 1154) by brightness: spread over 48 and mean over 85. Bright land beside
   a dark sea has both (55.6 and 99.0 on the production frame, measured again here) with nothing drawn there. It also
   missed real ones: three development timelines whose last row is written through that strip measure 36 to 38 of mean
   brightness, on a dark ground, so they passed. It read one frame, the cut's middle.
2. **D-16 and D-16b never saw the finding.** The repair loop built its flagged spans from the video check's findings
   alone (`graphic_repair.flags(beat_images.picture_findings(...))`). The audit's scene defects went into a separate
   string, `repair_others`, and both rules asked that it be empty. One audit finding therefore did not only go
   unwatched, it switched the stop and the withdrawal off: three renders of one map and no log line.
   `about_graphic` and `withdrawable` were never reached; they accept this finding.

## What changed

| File | What |
|---|---|
| `src/caption_band.py` (new) | `recorded`: the text, panel and mark boxes in the clip's own `<clip>.contrast.json` past the floor. `seen`: rows of text read on the rendered master (hero_window's glyph and baseline rule, ink at least 90 levels off its ground). `moments`: three moments while the cut builds and one at rest. |
| `src/video_qa.py` | The collision audit uses it; the brightness test is deleted. The finding names the beat as the card counts it, the element, and how far past its limit it is. `extract_frames` takes a width. `audit_scene_findings` (new) gives the audit's repairable defects as findings; `audit_scene_feedback` is built from it. A blank frame names its asset. |
| `src/graphics.py` | The record keeps two more boxes: each mark's (`nontext[].box`) and a held label's panel (`elements[].panel`). Nothing drawn changes. |
| `main.py` | The audit's scene findings are flagged spans; `repair_others` is gone. A flagged graphic the next plan leaves as it was is withdrawn even when the same plan answers another finding. When a withdrawal is refused, the whole plan before it is put back, not only its candidates. A beat the audit flags is not pinned for the next pass. |
| `src/graphic_repair.py`, `PROJECT.md` | Docstring and index only. |

Limits, in px at 1080 wide: text and marks 4 past the floor; a held plate's own margin 18; a line still entering 14 more
(every graphic's entry rises 14 px into place).

## Measurements

Every graphic cut in the masters of the production sample and the development output folder, found by matching the clip's
frames to the master's, judged on the master's own frames at four moments:

| | rc88 | this branch |
|---|---|---|
| Graphic cuts judged | 178 | 178 |
| Findings | 0 | 3 |
| of them false | 0 | 0 |
| real ones missed | 3 | 0 |
| Las Medulas' production frame (not in the sample) | false finding | none |

- The 3 differences are the amber room timelines of 24 October (development, three runs): "Original stone mosaic
  recovered" and "Investigation concludes incinerated" are drawn at y 1130 to 1166, through the strip. Looked at: real.
  The drawing was fixed since: a later amber room timeline drawn with today's code ends at y 1090.
- Separation of the frame reading, on 178 distinct clips, every ninth frame: drawn text 198 levels or more; the strongest
  false row 62 (a coffered dome). Coastlines, masonry and photographed handwriting give none over that. Threshold 90.
- All 150 records on disk: 0 elements past the floor.
- 26 graphics drawn again with this branch's code (number cards and timelines, 9:16 and 16:9): 0 findings. Many timelines
  end exactly at y 1090, so the 4 px allowance is needed and enough.
- Las Medulas' map drawn again, 9:16 and 16:9: its marker, globe and two label panels are now in the record; lowest
  element y 851 (floor 1090) and y 790 (floor 820), 0 findings.
- Recall of the frame reading alone, no record: the lowest real line of 69 clips moved down to 5, 20 and 40 px past the
  floor. Number cards 14 of 15, timelines 39 of 40, scale 1 of 1 at each depth; maps 2, 12 and 12 of 13. The record finds
  every one of them, so the two sources together lose none.
- Not measured: 3 documentaries whose masters are no longer on disk (their records: 0 findings), and one clip that is not
  readable.

Real cases (`tests/test_rc89_mapcheck.py`, through the real audit): a light label, a dark label, a pin, a legend, a
label's panel, a number card line, a timeline row, a timeline node and a scale figure's caption, each at 5, 20 and 40 px
(panels at 20 and 40), each found, and the same element at the floor not found; the five text cases also with no record;
a line that crosses only while it enters.

On rc88 all 50 tests fail: the bright ground alone raises the false finding; of the 42 element cases 21 are missed and 21
are flagged for the ground's brightness, with no element named; the loop renders the map three times. Three of the 50 fail
only because the function they call is new.

Repair loop, in this run's shape (10 beats: 7 photos, a detail crop, the map on beat 2, a number card):

| | rc88 | this branch |
|---|---|---|
| A spare photo exists | 3 renders, all with the map, blocked | 2 renders, the map withdrawn, no finding left |
| No real picture for the beat | 3 renders, nothing said | 1 render, the card says the repair stopped |

## Making this episode approvable (item 4)

- **Recheck release gate / Resend for review: does not clear it.** Both rewrite the release report from the audit stored
  in the run's payload (`self_healing`, bound to the master's hash). The finding is read, not judged again.
- **Re-render: not offered.** It takes failed, rejected or sent-back runs, never one waiting for review.
- **Regenerate, reason Pictures: does.** A new run with its own audit, under the new check. The script is kept word for
  word when it passes today's checks, so no new script is paid for. The voiceover and music carry over unless a line has
  no photo; then that line is reworded, fact-checked and voiced again. It uses one of the two new versions a video may
  have, and the new version needs its own review.
- Time: 20 to 30 minutes for one pass, from the stage timings of three development runs (sourcing 6 to 9, motion 2, master
  6 to 15, checks 3, review copy 1.5). Production's own time was not measured.
- Reason Other keeps script, voiceover and music and never rewords a line, so it is the safer choice when no line needs
  another picture; write a note that does not mention the words or the voice.

The Recheck proposal of the first hand-back (judge a stored `caption_collision` again on Recheck) is **dropped**, on the
review's reason: it would not help this episode and is not safe as worded. An rc88 record holds no mark or panel boxes (34
of 34 production records in the sample have none), so "keep the finding whenever anything is missing" keeps it, and clearing
it anyway would clear it without looking at the marks.

Regenerate can also cost more than said above: if the kept script fails today's checks a new one is written and paid for,
and the voice is made again when the earlier take is by another provider than the one wanted or its file or record is missing.

## Fix round 1 (after the independent review of 405a7ca4)

| Review item | What it became |
|---|---|
| 1 (required) The AI badge switched the frame reading off | Only the caption styles (`CapBox`, `CapText`: the only two in every caption file of both data sets) say where the captions are. Any other event is ignored. |
| 2 An unreadable frame dropped what the record showed | Both are reported: the failed read and the collision. |
| 3 Photo texture can read as text | On photo labels and then-and-now, a line seen on the frame alone is a note on the card ("Reel graphics: n note(s)", renamed from "Reel graphic timing"): no block, no re-render, no withdrawal. The record's boxes stay major there. |
| 4, 5 Wording | A repair stop or a withdrawal says "the automatic checks" for a finding of the audit and "the video check" for the look's. "Runs into the captions" is now "runs into the space above the captions". |
| 6, 7 | Left as they are (risks, below). |

"62 at most" in the measurements holds for those 178 clips, not for photographs: the review read 14 of 659 development pool
photos and 1 of 264 production ones as text at 9:16.

## Tests

First hand-back (405a7ca4): 23 files, 389 passed, 1 skipped, local and TZ=UTC0.

Fix round 1 (b4c6f318), each file its own run, finished runs only, 60 files chosen (this lane's, graphics, contrast, map,
timeline, number card, photo label, then-and-now):

- Local time: 39 files, 615 passed, 0 failed. TZ=UTC0: 18 files, 266 passed, 0 failed.
- On 405a7ca4, 9 of this lane's 57 tests fail (the 7 new ones and the 2 whose wording changed); here all 57 pass.
- **Not finished, for the full suite on CI** (local, 21 files): `test_r4_graphics`, `test_graphics_16x9`, `test_callouts_v3`,
  `_v4`, `_thennow_endcard`, `test_r3_callouts`, `test_r4_callouts`, `test_r3_captions`, `test_r4_captions`,
  `test_carousel_waits_for_graphics`, `test_freeze_c7_maps`, `test_freeze_c8_maps16`, `test_freeze_thennow_2026_11_04`,
  `test_fx_mapphoto`, `test_fx_maps2`, `test_maps16_round6a`, `6b`, `6b2`, `7a`, `test_timeline_hierarchy`,
  `test_vignette_sar`. Under UTC0 the drawing files are open too. `test_r4_graphics` was stopped after about 40 minutes.

## Deviations and open risks

- The gate "every test file that imports a changed module" is not met (above).
- Marks and panels are judged from the record only; a pin is not recognised from pixels. Clips drawn before this branch
  have no mark or panel boxes. The audit runs on clips just drawn, so this matters only for old clips reused by a resume.
- Photo labels (callouts) record no box for their dots: `callouts.clear_of_captions` already keeps them out of the caption
  band at layout, but a dot may stand in the 40 px above it by design.
- Figures taller than 90 px are not read on the frame; the record holds them.
- Not changed: a major video-check finding whose words are not about the picture ("the pin is in the sea", with none of
  `beat_images.PICTURE_WORDS`) still never reaches the repair, so such a finding on a graphic can block a release.
- Two flagged graphics where only one can be replaced: neither is withdrawn (all or nothing, as in rc88; review item 6).
- After a refused withdrawal, the improvement ledger's picture-fit findings are those of the discarded plan; the render, the
  payload and the card are right (review item 7).
- A finding that first appears on the third pass is not repaired (three passes is the cap).
