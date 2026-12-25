# The carousel's photo band (rc92, 2026-12-25)

The band's crop was centred on the median subject and cut the heads off the Colossi of Memnon. Rulings, 25 December: the
text gives up the room it left empty under its last line; the photograph fills everything between the masthead and the
text and keeps its top; an upright one first gives up its foot and is then set as large as the band allows; two
photographs fill the band.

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
  the top, up to 10 %, then at the foot again, 37 % in all, so that a square photograph fills a two-line slide.
- **Upright photograph** that would lose more: what is plain at its top goes (clear or softly clouded sky, a bare wall,
  black: `plain_top` with SKY_EDGE and SKY_DRIFT), then 37 % at its foot, and the rest is as large as the band is high, its
  first detail clear of the header; where that comes to 88 % of the full width it fills it. A subject's own top is never
  given up for size: the gate of "Three Sacred Tiers" starts at the photograph's edge and stays 68 % wide.
- **A print on a mount**: the even sheet round it is cut on all four sides (`photo_fitness.mount_box`: a rectangle with four
  straight sides in one even field). In the 738 photographs of the pools it finds two, both rightly.
- A wide one loses its sides evenly; a panorama that would lose over 45 % of its width to fill the band
  loses 45 % and stands on the text, some ink above it. One four times as wide as high or more is one long thing (the
  chisel, 4.2 : 1, the only such picture of the pools) and is shown whole.
- A trusted subject box is held whole, foot included, at the largest scale that holds it.
- **Two photographs**: side by side where their mean shape is 1.1 or under, their tops kept; else one over the other over
  the full width, each centred in its window as before. Both windows are always filled.
- A drawing on a diagram slide ends over the kicker where a long body lifts it (the Derinkuyu scale ran under its text).
- The header band, the soft edge at the foot and Facebook's photograph from the slide's top are as they were. An upright
  photograph on a Facebook inside slide starts at y 180, where its collage begins.

## Measured on the 119 photographs with a labelled subject

Before is the band as shipped, last the first version of this rule (nothing given up at the top), now the final one.

| Slide | Top of the subject cut: before, last, now | Photo width of the slide, mean: before, last, now | Subject visible, mean: before, last, now |
|---|---|---|---|
| Instagram, two-line | 87, 9, 9 | 100 %, 86 %, 87 % | 62 %, 78 %, 78 % |
| Instagram, one-line | 74, 7, 7 | 100 %, 93 %, 94 % | 69 %, 80 %, 80 % |
| Facebook, two-line | 76, 9, 9 | 100 %, 82 %, 83 % | 68 %, 79 %, 79 % |
| Facebook, one-line | 67, 7, 7 | 100 %, 88 %, 89 % | 71 %, 81 %, 81 % |

Calculated from the labels, no slide drawn. "Cut" is more than 3 % of the subject's height at its top; no photograph is newly
cut. SKY_EDGE and SKY_DRIFT are the loosest pair that holds this: the next step (20, 40) cuts one more. The means move
little because few of the labelled photographs have a plain top; the slides that do gain much, as `carousel-plain-top.jpg`
shows (before, last, now).

## Approved carousels

A deck is drawn at its slot. A drawing that an approved run was approved with, or was previewed with since, is now
kept when only the code changed (`carousel_lazy.draw`, `approved`); a release used to redraw it. An approved carousel
nobody has previewed has no drawing and is drawn in the new layout.

## Rounds

1: a scanned sheet's edge showed over a painting whose figures sank into the fade: the frame is left out and up to a
tenth is lost at the top. 2: a panorama as a thin strip: it fills the band. 3: whole photographs hung in mid-band with a
hard foot: they stand on the soft edge; the diagram ran under its kicker. 4: whole uprights were small insets again and
two wide photographs left half the band empty: the rules above. 5: photographs with an
empty top were smaller than before the change: the plain top and the mount go. 6: nothing found but the points below.

## Weak slides that remain

- The foot goes first, so some upright photographs lose their subject (independent review, M2): what stands at the foot
  of the picture, as the skulls and the Archimedes print do. It is the price of whole heads on the others. Reviewed
  subject boxes settle it, in a later release.
- An upright photograph still has some ink beside it, and loses a standing figure's legs.
- A panorama has some ink above it, and the chisel, whole, much of it.
- A very narrow photograph (a window, 0.23 to 0.33) stays a third of the width or less.
- Facebook's collage still cuts the top 180 px of a photograph that starts at the slide's top.
