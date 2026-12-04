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
- The cut is compose_video's: clip lengths on the frame grid, the clip read for its beat, its last frame held, trimmed
  (composer_cut). `composer_rule` reads compose_video's source at the board's tree and refuses the beat cases with the
  reason when that rule changes (FX-MOTION is changing how graphics fit short beats: the board then says so instead
  of drawing a stale cut; update composer_cut with the new rule).
- Each case: clips/beat_<kind>__<run>__916.mp4 (delivery encoder), row12_motion_<kind>__<run>__916 (strip),
  _curves (the renderer's whole choreography against the cut), _timing (beat, cut, share shown, unfinished pixels on
  the last shown frame, when the drawing completes) and _rest (the renderer's last frame, labelled shown or NOT
  shown). board.json clips[...]["beat"] records the beat for the gate.

Measured on single renders of this branch (scratch, not committed):

| kind | run, beat | planned beat (s) | shipped cut (s, frames) | share of the 6.0 s choreography shown | drawing complete at (s) | complete inside the beat | pixels unfinished on the last shown frame (half res) | refused tries | draw+encode (s) |
|---|---|---|---|---|---|---|---|---|---|
| map | unfinished_obelisk_aswan_1793056896 beat 2 | 2.985 | 2.967 (89) | 0.494 | 3.20 | no (the scale bar's figures land after the cut) | 625 | 0 | 260 |
| number | richat_structure_sahara_eye_1796358116 beat 6 | 3.342 | 3.333 (100) | 0.556 | 0.80 | yes | 0 | 0 | 64 |
| timeline | roman_self_healing_concrete_1793163918 beat 2 | 3.992 | 4.000 (120) | 0.667 | 5.07 | no | 14734 | 0 | 29 |
| scale | wieliczka_salt_mine_1792974672 beat 6 | 4.528 | 4.533 (136) | 0.756 | 5.77 | no | 5534 | 0 | 105 |
| route (STAND-IN) | amber_room_heist_1792801257, cut at the map's beat | 2.985 | 2.967 (89) | 0.494 | 4.70 | no | 7920 | 0 | 674 |

Evidence: `f02_map_beat_before_after.jpg` (before: the only map evidence on board A, the renderer's last frame at
6.0 s as a still; after: the map beat clip's frames and its curves).

## S6 / F05: the forced-badge caption case shows the badge

`board_extras.badge_ground`, called from caption_frames for the badge variant; board.json "badge_cases".

- Root cause: the Amber caption case's ground is the run's number graphic (fixtures.background_at estimates the
  graphic at 0 s), and the badge is forced on over it. Production (clear_badge_intervals / badge_plan,
  RECON_BADGE_RULE) yields the badge wherever a graphic's corner is taken, so the badge yielded over the whole clip:
  clips/captions__amber_room_heist__badge__encoded.mp4 = the plain clip (sha256 89dfbaf8 both, board A).
- Fix: when the forced badge would yield over the whole clip, the badge case takes the run's REAL scene at t (the
  master's scene order on the planner's beats): Amber at t = 2.09 s is scene 1 (0.00-4.63 s), the photo
  07_commons.jpg, not the graphic (which starts at 4.63 s). Production draws the badge on a picture beat, never a
  graphic. With no such scene the yield stays and the tile says "RECORDED OMISSION ... equal to the plain case by
  design"; either way board.json "badge_cases" records the ground and why.
- Measured (single render, this branch): the plain clip is unchanged (sha256 89dfbaf8, = board A); the badge clip is
  0d8e56ae, its badge plan one stretch 0.00-48.87 s at top_left (shown). The Richat 16:9 case is not on a graphic
  ground and keeps its ground (the rule only acts when the badge would yield whole).

Evidence: `s6_amber_badge_before_after.jpg`.

Open (reported, not changed): the plain Amber caption case is also drawn on the number graphic at t = 2.09 s, where
production shows scene 1's photo (fixtures.background_at's start estimate). That case is the board's caption-over-
graphic probe (cycle 6, panel 7 C4); changing its ground is a lander decision.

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
