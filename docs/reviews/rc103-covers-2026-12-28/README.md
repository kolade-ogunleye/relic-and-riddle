# One place for the type of every cover (2026-12-28)

Operator, 28 December: side by side in the profile grid the covers' text stood at two heights (Richat and the Colossi at
y 1146, the Amber Room 66 px lower). It has to stand at one place, however the photograph is placed.

`before-after.jpg`: 33 covers as a three-column grid, before and after. `options.jpg`: the ways to hang a long headline. `measurements.json`: every baseline, the
photograph's edges and the lowest contrast.

## Why it differed

The stack was set up from its foot, and there were several feet. y of the 1080 x 1920 cover, two-row headline:

| Layout | When | Eyebrow | Row 1 | Row 2 | Tagline | Fixed by |
|---|---|---|---|---|---|---|
| Wide, full width (`photo_over_ink`, `full_bleed`) | every wide photograph | 1149 to 1156 | 1272 | 1377 | 1433 | foot 1434 |
| Upright or whole photograph | shape 1.2 or under; a wide one with no fit crop | 1215 to 1222 | 1338 | 1443 | 1499 | foot 1500 (rc92, for a larger photograph) |
| Paper card | fallback only | 1164 | 1283 | 1390 | 1446 | foot 1447, left margin 96 and not 84 |
| lower_third, minimal, monument | redraws of old covers; monument also as a fallback | own | own | own | own | own stacks |

Two more causes in every layout: a row's height was its ink, so a comma or an accent moved the lines over it by 7 to 20 px,
and a third headline row moved the eyebrow up by 105 px.

## The rule (`src/cover_design.py`, `_hang`)

- The block hangs from the eyebrow's baseline, y **1156**, and grows down: caps at 1128, rows 105 px apart. Left edge 84.
  Lines are set by baseline and cap height, so letters, sizes and commas move nothing. An accent on a headline row moves
  that row down just enough to clear the line above it.
- 1156 is where the wide covers' text already stood, so new covers line up with most of the ones posted.
- A headline that would take three rows is set at the lockup's fallback size (92 px, not 108): most then hold two rows,
  and three still end over y 1500 (the centre square; Instagram's view count starts there). A block still too tall is
  lifted by what is over, and recorded (`type_lifted`); none of 151 real headlines needs it.
- The photograph ends over y 1128 on every cover: 40 px over it when it stands whole, 10 px when it fades out.
- The paper card and lower_third hang from the same line. `monument` (its figure is the hero) and `minimal` (type over the
  photograph) are other constructions and keep theirs; neither is chosen for a new cover, and the monument is only the
  grid proof's fallback, which none of the recorded runs used.

## Top or foot

Hung from the eyebrow, a row in the grid lines up in the eyebrow and the first headline row, whatever follows. Standing
on the tagline, a three-row headline lifts the eyebrow and cuts 105 px off the photograph beside its neighbours. With the
smaller size nearly every headline has two rows, so the foot lines up too.

## Nearly square photographs

With the type 66 px higher, a photograph between about 1.05 and 1.13 in shape was too high for `edge_to_edge` and would
have stood in a frame of ink; the blind raters of rc92 preferred it edge to edge. `near_square` lets it run the full width
from y 240 to the fade's end at 1118. Nothing of the picture is lost at its top: the first version took up to 6.5 % there
by salience and cut heads (review, `heads.jpg`). Only the photograph's own straight black border goes, and what is plain
at its top (`plain_top`) runs up over y 240. Its foot gives the rest, under the fade, up to about 15 % of the height,
judged by the rules of an unreviewed wide photograph's crop (`photo_fitness`): half the salience in view, the central half
inside. They refuse, or a reviewed box is there: as before. `near-square.jpg`: six photographs of the pools, before,
without `near_square` and with it.

- The Amber Room autochrome shows a small part of its rounded corners: its black strips go, but the corners reach
  into rows with picture in them. A crop without them loses about 3 % of the picture at the top.
- What ends low in the picture (the trepanation drill's crown) runs into the fade, as on wide photographs. A reviewed
  subject box settles that.

## For later

- Stacked accents (a cedilla over an acute or a ring) lift the block by up to 20 px and leave a wide gap between the rows.
- The paper card and lower_third (fallback and redraws of old covers) are lifted by long or accented copy.

## Cost

An upright photograph's zone is 66 px lower (848 px, was about 914): 7 % smaller. The hero pick judges the same window as
the drawing (`COVER_TYPE_TOP`, was 1180), so a photograph's fit is not judged in a window 52 px taller than the drawn one.

## Covers already made

A review is bound to the cover file's bytes, not to this code. An approved or booked episode's cover changes only by
Re-render, which asks for a new approval.
