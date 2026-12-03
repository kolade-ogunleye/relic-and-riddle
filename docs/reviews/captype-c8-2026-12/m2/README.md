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
