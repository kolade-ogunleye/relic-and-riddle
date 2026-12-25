# The cover of an upright photograph (rc92, 2026-12-25)

Operator ruling, 25 December: on covers with an upright photograph the picture is far too small and leaves black space.
"It's better if the entire subject is visible where feasible, but it should just about take the entire space; some
margin is reasonable." Wide photographs keep filling the top.

`before-after.jpg` shows eight of the stress covers at half size, before and after, whole and as the 3:4 profile grid
shows them. `measurements.json` holds every cover's figures.

## The rule (`src/cover_design.py`)

- The zone is the 3:4 grid's top (y 240) down to 40 px over the type. The type's foot moves from y 1434 to y 1500.
- The whole photograph is set as large as it goes in that zone, 40 px of ink at each side at least (`upright_place`).
- Room above the subject: the rows at the photograph's top with no edge in any column, in brightness or in colour, sharp
  or soft (`plain_top`: clear sky, bare paper), may run up above y 240. It measures pixels only and makes no claim about
  the subject.
- A nearly square photograph runs over the full 1080 px, its foot fading out as a wide one's does, wherever at most 8 %
  of its height (beyond what is plain at its top and foot) then falls under the type's edge (`edge_to_edge`). See
  "Blind result".
- With a reviewed subject box the photograph goes larger, up to twice its pixels, while the whole subject stays in the
  zone; the rest of the photograph runs on to the frame's edges and fades out over the type.
- No ink sliver: a gap beside or over the photograph is the 40 px margin or nothing.
- Switch point: **1.2** (width / height). At or under it a photograph is upright; over it the full-width cover stays.
- A wide photograph no full-width crop of which is fit used to stand in the same small inset. It takes this layout too,
  edge to edge.

## Why the switch is at 1.2

On the full 9:16 the full-width cover holds nearly the whole subject of a nearly square photograph. The grid is where it
fails: the tile starts at y 240 and cuts the top. Ten nearly square photographs with the subject boxed by eye
(shape 0.98 to 1.27): the full-width cover keeps 65 to 93 % of the subject in the tile, 82 % on average, and never all of
it. The whole photograph always keeps all of it and covers 91 % of the zone at 1.12, 86 % at 1.19, 81 % at 1.25. Up to 1.2
it covers at least as much of the zone as a square does, and the gap over it is no larger than its two side margins
together; past that the full-width cover is the better use of the space. The development pools hold 280 photographs
under 0.85, 27 from 0.85 to 1.2 and 431 wider.

## What the grids show

Instagram's grid shows the centre 3:4 (y 240 to 1680), Facebook's Reels tab the whole 9:16. No platform publishes the
size of the view count it draws over the lower left corner; at 129 pt a tile, a 14 pt mark on 8 pt of padding covers
about y 1496 to 1613 of the 3:4 tile and y 1736 to 1853 of the 9:16 one. That is an estimate, to be checked on a phone.
It is why the type moves 66 px and not 80: its foot at y 1500 stays over the mark, and inside the old centre square too.
The photograph ends 43 px higher than in the approved mock (y 1152 against 1195) for the same reason.

The profile-grid file is now that 3:4 crop (1080x1440) and no longer the centre square, which no grid has shown since
January 2025; the construction that refitted the photograph for the square is gone. Older runs keep their square file,
and the audit takes both.

## Stress set

The figures are of the first version (b50d43b2). Since then a nearly square photograph runs edge to edge where it fits and
`plain_top` is stricter, so some photographs with a hazy sky stand a little smaller. The 28 pairs of
`near-square.jpg` pass the same checks (lowest contrast 8.77:1).

51 photographs from the development pools (shape 0.23 to 3.05: thin windows, squares, white paper, black grounds, small
print, faces, subjects low and high), each with a one, two and three-line headline from real runs: 153 covers, drawn with
the code before and after through the real cover path and saved as JPEG.

| Photographs | Covers | Zone used before | after | Of the photograph in the tile before | after | Picture area |
|---|---|---|---|---|---|---|
| very thin (under 0.55) | 15 | 14 % | 34 % | 100 % | 99 % | x 2.6 |
| upright (0.55 to 0.95) | 72 | 27 % | 65 % | 100 % | 98 % | x 2.7 |
| nearly square (0.95 to 1.2) | 30 | 87 % | 86 % | 74 % | 99 % | x 1.1 |
| wide, no fit crop | 23 | 45 % | 67 % | 100 % | 100 % | x 1.6 |
| wide, full width | 13 | 100 % | 100 % | 57 % | 57 % | x 1.0 |

What is missing from the tile after is plain sky or paper. On the saved JPEG: lowest text contrast 8.78:1 (gate 4.5), no
grid-proof failure, no layout problem on any cover. The visual critic on ten covers and their tiles: one finding, the
record of a title wrapped onto a second line, on the same cover before the change too.

Rounds: 1, the gap to the type was raised from 32 to 40 px and the switch from 1.18 to 1.2; 2, ink slivers over a photograph,
the wide photographs in the small inset, and a subject high in its frame that left ink over it; 3, a nearly square photograph set
off centre by a rounding error; 4, nothing found. Twelve photographs were also drawn with a subject box set by eye.

## Blind result, and edge to edge

Three independent raters, 48 pairs: new 6.1 / 6.8 / 6.8 against 4.2 / 4.4 / 3.9; better in 42, worse in 3. The three were
nearly square photographs (two Pantheon domes, the Amber Room) that had run edge to edge with a soft foot and now stood in
a frame of ink. `near-square.jpg` shows every pool photograph of that shape where the full width fits, framed over edge to
edge, whole and in the grid. Edge to edge was better on each at or under 1.2. From 1.2 to 1.25 it was tried too and not
kept: the photograph is then low enough to leave a black band over it, and the full-width cover from the top is better.
Of the three, both domes now run edge to edge at the headline lengths they were rated with; the Amber Room under its
three-line headline does not (16 % of it would leave the tile) and keeps its frame.

## The raters' next step: fit the subject, not the file

All three asked for the empty sky, road, mount or plinth round a subject to be trimmed. The layout is ready for it: with a
subject box it fits the subject and lets the rest run off (`upright_place`). What is missing is the box:
- a reviewed box for each photograph a cover may use. `photo_subject.ACCEPT` keeps every detector out, since none passed the
  gate, and `data/cover_art_direction.json` holds three boxes;
- a place to set one: a screen in the bot that shows the hero with its cover and lets the reviewer drag or accept a
  proposed box, bound to the photograph's bytes and kept with its credits. A detector may propose; a person accepts;
- a check on the drawn cover that the box holds the whole subject, and the cover's re-render when a box changes before
  approval;
- for prints on a mount, the print's own edge, which `photo_fitness` finds only on even frames.

## Weak covers that remain

- Very thin photographs (the Flannan windows, 0.23 and 0.28) use only 20 to 26 % of the zone: whole and black beside it.
- A small print on a wide mount and a page of small type are larger but still say little at 120 px.
- Panoramas over about 2 (a stone at 3.05, a detail strip at 1.76 after cleaning) leave ink over a low band.
- A photograph whose top is a caption or sign is cut there before the cover is drawn (`photo_hygiene.clean_hero`), as before.

## What stays as it was

The full-width cover of wide photographs, the hero pick (a portrait without a subject box still does not count as filling),
the styles, the AI label's rules, no masthead. Covers already made are files and nothing redraws them but Re-render; a
kept recipe of the old layout is read and redraws in the new one. The Reel cover is also the Short's thumbnail, so it is
now kept under YouTube's 2 MB limit (two of the 153 were over it before).
