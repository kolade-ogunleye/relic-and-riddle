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

## What changed (file: what), after the independent review (NOT YET at b8b7b2b8)
- src/prevoice_lines.py: `made_mark` (the rule for A) and `planned_visual`. A line the model called abstract that
  names a made mark on a part of the topic ("verses carved onto the statue", "carved deep into the statue's legs",
  "inscriptions on the statue") gets `visual_subject` (the words to locate) and keeps the model's class in
  `visual_was`. "written", "cut" and "stamped" are not read (treaties, roads, rivers).
- src/picture_coverage.py: `beat_verdicts`, `planned_visuals` and `write` take the topic's title. New: the crop
  tier's own look (`crop_question`, `crop_look`: "is this a recognisable part of the topic, not a scan's margin, a
  colour chart, bare ground, plants or an obstruction", its own cache key `crop-tier v1|`), `discard_crop`, the
  per-run cap of new crop looks (`CROP_LOOKS_PER_RUN` 6, detail_crops/looks.json; a cached answer is free), and the
  repair-round record (`repair_round` reads each beat's tier from `coverage()`, never by file name; `kept_fallbacks`
  keeps only same_kind and detail_crop; `demotions`, `flagged_unchanged`).
- src/scene_planner.py: `_cascade_fill` ranks the plain detail crops by the crop look: the first that passes is
  used; when none passes, or no look is possible (none given, the checks stopped, the cap spent, the model down),
  today's crop (the first by detail) is used, so no plan is worse than today's and no run stops for this lane. At
  most 3 new looks a beat. A line naming a made mark first tries a crop located on the mark (`MARKED_TIERS`), its two
  calls counted in the same cap; otherwise its plan is as for the model's own class. `_place_kept` places a kept
  picture before any beat is judged, only while its photograph is still offered, no other beat shows that photograph
  and the hold stays within the Reel limit (`_crop_hold_ok`); its crop region is reserved, a kept same-kind photo
  keeps its "related" declaration. A demotion (D) applies only when `_lower_rung` finds film, the map or a graphic
  within the caps; otherwise the crop stays.
- main.py: the scene-plan loop keeps `repair_rounds` (`repair_round(beats, planned, disqualified_beats,
  fit_report)`), passes `kept_fallbacks` and `demotions` to the next plan, records `flagged_unchanged` in
  self_healing_actions, passes the topic title to `picture_coverage.write`. The dead `fit_mismatches` is removed.
- tests: tests/test_rc92_beatfill.py (new; every test runs as a Reel, 9:16, and as a documentary, 16:9).
  tests/test_picture_coverage_2026_11_02.py: its source check reads the new `write` call.

## After the second review (179e6fc7)
- A demotion never counts the failed tier as the rung below (`_lower_rung` takes `skip`).
- `_lower_rung` takes the beat, passes `beat=` to `_cascade_fill` (which takes it, as rc92-graphics' does) and asks
  `graphic_match.carries` where it exists.
- Only a made mark's located calls count in the cap of 6; an ordinary named subject locates as in base.
- `planned_visuals` gives a marked line's own class (`visual_was`), so findings on its beat are graded as today.
- A kept picture's tier, related and unshown rows are written when it is placed, before any beat is judged.

## Measurements
A. Override rule, measured on every verdict list found: the production sample (18 runs) plus the dev checkout's
runs (read only). There are 388 verdicts and 190 unique sentences the model called abstract. With each run's own
photo descriptions, **1 is overridden**: the Colossi sentence ("verses carved onto the statue recorded").
Truly abstract lines (numbers, dates, comparisons, questions) overridden: **0 of 189 (0%)**.
In the worst case, where a sentence's own words count as the topic's photo descriptions, 2 of 190 match: the Colossi
line and "...the name of a sign of the zodiac inscribed on each face" (a physical object, not an abstract line). Over
the 4,408 sentence literals in the committed tests, the worst case gives 12 pattern hits. Each was read; after the
rule's time, question and likeness exclusions, none is a number, date, comparison or question line.

B. Extra calls: at most 3 new crop looks a beat and 6 a run (located-crop calls included), cached by the crop's
bytes and the topic, so a re-render pays nothing. Mean recorded cost of a picture look is 1,619 tokens in and 111 out
(1,079 picture_check calls in the dev runs' llm_calls.jsonl). At Gemini Flash's doubled rate (1.50 / 7.50 USD per
million tokens in/out), that is **$0.0033 a look** and at most **$0.020 a run**.

Replay of the 14 recorded dev Reel runs with a crop (the reviewer's replay.py, real photos, recorded verdicts, 9:16):
plan gate ok **14 of 14** with every crop look refused and **14 of 14** with every one passed (base 14 of 14; the
reviewed b8b7b2b8 3 of 14). With every look refused or passed, each crop beat gets today's crop: the lane changes a
beat only when a live look refuses today's crop and passes another, so no changed beat can be shown before the live
looks: the chosen crops are byte-identical to base in both replays.

C/D. test_replay_of_the_colossi_beat_7_rounds_converges (looks faked as the pictures show): the chart and the
ground are refused before any plan, the crop of 07 is planned in round 1 and kept, unchanged, in rounds 2 and 3.
beat7_before_after.jpg (half size, viewed at full size): the run's three recorded crops, 12 (colour chart), 07
(the statue's base, passed by the video check; no carved verses can be read) and 06 (bare ground and a tree).

**The yes rate of the crop tier's new question is unmeasured.** The up to 60 development-key looks ruled for it and
for the Colossi inscriptions were not made: the session's permission check refused the run, and it is not to be run
another way. The next development episode records it in the run's own record: payload["picture_fit"]["crop_summary"]
(new looks, yes, no, no answer, cap spent, the run's cap used with located-crop calls, and per crop beat the crop used,
how many looks it took and whether a look passed it) and payload["picture_fit"]["crop_check"] (each answer, its beat,
crop and reason). Whether a located crop of the carved verses exists is also unmeasured.

E. Flips: in every log readable (the dev run.log files and pipeline.log, plus the production sample), 9 render
segments had a repair round. In them, 92 pinned beats that had passed and stayed unchanged were judged again, and
**3 were flagged again (3.3%)**: Colossi beats 4 and 5 (02_commons, 01_commons) and Toxic Rivers beat 5. The two
Colossi findings (southern vs northern colossus) look like real faults the first look missed, not noise. A second
look to confirm would add calls and could dismiss a true finding. So **today's rule is kept** (conservative): the
finding stands, the beat is not pinned, and the flip is recorded for the operator and for later measurement. The
trade-off is that an occasional false flag still costs a repair round.

## Tests
See the hand-back for the exact counts (local and TZ=UTC0). The tests of tests/test_rc92_beatfill.py fail on a clean
2818896b.
