# rc90 lane "motion": every animated graphic moves without ticks, flashes or jumps (2026-12-24)

Base 5618fc53, branch claude/rc90-motion. Source: the confirmed findings of the 23 December motion review of rc89's
production clips. Measured on lossless renders of the base and of this branch from the same facts (the production
sample's number cards, timelines and maps; the test inputs for the graphics the sample does not have). A photograph from
the sample stands in for each run's own hero, so its backdrop is not the shipped one. Affects both modes: production's
`main.py daemon` and development's `main.py bot` draw with this code.

## What was wrong, in one line

Everything that moved was placed on whole pixels, or drawn see-through over its own copy. Now a moving word is its
resting pixels under one fractional transform (`src/moving_text.py`), and a change of colour is one plate between two
colours (`TextPlate.stepped`).

## Before and after

| What the viewer saw | Before | After |
|---|---|---|
| Two-card numbers and timelines: gold figures flash dark twice | luma 185 falls to 142-148 | stays at 183-185 |
| Their grey words dip under their resting grey | 139-151, resting at 177 | never under 177 |
| 16:9 number cards: the figure's right edge goes back | up to 0.67 px | 0.00 px |
| 16:9 number cards: longest tick / frames it stands still while settling | 1.66-5.71 px / 3-12 | 0.12-1.95 px / 0-1 (note 1) |
| 9:16 number cards: figure's height ticks | 0.88-1.85 px | 0.09-0.17 px |
| Digits against each other, range over its unit | up to 1 px; the last digit crossed the unit | one transform for figure, dash and unit |
| Map: the home's name while it fades in | not drawn, or up to 70 px off its land, then a jump | within 0.1 px of its map point |
| Map: a neighbour's name carried by the zoom, frame to frame | up to 1.23 px | within 0.1 px |
| Map: a neighbour named twice (faded out, came back elsewhere) | yes | once, at rest |
| Map: last target ring | cut at 92-94 % opacity | always finishes |
| Map: pin | 4 frames squashed, then a snap; whole on its first frame | one damped swing over 9 frames; fades in |
| Section labels as they step back | 24 levels under their resting level | within 2 |
| Chapter numeral, quote mark | notches of 0.3-1.6 px, back by 0.6 px | no step over 0.12 px, none back |
| Then-and-now divider at the end of its wipe | whole pixels | parts of a pixel |

Note 1: the 1.95 px is Richat's range, read against a photograph; on a flat ground the test holds it to 0.12 px.

## What changed

- `src/moving_text.py` (new): `Move` (scale about a point, then a shift) and `Mask`. The resting mask's edges are rebuilt
  at 4x, moved, and averaged back; what is left over is moved at 1x and added, so a move of nothing returns the resting
  pixels byte for byte and there is no hand-over step. Edge contrast stays above 90 % at any fraction (a plain cubic
  shift: down to 68-75 % by the squared measure).
- `src/typography.py`: `TextPlate.shifted` (crop, box and baseline together), `stepped`, `draw_moved`; `draw` takes a
  fraction. A label on held plates of two rows shows no seam between them as it rises.
- Number cards (`_stat_clip`): no font size a frame, no glyph placed alone, no RANGE_TRACK. Fade, rise and scale end
  together after 0.6 s. `STAT_ARRIVAL` has the two values asked for: "settle" (default) and "fade" (in place, no rise).
- Timelines: nodes, rings, the spine's tip and the flags antialiased while they change; the last event but one no longer
  steps back for the 0.6 s before everything returns to full.
- A build drawn faster keeps every landing time and starts entrances earlier (`entrance_span`): 0.3 s at least as
  delivered. The return to full ends 0.4 s before the cut or stays behind it (`restore_at`); a clip drawn at normal speed
  whose beat would cut the return is drawn again for that beat (`graphic_timing.restore_cut`, main's existing redraw).
- Maps: names ride their exact map point; the calm behind a name comes in over 8 frames; the globe turns in 0.02 degree
  steps; the site's plate rises by parts of a pixel; a 180-degree shutter on fast zooms only,
  and not on a map with a neighbour's name in its base, which it would blur.
- Scale drawing: no push over the words, no squash. Section: its 2 % drift, the same fault, is gone too.
- Route: a supersampled head, an arrow that grows, a journey that sets off and arrives gently.
- Design cards, end card, loop card, then-and-now, photo callouts: the same rules. In a callout the words keep one fixed
  place on their plate, the one they have always rested at.

## Resting frames

Identical to the byte, with identical contrast records, for timelines, sections, chapter, myth, quote and
end cards in both orientations, for Gol Gumbaz's map in both, and for the other maps, the route, the hook card and the
then-and-now in 9:16 (their 16:9 was not compared). Exceptions:

1. Scale drawings: 421 to 3,786 of 2,073,600 pixels differ by 1 level (2 at most; the most is a length
   lying in 16:9). The old push ended at a scale of 0.99999, not 1, on the file's last frame, so that frame was itself resampled. One graded ratio of the 16:9 height
   drawing moves from 8.89 to 8.91.
2. Callouts (switched off in production): the still is identical; the recorded lowest ratios of a label move by at most
   0.03 of 16.5, because the frame they are read on now draws the words at a fraction of a pixel.

3. Number cards: their photo ground is sampled with Lanczos, not bilinearly, so it no longer goes soft after its first
   frame. This changes the resting ground, and with it the records. All eight production cards in both orientations,
   measured again: the lowest contrast, drawn or graded, is 4.86:1 against the 4.5 gate, at most 0.30 from before where
   both were measured. Two of the six cards compared took another halo step on the sharper ground (Gol Gumbaz and Richat,
   9:16); the words' place, size and colour are the same. Drawing a card now takes 24-32 s; the base takes 34-80.

## Left out, with the reason

- The order in which a map's names arrive, and slower or capped zooms: design.
- One fault seen in passing belongs to the layout lane: "10,000–20,000" rests 20 px past the text box in 9:16 and 14 px
  in 16:9, so that pair gets no settle (a group is never scaled out of the box).
- A map whose only opening name also stands at rest now opens without a name (Great Zimbabwe, until 1.9 s).
- One map's home name comes in later: MEXICO on Monte Albán from 1.30 s, not 0.63 s. The rule is unchanged (every travel
  frame must read at the text gate, as drawn), but the name now stands at its exact place, and on one frame one letter
  there crosses a dark fold of the relief: 3.36:1, where the rounded place read 4.80:1. The other two production maps
  rendered here keep their times.

## Render time

Seconds of drawing for a clip of 180 frames, both trees on the same shared, loaded workstation: read them as "no slower",
not as exact ratios. Encoding is not in them.

| Graphic | Before | After |
|---|---|---|
| Number cards, with the Lanczos ground (6 clips before, 16 after) | 34-80 | 24-32 |
| Timelines (6) | 6-19 | 4-17 |
| Scale drawings (4) | 62-108 | 21-100 |
| Section 9:16 / 16:9, two runs each, interleaved | 51-55 / 49-51 | 15-17 / 17-18 |
| Chapter, myth, quote (6) | 6-24 | 6-17 |
| Photo callouts 9:16 | 134 | 117 |
| Locator, synthetic (planning included) | 73-131 | 70 |
| Gol Gumbaz 9:16 (planning included) | 487 | 484 |
| Great Zimbabwe 9:16 (planning included) | 118-190 | 132 |

The shutter takes 0.13 s a frame here, on at most the 66 frames of the travel: under 9 s a map. A held map view is now
sampled once instead of on each of its 114 frames, which pays for it.

## Whole-pixel placement searched for again

Fixed: every item above. Harmless and left: the fading tail of a 16:9 spine (its end is at no opacity); break marks and
ruler ticks (they appear, they do not move); the trail behind the section's lantern (its end is under the lantern); the
photo split of the then-and-now wipe (under the divider) and its fast frames (over 8 px each); the seas' names, the globe
and the credits (they only fade).

## After the review (fix round 1)

- F1: a name's field on a crop that is all land drew black bars beside it (OpenCV's largest float became NaN). Every
  distance in `src/graphics.py` now goes through `edge_distance`, which is finite where a mask has no edge; the check
  found the same fault overflowing for homes too small for the neighbours' coarse mask (offshore sites). And a RuntimeWarning raised in `src/graphics.py` now fails a test run (`pytest.ini`).
- F2: SYRIA on Derinkuyu, a name in the map's base, keeps all its edges (0.80 of them under the shutter).
- F3: a plate shifted by whole pixels takes its held plate along.
- F4: a check for each of the 11 mutations that survived the review.
- F5, F6: `moving_text.py` is a source of the design cards' cache; `draw_halo` and an unread constant are gone.
- The section draws in about a third of the base's time: each word is composited in its own box, not over the whole frame.

For the design lane, not done here: let a map name's calm travel with it, clipped to its country. MEXICO on Monte Albán
would then hold from the first frame.

## Tests

`tests/test_rc90_motion.py` renders each graphic type and measures its frames, in both orientations (callouts in 9:16),
and the number cards, timelines and schedules at the fastest build too. As first written,
59 of its 62 tests failed on 5618fc53; the three that passed there guard the resting frame.
