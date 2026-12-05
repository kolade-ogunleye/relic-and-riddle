# FX-BOARD (pre-panel-10), 2026-12-04: the board sees what production ships

Stream FX-BOARD fixes the panel board and its instrument, not the product. The bar does not move: every change makes
the board show more of what production delivers, or score it consistently. Base: claude/freeze-int6 1de47495.
Evidence comes from real board inputs: panel 10's board A (rendered at da624995) as "before", and single cases
rendered on this branch from the dev checkout's runs as "after". No board was rendered.

## F02: the in-video graphics on their real beats (row 12)

`board_beats.py` (new), `board.py` beat_motion and its prefetch, `board_evidence.current_graphic` (the scale graphic now
drawn as graphics.make_all draws it: signed figures and the narration), `exp_cases.py` beat_rows.

- The beats come from the dev runs' records: each 9:16 master's composition record gives the scene order;
  beat_coverage.json gives each beat's seconds where the run kept it, else scene_planner.segment_beats re-derives them
  from words.json. On the three runs that keep beat_coverage.json, the re-derived beats equal the record to the
  millisecond (9 graphic beats checked). A run whose beat count is not its scene count is skipped (1 run:
  unfinished_obelisk_aswan_1792993374, 10 scenes against 9 beats).
- Shipped graphic beats in the dev runs (never the first or last scene, the graphic's lineage on disk): map 21,
  number card 19, timeline 11, scale 1, route 0. Each kind's case is its SHORTEST shipped beat that this tree draws
  (up to 3 tries; a try the renderer refuses or leaves empty is recorded). The route never shipped: its case is the
  route board case's stand-in stops at the shortest shipped beat of any kind, labelled STAND-IN.
- Wording (round 2): each beat is a REAL PLANNED beat, cut by THIS tree's composer rule. Only a beat read from the
  run's beat record (beat_coverage.json) is called shipped: the review matched the Richat number beat frame-exact to
  its master, while the three segment_beats runs' October masters were cut with the retired 0.40 s crossfade (the
  graphic started 6 frames earlier there).
- The cut is compose_video's: clip lengths on the frame grid, the clip read for its beat, its last frame held, trimmed
  (composer_cut). `composer_rule` reads compose_video's source at the board's tree and refuses the beat cases with the
  reason when that rule changes (FX-MOTION is changing how graphics fit short beats: the board then says so instead
  of drawing a stale cut; update composer_cut with the new rule).
- Each case: clips/beat_<kind>__<run>__916.mp4 (delivery encoder), row12_motion_<kind>__<run>__916 (strip),
  _curves (the renderer's whole choreography against the cut), _timing (beat, cut, share shown, unfinished pixels on
  the last shown frame, when the drawing completes) and _rest (the renderer's last frame, labelled shown or NOT
  shown). board.json clips[...]["beat"] records the beat for the gate.

Measured on single renders of this branch (scratch, not committed; pre-FX-MOTION: void once FX-MOTION retimes the
graphics):

