# Layout c8, round 9 (2026-12-02): whole-subject fit, lean code, motion guards

Code: f0874a97 (whole fit), bb49dd96 (switches and agreement path removed, test sites restated, motion guards),
cb8cbb18 (whole-fit guards). Base for counts 1a29f7ac; before = c28f3d3a (the re-reviewer's renders, which I checked
were reproducible: 9 of 9 frames of one run pixel-identical when re-rendered from an export of c28f3d3a).
Measure: the re-reviewer's marker method (rereview-layout/mk_social.py, analyze2.py) over every dev run; the "whole"
counter is summary.py / cut.py here (whole = drawn/label aspect within 6 % and the footprint not touching the canvas
edge). Scratch: C:\tmp\qf-scratch-c8\layout\r9\.

## What was built
- `subject_region.held_window`: a surface's covering scale is a CAP. A region that would be cut in the zone's clear
  rows at that scale is drawn smaller and WHOLE (always possible in a non-empty zone).
- The box held whole (`held_box`) is the region where a reviewed or accepted box exists. For the central region
  (no reviewed box, so the subject's place is not known) it is the WHOLE PICTURE. Reason: on this corpus every
  labelled photograph has the central region (12 of 12), and the labels run outside it (for example 069
  [0.08, 0.00, 0.82, 0.99], 071 [0.05, 0.06, 0.95, 0.97]). A first build that fitted the central region left 31
  label-cut exceptions in default, including all 3 Story reveals, cut at the frame's sides (an_def.json in scratch).
- Story: a zoned frame whose window cuts the held box draws the photograph subject-held on the ink, in the rows
  between the band's fade and the reply bar (no bar fade). Records `zones.whole_fit` and `zones.subject_drawn`.
- Carousel/FB: every window record carries `subject_drawn` [w, h].

## Counts (default palette; second in brackets). Base 1a29f7ac; before c28f3d3a; after r9
| mark | c28f3d3a | r9 |
|---|---|---|
| cut exceptions, carousel/FB | 12 of 12 (+ ISS) | **11 of 85** (8 of 43) |
| cut exceptions, Story | 3 of 3 | **0 of 12** (0 of 12) |
| lost subjects | the Richat ISS s02 (carousel, FB) + s07 cyan | **none** |
| type on the labelled subject | 0 (the 2 cyan rows are natural cyan, as re-reviewed) | 0 magenta; 4 cyan rows on Richat 1793272675 s02/s07, the same natural-cyan photograph (unmeasured in second, where cyan is the accent) |
| band tops per ratio / fallbacks | IG 900/1080, FB 747/927, Story 812/970 / 0 | **same / 0** |
| masthead after re-encode, min (under 4.5) | 6.97 (0 of 44) | **6.22 (0 of 44)** (6.63, 0) |
| Story subject clear of the bars, min | 0.964 | **1.000** |
| drawn subject vs base, median carousel / FB / Story | 1.00 / 1.00 / 0.78 | **0.30 / 0.21 / 0.34** |
| frames pixel-identical to c28f3d3a (marker default, marker second, real default) | | **0 / 0 / 0 of 88** |

The 11 residual cuts (summary_default.txt): the two-photo split windows (Nazca x4 s02 upper, 1.139: the masthead's ink
band over the upper window's top rows; Nazca 1793251266 s06 and Richat 1793272675 s04 lower, 1.55-1.60: the band's
fade, longer than the 40 px the lower window's keep leaves) and the natural-cyan Richat rows. Not met.

## The cost (read this before the panel)
Every zoned surface changed (88 of 88), because every dev photograph is unreviewed and its whole picture is now held
whole. The labelled subjects are whole but small: the median is 0.21-0.34 of base. Nazca FB s07 (pairs\) shows the
hummingbird whole, but as a small figure inside a 660 px inset. It was a large figure cut at the zone's foot. In my
judgement this trades one defect (cut) for another (subject too small to read). The lander's ruling ranks whole above
large. The alternative (fit the central region) keeps the pictures about 1.4x larger but leaves 31 label cuts.

## Pairs (half size, c28f3d3a | r9, real default)
pairs\1793247464__fb__carousel_slide_07.jpg (Nazca FB s07), pairs\1793474843__carousel__carousel_slide_02.jpg (Richat
1793474843 s02), its FB copy and Story reveal, Nazca s02 (two-photo, still cut), Nazca 1793251266 s06.

## Lean code
`git grep -E "\bZONED\b|STORY_ZONED|STORY_COPY_BUDGET" -- src tests`: 0. src/subject_boxes.py deleted;
AGREEMENT_RULES, agreement_rule, agreement, agreed, agreed_ok, agreed_box, _check_rule, _iou, FRAME_COVER_MAX,
AGREEMENT_ACCEPTED and AGREEMENT_RULE deleted from subject_region; config.SUBJECT_AGREEMENT_RULE and its .env.example
lines deleted. subject_region.py 631 -> 519 lines. The reviewed-box read (photo_subject.subject_focus, cover_design
.reviewed_focus) and the region sidecar are kept. The 19 switch sites in 11 test files are restated: zone switches via
the `trusted_subject` fixture (a reviewed box clear of the copy: the shipped full-bleed path); budget switches via a
reveal frame whose body fits the budget, or by asserting the hook's body is withheld whole.

## Motion guards (tests\test_layout_c8_r9.py, the encoded band clip, 9:16 and 16:9)
1. The encoded band clip wipes once and its markers stay (the divider never goes back or past its rest at the band;
   once in, a marker stays; the per-frame luma step stays within end_card.DIM_STEP_MAX).
2. The NOW marker enters on thennow.marker_in after the landing (the schedule, and the decoded presence is 0 before
   the divider lands).
3. The THEN marker fades in from the first frame on its token (the schedule, and the decoded presence is monotone, full
   at the token's end).
Revert table: revert_table.md.
