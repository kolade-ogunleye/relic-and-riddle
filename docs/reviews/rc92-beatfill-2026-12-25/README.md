# rc92 beatfill: a line no photo shows gets a checked picture, and the repair rounds converge (2026-12-25)

Base 2818896b (rc91 candidate). Daemon (`main.py daemon`) and development bot (`main.py bot`) alike: the change is
in the render's picture plan, which both run.

## Root cause (dev dry run run_singing_colossi_of_memnon_1798175753)
Beat 7, "verses carved onto the statue recorded multiple visits with Emperor Hadrian.", was blocked at review.
1. The check before the voice answered every one of the run's eight sentences "abstract", this one included
   (picture_lines.json). `plan_visual` takes the model's class as it is.
2. An abstract beat never gets the located and confirmed crop (that is for named subjects only). It got the plain
   detail crop, chosen by edge detail alone, which no look saw before the render: round 1 was a scan's colour
   calibration chart (12_commons), round 2 the base of the statue (07_commons, which passed), round 3 empty ground
   and a tree (06_commons, flagged, run blocked).
3. The pins between rounds (main.py) took only pictures in `candidates`. A detail crop is derived, never a
   candidate, so the crop that passed in round 2 was drawn again in round 3. The pin code's `fit_mismatches` read
   `fit_report["mismatches"]`, a key fit_to_lines never writes, so that set was always empty. It is deleted.
4. In round 2 the video check flagged beats 4 and 5, which were pinned and unchanged and had passed in round 1
   (southern vs northern colossus).

## What changed (file: what)
- src/prevoice_lines.py: `made_mark` (the rule for A) and `planned_visual`, which plans an abstract verdict that names
  a made mark on a part of the topic as a named subject, with `visual_subject` (the words to locate) and `visual_was`.
  The record before the voice is not rewritten: the line's kind stays as the model gave it, so the writer path does not change.
- src/picture_coverage.py: `beat_verdicts` applies `planned_visual` against the record's own photo descriptions and
  the topic's title (new `subject` argument). This also covers a line whose own photo was refused for its licence.
  New: `discard_crop` (now also used by `located_crop`), the per-run crop-look cap (`CROP_LOOKS_PER_RUN`,
  `crop_looks_left`, `count_crop_look`, kept in detail_crops/looks.json), and the repair-round record (`line_key`,
  `repair_round`, `kept_fallbacks`, `demotions`, `flagged_unchanged`).
- src/scene_planner.py: `fit_to_lines` takes `kept` and `demoted`. A kept lower-tier picture is placed on its tier
  with no look (report["kept_fallback"]). A demoted rung is skipped (same_kind, the filler graphic and, through
  `_cascade_fill`, the crop, film and map). A named subject's crop is located on `visual_subject` when there is one.
  `_cascade_fill` takes `look` and `skip`: a plain detail crop enters the plan only once fit_to_lines' own
  picture-line look (its cache, its budget, its stop) passes it. A rejected crop is removed and the next photo is
  tried, at most `DETAIL_LOOKS` (3) a beat and `CROP_LOOKS_PER_RUN` (6) new looks a run. With no look, no crop goes
  in. New: `_crop_box`. `_illustration_context` passes the topic title to `beat_verdicts`.
- main.py: in `PipelineCoordinator`, the scene-plan loop keeps `repair_rounds`. After each check it records the round
  (`picture_coverage.repair_round`, with tiers from the fit report). The next plan gets `kept_fallbacks` and
  `demotions`. A beat flagged unchanged after it passed is logged and written to
  self_healing_actions[-1]["flagged_unchanged"]; the finding stands. The dead `fit_mismatches` is removed.
  `_fit_pictures` passes `kept` and `demoted` through.
- tests: tests/test_rc92_beatfill.py (new). In tests/test_qf58b_crop_holds.py and
  tests/test_picture_coverage_2026_11_02.py the fake looks now pass the crop, because a crop must now be seen.
  Those tests are about the hold limits and tiers, not the look.

## Measurements
A. Override rule, measured on every verdict list found: the production sample (18 runs) plus the dev checkout's
runs (read only). There are 388 verdicts and 190 unique sentences the model called abstract. With each run's own
photo descriptions, **1 is overridden**: the Colossi sentence ("verses carved onto the statue recorded").
Truly abstract lines (numbers, dates, comparisons, questions) overridden: **0 of 189 (0%)**.
In the worst case, where a sentence's own words count as the topic's photo descriptions, 2 of 190 match: the Colossi
line and "...the name of a sign of the zodiac inscribed on each face" (a physical object, not an abstract line). Over
the 4,408 sentence literals in the committed tests, the worst case gives 12 pattern hits. Each was read; after the
rule's time, question and likeness exclusions, none is a number, date, comparison or question line.

B. Extra calls: one light picture-line look per detail crop chosen by detail alone. It is cached by the crop's bytes
and line, so a re-render pays nothing. The cap is at most 3 a beat and 6 new looks a run. Mean recorded cost of a
picture look is 1,619 tokens in and 111 out (1,079 picture_check calls in the dev runs' llm_calls.jsonl). At Gemini
Flash's doubled rate from 1 Jan 2027 (1.50 / 7.50 USD per million tokens in/out), that is **$0.0033 a look** and at
most **$0.020 a run**. The Colossi replay uses 3 looks (chart refused, ground refused, 07 passed), about $0.010.

C/D. Replay of Colossi beat 7 (test_replay_of_the_colossi_beat_7_rounds_converges, with the recorded looks faked):
the chart and the ground are refused before any plan. The crop of 07 is planned in round 1 and kept, unchanged, in
rounds 2 and 3. Beat 7 is never flagged, and the ground crop is drawn once and never enters a plan. With A on, beat 7
is a named subject. Its crop is located on "verses carved onto the statue" and confirmed, or it gets none: no crop
chosen by detail. What stands under it then is the illustration, map, hold or stand-in path for named subjects; no
live run was made.

Before and after: beat7_before_after.jpg shows the run's three recorded crops (half size, viewed at full size). The
round-2 crop shows the statue's base. No carved verses can be read in it; the video check passed it anyway. So the
B and C path converges on the picture the check accepted. That is not proof that the line is shown. With A on, this
line no longer takes a crop chosen by detail. A live look decides whether a located crop of the inscriptions exists,
and none was made here (no paid calls). If none exists, the named-subject path takes over: an illustration only with
references and descriptors, then the locator map if the line names its place, then the previous shot held or a
declared stand-in, which the card says.

E. Flips: in every log readable (the dev run.log files and pipeline.log, plus the production sample), 9 render
segments had a repair round. In them, 92 pinned beats that had passed and stayed unchanged were judged again, and
**3 were flagged again (3.3%)**: Colossi beats 4 and 5 (02_commons, 01_commons) and Toxic Rivers beat 5. The two
Colossi findings (southern vs northern colossus) look like real faults the first look missed, not noise. A second
look to confirm would add calls and could dismiss a true finding. So **today's rule is kept** (conservative): the
finding stands, the beat is not pinned, and the flip is recorded for the operator and for later measurement. The
trade-off is that an occasional false flag still costs a repair round.

## Tests
See the hand-back for the exact counts (local and TZ=UTC0). All 16 tests of tests/test_rc92_beatfill.py that existed
at the time fail on a clean 2818896b; the 17th, the located-crop subject test, was added later and was not run there.
