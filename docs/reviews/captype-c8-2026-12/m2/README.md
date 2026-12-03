# Captype c8, round M2 (2026-12-03): the zone and the stack ladder, by construction

Lander rulings on review m1 (S2-1..3, one cause: captype's discrete stack ladder met layout's zone key floor once F4's
exemption was gone). Commits on `claude/freeze-captype-c8`: c406206b (code and tests), d05fce15 (S3-1 path scrub),
then this folder.

## Root cause
- **Captype pins the stat stack's roles to tokens; int6 scaled them.** At int6 781d063f the stat heading is
  `h_spec[0] * scale` (ink 69 at the last scale), the debate heading `display_m * scale` (about 138 px, ink 120) and
  the kicker `kicker * scale` (ink 24). Captype draws the stat heading at display_m's fallback tier (128 px, ink 112)
  at every scale, the kicker at its token (ink 34), the figure on FIGURE_STEPS and the body on its two tiers.
- **On Gol Gumbaz IG s02 no token set fits under the zone's key floor.** The stack, with the ESTIMATED hedge row and
  every role at its smallest token (heading 128, figure 213.33, body 45.33), is 740 px tall (811 to 1551). Under the
  first band position 900 there are 651 px. So `_zone_edge` takes the ruled fallback, `photo_zone_shrunk` at 811.
  This is true at M2 too.
- **The window scorer then picked a crop of the subject.** `_split_ground` ranked its two constructions on the
  region's area clipped to the clear rows. At 811, "full" filled them with 24.8 % of the region, and "zone" held
  93.7 % of it in a smaller area. Area won.
- **S2-2 and S2-3: one scale stepped every role at once.** `stack_at` mapped one scale to every role. At any scale
  under 1, the debate heading fell to tier 1, the body to its fallback, and the figure one step per 0.08. So a stack
  that needed a few px dropped heading AND body together, though one of them alone fits.

## What changed
- **M2-a** (`subject_region.held_visible`, `_split_ground`): the constructions are ranked on the region's visible
  fraction in the clear rows first, then on its clipped area. A tie keeps "zone". Each construction's `visible` is
  recorded in the window record.
- **M2-b** (`_stack_ladder`, `STACK_ROLE_ORDER`): the stack ladder is per role and lexicographic, in the order
  heading, figure, body. Each role is the largest tier whose stack fits under the key floor, with the roles after it
  tried first, so every role is the largest token that fits with the others as drawn.
  - Order: the body steps first. Its one step is 5.6 % (48 to 45.33 on 1440), and both its tiers are ruled body
    tokens. A heading step costs 14 %, a figure step 13-16 %.
  - None fits: the smallest set, then the zone's one ruled fallback.
  - Gaps keep the deepest tier's old scale, so a stack that fits at its first tiers draws exactly as before.
  - The drawn tiers are recorded as `lay.meta["stack_tiers"]`.

## Marks, board rows 5-6 (the board's own social jobs, render_surfaces through production's deck entry)
The measures are review m1's:
- **type:** each text box's largest ink-line run, in px;
- **visible:** the central region intersected with the crop, over the region (0-1 of the photo).

