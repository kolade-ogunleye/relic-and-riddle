# The carousel's photo band (rc92, 2026-12-25)

The band's crop was centred on the median subject and cut the heads off the Colossi of Memnon. Ruling, 25 December: the
text gives up the room it left empty under its last line; the photograph fills everything between the masthead and the
text and keeps its top; it is shown whole only where even that band would cut more than about a third of its height.

`carousel-before-after.jpg`: 37 slides of 13 real decks as made (the 36 and one more), over the same slides now, then the closing
slides, the two-photo slides, the diagram slides and more of Facebook's copy. (The two Gol Gumbaz slides before are an
older drawing.)

## The rule (`src/multi_format.py`)

- **Text** (`key_line`): Instagram's stacks end at y 1717 of 1800 (they ended at 1551), the lowest `_footer_top` allows;
  the page dots lie under the media and no mark of the viewer reaches it. Facebook's end at y 1593 of 1800 (1551): its
  collage shows each photo's centre square, y 180 to 1620, and the text has to stay in it. Sizes are unchanged. On a
  content slide a body shorter than its deck's frame still ends higher: the kicker and heading lines stay shared.
- **Band** (`_zone_edge`): down to the text, wherever that begins. It had two fixed positions.

| Band | Two-line heading | One-line heading |
|---|---|---|
| Instagram | 1440 x 923, 1.56 : 1 (was 748, 1.93 : 1) | 1440 x 1101, 1.31 : 1 (was 928, 1.55 : 1) |
| Facebook, inside slides | 1440 x 951, 1.51 : 1 (was 900, 1.60 : 1) | 1440 x 1131, 1.27 : 1 (was 1080, 1.33 : 1) |

- **Photograph** (`zone_window`): fills the band. What does not fit is lost at the foot, up to 20 % of its height, then at
  the top, up to 10 %, then at the foot again. Over 37 % of its height it is shown whole, as large as it goes, on the
  text's soft edge. (37 and not 33, so that a square photograph fills a two-line slide.) A wide one loses its sides evenly;
  over 45 % of its width it is shown whole. A trusted subject box is held whole.
- **Two photographs**: the same rule in each of two windows, one over the other or side by side, whichever shows more.
- A drawing on a diagram slide ends over the kicker where a long body lifts it (the Derinkuyu scale ran under its text).
- The header band, the soft edge at the foot and Facebook's photograph from the slide's top are as they were. A whole
  photograph on a Facebook inside slide starts at y 180, where its collage begins.

## Measured on the 119 photographs with a labelled subject

| Slide | Top of the subject cut before | after | Subject visible before | after | At least 90 % visible before | after |
|---|---|---|---|---|---|---|
| Instagram, two-line | 87 | 9 | 62 % | 92 % | 21 | 85 |
| Instagram, one-line | 74 | 7 | 69 % | 95 % | 34 | 93 |
| Facebook, two-line | 76 | 9 | 68 % | 93 % | 33 | 87 |
| Facebook, one-line | 67 | 7 | 71 % | 95 % | 34 | 92 |
| Facebook, two-line, in its collage | 95 | 39 | 58 % | 89 % | 18 | 71 |

"Cut" is more than 3 % of the subject's height. Of the 9 on Instagram none loses more than 10 %; 71 of the 87 did.
About 48 of the 119 (upright ones, narrower than 0.98 on a two-line slide and 0.83 on a one-line one) are shown whole.

## Approved carousels

A deck is drawn at its slot. A drawing that an approved run was approved with, or was previewed with since, is now
kept when only the code changed (`carousel_lazy.draw`, `approved`); a release used to redraw it. An approved carousel
nobody has previewed has no drawing and is drawn in the new layout.

## Rounds

1: a scanned sheet's edge showed over a painting whose figures sank into the fade: the frame is left out and up to a
tenth is lost at the top. 2: a panorama as a thin strip: it fills the band. 3: whole photographs hung in mid-band with a
hard foot: they stand on the soft edge; the diagram ran under its kicker. 4: nothing found but the points below.

## Weak slides that remain

- An upright photograph is whole with ink beside it, by the ruling; a small print on a wide mount stays small.
- Two wide photographs on one slide fill about half of the band: neither window's shape suits them.
- Facebook's collage still cuts the top 180 px of a photograph that starts at the slide's top.
