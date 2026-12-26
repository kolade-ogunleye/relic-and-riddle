# rc97: the vertical crop shows what counts

## The case

A Reel about a statue's broken nose opened on half a face, cut a painted face in two, showed the statue's chest without
its head, and ended on a sliver of the face. `case_1.jpg`, `case_2.jpg`: first and last frame of each photo beat, before
above and after below, with the free area (white: `safe_zones.graphics_box`) and the captions' upper bound (yellow).

## Root cause

1. **What was judged was not what was shown.** The crop choice (`parallax.chosen_box`) drew its lettered windows at the
   size of the camera's working picture. The camera shows 1 / 1.18 of that at rest and 1 / 1.37 at the end of the opening
   push, so a head "completely included" on the board lost its back, or half its face, on the screen. The outer 7.6 % of
   the window could never be seen.
2. **Nothing knew where the head was.** 49 of the 50 region files say "central", the reviewed one is the exception. The
   choice offered three evenly spaced windows whatever the picture held, was asked per narration line ("does it show
   this line?"), and an abstract line got "none", which means the middle.
3. **Detail crops were chosen by texture.** `picture_coverage.choose_region` took the busiest of 16 places: masonry
   beats a face. The camera then cut a further 15 %.
4. **A plain sky moved the window down** (`_cover_crop`'s 1.25 zoom at the foot), which takes the top off a head.

## What changed

- `src/photo_focus.py` (new). One light look per photograph, kept by its bytes: the heads of the main subject, up to six
  parts by name, the most telling part. Prepared copies and crops take their original's answer through their lineage
  record. `holds`: the part the line names, then the title's, then the heads, then the telling part; a part of a head
  stands for the whole head. `plan`: first and last window, exact arithmetic; every edge moves on a straight line, so
  what both ends hold is held in between. A window that already does this is left as it was.
- `src/parallax.py`: `view_for` / `render_scenes` use it for every still, the opening and the held shots included; the
  crop choice is asked only where no head decides, or to say which of several heads the line is about.
- `src/picture_coverage.py`: a detail crop is cut round the head or the named part, and never through a head.
- A head no covering window can hold stands on the plain ground, as a wide film clip does (`footage.window_top`); the
  composition record exempts it from the bar check.
- No answer (switch off, outage, no key): exactly the crop of before.

### After review 1

- **A photo and its own crop looked the same** (beats 8 and 10: both the head). What the photograph shows on another beat,
  at the start and the end of every move it may get, now counts as shown: a crop of it takes another named part, the
  telling part or the detail elsewhere, cutting no head, or there is none (`picture_coverage.regions`, `taken`). The plan
  gate asks again on the final plan (`scene_planner.crop_repeats`): a crop that looks like its photograph is that photo
  shown again. `settle_repeats` first cuts another part of the same photograph, then uses its other fallbacks; when none
  takes the beat the gate refuses the plan, as for any repeated photo.
- Heads none of which touches the telling part are not the subject (a face in a cloud, a passer-by at the edge): the look
  per line decides as before.
- A finding of the video check about a picture has its kept answer asked again when it is next used, with the finding
  told, at most twice a picture. Until then the old answer stands.
- A part the line names is held with the head, or the head alone is; "signs of", "traces of", "a sign that" name no sign.
- A turned photograph (EXIF) is turned before it is sent.

`own_crop.py`: largest overlap (IoU) of what the camera shows of a photograph and of its own crop, over every move of
both, on the 29 labelled photographs with one or two heads.

| | crops | median | largest | over the limit (0.25) | a head cut |
| --- | --- | --- | --- | --- | --- |
| crop cut without regard to the photograph | 26 | 0.88 | 1.00 | 26 | |
| crop cut while the photograph is on another beat | 25 | 0.05 | 0.22 | 0 | 0 |

The other part is not always a strong picture: beat 7 of the case now shows the paws and a modern walkway. In a run the
crop's own look (is it a recognisable part of the topic?) may still refuse it, and crops of photographs that are not on
screen are tried first; the case sheets are drawn without either.

## Measurement

`python measure.py CHECKOUT OUT`. Source: every camera clip record of the finished runs whose photograph is in
`labels.json`, plus the labelled photographs no run has shown yet (as a centred push). **The heads were labelled by eye
for this measurement** (60 photographs, picked from contact sheets of the 50 with a region file and of the 230 shown
ones: those with a head, and controls without one). A head is cut when 3 to 97 % of it is in the window at any of 11 moments.

| | before | after |
| --- | --- | --- |
| showings measured (with a head) | 87 (67) | |
| a head cut | 33 | 0 |
| no head whole in the window | 37 | 0 |
| more heads cut, or fewer whole, than before | | 0 |
| on the ground | 0 | 4 (four skulls wider than any 9:16 window) |

| topic | showings with a head | a head cut before | none whole before | either after |
| --- | --- | --- | --- | --- |
| borobudur | 7 | 5 | 4 | 0 |
| kailasa_temple_monolith | 2 | 2 | 2 | 0 |
| nazca_lines_runway_paradox | 3 | 0 | 0 | 0 |
| odessa_catacombs | 2 | 0 | 0 | 0 |
| singing_colossi_of_memnon | 23 | 11 | 12 | 0 |
| sphinx_missing_nose | 22 | 10 | 14 | 0 |
| toxic_rivers_first_emperor | 2 | 1 | 1 | 0 |
| trepanation_miracle | 5 | 4 | 4 | 0 |
| wieliczka_salt_mine | 1 | 0 | 0 | 0 |

Every row: `table.json`.

`sheet_1.jpg` to `sheet_7.jpg`: before (first, last frame) and after, for every showing with a head, a crowd or a changed window that was
not already right.

Not measured: **how well the model's own boxes match these labels.** No look was made (see "Left"). In its place every
edge given to the planner was moved at random by up to 2 % of the picture, the count staying on the true labels:
0 cut, 0 without a whole head, of 67.

## Known trade-offs

- A head wider than the free area at the picture's smallest size (the statue from the front, beat 10; the profile of
  beat 9) is whole and clear of the captions, with the face in the free area and the headdress past its sides, where a
  platform draws its buttons.
- Beat 6: the head lies low in the photograph. It is whole, but the captions' band still crosses the lower face, a little
  less than before.
- Beat 1: the photograph itself ends at the back of the head; the head stands at the frame's edge with the face free.
- Two colossi in one frame need the whole height of one old painting; a thin rim of its border shows at top and foot
  (`singing_colossi_of_memnon/03`), which the tighter window hid with one statue cut off or left out.
- Crowds, armies and friezes (more than six alike) have no head to hold: their window is chosen as before and its edge
  passes through figures. Passers-by are not the subject and may be cut.
- The Reel cover, the profile grid, the YouTube thumbnail and the carousel have their own windows
  (`cover_design._filled`, `photo_fitness`, `hero_window`), which take a reviewed box only, by an earlier ruling. They
  are unchanged; the case's own cover still cuts the face.

## Left

- The look itself has not been run: the environment did not allow the development key to be loaded for a measurement
  outside the development checkout. Before release: run it on these 60 photographs, compare with `labels.json`, and only
  then trust the counts above for production.
  `python compare.py cache/photo_focus.json` makes that comparison from the cache of a normal run alone.