| kind | run, beat | planned beat (s) | shipped cut (s, frames) | share of the 6.0 s choreography shown | drawing complete at (s) | complete inside the beat | pixels unfinished on the last shown frame (half res) | refused tries | draw+encode (s) |
|---|---|---|---|---|---|---|---|---|---|
| map | unfinished_obelisk_aswan_1793056896 beat 2 | 2.985 | 2.967 (89) | 0.494 | 3.20 | no (the scale bar's figures land after the cut) | 625 | 0 | 260 |
| number | richat_structure_sahara_eye_1796358116 beat 6 | 3.342 | 3.333 (100) | 0.556 | 0.80 | yes | 0 | 0 | 64 |
| timeline | roman_self_healing_concrete_1793163918 beat 2 | 3.992 | 4.000 (120) | 0.667 | 5.07 | no | 14734 | 0 | 29 |
| scale | wieliczka_salt_mine_1792974672 beat 6 | 4.528 | 4.533 (136) | 0.756 | 5.77 | no | 5534 | 0 | 105 |
| route (STAND-IN) | amber_room_heist_1792801257, cut at the map's beat | 2.985 | 2.967 (89) | 0.494 | 4.70 | no | 7920 | 0 | 674 |

Evidence: `f02_map_beat_before_after.jpg` (before: the only map evidence on board A, the renderer's last frame at
6.0 s as a still; after: the map beat clip's frames and its curves).

## S6 / F05: caption cases on the run's real scene; the forced badge shows

`board_extras.caption_case_ground` / `_scene_ground` / `over_graphic_ground` / `_caption_case`, `badge_ground` (now a
record only); `fixtures.background_at` (the collapse fixed); board.json "badge_cases" and "caption_grounds";
`exp_cases.beat_rows` (the probe's row).

- Root cause: fixtures.background_at let a known start with no recorded length end at its own start, so every later
  scene "started" there and t landed on the next scene. The Amber caption cases (plain and badge) stood on the number
  graphic at t = 2.09 s, where the master shows scene 1 (the photo 07_commons.jpg, 0.00-4.63 s); the forced badge
  yielded over the whole graphic (RECON_BADGE_RULE), so badge = plain byte for byte (sha256 89dfbaf8, board A).
- Round 1 moved only the badge case. Round 2 (review): BOTH cases stand on the run's REAL scene at t (the master's
  scene order on its planned beats, cut by this tree's composer rule; a scene clip's frame when the clip is on disk,
  else its photo; a graphic re-drawn by this tree at its frame, its clip passed for that scene's span only). With no
  composition record that lines up, the fixed estimate is used and labelled "ESTIMATED ground".
- The caption-over-graphic probe (panel 7 C4) is its own case, captions__<topic>__over_graphic__encoded, at a real t
  inside the run's first graphic scene (its first word from 0.05 s in), encoded from the scene's start, labelled
  "CAPTION OVER GRAPHIC (real scene N)".
- The forced badge's label: production draws it only on a reconstruction (AI illustration) beat; the run has none, so
  its real scene at t (a real photograph) stands in; judge the badge element only.

Measured (round 2, single renders of this branch, scratch):

| case | ground | clip sha256 (12) |
|---|---|---|
| captions__amber_room_heist__encoded | real scene 1, 07_commons.jpg, 0.00-4.63 s (was the number graphic) | b70d7d522f12 (was 89dfbaf8ccbb) |
| captions__amber_room_heist__badge__encoded | same scene; badge drawn 0-48.87 s top_left | 0d8e56ae7ccf (= round 1) |
| captions__amber_room_heist__over_graphic__encoded | real scene 2, graphic_numbers re-drawn, t = 5.06 s (frame 13 of its scene) | 292ea46691ef |
| captions__richat_structure_sahara_eye__encoded (16:9) | ESTIMATED: 01_commons.jpg (was 02_commons.jpg by the collapse); the 16:9 composition has 19 scenes against 21 documentary cuts, so no real scene order | 20ad683067b6 |
| captions__richat_structure_sahara_eye__badge__encoded | same ESTIMATED ground, badge drawn | 23e5525935b3 |

Evidence: `s6_amber_badge_before_after.jpg` (round 1: the badge case before/after), `s6r2_amber_plain_and_probe_before_after.jpg` (round 2: the plain case before/after and the new probe).

## F11: row-12 supporting sheets are evidence of their parent case

Panel tool `panel7_coverage.py` (outside the repo; original kept as panel7_coverage.pre-fxboard.py): a row-12
_curves, _curve, _steps, _alpha, _timing or _rest sheet whose parent (the same stem without the suffix) is on the
same row is listed under the parent's "evidence", never a case of its own. Measured on board A of panel 10: motion
46 cases -> 25 (row 12: 34 -> 13). The lens brief (LANES_PANEL_10.md, dated note) now names the caption whole-run
evidence where the board writes it (the brief named an extras folder that no board chain writes), the beat cases,
the sheet grouping and the badge record.

## F13: the gate checks content

Panel tool `freeze_gate.py` (original kept as freeze_gate.pre-fxboard.py), check_content: a <stem>__badge file
byte-identical to its sibling without a recorded yield is refused; every clip board.json lists with a frame count must
have that many frames on disk (ffprobe); a beat clip must hold round(clip_dur * 30) frames and its cut must be the
planned beat on the frame grid. Run on panel 10's board A it refuses exactly the S6 pair (2 reasons: the case PNG and
the clip); every other listed clip's frame count matches.

## Tests

- tests/test_fxboard_2026_12_04.py (10): the cut is compose_video's rule at this tree and a changed rule refuses; the
  cut and hold; completion catches a small late label a mean step hides; beats from the record else the planner,
  mismatched or 16:9 runs skipped; shortest shipped beat per kind, never first/last scene, lineage required; route
  stand-in; expected cases follow the names the board writes and drop a kind refused whole; the badge moves to the
  real picture scene, or keeps its ground and records why.
- the panel tools' tests/test_fxboard_tools.py (7, outside the repo): F11 folding, F13 content checks (5 fail on the
  pre-fxboard tools).

## Round 3 (integration with FX-MOTION, 2026-12-04)

> SUPERSEDED IN PART (FX-MOTION rounds 3-5, 3e756a20 / 115555e5 and after; FX-INTEG review F5). The table and the
> evidence image below were measured at 714e369d. At that point the composer resampled the build with setpts
> (`graphic_timing.retime_filter` / `source_seconds`), and the planner fitted with a one-frame margin. That chain is
> deleted:
> - A graphic whose beat needs a faster build is now drawn again at the fitted speed (`graphics.built_at`;
>   `graphics.retime_for_beats` in main.py). The composer shows it frame for frame, with no setpts.
> - The one-frame tolerance moved into the composer's fit (`graphic_timing.FRAME_TOLERANCE_S`), and the planner
>   fits the beat itself.
> - The board does the same: `draw_beat` draws again under `built_at`, and `composer_indices` runs the composer's
>   chain without a retime.
>
> So the "one and two source frames" zig-zag described below no longer happens. The independent review measured
> every delivered frame equal to its design instant (FX-INTEG review section 1).
>
> Known changes to the rows:
> - The number card (Richat beat 6) is no longer moved; it is retimed x1.53 on its 3.333 s cut.
> - The scale (Wieliczka) uses the Reel's compact form: as designed, its last word held 1.38 s.
> - The other rows need re-measuring at the final tree on the next board render.

The beat cases now follow FX-MOTION's planner and composer by calling them: board_beats.replan runs the run's planned
beats through scene_planner.fit_graphic_beats and fit_holds (main.py's order) with the re-drawn graphic's timing
record; the composer's decision is graphic_timing.fit on that record; the delivered frames come from compose_video's
own filter chain (graphic_timing.retime_filter, source_seconds, tpad, fps, trim) run by ffmpeg on an index clip
(composer_indices). A changed planner or composer rule is a board error (no beat case, no refusal row), so the gate
refuses every palette's board. Re-measured on single renders at the integration tree:

| kind | run, beat | planned beat (s) | fitted beat (s) / planner move | cut (s, frames) | composer decision | build ends / reading ends (s) | hold (s) | drawing complete, delivered clock (s) | unfinished px at the cut | draw (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| map | unfinished_obelisk_aswan_1793056896 beat 2 | 2.985 | 3.903 (cut later +0.918, short 0.634) | 3.900 (117) | retimed x1.63 (settle 3.20) | 1.96 / 3.892 | 1.937 | 1.963, inside | 0 | 288 |
| number | richat_structure_sahara_eye_1796358116 beat 6 | 3.342 | 3.495 (cut later +0.153, short 0.027) | 3.500 (105) | as designed (settle 1.00) | 1.00 / 3.435 | 2.5 | 0.800, inside | 0 | 96 |
| timeline | roman_self_healing_concrete_1793163918 beat 2 | 3.992 | 5.140 (cut later +1.148, short 1.08) | 5.167 (155) | retimed x1.88 (settle 4.41) | 2.35 / 5.165 | 2.821 | 3.002, inside | 0 | 54 |
| scale | wieliczka_salt_mine_1792974672 beat 6 | 4.528 | 4.528 (cut KEPT, short 3.32) | 4.533 (136) | SHORT: x2.00 (settle 3.15), 3.281 s short | 1.58 / 7.815 | 2.958 | 4.192, inside | 0 | 137 |
| route (STAND-IN) | amber_room_heist_1792801257 at aswan's map beat 2 | 2.985 | 3.903 (cut later +0.918, short 0.599) | 3.900 (117) | retimed x1.75 (settle 4.70) | 2.69 / 3.886 | 1.214 | 2.686, inside | 0 | 577 |

Observed on the decoded map clip: during the x1.63 build, consecutive frame steps alternate between one and two
source frames (the delivered MAD zig-zags; ffmpeg's fps after setpts), an uneven cadence for the lens (MO4) to judge.
The scale case is SHORT (x2.00, reading needs 7.815 s on a 4.533 s cut, 3.281 s short; the planner keeps the cut).

Also: caption whole runs (row 7) stand on the real scene at their first burst, else an "ESTIMATED ground", held for the
whole run (labelled); render_surfaces' forced-badge frames record their badge plan (board.json badge_cases), so the
gate accepts an identical badge frame only on a recorded yield; the board's then-and-now cases (Roman, Memnon; both
formats) are labelled STAND-IN: unregistered pairs (then_now.is_registered false on the fixture photos), which
production never draws.

Evidence: `f02r3_map_beat_with_fx_motion_before_after.jpg` (before: fx-board alone, 2.967 s, as drawn; after: the
integration tree at 714e369d, cut 3.900 s, build x1.63 by the retired setpts resample, with curves on the delivered
clock). Superseded: the native redraw's cadence is in docs/reviews/FX-MOTION-2026-12-04/r3_map_cadence*.