| mark | 754fa13d | int6 781d063f | df9bbb40 | M2 |
|---|---|---|---|---|
| default: slides with a box under both parents | - | - | 4 (IG s07 x3, FB Richat s05) | **1** (FB Richat s05 figure 263 -> 257, ruled OK) |
| default: slides under int6's visible - 2 points | - | - | 1 (Gol IG s02 24.8 %) | **0** (Gol IG s02 93.7 % >= 92.9) |
| second: under both parents / visible | - | - | 1 (Gol IG s02 body, S2-3) / 0 (Gol and Richat only) | **0 / 0** (50 slides) |
| second-colours, Gol, Nazca 1793247464 and Richat: under both parents / visible | no board | - | no board | **1 / 0** (38 slides; the 1 is FB Richat s05's figure 263 -> 257, the case ruled OK on default) |
| Gol IG s02 window, default | dome in frame | 883, zone, 94.9 % | 811, full, 24.8 % | 811, zone, 93.7 % |
| IG s07 debate heading ink (Gol, Nazca x2) | 130 | 120 | 112 | **130** |
| second Gol IG s02 body / figure lockup | 47 / - | 47 / 137 | 44 / 135 | **47 / 135** |
| LF1 band edges, default IG / FB | - | {883:1, 900:19, 1080:5} / {747:6, 900:14, 1080:5} | {811:1, ...} / same | {811:1, 900:19, 1080:5} / {747:6, 900:14, 1080:5} |
| hard edges / empty ink bands (default, second, second-colours) | - | 0 / 0 | 0 / 0 | 0 / 0 on all three |
| Story drawn-without rows: default / second | - | 8 of 8 / 7 of 8 | 8 of 8 / - | 8 of 8 / 7 of 8 |
| F4: copy at or under the foot, on ink (stat slides) | - | - | holds | holds (Gol IG s02 811/811, margin-vs-ink <= 1) |
| captype line measures, default: one-word rows / closed ends / faults | - | - | 48 / 0 / 4 unit_split | 48 / 0 / 4 unit_split |

**Every photo window the M2-a rule moved** (the crop changed and the region shows more):
- default: 38 of 50 slides, each visible fraction up by 38.9 points or more;
- second: 34 of 50;
- second-colours: 14 of 26 (Gol, Nazca 1793247464) plus Richat's.

Against int6, the only fall is Gol IG s02: 1.2 points, within the 2-point mark. Most of these windows now show more
of the photograph at a smaller scale (see the Nazca and Richat pairs). That is the ruled trade-off, subject
visibility over one system. It is a large visual change, flagged for the lander.

**(1) vs (2):** no slide had to choose. Gol IG s02 keeps captype's tokens and the 811 window; its subject is held by
M2-a.

## Pairs (half size, 754fa13d | int6 | df9bbb40 | M2; second-colours int6 | M2)
- `s02_ig_gol_default.jpg`: the dome back in the 811 window (S2-1).
- `s07_ig_gol_default.jpg`, `s07_ig_nazca47464_default.jpg`: the debate heading at display_m 149.33 (S2-2).
- `s02_ig_gol_second.jpg`: the body back at 48 (S2-3).
- `s02_ig_gol_second-colours.jpg`.
- `s02_fb_gol_default.jpg`, `s05_fb_richat_default.jpg`: FB figure slides.
- `s02_ig_nazca47464_default.jpg`, `s01_ig_richat_default.jpg`: two of the windows M2-a moved.

## Not measured
- Second-colours for Nazca 1793251266 (the time box; its twin, Nazca 1793247464, was measured).
- No 754fa13d or df9bbb40 board exists for second-colours. Mark (1) needs 754fa13d only where a box is under
  int6, and there is no such box.

## Round M2-c (2026-12-03): the visible fraction in a 2-point tie band
Lander ruling on the M2 hand-back: a strict visible-first key might flip windows on tiny differences. M2-c ranks
the visible fraction in a tie band. Constructions within 2 points of the best one are tied, and among the tied the
int6 rule decides: the larger clipped area, and equal area keeps "zone" (`_split_ground`, `VISIBLE_TIE = 0.02`).
- **Tests** (`tests/test_captype_c8_m2.py`): five cases, including the band's edge at exactly 2 points. Each case
  fails one reverted rule. The strict key fails 3 cases and the area-only rule fails 2 (plus the m1 crop test, the
  real-photo pick test and the restated r3 test). Revert table: each reverted rule fails tests.
- **Result on the board: M2-c draws exactly what M2 drew.** Every M2-c frame of rows 5-6 is byte-identical to M2's:
  - default: 64 of 64 frames;
  - second-colours: 48 of 48 frames that M2 rendered (Gol, Nazca 1793247464, Richat);
  - second: see the marks table.
  No window M2 moved was within 2 points. The smallest move is 38.9 points.

### Mark (b): window churn against int6 781d063f
The visible measure is review m1's: the central region intersected with the crop, over the region. Every subject
region on these boards is the central fallback (`subject_source` central, confidence 0 on all 58 records), so
"visible" measures a fixed central box, not a detected subject. The lander should weigh this. The window moves keep
the middle 70 x 76 % of the photograph in view. No detected subject is involved.

38 of 50 slides differ from int6 on default; second-colours has the same 38 with the same numbers. 37 are the
window rule; each gains 38.9 to 69.5 points. The 38th is Gol IG s02. Its window rule is the same ("zone" in both),
but its foot moved 883 -> 811 (the ruled stack fallback). It shows 93.7 against 94.9, which is ruled OK (>= 92.9).
The ruling expected "a handful, not 38". The measure says the 38 are real: none is a tie-band case.

| slide | copy | foot int6 / M2-c | visible % int6 | visible % M2 | visible % M2-c | gain | > 2 pts |
|---|---|---|---|---|---|---|---|
| 1793278143 s02 | IG | 883 / 811 | 94.9 | 93.7 | 93.7 | -1.2 | NO |
| 1793278143 s01 | FB | 900 / 900 | 22.8 | 92.3 | 92.3 | +69.5 | yes |
| 1793247464 s01 | IG | 900 / 900 | 41.6 | 95.3 | 95.3 | +53.6 | yes |
| 1793247464 s02 | IG | 900 / 900 | 41.8 | 95.0 | 95.0 | +53.2 | yes |
| 1793247464 s03 | IG | 900 / 900 | 41.8 | 95.0 | 95.0 | +53.2 | yes |
| 1793247464 s04 | IG | 1080 / 1080 | 51.9 | 99.0 | 99.0 | +47.1 | yes |
| 1793247464 s05 | IG | 1080 / 1080 | 51.9 | 99.0 | 99.0 | +47.1 | yes |
| 1793247464 s07 | IG | 900 / 900 | 41.8 | 95.0 | 95.0 | +53.2 | yes |
| 1793247464 s01 | FB | 900 / 900 | 33.8 | 83.4 | 83.4 | +49.5 | yes |
| 1793247464 s02 | FB | 900 / 900 | 50.3 | 96.6 | 96.6 | +46.3 | yes |
| 1793247464 s03 | FB | 900 / 900 | 50.3 | 96.6 | 96.6 | +46.3 | yes |
| 1793247464 s04 | FB | 1080 / 1080 | 60.4 | 99.3 | 99.3 | +38.9 | yes |
| 1793247464 s05 | FB | 1080 / 1080 | 60.4 | 99.3 | 99.3 | +38.9 | yes |
| 1793247464 s07 | FB | 747 / 747 | 41.8 | 92.8 | 92.8 | +51.0 | yes |
| 1793251266 s01 | IG | 900 / 900 | 37.5 | 95.8 | 95.8 | +58.3 | yes |
| 1793251266 s02 | IG | 900 / 900 | 41.8 | 95.0 | 95.0 | +53.2 | yes |
| 1793251266 s03 | IG | 900 / 900 | 41.8 | 95.0 | 95.0 | +53.2 | yes |
| 1793251266 s04 | IG | 1080 / 1080 | 51.9 | 99.0 | 99.0 | +47.1 | yes |
| 1793251266 s05 | IG | 1080 / 1080 | 51.9 | 99.0 | 99.0 | +47.1 | yes |
| 1793251266 s07 | IG | 900 / 900 | 37.5 | 95.8 | 95.8 | +58.3 | yes |
| 1793251266 s01 | FB | 900 / 900 | 30.5 | 89.6 | 89.6 | +59.2 | yes |
| 1793251266 s02 | FB | 900 / 900 | 50.3 | 96.6 | 96.6 | +46.3 | yes |
| 1793251266 s03 | FB | 900 / 900 | 50.3 | 96.6 | 96.6 | +46.3 | yes |
| 1793251266 s04 | FB | 1080 / 1080 | 60.4 | 99.3 | 99.3 | +38.9 | yes |
| 1793251266 s05 | FB | 1080 / 1080 | 60.4 | 99.3 | 99.3 | +38.9 | yes |
| 1793251266 s07 | FB | 747 / 747 | 37.4 | 93.6 | 93.6 | +56.1 | yes |
| 1793272675 s01 | IG | 900 / 900 | 31.8 | 97.5 | 97.5 | +65.6 | yes |
| 1793272675 s03 | IG | 900 / 900 | 41.7 | 95.2 | 95.2 | +53.6 | yes |
| 1793272675 s04 | IG | 900 / 900 | 41.5 | 95.4 | 95.4 | +53.9 | yes |
| 1793272675 s05 | IG | 900 / 900 | 33.3 | 88.0 | 88.0 | +54.7 | yes |
| 1793272675 s06 | IG | 1080 / 1080 | 51.7 | 99.0 | 99.0 | +47.3 | yes |
| 1793272675 s07 | IG | 900 / 900 | 41.7 | 95.2 | 95.2 | +53.6 | yes |
| 1793272675 s01 | FB | 900 / 900 | 25.9 | 94.0 | 94.0 | +68.1 | yes |
| 1793272675 s03 | FB | 900 / 900 | 50.1 | 96.6 | 96.6 | +46.5 | yes |
| 1793272675 s04 | FB | 900 / 900 | 49.9 | 96.6 | 96.6 | +46.7 | yes |
| 1793272675 s05 | FB | 747 / 747 | 33.3 | 88.0 | 88.0 | +54.7 | yes |
| 1793272675 s06 | FB | 1080 / 1080 | 60.2 | 99.3 | 99.3 | +39.2 | yes |
| 1793272675 s07 | FB | 747 / 747 | 41.6 | 93.0 | 93.0 | +51.4 | yes |

slides with a photo window 50; windows differing from int6: M2 38, M2-c 38; churned not > 2 points: 1

Strips (quarter size, int6 on top, M2-c below, the churned slides only, default palette):
`churn_default_<run>_<ig|fb>.jpg`, one per run and copy.

### Mark (a): the M2 marks at M2-c
Rendered at 8dccfb0a with the same jobs and tools as M2: rows 5-6, four runs per palette, one process per palette.
Second-colours now includes Nazca 1793251266.

| mark | M2 | M2-c |
|---|---|---|
| default, 50 slides: boxes under both parents / visible < int6 - 2 points | 1 (FB Richat s05, ruled) / 0 | **1 / 0** (same slide) |
| second, 50 slides: under both parents / visible | 0 / 0 | **0 / 0** |
| second-colours, 50 slides (incl. Nazca 1793251266): under both parents / visible | 1 / 0 (38 slides) | **1 / 0** (FB Richat s05 figure 263 -> 257, ruled) |
| S2-1 Gol IG s02 default: foot, visible | 811, 93.7 % | **811, 93.7 %** (>= 92.9) |
| S2-2 IG s07 debate heading ink: Gol, Nazca 1793247464, Nazca 1793251266 (default and colours) | 130 | **130** on all six |
| S2-3 second Gol IG s02: body ink / figure lockup | 47 / 135 | **47 / 135** (body token 48) |
| band edges default IG / FB | {811:1, 900:19, 1080:5} / {747:6, 900:14, 1080:5} | **same**; colours same; second {900:11, 1080:14} / {747:1, 900:5, 927:5, 1080:14} = int6 |
| hard edges / empty ink bands, all three palettes | 0 / 0 | **0 / 0** |
| Story drawn-without rows default / second / colours | 8/8, 7/8, 4/4 (2 runs) | **8/8, 7/8, 8/8** (4 runs) |
| F4: copy at or under the foot, on ink | holds | **holds** (every stat slide gap >= 0, margin-vs-ink 0) |
| captype line measures (one-word rows / closed ends / faults), default; second | 48/0/4; 22/0/2 (Gol, Richat) | **48/0/4; 44/0/2** (four runs) |
| window churn vs int6 (default / second / colours) | 38 / 34 / 14 of 26 rendered | **38 / 34 / 38**; every window-rule move > 2 points (min +38.9); the one fall is Gol IG s02 -1.2 (foot, ruled) |
